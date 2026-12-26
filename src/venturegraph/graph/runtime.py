"""High-level async runtime facade uniting LangGraph AsyncSqliteSaver checkpointer and AppStore."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from venturegraph.core.config import RuntimeSettings, load_portfolio_config
from venturegraph.core.llm import ModelRouter
from venturegraph.core.schemas import (
    AdaptersConfig,
    AdapterType,
    ApprovalAction,
    ApprovalDecision,
    CliAgentConfig,
    CommitSummary,
    DispatchResult,
    ExecutivePlan,
    GitHubConfig,
    LifecycleStage,
    LocalToolConfig,
    McpServerConfig,
    PendingApprovalPayload,
    PortfolioConfig,
    RepoRef,
    RepoTelemetry,
    RevenueEntry,
    RevenueGoal,
    RiskLevel,
    TaskBacklogSummary,
    TrackConfig,
    TrackDiagnosis,
    WorkOrder,
    WorkOrderStatus,
    new_id,
)
from venturegraph.graph.ceo_graph import build_ceo_graph
from venturegraph.scanners.github_scanner import PortfolioScanner
from venturegraph.storage.app_store import AppStore

_ALLOWED_MSGPACK_MODULES = [
    ("venturegraph.core.schemas", cls.__name__)
    for cls in (
        LifecycleStage,
        RiskLevel,
        AdapterType,
        WorkOrderStatus,
        ApprovalAction,
        RevenueGoal,
        RepoRef,
        LocalToolConfig,
        CliAgentConfig,
        McpServerConfig,
        AdaptersConfig,
        GitHubConfig,
        TrackConfig,
        PortfolioConfig,
        TaskBacklogSummary,
        CommitSummary,
        RepoTelemetry,
        TrackDiagnosis,
        WorkOrder,
        ApprovalDecision,
        DispatchResult,
        RevenueEntry,
        ExecutivePlan,
        PendingApprovalPayload,
    )
]


@asynccontextmanager
async def open_checkpointer(db_path: Path) -> AsyncIterator[AsyncSqliteSaver]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    serde = JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_MSGPACK_MODULES)
    async with aiosqlite.connect(str(db_path)) as conn:
        saver = AsyncSqliteSaver(conn, serde=serde)
        yield saver


class VentureRuntime:
    """Orchestrates VentureGraph runs with clean separation between Checkpointer DB and AppStore DB."""

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        portfolio_path: str | Path | None = None,
        demo: bool = False,
        root_dir: Path | None = None,
    ) -> None:
        self.settings = settings or RuntimeSettings()
        self.demo = demo
        self.root_dir = root_dir
        self.portfolio, self.resolved_portfolio_path = load_portfolio_config(
            path=portfolio_path,
            settings=self.settings,
            demo=demo,
            root=root_dir,
        )
        self.app_store = AppStore(self.settings.app_db_path(root=root_dir, demo=demo))
        self.checkpoint_db = self.settings.checkpoint_db_path(root=root_dir, demo=demo)
        self.artifacts_dir = self.settings.artifacts_dir(root=root_dir)
        self.router = ModelRouter(settings=self.settings, force_demo=demo)

    async def initialize(self) -> None:
        await self.app_store.initialize()

    async def scan(self) -> list[RepoTelemetry]:
        await self.initialize()
        scanner = PortfolioScanner(settings=self.settings, demo=self.demo)
        telemetry = await scanner.scan_portfolio(self.portfolio)
        await self.app_store.save_scan(telemetry)
        return telemetry

    async def start_plan_run(
        self,
        *,
        thread_id: str | None = None,
        focus_track: str | None = None,
        focus_instruction: str = "",
        dry_run: bool | None = None,
        telemetry: list[RepoTelemetry] | None = None,
    ) -> dict[str, Any]:
        """Execute the CEO LangGraph until completion or HITL interrupt()."""
        await self.initialize()
        tid = thread_id or new_id("thread")
        plan_id = new_id("plan")
        revenue_by_track = await self.app_store.get_monthly_revenue_by_track()
        effective_dry_run = self.demo if dry_run is None else dry_run

        async with open_checkpointer(self.checkpoint_db) as checkpointer:
            graph = build_ceo_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
            )
            config = {"configurable": {"thread_id": tid}}
            initial_state: dict[str, Any] = {
                "portfolio": self.portfolio,
                "thread_id": tid,
                "plan_id": plan_id,
                "focus_track": focus_track,
                "focus_instruction": focus_instruction,
                "demo_mode": self.demo,
                "dry_run": effective_dry_run,
                "revenue_by_track": revenue_by_track,
            }
            if telemetry is not None:
                initial_state["telemetry"] = telemetry

            result = await graph.ainvoke(initial_state, config=config)
            snapshot = await graph.aget_state(config)

        # Persist scan, trace events, and draft plan into AppStore
        scanned = result.get("telemetry", [])
        if scanned:
            await self.app_store.save_scan(scanned)
        for trace_item in result.get("node_trace", []):
            node, _, msg = trace_item.partition(":")
            await self.app_store.log_run_event(tid, node.strip(), "node_complete", msg.strip())

        pending = self._extract_interrupt(snapshot)
        if pending is not None:
            draft_plan = ExecutivePlan(
                plan_id=pending.plan_id,
                thread_id=tid,
                north_star_summary=(
                    f"{self.portfolio.north_star.current_monthly_revenue:,.0f} / "
                    f"{self.portfolio.north_star.target_monthly_revenue:,.0f} {self.portfolio.north_star.currency}/mo"
                ),
                strategic_verdict=result.get("strategic_verdict", ""),
                weekly_time_allocation=result.get("weekly_time_allocation", {}),
                diagnoses=result.get("diagnoses", []),
                work_orders=pending.work_orders,
                markdown_brief="(Awaiting HITL approval before final dispatch brief)",
            )
            await self.app_store.save_plan(draft_plan)
            return {
                "status": "interrupted",
                "thread_id": tid,
                "plan_id": pending.plan_id,
                "pending_approval": pending.model_dump(mode="json"),
                "diagnoses": [d.model_dump(mode="json") for d in result.get("diagnoses", [])],
                "strategic_verdict": result.get("strategic_verdict", ""),
                "node_trace": result.get("node_trace", []),
            }

        plan: ExecutivePlan | None = result.get("executive_plan")
        if plan is not None:
            await self.app_store.save_plan(plan)
        return {
            "status": "completed",
            "thread_id": tid,
            "plan": plan.model_dump(mode="json") if plan else None,
            "dispatch_results": [
                r.model_dump(mode="json") for r in result.get("dispatch_results", [])
            ],
            "node_trace": result.get("node_trace", []),
        }

    async def get_pending_approval(self, thread_id: str) -> PendingApprovalPayload | None:
        await self.initialize()
        async with open_checkpointer(self.checkpoint_db) as checkpointer:
            graph = build_ceo_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
            )
            snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        return self._extract_interrupt(snapshot)

    async def resume_plan_run(
        self,
        *,
        thread_id: str,
        decisions: list[ApprovalDecision] | str,
    ) -> dict[str, Any]:
        """Resume a paused LangGraph thread via Command(resume=...) after HITL review."""
        await self.initialize()
        resume_payload: Any = (
            decisions
            if isinstance(decisions, str)
            else {"decisions": [d.model_dump(mode="json") for d in decisions]}
        )

        if isinstance(decisions, list):
            for dec in decisions:
                await self.app_store.record_approval(thread_id, dec)

        async with open_checkpointer(self.checkpoint_db) as checkpointer:
            graph = build_ceo_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
            )
            config = {"configurable": {"thread_id": thread_id}}
            result = await graph.ainvoke(Command(resume=resume_payload), config=config)

        plan: ExecutivePlan | None = result.get("executive_plan")
        dispatch_results = result.get("dispatch_results", [])
        if plan is not None:
            await self.app_store.save_plan(plan)
        res_map = {r.work_order_id: r for r in dispatch_results}
        for wo in result.get("work_orders", []):
            await self.app_store.update_work_order_result(wo, res_map.get(wo.id))
        for trace_item in result.get("node_trace", [])[-3:]:
            node, _, msg = trace_item.partition(":")
            await self.app_store.log_run_event(
                thread_id, node.strip(), "node_complete", msg.strip()
            )

        return {
            "status": "completed",
            "thread_id": thread_id,
            "plan": plan.model_dump(mode="json") if plan else None,
            "dispatch_results": [r.model_dump(mode="json") for r in dispatch_results],
            "node_trace": result.get("node_trace", []),
        }

    async def war_room_chat(self, thread_id: str, message: str) -> dict[str, Any]:
        """Context-aware CEO War Room chat backed by AppStore message history."""
        await self.initialize()
        await self.app_store.append_chat_message(thread_id, "user", message, agent_name="founder")

        latest_plan = await self.app_store.get_latest_plan()
        latest_scan = await self.app_store.get_latest_scan()
        ns = self.portfolio.north_star

        def _fallback() -> str:
            parts = [
                f"[VentureGraph CEO | {'Demo' if self.router.is_demo else 'Live'} Mode]",
                f"North Star: {ns.current_monthly_revenue:,.0f} / {ns.target_monthly_revenue:,.0f} {ns.currency}/mo ({ns.progress_pct}%).",
            ]
            if latest_plan:
                parts.append(f"Latest Strategic Verdict: {latest_plan.strategic_verdict}")
                top = latest_plan.work_orders[:3]
                if top:
                    parts.append(
                        "Top prioritized work orders:\n"
                        + "\n".join(
                            f"  {w.priority_rank}. [{w.track_id}] {w.title} ({w.status.value})"
                            for w in top
                        )
                    )
            else:
                parts.append(
                    f"Loaded {len(self.portfolio.tracks)} tracks ({', '.join(t.name for t in self.portfolio.tracks)}). "
                    "Click 'Run CEO Plan' or execute `vg plan` to scan repos and generate prioritized work orders."
                )
            if latest_scan:
                parts.append(f"Latest scan covers {len(latest_scan)} repositories.")
            parts.append(
                f'Regarding your question ("{message[:120]}"): focus weekly hours on the highest cashflow-proximity bottleneck and validate with a measurable 14-day metric before adding new scope.'
            )
            return "\n\n".join(parts)

        system_prompt = (
            "You are the VentureGraph AI Chief-of-Staff helping a solo founder reach their monthly revenue goal. "
            "Give concise, pragmatic, revenue-first advice grounded in their latest repository telemetry and work orders."
        )
        ctx = (
            f"Founder: {self.portfolio.founder_name}\n"
            f"North Star: {ns.current_monthly_revenue}/{ns.target_monthly_revenue} {ns.currency}/mo\n"
            f"Latest Verdict: {latest_plan.strategic_verdict if latest_plan else 'Not planned yet'}\n"
            f"User message: {message}"
        )
        reply = await self.router.chat_reply(
            tier="reasoning",
            system_prompt=system_prompt,
            user_message=ctx,
            fallback_factory=_fallback,
        )
        saved = await self.app_store.append_chat_message(
            thread_id, "assistant", reply, agent_name="ceo_supervisor"
        )
        return saved

    @staticmethod
    def _extract_interrupt(snapshot: Any) -> PendingApprovalPayload | None:
        tasks = getattr(snapshot, "tasks", None) or ()
        for task in tasks:
            interrupts = getattr(task, "interrupts", None) or ()
            for intr in interrupts:
                val = getattr(intr, "value", None)
                if isinstance(val, dict) and "work_orders" in val:
                    return PendingApprovalPayload.model_validate(val)
        return None
