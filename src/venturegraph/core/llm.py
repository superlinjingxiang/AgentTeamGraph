"""Model-agnostic tiered LLM router built on LangChain init_chat_model with offline demo fallback."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from venturegraph.core.config import RuntimeSettings

logger = logging.getLogger(__name__)

ModelTier = Literal["fast", "reasoning", "worker"]
TModel = TypeVar("TModel", bound=BaseModel)


class ModelRouter:
    """Routes fast / reasoning / worker LLM calls across any LangChain-supported provider."""

    def __init__(self, settings: RuntimeSettings | None = None, force_demo: bool = False) -> None:
        self.settings = settings or RuntimeSettings()
        self.force_demo = force_demo
        self._cache: dict[ModelTier, Any] = {}

    @property
    def is_demo(self) -> bool:
        return self.force_demo or self.settings.is_demo_llm

    def model_name_for(self, tier: ModelTier) -> str:
        if tier == "fast":
            return self.settings.venture_fast_model
        if tier == "reasoning":
            return self.settings.venture_reasoning_model
        return self.settings.venture_worker_model

    def get_chat_model(self, tier: ModelTier) -> Any:
        if self.is_demo:
            return None
        if tier in self._cache:
            return self._cache[tier]

        model_spec = self.model_name_for(tier)
        kwargs: dict[str, Any] = {"temperature": 0.2 if tier != "reasoning" else 0.1}
        if model_spec.startswith("openai:") and self.settings.openai_base_url:
            kwargs["base_url"] = self.settings.openai_base_url

        model = init_chat_model(model_spec, **kwargs)
        self._cache[tier] = model
        return model

    async def structured_invoke(
        self,
        *,
        tier: ModelTier,
        schema: type[TModel],
        system_prompt: str,
        user_prompt: str,
        fallback_factory: Callable[[], TModel],
    ) -> TModel:
        """Invoke a structured LLM call, falling back cleanly to deterministic logic in demo mode."""
        if self.is_demo:
            return fallback_factory()

        try:
            model = self.get_chat_model(tier)
            structured = model.with_structured_output(schema)
            result = await structured.ainvoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
            )
            if isinstance(result, schema):
                return result
            return schema.model_validate(result)
        except Exception as exc:  # pragma: no cover - runtime provider safeguard
            logger.warning(
                "LLM structured_invoke failed on tier=%s (%s); falling back to heuristic output.",
                tier,
                exc,
            )
            return fallback_factory()

    async def chat_reply(
        self,
        *,
        tier: ModelTier,
        system_prompt: str,
        user_message: str,
        fallback_factory: Callable[[], str],
    ) -> str:
        """Generate a free-form conversational reply for the CEO War Room."""
        if self.is_demo:
            return fallback_factory()

        try:
            model = self.get_chat_model(tier)
            msg = await model.ainvoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_message)]
            )
            content = getattr(msg, "content", "")
            return content if isinstance(content, str) else str(content)
        except Exception as exc:  # pragma: no cover - runtime provider safeguard
            logger.warning("LLM chat_reply failed (%s); falling back to heuristic output.", exc)
            return fallback_factory()
