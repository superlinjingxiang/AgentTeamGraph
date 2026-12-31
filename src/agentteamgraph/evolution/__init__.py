"""Isolated Git Worktree parallel team execution and deterministic RSI evolution engine."""

from agentteamgraph.evolution.evaluator import (
    DeterministicEvaluator,
    compute_metric_delta,
    is_metric_accepted,
    parse_metric_from_output,
)
from agentteamgraph.evolution.runner import (
    CandidateExecutionResult,
    CandidateExecutor,
    EvolutionEngine,
    format_prior_archive_memory,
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
from agentteamgraph.evolution.worktree import (
    GitWorktreeManager,
    WorktreeDiffSnapshot,
    WorktreeError,
    WorktreeHandle,
    find_immutable_violations,
    find_ownership_violations,
)

__all__ = [
    "CandidateExecutionResult",
    "CandidateExecutor",
    "CandidateRunRecord",
    "CandidateTask",
    "DeterministicEvaluator",
    "EvaluationMeasurement",
    "EvaluatorSpec",
    "EvolutionEngine",
    "EvolutionMode",
    "ExperimentRecord",
    "ExperimentVerdict",
    "GitWorktreeManager",
    "MetricDirection",
    "WorktreeDiffSnapshot",
    "WorktreeError",
    "WorktreeHandle",
    "compute_metric_delta",
    "find_immutable_violations",
    "find_ownership_violations",
    "format_prior_archive_memory",
    "is_metric_accepted",
    "parse_metric_from_output",
]
