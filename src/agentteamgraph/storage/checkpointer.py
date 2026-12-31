"""Pluggable LangGraph Checkpointer providers (AsyncSqliteSaver local & AsyncPostgresSaver production)."""

from __future__ import annotations

import asyncio
import importlib.util
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agentteamgraph.config.settings import RuntimeSettings, normalize_postgres_dsn
from agentteamgraph.core.schemas import (
    AdaptersConfig,
    AdapterType,
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    AgentStatus,
    ApprovalAction,
    ApprovalDecision,
    CliAgentConfig,
    CommitSummary,
    DispatchResult,
    EvaluationVerdict,
    ExecutionBudget,
    ExecutionMode,
    ExecutivePlan,
    GitHubConfig,
    LifecycleStage,
    LocalToolConfig,
    McpServerConfig,
    MissionSpec,
    PendingApprovalPayload,
    PortfolioConfig,
    RepoRef,
    RepoTelemetry,
    RevenueEntry,
    RevenueGoal,
    RiskLevel,
    SubAgentProfile,
    TaskBacklogSummary,
    TrackConfig,
    TrackDiagnosis,
    WorkOrder,
    WorkOrderStatus,
    WorkspaceAccessMode,
    WorkspaceMount,
)
from agentteamgraph.storage.drivers import ensure_postgres_compatible_event_loop

ALLOWED_MSGPACK_MODULES: list[tuple[str, str]] = [
    ("agentteamgraph.core.schemas", cls.__name__)
    for cls in (
        LifecycleStage,
        RiskLevel,
        AdapterType,
        WorkOrderStatus,
        ApprovalAction,
        RevenueGoal,
        RepoRef,
        LocalToolConfig,
        CliAgentConfig,
        McpServerConfig,
        AdaptersConfig,
        GitHubConfig,
        TrackConfig,
        PortfolioConfig,
        TaskBacklogSummary,
        CommitSummary,
        RepoTelemetry,
        TrackDiagnosis,
        WorkOrder,
        ApprovalDecision,
        DispatchResult,
        RevenueEntry,
        ExecutivePlan,
        PendingApprovalPayload,
        AgentStatus,
        ExecutionMode,
        WorkspaceAccessMode,
        WorkspaceMount,
        ExecutionBudget,
        SubAgentProfile,
        AgentSpec,
        AgentAssignment,
        AgentFeedback,
        MissionSpec,
        EvaluationVerdict,
    )
]


def build_checkpoint_serializer() -> JsonPlusSerializer:
    """Create the strict allowlisted JsonPlusSerializer for Pydantic domain schemas."""
    return JsonPlusSerializer(allowed_msgpack_modules=ALLOWED_MSGPACK_MODULES)


def is_postgres_checkpointer_installed() -> bool:
    """Return True when `langgraph-checkpoint-postgres` and `psycopg_pool` are importable."""
    return (
        importlib.util.find_spec("langgraph.checkpoint.postgres") is not None
        and importlib.util.find_spec("psycopg") is not None
        and importlib.util.find_spec("psycopg_pool") is not None
    )


class BaseCheckpointerProvider(ABC):
    """Abstract provider managing LangGraph checkpointer connection lifecycles."""

    backend_name: str

    @abstractmethod
    @asynccontextmanager
    def open(self) -> AsyncIterator[Any]:
        """Yield a ready LangGraph checkpointer instance (`AsyncSqliteSaver` or `AsyncPostgresSaver`)."""

    async def close(self) -> None:
        """Release any persistent connection pools owned by the provider."""
        return None


class SqliteCheckpointerProvider(BaseCheckpointerProvider):
    """Local file-backed LangGraph AsyncSqliteSaver provider."""

    backend_name = "sqlite"

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    @asynccontextmanager
    async def open(self) -> AsyncIterator[AsyncSqliteSaver]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        serde = build_checkpoint_serializer()
        async with aiosqlite.connect(str(self.db_path)) as conn:
            yield AsyncSqliteSaver(conn, serde=serde)


class PostgresCheckpointerProvider(BaseCheckpointerProvider):
    """Production LangGraph AsyncPostgresSaver provider backed by `psycopg_pool.AsyncConnectionPool`.

    Note: Per official LangGraph docs, `AsyncPostgresSaver.from_conn_string()` does not accept
    custom `serde`. Opening an `AsyncConnectionPool` with `autocommit=True`, `prepare_threshold=0`,
    and `row_factory=dict_row` allows passing `JsonPlusSerializer(allowed_msgpack_modules=...)`
    directly to `AsyncPostgresSaver(pool, serde=serde)` followed by idempotent `await saver.setup()`.
    """

    backend_name = "postgres"

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
    ) -> None:
        self.dsn = normalize_postgres_dsn(dsn)
        self.min_size = max(1, min_size)
        self.max_size = max(self.min_size, max_size)
        self._pool: Any = None
        self._setup_done = False
        self._lock = asyncio.Lock()

    async def _ensure_pool(self) -> Any:
        async with self._lock:
            if self._pool is not None:
                return self._pool
            if not is_postgres_checkpointer_installed():
                raise RuntimeError(
                    "PostgreSQL checkpointer requires optional extra `[postgres]`. "
                    "Install with `uv sync --extra postgres`."
                )
            ensure_postgres_compatible_event_loop()
            from psycopg.rows import dict_row
            from psycopg_pool import AsyncConnectionPool

            pool = AsyncConnectionPool(
                conninfo=self.dsn,
                min_size=self.min_size,
                max_size=self.max_size,
                open=False,
                kwargs={
                    "autocommit": True,
                    "prepare_threshold": 0,
                    "row_factory": dict_row,
                },
            )
            await pool.open()
            self._pool = pool
            return self._pool

    @asynccontextmanager
    async def open(self) -> AsyncIterator[Any]:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        pool = await self._ensure_pool()
        saver = AsyncPostgresSaver(pool, serde=build_checkpoint_serializer())
        if not self._setup_done:
            async with self._lock:
                if not self._setup_done:
                    await saver.setup()
                    self._setup_done = True
        yield saver

    async def close(self) -> None:
        async with self._lock:
            if self._pool is not None:
                await self._pool.close()
                self._pool = None
                self._setup_done = False


def create_checkpointer_provider(
    settings: RuntimeSettings,
    *,
    demo: bool = False,
    root_dir: Path | None = None,
) -> BaseCheckpointerProvider:
    """Factory building SQLite (demo/local) or PostgreSQL (production) checkpointer provider."""
    storage = settings.storage
    if not demo and storage.use_postgres_checkpointer:
        dsn = storage.normalized_checkpoint_database_url()
        assert dsn is not None
        return PostgresCheckpointerProvider(
            dsn,
            min_size=storage.pool_min_size,
            max_size=storage.pool_max_size,
        )
    return SqliteCheckpointerProvider(settings.checkpoint_db_path(root=root_dir, demo=demo))


__all__ = [
    "ALLOWED_MSGPACK_MODULES",
    "BaseCheckpointerProvider",
    "PostgresCheckpointerProvider",
    "SqliteCheckpointerProvider",
    "build_checkpoint_serializer",
    "create_checkpointer_provider",
    "is_postgres_checkpointer_installed",
]
