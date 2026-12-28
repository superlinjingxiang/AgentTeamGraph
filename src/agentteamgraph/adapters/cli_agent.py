"""Pluggable external CLI Coding Agent adapter (Codex CLI, Claude Code, Aider) with graceful fallback."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    PortfolioConfig,
    WorkOrder,
    WorkOrderStatus,
)


class CliAgentAdapter(BaseWorkerAdapter):
    adapter_type = AdapterType.CLI_AGENT

    def __init__(self) -> None:
        self._execplan = ExecPlanExportAdapter()

    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        cmd_name = str(work_order.payload.get("command") or config.adapters.cli_agent.command)
        installed = shutil.which(cmd_name)
        status = (
            f"installed at {installed}"
            if installed
            else "not found on PATH (will gracefully export ExecPlan)"
        )
        return (
            f"[CLI Agent: {cmd_name}] Target repo `{work_order.repo_name}` | "
            f"Binary status: {status}."
        )

    async def execute(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        # Always export the prompt/ExecPlan artifact first for full auditability
        export_res = await self._execplan.execute(work_order, config, artifacts_dir, dry_run=False)
        prompt_file = export_res.artifact_path or ""
        cmd_name = str(work_order.payload.get("command") or config.adapters.cli_agent.command)
        binary = shutil.which(cmd_name)

        args = [
            arg.format(prompt_file=prompt_file, repo=work_order.repo_name)
            for arg in config.adapters.cli_agent.args_template
        ]

        if dry_run or not binary:
            reason = "dry-run requested" if dry_run else f"`{cmd_name}` CLI not installed locally"
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=(
                    f"Graceful fallback ({reason}): exported ExecPlan to `{prompt_file}`. "
                    f"Run manually: `{cmd_name} {' '.join(args)}`"
                ),
                artifact_path=prompt_file,
                output_excerpt=f"{cmd_name} {' '.join(args)}",
            )

        cwd = work_order.payload.get("working_dir")
        cwd_path = Path(cwd) if cwd and Path(cwd).exists() else Path.cwd()
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            cwd=str(cwd_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        except TimeoutError:
            proc.kill()
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                summary=f"External CLI agent `{cmd_name}` timed out after 300s.",
                artifact_path=prompt_file,
            )

        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
        ok = proc.returncode == 0
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED if ok else WorkOrderStatus.FAILED,
            dry_run=False,
            summary=f"Executed `{cmd_name}` CLI agent (exit={proc.returncode}).",
            artifact_path=prompt_file,
            output_excerpt=(out or err)[:800],
        )
