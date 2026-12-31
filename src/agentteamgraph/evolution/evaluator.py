"""Deterministic, shell-free evaluator & objective metric comparator for RSI and Split teams."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentteamgraph.adapters.cli_agent import resolve_cli_binary
from agentteamgraph.evolution.schemas import (
    EvaluationMeasurement,
    EvaluatorSpec,
    MetricDirection,
)
from agentteamgraph.evolution.worktree import (
    find_immutable_violations,
    find_ownership_violations,
)


def _lookup_dotted_key(data: Any, dotted_key: str) -> Any:
    current = data
    for part in dotted_key.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def parse_metric_from_output(
    *,
    spec: EvaluatorSpec,
    returncode: int | None,
    stdout: str,
    stderr: str,
) -> float | None:
    """Deterministically extract a numeric score from evaluator output."""
    if spec.metric_json_key:
        candidates = [stdout.strip()]
        for line in reversed(stdout.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                candidates.append(s)
        if "{" in stdout and "}" in stdout:
            start = stdout.find("{")
            end = stdout.rfind("}")
            if end > start:
                candidates.append(stdout[start : end + 1])

        for blob in candidates:
            if not blob:
                continue
            try:
                parsed = json.loads(blob)
            except json.JSONDecodeError:
                continue
            val = _lookup_dotted_key(parsed, spec.metric_json_key)
            if isinstance(val, bool):
                return 1.0 if val else 0.0
            if isinstance(val, (int, float)):
                return float(val)
        return None

    if spec.metric_regex:
        combined = f"{stdout}\n{stderr}"
        matches = list(re.finditer(spec.metric_regex, combined))
        if not matches:
            return None
        last = matches[-1]
        raw_num = last.group(1) if last.groups() else last.group(0)
        try:
            return float(raw_num)
        except ValueError:
            return None

    # Default hard binary verifier: 1.0 on exit code 0, else 0.0.
    return 1.0 if returncode == 0 else 0.0


def compute_metric_delta(
    before: float | None,
    after: float | None,
    direction: MetricDirection,
) -> float | None:
    """Return signed improvement delta where positive ALWAYS means better."""
    if before is None or after is None:
        return None
    raw = (after - before) if direction == MetricDirection.MAXIMIZE else (before - after)
    return round(raw, 6)


def is_metric_accepted(
    *,
    before: float | None,
    after: float | None,
    spec: EvaluatorSpec,
    require_improvement: bool | None = None,
) -> tuple[bool, float | None, str]:
    """Return `(accepted, improvement_delta, reason)` using fail-closed rules."""
    if after is None:
        return False, None, f"Evaluator did not produce a numeric `{spec.metric_name}` metric."

    if before is None:
        return True, None, f"Recorded `{spec.metric_name}={after}` (no baseline metric)."

    delta = compute_metric_delta(before, after, spec.metric_direction)
    assert delta is not None
    strict = spec.require_improvement if require_improvement is None else require_improvement

    if strict:
        threshold = spec.min_delta
        if threshold > 0:
            passed = delta >= threshold
            op = f">= {threshold}"
        else:
            passed = delta > 0
            op = "> 0"
        if passed:
            return (
                True,
                delta,
                f"`{spec.metric_name}` improved {before} -> {after} (delta +{delta}).",
            )
        return (
            False,
            delta,
            f"`{spec.metric_name}` did not improve sufficiently ({before} -> {after}, delta {delta:+}, need {op}).",
        )

    # Non-regression gate (used by Split parallel team mode).
    if delta >= -abs(spec.min_delta):
        return (
            True,
            delta,
            f"`{spec.metric_name}` passed non-regression gate ({before} -> {after}, delta {delta:+}).",
        )
    return (
        False,
        delta,
        f"`{spec.metric_name}` regressed ({before} -> {after}, delta {delta:+}).",
    )


class DeterministicEvaluator:
    """Executes an immutable, shell-free verification command inside a target worktree."""

    async def evaluate(
        self,
        *,
        spec: EvaluatorSpec,
        worktree_path: Path,
        changed_files: Sequence[str] = (),
        owned_paths: Sequence[str] = (),
    ) -> EvaluationMeasurement:
        """Check anti-cheat & ownership guardrails first, then run the deterministic command."""
        tampered = find_immutable_violations(changed_files, spec.immutable_paths)
        if tampered:
            return EvaluationMeasurement(
                ok=False,
                tampered_paths=tampered,
                error=f"Immutable evaluator/guardrail paths were modified: {', '.join(tampered)}",
            )

        ownership_violations = find_ownership_violations(changed_files, owned_paths)
        if ownership_violations:
            return EvaluationMeasurement(
                ok=False,
                ownership_violations=ownership_violations,
                error=(
                    "Candidate modified files outside declared owned_paths: "
                    f"{', '.join(ownership_violations)}"
                ),
            )

        cmd_head = spec.command[0]
        resolved_exe = resolve_cli_binary(cmd_head) if not Path(cmd_head).is_file() else cmd_head
        if not resolved_exe:
            return EvaluationMeasurement(
                ok=False,
                error=f"Evaluator executable `{cmd_head}` was not found on PATH.",
            )

        t0 = time.perf_counter()
        proc = await asyncio.create_subprocess_exec(
            resolved_exe,
            *spec.command[1:],
            cwd=str(worktree_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(),
                timeout=float(spec.timeout_seconds),
            )
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            return EvaluationMeasurement(
                ok=False,
                timed_out=True,
                elapsed_s=round(time.perf_counter() - t0, 3),
                error=f"Evaluator timed out after {spec.timeout_seconds}s.",
            )

        elapsed = round(time.perf_counter() - t0, 3)
        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        rc = int(proc.returncode or 0)
        metric_value = parse_metric_from_output(
            spec=spec,
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
        )

        passed_exit = (rc == 0) if spec.require_zero_exit else True
        ok = passed_exit and (metric_value is not None)
        err_msg = ""
        if not passed_exit:
            err_msg = f"Evaluator exited with code {rc}."
        elif metric_value is None:
            err_msg = f"Could not parse numeric metric `{spec.metric_name}` from evaluator output."

        return EvaluationMeasurement(
            ok=ok,
            returncode=rc,
            timed_out=False,
            metric_value=metric_value,
            elapsed_s=elapsed,
            stdout_tail=stdout[-1200:],
            stderr_tail=stderr[-1200:],
            error=err_msg,
        )


__all__ = [
    "DeterministicEvaluator",
    "compute_metric_delta",
    "is_metric_accepted",
    "parse_metric_from_output",
]
