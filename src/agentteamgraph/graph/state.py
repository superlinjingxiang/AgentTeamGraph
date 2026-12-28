"""LangGraph State definition for the AgentTeamGraph CEO Multi-Agent Orchestrator."""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from agentteamgraph.core.schemas import (
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    ApprovalDecision,
    DispatchResult,
    EvaluationVerdict,
    ExecutivePlan,
    MissionSpec,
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


def _merge_agents(
    existing: dict[str, AgentSpec] | None,
    incoming: dict[str, AgentSpec] | None,
) -> dict[str, AgentSpec]:
    merged = dict(existing or {})
    if incoming:
        merged.update(incoming)
    return merged


class MissionGraphState(TypedDict, total=False):
    mission: MissionSpec
    thread_id: str
    plan_id: str
    round_index: int
    demo_mode: bool
    dry_run: bool
    instruction: str

    telemetry: list[RepoTelemetry]
    agents_by_id: Annotated[dict[str, AgentSpec], _merge_agents]
    pending_spawns: list[AgentSpec]
    active_assignments: list[AgentAssignment]

    all_feedbacks: Annotated[list[AgentFeedback], operator.add]
    verdicts: Annotated[list[EvaluationVerdict], operator.add]

    work_orders: list[WorkOrder]
    approval_decisions: list[ApprovalDecision]
    dispatch_results: list[DispatchResult]

    executive_plan: ExecutivePlan | None
    report_path: str
    node_trace: Annotated[list[str], operator.add]
