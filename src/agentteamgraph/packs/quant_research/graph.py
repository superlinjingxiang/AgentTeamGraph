"""Backward-compatible re-export shim for Quant Research Pack and safety guardrails."""

from __future__ import annotations

from agentteamgraph.presets.solo_founder.guardrails import (
    FORBIDDEN_LIVE_TRADING_PATTERNS,
    QuantSafetyViolation,
    enforce_quant_safety_guardrail,
)
from agentteamgraph.presets.solo_founder.packs.quant_research.graph import (
    QuantResearchPack,
    _heuristic_quant_output,
    _QuantPackLLMOutput,
    build_quant_research_subgraph,
    graph,
)

__all__ = [
    "FORBIDDEN_LIVE_TRADING_PATTERNS",
    "QuantResearchPack",
    "QuantSafetyViolation",
    "_QuantPackLLMOutput",
    "_heuristic_quant_output",
    "build_quant_research_subgraph",
    "enforce_quant_safety_guardrail",
    "graph",
]
