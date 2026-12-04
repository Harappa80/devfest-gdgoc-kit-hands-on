"""ADK 2.15.1 AgentEvaluator を使った pytest 自動評価テスト（CI/CD 回帰ゲート用）。

Gemini Platform API Key（GOOGLE_GENAI_USE_ENTERPRISE=TRUE + GOOGLE_API_KEY）を使用して
自律型リテールコンシェルジュを実行・採点します。
実行例:
  uv run pytest tests/test_agent_eval.py -v -s
  MODEL_NAME=gemini-2.5-flash uv run pytest tests/test_agent_eval.py -v -s

注記: ADK 2.15.1 では `multi_run_config` は `adk eval` CLI 専用のため、
pytest 経由で複数回試行（非決定性の揺らぎ確認）を行う場合は `num_runs=3` 引数を使用します。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dotenv import load_dotenv
from google.adk.evaluation.agent_evaluator import AgentEvaluator
from google.adk.evaluation.eval_config import get_evaluation_criteria_or_default
from google.adk.evaluation.eval_set import EvalSet

from customer_service_agent import global_model  # noqa: F401 - ensure GlobalGemini registered
from customer_service_agent import agent as agent_module

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = PROJECT_ROOT / "customer_service_agent"


@pytest.mark.eval
@pytest.mark.asyncio
async def test_retail_concierge_with_strict_rubrics() -> None:
    """厳格バイナリ日本語ルーブリック + ツール軌跡 + ハルシネーション検知で全ケースを自動評価する。"""
    if hasattr(agent_module, "reset_mock_data"):
        agent_module.reset_mock_data()

    eval_set_path = AGENT_DIR / "concierge.evalset.json"
    config_path = AGENT_DIR / "test_config_rubric_v2_strict.json"

    eval_set = EvalSet.model_validate_json(eval_set_path.read_text(encoding="utf-8"))
    eval_config = get_evaluation_criteria_or_default(str(config_path))

    await AgentEvaluator.evaluate_eval_set(
        agent_module="customer_service_agent",
        eval_set=eval_set,
        eval_config=eval_config,
        num_runs=1,
        print_detailed_results=True,
    )
