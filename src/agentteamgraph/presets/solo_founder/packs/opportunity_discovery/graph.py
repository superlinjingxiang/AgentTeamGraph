"""Opportunity Discovery Pack: uncovers dormant cashflow assets and designs 14-day falsifiable experiments."""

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


class _DiscoveryPackLLMOutput(BaseModel):
    stage: LifecycleStage
    health_score: int = Field(ge=0, le=100)
    cashflow_proximity_score: int = Field(ge=0, le=100)
    bottleneck: str
    revenue_thesis: str
    key_findings: list[str]
    immediate_focus: list[str]
    sprint_title: str
    sprint_objective: str
    sprint_steps: list[str]
    sprint_acceptance: list[str]


def _heuristic_discovery_output(
    track: TrackConfig,
    repos: list[RepoTelemetry],
    audit_notes: list[str],
) -> _DiscoveryPackLLMOutput:
    seo_ready = [r for r in repos if "seo_monetization_ready" in r.detected_signals]
    unlaunched = [r for r in repos if "unlaunched_preview_bottleneck" in r.detected_signals]

    if seo_ready:
        hero = seo_ready[0]
        stage = LifecycleStage.VALIDATION if unlaunched else LifecycleStage.DISTRIBUTION
        cashflow = 74
        health = 76
        bottleneck = (
            f"Dormant near-ready asset `{hero.repo_name}` already has SEO/analytics infrastructure "
            "but sits unlaunched/noindex — zero organic search impressions until deployed on a production domain."
        )
        title = f"Run 14-day SEO micro-tool launch sprint for `{hero.repo_name}`"
        objective = (
            f"Unblock `{hero.repo_name}` from preview/noindex state to public indexable production "
            "on a low-cost domain (<50 CNY/yr), submit sitemaps, and validate organic impressions & ad/affiliate readiness within 14 days."
        )
        steps = [
            f"Audit `PRE_DEPLOY_CHECKLIST.md` / `SEO_STRATEGY.md` in `{hero.repo_name}`.",
            "Provision low-cost domain + HTTPS + DNS and remove `noindex` meta headers.",
            "Verify self-hosted analytics (Umami/Plausible) is capturing real visitor events.",
            "Submit sitemap to Baidu/Bing/Google and publish 3 long-tail companion FAQ pages.",
            "Evaluate 14-day organic search impressions before investing additional coding hours.",
        ]
        acceptance = [
            "Production URL live over HTTPS with valid `robots.txt` and `sitemap.xml`.",
            "Analytics recording non-test organic visits cleanly.",
            "14-day go/no-go metric threshold documented (e.g., >=300 organic sessions or pivot).",
        ]
    else:
        stage = LifecycleStage.IDEA
        cashflow = 45
        health = 55
        bottleneck = "No validated Track 3 cashflow hypothesis yet — high risk of chasing low-margin ideas disconnected from existing skills."
        title = (
            "Score 3 Track-3 micro-SaaS / open-source leverage candidates & run 14-day validation"
        )
        objective = (
            "Evaluate 3 candidates matching founder's existing Python/LangGraph/Next.js stack "
            "(1. Vertical SEO Utility Tool, 2. Paid Open-Source Agent Starter/Pack, 3. Niche B2B Automation Script), "
            "pick the top scorer, and run a 14-day paid waitlist or pre-order test."
        )
        steps = [
            "Audit all existing public GitHub repositories for reusable utilities with organic search demand.",
            "Score top 3 candidates on Margin, Distribution Speed, Time-to-First-Dollar, and Synergy with Track 1/2.",
            "Draft a 1-page falsifiable validation brief with explicit kill criteria after 14 days.",
            "Ship landing page / GitHub release + distribute to 3 targeted developer/user communities.",
        ]
        acceptance = [
            "3 candidates scored with quantitative 4-dimension rubric.",
            "1 winning candidate selected with explicit 14-day kill/scale threshold.",
            "First public distribution test executed and feedback logged.",
        ]

    findings = list(audit_notes)
    findings.append(
        "Rule of thumb for Track 3: cap exploration at <=20% of weekly hours until Track 1 or Track 2 breaks initial revenue traction, "
        "unless a dormant repo can ship to production in <4 hours."
    )

    return _DiscoveryPackLLMOutput(
        stage=stage,
        health_score=health,
        cashflow_proximity_score=cashflow,
        bottleneck=bottleneck,
        revenue_thesis=(
            track.monetization_model
            or "Monetize dormant high-intent SEO micro-tools and productize reusable open-source AI workflows with near-zero marginal cost."
        ),
        key_findings=findings[:5],
        immediate_focus=[
            "Harvest already-built dormant repos before starting a brand-new codebase from scratch.",
            "Use strict 14-day falsifiable experiments with clear stop-loss rules.",
            "Leverage AgentTeamGraph itself (open-source repo + templates) as a technical brand & distribution wedge.",
        ],
        sprint_title=title,
        sprint_objective=objective,
        sprint_steps=steps,
        sprint_acceptance=acceptance,
    )


def build_opportunity_discovery_subgraph(router: ModelRouter | None = None) -> Any:
    llm_router = router or ModelRouter()

    async def audit_dormant_assets(state: TrackPackState) -> dict[str, Any]:
        repos = state.get("repos", [])
        notes: list[str] = []
        if not repos:
            notes.append(
                "No dedicated Track 3 repository linked yet — discovery agent will scan for greenfield + open-source leverage options."
            )
        for r in repos:
            if r.scan_error:
                notes.append(f"`{r.repo_name}` scan warning: {r.scan_error}")
                continue
            notes.append(
                f"`{r.repo_name}` ({r.primary_language or 'Web'}): signals={', '.join(r.detected_signals) or 'baseline'}."
            )
        return {"audit_notes": notes}

    async def synthesize_discovery_sprint(state: TrackPackState) -> dict[str, Any]:
        track = state["track"]
        repos = state.get("repos", [])
        audit_notes = state.get("audit_notes", [])
        focus = state.get("focus_instruction", "")

        system_prompt = (
            "You are the AgentTeamGraph Opportunity Discovery Specialist Agent. "
            "Identify under-monetized dormant repos or high-margin indie niches that complement the founder's stack, "
            "and design crisp 14-day falsifiable validation sprints."
        )
        repo_blob = (
            "\n".join(
                f"- {r.repo_name} ({r.role}): signals={r.detected_signals}, readme={r.readme_excerpt[:280]}"
                for r in repos
            )
            or "(No repositories assigned yet)"
        )
        user_prompt = (
            f"Track: {track.name} (weekly_cap={track.weekly_hours_cap}h, target={track.target_monthly_revenue}/mo)\n"
            f"Focus: {focus}\nRepos:\n{repo_blob}\n"
            "Output diagnosis and ONE 14-day falsifiable validation sprint work order."
        )

        out = await llm_router.structured_invoke(
            tier="reasoning",
            schema=_DiscoveryPackLLMOutput,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            fallback_factory=lambda: _heuristic_discovery_output(track, repos, audit_notes),
        )

        diagnosis = TrackDiagnosis(
            track_id=track.id,
            track_name=track.name,
            pack="opportunity_discovery",
            stage=out.stage,
            health_score=out.health_score,
            cashflow_proximity_score=out.cashflow_proximity_score,
            recommended_weekly_hours=track.weekly_hours_cap,
            bottleneck=out.bottleneck,
            revenue_thesis=out.revenue_thesis,
            key_findings=out.key_findings,
            immediate_focus=out.immediate_focus,
        )

        target_repo = repos[0].repo_name if repos else "AgentTeamGraph-Discovery"
        work_orders = [
            WorkOrder(
                track_id=track.id,
                repo_name=target_repo,
                title=out.sprint_title,
                objective=out.sprint_objective,
                rationale=out.bottleneck,
                expected_revenue_impact="Tests a low-overhead 3rd cashflow pillar within 14 days without distracting core tracks.",
                effort_hours=round(min(3.5, max(1.5, track.weekly_hours_cap * 0.75)), 1),
                adapter_type=AdapterType.EXECPLAN_EXPORT,
                risk_level=RiskLevel.WRITE_LOW,
                payload={
                    "context_files": ["README.md", "SEO_STRATEGY.md", "DEPLOY.md"],
                    "steps": out.sprint_steps,
                },
                acceptance_criteria=out.sprint_acceptance,
                created_by_pack="opportunity_discovery",
            )
        ]

        return {"diagnosis": diagnosis, "work_orders": work_orders}

    builder = StateGraph(TrackPackState)
    builder.add_node("audit_dormant_assets", audit_dormant_assets)
    builder.add_node("synthesize_discovery_sprint", synthesize_discovery_sprint)
    builder.add_edge(START, "audit_dormant_assets")
    builder.add_edge("audit_dormant_assets", "synthesize_discovery_sprint")
    builder.add_edge("synthesize_discovery_sprint", END)
    return builder.compile()


class OpportunityDiscoveryPack:
    pack_id = "opportunity_discovery"
    display_name = "Opportunity Discovery Pack"
    description = "Surfaces unlaunched cashflow assets in existing repos and designs 14-day falsifiable validation sprints."

    def build_subgraph(self, router: ModelRouter | None = None) -> Any:
        return build_opportunity_discovery_subgraph(router=router)


# Export compiled graph for `langgraph.json` / LangSmith Studio
graph = build_opportunity_discovery_subgraph()

__all__ = [
    "OpportunityDiscoveryPack",
    "_DiscoveryPackLLMOutput",
    "_heuristic_discovery_output",
    "build_opportunity_discovery_subgraph",
    "graph",
]
