"""Shared base class for safe local subprocess adapters (`shell=False`, timeouts, audit logs)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.context import AdapterCategory
from agentteamgraph.core.schemas import RiskLevel

FORBIDDEN_PARAM_TOKENS: tuple[str, ...] = (";", "&&", "||", "|", "`", "$(", "\n", "\r")


class ProcessRunResult(BaseModel):
    """Structured output of a bounded local subprocess invocation."""

    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    log_path: str | None = None


class BaseSubprocessAdapter(BaseWorkerAdapter):
    """Shared base class for local CLI/script adapters with strict shell-injection guards."""

    category = AdapterCategory.SUBPROCESS
    default_risk_level = RiskLevel.WRITE_LOW

    @staticmethod
    def _validate_no_shell_metachars(params: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        for key, value in params.items():
            text = str(value)
            if any(tok in text for tok in FORBIDDEN_PARAM_TOKENS):
                errors.append(f"Unsafe shell metacharacter detected in parameter `{key}`.")
        return errors

    @staticmethod
    def _validate_param_patterns(
        params: dict[str, Any],
        patterns: dict[str, str],
    ) -> list[str]:
        errors: list[str] = []
        for key, pattern in patterns.items():
            if key not in params:
                continue
            value = str(params[key])
            try:
                if not re.fullmatch(pattern, value):
                    errors.append(
                        f"Parameter `{key}` failed allowlist regex validation (`{pattern}`)."
                    )
            except re.error as exc:
                errors.append(f"Invalid param_patterns regex for `{key}`: {exc}")
        return errors

    @staticmethod
    async def _run_subprocess(
        executable: str,
        args: list[str],
        *,
        cwd: str | Path | None = None,
        timeout_seconds: int = 120,
        input_data: bytes | None = None,
        artifacts_dir: Path | None = None,
        log_subdir: str = "tool_logs",
        log_filename: str | None = None,
    ) -> ProcessRunResult:
        """Execute a subprocess directly (`shell=False`) with timeout enforcement and audit log."""
        proc = await asyncio.create_subprocess_exec(
            executable,
            *args,
            cwd=str(cwd) if cwd is not None else None,
            stdin=asyncio.subprocess.PIPE if input_data is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(input=input_data),
                timeout=float(timeout_seconds),
            )
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            return ProcessRunResult(timed_out=True)

        out = stdout_b.decode("utf-8", errors="replace").strip()
        err = stderr_b.decode("utf-8", errors="replace").strip()
        log_path_str: str | None = None
        if artifacts_dir is not None and log_filename:
            log_dir = artifacts_dir / log_subdir
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / log_filename
            log_file.write_text(f"STDOUT:\n{out}\n\nSTDERR:\n{err}\n", encoding="utf-8")
            log_path_str = str(log_file)

        return ProcessRunResult(
            returncode=proc.returncode,
            stdout=out,
            stderr=err,
            timed_out=False,
            log_path=log_path_str,
        )


__all__ = [
    "FORBIDDEN_PARAM_TOKENS",
    "BaseSubprocessAdapter",
    "ProcessRunResult",
]
