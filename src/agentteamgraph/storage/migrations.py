"""Idempotent, dialect-aware relational schema migrations for SQLite and PostgreSQL."""

from __future__ import annotations

from agentteamgraph.core.schemas import utc_now_iso
from agentteamgraph.storage.drivers import BaseSqlDriver, SqlDialect


def _float_type(dialect: SqlDialect) -> str:
    return "DOUBLE PRECISION" if dialect == SqlDialect.POSTGRES else "REAL"


def build_initial_ddl(dialect: SqlDialect) -> list[str]:
    """Return dialect-compatible initial DDL statements for all AgentTeamGraph domain tables."""
    flt = _float_type(dialect)
    return [
        """
        CREATE TABLE IF NOT EXISTS atg_schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS portfolio_scans (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            repo_count INTEGER NOT NULL,
            telemetry_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS plans (
            plan_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            north_star_summary TEXT NOT NULL,
            strategic_verdict TEXT NOT NULL,
            plan_json TEXT NOT NULL,
            markdown_brief TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS work_orders (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            track_id TEXT NOT NULL,
            repo_name TEXT NOT NULL,
            title TEXT NOT NULL,
            adapter_type TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            status TEXT NOT NULL,
            order_json TEXT NOT NULL,
            result_json TEXT,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS approval_logs (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            work_order_id TEXT NOT NULL,
            action TEXT NOT NULL,
            reviewer_note TEXT NOT NULL,
            edited_payload_json TEXT,
            actor_id TEXT NOT NULL DEFAULT '',
            approval_channel TEXT NOT NULL DEFAULT 'api',
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS revenue_entries (
            id TEXT PRIMARY KEY,
            track_id TEXT NOT NULL,
            period_month TEXT NOT NULL,
            amount {flt} NOT NULL,
            currency TEXT NOT NULL,
            category TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS run_events (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            node_name TEXT NOT NULL,
            event_type TEXT NOT NULL,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS missions (
            mission_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            title TEXT NOT NULL,
            raw_prompt TEXT NOT NULL,
            preset TEXT,
            status TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS managed_agents (
            agent_id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL,
            parent_id TEXT,
            depth INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            status TEXT NOT NULL,
            risk_ceiling TEXT NOT NULL,
            spec_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS agent_assignments (
            assignment_id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            round_index INTEGER NOT NULL,
            status TEXT NOT NULL,
            assignment_json TEXT NOT NULL,
            feedback_json TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mission_rounds (
            id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            round_index INTEGER NOT NULL,
            decision TEXT NOT NULL,
            verdict_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS processed_inbound_events (
            event_id TEXT PRIMARY KEY,
            channel TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS evolution_experiments (
            experiment_id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL DEFAULT '',
            repo_path TEXT NOT NULL,
            base_commit TEXT NOT NULL DEFAULT '',
            generation INTEGER NOT NULL DEFAULT 1,
            mode TEXT NOT NULL,
            title TEXT NOT NULL,
            verdict TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            metric_before {flt},
            metric_after {flt},
            metric_delta {flt},
            agent_count INTEGER NOT NULL DEFAULT 1,
            wall_seconds {flt} NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            record_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_managed_agents_mission ON managed_agents(mission_id, parent_id)",
        "CREATE INDEX IF NOT EXISTS idx_assignments_mission_round ON agent_assignments(mission_id, round_index)",
        "CREATE INDEX IF NOT EXISTS idx_approval_logs_thread ON approval_logs(thread_id, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_work_orders_thread_status ON work_orders(thread_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_evolution_experiments_repo ON evolution_experiments(repo_path, generation DESC, created_at DESC)",
    ]


async def apply_migrations(driver: BaseSqlDriver) -> list[str]:
    """Run all idempotent migrations and return the list of newly applied migration versions."""
    await driver.initialize()
    await driver.execute_ddl(build_initial_ddl(driver.dialect))

    existing_rows = await driver.fetchall("SELECT version FROM atg_schema_migrations")
    applied = {str(r["version"]) for r in existing_rows}
    newly_applied: list[str] = []

    if "0001_initial_schema" not in applied:
        await driver.execute(
            """
            INSERT INTO atg_schema_migrations (version, description, applied_at)
            VALUES (?, ?, ?)
            ON CONFLICT (version) DO NOTHING
            """,
            ("0001_initial_schema", "Initial AgentTeamGraph domain tables", utc_now_iso()),
        )
        newly_applied.append("0001_initial_schema")

    if "0002_audit_and_inbound_events" not in applied:
        if not await driver.table_has_column("approval_logs", "actor_id"):
            await driver.execute_ddl(
                ["ALTER TABLE approval_logs ADD COLUMN actor_id TEXT NOT NULL DEFAULT ''"]
            )
        if not await driver.table_has_column("approval_logs", "approval_channel"):
            await driver.execute_ddl(
                [
                    "ALTER TABLE approval_logs ADD COLUMN approval_channel TEXT NOT NULL DEFAULT 'api'"
                ]
            )
        await driver.execute(
            """
            INSERT INTO atg_schema_migrations (version, description, applied_at)
            VALUES (?, ?, ?)
            ON CONFLICT (version) DO NOTHING
            """,
            (
                "0002_audit_and_inbound_events",
                "Add actor_id/approval_channel audit columns and processed_inbound_events",
                utc_now_iso(),
            ),
        )
        newly_applied.append("0002_audit_and_inbound_events")

    if "0003_evolution_experiments" not in applied:
        await driver.execute(
            """
            INSERT INTO atg_schema_migrations (version, description, applied_at)
            VALUES (?, ?, ?)
            ON CONFLICT (version) DO NOTHING
            """,
            (
                "0003_evolution_experiments",
                "Add evolution_experiments table for isolated worktree & RSI efficiency ledger",
                utc_now_iso(),
            ),
        )
        newly_applied.append("0003_evolution_experiments")

    return newly_applied


__all__ = ["apply_migrations", "build_initial_ddl"]
