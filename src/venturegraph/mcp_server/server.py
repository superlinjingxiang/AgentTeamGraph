"""FastMCP server allowing host agents (Antigravity / Claude Code / Codex) to drive VentureGraph with zero external LLM API keys."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from venturegraph.adapters.registry import AdapterRegistry
from venturegraph.core.config import RuntimeSettings
from venturegraph.core.schemas import (
    AdapterType,
    ApprovalDecision,
    ExecutivePlan,
    RevenueEntry,
    RiskLevel,
    TrackDiagnosis,
    WorkOrder,
    WorkOrderStatus,
    new_id,
)
from venturegraph.graph.runtime import VentureRuntime
from venturegraph.packs.quant_research.graph import enforce_quant_safety_guardrail
from venturegraph.packs.registry import PackRegistry


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def create_mcp_server(
    *,
    root_dir: Path | None = None,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
    settings: RuntimeSettings | None = None,
) -> FastMCP:
    """Create a configured FastMCP server bound to the VentureGraph runtime."""
    mcp = FastMCP(
        name="venturegraph-ceo",
        instructions=(
            "VentureGraph Multi-Agent Chief-of-Staff MCP Server. "
            "Use these tools to scan the founder's GitHub portfolio, track progress toward their monthly "
            "revenue North Star, run LangGraph multi-agent planning with HITL approval gates, persist "
            "host-agent CEO plans, enforce quant live-trading safety guardrails, and dispatch work orders."
        ),
    )

    def _runtime(override_demo: bool | None = None) -> VentureRuntime:
        return VentureRuntime(
            settings=settings,
            portfolio_path=portfolio_path,
            demo=demo if override_demo is None else override_demo,
            root_dir=root_dir,
        )

    @mcp.tool()
    async def venturegraph_overview() -> str:
        """Return North Star revenue progress, configured tracks, latest scan summary, pending HITL approvals, and revenue totals."""
        rt = _runtime()
        await rt.initialize()
        telemetry = await rt.app_store.get_latest_scan()
        latest_plan = await rt.app_store.get_latest_plan()
        monthly = await rt.app_store.get_monthly_revenue_by_track()
        entries = await rt.app_store.list_revenue_entries(limit=10)
        pending = (
            await rt.get_pending_approval(latest_plan.thread_id)
            if latest_plan is not None
            else None
        )
        logged_total = sum(max(0.0, v) for v in monthly.values())
        ns = rt.portfolio.north_star
        effective_current = max(ns.current_monthly_revenue, logged_total)
        return _json_dumps(
            {
                "founder_name": rt.portfolio.founder_name,
                "portfolio_path": str(rt.resolved_portfolio_path),
                "weekly_hours_budget": rt.portfolio.weekly_hours_budget,
                "north_star": {
                    "current_monthly_revenue": effective_current,
                    "target_monthly_revenue": ns.target_monthly_revenue,
                    "gap_monthly_revenue": max(0.0, ns.target_monthly_revenue - effective_current),
                    "currency": ns.currency,
                    "progress_pct": round(
                        min(100.0, (effective_current / ns.target_monthly_revenue) * 100.0), 1
                    ),
                },
                "tracks": [t.model_dump(mode="json") for t in rt.portfolio.tracks],
                "latest_scan_repo_count": len(telemetry),
                "latest_plan_id": latest_plan.plan_id if latest_plan else None,
                "latest_thread_id": latest_plan.thread_id if latest_plan else None,
                "latest_verdict": latest_plan.strategic_verdict if latest_plan else "",
                "pending_approval": pending.model_dump(mode="json") if pending else None,
                "monthly_revenue_by_track": monthly,
                "recent_revenue_entries": [e.model_dump(mode="json") for e in entries],
            }
        )

    @mcp.tool()
    async def venturegraph_scan_portfolio(use_demo: bool = False) -> str:
        """Scan all repositories in the founder's portfolio (via gh CLI / GitHub API / local git) and return structured telemetry."""
        rt = _runtime(override_demo=True if use_demo else None)
        telemetry = await rt.scan()
        return _json_dumps(
            {
                "scanned_count": len(telemetry),
                "portfolio_path": str(rt.resolved_portfolio_path),
                "telemetry": [t.model_dump(mode="json") for t in telemetry],
            }
        )

    @mcp.tool()
    async def venturegraph_run_ceo_graph(
        focus_track: str = "",
        focus_instruction: str = "",
        dry_run: bool = True,
    ) -> str:
        """Execute the LangGraph CEO StateGraph (parallel Send() Track Packs + HITL interrupt gate). Returns thread_id and pending work order previews."""
        rt = _runtime()
        result = await rt.start_plan_run(
            focus_track=focus_track or None,
            focus_instruction=focus_instruction,
            dry_run=dry_run,
        )
        return _json_dumps(result)

    @mcp.tool()
    async def venturegraph_resume_approval(
        thread_id: str,
        action: str = "approve_all",
        decisions_json: str = "",
    ) -> str:
        """Resume a paused LangGraph HITL thread via Command(resume=...) ONLY after explicit user confirmation.

        Args:
            thread_id: Paused LangGraph thread_id returned by venturegraph_run_ceo_graph.
            action: Shortcut 'approve_all' or 'reject_all' (ignored if decisions_json is provided).
            decisions_json: Optional JSON list of {work_order_id, action, edited_payload?, reviewer_note?}.
        """
        rt = _runtime()
        pending = await rt.get_pending_approval(thread_id)
        if pending is None:
            return _json_dumps(
                {"error": f"No paused LangGraph HITL interrupt found for thread `{thread_id}`."}
            )

        if decisions_json.strip():
            raw = json.loads(decisions_json)
            decisions = [ApprovalDecision.model_validate(item) for item in raw]
            res = await rt.resume_plan_run(thread_id=thread_id, decisions=decisions)
        else:
            if action not in ("approve_all", "reject_all"):
                return _json_dumps({"error": "action must be 'approve_all' or 'reject_all'."})
            res = await rt.resume_plan_run(thread_id=thread_id, decisions=action)
        return _json_dumps(res)

    @mcp.tool()
    async def venturegraph_save_executive_plan(
        strategic_verdict: str,
        weekly_time_allocation_json: str,
        work_orders_json: str,
        markdown_brief: str,
        diagnoses_json: str = "[]",
    ) -> str:
        """Persist a host-agent (Antigravity) synthesized ExecutivePlan into SQLite AppStore and .local/artifacts/briefs/ (zero external API key workflow)."""
        rt = _runtime()
        await rt.initialize()
        allocation: dict[str, float] = json.loads(weekly_time_allocation_json or "{}")
        diagnoses = [TrackDiagnosis.model_validate(d) for d in json.loads(diagnoses_json or "[]")]
        work_orders = [WorkOrder.model_validate(w) for w in json.loads(work_orders_json or "[]")]

        # Enforce quant live-trading safety guardrail on all saved work orders
        quant_orders = [
            w
            for w in work_orders
            if w.created_by_pack == "quant_research" or "quant" in w.track_id.lower()
        ]
        enforce_quant_safety_guardrail(quant_orders)

        plan_id = new_id("plan")
        thread_id = new_id("host")
        ns = rt.portfolio.north_star
        plan = ExecutivePlan(
            plan_id=plan_id,
            thread_id=thread_id,
            north_star_summary=(
                f"{ns.current_monthly_revenue:,.0f} / {ns.target_monthly_revenue:,.0f} "
                f"{ns.currency}/mo ({ns.progress_pct}%)"
            ),
            strategic_verdict=strategic_verdict,
            weekly_time_allocation=allocation,
            diagnoses=diagnoses,
            work_orders=work_orders,
            markdown_brief=markdown_brief,
        )
        await rt.app_store.save_plan(plan)

        briefs_dir = rt.artifacts_dir / "briefs"
        briefs_dir.mkdir(parents=True, exist_ok=True)
        brief_path = briefs_dir / f"{plan_id}.md"
        brief_path.write_text(markdown_brief, encoding="utf-8")

        return _json_dumps(
            {
                "status": "saved",
                "plan_id": plan_id,
                "thread_id": thread_id,
                "brief_path": str(brief_path),
                "work_order_count": len(work_orders),
            }
        )

    @mcp.tool()
    async def venturegraph_dispatch_work_order(
        track_id: str,
        repo_name: str,
        title: str,
        objective: str,
        adapter_type: str = "execplan_export",
        payload_json: str = "{}",
        acceptance_criteria_json: str = "[]",
        dry_run: bool = True,
        created_by_pack: str = "",
    ) -> str:
        """Preview (dry_run=True) or execute (dry_run=False, after user approval) a single work order via VentureGraph adapters."""
        rt = _runtime()
        await rt.initialize()
        adapter_enum = AdapterType(adapter_type)
        payload = json.loads(payload_json or "{}")
        acceptance = [str(x) for x in json.loads(acceptance_criteria_json or "[]")]

        wo = WorkOrder(
            track_id=track_id,
            repo_name=repo_name,
            title=title,
            objective=objective,
            adapter_type=adapter_enum,
            risk_level=RiskLevel.WRITE_LOW
            if adapter_enum == AdapterType.EXECPLAN_EXPORT
            else RiskLevel.WRITE_HIGH,
            payload=payload,
            acceptance_criteria=acceptance,
            status=WorkOrderStatus.APPROVED,
            created_by_pack=created_by_pack or track_id,
        )

        # Always enforce quant live-trading safety guardrail
        if "quant" in track_id.lower() or created_by_pack == "quant_research":
            enforce_quant_safety_guardrail([wo])

        registry = AdapterRegistry(settings=rt.settings)
        preview = registry.preview(wo, rt.portfolio)
        result = await registry.dispatch(
            work_order=wo,
            config=rt.portfolio,
            artifacts_dir=rt.artifacts_dir,
            dry_run=dry_run,
        )
        return _json_dumps(
            {
                "preview": preview,
                "dispatch_result": result.model_dump(mode="json"),
            }
        )

    @mcp.tool()
    async def venturegraph_log_revenue(
        track_id: str,
        amount: float,
        period_month: str = "",
        category: str = "revenue",
        note: str = "",
    ) -> str:
        """Log monthly side-hustle revenue or expense toward the North Star target."""
        rt = _runtime()
        await rt.initialize()
        month = period_month or datetime.now(UTC).strftime("%Y-%m")
        entry = RevenueEntry(
            track_id=track_id,
            period_month=month,
            amount=amount,
            currency=rt.portfolio.north_star.currency,
            category=category,
            note=note,
        )
        saved = await rt.app_store.add_revenue_entry(entry)
        monthly = await rt.app_store.get_monthly_revenue_by_track(period_month=month)
        return _json_dumps(
            {
                "saved_entry": saved.model_dump(mode="json"),
                "month_totals_by_track": monthly,
            }
        )

    @mcp.tool()
    async def venturegraph_list_packs() -> str:
        """List installed pluggable LangGraph Track Packs."""
        return _json_dumps({"packs": PackRegistry().list_packs()})

    return mcp


def run_stdio_server(
    *,
    root_dir: Path | None = None,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
) -> None:
    """Start the VentureGraph MCP server over stdio."""
    server = create_mcp_server(root_dir=root_dir, portfolio_path=portfolio_path, demo=demo)
    server.run(transport="stdio")
