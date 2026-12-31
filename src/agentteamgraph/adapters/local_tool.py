"""Allow-listed local CLI tool adapter inheriting BaseSubprocessAdapter with strict param safety."""

from __future__ import annotations

import shutil
import string
from pathlib import Path
from typing import Any

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.subprocess_base import (
    FORBIDDEN_PARAM_TOKENS,
    BaseSubprocessAdapter,
)
from agentteamgraph.config.integrations import LocalToolIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    WorkOrder,
    WorkOrderStatus,
)


def _extract_format_fields(args_template: list[str]) -> set[str]:
    formatter = string.Formatter()
    keys: set[str] = set()
    for arg in args_template:
        for _, field_name, _, _ in formatter.parse(arg):
            if field_name:
                keys.add(field_name.split(".")[0].split("[")[0])
    return keys


class LocalToolAdapter(BaseSubprocessAdapter):
    """Runs strictly allow-listed local binaries (`shell=False`) with regex and metachar guards."""

    adapter_type = AdapterType.LOCAL_TOOL

    def _resolve_profile(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> LocalToolIntegrationProfile | None:
        tool_id = (
            str(work_order.payload.get("tool_id") or "").strip()
            or (work_order.integration_profile_id or "").strip()
        )
        if not tool_id:
            return None
        return ctx.integrations.get_typed(tool_id, LocalToolIntegrationProfile)

    @staticmethod
    def _render_args(profile: LocalToolIntegrationProfile, params: dict[str, Any]) -> list[str]:
        return [arg.format(**params) if "{" in arg else arg for arg in profile.args_template]

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        errors: list[str] = []
        tool_id = (
            str(work_order.payload.get("tool_id") or "").strip()
            or (work_order.integration_profile_id or "").strip()
        )
        profile = self._resolve_profile(work_order, ctx)
        if profile is None:
            errors.append(
                f"Local tool `{tool_id}` is not registered in integrations or portfolio allow-list."
            )
            return errors
        if not profile.enabled:
            errors.append(f"Local tool `{profile.id}` is disabled.")

        params = dict(work_order.payload.get("params") or {})
        errors.extend(self._validate_no_shell_metachars(params))
        if profile.param_patterns:
            errors.extend(self._validate_param_patterns(params, profile.param_patterns))

        required_fields = _extract_format_fields(profile.args_template)
        missing = sorted(f for f in required_fields if f not in params)
        if missing:
            errors.append(f"Missing required template parameter(s) for `{profile.id}`: {missing}.")

        if work_order.payload.get("requires_write") and not profile.allow_write:
            errors.append(f"Local tool `{profile.id}` is read-only (`allow_write=False`).")
        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        tool_id = (
            str(work_order.payload.get("tool_id") or "").strip()
            or (work_order.integration_profile_id or "").strip()
        )
        profile = self._resolve_profile(work_order, ctx)
        if profile is None:
            return f"[Local Tool: BLOCKED] Tool `{tool_id}` is not in the allow-list."
        params = dict(work_order.payload.get("params") or {})
        try:
            rendered_args = self._render_args(profile, params)
        except KeyError as exc:
            return f"[Local Tool: {profile.id}] Missing template parameter {exc}."
        return (
            f"[Local Tool: {profile.id}] Command: `{profile.command} {' '.join(rendered_args)}` "
            f"(allow_write={profile.allow_write}, timeout={profile.timeout_seconds}s)"
        )

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        params = dict(work_order.payload.get("params") or {})
        rendered_args = self._render_args(profile, params)
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"[Dry-Run] Validated allow-listed tool `{profile.id}`.",
            output_excerpt=f"{profile.command} {' '.join(rendered_args)}",
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        params = dict(work_order.payload.get("params") or {})
        rendered_args = self._render_args(profile, params)

        executable = shutil.which(profile.command) or profile.command
        cwd = (
            profile.working_dir
            if profile.working_dir and Path(profile.working_dir).exists()
            else None
        )
        run = await self._run_subprocess(
            executable,
            rendered_args,
            cwd=cwd,
            timeout_seconds=profile.timeout_seconds,
            artifacts_dir=ctx.artifacts_dir,
            log_subdir="tool_logs",
            log_filename=f"{work_order.id}_{profile.id}.log",
        )
        if run.timed_out:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"Local tool `{profile.id}` timed out after {profile.timeout_seconds}s.",
            )

        ok = run.returncode == 0
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED if ok else WorkOrderStatus.FAILED,
            dry_run=False,
            summary=f"Local tool `{profile.id}` finished (exit={run.returncode}).",
            artifact_path=run.log_path,
            output_excerpt=(run.stdout or run.stderr)[:600],
        )


__all__ = ["FORBIDDEN_PARAM_TOKENS", "LocalToolAdapter"]
