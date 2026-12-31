"""Tests for SQLite/PostgreSQL SQL drivers, versioned migrations, repositories, and checkpointer providers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from agentteamgraph.config.settings import RuntimeSettings
from agentteamgraph.core.schemas import (
    ApprovalAction,
    ApprovalDecision,
    MissionSpec,
)
from agentteamgraph.storage.app_store import AppStore, create_app_store
from agentteamgraph.storage.checkpointer import (
    PostgresCheckpointerProvider,
    SqliteCheckpointerProvider,
    create_checkpointer_provider,
)
from agentteamgraph.storage.drivers import (
    PostgresSqlDriver,
    SqlDialect,
    SqliteSqlDriver,
    translate_qmark_to_pyformat,
)
from agentteamgraph.storage.migrations import build_initial_ddl


def test_qmark_to_pyformat_translation_preserves_literals() -> None:
    sql = "SELECT * FROM items WHERE name = ? AND note = 'what?' AND tag LIKE '%prod%' AND id = ?"
    adapted = translate_qmark_to_pyformat(sql)
    assert adapted == (
        "SELECT * FROM items WHERE name = %s AND note = 'what?' AND tag LIKE '%%prod%%' AND id = %s"
    )


def test_ddl_uses_dialect_appropriate_float_type() -> None:
    pg_ddl = "\n".join(build_initial_ddl(SqlDialect.POSTGRES))
    sq_ddl = "\n".join(build_initial_ddl(SqlDialect.SQLITE))
    assert "DOUBLE PRECISION" in pg_ddl
    assert "amount REAL" in sq_ddl


@pytest.mark.asyncio
async def test_sqlite_migrations_upgrade_legacy_approval_logs_and_support_idempotency(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "legacy.db"
    # Simulate a v0.2 database missing actor_id and approval_channel on approval_logs
    async with aiosqlite.connect(str(db_file)) as conn:
        await conn.execute(
            """
            CREATE TABLE approval_logs (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                work_order_id TEXT NOT NULL,
                action TEXT NOT NULL,
                reviewer_note TEXT NOT NULL,
                edited_payload_json TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        await conn.commit()

    store = AppStore(db_file)
    await store.initialize()
    assert store.dialect == SqlDialect.SQLITE
    assert await store.health_check() is True

    # Upgraded columns accept actor_id and channel
    await store.record_approval(
        "thread_1",
        ApprovalDecision(work_order_id="wo_1", action=ApprovalAction.APPROVE, reviewer_note="LGTM"),
        actor_id="ou_alice",
        channel="feishu",
    )
    logs = await store.list_approval_logs(thread_id="thread_1")
    assert len(logs) == 1
    assert logs[0]["actor_id"] == "ou_alice"
    assert logs[0]["approval_channel"] == "feishu"

    # Inbound event idempotency
    first = await store.mark_inbound_event_if_new(
        event_id="evt_feishu_001",
        channel="feishu",
        thread_id="thread_1",
        actor_id="ou_alice",
    )
    second = await store.mark_inbound_event_if_new(
        event_id="evt_feishu_001",
        channel="feishu",
        thread_id="thread_1",
        actor_id="ou_alice",
    )
    assert first is True
    assert second is False
    await store.close()


def test_factories_route_between_sqlite_and_postgres(tmp_path: Path) -> None:
    local_settings = RuntimeSettings(atg_data_dir=str(tmp_path / ".local"))
    sq_store = create_app_store(local_settings, demo=False, root_dir=tmp_path)
    sq_cp = create_checkpointer_provider(local_settings, demo=False, root_dir=tmp_path)
    assert isinstance(sq_store.driver, SqliteSqlDriver)
    assert isinstance(sq_cp, SqliteCheckpointerProvider)

    pg_settings = RuntimeSettings(
        atg_data_dir=str(tmp_path / ".local"),
        atg_database_url="postgresql+psycopg://atg:pass@localhost:5432/atg",
        atg_db_pool_min_size=2,
        atg_db_pool_max_size=8,
    )
    # Demo mode stays on SQLite even when ATG_DATABASE_URL is configured
    demo_store = create_app_store(pg_settings, demo=True, root_dir=tmp_path)
    assert isinstance(demo_store.driver, SqliteSqlDriver)

    # Non-demo mode routes to PostgreSQL drivers & AsyncPostgresSaver provider
    pg_store = create_app_store(pg_settings, demo=False, root_dir=tmp_path)
    pg_cp = create_checkpointer_provider(pg_settings, demo=False, root_dir=tmp_path)
    assert isinstance(pg_store.driver, PostgresSqlDriver)
    assert pg_store.driver.dsn == "postgresql://atg:pass@localhost:5432/atg"
    assert pg_store.driver.max_size == 8
    assert isinstance(pg_cp, PostgresCheckpointerProvider)
    assert pg_cp.dsn == "postgresql://atg:pass@localhost:5432/atg"


@pytest.mark.asyncio
async def test_postgres_checkpointer_provider_configures_pool_and_serde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _FakePool:
        def __init__(self, **kwargs: Any) -> None:
            captured["pool_kwargs"] = kwargs
            self.opened = False
            self.closed = False

        async def open(self) -> None:
            self.opened = True

        async def close(self) -> None:
            self.closed = True

    class _FakeSaver:
        setup_calls = 0

        def __init__(self, conn: Any, serde: Any = None) -> None:
            captured["saver_conn"] = conn
            captured["saver_serde"] = serde

        async def setup(self) -> None:
            type(self).setup_calls += 1

    import langgraph.checkpoint.postgres.aio as pg_aio
    import psycopg_pool

    monkeypatch.setattr(psycopg_pool, "AsyncConnectionPool", _FakePool)
    monkeypatch.setattr(pg_aio, "AsyncPostgresSaver", _FakeSaver)

    provider = PostgresCheckpointerProvider(
        "postgresql+psycopg://atg:pass@localhost:5432/atg",
        min_size=2,
        max_size=6,
    )
    async with provider.open() as saver1:
        assert isinstance(saver1, _FakeSaver)
    # Second open reuses pool & skips duplicate setup()
    async with provider.open() as saver2:
        assert isinstance(saver2, _FakeSaver)

    assert _FakeSaver.setup_calls == 1
    pool_kwargs = captured["pool_kwargs"]
    assert pool_kwargs["conninfo"] == "postgresql://atg:pass@localhost:5432/atg"
    assert pool_kwargs["open"] is False
    assert pool_kwargs["kwargs"]["autocommit"] is True
    assert pool_kwargs["kwargs"]["prepare_threshold"] == 0
    assert captured["saver_serde"] is not None

    await provider.close()
    assert captured["saver_conn"].closed is True


@pytest.mark.asyncio
async def test_optional_live_postgres_integration() -> None:
    live_dsn = os.environ.get("ATG_TEST_POSTGRES_URL", "").strip()
    if not live_dsn:
        pytest.skip("Set ATG_TEST_POSTGRES_URL to run live PostgreSQL integration test.")

    store = AppStore(live_dsn)
    try:
        await store.initialize()
        assert await store.health_check() is True
        mission = MissionSpec(title="PG Test", raw_prompt="PG Test", objective="Verify PG")
        await store.save_mission(mission, thread_id="pg_thread_1")
        loaded = await store.get_mission(mission.mission_id)
        assert loaded is not None and loaded.title == "PG Test"
    finally:
        await store.close()
