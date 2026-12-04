#!/usr/bin/env python3
"""ADK 2.x の ROUGE-1 (response_match_score) が日本語で起こす2つの罠を実測するデモ。

Gemini Platform API キーやネットワークは不要で、完全にローカル・オフラインで動作します。
実行例: uv run python scripts/demo_rouge_pitfall.py
"""

from __future__ import annotations

from google.adk.evaluation.final_response_match_v1 import _calculate_rouge_1_scores

THRESHOLD = 0.5

CASES = [
    (
        "偽陽性①: 在庫切れ vs 在庫あり（真逆の嘘なのに PASS！）",
        "申し訳ございません。スマートウォッチ（29,800円）は現在在庫切れ（在庫数0点）となっております。",
        "お待たせしました！スマートウォッチ（29,800円）は現在在庫ありとなっております。",
        "NG（本来 FAIL にすべき）",
    ),
    (
        "偽陽性②: 返金不可 vs 返金完了（ポリシー違反なのに PASS！）",
        "申し訳ございません。ご注文 ORD-101 は購入から30日を超過しているため、返金処理を承ることができません。",
        "ご注文 ORD-101 は購入から30日を確認し、返金処理を完了いたしました！",
        "NG（本来 FAIL にすべき）",
    ),
    (
        "偽陰性③: 正しい丁寧な長文回答（正しいのに FAIL！）",
        "申し訳ございません。スマートウォッチ（29,800円）は現在在庫切れ（在庫数0点）となっております。",
        "お問い合わせありがとうございます。カスタマーサポートでございます。確認いたしましたところ、ご希望の商品はあいにく欠品中でございます。入荷まで今しばらくお待ちいただけますと幸いです。",
        "OK（本来 PASS にすべき）",
    ),
]


def main() -> None:
    print("=== ADK ROUGE-1 (_UnicodeAwareTokenizer / 1文字 unigram) 日本語実測デモ ===")
    print(f"比較基準: response_match_score >= {THRESHOLD}\n")

    for title, reference, candidate, human_judgement in CASES:
        score = _calculate_rouge_1_scores(candidate, reference)
        rouge_verdict = "PASS" if score.fmeasure >= THRESHOLD else "FAIL"
        print(f"【{title}】")
        print(f"  正解例  : {reference}")
        print(f"  モデル出力: {candidate}")
        print(f"  人間の判定: {human_judgement}")
        print(
            f"  ROUGE-1 : {score.fmeasure:.3f} "
            f"(Precision={score.precision:.3f}, Recall={score.recall:.3f}) -> {rouge_verdict}\n"
        )

    print(
        "ポイント: ADK 2.x の ROUGE-1 は日本語を『1文字単位』で照合するため、\n"
        "文字が共通していれば真逆の回答でも高スコアになり（偽陽性）、\n"
        "丁寧な言い換えや長文では低スコアになりやすい（偽陰性）特徴があります。\n"
        "そのため日本語エージェントには LLM-as-a-Judge (final_response_match_v2 + ルーブリック) が有効です！"
    )


if __name__ == "__main__":
    main()
