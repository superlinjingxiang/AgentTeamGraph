"""Dialect-aware async SQL driver hierarchy (SQLite local default & PostgreSQL production pool)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any

import aiosqlite

from agentteamgraph.config.settings import normalize_postgres_dsn


class SqlDialect(StrEnum):
    """Supported relational SQL dialects."""

    SQLITE = "sqlite"
    POSTGRES = "postgres"


def is_postgres_driver_installed() -> bool:
    """Return True when `psycopg` and `psycopg_pool` are importable."""
    return (
        importlib.util.find_spec("psycopg") is not None
        and importlib.util.find_spec("psycopg_pool") is not None
    )


def ensure_postgres_compatible_event_loop() -> None:
    """Fail fast on Windows ProactorEventLoop instead of hanging for 30s inside psycopg_pool."""
    if sys.platform != "win32":
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if isinstance(loop, getattr(asyncio, "ProactorEventLoop", ())):
        raise RuntimeError(
            "PostgreSQL async driver (`psycopg`) cannot run on Windows `ProactorEventLoop`. "
            "Use `SelectorEventLoop` (e.g. `asyncio.run(..., loop_factory=asyncio.SelectorEventLoop)` "
            "or run inside Linux/Docker)."
        )


def translate_qmark_to_pyformat(sql: str) -> str:
    """Convert ANSI `?` positional placeholders into PostgreSQL `%s` outside single-quoted literals."""
    out: list[str] = []
    in_single_quote = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single_quote and i + 1 < length and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single_quote = not in_single_quote
            i += 1
            continue
        if ch == "?" and not in_single_quote:
            out.append("%s")
        elif ch == "%":
            # Escape all literal percent signs (including inside LIKE literals) for psycopg pyformat
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class BaseSqlDriver(ABC):
    """Abstract async SQL driver decoupling domain repositories from SQLite vs PostgreSQL."""

    dialect: SqlDialect

    def adapt_sql(self, sql: str) -> str:
        """Adapt `?`-parameterized SQL to the driver's native placeholder dialect."""
        if self.dialect == SqlDialect.POSTGRES:
            return translate_qmark_to_pyformat(sql)
        return sql

    @abstractmethod
    async def initialize(self) -> None:
        """Open connection resources (pools/files) idempotently."""

    @abstractmethod
    async def close(self) -> None:
        """Release underlying connection pools or persistent handles gracefully."""

    @abstractmethod
    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        """Execute a single mutating statement inside an implicit transaction."""

    @abstractmethod
    async def execute_batch(
        self,
        statements: Sequence[tuple[str, Sequence[Any]]],
    ) -> None:
        """Execute multiple mutating statements atomically inside a single transaction."""

    @abstractmethod
    async def execute_ddl(self, statements: Sequence[str]) -> None:
        """Execute one or more schema DDL statements."""

    @abstractmethod
    async def fetchone(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> dict[str, Any] | None:
        """Fetch the first row as a column-name dictionary or None."""

    @abstractmethod
    async def fetchall(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        """Fetch all matching rows as column-name dictionaries."""

    @abstractmethod
    async def table_has_column(self, table_name: str, column_name: str) -> bool:
        """Return True if `table_name` already contains `column_name`."""

    async def health_check(self) -> bool:
        """Return True when the database responds to a lightweight probe query."""
        try:
            row = await self.fetchone("SELECT 1 AS ok")
            return row is not None and int(row.get("ok", 0)) == 1
        except Exception:  # noqa: BLE001
            return False


class SqliteSqlDriver(BaseSqlDriver):
    """Async SQLite driver built on `aiosqlite` for zero-config local dev, demo, and unit tests."""

    dialect = SqlDialect.SQLITE

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._memory_conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            return
        async with self._lock:
            if self._memory_conn is None:
                conn = await aiosqlite.connect(":memory:")
                conn.row_factory = aiosqlite.Row
                self._memory_conn = conn

    async def close(self) -> None:
        async with self._lock:
            if self._memory_conn is not None:
                await self._memory_conn.close()
                self._memory_conn = None

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[aiosqlite.Connection]:
        if self.db_path == ":memory:":
            await self.initialize()
            assert self._memory_conn is not None
            yield self._memory_conn
            return

        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            yield conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        async with self._connection() as conn:
            await conn.execute(sql, tuple(params))
            await conn.commit()

    async def execute_batch(
        self,
        statements: Sequence[tuple[str, Sequence[Any]]],
    ) -> None:
        async with self._connection() as conn:
            for sql, params in statements:
                await conn.execute(sql, tuple(params))
            await conn.commit()

    async def execute_ddl(self, statements: Sequence[str]) -> None:
        async with self._connection() as conn:
            for stmt in statements:
                cleaned = stmt.strip()
                if cleaned:
                    await conn.execute(cleaned)
            await conn.commit()

    async def fetchone(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> dict[str, Any] | None:
        async with self._connection() as conn:
            cursor = await conn.execute(sql, tuple(params))
            row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def fetchall(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            cursor = await conn.execute(sql, tuple(params))
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def table_has_column(self, table_name: str, column_name: str) -> bool:
        rows = await self.fetchall(f"PRAGMA table_info({table_name})")
        return any(str(r.get("name", "")).lower() == column_name.lower() for r in rows)


class PostgresSqlDriver(BaseSqlDriver):
    """Production async PostgreSQL driver backed by `psycopg_pool.AsyncConnectionPool`."""

    dialect = SqlDialect.POSTGRES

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
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        async with self._lock:
            if self._pool is not None:
                return
            if not is_postgres_driver_installed():
                raise RuntimeError(
                    "PostgreSQL storage requires optional extra `[postgres]`. "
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
                kwargs={"row_factory": dict_row},
            )
            await pool.open()
            self._pool = pool

    async def close(self) -> None:
        async with self._lock:
            if self._pool is not None:
                await self._pool.close()
                self._pool = None

    async def _ensure_pool(self) -> Any:
        if self._pool is None:
            await self.initialize()
        return self._pool

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        pool = await self._ensure_pool()
        adapted = self.adapt_sql(sql)
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(adapted, tuple(params))

    async def execute_batch(
        self,
        statements: Sequence[tuple[str, Sequence[Any]]],
    ) -> None:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            for sql, params in statements:
                await conn.execute(self.adapt_sql(sql), tuple(params))

    async def execute_ddl(self, statements: Sequence[str]) -> None:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            for stmt in statements:
                cleaned = stmt.strip()
                if cleaned:
                    await conn.execute(cleaned)

    async def fetchone(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> dict[str, Any] | None:
        pool = await self._ensure_pool()
        adapted = self.adapt_sql(sql)
        async with pool.connection() as conn:
            cursor = await conn.execute(adapted, tuple(params))
            row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def fetchall(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        pool = await self._ensure_pool()
        adapted = self.adapt_sql(sql)
        async with pool.connection() as conn:
            cursor = await conn.execute(adapted, tuple(params))
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def table_has_column(self, table_name: str, column_name: str) -> bool:
        row = await self.fetchone(
            """
            SELECT 1 AS found
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = ?
              AND column_name = ?
            LIMIT 1
            """,
            (table_name.lower(), column_name.lower()),
        )
        return row is not None


__all__ = [
    "BaseSqlDriver",
    "PostgresSqlDriver",
    "SqlDialect",
    "SqliteSqlDriver",
    "ensure_postgres_compatible_event_loop",
    "is_postgres_driver_installed",
    "translate_qmark_to_pyformat",
]
