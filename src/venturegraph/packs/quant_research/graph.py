"""Quant Research Pack: spec/TASKS.md auditor and disciplined backtest planner with hard live-trading guardrails."""

from __future__ import annotations

import json
from typing import Any

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from venturegraph.core.llm import ModelRouter
from venturegraph.core.schemas import (
    AdapterType,
    LifecycleStage,
    RepoTelemetry,
    RiskLevel,
    TrackConfig,
    TrackDiagnosis,
    WorkOrder,
)
from venturegraph.packs.base import TrackPackState

FORBIDDEN_LIVE_TRADING_PATTERNS = (
    "place_live_order",
    "submit_live_order",
    "execute_live_trade",
    "auto_trade_live",
    "broker_api_execute",
    "实盘自动下单",
    "自动实盘交易",
    "自动买入实盘",
    "自动卖出实盘",
    "live_broker_order",
)


class QuantSafetyViolation(ValueError):
    """Raised when a work order attempts to dispatch live automated trade execution."""


def enforce_quant_safety_guardrail(work_orders: list[WorkOrder]) -> list[WorkOrder]:
    """Hard architectural guardrail: reject any work order attempting live automated trading."""
    for wo in work_orders:
        haystack = " ".join(
            [
                wo.title,
                wo.objective,
                wo.rationale,
                json.dumps(wo.payload, ensure_ascii=False),
            ]
        ).lower()
        for token in FORBIDDEN_LIVE_TRADING_PATTERNS:
            if token in haystack:
                raise QuantSafetyViolation(
                    f"Blocked unsafe quant work order `{wo.id}`: matched forbidden live-execution token `{token}`. "
                    "VentureGraph quant_research pack is strictly limited to research, backtest hygiene, and paper-trading review."
                )
    return work_orders


class _QuantPackLLMOutput(BaseModel):
    stage: LifecycleStage
    health_score: int = Field(ge=0, le=100)
    cashflow_proximity_score: int = Field(ge=0, le=100)
    bottleneck: str
    revenue_thesis: str
    key_findings: list[str]
    immediate_focus: list[str]
    next_coding_title: str
    next_coding_objective: str
    coding_steps: list[str]
    coding_acceptance: list[str]


def _heuristic_quant_output(
    track: TrackConfig,
    repos: list[RepoTelemetry],
    audit_notes: list[str],
) -> _QuantPackLLMOutput:
    primary = repos[0] if repos else None
    backlog = primary.backlog if primary else None
    has_spec = bool(primary and (primary.has_agents_md or primary.has_tasks_md))

    if backlog and backlog.next_task_title:
        task_label = (
            f"{backlog.next_task_id} — {backlog.next_task_title}"
            if backlog.next_task_id
            else backlog.next_task_title
        )
        next_title = f"Implement next spec milestone: {task_label}"
        next_obj = (
            f"Follow AGENTS.md / PLANS.md strictly to implement ONLY `{task_label}` "
            f"(current backlog progress: {backlog.completed}/{backlog.total}, {backlog.completion_pct}%), "
            "with full deterministic tests and zero look-ahead bias."
        )
    else:
        next_title = "Establish walk-forward backtest & paper-trading validation baseline"
        next_obj = (
            "Add reproducible out-of-sample walk-forward evaluation, transaction-cost/slippage modeling, "
            "and a paper-trading journal before considering any live capital deployment."
        )

    completion_pct = backlog.completion_pct if backlog else 0.0
    stage = LifecycleStage.VALIDATION if completion_pct >= 60 else LifecycleStage.MVP
    health = 82 if has_spec else 60
    # Quant requires rigorous out-of-sample verification before reliable monthly income
    cashflow = 52 if completion_pct >= 60 else 38

    findings = list(audit_notes)
    if has_spec:
        findings.append(
            "Repository follows spec-driven `AGENTS.md` / `TASKS.md` discipline — ideal for clean delegated coding work orders."
        )
    if backlog and backlog.blocked > 0:
        findings.append(
            f"Detected {backlog.blocked} blocked task(s): {', '.join(backlog.blocked_items[:3])}."
        )

    return _QuantPackLLMOutput(
        stage=stage,
        health_score=health,
        cashflow_proximity_score=cashflow,
        bottleneck=(
            "Bridging from core data/platform engineering to reproducible out-of-sample backtest & 30-day paper-trading validation "
            "(avoiding infinite infra buildout without validated alpha signals)."
        ),
        revenue_thesis=(
            track.monetization_model
            or "Generate disciplined risk-adjusted returns via out-of-sample verified strategies (research & paper validation only inside VentureGraph)."
        ),
        key_findings=findings[:5],
        immediate_focus=[
            "Advance exactly ONE unblocked `TASKS.md` milestone per agent sprint with strict tests.",
            "Enforce out-of-sample walk-forward, fee/slippage, and survivorship-bias checks.",
            "Keep live capital deployment strictly outside automated agent execution until 30+ trading days of paper validation pass.",
        ],
        next_coding_title=next_title,
        next_coding_objective=next_obj,
        coding_steps=[
            "Read `AGENTS.md`, `TASKS.md`, and referenced design specs in the quant repository.",
            "Write/update failing contract and bias-prevention unit tests first.",
            "Implement only the scoped task with deterministic fixtures and typed errors.",
            "Run `ruff`, `mypy`, and `pytest`, then update `TASKS.md` completion evidence.",
        ],
        coding_acceptance=[
            "All existing and new unit/contract tests pass (`pytest`).",
            "Lint and static type checks (`ruff`, `mypy`) pass cleanly.",
            "No live broker credentials or live order execution code introduced.",
            "`TASKS.md` updated with verification evidence.",
        ],
    )


def build_quant_research_subgraph(router: ModelRouter | None = None) -> Any:
    llm_router = router or ModelRouter()

    async def audit_quant_repos(state: TrackPackState) -> dict:
        repos = state.get("repos", [])
        notes: list[str] = []
        for r in repos:
            if r.scan_error:
                notes.append(f"`{r.repo_name}` scan warning: {r.scan_error}")
                continue
            b = r.backlog
            if b.total > 0:
                notes.append(
                    f"`{r.repo_name}` backlog ({b.source_file}): {b.completed}/{b.total} done ({b.completion_pct}%), "
                    f"next={b.next_task_id or ''} {b.next_task_title or 'none'}."
                )
            else:
                notes.append(
                    f"`{r.repo_name}` ({r.primary_language or 'Python'}): signals={', '.join(r.detected_signals) or 'baseline'}."
                )
        return {"audit_notes": notes}

    async def synthesize_quant_plan(state: TrackPackState) -> dict:
        track = state["track"]
        repos = state.get("repos", [])
        audit_notes = state.get("audit_notes", [])
        portfolio = state.get("portfolio")
        focus = state.get("focus_instruction", "")

        system_prompt = (
            "You are the VentureGraph Quant Research & Engineering Discipline Agent. "
            "Audit spec-driven quant repos, prioritize verifiable backtest integrity and paper-trading readiness, "
            "and NEVER suggest automated live order placement."
        )
        repo_blob = "\n".join(
            f"- {r.repo_name}: backlog={r.backlog.model_dump()}, signals={r.detected_signals}, plan={r.plan_excerpt[:300]}"
            for r in repos
        )
        user_prompt = (
            f"Track: {track.name} (target={track.target_monthly_revenue}/mo, current={track.current_monthly_revenue}/mo)\n"
            f"Focus: {focus}\nRepos:\n{repo_blob}\n"
            "Output a concise diagnosis and ONE crisp spec-aligned coding sprint work order."
        )

        out = await llm_router.structured_invoke(
            tier="reasoning",
            schema=_QuantPackLLMOutput,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            fallback_factory=lambda: _heuristic_quant_output(track, repos, audit_notes),
        )

        diagnosis = TrackDiagnosis(
            track_id=track.id,
            track_name=track.name,
            pack="quant_research",
            stage=out.stage,
            health_score=out.health_score,
            cashflow_proximity_score=out.cashflow_proximity_score,
            recommended_weekly_hours=track.weekly_hours_cap,
            bottleneck=out.bottleneck,
            revenue_thesis=out.revenue_thesis,
            key_findings=out.key_findings,
            immediate_focus=out.immediate_focus,
        )

        primary_repo = (
            repos[0].repo_name if repos else (track.repos[0].name if track.repos else track.id)
        )
        coding_adapter = (
            portfolio.adapters.default_coding_adapter if portfolio else AdapterType.EXECPLAN_EXPORT
        )

        work_orders = [
            WorkOrder(
                track_id=track.id,
                repo_name=primary_repo,
                title=out.next_coding_title,
                objective=out.next_coding_objective,
                rationale=out.bottleneck,
                expected_revenue_impact="Advances platform toward verified paper-trading signal readiness.",
                effort_hours=round(min(4.0, max(2.0, track.weekly_hours_cap * 0.55)), 1),
                adapter_type=coding_adapter,
                risk_level=RiskLevel.WRITE_LOW
                if coding_adapter == AdapterType.EXECPLAN_EXPORT
                else RiskLevel.WRITE_HIGH,
                payload={
                    "owner": portfolio.github.owner if portfolio else "",
                    "labels": ["venturegraph-dispatched", "quant-spec"],
                    "context_files": ["AGENTS.md", "PLANS.md", "TASKS.md", "README.md"],
                    "steps": out.coding_steps,
                    "safety_policy": "research_and_paper_only_no_live_orders",
                },
                acceptance_criteria=out.coding_acceptance,
                created_by_pack="quant_research",
            )
        ]

        enforce_quant_safety_guardrail(work_orders)
        return {"diagnosis": diagnosis, "work_orders": work_orders}

    builder = StateGraph(TrackPackState)
    builder.add_node("audit_quant_repos", audit_quant_repos)
    builder.add_node("synthesize_quant_plan", synthesize_quant_plan)
    builder.add_edge(START, "audit_quant_repos")
    builder.add_edge("audit_quant_repos", "synthesize_quant_plan")
    builder.add_edge("synthesize_quant_plan", END)
    return builder.compile()


class QuantResearchPack:
    pack_id = "quant_research"
    display_name = "Quant & Financial R&D Pack"
    description = "Audits spec-driven quant repositories, backtest hygiene, and paper-trading milestones with hard live-order guardrails."

    def build_subgraph(self, router: ModelRouter | None = None) -> Any:
        return build_quant_research_subgraph(router=router)


# Export compiled graph for `langgraph.json` / LangSmith Studio
graph = build_quant_research_subgraph()
