"""Domain-segmented relational repositories running identically over SQLite and PostgreSQL."""

from __future__ import annotations

import json
from typing import Any

from agentteamgraph.core.schemas import (
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    AgentStatus,
    ApprovalDecision,
    DispatchResult,
    EvaluationVerdict,
    ExecutivePlan,
    MissionSpec,
    RepoTelemetry,
    RevenueEntry,
    WorkOrder,
    WorkOrderStatus,
    new_id,
    utc_now_iso,
)
from agentteamgraph.evolution.schemas import (
    EvolutionMode,
    ExperimentRecord,
    ExperimentVerdict,
)
from agentteamgraph.storage.drivers import BaseSqlDriver


class BaseRepository:
    """Base repository owning a dialect-agnostic `BaseSqlDriver`."""

    def __init__(self, driver: BaseSqlDriver) -> None:
        self._driver = driver


class MissionRepository(BaseRepository):
    """Persistence for v0.2+ hierarchical control-plane entities (missions, agents, assignments, rounds)."""

    async def save_mission(
        self,
        mission: MissionSpec,
        *,
        thread_id: str = "",
        status: str = "active",
    ) -> None:
        now = utc_now_iso()
        fallback_thread_id = thread_id or mission.mission_id
        await self._driver.execute(
            """
            INSERT INTO missions
            (mission_id, thread_id, title, raw_prompt, preset, status, manifest_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mission_id) DO UPDATE SET
                thread_id = COALESCE(NULLIF(?, ''), missions.thread_id),
                title = excluded.title,
                raw_prompt = excluded.raw_prompt,
                preset = excluded.preset,
                status = excluded.status,
                manifest_json = excluded.manifest_json,
                updated_at = excluded.updated_at
            """,
            (
                mission.mission_id,
                fallback_thread_id,
                mission.title,
                mission.raw_prompt,
                mission.preset,
                status,
                mission.model_dump_json(),
                now,
                now,
                thread_id,
            ),
        )

    async def get_mission(self, mission_id: str) -> MissionSpec | None:
        row = await self._driver.fetchone(
            "SELECT manifest_json FROM missions WHERE mission_id = ?",
            (mission_id,),
        )
        if not row:
            return None
        return MissionSpec.model_validate_json(str(row["manifest_json"]))

    async def list_missions(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[MissionSpec]:
        records = await self.list_mission_records(status=status, limit=limit)
        return [record["mission"] for record in records]

    async def list_mission_records(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT mission_id, thread_id, title, preset, status, manifest_json, "
            "created_at, updated_at FROM missions"
        )
        params: list[Any] = []
        if status is not None:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY updated_at DESC, created_at DESC LIMIT ?"
        params.append(limit)
        rows = await self._driver.fetchall(query, params)
        return [
            {
                "mission_id": str(r["mission_id"]),
                "thread_id": str(r["thread_id"]),
                "title": str(r["title"]),
                "preset": str(r["preset"]) if r["preset"] is not None else None,
                "status": str(r["status"]),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
                "mission": MissionSpec.model_validate_json(str(r["manifest_json"])),
            }
            for r in rows
        ]

    async def save_agent(self, agent: AgentSpec) -> None:
        now = utc_now_iso()
        stored = agent.model_copy(update={"updated_at": now})
        await self._driver.execute(
            """
            INSERT INTO managed_agents
            (agent_id, mission_id, parent_id, depth, name, role, status, risk_ceiling, spec_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                mission_id = excluded.mission_id,
                parent_id = excluded.parent_id,
                depth = excluded.depth,
                name = excluded.name,
                role = excluded.role,
                status = excluded.status,
                risk_ceiling = excluded.risk_ceiling,
                spec_json = excluded.spec_json,
                updated_at = excluded.updated_at
            """,
            (
                stored.agent_id,
                stored.mission_id,
                stored.parent_id,
                stored.depth,
                stored.name,
                stored.role,
                stored.status.value,
                stored.risk_ceiling.value,
                stored.model_dump_json(),
                stored.created_at,
                stored.updated_at,
            ),
        )

    async def get_agent(self, agent_id: str) -> AgentSpec | None:
        row = await self._driver.fetchone(
            "SELECT spec_json FROM managed_agents WHERE agent_id = ?",
            (agent_id,),
        )
        if not row:
            return None
        return AgentSpec.model_validate_json(str(row["spec_json"]))

    async def list_agents(
        self,
        *,
        mission_id: str | None = None,
        status: AgentStatus | None = None,
        parent_id: str | None = None,
        limit: int = 100,
    ) -> list[AgentSpec]:
        query = "SELECT spec_json FROM managed_agents"
        clauses: list[str] = []
        params: list[Any] = []
        if mission_id is not None:
            clauses.append("mission_id = ?")
            params.append(mission_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if parent_id is not None:
            clauses.append("parent_id = ?")
            params.append(parent_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY depth ASC, created_at ASC LIMIT ?"
        params.append(limit)
        rows = await self._driver.fetchall(query, params)
        return [AgentSpec.model_validate_json(str(r["spec_json"])) for r in rows]

    async def update_agent_status(
        self,
        agent_id: str,
        status: AgentStatus,
        *,
        termination_reason: str | None = None,
    ) -> AgentSpec | None:
        existing = await self.get_agent(agent_id)
        if existing is None:
            return None

        updates: dict[str, Any] = {
            "status": status,
            "updated_at": utc_now_iso(),
        }
        if termination_reason is not None:
            updates["termination_reason"] = termination_reason
        updated = existing.model_copy(update=updates)

        await self._driver.execute(
            """
            UPDATE managed_agents
            SET status = ?, spec_json = ?, updated_at = ?
            WHERE agent_id = ?
            """,
            (
                updated.status.value,
                updated.model_dump_json(),
                updated.updated_at,
                updated.agent_id,
            ),
        )
        return updated

    async def save_assignment(
        self,
        assignment: AgentAssignment,
        *,
        status: str = "running",
    ) -> None:
        now = utc_now_iso()
        await self._driver.execute(
            """
            INSERT INTO agent_assignments
            (assignment_id, mission_id, agent_id, round_index, status, assignment_json, feedback_json, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, NULL)
            ON CONFLICT(assignment_id) DO UPDATE SET
                mission_id = excluded.mission_id,
                agent_id = excluded.agent_id,
                round_index = excluded.round_index,
                status = excluded.status,
                assignment_json = excluded.assignment_json
            """,
            (
                assignment.assignment_id,
                assignment.mission_id,
                assignment.agent_id,
                assignment.round_index,
                status,
                assignment.model_dump_json(),
                now,
            ),
        )

    async def update_assignment_feedback(
        self,
        assignment_id: str,
        feedback: AgentFeedback,
    ) -> None:
        await self._driver.execute(
            """
            UPDATE agent_assignments
            SET status = ?, feedback_json = ?, finished_at = ?
            WHERE assignment_id = ?
            """,
            (
                feedback.status,
                feedback.model_dump_json(),
                feedback.completed_at,
                assignment_id,
            ),
        )

    async def list_assignments(
        self,
        *,
        mission_id: str | None = None,
        agent_id: str | None = None,
        round_index: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT assignment_id, mission_id, agent_id, round_index, status, "
            "assignment_json, feedback_json, started_at, finished_at "
            "FROM agent_assignments"
        )
        clauses: list[str] = []
        params: list[Any] = []
        if mission_id is not None:
            clauses.append("mission_id = ?")
            params.append(mission_id)
        if agent_id is not None:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if round_index is not None:
            clauses.append("round_index = ?")
            params.append(round_index)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY round_index ASC, started_at ASC LIMIT ?"
        params.append(limit)
        rows = await self._driver.fetchall(query, params)
        return [
            {
                "assignment_id": r["assignment_id"],
                "mission_id": r["mission_id"],
                "agent_id": r["agent_id"],
                "round_index": r["round_index"],
                "status": r["status"],
                "assignment": json.loads(str(r["assignment_json"])),
                "feedback": json.loads(str(r["feedback_json"])) if r["feedback_json"] else None,
                "started_at": r["started_at"],
                "finished_at": r["finished_at"],
            }
            for r in rows
        ]

    async def save_mission_round(
        self,
        mission_id: str,
        thread_id: str,
        verdict: EvaluationVerdict,
    ) -> str:
        round_id = new_id("rnd")
        await self._driver.execute(
            """
            INSERT INTO mission_rounds
            (id, mission_id, thread_id, round_index, decision, verdict_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                round_id,
                mission_id,
                thread_id,
                verdict.round_index,
                verdict.decision,
                verdict.model_dump_json(),
                utc_now_iso(),
            ),
        )
        return round_id

    async def list_mission_rounds(
        self,
        mission_id: str,
        *,
        limit: int = 50,
    ) -> list[EvaluationVerdict]:
        rows = await self._driver.fetchall(
            """
            SELECT verdict_json
            FROM mission_rounds
            WHERE mission_id = ?
            ORDER BY round_index ASC, created_at ASC
            LIMIT ?
            """,
            (mission_id, limit),
        )
        return [EvaluationVerdict.model_validate_json(str(r["verdict_json"])) for r in rows]


class ExecutionRepository(BaseRepository):
    """Persistence for executive plans, work orders, HITL audit logs, inbound events, and traces."""

    async def save_plan(self, plan: ExecutivePlan) -> None:
        now = utc_now_iso()
        statements: list[tuple[str, tuple[Any, ...]]] = [
            (
                """
                INSERT INTO plans
                (plan_id, thread_id, created_at, north_star_summary, strategic_verdict, plan_json, markdown_brief)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_id) DO UPDATE SET
                    thread_id = excluded.thread_id,
                    north_star_summary = excluded.north_star_summary,
                    strategic_verdict = excluded.strategic_verdict,
                    plan_json = excluded.plan_json,
                    markdown_brief = excluded.markdown_brief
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
        ]
        for wo in plan.work_orders:
            statements.append(
                (
                    """
                    INSERT INTO work_orders
                    (id, plan_id, thread_id, track_id, repo_name, title, adapter_type, risk_level, status, order_json, result_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        plan_id = excluded.plan_id,
                        thread_id = excluded.thread_id,
                        track_id = excluded.track_id,
                        repo_name = excluded.repo_name,
                        title = excluded.title,
                        adapter_type = excluded.adapter_type,
                        risk_level = excluded.risk_level,
                        status = excluded.status,
                        order_json = excluded.order_json,
                        updated_at = excluded.updated_at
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
                        now,
                    ),
                )
            )
        await self._driver.execute_batch(statements)

    async def get_latest_plan(self) -> ExecutivePlan | None:
        row = await self._driver.fetchone(
            "SELECT plan_json FROM plans ORDER BY created_at DESC LIMIT 1"
        )
        if not row:
            return None
        return ExecutivePlan.model_validate_json(str(row["plan_json"]))

    async def list_plans(self, limit: int = 10) -> list[ExecutivePlan]:
        rows = await self._driver.fetchall(
            "SELECT plan_json FROM plans ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [ExecutivePlan.model_validate_json(str(r["plan_json"])) for r in rows]

    async def update_work_order_result(
        self,
        work_order: WorkOrder,
        result: DispatchResult | None = None,
    ) -> None:
        await self._driver.execute(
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
        rows = await self._driver.fetchall(query, params)
        return [
            {
                "work_order": json.loads(str(r["order_json"])),
                "dispatch_result": json.loads(str(r["result_json"])) if r["result_json"] else None,
                "thread_id": r["thread_id"],
                "plan_id": r["plan_id"],
            }
            for r in rows
        ]

    async def record_approval(
        self,
        thread_id: str,
        decision: ApprovalDecision,
        *,
        actor_id: str = "",
        channel: str = "api",
    ) -> None:
        await self._driver.execute(
            """
            INSERT INTO approval_logs
            (id, thread_id, work_order_id, action, reviewer_note, edited_payload_json, actor_id, approval_channel, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                actor_id,
                channel,
                utc_now_iso(),
            ),
        )

    async def list_approval_logs(
        self,
        *,
        thread_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT id, thread_id, work_order_id, action, reviewer_note, "
            "edited_payload_json, actor_id, approval_channel, created_at "
            "FROM approval_logs"
        )
        params: list[Any] = []
        if thread_id is not None:
            query += " WHERE thread_id = ?"
            params.append(thread_id)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = await self._driver.fetchall(query, params)
        return [
            {
                "id": r["id"],
                "thread_id": r["thread_id"],
                "work_order_id": r["work_order_id"],
                "action": r["action"],
                "reviewer_note": r["reviewer_note"],
                "edited_payload": (
                    json.loads(str(r["edited_payload_json"])) if r["edited_payload_json"] else None
                ),
                "actor_id": r.get("actor_id", ""),
                "approval_channel": r.get("approval_channel", "api"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    async def mark_inbound_event_if_new(
        self,
        *,
        event_id: str,
        channel: str,
        thread_id: str,
        actor_id: str,
    ) -> bool:
        """Idempotency guard for inbound approval webhooks (returns False if already processed)."""
        existing = await self._driver.fetchone(
            "SELECT event_id FROM processed_inbound_events WHERE event_id = ?",
            (event_id,),
        )
        if existing is not None:
            return False
        await self._driver.execute(
            """
            INSERT INTO processed_inbound_events (event_id, channel, thread_id, actor_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (event_id) DO NOTHING
            """,
            (event_id, channel, thread_id, actor_id, utc_now_iso()),
        )
        return True

    async def log_run_event(
        self,
        thread_id: str,
        node_name: str,
        event_type: str,
        summary: str,
    ) -> None:
        await self._driver.execute(
            """
            INSERT INTO run_events (id, thread_id, node_name, event_type, summary, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (new_id("evt"), thread_id, node_name, event_type, summary, utc_now_iso()),
        )

    async def list_run_events(
        self, thread_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        if thread_id:
            rows = await self._driver.fetchall(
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
            rows = await self._driver.fetchall(
                """
                SELECT id, thread_id, node_name, event_type, summary, created_at
                FROM run_events
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        return [
            {
                "id": r["id"],
                "thread_id": r["thread_id"],
                "node_name": r["node_name"],
                "event_type": r["event_type"],
                "summary": r["summary"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]


class LegacyPortfolioRepository(BaseRepository):
    """Isolated repository for v0.1 solo-founder scans, revenue ledger, and War Room chat."""

    async def save_scan(self, telemetry: list[RepoTelemetry]) -> str:
        scan_id = new_id("scan")
        payload = json.dumps(
            [item.model_dump(mode="json") for item in telemetry], ensure_ascii=False
        )
        await self._driver.execute(
            "INSERT INTO portfolio_scans (id, created_at, repo_count, telemetry_json) VALUES (?, ?, ?, ?)",
            (scan_id, utc_now_iso(), len(telemetry), payload),
        )
        return scan_id

    async def get_latest_scan(self) -> list[RepoTelemetry]:
        row = await self._driver.fetchone(
            "SELECT telemetry_json FROM portfolio_scans ORDER BY created_at DESC LIMIT 1"
        )
        if not row:
            return []
        raw = json.loads(str(row["telemetry_json"]))
        return [RepoTelemetry.model_validate(item) for item in raw]

    async def add_revenue_entry(self, entry: RevenueEntry) -> RevenueEntry:
        await self._driver.execute(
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
        return entry

    async def list_revenue_entries(self, limit: int = 100) -> list[RevenueEntry]:
        rows = await self._driver.fetchall(
            """
            SELECT id, track_id, period_month, amount, currency, category, note, created_at
            FROM revenue_entries
            ORDER BY period_month DESC, created_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [
            RevenueEntry(
                id=str(r["id"]),
                track_id=str(r["track_id"]),
                period_month=str(r["period_month"]),
                amount=float(r["amount"]),
                currency=str(r["currency"]),
                category=str(r["category"]),
                note=str(r["note"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    async def get_monthly_revenue_by_track(
        self, period_month: str | None = None
    ) -> dict[str, float]:
        if period_month:
            rows = await self._driver.fetchall(
                """
                SELECT track_id, SUM(CASE WHEN category = 'expense' THEN -amount ELSE amount END) AS total
                FROM revenue_entries
                WHERE period_month = ?
                GROUP BY track_id
                """,
                (period_month,),
            )
        else:
            rows = await self._driver.fetchall(
                """
                SELECT track_id, SUM(CASE WHEN category = 'expense' THEN -amount ELSE amount END) AS total
                FROM revenue_entries
                WHERE period_month = (SELECT MAX(period_month) FROM revenue_entries)
                GROUP BY track_id
                """
            )
        return {str(r["track_id"]): float(r["total"] or 0.0) for r in rows}

    async def append_chat_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        agent_name: str = "ceo_supervisor",
    ) -> dict[str, Any]:
        msg_id = new_id("msg")
        created_at = utc_now_iso()
        await self._driver.execute(
            """
            INSERT INTO chat_messages (id, thread_id, role, agent_name, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (msg_id, thread_id, role, agent_name, content, created_at),
        )
        return {
            "id": msg_id,
            "thread_id": thread_id,
            "role": role,
            "agent_name": agent_name,
            "content": content,
            "created_at": created_at,
        }

    async def list_chat_messages(self, thread_id: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = await self._driver.fetchall(
            """
            SELECT id, thread_id, role, agent_name, content, created_at
            FROM chat_messages
            WHERE thread_id = ?
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (thread_id, limit),
        )
        return [
            {
                "id": r["id"],
                "thread_id": r["thread_id"],
                "role": r["role"],
                "agent_name": r["agent_name"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]


class EvolutionRepository(BaseRepository):
    """Persistence and efficiency analytics for isolated-worktree & RSI experiments."""

    async def save_experiment(self, record: ExperimentRecord) -> None:
        await self._driver.execute(
            """
            INSERT INTO evolution_experiments (
                experiment_id, mission_id, repo_path, base_commit, generation, mode,
                title, verdict, metric_name, metric_before, metric_after, metric_delta,
                agent_count, wall_seconds, total_tokens, record_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(experiment_id) DO UPDATE SET
                verdict = excluded.verdict,
                metric_after = excluded.metric_after,
                metric_delta = excluded.metric_delta,
                wall_seconds = excluded.wall_seconds,
                total_tokens = excluded.total_tokens,
                record_json = excluded.record_json
            """,
            (
                record.experiment_id,
                record.mission_id,
                record.repo_path,
                record.base_commit,
                record.generation,
                record.mode.value,
                record.title,
                record.verdict.value,
                record.metric_name,
                record.metric_before,
                record.metric_after,
                record.metric_delta,
                record.agent_count,
                record.wall_seconds,
                record.total_tokens,
                record.model_dump_json(),
                record.created_at,
            ),
        )

    async def get_experiment(self, experiment_id: str) -> ExperimentRecord | None:
        row = await self._driver.fetchone(
            "SELECT record_json FROM evolution_experiments WHERE experiment_id = ?",
            (experiment_id,),
        )
        if not row:
            return None
        return ExperimentRecord.model_validate_json(str(row["record_json"]))

    async def list_experiments(
        self,
        *,
        repo_path: str | None = None,
        mission_id: str | None = None,
        mode: EvolutionMode | None = None,
        limit: int = 50,
    ) -> list[ExperimentRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if repo_path:
            clauses.append("repo_path = ?")
            params.append(repo_path)
        if mission_id:
            clauses.append("mission_id = ?")
            params.append(mission_id)
        if mode is not None:
            clauses.append("mode = ?")
            params.append(mode.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = await self._driver.fetchall(
            f"""
            SELECT record_json FROM evolution_experiments
            {where}
            ORDER BY created_at DESC, generation DESC
            LIMIT ?
            """,
            params,
        )
        return [ExperimentRecord.model_validate_json(str(r["record_json"])) for r in rows]

    async def update_experiment_verdict(
        self,
        experiment_id: str,
        verdict: ExperimentVerdict,
        *,
        lesson: str = "",
    ) -> ExperimentRecord | None:
        existing = await self.get_experiment(experiment_id)
        if existing is None:
            return None
        updated_lesson = lesson.strip() or existing.lesson
        updated = existing.model_copy(update={"verdict": verdict, "lesson": updated_lesson})
        await self.save_experiment(updated)
        return updated

    async def get_efficiency_summary(
        self,
        *,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        records = await self.list_experiments(repo_path=repo_path, limit=200)
        total = len(records)
        kept = sum(1 for r in records if r.verdict == ExperimentVerdict.KEEP)
        pending = sum(1 for r in records if r.verdict == ExperimentVerdict.PENDING_REVIEW)
        discarded = sum(1 for r in records if r.verdict == ExperimentVerdict.DISCARD)
        deltas = [r.metric_delta for r in records if r.metric_delta is not None]
        best_delta = max(deltas) if deltas else None

        by_mode: dict[str, dict[str, Any]] = {}
        for mode_val in EvolutionMode:
            subset = [r for r in records if r.mode == mode_val]
            if not subset:
                continue
            m_kept = sum(
                1
                for r in subset
                if r.verdict in {ExperimentVerdict.KEEP, ExperimentVerdict.PENDING_REVIEW}
            )
            by_mode[mode_val.value] = {
                "runs": len(subset),
                "keep_or_pending": m_kept,
                "avg_wall_seconds": round(sum(r.wall_seconds for r in subset) / len(subset), 2),
                "avg_tokens": int(round(sum(r.total_tokens for r in subset) / len(subset))),
                "avg_agents": round(sum(r.agent_count for r in subset) / len(subset), 2),
            }

        return {
            "total_experiments": total,
            "kept_count": kept,
            "pending_review_count": pending,
            "discarded_count": discarded,
            "keep_rate_pct": round(((kept + pending) / total) * 100.0, 1) if total > 0 else 0.0,
            "best_metric_delta": best_delta,
            "total_tokens": sum(r.total_tokens for r in records),
            "by_mode": by_mode,
        }


__all__ = [
    "BaseRepository",
    "EvolutionRepository",
    "ExecutionRepository",
    "LegacyPortfolioRepository",
    "MissionRepository",
]
