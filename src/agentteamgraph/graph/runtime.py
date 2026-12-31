"""High-level async runtime facade uniting dual-engine CheckpointerProvider (SQLite/PostgreSQL) and AppStore."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.types import Command

from agentteamgraph.agents.deep_runner import DeepAgentTeamLeadRunner
from agentteamgraph.agents.manager import AgentManagerService
from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner
from agentteamgraph.config.integrations import IntegrationRegistry, load_integration_registry
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.core.config import RuntimeSettings, find_project_root, load_portfolio_config
from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AgentAssignment,
    AgentSpec,
    AgentStatus,
    ApprovalDecision,
    EvaluationVerdict,
    ExecutionMode,
    ExecutivePlan,
    MissionSpec,
    PendingApprovalPayload,
    RepoTelemetry,
    new_id,
)
from agentteamgraph.graph.ceo_graph import build_ceo_graph
from agentteamgraph.graph.orchestrator_graph import build_mission_graph
from agentteamgraph.scanners.github_scanner import PortfolioScanner
from agentteamgraph.scanners.local_scanner import LocalWorkspaceScanner
from agentteamgraph.storage.app_store import create_app_store
from agentteamgraph.storage.checkpointer import (
    ALLOWED_MSGPACK_MODULES,
    BaseCheckpointerProvider,
    SqliteCheckpointerProvider,
    create_checkpointer_provider,
)

# Backward-compatible export for tests verifying allowlisted msgpack types
_ALLOWED_MSGPACK_MODULES = ALLOWED_MSGPACK_MODULES


@asynccontextmanager
async def open_checkpointer(db_path: Path) -> AsyncIterator[Any]:
    """Backward-compatible helper opening a local SQLite checkpointer directly by path."""
    provider = SqliteCheckpointerProvider(db_path)
    async with provider.open() as saver:
        yield saver


class AgentTeamRuntime:
    """Orchestrates AgentTeamGraph runs across pluggable SQLite/PostgreSQL storage & checkpointers."""

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        portfolio_path: str | Path | None = None,
        demo: bool = False,
        root_dir: Path | None = None,
        integrations: IntegrationRegistry | None = None,
        secrets: SecretResolver | None = None,
        checkpointer_provider: BaseCheckpointerProvider | None = None,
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
        effective_root = root_dir or find_project_root()
        dotenv_path = None if demo else (effective_root / ".env")
        self.secrets = secrets if secrets is not None else SecretResolver(dotenv_path=dotenv_path)
        self.integrations = (
            integrations
            if integrations is not None
            else load_integration_registry(
                None if demo else self.settings.integrations_path(root=root_dir),
                legacy_adapters=self.portfolio.adapters,
                legacy_github=self.portfolio.github,
            )
        )
        self.app_store = create_app_store(self.settings, demo=demo, root_dir=root_dir)
        self.checkpoint_db = self.settings.checkpoint_db_path(root=root_dir, demo=demo)
        self.checkpointer_provider = (
            checkpointer_provider
            if checkpointer_provider is not None
            else create_checkpointer_provider(self.settings, demo=demo, root_dir=root_dir)
        )
        self.artifacts_dir = self.settings.artifacts_dir(root=root_dir)
        self.router = ModelRouter(settings=self.settings, force_demo=demo)
        self.policy_engine = PolicyEngine()
        self.agent_manager = AgentManagerService(self.app_store, policy=self.policy_engine)
        self.prompt_runner = PromptSubAgentRunner(
            router=self.router,
            policy=self.policy_engine,
            integrations=self.integrations,
            artifacts_dir=self.artifacts_dir,
        )
        self.deep_runner = DeepAgentTeamLeadRunner(
            router=self.router,
            policy=self.policy_engine,
            fallback_runner=self.prompt_runner,
        )

    async def initialize(self) -> None:
        await self.app_store.initialize()

    async def aclose(self) -> None:
        """Gracefully close DB & checkpointer connection pools (essential for PostgreSQL)."""
        await self.checkpointer_provider.close()
        await self.app_store.close()

    async def __aenter__(self) -> AgentTeamRuntime:
        await self.initialize()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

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

        async with self.checkpointer_provider.open() as checkpointer:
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
        async with self.checkpointer_provider.open() as checkpointer:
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
        actor_id: str = "",
        approval_channel: str = "api",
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
                await self.app_store.record_approval(
                    thread_id,
                    dec,
                    actor_id=actor_id,
                    channel=approval_channel,
                )

        async with self.checkpointer_provider.open() as checkpointer:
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
                f"[AgentTeamGraph CEO | {'Demo' if self.router.is_demo else 'Live'} Mode]",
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
                    "Click 'Run CEO Plan' or execute `atg plan` to scan repos and generate prioritized work orders."
                )
            if latest_scan:
                parts.append(f"Latest scan covers {len(latest_scan)} repositories.")
            parts.append(
                f'Regarding your question ("{message[:120]}"): focus weekly hours on the highest cashflow-proximity bottleneck and validate with a measurable 14-day metric before adding new scope.'
            )
            return "\n\n".join(parts)

        system_prompt = (
            "You are the AgentTeamGraph AI Chief-of-Staff helping a solo founder reach their monthly revenue goal. "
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
                if (
                    isinstance(val, dict)
                    and "work_orders" in val
                    and val.get("kind") != "mission_hitl"
                ):
                    return PendingApprovalPayload.model_validate(val)
        return None

    @staticmethod
    def _extract_mission_interrupt(snapshot: Any) -> dict[str, Any] | None:
        tasks = getattr(snapshot, "tasks", None) or ()
        for task in tasks:
            interrupts = getattr(task, "interrupts", None) or ()
            for intr in interrupts:
                val = getattr(intr, "value", None)
                if isinstance(val, dict) and (
                    val.get("kind") == "mission_hitl"
                    or "pending_spawns" in val
                    or "work_orders" in val
                ):
                    return dict(val)
        return None

    # ------------------------------------------------------------------
    # v0.2 Generic Hierarchical Mission Control-Plane Runtime Methods
    # ------------------------------------------------------------------

    async def init_mission(
        self,
        *,
        prompt: str,
        workspace_paths: list[str],
        executive_role: str = "",
        preset: str | None = None,
        max_rounds: int = 3,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Compile, validate, and persist a new MissionSpec, root executive agent, and preset agents."""
        await self.initialize()
        tid = thread_id or new_id("thread")
        mission, root_agent = await self.agent_manager.init_mission(
            prompt=prompt,
            workspace_paths=workspace_paths,
            executive_role=executive_role,
            preset=preset,
            max_rounds=max_rounds,
            router=self.router,
            demo=self.demo,
            thread_id=tid,
        )
        agents = await self.agent_manager.list_agents(mission_id=mission.mission_id)
        return {
            "mission_id": mission.mission_id,
            "thread_id": tid,
            "mission": mission.model_dump(mode="json"),
            "root_agent": root_agent.model_dump(mode="json"),
            "agents": [a.model_dump(mode="json") for a in agents],
        }

    async def assign_task(
        self,
        *,
        agent_id: str,
        title: str,
        instruction: str,
        focus_paths: list[str] | None = None,
        acceptance_criteria: list[str] | None = None,
        round_index: int = 1,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Dispatch a scoped AgentAssignment directly to a managed agent and record feedback."""
        await self.initialize()
        agent = await self.app_store.get_agent(agent_id)
        if agent is None:
            raise ValueError(f"Agent `{agent_id}` not found.")
        if agent.status in {
            AgentStatus.PROPOSED,
            AgentStatus.TERMINATED,
            AgentStatus.WAITING_HITL,
        }:
            raise PolicyViolation(
                f"Cannot assign task to agent `{agent_id}` with status `{agent.status.value}`."
            )

        mission = await self.app_store.get_mission(agent.mission_id)
        if mission is None:
            raise ValueError(f"Mission `{agent.mission_id}` not found.")

        assignment = AgentAssignment(
            mission_id=mission.mission_id,
            agent_id=agent.agent_id,
            round_index=round_index,
            title=title,
            instruction=instruction,
            focus_paths=list(focus_paths or ()),
            acceptance_criteria=list(acceptance_criteria or ()),
            dry_run=dry_run,
        )
        self.policy_engine.validate_assignment(mission, agent, assignment)

        await self.app_store.save_assignment(assignment, status="running")
        await self.app_store.update_agent_status(agent.agent_id, AgentStatus.RUNNING)

        telemetry = (
            await LocalWorkspaceScanner().scan_workspaces(mission.workspaces)
            if mission.workspaces
            else []
        )
        if agent.execution_mode == ExecutionMode.DEEP_AGENT:
            feedback = await self.deep_runner.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=self.demo,
            )
        else:
            feedback = await self.prompt_runner.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=self.demo,
            )
        await self.app_store.update_assignment_feedback(assignment.assignment_id, feedback)

        next_status = (
            AgentStatus.IDLE
            if feedback.status == "completed"
            else (AgentStatus.BLOCKED if feedback.status == "blocked" else AgentStatus.FAILED)
        )
        await self.app_store.update_agent_status(agent.agent_id, next_status)
        return {
            "assignment": assignment.model_dump(mode="json"),
            "feedback": feedback.model_dump(mode="json"),
            "agent_status": next_status.value,
        }

    async def get_pending_mission_approval(self, thread_id: str) -> dict[str, Any] | None:
        await self.initialize()
        async with self.checkpointer_provider.open() as checkpointer:
            graph = build_mission_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
                runner=self.prompt_runner,
                deep_runner=self.deep_runner,
                policy=self.policy_engine,
                integrations=self.integrations,
                secrets=self.secrets,
            )
            snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        return self._extract_mission_interrupt(snapshot)

    async def start_mission_run(
        self,
        *,
        mission_id: str,
        instruction: str = "",
        thread_id: str | None = None,
        dry_run: bool | None = None,
        pending_spawns: list[AgentSpec] | None = None,
    ) -> dict[str, Any]:
        """Execute the v0.2 autonomous mission control-plane graph until convergence or HITL interrupt."""
        await self.initialize()
        mission = await self.app_store.get_mission(mission_id)
        if mission is None:
            raise ValueError(f"Mission `{mission_id}` not found.")

        tid = thread_id or new_id("thread")
        plan_id = new_id("plan")
        effective_dry_run = self.demo if dry_run is None else dry_run

        existing_agents = await self.app_store.list_agents(mission_id=mission_id)
        agents_by_id = {a.agent_id: a for a in existing_agents}
        queued_spawns: list[AgentSpec] = list(pending_spawns or ())
        seen_ids = {sp.agent_id for sp in queued_spawns}
        for agent in existing_agents:
            if (
                agent.status == AgentStatus.PROPOSED
                and agent.depth > 0
                and agent.agent_id not in seen_ids
            ):
                queued_spawns.append(agent)
                seen_ids.add(agent.agent_id)

        await self.app_store.save_mission(mission, thread_id=tid, status="running")

        async with self.checkpointer_provider.open() as checkpointer:
            graph = build_mission_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
                runner=self.prompt_runner,
                deep_runner=self.deep_runner,
                policy=self.policy_engine,
                integrations=self.integrations,
                secrets=self.secrets,
            )
            config = {"configurable": {"thread_id": tid}}
            initial_state: dict[str, Any] = {
                "mission": mission,
                "thread_id": tid,
                "plan_id": plan_id,
                "round_index": 1,
                "demo_mode": self.demo,
                "dry_run": effective_dry_run,
                "instruction": instruction,
                "agents_by_id": agents_by_id,
                "pending_spawns": queued_spawns,
            }
            result = await graph.ainvoke(initial_state, config=config)
            snapshot = await graph.aget_state(config)

        return await self._persist_mission_graph_outcome(
            mission=mission,
            thread_id=tid,
            plan_id=plan_id,
            result=result,
            snapshot=snapshot,
        )

    async def resume_mission_run(
        self,
        *,
        thread_id: str,
        decisions: list[ApprovalDecision] | dict[str, Any] | str,
        actor_id: str = "",
        approval_channel: str = "api",
    ) -> dict[str, Any]:
        """Resume a paused v0.2 mission HITL interrupt via Command(resume=...)."""
        await self.initialize()
        resume_payload: Any = (
            decisions
            if isinstance(decisions, (str, dict))
            else {"decisions": [d.model_dump(mode="json") for d in decisions]}
        )

        if isinstance(decisions, list):
            for dec in decisions:
                await self.app_store.record_approval(
                    thread_id,
                    dec,
                    actor_id=actor_id,
                    channel=approval_channel,
                )
        elif isinstance(decisions, dict):
            for item in [
                *(decisions.get("decisions") or []),
                *(decisions.get("spawn_decisions") or []),
            ]:
                dec_obj = (
                    item
                    if isinstance(item, ApprovalDecision)
                    else ApprovalDecision.model_validate(item)
                )
                await self.app_store.record_approval(
                    thread_id,
                    dec_obj,
                    actor_id=actor_id,
                    channel=approval_channel,
                )

        async with self.checkpointer_provider.open() as checkpointer:
            graph = build_mission_graph(
                settings=self.settings,
                checkpointer=checkpointer,
                force_demo=self.demo,
                artifacts_dir=self.artifacts_dir,
                runner=self.prompt_runner,
                deep_runner=self.deep_runner,
                policy=self.policy_engine,
                integrations=self.integrations,
                secrets=self.secrets,
            )
            config = {"configurable": {"thread_id": thread_id}}
            result = await graph.ainvoke(Command(resume=resume_payload), config=config)
            snapshot = await graph.aget_state(config)

        mission: MissionSpec = result["mission"]
        plan_id = str(result.get("plan_id") or new_id("plan"))
        return await self._persist_mission_graph_outcome(
            mission=mission,
            thread_id=thread_id,
            plan_id=plan_id,
            result=result,
            snapshot=snapshot,
        )

    async def get_mission_report(
        self,
        mission_id: str,
        *,
        include_agent_feedbacks: bool = True,
    ) -> dict[str, Any]:
        """Return mission summary, agent org tree, round verdicts, blockers, and report artifacts."""
        await self.initialize()
        mission = await self.app_store.get_mission(mission_id)
        if mission is None:
            raise ValueError(f"Mission `{mission_id}` not found.")

        agent_tree = await self.agent_manager.get_agent_tree(mission_id)
        agents = await self.app_store.list_agents(mission_id=mission_id)
        rounds = await self.app_store.list_mission_rounds(mission_id)
        assignments = await self.app_store.list_assignments(mission_id=mission_id)

        open_blockers: list[str] = []
        if rounds and rounds[-1].remaining_gaps:
            open_blockers.extend(rounds[-1].remaining_gaps)
        for row in assignments:
            fb = row.get("feedback")
            if isinstance(fb, dict):
                for blk in fb.get("blockers", []):
                    if blk not in open_blockers:
                        open_blockers.append(blk)

        briefs_dir = self.artifacts_dir / "briefs"
        artifact_paths: list[str] = []
        markdown_report = ""
        if briefs_dir.is_dir():
            matched = sorted(
                briefs_dir.glob(f"{mission_id}_*.md"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            artifact_paths = [str(p) for p in matched]
            if matched:
                markdown_report = matched[0].read_text(encoding="utf-8")

        return {
            "mission_id": mission.mission_id,
            "mission": mission.model_dump(mode="json"),
            "agents": [a.model_dump(mode="json") for a in agents],
            "agent_tree": agent_tree,
            "agent_count": len(agents),
            "rounds": [r.model_dump(mode="json") for r in rounds],
            "latest_verdict": rounds[-1].model_dump(mode="json") if rounds else None,
            "open_blockers": open_blockers,
            "assignments": assignments if include_agent_feedbacks else [],
            "artifact_paths": artifact_paths,
            "markdown_report": markdown_report,
        }

    async def _persist_mission_graph_outcome(
        self,
        *,
        mission: MissionSpec,
        thread_id: str,
        plan_id: str,
        result: dict[str, Any],
        snapshot: Any,
    ) -> dict[str, Any]:
        for agent in (result.get("agents_by_id") or {}).values():
            await self.app_store.save_agent(agent)

        for asg in result.get("active_assignments") or []:
            await self.app_store.save_assignment(asg, status="completed")

        for fb in result.get("all_feedbacks") or []:
            # Ensure assignment record exists before attaching feedback.
            existing = await self.app_store.list_assignments(
                mission_id=mission.mission_id,
                agent_id=fb.agent_id,
                round_index=fb.round_index,
            )
            if not any(r["assignment_id"] == fb.assignment_id for r in existing):
                placeholder = AgentAssignment(
                    assignment_id=fb.assignment_id,
                    mission_id=mission.mission_id,
                    agent_id=fb.agent_id,
                    round_index=fb.round_index,
                    title=f"Round {fb.round_index} task for {fb.agent_name}",
                    instruction=mission.objective,
                )
                await self.app_store.save_assignment(placeholder, status=fb.status)
            await self.app_store.update_assignment_feedback(fb.assignment_id, fb)

        existing_rounds = await self.app_store.list_mission_rounds(mission.mission_id)
        existing_round_keys = {(r.round_index, r.decision, r.summary) for r in existing_rounds}
        verdicts: list[EvaluationVerdict] = list(result.get("verdicts") or [])
        for verdict in verdicts:
            key = (verdict.round_index, verdict.decision, verdict.summary)
            if key not in existing_round_keys:
                await self.app_store.save_mission_round(mission.mission_id, thread_id, verdict)
                existing_round_keys.add(key)

        for trace_item in result.get("node_trace") or []:
            node, _, msg = trace_item.partition(":")
            await self.app_store.log_run_event(
                thread_id, node.strip(), "node_complete", msg.strip()
            )

        pending = self._extract_mission_interrupt(snapshot)
        if pending is not None:
            await self.app_store.save_mission(mission, thread_id=thread_id, status="waiting_hitl")
            return {
                "status": "interrupted",
                "mission_id": mission.mission_id,
                "thread_id": thread_id,
                "plan_id": plan_id,
                "pending_approval": pending,
                "verdicts": [v.model_dump(mode="json") for v in verdicts],
                "node_trace": list(result.get("node_trace") or []),
            }

        plan: ExecutivePlan | None = result.get("executive_plan")
        if plan is not None:
            await self.app_store.save_plan(plan)
        await self.app_store.save_mission(mission, thread_id=thread_id, status="completed")

        return {
            "status": "completed",
            "mission_id": mission.mission_id,
            "thread_id": thread_id,
            "plan_id": plan_id,
            "report_path": result.get("report_path", ""),
            "plan": plan.model_dump(mode="json") if plan else None,
            "verdicts": [v.model_dump(mode="json") for v in verdicts],
            "feedbacks": [f.model_dump(mode="json") for f in result.get("all_feedbacks") or []],
            "dispatch_results": [
                r.model_dump(mode="json") for r in result.get("dispatch_results") or []
            ],
            "node_trace": list(result.get("node_trace") or []),
        }
