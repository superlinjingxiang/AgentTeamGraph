"""Domain schemas for isolated Git Worktree parallel teams and deterministic RSI evolution."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from agentteamgraph.core.schemas import new_id, utc_now_iso


class EvolutionMode(StrEnum):
    """Execution topology for a bounded, measurable experiment generation."""

    SINGLE = "single"
    SPLIT = "split"
    TOURNAMENT = "tournament"


class ExperimentVerdict(StrEnum):
    """Deterministic outcome of a candidate or generation."""

    KEEP = "keep"
    DISCARD = "discard"
    PENDING_REVIEW = "pending_review"
    ERROR = "error"


class MetricDirection(StrEnum):
    """Whether higher or lower numeric values indicate improvement."""

    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"


class EvaluatorSpec(BaseModel):
    """Immutable, shell-free deterministic verification & scoring specification."""

    command: list[str] = Field(
        min_length=1,
        description="Argv list executed directly with shell=False inside the isolated worktree.",
    )
    timeout_seconds: int = Field(default=180, ge=5, le=1800)
    metric_name: str = Field(default="score", min_length=1)
    metric_direction: MetricDirection = MetricDirection.MAXIMIZE
    metric_json_key: str | None = Field(
        default=None,
        description="Optional dotted JSON key extracted from stdout (e.g. `summary.pass_rate`).",
    )
    metric_regex: str | None = Field(
        default=None,
        description="Optional regex with 1 numeric capture group applied to stdout+stderr.",
    )
    min_delta: float = Field(
        default=0.0,
        ge=0.0,
        description="Minimum improvement magnitude required over baseline for tournament KEEP.",
    )
    require_improvement: bool = Field(
        default=True,
        description="In tournament/single RSI mode, require strict improvement (or >= min_delta).",
    )
    require_zero_exit: bool = Field(
        default=True,
        description="Fail-closed: non-zero exit code forces DISCARD regardless of parsed metric.",
    )
    immutable_paths: list[str] = Field(
        default_factory=list,
        description="Relative glob patterns that candidate agents must never modify (anti-reward-hacking).",
    )


class EvaluationMeasurement(BaseModel):
    """Structured output of one deterministic evaluator run."""

    ok: bool
    returncode: int | None = None
    timed_out: bool = False
    metric_value: float | None = None
    elapsed_s: float = 0.0
    stdout_tail: str = ""
    stderr_tail: str = ""
    tampered_paths: list[str] = Field(default_factory=list)
    ownership_violations: list[str] = Field(default_factory=list)
    error: str = ""


class CandidateTask(BaseModel):
    """One scoped candidate branch in a Split or Tournament generation."""

    candidate_id: str = Field(default_factory=lambda: new_id("cand"))
    label: str = Field(min_length=1)
    hypothesis: str = Field(default="")
    prompt: str = Field(min_length=1)
    owned_paths: list[str] = Field(
        default_factory=list,
        description="Optional relative glob allowlist for Split mode to prevent file collisions.",
    )
    model: str | None = None


class CandidateRunRecord(BaseModel):
    """Auditable execution, diff, token, and deterministic evaluation record for one candidate."""

    candidate_id: str
    label: str
    hypothesis: str = ""
    branch_name: str = ""
    base_commit: str = ""
    agent_ok: bool = False
    agent_elapsed_s: float = 0.0
    eval_result: EvaluationMeasurement | None = None
    changed_files: list[str] = Field(default_factory=list)
    diff_stat: str = ""
    patch_path: str | None = None
    tokens_total: int = 0
    tokens_input: int = 0
    tokens_cached: int = 0
    tokens_output: int = 0
    verdict: ExperimentVerdict = ExperimentVerdict.DISCARD
    reason: str = ""
    summary: str = ""
    lesson: str = ""


class ExperimentRecord(BaseModel):
    """Persistent Evolution & Efficiency Ledger entry for one generation."""

    experiment_id: str = Field(default_factory=lambda: new_id("exp"))
    mission_id: str = ""
    repo_path: str
    base_commit: str = ""
    generation: int = Field(default=1, ge=1)
    mode: EvolutionMode = EvolutionMode.TOURNAMENT
    title: str
    objective: str
    evaluator: EvaluatorSpec
    baseline_eval: EvaluationMeasurement | None = None
    metric_name: str = "score"
    metric_before: float | None = None
    metric_after: float | None = None
    metric_delta: float | None = None
    winner_candidate_id: str | None = None
    winner_patch_path: str | None = None
    verdict: ExperimentVerdict = ExperimentVerdict.DISCARD
    agent_count: int = Field(default=1, ge=1)
    wall_seconds: float = 0.0
    total_tokens: int = 0
    candidates: list[CandidateRunRecord] = Field(default_factory=list)
    lesson: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


__all__ = [
    "CandidateRunRecord",
    "CandidateTask",
    "EvaluationMeasurement",
    "EvaluatorSpec",
    "EvolutionMode",
    "ExperimentRecord",
    "ExperimentVerdict",
    "MetricDirection",
]
