"""FastAPI application with SSE run streaming, HITL approval resume, and static Web UI hosting."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agentteamgraph.adapters.approval_gateway import (
    InboundApprovalError,
    InboundApprovalGateway,
)
from agentteamgraph.agents.preset_loader import list_presets
from agentteamgraph.config.integrations import IntegrationRegistry
from agentteamgraph.core.auth import ActorContext, AuthError, Role, build_auth_provider
from agentteamgraph.core.config import RuntimeSettings, find_project_root
from agentteamgraph.core.policy import PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentStatus,
    ApprovalAction,
    ApprovalDecision,
    ExecutionMode,
    RevenueEntry,
    RiskLevel,
    SubAgentProfile,
    WorkOrderStatus,
)
from agentteamgraph.evolution import (
    CandidateTask,
    EvaluatorSpec,
    EvolutionEngine,
    EvolutionMode,
    ExperimentVerdict,
    WorktreeError,
)
from agentteamgraph.graph.runtime import AgentTeamRuntime
from agentteamgraph.observers import (
    AntigravityTranscriptObserver,
    CodexSessionObserver,
    ObserverRegistry,
    resolve_local_brand_icon,
)
from agentteamgraph.packs.registry import PackRegistry
from agentteamgraph.server.growth_routes import build_growth_router


class PlanRunRequest(BaseModel):
    focus_track: str | None = None
    focus_instruction: str = ""
    dry_run: bool | None = None


class ApprovalDecisionItem(BaseModel):
    work_order_id: str
    action: ApprovalAction
    edited_payload: dict[str, Any] | None = None
    reviewer_note: str = ""


class ResumeApprovalRequest(BaseModel):
    mode: str | None = Field(
        default=None, description="Optional shortcut: approve_all | reject_all"
    )
    decisions: list[ApprovalDecisionItem] = Field(default_factory=list)
    spawn_decisions: list[ApprovalDecisionItem] = Field(default_factory=list)


class RevenueCreateRequest(BaseModel):
    track_id: str
    period_month: str
    amount: float
    category: str = "revenue"
    note: str = ""


class ChatMessageRequest(BaseModel):
    message: str


class MissionCreateRequest(BaseModel):
    prompt: str
    workspace_paths: list[str] = Field(default_factory=list)
    executive_role: str = ""
    preset: str | None = None
    max_rounds: int = Field(default=3, ge=1, le=20)


class MissionRunRequest(BaseModel):
    instruction: str = ""
    dry_run: bool = True


class AgentSpawnRequest(BaseModel):
    mission_id: str
    parent_id: str
    name: str
    role: str
    system_prompt: str
    mission: str = ""
    workspace_ids: list[str] | None = None
    allowed_paths: list[str] | None = None
    allowed_adapters: list[AdapterType] | None = None
    allowed_local_tools: list[str] | None = None
    allowed_mcp_servers: list[str] | None = None
    allowed_integration_profiles: list[str] | None = None
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY
    execution_mode: ExecutionMode = ExecutionMode.LANGGRAPH_PROMPT
    subagent_profiles: list[SubAgentProfile] = Field(default_factory=list)
    use_code_interpreter: bool = True
    timeout_seconds: int = Field(default=180, ge=10, le=1800)


class AgentTerminateRequest(BaseModel):
    reason: str = "terminated by executive"
    cascade: bool = True


class ExperimentRunRequest(BaseModel):
    repo_path: str
    title: str
    objective: str
    mode: EvolutionMode = EvolutionMode.TOURNAMENT
    evaluator: EvaluatorSpec
    candidates: list[CandidateTask] = Field(min_length=1, max_length=6)
    mission_id: str = ""
    dry_run: bool = True
    max_concurrency: int = Field(default=3, ge=1, le=6)
    candidate_timeout_seconds: int = Field(default=300, ge=30, le=1800)
    require_hitl_review: bool = True


class ExperimentVerdictUpdateRequest(BaseModel):
    verdict: ExperimentVerdict
    lesson: str = ""


def create_app(
    *,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
    root_dir: Path | None = None,
    settings: RuntimeSettings | None = None,
    integrations: IntegrationRegistry | None = None,
) -> FastAPI:
    runtime = AgentTeamRuntime(
        settings=settings,
        portfolio_path=portfolio_path,
        demo=demo,
        root_dir=root_dir,
        integrations=integrations,
    )
    pack_registry = PackRegistry()
    auth_provider = build_auth_provider(runtime.settings.auth)
    approval_gateway = InboundApprovalGateway(integrations=runtime.integrations)
    observer_cfg = runtime.settings.observer
    observer_registry = ObserverRegistry(
        [
            AntigravityTranscriptObserver(
                observer_cfg.resolve_antigravity_brain_dir(demo=demo),
                active_window_seconds=observer_cfg.active_window_seconds,
                secrets=runtime.secrets,
                enable_live_service=not demo,
            ),
            CodexSessionObserver(
                observer_cfg.resolve_codex_sessions_dir(demo=demo),
                active_window_seconds=observer_cfg.active_window_seconds,
                secrets=runtime.secrets,
            ),
        ]
    )

    def _require_roles(*roles: Role) -> Any:
        async def _dep(request: Request) -> ActorContext:
            try:
                actor = auth_provider.authenticate(request.headers)
                auth_provider.authorize(actor, required_roles=roles)
                return actor
            except AuthError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        return Depends(_dep)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await runtime.initialize()
        try:
            yield
        finally:
            await runtime.aclose()

    api = FastAPI(
        title="AgentTeamGraph API",
        version="0.4.0",
        description="LangGraph Hierarchical Multi-Agent Executive Control Plane API.",
        lifespan=lifespan,
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @api.get("/api/health")
    async def health() -> dict[str, Any]:
        db_ok = await runtime.app_store.health_check()
        return {
            "status": "ok" if db_ok else "degraded",
            "demo_mode": runtime.demo,
            "llm_mode": "demo" if runtime.router.is_demo else "live",
            "storage_backend": runtime.app_store.dialect.value,
            "checkpointer_backend": runtime.checkpointer_provider.backend_name,
            "db_healthy": db_ok,
            "auth_mode": runtime.settings.auth.mode,
            "integrations_count": len(runtime.integrations.list_profiles()),
            "portfolio_file": runtime.resolved_portfolio_path.name,
            "tracks_count": len(runtime.portfolio.tracks),
        }

    @api.get("/api/integrations")
    async def list_integrations(
        kind: str | None = None,
        _actor: ActorContext = _require_roles(Role.VIEWER, Role.OPERATOR, Role.APPROVER),
    ) -> dict[str, Any]:
        profiles = runtime.integrations.list_safe_summaries(kind=kind)
        return {"count": len(profiles), "profiles": profiles}

    @api.get("/api/overview")
    async def overview() -> dict[str, Any]:
        telemetry = await runtime.app_store.get_latest_scan()
        latest_plan = await runtime.app_store.get_latest_plan()
        work_orders = await runtime.app_store.list_work_orders(limit=30)
        revenue_entries = await runtime.app_store.list_revenue_entries(limit=50)
        monthly_by_track = await runtime.app_store.get_monthly_revenue_by_track()
        run_events = await runtime.app_store.list_run_events(limit=30)

        # Check whether the latest plan thread has a paused LangGraph HITL interrupt
        pending_approval = None
        if latest_plan is not None:
            pending_obj = await runtime.get_pending_approval(latest_plan.thread_id)
            if pending_obj is not None:
                pending_approval = pending_obj.model_dump(mode="json")

        # Merge logged revenue into current MRR view
        logged_total = sum(max(0.0, v) for v in monthly_by_track.values())
        ns = runtime.portfolio.north_star
        effective_current = max(ns.current_monthly_revenue, logged_total)
        progress_pct = (
            round(min(100.0, (effective_current / ns.target_monthly_revenue) * 100.0), 1)
            if ns.target_monthly_revenue > 0
            else 0.0
        )

        return {
            "founder_name": runtime.portfolio.founder_name,
            "weekly_hours_budget": runtime.portfolio.weekly_hours_budget,
            "demo_mode": runtime.demo,
            "llm_mode": "demo" if runtime.router.is_demo else "live",
            "north_star": {
                **ns.model_dump(mode="json"),
                "current_monthly_revenue": effective_current,
                "gap_monthly_revenue": max(0.0, ns.target_monthly_revenue - effective_current),
                "progress_pct": progress_pct,
            },
            "tracks": [t.model_dump(mode="json") for t in runtime.portfolio.tracks],
            "packs": pack_registry.list_packs(),
            "telemetry": [t.model_dump(mode="json") for t in telemetry],
            "latest_plan": latest_plan.model_dump(mode="json") if latest_plan else None,
            "pending_approval": pending_approval,
            "work_orders": work_orders,
            "revenue_entries": [e.model_dump(mode="json") for e in revenue_entries],
            "monthly_by_track": monthly_by_track,
            "run_events": run_events,
        }

    @api.post("/api/scan")
    async def trigger_scan() -> dict[str, Any]:
        telemetry = await runtime.scan()
        return {
            "scanned_count": len(telemetry),
            "telemetry": [t.model_dump(mode="json") for t in telemetry],
        }

    @api.post("/api/runs/plan")
    async def start_plan(req: PlanRunRequest) -> dict[str, Any]:
        return await runtime.start_plan_run(
            focus_track=req.focus_track,
            focus_instruction=req.focus_instruction,
            dry_run=req.dry_run,
        )

    @api.get("/api/runs/plan/stream")
    async def stream_plan(
        focus_track: str | None = None,
        focus_instruction: str = "",
        dry_run: bool | None = None,
    ) -> StreamingResponse:
        async def _event_gen() -> AsyncIterator[str]:
            yield f"data: {json.dumps({'type': 'started', 'message': 'AgentTeamGraph CEO graph started'}, ensure_ascii=False)}\n\n"
            result = await runtime.start_plan_run(
                focus_track=focus_track,
                focus_instruction=focus_instruction,
                dry_run=dry_run,
            )
            for item in result.get("node_trace", []):
                yield f"data: {json.dumps({'type': 'trace', 'step': item}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'result', 'payload': result}, ensure_ascii=False)}\n\n"

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @api.get("/api/approvals/{thread_id}")
    async def get_approval(thread_id: str) -> dict[str, Any]:
        pending = await runtime.get_pending_approval(thread_id)
        if pending is not None:
            return pending.model_dump(mode="json")
        mission_pending = await runtime.get_pending_mission_approval(thread_id)
        if mission_pending is not None:
            return mission_pending
        raise HTTPException(status_code=404, detail="No pending approval for this thread.")

    @api.post("/api/approvals/{thread_id}/resume")
    async def resume_approval(
        thread_id: str,
        req: ResumeApprovalRequest,
        actor: ActorContext = _require_roles(Role.APPROVER),
    ) -> dict[str, Any]:
        pending = await runtime.get_pending_approval(thread_id)
        if pending is not None:
            if req.mode in ("approve_all", "reject_all"):
                return await runtime.resume_plan_run(
                    thread_id=thread_id,
                    decisions=req.mode,
                    actor_id=actor.actor_id,
                    approval_channel="api",
                )
            if req.mode is not None:
                raise HTTPException(
                    status_code=400, detail="mode must be 'approve_all' or 'reject_all'."
                )
            decisions = [
                ApprovalDecision(
                    work_order_id=item.work_order_id,
                    action=item.action,
                    edited_payload=item.edited_payload,
                    reviewer_note=item.reviewer_note,
                )
                for item in req.decisions
            ]
            try:
                return await runtime.resume_plan_run(
                    thread_id=thread_id,
                    decisions=decisions,
                    actor_id=actor.actor_id,
                    approval_channel="api",
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        mission_pending = await runtime.get_pending_mission_approval(thread_id)
        if mission_pending is None:
            raise HTTPException(status_code=404, detail="No paused HITL thread found to resume.")

        mission_decisions: list[ApprovalDecision] | dict[str, Any] | str
        if req.mode in ("approve_all", "reject_all"):
            mission_decisions = req.mode
        elif req.mode is not None:
            raise HTTPException(
                status_code=400, detail="mode must be 'approve_all' or 'reject_all'."
            )
        else:
            wo_decisions = [
                ApprovalDecision(
                    work_order_id=item.work_order_id,
                    action=item.action,
                    edited_payload=item.edited_payload,
                    reviewer_note=item.reviewer_note,
                )
                for item in req.decisions
            ]
            if req.spawn_decisions:
                spawn_decs = [
                    ApprovalDecision(
                        work_order_id=item.work_order_id,
                        action=item.action,
                        edited_payload=item.edited_payload,
                        reviewer_note=item.reviewer_note,
                    )
                    for item in req.spawn_decisions
                ]
                mission_decisions = {
                    "decisions": [d.model_dump(mode="json") for d in wo_decisions],
                    "spawn_decisions": [d.model_dump(mode="json") for d in spawn_decs],
                }
            else:
                mission_decisions = wo_decisions

        try:
            return await runtime.resume_mission_run(
                thread_id=thread_id,
                decisions=mission_decisions,
                actor_id=actor.actor_id,
                approval_channel="api",
            )
        except PolicyViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/webhooks/{channel}/approval")
    async def inbound_approval_webhook(
        channel: str,
        request: Request,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Webhook body must be a JSON object.")
        try:
            return await approval_gateway.handle_webhook(
                channel_name=channel,
                payload=payload,
                headers=request.headers,
                runtime=runtime,
                profile_id=profile_id,
            )
        except InboundApprovalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except PolicyViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @api.post("/api/webhooks/feishu/card-action")
    async def feishu_card_action_webhook(
        request: Request,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        return await inbound_approval_webhook("feishu", request, profile_id=profile_id)

    @api.get("/api/work-orders")
    async def list_work_orders(status: WorkOrderStatus | None = None) -> dict[str, Any]:
        items = await runtime.app_store.list_work_orders(status=status)
        return {"items": items}

    @api.get("/api/revenue")
    async def list_revenue() -> dict[str, Any]:
        entries = await runtime.app_store.list_revenue_entries()
        monthly = await runtime.app_store.get_monthly_revenue_by_track()
        return {
            "entries": [e.model_dump(mode="json") for e in entries],
            "monthly_by_track": monthly,
        }

    @api.post("/api/revenue")
    async def add_revenue(req: RevenueCreateRequest) -> dict[str, Any]:
        entry = RevenueEntry(
            track_id=req.track_id,
            period_month=req.period_month,
            amount=req.amount,
            currency=runtime.portfolio.north_star.currency,
            category=req.category,
            note=req.note,
        )
        saved = await runtime.app_store.add_revenue_entry(entry)
        return saved.model_dump(mode="json")

    @api.get("/api/chat/{thread_id}")
    async def get_chat(thread_id: str) -> dict[str, Any]:
        messages = await runtime.app_store.list_chat_messages(thread_id)
        return {"thread_id": thread_id, "messages": messages}

    @api.post("/api/chat/{thread_id}")
    async def send_chat(thread_id: str, req: ChatMessageRequest) -> dict[str, Any]:
        if not req.message.strip():
            raise HTTPException(status_code=400, detail="Message cannot be empty.")
        reply = await runtime.war_room_chat(thread_id, req.message.strip())
        return reply

    # ------------------------------------------------------------------
    # v0.2 Generic Control-Plane REST Endpoints
    # ------------------------------------------------------------------

    @api.get("/api/missions")
    async def list_missions(
        status: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        records = await runtime.app_store.list_mission_records(status=status, limit=limit)
        missions = [record["mission"] for record in records]
        summaries = [
            {
                "mission_id": record["mission_id"],
                "thread_id": record["thread_id"],
                "title": record["title"],
                "preset": record["preset"],
                "status": record["status"],
                "executive_role": record["mission"].executive_role,
                "objective": record["mission"].objective,
                "workspace_count": len(record["mission"].workspaces),
                "max_rounds": record["mission"].budget.max_rounds,
                "created_at": record["created_at"],
                "updated_at": record["updated_at"],
            }
            for record in records
        ]
        return {
            "count": len(missions),
            "missions": [m.model_dump(mode="json") for m in missions],
            "summaries": summaries,
        }

    @api.post("/api/missions")
    async def create_mission(
        req: MissionCreateRequest,
        _actor: ActorContext = _require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        if not req.prompt.strip():
            raise HTTPException(status_code=400, detail="Mission prompt cannot be empty.")
        try:
            return await runtime.init_mission(
                prompt=req.prompt,
                workspace_paths=req.workspace_paths,
                executive_role=req.executive_role,
                preset=req.preset.strip() if req.preset and req.preset.strip() else None,
                max_rounds=req.max_rounds,
            )
        except PolicyViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/missions/{mission_id}/run")
    async def run_mission(
        mission_id: str,
        req: MissionRunRequest | None = None,
        _actor: ActorContext = _require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        body = req or MissionRunRequest()
        try:
            return await runtime.start_mission_run(
                mission_id=mission_id,
                instruction=body.instruction,
                dry_run=body.dry_run,
            )
        except PolicyViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (KeyError, LookupError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @api.get("/api/missions/{mission_id}/report")
    async def get_mission_report(
        mission_id: str,
        include_agent_feedbacks: bool = True,
    ) -> dict[str, Any]:
        try:
            return await runtime.get_mission_report(
                mission_id,
                include_agent_feedbacks=include_agent_feedbacks,
            )
        except (KeyError, LookupError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/missions/{mission_id}/rounds")
    async def list_mission_rounds(mission_id: str, limit: int = 50) -> dict[str, Any]:
        mission = await runtime.app_store.get_mission(mission_id)
        if mission is None:
            raise HTTPException(status_code=404, detail=f"Mission `{mission_id}` not found.")
        rounds = await runtime.app_store.list_mission_rounds(mission_id, limit=limit)
        return {
            "mission_id": mission_id,
            "count": len(rounds),
            "rounds": [r.model_dump(mode="json") for r in rounds],
        }

    @api.get("/api/agents")
    async def list_agents(
        mission_id: str | None = None,
        status: AgentStatus | None = None,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        agents = await runtime.agent_manager.list_agents(
            mission_id=mission_id,
            status=status,
            parent_id=parent_id,
        )
        tree = await runtime.agent_manager.get_agent_tree(mission_id)
        return {
            "count": len(agents),
            "agents": [a.model_dump(mode="json") for a in agents],
            "tree": tree,
        }

    @api.post("/api/agents")
    async def spawn_agent(
        req: AgentSpawnRequest,
        _actor: ActorContext = _require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        try:
            spec, requires_hitl = await runtime.agent_manager.spawn_agent(
                mission_id=req.mission_id,
                parent_id=req.parent_id,
                name=req.name,
                role=req.role,
                system_prompt=req.system_prompt,
                workspace_ids=req.workspace_ids,
                allowed_paths=req.allowed_paths,
                allowed_adapters=req.allowed_adapters,
                allowed_local_tools=req.allowed_local_tools,
                allowed_mcp_servers=req.allowed_mcp_servers,
                allowed_integration_profiles=req.allowed_integration_profiles,
                risk_ceiling=req.risk_ceiling,
                mission=req.mission,
                execution_mode=req.execution_mode,
                subagent_profiles=req.subagent_profiles,
                use_code_interpreter=req.use_code_interpreter,
                timeout_seconds=req.timeout_seconds,
            )
        except PolicyViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (KeyError, LookupError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc

        return {
            "status": spec.status.value,
            "requires_hitl": requires_hitl,
            "agent": spec.model_dump(mode="json"),
        }

    @api.post("/api/agents/{agent_id}/terminate")
    async def terminate_agent(
        agent_id: str,
        req: AgentTerminateRequest | None = None,
        _actor: ActorContext = _require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        body = req or AgentTerminateRequest()
        try:
            terminated = await runtime.agent_manager.terminate_agent(
                agent_id,
                reason=body.reason,
                cascade=body.cascade,
            )
        except (KeyError, LookupError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return {
            "status": "terminated",
            "terminated_count": len(terminated),
            "terminated_agent_ids": [a.agent_id for a in terminated],
            "terminated_agents": [a.model_dump(mode="json") for a in terminated],
        }

    @api.get("/api/presets")
    async def get_presets() -> dict[str, Any]:
        presets = list_presets()
        return {
            "count": len(presets),
            "presets": presets,
        }

    # ------------------------------------------------------------------
    # Evolution & Parallel Worktree Experiment Ledger Endpoints
    # ------------------------------------------------------------------

    @api.get("/api/experiments")
    async def list_experiments(
        repo_path: str | None = None,
        mission_id: str | None = None,
        mode: EvolutionMode | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        bounded = max(1, min(200, limit))
        records = await runtime.app_store.list_experiments(
            repo_path=repo_path,
            mission_id=mission_id,
            mode=mode,
            limit=bounded,
        )
        summary = await runtime.app_store.get_efficiency_summary(repo_path=repo_path)
        return {
            "count": len(records),
            "summary": summary,
            "experiments": [r.model_dump(mode="json") for r in records],
        }

    @api.get("/api/experiments/{experiment_id}")
    async def get_experiment(experiment_id: str) -> dict[str, Any]:
        record = await runtime.app_store.get_experiment(experiment_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Experiment `{experiment_id}` not found.")
        return record.model_dump(mode="json")

    @api.post("/api/experiments/run")
    async def run_experiment(
        req: ExperimentRunRequest,
        _actor: ActorContext = _require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        engine = EvolutionEngine(
            artifacts_dir=runtime.artifacts_dir,
            integrations=runtime.integrations,
            app_store=runtime.app_store,
        )
        try:
            if req.dry_run:
                return await engine.preview_generation(
                    repo_path=req.repo_path,
                    title=req.title,
                    objective=req.objective,
                    mode=req.mode,
                    evaluator=req.evaluator,
                    candidates=req.candidates,
                    mission_id=req.mission_id,
                )
            record = await engine.run_generation(
                repo_path=req.repo_path,
                title=req.title,
                objective=req.objective,
                mode=req.mode,
                evaluator=req.evaluator,
                candidates=req.candidates,
                mission_id=req.mission_id,
                max_concurrency=req.max_concurrency,
                candidate_timeout_seconds=req.candidate_timeout_seconds,
                require_hitl_review=req.require_hitl_review,
            )
            return {
                "dry_run": False,
                "experiment": record.model_dump(mode="json"),
            }
        except (WorktreeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/experiments/{experiment_id}/verdict")
    async def update_experiment_verdict(
        experiment_id: str,
        req: ExperimentVerdictUpdateRequest,
        _actor: ActorContext = _require_roles(Role.APPROVER),
    ) -> dict[str, Any]:
        updated = await runtime.app_store.update_experiment_verdict(
            experiment_id,
            req.verdict,
            lesson=req.lesson,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Experiment `{experiment_id}` not found.")
        return updated.model_dump(mode="json")

    # ------------------------------------------------------------------
    # Live Read-Only Session Observer Endpoints (Antigravity, etc.)
    # ------------------------------------------------------------------

    @api.get("/api/sessions")
    async def list_observed_sessions(
        limit: int = 30,
        active_only: bool = False,
        source: str | None = None,
        _actor: ActorContext = _require_roles(Role.VIEWER, Role.OPERATOR, Role.APPROVER),
    ) -> dict[str, Any]:
        bounded = max(1, min(200, limit))
        return await asyncio.to_thread(
            observer_registry.snapshot,
            limit=bounded,
            active_only=active_only,
            source=source,
        )

    @api.get("/api/sessions/stream")
    async def stream_observed_sessions(
        request: Request,
        limit: int = 30,
        active_only: bool = False,
        source: str | None = None,
        interval_seconds: float = 2.0,
        max_events: int | None = None,
        _actor: ActorContext = _require_roles(Role.VIEWER, Role.OPERATOR, Role.APPROVER),
    ) -> StreamingResponse:
        bounded_limit = max(1, min(200, limit))
        poll_interval = max(1.0, min(30.0, interval_seconds))

        async def _event_gen() -> AsyncIterator[str]:
            sent = 0
            while True:
                if await request.is_disconnected():
                    break
                snap = await asyncio.to_thread(
                    observer_registry.snapshot,
                    limit=bounded_limit,
                    active_only=active_only,
                    source=source,
                )
                yield f"event: snapshot\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n"
                sent += 1
                if max_events is not None and sent >= max_events:
                    break
                await asyncio.sleep(poll_interval)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @api.get("/api/observers/icons/{source}")
    async def get_observer_brand_icon(
        source: str,
        theme: str = "dark",
    ) -> FileResponse:
        resolved = resolve_local_brand_icon(
            source,
            data_dir=runtime.settings.data_dir(root_dir),
            theme=theme,
            demo=demo,
        )
        if resolved is None:
            raise HTTPException(status_code=404, detail=f"No local brand icon for `{source}`.")
        icon_path, media_type = resolved
        return FileResponse(
            icon_path,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @api.get("/api/sessions/{session_id}")
    async def get_observed_session(
        session_id: str,
        events_limit: int = 80,
        _actor: ActorContext = _require_roles(Role.VIEWER, Role.OPERATOR, Role.APPROVER),
    ) -> dict[str, Any]:
        bounded_events = max(0, min(300, events_limit))
        detail = await asyncio.to_thread(
            observer_registry.get_session,
            session_id,
            events_limit=bounded_events,
        )
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Session `{session_id}` not found.")
        return detail.model_dump(mode="json")

    api.include_router(
        build_growth_router(
            data_dir=runtime.settings.data_dir(root_dir),
            secret_resolver=runtime.secrets,
            require_roles=_require_roles,
        )
    )

    # Serve built Vite frontend if present
    dist_dir = (root_dir or find_project_root()) / "web" / "dist"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            api.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @api.get("/{full_path:path}")
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found.")
            candidate = dist_dir / full_path
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return api
