"""Pluggable Guardrail base class and registry decoupling core graphs from domain presets."""

from __future__ import annotations

import importlib
from abc import ABC, abstractmethod
from collections.abc import Callable

from agentteamgraph.core.policy import GuardrailHook
from agentteamgraph.core.schemas import AgentSpec, MissionSpec, WorkOrder


class BaseGuardrail(ABC):
    """Base class for domain-scoped WorkOrder guardrails registered with GuardrailRegistry."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique guardrail identifier."""

    def applies_to(
        self,
        work_order: WorkOrder,
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> bool:
        """Return True if this guardrail should inspect `work_order`."""
        return True

    @abstractmethod
    def check_work_orders(
        self,
        work_orders: list[WorkOrder],
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> list[WorkOrder]:
        """Validate matching work orders or raise a domain violation exception."""

    def validate_work_orders(
        self,
        work_orders: list[WorkOrder],
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> list[WorkOrder]:
        matching = [wo for wo in work_orders if self.applies_to(wo, mission=mission, agent=agent)]
        if not matching:
            return list(work_orders)
        self.check_work_orders(matching, mission=mission, agent=agent)
        return list(work_orders)


class CallableGuardrailAdapter(BaseGuardrail):
    """Wraps a plain `Callable[[list[WorkOrder]], list[WorkOrder]]` into a `BaseGuardrail`."""

    def __init__(
        self,
        name: str,
        fn: Callable[[list[WorkOrder]], list[WorkOrder]],
        *,
        predicate: Callable[[WorkOrder, MissionSpec | None, AgentSpec | None], bool] | None = None,
    ) -> None:
        self._name = name
        self._fn = fn
        self._predicate = predicate

    @property
    def name(self) -> str:
        return self._name

    def applies_to(
        self,
        work_order: WorkOrder,
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> bool:
        if self._predicate is None:
            return True
        return self._predicate(work_order, mission, agent)

    def check_work_orders(
        self,
        work_orders: list[WorkOrder],
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> list[WorkOrder]:
        return self._fn(work_orders)


class GuardrailRegistry:
    """Central registry decoupling orchestrator graphs from concrete preset guardrail imports."""

    def __init__(self) -> None:
        self._hooks: dict[str, GuardrailHook] = {}

    def register(self, guardrail_id: str, hook: GuardrailHook) -> None:
        self._hooks[guardrail_id] = hook

    def get(self, guardrail_id: str) -> GuardrailHook | None:
        return self._hooks.get(guardrail_id)

    def resolve(self, reference: str) -> GuardrailHook | None:
        """Resolve a registered guardrail ID or dotted callable path (`module:func` or `module.func`)."""
        cleaned = reference.strip()
        if not cleaned:
            return None
        if cleaned in self._hooks:
            return self._hooks[cleaned]

        # Support preset YAML references like `agentteamgraph.presets.solo_founder.guardrails:enforce_quant_safety_guardrail`
        module_path = ""
        attr_name = ""
        if ":" in cleaned:
            module_path, _, attr_name = cleaned.partition(":")
        elif "." in cleaned:
            module_path, _, attr_name = cleaned.rpartition(".")

        if module_path.startswith("agentteamgraph.") and attr_name:
            mod = importlib.import_module(module_path)
            target = getattr(mod, attr_name, None)
            if isinstance(target, GuardrailHook):
                return target
            if callable(target):
                return CallableGuardrailAdapter(cleaned, target)
        return None

    def resolve_for_mission(self, mission: MissionSpec | None) -> list[GuardrailHook]:
        """Collect all deduplicated guardrails declared for a mission / preset."""
        if mission is None:
            return []
        refs: list[str] = []
        raw_preset_guardrails = mission.metadata.get("preset_guardrails")
        if isinstance(raw_preset_guardrails, list):
            refs.extend(str(item) for item in raw_preset_guardrails if str(item).strip())
        if mission.preset == "solo_founder":
            refs.append("quant_safety")

        resolved: list[GuardrailHook] = []
        seen: set[str] = set()
        for ref in refs:
            hook = self.resolve(ref)
            if hook is not None and hook.name not in seen:
                seen.add(hook.name)
                resolved.append(hook)
        return resolved


def build_default_guardrail_registry() -> GuardrailRegistry:
    """Create the default registry with lazy resolution for built-in preset guardrails."""
    registry = GuardrailRegistry()

    def _quant_predicate(
        wo: WorkOrder,
        mission: MissionSpec | None,
        _agent: AgentSpec | None,
    ) -> bool:
        return wo.created_by_pack == "quant_research" or (
            mission is not None and mission.preset == "solo_founder"
        )

    def _lazy_quant_check(orders: list[WorkOrder]) -> list[WorkOrder]:
        mod = importlib.import_module("agentteamgraph.presets.solo_founder.guardrails")
        return mod.enforce_quant_safety_guardrail(orders)  # type: ignore[no-any-return]

    quant_hook = CallableGuardrailAdapter(
        "quant_safety",
        _lazy_quant_check,
        predicate=_quant_predicate,
    )
    registry.register("quant_safety", quant_hook)
    registry.register(
        "agentteamgraph.presets.solo_founder.guardrails:enforce_quant_safety_guardrail",
        quant_hook,
    )
    registry.register(
        "agentteamgraph.presets.solo_founder.guardrails.enforce_quant_safety_guardrail",
        quant_hook,
    )
    return registry


__all__ = [
    "BaseGuardrail",
    "CallableGuardrailAdapter",
    "GuardrailRegistry",
    "build_default_guardrail_registry",
]
