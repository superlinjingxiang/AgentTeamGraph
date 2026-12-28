"""Allow-listed local CLI tool adapter (e.g. keyword index scrapers, draft uploaders) with strict safety."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    LocalToolConfig,
    PortfolioConfig,
    WorkOrder,
    WorkOrderStatus,
)

FORBIDDEN_PARAM_TOKENS = (";", "&&", "||", "|", "`", "$(", "\n", "\r")


def _find_tool(tool_id: str, config: PortfolioConfig) -> LocalToolConfig | None:
    for item in config.adapters.local_tools:
        if item.id == tool_id:
            return item
    return None


class LocalToolAdapter(BaseWorkerAdapter):
    adapter_type = AdapterType.LOCAL_TOOL

    def validate(self, work_order: WorkOrder, config: PortfolioConfig) -> list[str]:
        errors = super().validate(work_order, config)
        tool_id = str(work_order.payload.get("tool_id", ""))
        tool_cfg = _find_tool(tool_id, config)
        if not tool_cfg:
            errors.append(f"Local tool `{tool_id}` is not registered in portfolio allow-list.")
            return errors

        params = work_order.payload.get("params", {}) or {}
        for key, value in params.items():
            text = str(value)
            if any(tok in text for tok in FORBIDDEN_PARAM_TOKENS):
                errors.append(f"Unsafe shell metacharacter detected in parameter `{key}`.")

        if work_order.payload.get("requires_write") and not tool_cfg.allow_write:
            errors.append(f"Local tool `{tool_id}` is read-only (`allow_write=False`).")
        return errors

    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        tool_id = str(work_order.payload.get("tool_id", ""))
        tool_cfg = _find_tool(tool_id, config)
        if not tool_cfg:
            return f"[Local Tool: BLOCKED] Tool `{tool_id}` is not in the allow-list."
        params = work_order.payload.get("params", {}) or {}
        rendered_args = [
            arg.format(**params) if "{" in arg else arg for arg in tool_cfg.args_template
        ]
        return (
            f"[Local Tool: {tool_cfg.id}] Command: `{tool_cfg.command} {' '.join(rendered_args)}` "
            f"(allow_write={tool_cfg.allow_write}, timeout={tool_cfg.timeout_seconds}s)"
        )

    async def execute(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        errors = self.validate(work_order, config)
        if errors:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=dry_run,
                summary="Allow-list validation rejected execution: " + "; ".join(errors),
            )

        tool_id = str(work_order.payload["tool_id"])
        tool_cfg = _find_tool(tool_id, config)
        assert tool_cfg is not None

        params = work_order.payload.get("params", {}) or {}
        rendered_args = [
            arg.format(**params) if "{" in arg else arg for arg in tool_cfg.args_template
        ]

        if dry_run:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=f"[Dry-Run] Validated allow-listed tool `{tool_cfg.id}`.",
                output_excerpt=f"{tool_cfg.command} {' '.join(rendered_args)}",
            )

        executable = shutil.which(tool_cfg.command) or tool_cfg.command
        cwd = (
            tool_cfg.working_dir
            if tool_cfg.working_dir and Path(tool_cfg.working_dir).exists()
            else None
        )
        proc = await asyncio.create_subprocess_exec(
            executable,
            *rendered_args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=tool_cfg.timeout_seconds
            )
        except TimeoutError:
            proc.kill()
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                summary=f"Local tool `{tool_cfg.id}` timed out after {tool_cfg.timeout_seconds}s.",
            )

        out = stdout.decode("utf-8", errors="replace").strip()
        err = stderr.decode("utf-8", errors="replace").strip()
        log_dir = artifacts_dir / "tool_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{work_order.id}_{tool_cfg.id}.log"
        log_path.write_text(f"STDOUT:\n{out}\n\nSTDERR:\n{err}\n", encoding="utf-8")

        ok = proc.returncode == 0
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED if ok else WorkOrderStatus.FAILED,
            dry_run=False,
            summary=f"Local tool `{tool_cfg.id}` finished (exit={proc.returncode}).",
            artifact_path=str(log_path),
            output_excerpt=(out or err)[:600],
        )
