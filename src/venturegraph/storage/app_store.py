"""Async SQLite application domain store (strictly separated from LangGraph checkpointer DB)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiosqlite

from venturegraph.core.schemas import (
    ApprovalDecision,
    DispatchResult,
    ExecutivePlan,
    RepoTelemetry,
    RevenueEntry,
    WorkOrder,
    WorkOrderStatus,
    new_id,
    utc_now_iso,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS portfolio_scans (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    repo_count INTEGER NOT NULL,
    telemetry_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    north_star_summary TEXT NOT NULL,
    strategic_verdict TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    markdown_brief TEXT NOT NULL
);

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
);

CREATE TABLE IF NOT EXISTS approval_logs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    work_order_id TEXT NOT NULL,
    action TEXT NOT NULL,
    reviewer_note TEXT NOT NULL,
    edited_payload_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revenue_entries (
    id TEXT PRIMARY KEY,
    track_id TEXT NOT NULL,
    period_month TEXT NOT NULL,
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    category TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    role TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_events (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    node_name TEXT NOT NULL,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class AppStore:
    """Append-friendly relational store powering the Command Center UI and CLI queries."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)

    async def initialize(self) -> None:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA_SQL)
            await db.commit()

    async def save_scan(self, telemetry: list[RepoTelemetry]) -> str:
        scan_id = new_id("scan")
        payload = json.dumps(
            [item.model_dump(mode="json") for item in telemetry], ensure_ascii=False
        )
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO portfolio_scans (id, created_at, repo_count, telemetry_json) VALUES (?, ?, ?, ?)",
                (scan_id, utc_now_iso(), len(telemetry), payload),
            )
            await db.commit()
        return scan_id

    async def get_latest_scan(self) -> list[RepoTelemetry]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT telemetry_json FROM portfolio_scans ORDER BY created_at DESC LIMIT 1"
            )
            row = await cursor.fetchone()
        if not row:
            return []
        raw = json.loads(row[0])
        return [RepoTelemetry.model_validate(item) for item in raw]

    async def save_plan(self, plan: ExecutivePlan) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO plans
                (plan_id, thread_id, created_at, north_star_summary, strategic_verdict, plan_json, markdown_brief)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan.plan_id,
                    plan.thread_id,
                    plan.created_at,
                    plan.north_star_summary,
                    plan.strategic_verdict,
                    plan.model_dump_json(),
                    plan.markdown_brief,
                ),
            )
            now = utc_now_iso()
            for wo in plan.work_orders:
                await db.execute(
                    """
                    INSERT OR REPLACE INTO work_orders
                    (id, plan_id, thread_id, track_id, repo_name, title, adapter_type, risk_level, status, order_json, result_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT result_json FROM work_orders WHERE id = ?), NULL), ?)
                    """,
                    (
                        wo.id,
                        plan.plan_id,
                        plan.thread_id,
                        wo.track_id,
                        wo.repo_name,
                        wo.title,
                        wo.adapter_type.value,
                        wo.risk_level.value,
                        wo.status.value,
                        wo.model_dump_json(),
                        wo.id,
                        now,
                    ),
                )
            await db.commit()

    async def get_latest_plan(self) -> ExecutivePlan | None:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT plan_json FROM plans ORDER BY created_at DESC LIMIT 1"
            )
            row = await cursor.fetchone()
        if not row:
            return None
        return ExecutivePlan.model_validate_json(row[0])

    async def list_plans(self, limit: int = 10) -> list[ExecutivePlan]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT plan_json FROM plans ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            rows = await cursor.fetchall()
        return [ExecutivePlan.model_validate_json(row[0]) for row in rows]

    async def update_work_order_result(
        self,
        work_order: WorkOrder,
        result: DispatchResult | None = None,
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                UPDATE work_orders
                SET status = ?, order_json = ?, result_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    work_order.status.value,
                    work_order.model_dump_json(),
                    result.model_dump_json() if result else None,
                    utc_now_iso(),
                    work_order.id,
                ),
            )
            await db.commit()

    async def list_work_orders(
        self,
        status: WorkOrderStatus | None = None,
        thread_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        query = "SELECT order_json, result_json, thread_id, plan_id FROM work_orders"
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if thread_id is not None:
            clauses.append("thread_id = ?")
            params.append(thread_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()

        results: list[dict[str, Any]] = []
        for order_json, result_json, tid, pid in rows:
            results.append(
                {
                    "work_order": json.loads(order_json),
                    "dispatch_result": json.loads(result_json) if result_json else None,
                    "thread_id": tid,
                    "plan_id": pid,
                }
            )
        return results

    async def record_approval(self, thread_id: str, decision: ApprovalDecision) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO approval_logs
                (id, thread_id, work_order_id, action, reviewer_note, edited_payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("appr"),
                    thread_id,
                    decision.work_order_id,
                    decision.action.value,
                    decision.reviewer_note,
                    json.dumps(decision.edited_payload, ensure_ascii=False)
                    if decision.edited_payload is not None
                    else None,
                    utc_now_iso(),
                ),
            )
            await db.commit()

    async def add_revenue_entry(self, entry: RevenueEntry) -> RevenueEntry:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO revenue_entries
                (id, track_id, period_month, amount, currency, category, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.id,
                    entry.track_id,
                    entry.period_month,
                    entry.amount,
                    entry.currency,
                    entry.category,
                    entry.note,
                    entry.created_at,
                ),
            )
            await db.commit()
        return entry

    async def list_revenue_entries(self, limit: int = 100) -> list[RevenueEntry]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                SELECT id, track_id, period_month, amount, currency, category, note, created_at
                FROM revenue_entries
                ORDER BY period_month DESC, created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
        return [
            RevenueEntry(
                id=r[0],
                track_id=r[1],
                period_month=r[2],
                amount=r[3],
                currency=r[4],
                category=r[5],
                note=r[6],
                created_at=r[7],
            )
            for r in rows
        ]

    async def get_monthly_revenue_by_track(
        self, period_month: str | None = None
    ) -> dict[str, float]:
        async with aiosqlite.connect(self.db_path) as db:
            if period_month:
                cursor = await db.execute(
                    """
                    SELECT track_id, SUM(CASE WHEN category = 'expense' THEN -amount ELSE amount END)
                    FROM revenue_entries
                    WHERE period_month = ?
                    GROUP BY track_id
                    """,
                    (period_month,),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT track_id, SUM(CASE WHEN category = 'expense' THEN -amount ELSE amount END)
                    FROM revenue_entries
                    WHERE period_month = (SELECT MAX(period_month) FROM revenue_entries)
                    GROUP BY track_id
                    """
                )
            rows = await cursor.fetchall()
        return {str(r[0]): float(r[1] or 0.0) for r in rows}

    async def append_chat_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        agent_name: str = "ceo_supervisor",
    ) -> dict[str, Any]:
        msg_id = new_id("msg")
        created_at = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO chat_messages (id, thread_id, role, agent_name, content, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (msg_id, thread_id, role, agent_name, content, created_at),
            )
            await db.commit()
        return {
            "id": msg_id,
            "thread_id": thread_id,
            "role": role,
            "agent_name": agent_name,
            "content": content,
            "created_at": created_at,
        }

    async def list_chat_messages(self, thread_id: str, limit: int = 100) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                SELECT id, thread_id, role, agent_name, content, created_at
                FROM chat_messages
                WHERE thread_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (thread_id, limit),
            )
            rows = await cursor.fetchall()
        return [
            {
                "id": r[0],
                "thread_id": r[1],
                "role": r[2],
                "agent_name": r[3],
                "content": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]

    async def log_run_event(
        self,
        thread_id: str,
        node_name: str,
        event_type: str,
        summary: str,
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO run_events (id, thread_id, node_name, event_type, summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (new_id("evt"), thread_id, node_name, event_type, summary, utc_now_iso()),
            )
            await db.commit()

    async def list_run_events(
        self, thread_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            if thread_id:
                cursor = await db.execute(
                    """
                    SELECT id, thread_id, node_name, event_type, summary, created_at
                    FROM run_events
                    WHERE thread_id = ?
                    ORDER BY created_at ASC
                    LIMIT ?
                    """,
                    (thread_id, limit),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT id, thread_id, node_name, event_type, summary, created_at
                    FROM run_events
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
            rows = await cursor.fetchall()
        return [
            {
                "id": r[0],
                "thread_id": r[1],
                "node_name": r[2],
                "event_type": r[3],
                "summary": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]
