"""Content & Media Growth Pack: audits content velocity, distribution tools, and monetization funnels."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.schemas import (
    AdapterType,
    LifecycleStage,
    RepoTelemetry,
    RiskLevel,
    TrackConfig,
    TrackDiagnosis,
    WorkOrder,
)
from agentteamgraph.packs.base import TrackPackState


class _ContentPackLLMOutput(BaseModel):
    stage: LifecycleStage
    health_score: int = Field(ge=0, le=100)
    cashflow_proximity_score: int = Field(ge=0, le=100)
    bottleneck: str
    revenue_thesis: str
    key_findings: list[str]
    immediate_focus: list[str]
    primary_task_title: str
    primary_task_objective: str
    primary_task_steps: list[str]
    primary_acceptance_criteria: list[str]
    secondary_task_title: str
    secondary_task_objective: str


def _heuristic_content_output(
    track: TrackConfig,
    repos: list[RepoTelemetry],
    audit_notes: list[str],
) -> _ContentPackLLMOutput:
    active_repos = [r for r in repos if not r.scan_error]
    has_validation = any("active_paid_validation" in r.detected_signals for r in active_repos)
    has_automation = any("automation_pipeline" in r.detected_signals for r in active_repos)
    unlaunched = [r for r in active_repos if "unlaunched_preview_bottleneck" in r.detected_signals]
    primary_repo = (
        active_repos[0].repo_name
        if active_repos
        else (track.repos[0].name if track.repos else track.id)
    )

    stage = (
        LifecycleStage.VALIDATION
        if has_validation or track.current_monthly_revenue > 0
        else LifecycleStage.DISTRIBUTION
    )
    health = 72 if has_automation else 58
    cashflow = 86 if has_validation else 75

    findings = list(audit_notes)
    if has_automation:
        findings.append(
            "Topic/distribution automation tooling already exists — avoid spending more weeks polishing scrapers before monetizing."
        )
    if unlaunched:
        findings.append(
            f"Companion web funnel `{unlaunched[0].repo_name}` still uses preview/sample data and is not converting audience traffic yet."
        )

    if has_validation:
        bottleneck = "Closing repeatable paid orders/clients from existing video templates instead of expanding into new content niches prematurely."
        p_title = f"Execute 14-day paid monetization sprint for `{primary_repo}`"
        p_obj = (
            "Package 1 reusable commercial template/content workflow with real cost logs, ship 3 public proof samples, "
            "and complete structured outbound quotes to close the first paid pilot orders."
        )
        p_steps = [
            "Audit latest deliverables and checklist gaps in the primary content repository.",
            "Measure exact unit production cost & time for one repeatable template/video batch.",
            "Prepare a clear 1-page offer card (deliverable scope, turnaround time, pricing tiers).",
            "Execute 15 targeted creator/brand outreaches and log reply/conversion rate in the revenue ledger.",
        ]
    else:
        bottleneck = "Inconsistent weekly publishing cadence and missing direct call-to-action from short-form content into monetization offers."
        p_title = f"Lock weekly topic-to-publish content batch for `{primary_repo}`"
        p_obj = (
            "Run topic heat validation, batch-produce 5 high-intent scripts across core sub-niches, "
            "and attach measurable affiliate/lead-gen CTAs to every post."
        )
        p_steps = [
            "Pull 7-day topic & keyword heat rankings for top 20 candidate topics.",
            "Select top 5 topics with highest commercial intent and draft standardized scripts.",
            "Schedule cross-platform drafts with QA checklist verification prior to publishing.",
            "Review 7-day view-to-inquiry conversion metrics before adding any new niche.",
        ]

    sec_repo = unlaunched[0].repo_name if unlaunched else primary_repo
    sec_title = (
        f"Convert `{sec_repo}` from sample preview to verified affiliate landing page"
        if unlaunched
        else f"Audit cross-platform distribution & topic funnel in `{primary_repo}`"
    )
    sec_obj = (
        f"Replace sample records in `{sec_repo}` with 10 verified hero SKUs + tracked affiliate links so short-video traffic has a monetization landing page."
        if unlaunched
        else "Standardize post-publish metrics tracking (views, saves, DM leads, conversion revenue) per sub-niche."
    )

    return _ContentPackLLMOutput(
        stage=stage,
        health_score=health,
        cashflow_proximity_score=cashflow,
        bottleneck=bottleneck,
        revenue_thesis=(
            track.monetization_model
            or "Convert high-intent vertical video traffic into direct paid services, commercial templates, and affiliate gear guides."
        ),
        key_findings=findings[:5],
        immediate_focus=[
            "Prioritize paid conversion / client outreach over adding new automation scripts.",
            "Maintain strict weekly publishing cadence on the highest-converting vertical.",
            "Instrument traffic-to-revenue attribution for every published asset.",
        ],
        primary_task_title=p_title,
        primary_task_objective=p_obj,
        primary_task_steps=p_steps,
        primary_acceptance_criteria=[
            "Unit production time and cost documented for at least 1 repeatable workflow.",
            "At least 3 publishable assets or offer samples completed and QA-verified.",
            "Outreach / conversion tracking table updated with real numbers.",
        ],
        secondary_task_title=sec_title,
        secondary_task_objective=sec_obj,
    )


def build_content_media_subgraph(router: ModelRouter | None = None) -> Any:
    llm_router = router or ModelRouter()

    async def audit_repos(state: TrackPackState) -> dict[str, Any]:
        repos = state.get("repos", [])
        notes: list[str] = []
        for repo in repos:
            if repo.scan_error:
                notes.append(f"`{repo.repo_name}` scan warning: {repo.scan_error}")
                continue
            status = (
                f"{repo.days_since_last_push}d since push"
                if repo.days_since_last_push is not None
                else "unknown recency"
            )
            notes.append(
                f"`{repo.repo_name}` ({repo.primary_language or 'Docs'}, {status}): "
                f"signals={', '.join(repo.detected_signals) or 'baseline'}."
            )
        return {"audit_notes": notes}

    async def synthesize_content_plan(state: TrackPackState) -> dict[str, Any]:
        track = state["track"]
        repos = state.get("repos", [])
        audit_notes = state.get("audit_notes", [])
        portfolio = state.get("portfolio")
        focus = state.get("focus_instruction", "")

        system_prompt = (
            "You are the AgentTeamGraph Content & Media Growth Specialist Agent. "
            "Diagnose the creator's repositories ruthlessly around cashflow proximity, publishing consistency, "
            "and monetization conversion. Prevent engineering procrastination."
        )
        repo_blob = "\n".join(
            f"- {r.repo_name} ({r.role}): signals={r.detected_signals}, readme={r.readme_excerpt[:260]}, plan={r.plan_excerpt[:260]}"
            for r in repos
        )
        user_prompt = (
            f"Track: {track.name} (target={track.target_monthly_revenue}/mo, current={track.current_monthly_revenue}/mo, "
            f"weekly_cap={track.weekly_hours_cap}h)\n"
            f"Monetization model: {track.monetization_model}\n"
            f"Focus instruction: {focus}\n"
            f"Repositories:\n{repo_blob}\n"
            "Return concise, concrete diagnosis and two high-ROI weekly tasks."
        )

        out = await llm_router.structured_invoke(
            tier="worker",
            schema=_ContentPackLLMOutput,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            fallback_factory=lambda: _heuristic_content_output(track, repos, audit_notes),
        )

        diagnosis = TrackDiagnosis(
            track_id=track.id,
            track_name=track.name,
            pack="content_media",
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
        unlaunched = [r for r in repos if "unlaunched_preview_bottleneck" in r.detected_signals]
        secondary_repo = unlaunched[0].repo_name if unlaunched else primary_repo

        work_orders: list[WorkOrder] = [
            WorkOrder(
                track_id=track.id,
                repo_name=primary_repo,
                title=out.primary_task_title,
                objective=out.primary_task_objective,
                rationale=out.bottleneck,
                expected_revenue_impact=f"Unlocks direct progress toward {track.target_monthly_revenue:,.0f}/mo target.",
                effort_hours=round(min(4.0, max(1.5, track.weekly_hours_cap * 0.45)), 1),
                adapter_type=AdapterType.EXECPLAN_EXPORT,
                risk_level=RiskLevel.WRITE_LOW,
                payload={
                    "context_files": ["README.md", "项目执行顺序.md", "TASKS.md"],
                    "steps": out.primary_task_steps,
                },
                acceptance_criteria=out.primary_acceptance_criteria,
                created_by_pack="content_media",
            )
        ]

        # If a safe read-only local topic-index tool is registered in portfolio config, generate a controlled tool work order
        local_tools = portfolio.adapters.local_tools if portfolio else []
        safe_tool = next((t for t in local_tools if not t.allow_write), None)
        if safe_tool:
            work_orders.append(
                WorkOrder(
                    track_id=track.id,
                    repo_name=repos[1].repo_name if len(repos) > 1 else primary_repo,
                    title=f"Run allow-listed topic radar tool `{safe_tool.id}`",
                    objective=f"Collect fresh 7-day topic heat data via `{safe_tool.id}` before locking next week's scripts.",
                    rationale="Ground content topics in verified platform search demand rather than guesswork.",
                    expected_revenue_impact="Improves organic reach & click-through rate on monetizable content.",
                    effort_hours=1.0,
                    adapter_type=AdapterType.LOCAL_TOOL,
                    risk_level=RiskLevel.WRITE_LOW,
                    payload={
                        "tool_id": safe_tool.id,
                        "params": {
                            "keywords": "EV tech, outdoor shell jacket, senior family stories"
                        },
                        "requires_write": False,
                    },
                    acceptance_criteria=[
                        "Tool runs within timeout without error.",
                        "Top 5 candidate topics ranked by search index exported to artifact log.",
                    ],
                    created_by_pack="content_media",
                )
            )
        else:
            work_orders.append(
                WorkOrder(
                    track_id=track.id,
                    repo_name=secondary_repo,
                    title=out.secondary_task_title,
                    objective=out.secondary_task_objective,
                    rationale="Connect content traffic directly into a measurable conversion asset.",
                    expected_revenue_impact="Creates compounding affiliate/lead capture from existing videos.",
                    effort_hours=min(3.0, max(1.0, track.weekly_hours_cap * 0.3)),
                    adapter_type=AdapterType.GITHUB_ISSUE
                    if (portfolio and portfolio.adapters.github_issues_enabled)
                    else AdapterType.EXECPLAN_EXPORT,
                    risk_level=RiskLevel.WRITE_LOW,
                    payload={
                        "owner": portfolio.github.owner if portfolio else "",
                        "labels": ["agentteamgraph-dispatched", "content-funnel"],
                        "context_files": ["README.md"],
                        "steps": [
                            "Audit current landing/funnel gaps.",
                            "Replace placeholder content with verified conversion offers.",
                            "Verify tracking links and publish update.",
                        ],
                    },
                    acceptance_criteria=[
                        "Conversion asset updated with real verified offer/SKU data.",
                        "Tracking attribution verified end-to-end.",
                    ],
                    created_by_pack="content_media",
                )
            )

        return {"diagnosis": diagnosis, "work_orders": work_orders}

    builder = StateGraph(TrackPackState)
    builder.add_node("audit_repos", audit_repos)
    builder.add_node("synthesize_content_plan", synthesize_content_plan)
    builder.add_edge(START, "audit_repos")
    builder.add_edge("audit_repos", "synthesize_content_plan")
    builder.add_edge("synthesize_content_plan", END)
    return builder.compile()


class ContentMediaPack:
    pack_id = "content_media"
    display_name = "Content & Media Growth Pack"
    description = "Audits creator content velocity, topic research tools, and traffic-to-monetization funnels."

    def build_subgraph(self, router: ModelRouter | None = None) -> Any:
        return build_content_media_subgraph(router=router)


# Export compiled graph for `langgraph.json` / LangSmith Studio
graph = build_content_media_subgraph()

__all__ = [
    "ContentMediaPack",
    "_ContentPackLLMOutput",
    "_heuristic_content_output",
    "build_content_media_subgraph",
    "graph",
]
