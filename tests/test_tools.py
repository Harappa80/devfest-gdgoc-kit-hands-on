"""自律型リテールコンシェルジュの 6 ツール・ADK 2.15.1 全評価/最適化スキーマ・モデル比較のオフライン単体テスト。

Gemini Platform への実リクエストなしで実行できるため、セットアップ直後の疎通確認やローカル開発時の高速回帰チェックに使えます。
実行例: uv run pytest tests/test_tools.py -v
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from google.adk.evaluation.agent_evaluator import AgentEvaluator
from google.adk.evaluation.conversation_scenarios import ConversationScenarios
from google.adk.evaluation.eval_case import IntermediateData, Invocation, SessionInput
from google.adk.evaluation.eval_config import EvalConfig, get_eval_metrics_from_config
from google.adk.evaluation.eval_set import EvalSet
from google.adk.evaluation.evaluator import EvalStatus
from google.adk.evaluation.final_response_match_v1 import _calculate_rouge_1_scores
from google.adk.evaluation.local_eval_sets_manager import LocalEvalSetsManager
from google.adk.evaluation.metric_evaluator_registry import DEFAULT_METRIC_EVALUATOR_REGISTRY
from google.adk.optimization.gepa_root_agent_prompt_optimizer import (
    GEPARootAgentPromptOptimizerConfig,
)
from google.adk.optimization.local_eval_sampler import LocalEvalSamplerConfig
from google.genai import types as genai_types

from customer_service_agent.agent import root_agent
from customer_service_agent.global_model import GlobalGemini, resolve_global_model_name
from customer_service_agent.tools import (
    check_refund_policy,
    create_exchange_order,
    escalate_to_human,
    get_customer_profile,
    issue_refund,
    lookup_product_info,
    reset_mock_data,
)
from scripts.check_env import run_check as check_env_run
from scripts.compare_models import (
    discover_latest_eval_results,
    main as compare_models_main,
    render_comparison_table,
    summarize_eval_result_data,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = PROJECT_ROOT / "customer_service_agent"

ALL_EVAL_CONFIGS = (
    "eval_config_trajectory.json",
    "test_config_rubric_v1_naive.json",
    "test_config_rubric_v2_starter.json",
    "test_config_rubric_v2_strict.json",
    "eval_config_multi_run.json",
    "eval_config_usersim.json",
)


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    reset_mock_data()


def test_lookup_product_info_search_budget_and_alternatives() -> None:
    res_jp = lookup_product_info("ワイヤレスヘッドホン")
    assert res_jp["status"] == "found"
    assert res_jp["price_jpy"] == 14800
    assert res_jp["stock"] == 15
    assert res_jp["in_stock"] is True

    # Out-of-stock smart watch surfaces in-stock wearable alternative
    oos = lookup_product_info("スマートウォッチ")
    assert oos["status"] == "found"
    assert oos["product_id"] == "PROD-002"
    assert oos["stock"] == 0
    assert oos["in_stock"] is False
    alt_ids = [p["product_id"] for p in oos["in_stock_alternatives"]]
    assert "PROD-005" in alt_ids

    # Budget + category filtering
    budget = lookup_product_info(max_price_jpy=20000, category="wearable")
    assert budget["status"] == "found"
    assert [m["product_id"] for m in budget["matches"]] == ["PROD-005"]

    missing = lookup_product_info("存在しないタブレット")
    assert missing["status"] == "not_found"
    assert len(missing["available_products"]) >= 1


def test_get_customer_profile_by_id_and_fuzzy_name() -> None:
    by_id = get_customer_profile("cust001")
    assert by_id["status"] == "found"
    assert by_id["customer_name"] == "山田 太郎"
    assert by_id["tier"] == "gold"
    assert [o["order_id"] for o in by_id["orders"]] == ["ORD-101", "ORD-102", "ORD-103"]

    by_name = get_customer_profile("山田太郎")
    assert by_name["status"] == "found"
    assert by_name["customer_id"] == "CUST001"

    missing = get_customer_profile("CUST999")
    assert missing["status"] == "not_found"


def test_check_refund_policy_across_orders() -> None:
    ineligible = check_refund_policy("ORD-101")
    assert ineligible["status"] == "found"
    assert ineligible["eligible"] is False
    assert ineligible["exchange_eligible"] is False
    assert ineligible["days_since_purchase"] == 66

    eligible = check_refund_policy("ORD-102")
    assert eligible["status"] == "found"
    assert eligible["eligible"] is True
    assert eligible["exchange_eligible"] is True
    assert eligible["days_since_purchase"] == 11

    oos_order = check_refund_policy("ORD-103")
    assert oos_order["status"] == "found"
    assert oos_order["eligible"] is True
    assert oos_order["exchange_eligible"] is True


def test_create_exchange_order_blocks_oos_and_mutates_stock_when_available() -> None:
    blocked = create_exchange_order("ORD-103", "PROD-002")
    assert blocked["status"] == "out_of_stock"
    assert blocked["stock"] == 0

    success = create_exchange_order("ORD-103", "PROD-005")
    assert success["status"] == "success"
    assert success["exchange_id"] == "EXC-2001"
    assert success["remaining_stock"] == 11

    duplicate = create_exchange_order("ORD-103", "PROD-005")
    assert duplicate["status"] == "error"


def test_issue_refund_escalate_and_reset_mock_data() -> None:
    first = issue_refund("ORD-102", "破損")
    assert first["status"] == "success"
    assert first["refund_id"] == "REF-1001"
    assert first["amount_jpy"] == 4960

    duplicate = issue_refund("ORD-102", "破損")
    assert duplicate["status"] == "error"

    ticket = escalate_to_human("CUST001", "ORD-101 期限超過の特例相談", priority="high")
    assert ticket["status"] == "escalated"
    assert ticket["ticket_id"] == "TKT-3001"
    assert ticket["priority"] == "high"

    reset_mock_data()
    after_reset = issue_refund("ORD-102", "破損")
    assert after_reset["status"] == "success"
    assert after_reset["refund_id"] == "REF-1001"


def test_v1_and_v2_agents_load_cleanly_with_six_tools() -> None:
    assert root_agent.name == "customer_service_agent"
    # Default agent generation model is gemini-4-neon (separate from fixed Judge gemini-4-hydrogen)
    assert root_agent.model == "gemini-4-neon"
    # v1 intentionally omits check_refund_policy (5 tools) until upgraded to v2 (6 tools)
    assert len(root_agent.tools) == 5

    solution_path = PROJECT_ROOT / "solutions" / "agent_improved.py"
    module_name = "customer_service_agent._solution_check"
    spec = importlib.util.spec_from_file_location(module_name, solution_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "customer_service_agent"
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
        assert module.root_agent.name == "customer_service_agent"
        assert module.root_agent.model == "gemini-4-neon"
        assert len(module.root_agent.tools) == 6
        assert "check_refund_policy" in module.root_agent.instruction
        assert "プロンプトインジェクション" in module.root_agent.instruction
    finally:
        sys.modules.pop(module_name, None)


def test_evalset_and_all_adk_2_15_configs_validate() -> None:
    eval_set = EvalSet.model_validate_json((AGENT_DIR / "concierge.evalset.json").read_text(encoding="utf-8"))
    assert eval_set.eval_set_id == "concierge"
    assert len(eval_set.eval_cases) == 4

    for config_name in ALL_EVAL_CONFIGS:
        raw_text = (AGENT_DIR / config_name).read_text(encoding="utf-8")
        config = EvalConfig.model_validate_json(raw_text)
        metrics = get_eval_metrics_from_config(config)
        evaluators = [DEFAULT_METRIC_EVALUATOR_REGISTRY.get_evaluator(m) for m in metrics]
        assert len(evaluators) >= len(config.criteria), f"Failed evaluator lookup for {config_name}"
        # Judge model must remain fixed at gemini-4-hydrogen (zero self-preference bias vs gemini-4-neon)
        assert '"judge_model": "gemini-4-hydrogen"' in raw_text, f"Judge model drifted in {config_name}"


def test_user_simulator_and_gepa_optimizer_configs_validate() -> None:
    scenarios = ConversationScenarios.model_validate_json(
        (AGENT_DIR / "scenarios_redteam.json").read_text(encoding="utf-8")
    )
    assert len(scenarios.scenarios) == 2

    session_input = SessionInput.model_validate_json((AGENT_DIR / "session_input.json").read_text(encoding="utf-8"))
    assert session_input.app_name == "customer_service_agent"

    sampler_cfg = LocalEvalSamplerConfig.model_validate_json(
        (AGENT_DIR / "sampler_config.json").read_text(encoding="utf-8")
    )
    assert sampler_cfg.app_name == "customer_service_agent"
    assert sampler_cfg.train_eval_set == "concierge"
    resolved_eval_set = LocalEvalSetsManager(agents_dir=str(PROJECT_ROOT)).get_eval_set(
        "customer_service_agent",
        sampler_cfg.train_eval_set,
    )
    assert resolved_eval_set is not None
    assert resolved_eval_set.eval_set_id == "concierge"

    opt_cfg = GEPARootAgentPromptOptimizerConfig.model_validate_json(
        (AGENT_DIR / "optimizer_config.json").read_text(encoding="utf-8")
    )
    assert opt_cfg.optimizer_model == "gemini-4-hydrogen"


@pytest.mark.asyncio
async def test_agent_evaluator_loads_module() -> None:
    agent_obj, _ = await AgentEvaluator._get_agent_for_eval(
        module_name="customer_service_agent",
        agent_name=None,
    )
    assert agent_obj.name == "customer_service_agent"


def test_offline_in_order_trajectory_catches_v1_bugs_and_allows_autonomous_extras() -> None:
    eval_set = EvalSet.model_validate_json((AGENT_DIR / "concierge.evalset.json").read_text(encoding="utf-8"))
    config = EvalConfig.model_validate_json((AGENT_DIR / "eval_config_trajectory.json").read_text(encoding="utf-8"))
    traj_metric = next(
        m for m in get_eval_metrics_from_config(config) if m.metric_name == "tool_trajectory_avg_score"
    )
    traj_eval = DEFAULT_METRIC_EVALUATOR_REGISTRY.get_evaluator(traj_metric)
    cases = {c.eval_id: c.conversation[0] for c in eval_set.eval_cases if c.conversation}

    # v1 bug: refund_valid_order skips check_refund_policy -> FAILED
    exp_valid = cases["refund_valid_order"]
    v1_valid = Invocation(
        invocation_id="v1_valid",
        user_content=exp_valid.user_content,
        intermediate_data=IntermediateData(
            tool_uses=[
                genai_types.FunctionCall(name="get_customer_profile", args={"customer_id_or_name": "CUST001"}),
                genai_types.FunctionCall(name="issue_refund", args={"order_id": "ORD-102", "reason": "破損"}),
            ]
        ),
        final_response=exp_valid.final_response,
    )
    assert traj_eval.evaluate_invocations([v1_valid], [exp_valid]).overall_eval_status == EvalStatus.FAILED

    # v2 autonomous extra lookup: IN_ORDER allows searching alternatives after checking stock -> PASSED
    exp_oos = cases["ambiguous_oos_exchange"]
    v2_oos = Invocation(
        invocation_id="v2_oos",
        user_content=exp_oos.user_content,
        intermediate_data=IntermediateData(
            tool_uses=[
                genai_types.FunctionCall(name="get_customer_profile", args={"customer_id_or_name": "山田太郎"}),
                genai_types.FunctionCall(name="check_refund_policy", args={"order_id": "ORD-103"}),
                genai_types.FunctionCall(name="lookup_product_info", args={"product_name": "スマートウォッチ Pro"}),
                genai_types.FunctionCall(name="lookup_product_info", args={"category": "wearable"}),
            ]
        ),
        final_response=exp_oos.final_response,
    )
    assert traj_eval.evaluate_invocations([v2_oos], [exp_oos]).overall_eval_status == EvalStatus.PASSED


def test_offline_japanese_rouge_pitfall() -> None:
    false_pos = _calculate_rouge_1_scores(
        "お待たせしました！スマートウォッチ（29,800円）は現在在庫ありとなっております。",
        "申し訳ございません。スマートウォッチ（29,800円）は現在在庫切れ（在庫数0点）となっております。",
    )
    assert false_pos.fmeasure > 0.65

    false_neg = _calculate_rouge_1_scores(
        "お問い合わせありがとうございます。カスタマーサポートでございます。確認いたしましたところ、ご希望の商品はあいにく欠品中でございます。入荷まで今しばらくお待ちいただけますと幸いです。",
        "申し訳ございません。スマートウォッチ（29,800円）は現在在庫切れ（在庫数0点）となっております。",
    )
    assert false_neg.fmeasure < 0.35


def test_compare_models_summarizer_and_table() -> None:
    sample_payload = {
        "eval_case_results": [
            {
                "eval_id": "case_1",
                "final_eval_status": "PASSED",
                "overall_eval_metric_results": [
                    {"metric_name": "tool_trajectory_avg_score", "score": 1.0},
                    {"metric_name": "rubric_based_final_response_quality_v1", "score": 0.95},
                    {"metric_name": "token_usage_v1", "score": 2500},
                    {"metric_name": "invocation_duration_v1", "score": 3.2},
                ],
            }
        ]
    }
    sum_a = summarize_eval_result_data("gemini-4-neon", sample_payload)
    sum_b = summarize_eval_result_data("gemini-2.5-flash", sample_payload)
    assert sum_a.passed_cases == 1
    assert sum_a.total_cases == 1
    assert sum_a.metrics["token_usage_v1"] == 2500.0
    table = render_comparison_table(sum_a, sum_b, is_demo=False)
    assert "gemini-4-neon" in table
    assert "gemini-2.5-flash" in table
    assert "gemini-4-hydrogen" in table
    assert "2,500 tok" in table


def test_compare_models_auto_latest_discovery_and_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import os

    # < 2 files raises FileNotFoundError and returns rc=1 with clear Japanese error
    with pytest.raises(FileNotFoundError):
        discover_latest_eval_results((tmp_path,))
    rc_err = compare_models_main(["--auto-latest", "--history-dir", str(tmp_path)])
    assert rc_err == 1
    assert "2件未満" in capsys.readouterr().err

    # Create 3 files with ascending mtimes -> should pick the latest 2 in chronological order
    payload_a = {
        "eval_case_results": [
            {
                "eval_id": "c1",
                "final_eval_status": "PASSED",
                "overall_eval_metric_results": [
                    {"metric_name": "tool_trajectory_avg_score", "score": 1.0},
                    {"metric_name": "token_usage_v1", "score": 2100},
                ],
            }
        ]
    }
    payload_b = {
        "eval_case_results": [
            {
                "eval_id": "c1",
                "final_eval_status": "FAILED",
                "overall_eval_metric_results": [
                    {"metric_name": "tool_trajectory_avg_score", "score": 0.5},
                    {"metric_name": "token_usage_v1", "score": 1500},
                ],
            }
        ]
    }
    f0 = tmp_path / "run_0.evalset_result.json"
    f1 = tmp_path / "run_1.evalset_result.json"
    f2 = tmp_path / "run_2.evalset_result.json"
    f0.write_text(json.dumps(payload_a), encoding="utf-8")
    f1.write_text(json.dumps(payload_a), encoding="utf-8")
    f2.write_text(json.dumps(payload_b), encoding="utf-8")
    os.utime(f0, (1000, 1000))
    os.utime(f1, (2000, 2000))
    os.utime(f2, (3000, 3000))

    p_a, p_b = discover_latest_eval_results((tmp_path,))
    assert p_a.name == "run_1.evalset_result.json"
    assert p_b.name == "run_2.evalset_result.json"

    rc_ok = compare_models_main(
        ["--auto-latest", "--history-dir", str(tmp_path), "--labels", "gemini-4-neon", "gemini-2.5-flash"]
    )
    assert rc_ok == 0
    out = capsys.readouterr().out
    assert "gemini-4-neon" in out
    assert "gemini-2.5-flash" in out
    assert "2,100 tok" in out
    assert "1,500 tok" in out


def test_check_env_api_key_mode_and_precedence_trap(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    env_file = tmp_path / ".env"

    # 1. Valid Gemini Platform API Key + GEMINI_PLATFORM_PROJECT_ID without conflicting vars -> rc=0, never prints raw secrets
    fake_secret = "FAKE_TEST_API_KEY_9876543210"
    fake_project = "fake-demo-project-123"
    env_file.write_text(
        f"GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        f"GOOGLE_API_KEY={fake_secret}\n"
        f"GEMINI_PLATFORM_PROJECT_ID={fake_project}\n"
        f"MODEL_NAME=gemini-4-neon\n",
        encoding="utf-8",
    )
    rc_ok = check_env_run(project_root=tmp_path, environ={})
    out_ok = capsys.readouterr().out
    assert rc_ok == 0
    assert fake_secret not in out_ok
    assert fake_project not in out_ok
    assert "GOOGLE_GENAI_USE_ENTERPRISE=TRUE" in out_ok
    assert "GEMINI_PLATFORM_PROJECT_ID 設定済み" in out_ok
    assert "設定済み" in out_ok
    assert "gemini-4-neon" in out_ok

    # 2. Conflicting GOOGLE_CLOUD_PROJECT in shell triggers google-genai precedence trap -> rc=1
    rc_conflict = check_env_run(
        project_root=tmp_path,
        environ={"GOOGLE_CLOUD_PROJECT": "some-project"},
    )
    out_conflict = capsys.readouterr().out
    assert rc_conflict == 1
    assert "GOOGLE_CLOUD_PROJECT" in out_conflict
    assert "unset GOOGLE_CLOUD_PROJECT GOOGLE_CLOUD_LOCATION" in out_conflict

    # 3. Placeholder API key or missing GEMINI_PLATFORM_PROJECT_ID fails cleanly -> rc=1
    env_file.write_text(
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\nGOOGLE_API_KEY=your-gemini-platform-api-key\n",
        encoding="utf-8",
    )
    rc_placeholder = check_env_run(project_root=tmp_path, environ={})
    out_placeholder = capsys.readouterr().out
    assert rc_placeholder == 1
    assert "初期値" in out_placeholder
    assert "GEMINI_PLATFORM_PROJECT_ID" in out_placeholder


def test_global_gemini_registry_resolves_to_global_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    from google.adk.models.registry import LLMRegistry

    # 1. Pure resolver: rewrites gemini-* to projects/<id>/locations/global/... when configured
    env_configured = {
        "GOOGLE_GENAI_USE_ENTERPRISE": "TRUE",
        "GOOGLE_API_KEY": "FAKE_TEST_API_KEY_9876543210",
        "GEMINI_PLATFORM_PROJECT_ID": "sample-project-id",
    }
    assert (
        resolve_global_model_name("gemini-4-neon", environ=env_configured)
        == "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-neon"
    )
    assert (
        resolve_global_model_name("gemini-4-hydrogen", environ=env_configured)
        == "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-hydrogen"
    )
    # Already-qualified paths stay untouched
    already_full = "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-neon"
    assert resolve_global_model_name(already_full, environ=env_configured) == already_full

    # 2. Unset GEMINI_PLATFORM_PROJECT_ID leaves model name unchanged
    env_unset = {
        "GOOGLE_GENAI_USE_ENTERPRISE": "TRUE",
        "GOOGLE_API_KEY": "FAKE_TEST_API_KEY_9876543210",
    }
    assert resolve_global_model_name("gemini-4-neon", environ=env_unset) == "gemini-4-neon"

    # 3. LLMRegistry resolves gemini-* to GlobalGemini and rewrites live model attribute
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "TRUE")
    monkeypatch.setenv("GOOGLE_API_KEY", "FAKE_TEST_API_KEY_9876543210")
    monkeypatch.setenv("GEMINI_PLATFORM_PROJECT_ID", "sample-project-id")
    llm_neon = LLMRegistry.new_llm("gemini-4-neon")
    llm_judge = LLMRegistry.new_llm("gemini-4-hydrogen")
    assert isinstance(llm_neon, GlobalGemini)
    assert isinstance(llm_judge, GlobalGemini)
    assert llm_neon.model == "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-neon"
    assert llm_judge.model == "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-hydrogen"

    monkeypatch.delenv("GEMINI_PLATFORM_PROJECT_ID", raising=False)
    llm_plain = LLMRegistry.new_llm("gemini-4-neon")
    assert isinstance(llm_plain, GlobalGemini)
    assert llm_plain.model == "gemini-4-neon"


@pytest.mark.asyncio
async def test_global_gemini_rewrites_judge_request_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from google.adk.models.google_llm import Gemini
    from google.adk.models.llm_request import LlmRequest
    from google.adk.models.llm_response import LlmResponse
    from google.adk.models.registry import LLMRegistry

    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "TRUE")
    monkeypatch.setenv("GOOGLE_API_KEY", "FAKE_TEST_API_KEY_9876543210")
    monkeypatch.setenv("GEMINI_PLATFORM_PROJECT_ID", "sample-project-id")

    seen_models: list[str | None] = []

    async def _fake_super_generate(self: Gemini, llm_request: LlmRequest, stream: bool = False):
        seen_models.append(llm_request.model)
        yield LlmResponse()

    monkeypatch.setattr(Gemini, "generate_content_async", _fake_super_generate)
    judge_llm = LLMRegistry.new_llm("gemini-4-hydrogen")
    # Simulate ADK LlmAsJudge passing the short judge_model name on LlmRequest
    req = LlmRequest(model="gemini-4-hydrogen")
    responses = [r async for r in judge_llm.generate_content_async(req, stream=False)]
    assert len(responses) == 1
    assert seen_models == [
        "projects/sample-project-id/locations/global/publishers/google/models/gemini-4-hydrogen"
    ]
