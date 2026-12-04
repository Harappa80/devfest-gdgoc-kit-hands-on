"""Gemini Platform (Express Mode API Key) 向けに `locations/global` へ自動ルーティングする ADK 拡張。

`GOOGLE_GENAI_USE_ENTERPRISE=TRUE`・`GOOGLE_API_KEY`・`GEMINI_PLATFORM_PROJECT_ID` が設定されている場合、
短縮モデル名（例: `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-2.5-flash`）を
`projects/{GEMINI_PLATFORM_PROJECT_ID}/locations/global/publishers/google/models/{model}` へ自動変換します。

これにより、7 つの評価設定 JSON ファイルをプロジェクト ID で汚すことなく、
エージェント生成モデルと固定 Judge モデル（`gemini-4-hydrogen`）の両方を
`gcloud` / ADC 不要のまま `locations/global` で実行できます。
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from typing import Any

from dotenv import load_dotenv
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.models.registry import LLMRegistry
from google.adk.utils.env_utils import is_enterprise_mode_enabled

load_dotenv()

PLACEHOLDER_PREFIXES = ("your-", "your_", "<", "replace-", "changeme", "dummy", "ここに")


def _is_configured_value(value: str | None) -> bool:
    if not value:
        return False
    low = value.strip().lower()
    if not low:
        return False
    return not any(low.startswith(prefix) for prefix in PLACEHOLDER_PREFIXES)


def resolve_global_model_name(model: str, environ: dict[str, str] | None = None) -> str:
    """API Key + GEMINI_PLATFORM_PROJECT_ID 利用時に短縮 Gemini モデル名を global パスへ解決する。"""
    if not model.startswith("gemini-"):
        return model

    env = os.environ if environ is None else environ
    if environ is None:
        enterprise_enabled = is_enterprise_mode_enabled()
    else:
        enterprise_enabled = env.get("GOOGLE_GENAI_USE_ENTERPRISE", "").strip().lower() in {"1", "true"}

    api_key = env.get("GOOGLE_API_KEY") or env.get("GEMINI_API_KEY")
    project_id = (env.get("GEMINI_PLATFORM_PROJECT_ID") or "").strip()

    if enterprise_enabled and _is_configured_value(api_key) and _is_configured_value(project_id):
        return f"projects/{project_id}/locations/global/publishers/google/models/{model}"
    return model


class GlobalGemini(Gemini):
    """Gemini Platform Express Mode API Key で `locations/global` を利用するための Gemini サブクラス。"""

    @classmethod
    def supported_models(cls) -> list[str]:
        return [r"gemini-.*"]

    def model_post_init(self, __context: Any) -> None:
        super().model_post_init(__context)
        resolved = resolve_global_model_name(self.model)
        if resolved != self.model:
            self.model = resolved

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        # LlmAsJudge / HallucinationsV1Evaluator pass the short judge_model inside llm_request.model;
        # rewrite it here too so all Judges automatically route to locations/global.
        if llm_request.model:
            llm_request.model = resolve_global_model_name(llm_request.model)
        async for response in super().generate_content_async(llm_request, stream=stream):
            yield response


def register_global_gemini() -> None:
    """ADK の LLMRegistry に GlobalGemini を登録し、モデル解決キャッシュをクリアする。"""
    LLMRegistry.register(GlobalGemini)
    LLMRegistry.resolve.cache_clear()


register_global_gemini()
