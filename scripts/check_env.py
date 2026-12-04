#!/usr/bin/env python3
"""Gemini Platform API Key + ADK 2.15.1 環境の事前チェック用診断スクリプト。

実行例: uv run python scripts/check_env.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PLACEHOLDER_PREFIXES = ("your-", "your_", "<", "replace-", "changeme", "dummy", "ここに")


def _load_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _is_placeholder_key(value: str) -> bool:
    low = value.strip().lower()
    if not low:
        return True
    return any(low.startswith(prefix) for prefix in PLACEHOLDER_PREFIXES)


def run_check(
    project_root: Path = PROJECT_ROOT,
    environ: dict[str, str] | None = None,
    *,
    no_strict: bool = False,
) -> int:
    env_map = dict(os.environ if environ is None else environ)
    errors = 0
    warnings = 0

    def ok(msg: str) -> None:
        print(f"[OK]   {msg}")

    def warn(msg: str, hint: str = "") -> None:
        nonlocal warnings
        warnings += 1
        print(f"[WARN] {msg}")
        if hint:
            print(f"       -> {hint}")

    def ng(msg: str, hint: str = "") -> None:
        nonlocal errors
        errors += 1
        print(f"[NG]   {msg}")
        if hint:
            print(f"       -> {hint}")

    print("=== DevFest 2026 @金沢工業大学 ADK Eval 環境チェック（Gemini Platform API Key） ===")

    # 1. Python version
    ver = sys.version_info
    if (ver.major, ver.minor) >= (3, 11):
        ok(f"Python バージョン: {ver.major}.{ver.minor}.{ver.micro}")
    else:
        ng(
            f"Python {ver.major}.{ver.minor}.{ver.micro}（3.11 以上が必要）",
            "uv sync --group dev を実行して推奨 Python 環境を作成してください",
        )

    # 2. google-adk & pytest
    try:
        import google.adk  # noqa: PLC0415
        import pytest  # noqa: PLC0415

        adk_ver = getattr(google.adk, "__version__", "installed")
        ok(f"google-adk ({adk_ver}) / pytest ({pytest.__version__}) 読み込み成功")
    except Exception as exc:  # pragma: no cover
        ng(
            f"依存パッケージの読み込みに失敗: {exc}",
            "uv sync --group dev を実行してください",
        )

    # 3. .env detection (root .env or customer_service_agent/.env)
    candidate_env_paths = [
        project_root / ".env",
        project_root / "customer_service_agent" / ".env",
    ]
    found_env_paths = [p for p in candidate_env_paths if p.exists()]
    env_vals: dict[str, str] = {}
    if not found_env_paths:
        ng(
            ".env ファイルが見つかりません",
            "cp .env.example .env（Windows PowerShell: Copy-Item .env.example .env）を実行し、GOOGLE_API_KEY を設定してください",
        )
    else:
        for p in found_env_paths:
            ok(f".env ファイル検出: {p.relative_to(project_root)}")
            env_vals.update(_load_env_file(p))

    use_enterprise = env_vals.get("GOOGLE_GENAI_USE_ENTERPRISE") or env_map.get("GOOGLE_GENAI_USE_ENTERPRISE", "")
    api_key = (
        env_vals.get("GOOGLE_API_KEY")
        or env_map.get("GOOGLE_API_KEY")
        or env_vals.get("GEMINI_API_KEY")
        or env_map.get("GEMINI_API_KEY")
        or ""
    )
    api_key_var = (
        "GOOGLE_API_KEY"
        if (env_vals.get("GOOGLE_API_KEY") or env_map.get("GOOGLE_API_KEY"))
        else ("GEMINI_API_KEY" if (env_vals.get("GEMINI_API_KEY") or env_map.get("GEMINI_API_KEY")) else "GOOGLE_API_KEY")
    )
    model_name = env_vals.get("MODEL_NAME") or env_map.get("MODEL_NAME", "gemini-4-neon")
    platform_project_id = env_vals.get("GEMINI_PLATFORM_PROJECT_ID") or env_map.get("GEMINI_PLATFORM_PROJECT_ID", "")

    if use_enterprise.upper() in {"TRUE", "1", "YES"}:
        ok(f"GOOGLE_GENAI_USE_ENTERPRISE={use_enterprise}（Gemini Platform Express Mode 有効）")
    else:
        ng(
            f"GOOGLE_GENAI_USE_ENTERPRISE が TRUE ではありません（現在: {use_enterprise or '未設定'}）",
            ".env に GOOGLE_GENAI_USE_ENTERPRISE=TRUE を設定してください",
        )

    if _is_placeholder_key(api_key):
        ng(
            f"{api_key_var} が未設定または初期値のままです",
            ".env の GOOGLE_API_KEY に Gemini Platform で発行した API Key を貼り付けてください",
        )
    else:
        ok(f"{api_key_var} 設定済み（値は安全のため非表示）")

    if _is_placeholder_key(platform_project_id):
        ng(
            "GEMINI_PLATFORM_PROJECT_ID が未設定または初期値のままです",
            ".env に GEMINI_PLATFORM_PROJECT_ID=<Google Cloud プロジェクト ID> を設定してください（global エンドポイントの Gemini 4 系モデル利用に必要です）",
        )
    else:
        ok("GEMINI_PLATFORM_PROJECT_ID 設定済み（locations/global ルーティング有効・値は安全のため非表示）")

    ok(f"使用モデル (MODEL_NAME): {model_name}")

    # 4. Critical google-genai precedence trap check:
    # If GOOGLE_CLOUD_PROJECT or GOOGLE_CLOUD_LOCATION is set alongside GOOGLE_API_KEY,
    # google-genai BaseApiClient drops api_key (self.api_key = None) and falls back to ADC!
    conflicting_vars: list[str] = []
    for var_name in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION"):
        if env_vals.get(var_name) or env_map.get(var_name):
            conflicting_vars.append(var_name)

    if conflicting_vars:
        joined = ", ".join(conflicting_vars)
        ng(
            f"API Key と競合する環境変数（{joined}）が設定されています！",
            "google-genai SDK の仕様により GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION が存在すると GOOGLE_API_KEY が無視されます。"
            " .env から該当行を削除し、シェルで `unset GOOGLE_CLOUD_PROJECT GOOGLE_CLOUD_LOCATION`"
            "（PowerShell: `Remove-Item Env:GOOGLE_CLOUD_PROJECT, Env:GOOGLE_CLOUD_LOCATION -ErrorAction SilentlyContinue`）を実行してください",
        )
    else:
        ok("競合変数チェック: GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION 未設定（API Key 優先OK）")

    print("---")
    print(f"結果: エラー {errors} 件 / 警告 {warnings} 件")
    if errors == 0:
        print("セットアップ準備完了です！ `uv run pytest tests/test_tools.py -v` や `uv run adk web` に進めます。")
        return 0

    print("上記の [NG] 項目を修正してから再度実行してください。")
    return 0 if no_strict else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADK Eval ハンズオン環境の事前診断（Gemini Platform API Key）")
    parser.add_argument(
        "--no-strict",
        action="store_true",
        help="不足項目があっても終了コード 0 で終了する",
    )
    args = parser.parse_args(argv)
    return run_check(no_strict=args.no_strict)


if __name__ == "__main__":
    raise SystemExit(main())
