"""Build and deploy the Zensical documentation site from root README.md.

Single source of truth:
- Reads ``README.md`` and ``assets/`` from the repository root without adding
  ``site/``, ``docs/``, ``mkdocs.yml``, or ``.github/workflows/`` to ``main``.
- Supports local preview (``--build-dir`` / ``--serve``) and one-command
  deployment to the ``gh-pages`` branch (``--push``).
"""

from __future__ import annotations

import argparse
import functools
import http.server
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPO_BLOB_URL = "https://github.com/Harappa80/devfest-gdgoc-kit-hands-on/blob/main/"
SITE_URL = "https://harappa80.github.io/devfest-gdgoc-kit-hands-on/"

ALERT_MAP = {
    "NOTE": "note",
    "TIP": "tip",
    "IMPORTANT": "info",
    "WARNING": "warning",
    "CAUTION": "danger",
}

ANCHOR_TO_PAGE = {
    "#step-0-環境構築gemini-platform-api-key-設定": "step0.md",
    "#part-1-自律型リテールコンシェルジュを-adk-web-で観察する": "part1.md",
    "#part-2-trajectory-評価--エージェントの過程を監査する": "part2.md",
    "#part-3-出力評価--ルーブリック作成改善--44-all-pass": "part3.md",
    "#part-4-モデル移行のためのデータ駆動比較旧モデル--新モデル": "part4.md",
    "#part-4-モデル採用判断のためのデータ駆動比較品質--効率": "part4.md",
    "#part-5発展編-pytest-cicd-回帰ゲート--adk-2151-最新機能": "part5.md",
}

MKDOCS_YML = f"""site_name: "DevFest 2026 @金沢工業大学 — ADK Eval ハンズオン"
site_description: "ADK Evalで学ぶ、AIエージェントの評価と改善"
site_url: {SITE_URL}
repo_url: https://github.com/Harappa80/devfest-gdgoc-kit-hands-on
repo_name: Harappa80/devfest-gdgoc-kit-hands-on

theme:
  name: material
  variant: modern
  language: ja
  palette:
    - scheme: default
      primary: custom
      accent: blue
      toggle:
        icon: material/brightness-7
        name: ダークモードに切替
    - scheme: slate
      primary: black
      accent: light blue
      toggle:
        icon: material/brightness-4
        name: ライトモードに切替
  features:
    - navigation.instant
    - navigation.top
    - navigation.footer
    - toc.integrate
    - toc.follow
    - search.highlight
    - content.code.copy

extra_css:
  - stylesheets/extra.css

markdown_extensions:
  - admonition
  - pymdownx.details
  - pymdownx.superfences
  - pymdownx.highlight:
      anchor_linenums: true
  - tables
  - toc:
      permalink: true
      slugify: !!python/object/apply:pymdownx.slugs.slugify
        kwds:
          case: lower

nav:
  - "はじめに・基礎ガイド": index.md
  - "Step 0: 環境構築": step0.md
  - "Part 1: adk web で観察": part1.md
  - "Part 2: Trajectory 評価": part2.md
  - "Part 3: 出力評価 & 改善": part3.md
  - "Part 4: モデル比較（本編ゴール）": part4.md
  - "Part 5: 発展編 & 参考リンク": part5.md
"""

EXTRA_CSS = """
.md-grid {
  max-width: 72rem;
}
.md-header {
  border-top: 3px solid transparent;
  border-image: linear-gradient(90deg, #4285F4 0% 25%, #EA4335 25% 50%, #FBBC04 50% 75%, #34A853 75% 100%) 1;
}
.md-typeset h1 {
  font-weight: 800;
  letter-spacing: -0.02em;
}
.md-typeset img {
  border-radius: 10px;
  box-shadow: 0 4px 18px rgba(0, 0, 0, 0.08);
}
.md-typeset table:not([class]) th {
  background: #f8fafc;
  font-weight: 700;
}
"""


def _ensure_blank_lines_before_lists(md: str) -> str:
    """Insert a blank line before list items immediately following paragraphs (outside fenced code)."""
    lines = md.splitlines()
    out: list[str] = []
    in_code = False
    list_re = re.compile(r"^(\s*)(?:[-*+] |\d+\. )")
    non_para_prev_re = re.compile(r"^(?:[-*+] |\d+\. |!!!|\?\?\?|>|#|---|\|)")
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            out.append(line)
            continue
        if not in_code and out:
            m = list_re.match(line)
            if m:
                indent = m.group(1)
                prev = out[-1]
                prev_stripped = prev.strip()
                if prev_stripped and not non_para_prev_re.match(prev_stripped):
                    out.append(indent if indent else "")
        out.append(line)
    return "\n".join(out)


def _convert_details_to_admonitions(md: str) -> str:
    """Convert raw HTML <details><summary>...</summary>...</details> into Zensical ??? info blocks."""
    pattern = re.compile(
        r"<details>\s*<summary>(.*?)</summary>(.*?)</details>",
        re.DOTALL,
    )

    def repl(m: re.Match[str]) -> str:
        raw_title = re.sub(r"<[^>]+>", "", m.group(1)).strip()
        title = raw_title.replace('"', '\\"')
        body = _ensure_blank_lines_before_lists(m.group(2).strip())
        indented = "\n".join(f"    {ln}" if ln else "" for ln in body.splitlines())
        return f'??? info "{title}"\n{indented}\n'

    return pattern.sub(repl, md)


def _convert_github_alerts(md: str) -> str:
    """Convert GitHub > [!NOTE|TIP|IMPORTANT|WARNING|CAUTION] alerts into !!! admonitions."""
    # Ensure a blank `>` line inside regular blockquotes before bullet lists
    md = re.sub(r"(^> (?!- ).+)\n(> - )", r"\1\n>\n\2", md, flags=re.MULTILINE)
    lines = md.splitlines()
    out: list[str] = []
    i = 0
    alert_re = re.compile(r"^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$")
    while i < len(lines):
        m = alert_re.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        kind = ALERT_MAP[m.group(1)]
        i += 1
        body: list[str] = []
        while i < len(lines) and (lines[i].startswith(">") or lines[i].strip() == ""):
            if lines[i].strip() == "":
                if i + 1 < len(lines) and lines[i + 1].startswith(">"):
                    body.append("")
                    i += 1
                    continue
                break
            body.append(re.sub(r"^>\s?", "", lines[i]))
            i += 1
        while body and not body[0].strip():
            body.pop(0)
        while body and not body[-1].strip():
            body.pop()
        normalized = _ensure_blank_lines_before_lists("\n".join(body))
        out.append(f'!!! {kind} ""')
        for bl in normalized.splitlines():
            out.append(f"    {bl}" if bl else "")
        out.append("")
    return "\n".join(out)


def _rewrite_links(md: str) -> str:
    """Rewrite relative repo file links to GitHub blob URLs and map TOC anchors to pages."""
    def repl_rel(m: re.Match[str]) -> str:
        label, path = m.group(1), m.group(2)
        clean = path[2:] if path.startswith("./") else path
        if clean.startswith("assets/"):
            return m.group(0)
        return f"[{label}]({REPO_BLOB_URL}{clean})"

    md = re.sub(r"\[([^\]]+)\]\((\./[^)]+)\)", repl_rel, md)
    for anc, page in ANCHOR_TO_PAGE.items():
        md = md.replace(f"({anc})", f"({page})")
    return md


def _split_readme(raw: str) -> dict[str, str]:
    """Split root README.md cleanly into Zensical pages."""
    lines = raw.splitlines()
    sections: list[tuple[str, str]] = []
    cur_title = "PREAMBLE"
    cur_lines: list[str] = []
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith("## "):
            sections.append((cur_title, "\n".join(cur_lines).strip()))
            cur_title = line[3:].strip()
            cur_lines = [line]
        else:
            cur_lines.append(line)
    sections.append((cur_title, "\n".join(cur_lines).strip()))

    home_parts: list[str] = []
    pages: dict[str, str] = {}
    for title, content in sections:
        content = re.sub(r"\n+---\s*$", "", content).strip()
        if title.startswith(("PREAMBLE", "目次", "はじめての人のための基礎ガイド", "はじめに:", "アーキテクチャ")):
            home_parts.append(content)
        elif title.startswith("Step 0"):
            pages["step0.md"] = "# Step 0: 環境構築（Gemini Platform API Key）\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("Part 1"):
            pages["part1.md"] = "# Part 1: `adk web` で観察する\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("Part 2"):
            pages["part2.md"] = "# Part 2: Trajectory 評価（過程の監査）\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("Part 3"):
            pages["part3.md"] = "# Part 3: 出力評価 & ルーブリック改善 → 4/4 ALL PASS\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("Part 4"):
            pages["part4.md"] = "# Part 4: モデル移行比較（旧 → 新）【本編ゴール】\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("Part 5"):
            pages["part5.md"] = "# Part 5（発展編）: CI/CD 回帰ゲート & ADK 最新機能\n\n" + re.sub(r"^## .*?\n+", "", content, count=1)
        elif title.startswith("参考リンク"):
            pages["part5.md"] = pages.get("part5.md", "") + "\n\n---\n\n" + content
    pages["index.md"] = "\n\n---\n\n".join(home_parts)
    return pages


def build_site(out_site_dir: Path) -> Path:
    """Build Zensical site from README.md into ``out_site_dir`` and return its path."""
    raw = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    pages = _split_readme(raw)

    with tempfile.TemporaryDirectory(prefix="zensical_build_") as tmp:
        work = Path(tmp)
        docs = work / "docs"
        docs.mkdir(parents=True, exist_ok=True)
        shutil.copytree(REPO_ROOT / "assets", docs / "assets")
        (docs / "stylesheets").mkdir(exist_ok=True)
        (docs / "stylesheets" / "extra.css").write_text(EXTRA_CSS.strip() + "\n", encoding="utf-8")
        (work / "mkdocs.yml").write_text(MKDOCS_YML, encoding="utf-8")

        for fname, content in pages.items():
            transformed = _rewrite_links(content)
            transformed = _convert_details_to_admonitions(transformed)
            transformed = _convert_github_alerts(transformed)
            transformed = _ensure_blank_lines_before_lists(transformed)
            (docs / fname).write_text(transformed + "\n", encoding="utf-8")

        subprocess.run(["uvx", "zensical", "build"], cwd=str(work), check=True)
        built = work / "site"
        if out_site_dir.exists():
            shutil.rmtree(out_site_dir)
        shutil.copytree(built, out_site_dir)
        (out_site_dir / ".nojekyll").write_text("", encoding="utf-8")
    return out_site_dir


def push_gh_pages(site_dir: Path) -> None:
    """Push built static site to ``origin/gh-pages`` without modifying ``main``."""
    subprocess.run(
        [
            "uvx",
            "ghp-import",
            "--no-jekyll",
            "--push",
            "--force",
            "--no-history",
            "--message",
            "docs: deploy Zensical site from README.md",
            str(site_dir),
        ],
        cwd=str(REPO_ROOT),
        check=True,
    )


def serve_directory(site_dir: Path, port: int) -> None:
    """Serve built site locally on 127.0.0.1."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))
    with socketserver.TCPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Serving Zensical site at http://127.0.0.1:{port}/ (Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="README.md から Zensical ドキュメントを生成・GitHub Pages (gh-pages) へ配備")
    parser.add_argument("--build-dir", type=Path, help="指定ディレクトリにビルド結果を出力")
    parser.add_argument("--serve", nargs="?", const=8105, type=int, help="ローカルプレビューを起動 (既定: 8105)")
    parser.add_argument("--push", action="store_true", help="ビルド結果を origin/gh-pages ブランチへ push")
    args = parser.parse_args(argv)

    if args.build_dir:
        out = build_site(args.build_dir.resolve())
        print(f"Built Zensical site -> {out}")
        if args.push:
            push_gh_pages(out)
        if args.serve is not None:
            serve_directory(out, args.serve)
        return 0

    with tempfile.TemporaryDirectory(prefix="zensical_site_") as tmp_site:
        out = build_site(Path(tmp_site) / "site")
        if args.push:
            push_gh_pages(out)
            print("Deployed built site to origin/gh-pages")
        if args.serve is not None:
            serve_directory(out, args.serve)
        elif not args.push:
            parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
