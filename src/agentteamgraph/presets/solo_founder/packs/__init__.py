"""Migrated v0.1 vertical track specialist LangGraph packs for the Solo Founder preset."""

from __future__ import annotations

from agentteamgraph.presets.solo_founder.packs.content_media.graph import (
    ContentMediaPack,
    build_content_media_subgraph,
)
from agentteamgraph.presets.solo_founder.packs.opportunity_discovery.graph import (
    OpportunityDiscoveryPack,
    build_opportunity_discovery_subgraph,
)
from agentteamgraph.presets.solo_founder.packs.quant_research.graph import (
    QuantResearchPack,
    build_quant_research_subgraph,
)

__all__ = [
    "ContentMediaPack",
    "OpportunityDiscoveryPack",
    "QuantResearchPack",
    "build_content_media_subgraph",
    "build_opportunity_discovery_subgraph",
    "build_quant_research_subgraph",
]
