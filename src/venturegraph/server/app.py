"""FastAPI application with SSE run streaming, HITL approval resume, and static Web UI hosting."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from venturegraph.core.config import RuntimeSettings, find_project_root
from venturegraph.core.schemas import (
    ApprovalAction,
    ApprovalDecision,
    RevenueEntry,
    WorkOrderStatus,
)
from venturegraph.graph.runtime import VentureRuntime
from venturegraph.packs.registry import PackRegistry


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


class RevenueCreateRequest(BaseModel):
    track_id: str
    period_month: str
    amount: float
    category: str = "revenue"
    note: str = ""


class ChatMessageRequest(BaseModel):
    message: str


def create_app(
    *,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
    root_dir: Path | None = None,
    settings: RuntimeSettings | None = None,
) -> FastAPI:
    runtime = VentureRuntime(
        settings=settings,
        portfolio_path=portfolio_path,
        demo=demo,
        root_dir=root_dir,
    )
    pack_registry = PackRegistry()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await runtime.initialize()
        yield

    api = FastAPI(
        title="VentureGraph API",
        version="0.1.0",
        description="LangGraph Multi-Agent Chief-of-Staff API for solo founders & side-hustle portfolios.",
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
        return {
            "status": "ok",
            "demo_mode": runtime.demo,
            "llm_mode": "demo" if runtime.router.is_demo else "live",
            "portfolio_file": runtime.resolved_portfolio_path.name,
            "tracks_count": len(runtime.portfolio.tracks),
        }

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
            yield f"data: {json.dumps({'type': 'started', 'message': 'VentureGraph CEO graph started'}, ensure_ascii=False)}\n\n"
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
        if pending is None:
            raise HTTPException(status_code=404, detail="No pending approval for this thread.")
        return pending.model_dump(mode="json")

    @api.post("/api/approvals/{thread_id}/resume")
    async def resume_approval(thread_id: str, req: ResumeApprovalRequest) -> dict[str, Any]:
        pending = await runtime.get_pending_approval(thread_id)
        if pending is None:
            raise HTTPException(status_code=404, detail="No paused HITL thread found to resume.")

        if req.mode in ("approve_all", "reject_all"):
            return await runtime.resume_plan_run(thread_id=thread_id, decisions=req.mode)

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
            return await runtime.resume_plan_run(thread_id=thread_id, decisions=decisions)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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
