"""LangGraph State definition for the VentureGraph CEO Multi-Agent Orchestrator."""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from venturegraph.core.schemas import (
    ApprovalDecision,
    DispatchResult,
    ExecutivePlan,
    PortfolioConfig,
    RepoTelemetry,
    TrackDiagnosis,
    WorkOrder,
)


class PortfolioGraphState(TypedDict, total=False):
    portfolio: PortfolioConfig
    thread_id: str
    plan_id: str
    focus_track: str | None
    focus_instruction: str
    demo_mode: bool
    dry_run: bool

    telemetry: list[RepoTelemetry]
    revenue_by_track: dict[str, float]
    strategic_verdict: str
    weekly_time_allocation: dict[str, float]

    # Fan-out / Map-Reduce reducers populated by parallel Send() specialist subgraphs
    diagnoses: Annotated[list[TrackDiagnosis], operator.add]
    raw_work_orders: Annotated[list[WorkOrder], operator.add]

    # Synthesized and HITL-managed execution artifacts
    work_orders: list[WorkOrder]
    approval_decisions: list[ApprovalDecision]
    dispatch_results: list[DispatchResult]
    executive_plan: ExecutivePlan | None
    node_trace: Annotated[list[str], operator.add]
