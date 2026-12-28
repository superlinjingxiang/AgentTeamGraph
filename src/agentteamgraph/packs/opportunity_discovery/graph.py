"""Backward-compatible re-export shim for Opportunity Discovery Pack."""

from __future__ import annotations

from agentteamgraph.presets.solo_founder.packs.opportunity_discovery.graph import (
    OpportunityDiscoveryPack,
    _DiscoveryPackLLMOutput,
    _heuristic_discovery_output,
    build_opportunity_discovery_subgraph,
    graph,
)

__all__ = [
    "OpportunityDiscoveryPack",
    "_DiscoveryPackLLMOutput",
    "_heuristic_discovery_output",
    "build_opportunity_discovery_subgraph",
    "graph",
]
