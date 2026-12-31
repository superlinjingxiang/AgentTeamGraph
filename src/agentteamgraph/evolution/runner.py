"""Parallel Worktree & Deterministic RSI Evolution Engine."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentteamgraph.adapters.cli_agent import run_cli_agent_prompt
from agentteamgraph.config.integrations import CliAgentIntegrationProfile, IntegrationRegistry
from agentteamgraph.core.schemas import RiskLevel, new_id
from agentteamgraph.evolution.evaluator import (
    DeterministicEvaluator,
    compute_metric_delta,
    is_metric_accepted,
)
from agentteamgraph.evolution.schemas import (
    CandidateRunRecord,
    CandidateTask,
    EvaluationMeasurement,
    EvaluatorSpec,
    EvolutionMode,
    ExperimentRecord,
    ExperimentVerdict,
    MetricDirection,
)
from agentteamgraph.evolution.worktree import GitWorktreeManager, WorktreeHandle

_CODEX_SESSION_ID_RE = re.compile(r"session id:\s*([0-9a-fA-F-]{36})")


@dataclass(frozen=True)
class CandidateExecutionResult:
    """Normalized return value from a candidate executor (Codex CLI or custom test callable)."""

    ok: bool
    summary: str = ""
    lesson: str = ""
    tokens_total: int = 0
    tokens_input: int = 0
    tokens_cached: int = 0
    tokens_output: int = 0
    error: str = ""


CandidateExecutor = Callable[
    [CandidateTask, Path, str],
    Awaitable[CandidateExecutionResult],
]


def _read_codex_session_tokens(
    session_id: str | None,
    *,
    sessions_dir: Path | None = None,
) -> tuple[int, int, int, int]:
    """Read `(total, input, cached, output)` token usage from a Codex rollout JSONL file."""
    if not session_id:
        return (0, 0, 0, 0)
    root = sessions_dir or (Path.home() / ".codex" / "sessions")
    if not root.is_dir():
        return (0, 0, 0, 0)

    matches = list(root.rglob(f"*{session_id}.jsonl"))
    if not matches:
        return (0, 0, 0, 0)

    inp = cached = out = 0
    try:
        lines = matches[0].read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return (0, 0, 0, 0)

    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        usage = None
        if obj.get("type") == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                usage = info.get("total_token_usage")
        elif obj.get("type") == "token_usage_record":
            usage = payload.get("thread_token_usage") or payload.get("usage")
        if isinstance(usage, dict):
            inp = int(usage.get("input_tokens") or 0)
            cached = int(usage.get("cached_input_tokens") or 0)
            out = int(usage.get("output_tokens") or 0)

    return (inp + out, inp, cached, out)


def format_prior_archive_memory(prior_experiments: list[ExperimentRecord]) -> str:
    """Format concise cross-generation KEEP/DISCARD memory to guide the next RSI generation."""
    if not prior_experiments:
        return "- (No prior experiment generations recorded for this repository yet.)"

    lines: list[str] = []
    for exp in prior_experiments[:5]:
        before_s = f"{exp.metric_before}" if exp.metric_before is not None else "n/a"
        after_s = f"{exp.metric_after}" if exp.metric_after is not None else "n/a"
        delta_s = f"{exp.metric_delta:+}" if exp.metric_delta is not None else "n/a"
        lines.append(
            f"- Gen {exp.generation} [{exp.mode.value} | {exp.verdict.value.upper()}] "
            f"`{exp.title}` | {exp.metric_name}: {before_s} -> {after_s} (delta {delta_s}) | "
            f"Lesson: {exp.lesson or 'none'}"
        )
    return "\n".join(lines)


class EvolutionEngine:
    """Runs isolated Git-worktree Split teams and Best-of-N RSI generations with hard evaluators."""

    def __init__(
        self,
        *,
        artifacts_dir: Path,
        integrations: IntegrationRegistry | None = None,
        worktree_manager: GitWorktreeManager | None = None,
        evaluator: DeterministicEvaluator | None = None,
        candidate_executor: CandidateExecutor | None = None,
        app_store: Any | None = None,
        codex_sessions_dir: Path | None = None,
    ) -> None:
        self.artifacts_dir = artifacts_dir
        self.integrations = integrations
        self.worktrees = worktree_manager or GitWorktreeManager()
        self.evaluator = evaluator or DeterministicEvaluator()
        self._custom_executor = candidate_executor
        self.app_store = app_store
        self.codex_sessions_dir = codex_sessions_dir

    def _resolve_cli_profile(self) -> CliAgentIntegrationProfile:
        if self.integrations is not None:
            found = self.integrations.first_of_kind(CliAgentIntegrationProfile)
            if found is not None:
                return found
        return CliAgentIntegrationProfile(id="default_cli_agent", command="codex")

    async def _default_codex_executor(
        self,
        task: CandidateTask,
        worktree_dir: Path,
        full_prompt: str,
        *,
        experiment_id: str,
        timeout_seconds: int,
    ) -> CandidateExecutionResult:
        profile = self._resolve_cli_profile()
        outcome = await run_cli_agent_prompt(
            cmd_name=profile.command,
            args_template=profile.args_template,
            prompt_text=full_prompt,
            working_dir=worktree_dir,
            risk_level=RiskLevel.WRITE_LOW,
            timeout_seconds=max(30, min(timeout_seconds, profile.timeout_seconds)),
            artifacts_dir=self.artifacts_dir,
            run_id=f"{experiment_id}_{task.candidate_id}",
            repo_name=worktree_dir.name,
            model=task.model or profile.model,
            log_subdir="evolution_logs",
        )
        if outcome.missing_binary:
            return CandidateExecutionResult(
                ok=False,
                error=f"CLI agent `{profile.command}` not found on PATH.",
            )
        if outcome.timed_out:
            return CandidateExecutionResult(
                ok=False,
                error=f"CLI agent timed out after {timeout_seconds}s.",
            )

        session_match = _CODEX_SESSION_ID_RE.search(outcome.stderr or "")
        session_id = session_match.group(1) if session_match else None
        tok_total, tok_in, tok_cached, tok_out = _read_codex_session_tokens(
            session_id,
            sessions_dir=self.codex_sessions_dir,
        )
        if not outcome.ok:
            return CandidateExecutionResult(
                ok=False,
                tokens_total=tok_total,
                tokens_input=tok_in,
                tokens_cached=tok_cached,
                tokens_output=tok_out,
                error=(outcome.stderr or outcome.final_message or f"exit={outcome.returncode}")[-600:],
            )
        summary_line = (outcome.final_message.splitlines()[0] if outcome.final_message else "").strip()
        return CandidateExecutionResult(
            ok=True,
            summary=summary_line[:400],
            lesson=outcome.final_message[:600],
            tokens_total=tok_total,
            tokens_input=tok_in,
            tokens_cached=tok_cached,
            tokens_output=tok_out,
        )

    def _build_candidate_prompt(
        self,
        *,
        title: str,
        objective: str,
        mode: EvolutionMode,
        generation: int,
        task: CandidateTask,
        evaluator: EvaluatorSpec,
        baseline_metric: float | None,
        archive_memory: str,
    ) -> str:
        immutable_blob = (
            "\n".join(f"- `{p}`" for p in evaluator.immutable_paths)
            if evaluator.immutable_paths
            else "- (Do not weaken or game any tests/evaluators.)"
        )
        owned_blob = (
            "\n".join(f"- `{p}`" for p in task.owned_paths)
            if task.owned_paths
            else "- (Any non-immutable file in this isolated worktree.)"
        )
        return (
            f"# AgentTeamGraph {mode.value.upper()} Generation {generation}: {title}\n\n"
            f"## Objective\n{objective}\n\n"
            f"## Candidate Mandate (`{task.label}`)\n"
            f"- Hypothesis: {task.hypothesis or task.label}\n"
            f"- Baseline `{evaluator.metric_name}` ({evaluator.metric_direction.value}): "
            f"{baseline_metric if baseline_metric is not None else 'n/a'}\n"
            f"- Deterministic Evaluator Command: `{' '.join(evaluator.command)}`\n\n"
            f"## Strictly Allowed Ownership Scope\n{owned_blob}\n\n"
            f"## Strictly Immutable Paths (NEVER Modify — Automatic DISCARD)\n{immutable_blob}\n\n"
            f"## Prior Experiment Archive (Avoid Repeating Failed Dead Ends)\n{archive_memory}\n\n"
            f"## Concrete Task Instruction\n{task.prompt}\n\n"
            f"Apply minimal, clean edits directly inside this isolated worktree. "
            f"Run targeted verification if helpful, then conclude with a concise 2-sentence summary "
            f"of what changed and why it should improve `{evaluator.metric_name}`.\n"
        )

    async def preview_generation(
        self,
        *,
        repo_path: str | Path,
        title: str,
        objective: str,
        mode: EvolutionMode,
        evaluator: EvaluatorSpec,
        candidates: list[CandidateTask],
        mission_id: str = "",
        run_baseline: bool = True,
    ) -> dict[str, Any]:
        """Dry-run preview: validate repo & evaluator baseline without spawning write agents."""
        repo_root, head_sha = await self.worktrees.resolve_repo_head(repo_path)
        prior: list[ExperimentRecord] = []
        if self.app_store is not None:
            prior = await self.app_store.list_experiments(repo_path=str(repo_root), limit=5)
        next_gen = (max((e.generation for e in prior), default=0)) + 1

        baseline_eval: EvaluationMeasurement | None = None
        if run_baseline:
            baseline_eval = await self._run_baseline_in_isolated_worktree(
                repo_root=repo_root,
                base_commit=head_sha,
                experiment_id=new_id("exp_preview"),
                evaluator=evaluator,
            )

        return {
            "dry_run": True,
            "repo_root": str(repo_root),
            "base_commit": head_sha,
            "mission_id": mission_id,
            "generation": next_gen,
            "mode": mode.value,
            "title": title,
            "objective": objective,
            "candidate_count": len(candidates),
            "candidates": [
                {
                    "candidate_id": c.candidate_id,
                    "label": c.label,
                    "hypothesis": c.hypothesis,
                    "owned_paths": c.owned_paths,
                }
                for c in candidates
            ],
            "evaluator": evaluator.model_dump(mode="json"),
            "baseline_eval": baseline_eval.model_dump(mode="json") if baseline_eval else None,
            "prior_archive_count": len(prior),
            "prior_archive_summary": format_prior_archive_memory(prior),
        }

    async def _run_baseline_in_isolated_worktree(
        self,
        *,
        repo_root: Path,
        base_commit: str,
        experiment_id: str,
        evaluator: EvaluatorSpec,
    ) -> EvaluationMeasurement:
        wt_dir = self.artifacts_dir / "evolution_worktrees" / experiment_id / "_baseline"
        branch = f"atg-eval-{experiment_id}-base"
        handle: WorktreeHandle | None = None
        try:
            handle = await self.worktrees.create_worktree(
                repo_root=repo_root,
                base_commit=base_commit,
                worktree_path=wt_dir,
                branch_name=branch,
            )
            return await self.evaluator.evaluate(
                spec=evaluator,
                worktree_path=handle.worktree_path,
            )
        finally:
            if handle is not None:
                await self.worktrees.remove_worktree(handle)

    async def run_generation(
        self,
        *,
        repo_path: str | Path,
        title: str,
        objective: str,
        mode: EvolutionMode,
        evaluator: EvaluatorSpec,
        candidates: list[CandidateTask],
        mission_id: str = "",
        max_concurrency: int = 3,
        candidate_timeout_seconds: int = 300,
        require_hitl_review: bool = True,
        persist: bool = True,
    ) -> ExperimentRecord:
        """Execute one full isolated-worktree generation, score deterministically, and persist."""
        if not candidates:
            raise ValueError("At least one CandidateTask is required.")

        t_start = time.perf_counter()
        exp_id = new_id("exp")
        repo_root, head_sha = await self.worktrees.resolve_repo_head(repo_path)

        prior: list[ExperimentRecord] = []
        if self.app_store is not None:
            prior = await self.app_store.list_experiments(repo_path=str(repo_root), limit=5)
        generation = (max((e.generation for e in prior), default=0)) + 1
        archive_memory = format_prior_archive_memory(prior)

        patches_dir = self.artifacts_dir / "evolution_patches" / exp_id
        patches_dir.mkdir(parents=True, exist_ok=True)

        # 1. Measure clean baseline on base_commit in an isolated worktree.
        baseline_eval = await self._run_baseline_in_isolated_worktree(
            repo_root=repo_root,
            base_commit=head_sha,
            experiment_id=exp_id,
            evaluator=evaluator,
        )
        metric_before = baseline_eval.metric_value

        # 2. Fan out candidates concurrently in isolated Git worktrees.
        effective_candidates = candidates[:1] if mode == EvolutionMode.SINGLE else list(candidates)
        sem = asyncio.Semaphore(max(1, min(max_concurrency, 6)))

        async def _execute_candidate(task: CandidateTask) -> CandidateRunRecord:
            async with sem:
                wt_dir = self.artifacts_dir / "evolution_worktrees" / exp_id / task.candidate_id
                branch = f"atg-{exp_id}-{task.candidate_id}"
                handle: WorktreeHandle | None = None
                c_t0 = time.perf_counter()
                try:
                    handle = await self.worktrees.create_worktree(
                        repo_root=repo_root,
                        base_commit=head_sha,
                        worktree_path=wt_dir,
                        branch_name=branch,
                    )
                    full_prompt = self._build_candidate_prompt(
                        title=title,
                        objective=objective,
                        mode=mode,
                        generation=generation,
                        task=task,
                        evaluator=evaluator,
                        baseline_metric=metric_before,
                        archive_memory=archive_memory,
                    )
                    if self._custom_executor is not None:
                        exec_res = await self._custom_executor(
                            task, handle.worktree_path, full_prompt
                        )
                    else:
                        exec_res = await self._default_codex_executor(
                            task,
                            handle.worktree_path,
                            full_prompt,
                            experiment_id=exp_id,
                            timeout_seconds=candidate_timeout_seconds,
                        )
                    agent_elapsed = round(time.perf_counter() - c_t0, 2)

                    diff_snap = await self.worktrees.inspect_changes(handle)
                    if not exec_res.ok:
                        return CandidateRunRecord(
                            candidate_id=task.candidate_id,
                            label=task.label,
                            hypothesis=task.hypothesis,
                            branch_name=branch,
                            base_commit=head_sha,
                            agent_ok=False,
                            agent_elapsed_s=agent_elapsed,
                            changed_files=diff_snap.changed_files,
                            diff_stat=diff_snap.diff_stat,
                            tokens_total=exec_res.tokens_total,
                            tokens_input=exec_res.tokens_input,
                            tokens_cached=exec_res.tokens_cached,
                            tokens_output=exec_res.tokens_output,
                            verdict=ExperimentVerdict.ERROR,
                            reason=exec_res.error or "Candidate execution failed.",
                            summary=exec_res.summary,
                            lesson=f"Candidate `{task.label}` failed execution: {exec_res.error}",
                        )

                    if not diff_snap.changed_files:
                        return CandidateRunRecord(
                            candidate_id=task.candidate_id,
                            label=task.label,
                            hypothesis=task.hypothesis,
                            branch_name=branch,
                            base_commit=head_sha,
                            agent_ok=True,
                            agent_elapsed_s=agent_elapsed,
                            changed_files=[],
                            tokens_total=exec_res.tokens_total,
                            tokens_input=exec_res.tokens_input,
                            tokens_cached=exec_res.tokens_cached,
                            tokens_output=exec_res.tokens_output,
                            verdict=ExperimentVerdict.DISCARD,
                            reason="No file changes produced.",
                            summary=exec_res.summary,
                            lesson=f"Candidate `{task.label}` produced no code changes.",
                        )

                    eval_res = await self.evaluator.evaluate(
                        spec=evaluator,
                        worktree_path=handle.worktree_path,
                        changed_files=diff_snap.changed_files,
                        owned_paths=task.owned_paths if mode == EvolutionMode.SPLIT else (),
                    )
                    if not eval_res.ok:
                        return CandidateRunRecord(
                            candidate_id=task.candidate_id,
                            label=task.label,
                            hypothesis=task.hypothesis,
                            branch_name=branch,
                            base_commit=head_sha,
                            agent_ok=True,
                            agent_elapsed_s=agent_elapsed,
                            eval_result=eval_res,
                            changed_files=diff_snap.changed_files,
                            diff_stat=diff_snap.diff_stat,
                            tokens_total=exec_res.tokens_total,
                            tokens_input=exec_res.tokens_input,
                            tokens_cached=exec_res.tokens_cached,
                            tokens_output=exec_res.tokens_output,
                            verdict=ExperimentVerdict.DISCARD,
                            reason=eval_res.error or "Deterministic evaluator failed.",
                            summary=exec_res.summary,
                            lesson=f"Candidate `{task.label}` rejected by evaluator: {eval_res.error}",
                        )

                    require_imp = (
                        False if mode == EvolutionMode.SPLIT else evaluator.require_improvement
                    )
                    accepted, _delta, reason = is_metric_accepted(
                        before=metric_before,
                        after=eval_res.metric_value,
                        spec=evaluator,
                        require_improvement=require_imp,
                    )
                    patch_file = patches_dir / f"{task.candidate_id}.patch"
                    if accepted and diff_snap.patch_text.strip():
                        patch_file.write_text(diff_snap.patch_text, encoding="utf-8")
                        exported_patch: str | None = str(patch_file)
                    else:
                        exported_patch = None

                    return CandidateRunRecord(
                        candidate_id=task.candidate_id,
                        label=task.label,
                        hypothesis=task.hypothesis,
                        branch_name=branch,
                        base_commit=head_sha,
                        agent_ok=True,
                        agent_elapsed_s=agent_elapsed,
                        eval_result=eval_res,
                        changed_files=diff_snap.changed_files,
                        diff_stat=diff_snap.diff_stat,
                        patch_path=exported_patch,
                        tokens_total=exec_res.tokens_total,
                        tokens_input=exec_res.tokens_input,
                        tokens_cached=exec_res.tokens_cached,
                        tokens_output=exec_res.tokens_output,
                        verdict=(
                            ExperimentVerdict.KEEP if accepted else ExperimentVerdict.DISCARD
                        ),
                        reason=reason,
                        summary=exec_res.summary,
                        lesson=(
                            f"`{task.label}` ({task.hypothesis or 'candidate'}): {reason}"
                        ),
                    )
                finally:
                    if handle is not None:
                        await self.worktrees.remove_worktree(handle)

        candidate_records = list(
            await asyncio.gather(*(_execute_candidate(c) for c in effective_candidates))
        )

        # 3. Aggregate generation verdict according to topology (`split` vs `tournament`/`single`).
        winner_id: str | None = None
        winner_patch_path: str | None = None
        metric_after: float | None = metric_before
        gen_verdict = ExperimentVerdict.DISCARD
        gen_lesson = ""

        passing = [
            c
            for c in candidate_records
            if c.verdict == ExperimentVerdict.KEEP
            and c.eval_result is not None
            and c.eval_result.ok
            and c.patch_path is not None
        ]

        if mode == EvolutionMode.SPLIT:
            gen_verdict, metric_after, winner_patch_path, gen_lesson = (
                await self._integrate_split_candidates(
                    repo_root=repo_root,
                    base_commit=head_sha,
                    experiment_id=exp_id,
                    evaluator=evaluator,
                    baseline_metric=metric_before,
                    all_records=candidate_records,
                    passing=passing,
                    patches_dir=patches_dir,
                    require_hitl_review=require_hitl_review,
                )
            )
            if gen_verdict in {ExperimentVerdict.KEEP, ExperimentVerdict.PENDING_REVIEW}:
                winner_id = ",".join(c.candidate_id for c in passing)
        else:
            if passing:
                best = self._select_best_candidate(passing, evaluator.metric_direction)
                winner_id = best.candidate_id
                winner_patch_path = best.patch_path
                metric_after = best.eval_result.metric_value if best.eval_result else None
                gen_verdict = (
                    ExperimentVerdict.PENDING_REVIEW
                    if require_hitl_review
                    else ExperimentVerdict.KEEP
                )
                for rec in candidate_records:
                    if rec.candidate_id == best.candidate_id:
                        rec.verdict = gen_verdict
                    elif rec.verdict == ExperimentVerdict.KEEP:
                        rec.verdict = ExperimentVerdict.DISCARD
                        rec.reason = f"Outperformed by `{best.label}` ({rec.reason})"
                gen_lesson = (
                    f"Winner `{best.label}` ({best.hypothesis or best.label}): {best.reason}"
                )
            else:
                reasons = "; ".join(f"{c.label}: {c.reason}" for c in candidate_records[:3])
                gen_lesson = f"All {len(candidate_records)} candidate(s) discarded. {reasons}"

        metric_delta = compute_metric_delta(metric_before, metric_after, evaluator.metric_direction)
        wall_seconds = round(time.perf_counter() - t_start, 2)
        total_tokens = sum(c.tokens_total for c in candidate_records)

        record = ExperimentRecord(
            experiment_id=exp_id,
            mission_id=mission_id,
            repo_path=str(repo_root),
            base_commit=head_sha,
            generation=generation,
            mode=mode,
            title=title,
            objective=objective,
            evaluator=evaluator,
            baseline_eval=baseline_eval,
            metric_name=evaluator.metric_name,
            metric_before=metric_before,
            metric_after=metric_after,
            metric_delta=metric_delta,
            winner_candidate_id=winner_id,
            winner_patch_path=winner_patch_path,
            verdict=gen_verdict,
            agent_count=len(candidate_records),
            wall_seconds=wall_seconds,
            total_tokens=total_tokens,
            candidates=candidate_records,
            lesson=gen_lesson,
        )
        if persist and self.app_store is not None:
            await self.app_store.save_experiment(record)
        return record

    @staticmethod
    def _select_best_candidate(
        passing: list[CandidateRunRecord],
        direction: MetricDirection,
    ) -> CandidateRunRecord:
        def _rank_key(rec: CandidateRunRecord) -> tuple[float, float]:
            val = rec.eval_result.metric_value if rec.eval_result and rec.eval_result.metric_value is not None else 0.0
            signed = val if direction == MetricDirection.MAXIMIZE else -val
            # Higher signed metric wins; tie-break by faster agent wall time.
            return (signed, -rec.agent_elapsed_s)

        return max(passing, key=_rank_key)

    async def _integrate_split_candidates(
        self,
        *,
        repo_root: Path,
        base_commit: str,
        experiment_id: str,
        evaluator: EvaluatorSpec,
        baseline_metric: float | None,
        all_records: list[CandidateRunRecord],
        passing: list[CandidateRunRecord],
        patches_dir: Path,
        require_hitl_review: bool,
    ) -> tuple[ExperimentVerdict, float | None, str | None, str]:
        if len(passing) != len(all_records):
            failed_labels = [c.label for c in all_records if c not in passing]
            return (
                ExperimentVerdict.DISCARD,
                baseline_metric,
                None,
                f"Split team rejected: {len(failed_labels)}/{len(all_records)} worker(s) failed ({', '.join(failed_labels)}).",
            )

        # Ensure disjoint file changes across split workers.
        seen_files: dict[str, str] = {}
        overlaps: list[str] = []
        for rec in passing:
            for rel in rec.changed_files:
                if rel in seen_files:
                    overlaps.append(f"{rel} ({seen_files[rel]} vs {rec.label})")
                else:
                    seen_files[rel] = rec.label
        if overlaps:
            return (
                ExperimentVerdict.DISCARD,
                baseline_metric,
                None,
                f"Split team file collision detected: {', '.join(overlaps[:4])}.",
            )

        # Verify all split patches applied together in a clean integration worktree.
        wt_dir = self.artifacts_dir / "evolution_worktrees" / experiment_id / "_integration"
        branch = f"atg-{experiment_id}-int"
        handle: WorktreeHandle | None = None
        try:
            handle = await self.worktrees.create_worktree(
                repo_root=repo_root,
                base_commit=base_commit,
                worktree_path=wt_dir,
                branch_name=branch,
            )
            for rec in passing:
                assert rec.patch_path is not None
                applied, err = await self.worktrees.apply_patch_in_worktree(
                    handle, Path(rec.patch_path)
                )
                if not applied:
                    return (
                        ExperimentVerdict.DISCARD,
                        baseline_metric,
                        None,
                        f"Split integration patch conflict on `{rec.label}`: {err[:300]}",
                    )

            combined_diff = await self.worktrees.inspect_changes(handle)
            combined_eval = await self.evaluator.evaluate(
                spec=evaluator,
                worktree_path=handle.worktree_path,
                changed_files=combined_diff.changed_files,
            )
            if not combined_eval.ok:
                return (
                    ExperimentVerdict.DISCARD,
                    combined_eval.metric_value,
                    None,
                    f"Split combined integration failed evaluator: {combined_eval.error}",
                )

            accepted, _delta, reason = is_metric_accepted(
                before=baseline_metric,
                after=combined_eval.metric_value,
                spec=evaluator,
                require_improvement=False,
            )
            if not accepted:
                return (
                    ExperimentVerdict.DISCARD,
                    combined_eval.metric_value,
                    None,
                    f"Split combined integration regressed: {reason}",
                )

            merged_patch = patches_dir / "combined_split.patch"
            merged_patch.write_text(combined_diff.patch_text, encoding="utf-8")
            final_verdict = (
                ExperimentVerdict.PENDING_REVIEW
                if require_hitl_review
                else ExperimentVerdict.KEEP
            )
            for rec in passing:
                rec.verdict = final_verdict
            return (
                final_verdict,
                combined_eval.metric_value,
                str(merged_patch),
                f"Combined {len(passing)} disjoint split worker patches cleanly; {reason}",
            )
        finally:
            if handle is not None:
                await self.worktrees.remove_worktree(handle)


__all__ = [
    "CandidateExecutionResult",
    "CandidateExecutor",
    "EvolutionEngine",
    "format_prior_archive_memory",
]
