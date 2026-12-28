"""Shared state and protocol for pluggable LangGraph Track Packs."""

from __future__ import annotations

from typing import Any, Protocol, TypedDict

from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.schemas import (
    PortfolioConfig,
    RepoTelemetry,
    RevenueGoal,
    TrackConfig,
    TrackDiagnosis,
    WorkOrder,
)


class TrackPackState(TypedDict, total=False):
    track: TrackConfig
    portfolio: PortfolioConfig
    repos: list[RepoTelemetry]
    north_star: RevenueGoal
    weekly_hours_budget: float
    focus_instruction: str
    audit_notes: list[str]
    diagnosis: TrackDiagnosis
    work_orders: list[WorkOrder]


class TrackPack(Protocol):
    pack_id: str
    display_name: str
    description: str

    def build_subgraph(self, router: ModelRouter | None = None) -> Any: ...
