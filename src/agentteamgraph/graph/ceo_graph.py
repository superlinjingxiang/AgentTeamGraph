"""Core AgentTeamGraph CEO LangGraph StateGraph with parallel Send() fan-out and native interrupt() HITL."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt
from pydantic import BaseModel

from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.core.config import RuntimeSettings, load_portfolio_config
from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.schemas import (
    ApprovalAction,
    ApprovalDecision,
    DispatchResult,
    ExecutivePlan,
    PendingApprovalPayload,
    PortfolioConfig,
    RepoTelemetry,
    TrackDiagnosis,
    WorkOrder,
    WorkOrderStatus,
    new_id,
)
from agentteamgraph.graph.state import PortfolioGraphState
from agentteamgraph.packs.quant_research.graph import enforce_quant_safety_guardrail
from agentteamgraph.packs.registry import PackRegistry
from agentteamgraph.scanners.github_scanner import PortfolioScanner


class _StrategicVerdictOutput(BaseModel):
    strategic_verdict: str
    allocation_rationale: str


def _compute_time_allocation(
    portfolio: PortfolioConfig,
    telemetry: list[RepoTelemetry],
) -> dict[str, float]:
    """Allocate weekly hours biased toward tracks closest to revenue while respecting track caps."""
    if not portfolio.tracks:
        return {}

    budget = portfolio.weekly_hours_budget
    weights: dict[str, float] = {}
    for track in portfolio.tracks:
        track_repos = [r for r in telemetry if r.track_id == track.id]
        has_paid = any("active_paid_validation" in r.detected_signals for r in track_repos)
        has_seo_launch = any("seo_monetization_ready" in r.detected_signals for r in track_repos)
        weight = max(1.0, (6 - min(track.priority, 5)) * 1.4)
        if track.current_monthly_revenue > 0:
            weight += 1.5
        if has_paid:
            weight += 1.5
        if has_seo_launch:
            weight += 0.8
        weights[track.id] = weight

    total_w = sum(weights.values()) or 1.0
    allocated: dict[str, float] = {}
    remaining = budget
    for track in portfolio.tracks:
        raw_h = round(budget * (weights[track.id] / total_w), 1)
        capped = min(track.weekly_hours_cap, raw_h, remaining)
        allocated[track.id] = max(1.0, round(capped, 1))
        remaining = max(0.0, round(remaining - allocated[track.id], 1))
    return allocated


def _heuristic_verdict(
    portfolio: PortfolioConfig,
    telemetry: list[RepoTelemetry],
    allocation: dict[str, float],
) -> _StrategicVerdictOutput:
    ns = portfolio.north_star
    stalled = [r.repo_name for r in telemetry if "stalled_over_21d" in r.detected_signals]
    unlaunched = [
        r.repo_name for r in telemetry if "unlaunched_preview_bottleneck" in r.detected_signals
    ]
    top_track = max(allocation.items(), key=lambda kv: kv[1])[0] if allocation else "primary"

    notes = [
        f"Current MRR is {ns.current_monthly_revenue:,.0f} {ns.currency} against the {ns.target_monthly_revenue:,.0f} {ns.currency}/mo North Star "
        f"({ns.progress_pct}% complete; gap={ns.gap_monthly_revenue:,.0f} {ns.currency}/mo).",
        f"Concentrate the largest weekly focus block on `{top_track}` to pull forward direct cashflow validation before adding new infrastructure.",
    ]
    if unlaunched:
        notes.append(
            f"Quick win detected: {', '.join(f'`{n}`' for n in unlaunched)} already have MVP/SEO foundations but remain in preview/noindex state."
        )
    if stalled:
        notes.append(
            f"Stall warning (>21d inactive): {', '.join(f'`{n}`' for n in stalled)} — either dispatch ONE scoped agent sprint or consciously pause."
        )

    return _StrategicVerdictOutput(
        strategic_verdict=" ".join(notes),
        allocation_rationale=f"Weekly {portfolio.weekly_hours_budget}h budget allocated by cashflow proximity and track caps.",
    )


def _normalize_resume_decisions(
    raw_resume: Any,
    work_orders: list[WorkOrder],
) -> list[ApprovalDecision]:
    """Accept flexible Command(resume=...) shapes: 'approve_all', 'reject_all', dict, or list of decisions."""
    if raw_resume == "approve_all":
        return [
            ApprovalDecision(
                work_order_id=wo.id, action=ApprovalAction.APPROVE, reviewer_note="Approved all"
            )
            for wo in work_orders
        ]
    if raw_resume == "reject_all":
        return [
            ApprovalDecision(
                work_order_id=wo.id, action=ApprovalAction.REJECT, reviewer_note="Rejected all"
            )
            for wo in work_orders
        ]

    items: list[Any] = []
    if isinstance(raw_resume, dict):
        if "decisions" in raw_resume and isinstance(raw_resume["decisions"], list):
            items = raw_resume["decisions"]
        elif "action" in raw_resume:
            act = ApprovalAction(raw_resume["action"])
            note = str(raw_resume.get("reviewer_note", ""))
            return [
                ApprovalDecision(work_order_id=wo.id, action=act, reviewer_note=note)
                for wo in work_orders
            ]
    elif isinstance(raw_resume, list):
        items = raw_resume

    parsed: dict[str, ApprovalDecision] = {}
    for entry in items:
        decision = (
            entry if isinstance(entry, ApprovalDecision) else ApprovalDecision.model_validate(entry)
        )
        parsed[decision.work_order_id] = decision

    # Any omitted work order defaults safely to REJECT (fail-closed HITL!)
    final: list[ApprovalDecision] = []
    for wo in work_orders:
        if wo.id in parsed:
            final.append(parsed[wo.id])
        else:
            final.append(
                ApprovalDecision(
                    work_order_id=wo.id,
                    action=ApprovalAction.REJECT,
                    reviewer_note="Not explicitly approved; fail-closed default.",
                )
            )
    return final


def _render_executive_brief(
    portfolio: PortfolioConfig,
    plan: ExecutivePlan,
    dispatch_results: list[DispatchResult],
) -> str:
    ns = portfolio.north_star
    lines = [
        f"# AgentTeamGraph Executive Brief ({plan.plan_id})",
        "",
        f"- **Founder**: {portfolio.founder_name}",
        f"- **North Star**: `{ns.current_monthly_revenue:,.0f} / {ns.target_monthly_revenue:,.0f} {ns.currency}/month` ({ns.progress_pct}%)",
        f"- **Weekly Time Budget**: `{portfolio.weekly_hours_budget}h`",
        "",
        "## Strategic Verdict",
        "",
        plan.strategic_verdict,
        "",
        "## Track Diagnoses & Weekly Hours",
        "",
        "| Track | Pack | Stage | Health | Cashflow Proximity | Hours/wk | Primary Bottleneck |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
    ]
    for d in plan.diagnoses:
        hrs = plan.weekly_time_allocation.get(d.track_id, d.recommended_weekly_hours)
        lines.append(
            f"| {d.track_name} | `{d.pack}` | `{d.stage.value}` | {d.health_score}/100 | "
            f"{d.cashflow_proximity_score}/100 | {hrs}h | {d.bottleneck} |"
        )

    lines.extend(["", "## Prioritized Work Orders", ""])
    res_map = {r.work_order_id: r for r in dispatch_results}
    for wo in plan.work_orders:
        res = res_map.get(wo.id)
        status_note = f"`{wo.status.value}`"
        if res and res.artifact_path:
            status_note += f" -> artifact: `{res.artifact_path}`"
        if res and res.external_url:
            status_note += f" -> url: {res.external_url}"
        lines.extend(
            [
                f"### #{wo.priority_rank} [{wo.track_id}] {wo.title}",
                f"- **Repo**: `{wo.repo_name}` | **Adapter**: `{wo.adapter_type.value}` | **Effort**: `{wo.effort_hours}h` | **Status**: {status_note}",
                f"- **Objective**: {wo.objective}",
                f"- **Expected Revenue Impact**: {wo.expected_revenue_impact}",
                "",
            ]
        )
    return "\n".join(lines)


def build_ceo_graph(
    *,
    settings: RuntimeSettings | None = None,
    checkpointer: Any = None,
    force_demo: bool = False,
    artifacts_dir: Path | None = None,
) -> Any:
    """Compile the main AgentTeamGraph CEO LangGraph StateGraph."""
    cfg_settings = settings or RuntimeSettings()
    router = ModelRouter(settings=cfg_settings, force_demo=force_demo)
    pack_registry = PackRegistry()
    adapter_registry = AdapterRegistry(settings=cfg_settings)
    out_artifacts_dir = artifacts_dir or cfg_settings.artifacts_dir()

    async def load_portfolio_context(state: PortfolioGraphState) -> dict[str, Any]:
        demo_mode = bool(state.get("demo_mode", force_demo))
        portfolio = state.get("portfolio")
        if portfolio is None:
            portfolio, _ = load_portfolio_config(settings=cfg_settings, demo=demo_mode)

        # Merge live revenue ledger totals if supplied
        rev_map = state.get("revenue_by_track") or {}
        if rev_map:
            updated_tracks = []
            total_rev = 0.0
            for t in portfolio.tracks:
                val = rev_map.get(t.id, t.current_monthly_revenue)
                updated_tracks.append(
                    t.model_copy(update={"current_monthly_revenue": max(0.0, val)})
                )
                total_rev += max(0.0, val)
            portfolio = portfolio.model_copy(
                update={
                    "tracks": updated_tracks,
                    "north_star": portfolio.north_star.model_copy(
                        update={
                            "current_monthly_revenue": max(
                                portfolio.north_star.current_monthly_revenue, total_rev
                            )
                        }
                    ),
                }
            )

        plan_id = state.get("plan_id") or new_id("plan")
        thread_id = state.get("thread_id") or new_id("thread")
        return {
            "portfolio": portfolio,
            "plan_id": plan_id,
            "thread_id": thread_id,
            "demo_mode": demo_mode,
            "dry_run": bool(state.get("dry_run", demo_mode)),
            "node_trace": [f"load_portfolio_context: loaded {len(portfolio.tracks)} tracks"],
        }

    async def portfolio_scanner(state: PortfolioGraphState) -> dict[str, Any]:
        existing = state.get("telemetry")
        if existing:
            return {
                "telemetry": existing,
                "node_trace": [f"portfolio_scanner: reused {len(existing)} pre-scanned repos"],
            }
        portfolio = state["portfolio"]
        scanner = PortfolioScanner(
            settings=cfg_settings, demo=bool(state.get("demo_mode", force_demo))
        )
        telemetry = await scanner.scan_portfolio(portfolio)
        return {
            "telemetry": telemetry,
            "node_trace": [f"portfolio_scanner: scanned {len(telemetry)} repos"],
        }

    async def revenue_strategist(state: PortfolioGraphState) -> dict[str, Any]:
        portfolio = state["portfolio"]
        telemetry = state.get("telemetry", [])
        allocation = _compute_time_allocation(portfolio, telemetry)

        system_prompt = (
            "You are the AgentTeamGraph CEO Strategist. Analyze the solo founder's multi-track portfolio "
            "against their monthly revenue North Star. Call out engineering procrastination directly and "
            "allocate weekly hours toward highest cashflow leverage."
        )
        summary_lines = [
            f"North Star: {portfolio.north_star.current_monthly_revenue}/{portfolio.north_star.target_monthly_revenue} {portfolio.north_star.currency}/mo",
            f"Weekly hours: {portfolio.weekly_hours_budget}h",
            f"Proposed allocation: {allocation}",
            "Repos: "
            + ", ".join(f"{r.repo_name}({','.join(r.detected_signals)})" for r in telemetry),
        ]
        verdict_out = await router.structured_invoke(
            tier="reasoning",
            schema=_StrategicVerdictOutput,
            system_prompt=system_prompt,
            user_prompt="\n".join(summary_lines),
            fallback_factory=lambda: _heuristic_verdict(portfolio, telemetry, allocation),
        )
        return {
            "strategic_verdict": verdict_out.strategic_verdict,
            "weekly_time_allocation": allocation,
            "node_trace": [
                f"revenue_strategist: allocated {sum(allocation.values()):.1f}h across {len(allocation)} tracks"
            ],
        }

    def fan_out_to_track_packs(state: PortfolioGraphState) -> list[Send]:
        portfolio = state["portfolio"]
        telemetry = state.get("telemetry", [])
        focus_track = state.get("focus_track")
        allocation = state.get("weekly_time_allocation", {})
        focus_instruction = state.get("focus_instruction", "")

        active_tracks = [t for t in portfolio.tracks if not focus_track or t.id == focus_track]
        sends: list[Send] = []
        for track in active_tracks:
            track_repos = [r for r in telemetry if r.track_id == track.id]
            sends.append(
                Send(
                    "run_track_pack",
                    {
                        "track": track.model_copy(
                            update={
                                "weekly_hours_cap": allocation.get(track.id, track.weekly_hours_cap)
                            }
                        ),
                        "portfolio": portfolio,
                        "repos": track_repos,
                        "north_star": portfolio.north_star,
                        "weekly_hours_budget": portfolio.weekly_hours_budget,
                        "focus_instruction": focus_instruction,
                    },
                )
            )
        return sends

    async def run_track_pack(pack_input: Any) -> dict[str, Any]:
        track = pack_input["track"]
        pack = pack_registry.get(track.pack)
        subgraph = pack.build_subgraph(router=router)
        result = await subgraph.ainvoke(pack_input)
        diagnosis: TrackDiagnosis = result["diagnosis"]
        work_orders: list[WorkOrder] = result.get("work_orders", [])
        return {
            "diagnoses": [diagnosis],
            "raw_work_orders": work_orders,
            "node_trace": [
                f"track_pack[{pack.pack_id}]: diagnosed `{track.id}` with {len(work_orders)} work order(s)"
            ],
        }

    async def work_plan_synthesizer(state: PortfolioGraphState) -> dict[str, Any]:
        diagnoses = state.get("diagnoses", [])
        raw_orders = state.get("raw_work_orders", [])

        # Rank work orders by parent track cashflow proximity (highest first), then lowest effort
        prox_by_track = {d.track_id: d.cashflow_proximity_score for d in diagnoses}
        sorted_orders = sorted(
            raw_orders,
            key=lambda wo: (-prox_by_track.get(wo.track_id, 50), wo.effort_hours),
        )

        ranked: list[WorkOrder] = []
        for idx, wo in enumerate(sorted_orders, start=1):
            ranked.append(
                wo.model_copy(
                    update={
                        "priority_rank": idx,
                        "status": WorkOrderStatus.AWAITING_APPROVAL,
                    }
                )
            )

        return {
            "work_orders": ranked,
            "node_trace": [
                f"work_plan_synthesizer: prioritized {len(ranked)} work order(s) for HITL gate"
            ],
        }

    def route_after_synthesis(state: PortfolioGraphState) -> str:
        work_orders = state.get("work_orders", [])
        if any(wo.status == WorkOrderStatus.AWAITING_APPROVAL for wo in work_orders):
            return "hitl_approval_gate"
        return "executive_brief_writer"

    async def hitl_approval_gate(state: PortfolioGraphState) -> dict[str, Any]:
        portfolio = state["portfolio"]
        work_orders = state.get("work_orders", [])
        previews = {wo.id: adapter_registry.preview(wo, portfolio) for wo in work_orders}

        payload = PendingApprovalPayload(
            thread_id=state["thread_id"],
            plan_id=state["plan_id"],
            prompt="Review proposed AgentTeamGraph work orders and approve, edit, or reject before dispatch.",
            work_orders=work_orders,
            previews=previews,
        )

        # Native LangGraph HITL interrupt — pauses execution and checkpoints state durably
        raw_resume = interrupt(payload.model_dump(mode="json"))
        decisions = _normalize_resume_decisions(raw_resume, work_orders)
        decision_map = {d.work_order_id: d for d in decisions}

        updated_orders: list[WorkOrder] = []
        for wo in work_orders:
            dec = decision_map[wo.id]
            if dec.action == ApprovalAction.REJECT:
                updated_orders.append(wo.model_copy(update={"status": WorkOrderStatus.REJECTED}))
            elif dec.action == ApprovalAction.EDIT:
                merged_payload = {**wo.payload, **(dec.edited_payload or {})}
                updated_orders.append(
                    wo.model_copy(
                        update={"payload": merged_payload, "status": WorkOrderStatus.APPROVED}
                    )
                )
            else:
                updated_orders.append(wo.model_copy(update={"status": WorkOrderStatus.APPROVED}))

        # Re-enforce quant live-trading safety guardrail even after human edits
        quant_orders = [wo for wo in updated_orders if wo.created_by_pack == "quant_research"]
        enforce_quant_safety_guardrail(quant_orders)

        approved_cnt = sum(1 for wo in updated_orders if wo.status == WorkOrderStatus.APPROVED)
        return {
            "work_orders": updated_orders,
            "approval_decisions": decisions,
            "node_trace": [
                f"hitl_approval_gate: resumed with {approved_cnt}/{len(updated_orders)} approved"
            ],
        }

    async def worker_dispatcher(state: PortfolioGraphState) -> dict[str, Any]:
        portfolio = state["portfolio"]
        work_orders = state.get("work_orders", [])
        dry_run = bool(state.get("dry_run", False))

        results: list[DispatchResult] = []
        final_orders: list[WorkOrder] = []

        for wo in work_orders:
            if wo.status != WorkOrderStatus.APPROVED:
                final_orders.append(wo)
                continue
            res = await adapter_registry.dispatch(
                work_order=wo,
                config=portfolio,
                artifacts_dir=out_artifacts_dir,
                dry_run=dry_run,
            )
            results.append(res)
            final_orders.append(wo.model_copy(update={"status": res.status}))

        return {
            "work_orders": final_orders,
            "dispatch_results": results,
            "node_trace": [
                f"worker_dispatcher: executed {len(results)} approved work order(s) (dry_run={dry_run})"
            ],
        }

    async def executive_brief_writer(state: PortfolioGraphState) -> dict[str, Any]:
        portfolio = state["portfolio"]
        ns = portfolio.north_star
        plan = ExecutivePlan(
            plan_id=state["plan_id"],
            thread_id=state["thread_id"],
            north_star_summary=(
                f"{ns.current_monthly_revenue:,.0f} / {ns.target_monthly_revenue:,.0f} {ns.currency}/mo "
                f"({ns.progress_pct}%)"
            ),
            strategic_verdict=state.get("strategic_verdict", ""),
            weekly_time_allocation=state.get("weekly_time_allocation", {}),
            diagnoses=state.get("diagnoses", []),
            work_orders=state.get("work_orders", []),
        )
        markdown = _render_executive_brief(portfolio, plan, state.get("dispatch_results", []))
        plan = plan.model_copy(update={"markdown_brief": markdown})

        briefs_dir = out_artifacts_dir / "briefs"
        briefs_dir.mkdir(parents=True, exist_ok=True)
        (briefs_dir / f"{plan.plan_id}.md").write_text(markdown, encoding="utf-8")

        return {
            "executive_plan": plan,
            "node_trace": [f"executive_brief_writer: wrote executive brief `{plan.plan_id}.md`"],
        }

    builder = StateGraph(PortfolioGraphState)
    builder.add_node("load_portfolio_context", load_portfolio_context)
    builder.add_node("portfolio_scanner", portfolio_scanner)
    builder.add_node("revenue_strategist", revenue_strategist)
    builder.add_node("run_track_pack", cast(Any, run_track_pack))
    builder.add_node("work_plan_synthesizer", work_plan_synthesizer)
    builder.add_node("hitl_approval_gate", hitl_approval_gate)
    builder.add_node("worker_dispatcher", worker_dispatcher)
    builder.add_node("executive_brief_writer", executive_brief_writer)

    builder.add_edge(START, "load_portfolio_context")
    builder.add_edge("load_portfolio_context", "portfolio_scanner")
    builder.add_edge("portfolio_scanner", "revenue_strategist")
    builder.add_conditional_edges("revenue_strategist", fan_out_to_track_packs, ["run_track_pack"])
    builder.add_edge("run_track_pack", "work_plan_synthesizer")
    builder.add_conditional_edges(
        "work_plan_synthesizer",
        route_after_synthesis,
        {
            "hitl_approval_gate": "hitl_approval_gate",
            "executive_brief_writer": "executive_brief_writer",
        },
    )
    builder.add_edge("hitl_approval_gate", "worker_dispatcher")
    builder.add_edge("worker_dispatcher", "executive_brief_writer")
    builder.add_edge("executive_brief_writer", END)

    return builder.compile(checkpointer=checkpointer)


# Compiled graph without external checkpointer for `langgraph dev` / LangSmith Studio
studio_graph = build_ceo_graph()
