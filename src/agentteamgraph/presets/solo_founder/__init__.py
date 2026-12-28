"""Solo Founder official reference preset (migrated from AgentTeamGraph v0.1)."""

from __future__ import annotations

from pathlib import Path

from agentteamgraph.presets.solo_founder.guardrails import (
    FORBIDDEN_LIVE_TRADING_PATTERNS,
    QuantSafetyViolation,
    enforce_quant_safety_guardrail,
)
from agentteamgraph.presets.solo_founder.packs import (
    ContentMediaPack,
    OpportunityDiscoveryPack,
    QuantResearchPack,
    build_content_media_subgraph,
    build_opportunity_discovery_subgraph,
    build_quant_research_subgraph,
)

PRESET_YAML_PATH: Path = Path(__file__).resolve().parent / "preset.yaml"

__all__ = [
    "ContentMediaPack",
    "FORBIDDEN_LIVE_TRADING_PATTERNS",
    "OpportunityDiscoveryPack",
    "PRESET_YAML_PATH",
    "QuantResearchPack",
    "QuantSafetyViolation",
    "build_content_media_subgraph",
    "build_opportunity_discovery_subgraph",
    "build_quant_research_subgraph",
    "enforce_quant_safety_guardrail",
]
