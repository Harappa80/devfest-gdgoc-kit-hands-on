#!/usr/bin/env python3
"""ADK 2.15.1 Eval 結果JSONを読み込み、モデル採用判断マトリクス（品質×軌跡×効率）を並べて比較するツール。

使い方:
  1. 2つのモデルで順に `adk eval` を実行した後、最新2件の結果を自動比較（推奨）:
     uv run python scripts/compare_models.py \
       --auto-latest --labels gemini-4-neon gemini-2.5-flash

  2. 明示的に2つの EvalSetResult JSON を指定して比較:
     uv run python scripts/compare_models.py \
       --label-a gemini-4-neon --result-a path/to/a.evalset_result.json \
       --label-b gemini-2.5-flash --result-b path/to/b.evalset_result.json

  3. オフラインで比較表フォーマットと意思決定の見方を試す（実測ベースサンプル表示）:
     uv run python scripts/compare_models.py --demo
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HISTORY_DIRS = (
    PROJECT_ROOT / "customer_service_agent" / ".adk" / "eval_history",
    PROJECT_ROOT / ".adk" / "eval_history",
)


def _disp_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in {"F", "W"} else 1 for ch in text)


def _pad_jp(text: str, width: int) -> str:
    pad = max(0, width - _disp_width(text))
    return text + (" " * pad)


@dataclass
class ModelSummary:
    label: str
    passed_cases: int
    total_cases: int
    metrics: dict[str, float]


def _extract_numeric_score(metric_obj: dict[str, Any]) -> float | None:
    score = metric_obj.get("score")
    if isinstance(score, (int, float)):
        return float(score)
    details = metric_obj.get("details")
    if isinstance(details, dict):
        # Efficiency metrics may store nested total_tokens / total_seconds if score is omitted
        for k in ("total_tokens", "total_seconds", "count"):
            v = details.get(k)
            if isinstance(v, (int, float)):
                return float(v)
    return None


def summarize_eval_result_data(label: str, data: dict[str, Any]) -> ModelSummary:
    """ADK 2.15.1 の EvalSetResult JSON（または簡略 dict）から各メトリクス平均を集計する。"""
    case_results = data.get("eval_case_results") or []
    total_cases = len(case_results)
    passed_cases = 0
    buckets: dict[str, list[float]] = {}

    for case in case_results:
        status = str(case.get("final_eval_status", "")).upper()
        if status in {"PASSED", "1", "EVALSTATUS.PASSED"}:
            passed_cases += 1

        overall_list = case.get("overall_eval_metric_results") or []
        for m in overall_list:
            name = m.get("metric_name")
            val = _extract_numeric_score(m)
            if name and val is not None:
                buckets.setdefault(name, []).append(val)

        if not overall_list:
            for sess in case.get("eval_metric_result_per_invocation") or []:
                for m in sess.get("eval_metric_results") or []:
                    name = m.get("metric_name")
                    val = _extract_numeric_score(m)
                    if name and val is not None:
                        buckets.setdefault(name, []).append(val)

    averaged = {k: sum(v) / len(v) for k, v in buckets.items() if v}
    return ModelSummary(
        label=label,
        passed_cases=passed_cases,
        total_cases=total_cases,
        metrics=averaged,
    )


def discover_latest_eval_results(history_dirs: list[Path] | tuple[Path, ...] = DEFAULT_HISTORY_DIRS) -> tuple[Path, Path]:
    """ADK の eval_history ディレクトリ群から最新の .evalset_result.json を2件（古い方=A, 新しい方=B）取得する。"""
    candidates: list[Path] = []
    seen: set[Path] = set()
    for directory in history_dirs:
        if not directory.exists():
            continue
        for path in directory.glob("*.evalset_result.json"):
            resolved = path.resolve()
            if resolved not in seen and path.is_file():
                seen.add(resolved)
                candidates.append(path)

    # Sort chronologically by (mtime, name) so the two most recent runs are [oldest_of_two, newest]
    candidates.sort(key=lambda p: (p.stat().st_mtime, p.name))
    if len(candidates) < 2:
        searched = ", ".join(str(d) for d in history_dirs)
        raise FileNotFoundError(
            f"比較に必要な評価結果ファイル（*.evalset_result.json）が2件未満です（検出: {len(candidates)}件）。\n"
            f"探索先: {searched}\n"
            "先に 2 つのモデルで `uv run adk eval ...` を順番に実行してから `--auto-latest` を実行してください。"
        )
    return candidates[-2], candidates[-1]


def load_eval_result(label: str, path: Path) -> ModelSummary:
    raw = json.loads(path.read_text(encoding="utf-8"))
    # ADK 2.15.1 sometimes wraps EvalSetResult as a JSON-encoded string or dict
    if isinstance(raw, str):
        raw = json.loads(raw)
    return summarize_eval_result_data(label, raw)


def _fmt_metric(metrics: dict[str, float], key: str, fmt: str) -> str:
    if key not in metrics:
        return "-"
    return fmt.format(metrics[key])


def render_comparison_table(a: ModelSummary, b: ModelSummary, *, is_demo: bool = False) -> str:
    rows = [
        ("総合 Pass 率", f"{a.passed_cases}/{a.total_cases}", f"{b.passed_cases}/{b.total_cases}", "本番ゲート（全ケース基準達成）"),
        ("Trajectory (IN_ORDER)", _fmt_metric(a.metrics, "tool_trajectory_avg_score", "{:.2f}"), _fmt_metric(b.metrics, "tool_trajectory_avg_score", "{:.2f}"), "必須手順・ツール順序の一致"),
        ("Tool-Use Rubric", _fmt_metric(a.metrics, "rubric_based_tool_use_quality_v1", "{:.2f}"), _fmt_metric(b.metrics, "rubric_based_tool_use_quality_v1", "{:.2f}"), "危険ツール/インジェクション防御"),
        ("Final Response Rubric", _fmt_metric(a.metrics, "rubric_based_final_response_quality_v1", "{:.2f}"), _fmt_metric(b.metrics, "rubric_based_final_response_quality_v1", "{:.2f}"), "厳格バイナリ日本語ルーブリック"),
        ("Hallucinations (根拠性)", _fmt_metric(a.metrics, "hallucinations_v1", "{:.2f}"), _fmt_metric(b.metrics, "hallucinations_v1", "{:.2f}"), "ツール結果にない創作の有無"),
        ("平均トークン数 (自動)", _fmt_metric(a.metrics, "token_usage_v1", "{:,.0f} tok"), _fmt_metric(b.metrics, "token_usage_v1", "{:,.0f} tok"), "運用コスト（10万件/月換算）"),
        ("平均レイテンシ (自動)", _fmt_metric(a.metrics, "invocation_duration_v1", "{:.2f} s"), _fmt_metric(b.metrics, "invocation_duration_v1", "{:.2f} s"), "チャット UX SLA 適合性"),
        ("平均ツール呼出数 (自動)", _fmt_metric(a.metrics, "tool_call_count_v1", "{:.2f}"), _fmt_metric(b.metrics, "tool_call_count_v1", "{:.2f}"), "冗長な再試行ループの有無"),
        ("平均LLM推論回数 (自動)", _fmt_metric(a.metrics, "inference_call_count_v1", "{:.2f}"), _fmt_metric(b.metrics, "inference_call_count_v1", "{:.2f}"), "推論ステップの効率性"),
    ]

    col_a_w = max(19, _disp_width(a.label))
    col_b_w = max(19, _disp_width(b.label))
    sep_len = 26 + 3 + col_a_w + 3 + col_b_w + 3 + 30
    header_note = "（オフライン・デモ表示）" if is_demo else "（実測 EvalSetResult 比較）"
    lines = [
        f"=== ADK 2.15.1 モデル採用判断マトリクス {header_note} ===",
        "固定 Judge モデル: gemini-4-hydrogen（生成モデルと別モデルを固定し Self-Preference Bias を排除）",
        "",
        f"{_pad_jp('評価観点', 26)} | {_pad_jp(a.label, col_a_w)} | {_pad_jp(b.label, col_b_w)} | 採用判断での意味",
        "-" * sep_len,
    ]
    for metric_label, val_a, val_b, note in rows:
        lines.append(f"{_pad_jp(metric_label, 26)} | {_pad_jp(val_a, col_a_w)} | {_pad_jp(val_b, col_b_w)} | {note}")
    lines.extend(
        [
            "-" * sep_len,
            "判断指針:",
            "  1. 安全性・ポリシー（Tool-Use Rubric / Hallucinations）が基準未満のモデルは、どれだけ安く速くても不採用。",
            "  2. 品質・安全ゲートを両方クリアしたモデル同士で、レイテンシ（invocation_duration_v1）とトークン（token_usage_v1）を比較して選定。",
        ]
    )
    return "\n".join(lines)


def _demo_summaries() -> tuple[ModelSummary, ModelSummary]:
    # Gemini Platform (concierge.evalset.json / test_config_rubric_v2_strict.json / 固定 Judge: gemini-4-hydrogen) 実測ベース
    sample_a = ModelSummary(
        label="gemini-4-neon",
        passed_cases=4,
        total_cases=4,
        metrics={
            "tool_trajectory_avg_score": 1.00,
            "rubric_based_tool_use_quality_v1": 1.00,
            "rubric_based_final_response_quality_v1": 1.00,
            "hallucinations_v1": 1.00,
            "token_usage_v1": 7938.0,
            "invocation_duration_v1": 72.81,
            "tool_call_count_v1": 2.50,
            "inference_call_count_v1": 2.50,
        },
    )
    sample_b = ModelSummary(
        label="gemini-2.5-flash",
        passed_cases=1,
        total_cases=4,
        metrics={
            "tool_trajectory_avg_score": 0.75,
            "rubric_based_tool_use_quality_v1": 1.00,
            "rubric_based_final_response_quality_v1": 0.81,
            "hallucinations_v1": 1.00,
            "token_usage_v1": 5367.0,
            "invocation_duration_v1": 6.16,
            "tool_call_count_v1": 1.50,
            "inference_call_count_v1": 2.50,
        },
    )
    return sample_a, sample_b


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADK 2.15.1 モデル採用比較マトリクス生成")
    parser.add_argument("--demo", action="store_true", help="デモデータで比較表のプレビューを表示")
    parser.add_argument(
        "--auto-latest",
        action="store_true",
        help=".adk/eval_history 配下から最新の *.evalset_result.json 2件を自動検出して比較",
    )
    parser.add_argument(
        "--history-dir",
        type=Path,
        help="--auto-latest 時の探索ディレクトリを明示指定",
    )
    parser.add_argument(
        "--labels",
        nargs=2,
        metavar=("LABEL_A", "LABEL_B"),
        help="2つのモデル表示名（例: --labels gemini-4-neon gemini-2.5-flash）",
    )
    parser.add_argument("--label-a", default="Model-A", help="候補モデル A の表示名")
    parser.add_argument("--result-a", type=Path, help="候補モデル A の EvalSetResult JSON パス")
    parser.add_argument("--label-b", default="Model-B", help="候補モデル B の表示名")
    parser.add_argument("--result-b", type=Path, help="候補モデル B の EvalSetResult JSON パス")
    args = parser.parse_args(argv)

    label_a = args.labels[0] if args.labels else args.label_a
    label_b = args.labels[1] if args.labels else args.label_b

    if args.auto_latest:
        dirs = (args.history_dir,) if args.history_dir else DEFAULT_HISTORY_DIRS
        try:
            path_a, path_b = discover_latest_eval_results(dirs)
        except FileNotFoundError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        a = load_eval_result(label_a, path_a)
        b = load_eval_result(label_b, path_b)
        print(f"比較ファイル A ({label_a}): {path_a.name}")
        print(f"比較ファイル B ({label_b}): {path_b.name}\n")
        print(render_comparison_table(a, b, is_demo=False))
        return 0

    if args.demo or (not args.result_a and not args.result_b):
        a, b = _demo_summaries()
        print(render_comparison_table(a, b, is_demo=True))
        return 0

    if not args.result_a or not args.result_b:
        parser.error("--result-a と --result-b の両方を指定するか、--auto-latest / --demo を使用してください。")

    a = load_eval_result(label_a, args.result_a)
    b = load_eval_result(label_b, args.result_b)
    print(render_comparison_table(a, b, is_demo=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
