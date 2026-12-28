"""Registry of pluggable TrackPack implementations (re-exporting Solo Founder preset packs)."""

from __future__ import annotations

from agentteamgraph.packs.base import TrackPack
from agentteamgraph.presets.solo_founder.packs.content_media.graph import ContentMediaPack
from agentteamgraph.presets.solo_founder.packs.opportunity_discovery.graph import (
    OpportunityDiscoveryPack,
)
from agentteamgraph.presets.solo_founder.packs.quant_research.graph import QuantResearchPack


class PackRegistry:
    def __init__(self) -> None:
        self._packs: dict[str, TrackPack] = {}
        self.register(ContentMediaPack())
        self.register(QuantResearchPack())
        self.register(OpportunityDiscoveryPack())

    def register(self, pack: TrackPack) -> None:
        self._packs[pack.pack_id] = pack

    def get(self, pack_id: str) -> TrackPack:
        if pack_id in self._packs:
            return self._packs[pack_id]
        # Fallback cleanly to OpportunityDiscoveryPack for custom/unmapped track packs
        return self._packs["opportunity_discovery"]

    def list_packs(self) -> list[dict[str, str]]:
        return [
            {
                "pack_id": p.pack_id,
                "display_name": p.display_name,
                "description": p.description,
            }
            for p in self._packs.values()
        ]


__all__ = ["PackRegistry"]
