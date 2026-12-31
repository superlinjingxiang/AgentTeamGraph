"""Read-only live session observation abstractions for IDE/CLI agent runtimes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class ObservedSessionStatus(StrEnum):
    """Normalized live status across observed external agent sessions."""

    ACTIVE = "active"
    IDLE = "idle"
    WAITING = "waiting"
    ERROR = "error"


ActivityPhase = Literal[
    "coding",
    "testing",
    "researching",
    "browsing",
    "reviewing",
    "planning",
    "waiting",
    "idle",
    "error",
]


class ObservedStep(BaseModel):
    """Single checklist step extracted from an agent's live plan."""

    title: str
    status: str = "pending"


class ObservedToolCall(BaseModel):
    """Compact, redacted summary of one tool invocation."""

    name: str
    summary: str = ""
    target: str = ""


class ObservedEvent(BaseModel):
    """Normalized timeline entry extracted from a session transcript."""

    step_index: int
    timestamp: str
    kind: Literal["user", "thought", "assistant", "tool", "system", "error"]
    title: str
    detail: str = ""
    status: str = "DONE"
    exit_code: int | None = None
    tool_calls: list[ObservedToolCall] = Field(default_factory=list)


class ObservedSubagentRef(BaseModel):
    """Parent-to-child relationship discovered from subagent spawn events."""

    conversation_id: str
    role: str = ""
    type_name: str = ""
    model: str = ""
    spawned_at: str = ""
    prompt_preview: str = ""


class ObservedTokenUsage(BaseModel):
    """Cumulative token counters reported by transcript planner responses."""

    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0


class ObservedSessionSummary(BaseModel):
    """Lightweight card/tree payload for one observed conversation or subagent."""

    session_id: str
    source: str
    title: str
    status: ObservedSessionStatus = ObservedSessionStatus.IDLE
    activity_phase: ActivityPhase = "idle"
    current_task: str = ""
    active_files: list[str] = Field(default_factory=list)
    mission_label: str = ""
    is_subagent: bool = False
    parent_session_id: str | None = None
    role: str = ""
    agent_type: str = ""
    model: str = ""
    workspace: str = ""
    current_focus: str = ""
    current_thought: str = ""
    latest_action: str = ""
    latest_event_kind: str = ""
    steps_total: int = 0
    steps_done: int = 0
    step_count: int = 0
    tool_call_count: int = 0
    error_count: int = 0
    last_activity_at: str = ""
    seconds_since_activity: float = 0.0
    child_ids: list[str] = Field(default_factory=list)
    children: list[ObservedSessionSummary] = Field(default_factory=list)
    tokens: ObservedTokenUsage = Field(default_factory=ObservedTokenUsage)


class ObservedSessionDetail(ObservedSessionSummary):
    """Expanded live view including checklist steps, thoughts, subagent links, and recent timeline."""

    steps: list[ObservedStep] = Field(default_factory=list)
    recent_thoughts: list[ObservedEvent] = Field(default_factory=list)
    subagents: list[ObservedSubagentRef] = Field(default_factory=list)
    events: list[ObservedEvent] = Field(default_factory=list)


class ObserverSourceStatus(BaseModel):
    """Safe status summary for one configured read-only observer backend."""

    source_id: str
    label: str
    available: bool
    session_count: int = 0
    active_count: int = 0
    detail: str = ""


class BaseSessionObserver(ABC):
    """Abstract strategy for read-only observation of external agent session transcripts.

    Subclasses encapsulate runtime-specific transcript layouts (e.g., Antigravity, Codex CLI,
    Claude Code) while preserving strict read-only access and secret redaction.
    """

    source_id: str
    label: str

    @abstractmethod
    def source_status(self) -> ObserverSourceStatus:
        """Return availability and aggregate count without exposing sensitive paths."""

    @abstractmethod
    def list_sessions(
        self,
        *,
        limit: int = 30,
        active_only: bool = False,
    ) -> list[ObservedSessionSummary]:
        """Return flat session summaries ordered by most recent activity descending."""

    @abstractmethod
    def get_session(
        self,
        session_id: str,
        *,
        events_limit: int = 80,
    ) -> ObservedSessionDetail | None:
        """Return detailed redacted live state for one session, or None when absent."""


__all__ = [
    "ActivityPhase",
    "BaseSessionObserver",
    "ObservedEvent",
    "ObservedSessionDetail",
    "ObservedSessionStatus",
    "ObservedSessionSummary",
    "ObservedStep",
    "ObservedSubagentRef",
    "ObservedTokenUsage",
    "ObservedToolCall",
    "ObserverSourceStatus",
]
