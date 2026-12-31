"""FastMCP server allowing host agents (Antigravity / Claude Code / Codex) to drive AgentTeamGraph with zero external LLM API keys."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.policy import PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentStatus,
    ApprovalDecision,
    ExecutionMode,
    ExecutivePlan,
    RevenueEntry,
    RiskLevel,
    SubAgentProfile,
    TrackDiagnosis,
    WorkOrder,
    WorkOrderStatus,
    new_id,
)
from agentteamgraph.evolution import (
    CandidateTask,
    EvaluatorSpec,
    EvolutionEngine,
    EvolutionMode,
    WorktreeError,
)
from agentteamgraph.graph.runtime import AgentTeamRuntime
from agentteamgraph.packs.quant_research.graph import enforce_quant_safety_guardrail
from agentteamgraph.packs.registry import PackRegistry


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _parse_str_list(raw: str, *, allow_delimited: bool = False) -> list[str]:
    """Parse a JSON string array or (optionally) comma/newline-delimited string into a list."""
    text = raw.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        if not allow_delimited:
            raise
        if Path(text).exists():
            return [text]
        items: list[str] = []
        for line in text.splitlines():
            for chunk in line.split(","):
                cleaned = chunk.strip().strip('"').strip("'")
                if cleaned:
                    items.append(cleaned)
        return items

    if isinstance(parsed, list):
        return [str(item).strip() for item in parsed if str(item).strip()]
    if isinstance(parsed, str):
        cleaned = parsed.strip()
        if not cleaned:
            return []
        if allow_delimited and not Path(cleaned).exists():
            return [
                chunk.strip()
                for line in cleaned.splitlines()
                for chunk in line.split(",")
                if chunk.strip()
            ]
        return [cleaned]
    raise ValueError(f"Expected a JSON list of strings, got {type(parsed).__name__}.")


def create_mcp_server(
    *,
    root_dir: Path | None = None,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
    settings: RuntimeSettings | None = None,
) -> FastMCP:
    """Create a configured FastMCP server bound to the AgentTeamGraph runtime."""
    mcp = FastMCP(
        name="agentteamgraph",
        instructions=(
            "AgentTeamGraph Multi-Agent Executive Control Plane MCP Server. "
            "Use `atg_*` tools to compile missions, dynamically spawn/manage scoped sub-agents, "
            "run bounded LangGraph autonomous feedback loops, and resume HITL approval gates. "
            "Use `atg_portfolio_*` tools for the Solo-Founder portfolio preset workflow."
        ),
    )

    def _runtime(override_demo: bool | None = None) -> AgentTeamRuntime:
        return AgentTeamRuntime(
            settings=settings,
            portfolio_path=portfolio_path,
            demo=demo if override_demo is None else override_demo,
            root_dir=root_dir,
        )

    @mcp.tool()
    async def atg_portfolio_overview() -> str:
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
    async def atg_portfolio_scan(use_demo: bool = False) -> str:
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
    async def atg_portfolio_run_ceo_graph(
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
    async def atg_portfolio_resume_approval(
        thread_id: str,
        action: str = "approve_all",
        decisions_json: str = "",
    ) -> str:
        """Resume a paused LangGraph HITL thread via Command(resume=...) ONLY after explicit user confirmation.

        Args:
            thread_id: Paused LangGraph thread_id returned by atg_portfolio_run_ceo_graph.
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
    async def atg_portfolio_save_plan(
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
    async def atg_portfolio_dispatch_work_order(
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
        """Preview (dry_run=True) or execute (dry_run=False, after user approval) a single work order via AgentTeamGraph adapters."""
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
    async def atg_portfolio_log_revenue(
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
    async def atg_portfolio_list_packs() -> str:
        """List installed pluggable LangGraph Track Packs."""
        return _json_dumps({"packs": PackRegistry().list_packs()})

    # ------------------------------------------------------------------
    # v0.2 Generic Hierarchical Control-Plane MCP Tools (atg_*)
    # ------------------------------------------------------------------

    @mcp.tool()
    async def atg_init_mission(
        prompt: str,
        workspace_paths_json: str = "[]",
        executive_role: str = "",
        preset: str = "",
        max_rounds: int = 3,
    ) -> str:
        """Compile a natural-language prompt and workspace paths into a MissionSpec and root executive agent."""
        try:
            workspace_paths = _parse_str_list(workspace_paths_json, allow_delimited=True)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_dumps({"error": f"Invalid workspace_paths_json: {exc}"})

        rt = _runtime()
        try:
            result = await rt.init_mission(
                prompt=prompt,
                workspace_paths=workspace_paths,
                executive_role=executive_role,
                preset=preset.strip() or None,
                max_rounds=max_rounds,
            )
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (ValueError, FileNotFoundError) as exc:
            return _json_dumps({"error": str(exc)})
        return _json_dumps(result)

    @mcp.tool()
    async def atg_spawn_agent(
        mission_id: str,
        parent_id: str,
        name: str,
        role: str,
        system_prompt: str,
        workspace_ids_json: str = "[]",
        allowed_paths_json: str = "[]",
        allowed_adapters_json: str = '["execplan_export"]',
        risk_ceiling: str = "read_only",
        execution_mode: str = "langgraph_prompt",
        subagent_profiles_json: str = "[]",
        use_code_interpreter: bool = True,
    ) -> str:
        """Spawn a scoped sub-agent under parent_id with monotonic PolicyEngine permission attenuation."""
        try:
            workspace_ids = _parse_str_list(workspace_ids_json, allow_delimited=True)
            allowed_paths = _parse_str_list(allowed_paths_json, allow_delimited=True)
            raw_adapters = _parse_str_list(allowed_adapters_json, allow_delimited=True)
            adapters = (
                [AdapterType(item) for item in raw_adapters]
                if raw_adapters
                else [AdapterType.EXECPLAN_EXPORT]
            )
            risk = RiskLevel(risk_ceiling.strip())
            mode = ExecutionMode(execution_mode.strip())
            raw_profiles = json.loads(subagent_profiles_json.strip() or "[]")
            if not isinstance(raw_profiles, list):
                raise ValueError(
                    "Expected subagent_profiles_json to be a JSON list, "
                    f"got {type(raw_profiles).__name__}."
                )
            subagent_profiles = [SubAgentProfile.model_validate(item) for item in raw_profiles]
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_dumps({"error": f"Invalid spawn arguments: {exc}"})

        rt = _runtime()
        await rt.initialize()
        try:
            spec, requires_hitl = await rt.agent_manager.spawn_agent(
                mission_id=mission_id,
                parent_id=parent_id,
                name=name,
                role=role,
                system_prompt=system_prompt,
                workspace_ids=workspace_ids or None,
                allowed_paths=allowed_paths or None,
                allowed_adapters=adapters,
                risk_ceiling=risk,
                execution_mode=mode,
                subagent_profiles=subagent_profiles or None,
                use_code_interpreter=use_code_interpreter,
            )
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})

        return _json_dumps(
            {
                "status": spec.status.value,
                "requires_hitl": requires_hitl,
                "agent": spec.model_dump(mode="json"),
            }
        )

    @mcp.tool()
    async def atg_list_agents(
        mission_id: str = "",
        status: str = "",
        parent_id: str = "",
    ) -> str:
        """Return managed agents and hierarchical org tree filtered by mission, status, or parent."""
        status_enum: AgentStatus | None = None
        if status.strip():
            try:
                status_enum = AgentStatus(status.strip())
            except ValueError as exc:
                return _json_dumps({"error": f"Invalid status `{status}`: {exc}"})

        rt = _runtime()
        await rt.initialize()
        mid = mission_id.strip() or None
        pid = parent_id.strip() or None
        agents = await rt.agent_manager.list_agents(
            mission_id=mid,
            status=status_enum,
            parent_id=pid,
        )
        tree = await rt.agent_manager.get_agent_tree(mid)
        return _json_dumps(
            {
                "count": len(agents),
                "agents": [a.model_dump(mode="json") for a in agents],
                "tree": tree,
            }
        )

    @mcp.tool()
    async def atg_update_agent(
        agent_id: str,
        system_prompt: str = "",
        status: str = "",
        allowed_paths_json: str = "",
        timeout_seconds: int = 0,
    ) -> str:
        """Update a managed sub-agent's prompt, status, path scope, or timeout while blocking escalation."""
        status_enum: AgentStatus | None = None
        if status.strip():
            try:
                status_enum = AgentStatus(status.strip())
            except ValueError as exc:
                return _json_dumps({"error": f"Invalid status `{status}`: {exc}"})

        allowed_paths: list[str] | None = None
        if allowed_paths_json.strip():
            try:
                allowed_paths = _parse_str_list(allowed_paths_json, allow_delimited=True)
            except (ValueError, json.JSONDecodeError) as exc:
                return _json_dumps({"error": f"Invalid allowed_paths_json: {exc}"})

        rt = _runtime()
        await rt.initialize()
        try:
            updated = await rt.agent_manager.update_agent(
                agent_id,
                system_prompt=system_prompt if system_prompt.strip() else None,
                status=status_enum,
                allowed_paths=allowed_paths,
                timeout_seconds=timeout_seconds if timeout_seconds > 0 else None,
            )
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})

        return _json_dumps(
            {
                "status": "updated",
                "agent": updated.model_dump(mode="json"),
            }
        )

    @mcp.tool()
    async def atg_terminate_agent(
        agent_id: str,
        reason: str = "terminated by executive",
        cascade: bool = True,
    ) -> str:
        """Terminate a managed agent and optionally cascade termination to all descendants."""
        rt = _runtime()
        await rt.initialize()
        try:
            terminated = await rt.agent_manager.terminate_agent(
                agent_id,
                reason=reason,
                cascade=cascade,
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})

        return _json_dumps(
            {
                "status": "terminated",
                "terminated_count": len(terminated),
                "terminated_agent_ids": [a.agent_id for a in terminated],
                "terminated_agents": [a.model_dump(mode="json") for a in terminated],
            }
        )

    @mcp.tool()
    async def atg_assign_task(
        agent_id: str,
        title: str,
        instruction: str,
        acceptance_criteria_json: str = "[]",
        dry_run: bool = True,
    ) -> str:
        """Dispatch a scoped AgentAssignment to a managed sub-agent and persist structured AgentFeedback."""
        try:
            criteria = _parse_str_list(acceptance_criteria_json, allow_delimited=True)
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_dumps({"error": f"Invalid acceptance_criteria_json: {exc}"})

        rt = _runtime()
        try:
            result = await rt.assign_task(
                agent_id=agent_id,
                title=title,
                instruction=instruction,
                acceptance_criteria=criteria,
                dry_run=dry_run,
            )
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})
        return _json_dumps(result)

    @mcp.tool()
    async def atg_run_mission(
        mission_id: str,
        instruction: str = "",
        dry_run: bool = True,
    ) -> str:
        """Run the v0.2 LangGraph autonomous mission loop until convergence or HITL interrupt()."""
        rt = _runtime()
        try:
            result = await rt.start_mission_run(
                mission_id=mission_id,
                instruction=instruction,
                dry_run=dry_run,
            )
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})
        return _json_dumps(result)

    @mcp.tool()
    async def atg_resume_approval(
        thread_id: str,
        action: str = "approve_all",
        decisions_json: str = "",
    ) -> str:
        """Resume a paused v0.2 HITL interrupt() via Command(resume=...) for WorkOrders or write-capable spawns."""
        rt = _runtime()
        decisions: Any
        if decisions_json.strip():
            try:
                parsed = json.loads(decisions_json)
            except json.JSONDecodeError as exc:
                return _json_dumps({"error": f"Invalid decisions_json: {exc}"})
            if isinstance(parsed, list):
                try:
                    decisions = [ApprovalDecision.model_validate(item) for item in parsed]
                except ValueError:
                    decisions = {"decisions": parsed}
            elif isinstance(parsed, dict):
                decisions = parsed
            else:
                return _json_dumps({"error": "decisions_json must be a JSON object or list."})
        else:
            if action not in ("approve_all", "reject_all"):
                return _json_dumps({"error": "action must be 'approve_all' or 'reject_all'."})
            decisions = action

        pending = await rt.get_pending_mission_approval(thread_id)
        if pending is None:
            return _json_dumps(
                {"error": f"No paused mission HITL interrupt found for thread `{thread_id}`."}
            )

        try:
            result = await rt.resume_mission_run(thread_id=thread_id, decisions=decisions)
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})
        return _json_dumps(result)

    @mcp.tool()
    async def atg_get_mission_report(
        mission_id: str,
        include_agent_feedbacks: bool = True,
    ) -> str:
        """Return executive summary, round verdicts, agent tree, open blockers, and feedbacks for a mission."""
        rt = _runtime()
        try:
            report = await rt.get_mission_report(
                mission_id,
                include_agent_feedbacks=include_agent_feedbacks,
            )
        except (KeyError, LookupError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})
        return _json_dumps(report)

    @mcp.tool()
    async def atg_list_integrations(kind: str = "") -> str:
        """List safe summaries of configured Layer-2 integration profiles (MCP, Feishu, GitLab, Jenkins, CLI)."""
        rt = _runtime()
        kind_filter = kind.strip().lower() or None
        profiles = rt.integrations.list_safe_summaries(kind=kind_filter)
        return _json_dumps({"count": len(profiles), "profiles": profiles})

    @mcp.tool()
    async def atg_check_integration(profile_id: str) -> str:
        """Probe a configured integration profile (e.g. remote MCP connectivity/tools or required SecretRefs)."""
        rt = _runtime()
        pid = profile_id.strip()
        profile = rt.integrations.get(pid)
        if profile is None:
            return _json_dumps(
                {"healthy": False, "error": f"Integration profile `{pid}` not found."}
            )

        kind_to_adapter: dict[str, AdapterType] = {
            "mcp": AdapterType.MCP_TOOL,
            "feishu": AdapterType.FEISHU,
            "gitlab": AdapterType.GITLAB,
            "github": AdapterType.GITHUB_ISSUE,
            "jenkins": AdapterType.JENKINS,
            "cli_agent": AdapterType.CLI_AGENT,
            "local_tool": AdapterType.LOCAL_TOOL,
        }
        adapter_type = kind_to_adapter.get(profile.kind)
        if adapter_type is None:
            return _json_dumps(
                {"healthy": False, "error": f"No adapter mapped for profile kind `{profile.kind}`."}
            )

        ctx = AdapterExecutionContext(
            artifacts_dir=rt.artifacts_dir,
            dry_run=True,
            integrations=rt.integrations,
            secrets=rt.secrets,
            settings=rt.settings,
        )
        registry = AdapterRegistry(settings=rt.settings)
        hc = await registry.get(adapter_type).health_check(ctx, profile_id=pid)
        return _json_dumps(hc.model_dump(mode="json"))

    @mcp.tool()
    async def atg_dispatch_work_order(
        adapter_type: str,
        title: str,
        objective: str,
        integration_profile_id: str = "",
        repo_name: str = "",
        risk_level: str = "write_low",
        payload_json: str = "{}",
        dry_run: bool = True,
        mission_id: str = "",
        agent_id: str = "",
    ) -> str:
        """Validate and dispatch a typed WorkOrder through any registered adapter (dry_run=True by default)."""
        try:
            a_type = AdapterType(adapter_type.strip().lower())
        except ValueError:
            return _json_dumps(
                {
                    "error": f"Invalid adapter_type `{adapter_type}`. "
                    f"Valid: {[a.value for a in AdapterType]}"
                }
            )
        try:
            r_level = RiskLevel(risk_level.strip().lower())
        except ValueError:
            return _json_dumps(
                {
                    "error": f"Invalid risk_level `{risk_level}`. Valid: {[r.value for r in RiskLevel]}"
                }
            )
        try:
            payload = json.loads(payload_json) if payload_json.strip() else {}
            if not isinstance(payload, dict):
                raise ValueError("payload_json must be a JSON object.")
        except (json.JSONDecodeError, ValueError) as exc:
            return _json_dumps({"error": f"Invalid payload_json: {exc}"})

        rt = _runtime()
        await rt.initialize()
        mission = await rt.app_store.get_mission(mission_id.strip()) if mission_id.strip() else None
        agent = await rt.app_store.get_agent(agent_id.strip()) if agent_id.strip() else None

        wo = WorkOrder(
            track_id=mission.mission_id if mission else "mcp_direct",
            repo_name=repo_name.strip() or (mission.title if mission else "direct"),
            title=title.strip(),
            objective=objective.strip(),
            adapter_type=a_type,
            risk_level=r_level,
            integration_profile_id=integration_profile_id.strip() or None,
            payload=payload,
            status=WorkOrderStatus.APPROVED,
            agent_id=agent.agent_id if agent else "",
        )
        try:
            rt.policy_engine.validate_work_orders([wo], mission=mission, agent=agent)
        except PolicyViolation as exc:
            return _json_dumps(
                {"status": "rejected", "error": str(exc), "error_type": "policy_violation"}
            )

        ctx = AdapterExecutionContext(
            artifacts_dir=rt.artifacts_dir,
            dry_run=dry_run,
            integrations=rt.integrations,
            secrets=rt.secrets,
            settings=rt.settings,
            mission=mission,
            agent=agent,
            policy=rt.policy_engine,
        )
        registry = AdapterRegistry(settings=rt.settings)
        preview = registry.preview(wo, ctx)
        res = await registry.dispatch(wo, ctx=ctx)
        return _json_dumps({"preview": preview, "result": res.model_dump(mode="json")})

    @mcp.tool()
    async def atg_list_experiments(
        repo_path: str = "",
        mission_id: str = "",
        mode: str = "",
        limit: int = 20,
    ) -> str:
        """List Evolution & Parallel Worktree experiments along with single-vs-parallel efficiency stats."""
        mode_enum: EvolutionMode | None = None
        if mode.strip():
            try:
                mode_enum = EvolutionMode(mode.strip().lower())
            except ValueError:
                return _json_dumps(
                    {"error": f"Invalid mode `{mode}`. Valid: {[m.value for m in EvolutionMode]}"}
                )
        rt = _runtime()
        await rt.initialize()
        repo = repo_path.strip() or None
        mid = mission_id.strip() or None
        bounded = max(1, min(100, limit))
        records = await rt.app_store.list_experiments(
            repo_path=repo,
            mission_id=mid,
            mode=mode_enum,
            limit=bounded,
        )
        summary = await rt.app_store.get_efficiency_summary(repo_path=repo)
        return _json_dumps(
            {
                "count": len(records),
                "summary": summary,
                "experiments": [r.model_dump(mode="json") for r in records],
            }
        )

    @mcp.tool()
    async def atg_run_evolution_experiment(
        repo_path: str,
        title: str,
        objective: str,
        evaluator_json: str,
        candidates_json: str,
        mode: str = "tournament",
        mission_id: str = "",
        dry_run: bool = True,
        max_concurrency: int = 3,
        candidate_timeout_seconds: int = 300,
    ) -> str:
        """Preview (dry_run=True) or run an isolated Git-worktree Split or RSI Tournament generation."""
        try:
            mode_enum = EvolutionMode(mode.strip().lower())
        except ValueError:
            return _json_dumps(
                {"error": f"Invalid mode `{mode}`. Valid: {[m.value for m in EvolutionMode]}"}
            )
        try:
            evaluator = EvaluatorSpec.model_validate(json.loads(evaluator_json))
        except Exception as exc:
            return _json_dumps({"error": f"Invalid evaluator_json: {exc}"})
        try:
            raw_cands = json.loads(candidates_json)
            if not isinstance(raw_cands, list) or not raw_cands:
                raise ValueError("candidates_json must be a non-empty JSON array.")
            candidates = [CandidateTask.model_validate(item) for item in raw_cands]
        except Exception as exc:
            return _json_dumps({"error": f"Invalid candidates_json: {exc}"})

        rt = _runtime()
        await rt.initialize()
        engine = EvolutionEngine(
            artifacts_dir=rt.artifacts_dir,
            integrations=rt.integrations,
            app_store=rt.app_store,
        )
        try:
            if dry_run:
                preview = await engine.preview_generation(
                    repo_path=repo_path.strip(),
                    title=title.strip(),
                    objective=objective.strip(),
                    mode=mode_enum,
                    evaluator=evaluator,
                    candidates=candidates,
                    mission_id=mission_id.strip(),
                )
                return _json_dumps(preview)
            record = await engine.run_generation(
                repo_path=repo_path.strip(),
                title=title.strip(),
                objective=objective.strip(),
                mode=mode_enum,
                evaluator=evaluator,
                candidates=candidates,
                mission_id=mission_id.strip(),
                max_concurrency=max(1, min(6, max_concurrency)),
                candidate_timeout_seconds=max(30, min(1800, candidate_timeout_seconds)),
                require_hitl_review=True,
            )
            return _json_dumps({"dry_run": False, "experiment": record.model_dump(mode="json")})
        except (WorktreeError, ValueError) as exc:
            return _json_dumps({"error": str(exc)})

    return mcp


def run_stdio_server(
    *,
    root_dir: Path | None = None,
    portfolio_path: str | Path | None = None,
    demo: bool = False,
) -> None:
    """Start the AgentTeamGraph MCP server over stdio."""
    server = create_mcp_server(root_dir=root_dir, portfolio_path=portfolio_path, demo=demo)
    server.run(transport="stdio")
