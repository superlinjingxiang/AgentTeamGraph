"""Pluggable external CLI Coding Agent adapter (Codex CLI, Claude Code, Aider) with safe stdin & sandbox controls."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.adapters.subprocess_base import BaseSubprocessAdapter
from agentteamgraph.config.integrations import CliAgentIntegrationProfile
from agentteamgraph.core.schemas import (
    DEFAULT_CODEX_ARGS_TEMPLATE,
    AdapterType,
    DispatchResult,
    RiskLevel,
    WorkOrder,
    WorkOrderStatus,
)

_LEGACY_CODEX_ARGS_TEMPLATE: tuple[str, ...] = ("exec", "{prompt_file}")


@dataclass(frozen=True)
class CliInvocationSpec:
    """Resolved non-interactive CLI agent invocation plan."""

    command: str
    binary: str | None
    args: list[str]
    working_dir: Path
    sandbox: str
    output_file: Path | None
    use_stdin: bool


@dataclass(frozen=True)
class CliExecutionOutcome:
    """Normalized outcome from running a local CLI coding agent subprocess."""

    ok: bool
    missing_binary: bool = False
    timed_out: bool = False
    returncode: int | None = None
    final_message: str = ""
    stdout: str = ""
    stderr: str = ""
    log_path: str | None = None
    output_file: Path | None = None


def is_codex_command(cmd_name: str) -> bool:
    """Return True when `cmd_name` targets the local Codex CLI."""
    return Path(cmd_name.strip()).stem.lower() == "codex"


def resolve_cli_binary(cmd_name: str) -> str | None:
    """Resolve CLI executable on PATH, preferring `.exe`/`.cmd` over `.ps1` on Windows."""
    cleaned = cmd_name.strip()
    if not cleaned:
        return None
    resolved = shutil.which(cleaned)
    if resolved and os.name == "nt" and resolved.lower().endswith(".ps1"):
        stem = Path(cleaned).stem
        for ext in (".exe", ".cmd", ".bat"):
            alt = shutil.which(f"{stem}{ext}")
            if alt:
                return alt
    return resolved


def map_risk_to_codex_sandbox(risk_level: RiskLevel) -> str:
    """Map AgentTeamGraph RiskLevel to Codex CLI `--sandbox` mode (fail-closed, never danger-full-access)."""
    if risk_level == RiskLevel.READ_ONLY:
        return "read-only"
    return "workspace-write"


def normalize_cli_args_template(
    cmd_name: str,
    args_template: Sequence[str],
) -> list[str]:
    """Upgrade legacy Codex `['exec', '{prompt_file}']` templates to stdin + sandbox + `-o`."""
    items = list(args_template)
    if is_codex_command(cmd_name) and (not items or tuple(items) == _LEGACY_CODEX_ARGS_TEMPLATE):
        return list(DEFAULT_CODEX_ARGS_TEMPLATE)
    return items


def build_cli_invocation(
    *,
    cmd_name: str,
    args_template: Sequence[str],
    working_dir: Path,
    risk_level: RiskLevel,
    prompt_file: str = "",
    repo_name: str = "",
    output_file: Path | None = None,
    output_schema_file: Path | None = None,
    model: str | None = None,
    extra_codex_args: Sequence[str] = (),
    platform_name: str | None = None,
) -> CliInvocationSpec:
    """Build a shell-free CLI agent argv, sandbox mode, and stdin plan."""
    normalized_template = normalize_cli_args_template(cmd_name, args_template)
    if output_file is None:
        cleaned_template: list[str] = []
        skip_next = False
        for idx, tok in enumerate(normalized_template):
            if skip_next:
                skip_next = False
                continue
            if (
                tok in {"-o", "--output-last-message"}
                and idx + 1 < len(normalized_template)
                and "{output_file}" in normalized_template[idx + 1]
            ):
                skip_next = True
                continue
            if "{output_file}" in tok:
                continue
            cleaned_template.append(tok)
        normalized_template = cleaned_template

    sandbox = map_risk_to_codex_sandbox(risk_level)
    template_vars = {
        "prompt_file": prompt_file,
        "repo": repo_name,
        "working_dir": str(working_dir),
        "sandbox": sandbox,
        "output_file": str(output_file) if output_file is not None else "",
        "output_schema": str(output_schema_file) if output_schema_file is not None else "",
    }
    args = [arg.format(**template_vars) for arg in normalized_template]

    def _insert_before_stdin(current: list[str], extra: Sequence[str]) -> list[str]:
        if current and current[-1] == "-":
            return [*current[:-1], *extra, "-"]
        return [*current, *extra]

    # On Windows, `--ignore-user-config` also skips `~/.codex/config.toml`'s `windows.sandbox`
    # setting, causing Codex CLI to silently downgrade `workspace-write` to `read-only`.
    # Explicitly enable the documented unelevated Windows sandbox for writable workspaces.
    eff_platform = platform_name if platform_name is not None else os.name
    if (
        is_codex_command(cmd_name)
        and eff_platform == "nt"
        and sandbox == "workspace-write"
        and not any("windows.sandbox" in tok for tok in args)
    ):
        args = _insert_before_stdin(args, ("-c", 'windows.sandbox="unelevated"'))

    # Inject `-m <model>` and `--output-schema` cleanly before stdin `-` for Codex exec when requested.
    if (
        is_codex_command(cmd_name)
        and model
        and model.strip()
        and "-m" not in args
        and "--model" not in args
    ):
        args = _insert_before_stdin(args, ("-m", model.strip()))

    if (
        is_codex_command(cmd_name)
        and output_schema_file is not None
        and "--output-schema" not in args
    ):
        args = _insert_before_stdin(args, ("--output-schema", str(output_schema_file)))

    if extra_codex_args and is_codex_command(cmd_name):
        args = _insert_before_stdin(args, extra_codex_args)

    uses_stdin = "-" in args or (
        is_codex_command(cmd_name) and "{prompt_file}" not in normalized_template
    )
    return CliInvocationSpec(
        command=cmd_name,
        binary=resolve_cli_binary(cmd_name),
        args=args,
        working_dir=working_dir,
        sandbox=sandbox,
        output_file=output_file,
        use_stdin=uses_stdin,
    )


async def run_cli_agent_prompt(
    *,
    cmd_name: str,
    args_template: Sequence[str],
    prompt_text: str,
    working_dir: Path,
    risk_level: RiskLevel,
    timeout_seconds: int,
    artifacts_dir: Path | None,
    run_id: str,
    prompt_file: str = "",
    repo_name: str = "",
    output_schema_file: Path | None = None,
    model: str | None = None,
    log_subdir: str = "cli_agent_logs",
    extra_codex_args: Sequence[str] = (),
) -> CliExecutionOutcome:
    """Execute a local CLI coding agent with stdin prompt delivery, `-o` capture, and audit logs."""
    cmd_stem = Path(cmd_name).stem or "cli_agent"
    output_file: Path | None = None
    if artifacts_dir is not None:
        log_dir = artifacts_dir / log_subdir
        log_dir.mkdir(parents=True, exist_ok=True)
        output_file = log_dir / f"{run_id}_{cmd_stem}.last_message.txt"

    spec = build_cli_invocation(
        cmd_name=cmd_name,
        args_template=args_template,
        working_dir=working_dir,
        risk_level=risk_level,
        prompt_file=prompt_file,
        repo_name=repo_name,
        output_file=output_file,
        output_schema_file=output_schema_file,
        model=model,
        extra_codex_args=extra_codex_args,
    )
    if not spec.binary:
        return CliExecutionOutcome(
            ok=False,
            missing_binary=True,
            output_file=output_file,
        )

    input_bytes = prompt_text.encode("utf-8") if spec.use_stdin else None
    run = await BaseSubprocessAdapter._run_subprocess(
        spec.binary,
        spec.args,
        cwd=spec.working_dir,
        timeout_seconds=timeout_seconds,
        input_data=input_bytes,
        artifacts_dir=artifacts_dir,
        log_subdir=log_subdir,
        log_filename=f"{run_id}_{cmd_stem}.log",
    )
    if run.timed_out:
        return CliExecutionOutcome(
            ok=False,
            timed_out=True,
            log_path=run.log_path,
            output_file=output_file,
        )

    final_message = ""
    if output_file is not None and output_file.is_file():
        try:
            final_message = output_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            final_message = ""
    if not final_message:
        final_message = run.stdout or run.stderr

    return CliExecutionOutcome(
        ok=run.returncode == 0,
        returncode=run.returncode,
        final_message=final_message,
        stdout=run.stdout,
        stderr=run.stderr,
        log_path=run.log_path,
        output_file=output_file,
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

    def _resolve_working_dir(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> Path:
        raw_cwd = work_order.payload.get("working_dir")
        if raw_cwd:
            candidate = Path(str(raw_cwd)).expanduser()
            if candidate.exists():
                return candidate
        if ctx.mission is not None:
            for ws in ctx.mission.workspaces:
                if (work_order.workspace_id and ws.id == work_order.workspace_id) or (
                    work_order.repo_name and ws.name == work_order.repo_name
                ):
                    candidate = Path(ws.root_path).expanduser()
                    if candidate.exists():
                        return candidate
        if ctx.legacy_portfolio is not None and work_order.repo_name:
            for track in ctx.legacy_portfolio.tracks:
                for repo in track.repos:
                    if repo.name == work_order.repo_name and repo.local_path:
                        candidate = Path(repo.local_path).expanduser()
                        if candidate.exists():
                            return candidate
        return Path.cwd()

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        timeout = self._resolve_timeout(work_order, profile, ctx)
        working_dir = self._resolve_working_dir(work_order, ctx)
        sandbox = map_risk_to_codex_sandbox(work_order.risk_level)
        installed = resolve_cli_binary(cmd_name)
        status = (
            f"installed at {installed}"
            if installed
            else "not found on PATH (will gracefully export ExecPlan)"
        )
        return (
            f"[CLI Agent: {cmd_name}] Target repo `{work_order.repo_name}` | "
            f"CWD: `{working_dir}` | Sandbox: `{sandbox}` | Timeout: {timeout}s | Binary status: {status}."
        )

    async def _export_audit_plan(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> tuple[str, str]:
        live_ctx = ctx.model_copy(update={"dry_run": False})
        export_res = await self._execplan.execute(work_order, live_ctx)
        prompt_file = export_res.artifact_path or ""
        prompt_text = ""
        if prompt_file and Path(prompt_file).is_file():
            prompt_text = Path(prompt_file).read_text(encoding="utf-8", errors="replace")
        else:
            prompt_text = f"# {work_order.title}\n\n{work_order.objective}\n"
        return prompt_file, prompt_text

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        prompt_file, _ = await self._export_audit_plan(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        model_override = str(work_order.payload.get("model") or profile.model or "").strip() or None
        working_dir = self._resolve_working_dir(work_order, ctx)
        output_file = (
            ctx.artifacts_dir
            / "cli_agent_logs"
            / f"{work_order.id}_{Path(cmd_name).stem}.last_message.txt"
        )
        spec = build_cli_invocation(
            cmd_name=cmd_name,
            args_template=profile.args_template,
            working_dir=working_dir,
            risk_level=work_order.risk_level,
            prompt_file=prompt_file,
            repo_name=work_order.repo_name,
            output_file=output_file,
            model=model_override,
        )
        stdin_hint = f" < {prompt_file}" if spec.use_stdin and prompt_file else ""
        cmd_preview = f"{cmd_name} {' '.join(spec.args)}{stdin_hint}"
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=(
                f"Graceful fallback (dry-run requested): exported ExecPlan to `{prompt_file}`. "
                f"Run manually: `{cmd_preview}`"
            ),
            artifact_path=prompt_file,
            output_excerpt=cmd_preview,
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        prompt_file, prompt_text = await self._export_audit_plan(work_order, ctx)
        cmd_name = str(work_order.payload.get("command") or profile.command)
        model_override = str(work_order.payload.get("model") or profile.model or "").strip() or None
        working_dir = self._resolve_working_dir(work_order, ctx)
        timeout = self._resolve_timeout(work_order, profile, ctx)

        outcome = await run_cli_agent_prompt(
            cmd_name=cmd_name,
            args_template=profile.args_template,
            prompt_text=prompt_text,
            working_dir=working_dir,
            risk_level=work_order.risk_level,
            timeout_seconds=timeout,
            artifacts_dir=ctx.artifacts_dir,
            run_id=work_order.id,
            prompt_file=prompt_file,
            repo_name=work_order.repo_name,
            model=model_override,
        )

        if outcome.missing_binary:
            spec = build_cli_invocation(
                cmd_name=cmd_name,
                args_template=profile.args_template,
                working_dir=working_dir,
                risk_level=work_order.risk_level,
                prompt_file=prompt_file,
                repo_name=work_order.repo_name,
                output_file=outcome.output_file,
            )
            stdin_hint = f" < {prompt_file}" if spec.use_stdin and prompt_file else ""
            cmd_preview = f"{cmd_name} {' '.join(spec.args)}{stdin_hint}"
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=(
                    f"Graceful fallback (`{cmd_name}` CLI not installed locally): "
                    f"exported ExecPlan to `{prompt_file}`. Run manually: `{cmd_preview}`"
                ),
                artifact_path=prompt_file,
                output_excerpt=cmd_preview,
            )

        if outcome.timed_out:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"External CLI agent `{cmd_name}` timed out after {timeout}s.",
                artifact_path=prompt_file,
            )

        excerpt = (
            outcome.final_message[:2000]
            if outcome.ok
            else (outcome.stderr or outcome.final_message or "")[-1500:]
        )
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED if outcome.ok else WorkOrderStatus.FAILED,
            dry_run=False,
            summary=(
                f"Executed `{cmd_name}` CLI agent (exit={outcome.returncode}, "
                f"sandbox={map_risk_to_codex_sandbox(work_order.risk_level)})."
            ),
            artifact_path=str(outcome.output_file)
            if outcome.output_file and outcome.output_file.is_file()
            else prompt_file,
            output_excerpt=excerpt,
        )


__all__ = [
    "CliAgentAdapter",
    "CliExecutionOutcome",
    "CliInvocationSpec",
    "build_cli_invocation",
    "is_codex_command",
    "map_risk_to_codex_sandbox",
    "normalize_cli_args_template",
    "resolve_cli_binary",
    "run_cli_agent_prompt",
]
