"""Pluggable external CLI Coding Agent adapter (Codex CLI, Claude Code, Aider) with configurable timeout."""

from __future__ import annotations

import shutil
from pathlib import Path

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.adapters.subprocess_base import BaseSubprocessAdapter
from agentteamgraph.config.integrations import CliAgentIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    WorkOrder,
    WorkOrderStatus,
)


class CliAgentAdapter(BaseSubprocessAdapter):
    """Dispatches approved coding work orders to local CLI coding agents with ExecPlan auditability."""

    adapter_type = AdapterType.CLI_AGENT

    def __init__(self) -> None:
        self._execplan = ExecPlanExportAdapter()

    def _resolve_profile(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> CliAgentIntegrationProfile:
        profile_id = (work_order.integration_profile_id or "").strip() or str(
            work_order.payload.get("profile_id") or ""
        ).strip()
        if profile_id:
            found = ctx.integrations.get_typed(profile_id, CliAgentIntegrationProfile)
            if found is not None:
                return found
        existing = ctx.integrations.first_of_kind(CliAgentIntegrationProfile)
        if existing is not None:
            return existing
        return CliAgentIntegrationProfile(
            id="default_cli_agent",
            timeout_seconds=ctx.settings.execution.default_cli_timeout_seconds,
        )

    def _resolve_timeout(
        self,
        work_order: WorkOrder,
        profile: CliAgentIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> int:
        raw_override = work_order.payload.get("timeout_seconds")
        requested = int(raw_override) if raw_override is not None else profile.timeout_seconds
        max_allowed = ctx.settings.execution.max_cli_timeout_seconds
        return max(30, min(requested, max_allowed))

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        timeout = self._resolve_timeout(work_order, profile, ctx)
        installed = shutil.which(cmd_name)
        status = (
            f"installed at {installed}"
            if installed
            else "not found on PATH (will gracefully export ExecPlan)"
        )
        return (
            f"[CLI Agent: {cmd_name}] Target repo `{work_order.repo_name}` | "
            f"Timeout: {timeout}s | Binary status: {status}."
        )

    async def _export_audit_plan(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        live_ctx = ctx.model_copy(update={"dry_run": False})
        export_res = await self._execplan.execute(work_order, live_ctx)
        return export_res.artifact_path or ""

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        prompt_file = await self._export_audit_plan(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        args = [
            arg.format(prompt_file=prompt_file, repo=work_order.repo_name)
            for arg in profile.args_template
        ]
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=(
                f"Graceful fallback (dry-run requested): exported ExecPlan to `{prompt_file}`. "
                f"Run manually: `{cmd_name} {' '.join(args)}`"
            ),
            artifact_path=prompt_file,
            output_excerpt=f"{cmd_name} {' '.join(args)}",
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        prompt_file = await self._export_audit_plan(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        binary = shutil.which(cmd_name)
        args = [
            arg.format(prompt_file=prompt_file, repo=work_order.repo_name)
            for arg in profile.args_template
        ]

        if not binary:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=(
                    f"Graceful fallback (`{cmd_name}` CLI not installed locally): "
                    f"exported ExecPlan to `{prompt_file}`. Run manually: `{cmd_name} {' '.join(args)}`"
                ),
                artifact_path=prompt_file,
                output_excerpt=f"{cmd_name} {' '.join(args)}",
            )

        cwd = work_order.payload.get("working_dir")
        cwd_path = Path(cwd) if cwd and Path(cwd).exists() else Path.cwd()
        timeout = self._resolve_timeout(work_order, profile, ctx)

        run = await self._run_subprocess(
            binary,
            args,
            cwd=cwd_path,
            timeout_seconds=timeout,
            artifacts_dir=ctx.artifacts_dir,
            log_subdir="cli_agent_logs",
            log_filename=f"{work_order.id}_{cmd_name}.log",
        )
        if run.timed_out:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"External CLI agent `{cmd_name}` timed out after {timeout}s.",
                artifact_path=prompt_file,
            )

        ok = run.returncode == 0
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED if ok else WorkOrderStatus.FAILED,
            dry_run=False,
            summary=f"Executed `{cmd_name}` CLI agent (exit={run.returncode}).",
            artifact_path=prompt_file,
            output_excerpt=(run.stdout or run.stderr)[:800],
        )


__all__ = ["CliAgentAdapter"]
