"""Dialect-agnostic AppStore facade composing Mission, Execution, and LegacyPortfolio repositories."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentteamgraph.config.settings import RuntimeSettings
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
)
from agentteamgraph.evolution.schemas import (
    EvolutionMode,
    ExperimentRecord,
    ExperimentVerdict,
)
from agentteamgraph.storage.drivers import (
    BaseSqlDriver,
    PostgresSqlDriver,
    SqlDialect,
    SqliteSqlDriver,
)
from agentteamgraph.storage.migrations import apply_migrations
from agentteamgraph.storage.repositories import (
    EvolutionRepository,
    ExecutionRepository,
    LegacyPortfolioRepository,
    MissionRepository,
)


class AppStore:
    """Unified async application store supporting both SQLite (local/demo) and PostgreSQL (production).

    Composes domain-segmented repositories (`missions`, `executions`, `portfolio`) while keeping
    100% method compatibility with existing callers and tests.
    """

    def __init__(
        self,
        db_target: str | Path | BaseSqlDriver,
        *,
        pool_min_size: int = 1,
        pool_max_size: int = 10,
    ) -> None:
        if isinstance(db_target, BaseSqlDriver):
            self.driver: BaseSqlDriver = db_target
            self.db_path = getattr(db_target, "db_path", getattr(db_target, "dsn", ""))
        elif isinstance(db_target, str) and db_target.strip().startswith(
            ("postgres://", "postgresql")
        ):
            self.driver = PostgresSqlDriver(
                db_target,
                min_size=pool_min_size,
                max_size=pool_max_size,
            )
            self.db_path = db_target
        else:
            self.driver = SqliteSqlDriver(db_target)
            self.db_path = str(db_target)

        self.missions = MissionRepository(self.driver)
        self.executions = ExecutionRepository(self.driver)
        self.portfolio = LegacyPortfolioRepository(self.driver)
        self.evolution = EvolutionRepository(self.driver)

    @property
    def dialect(self) -> SqlDialect:
        return self.driver.dialect

    async def initialize(self) -> None:
        await apply_migrations(self.driver)

    async def close(self) -> None:
        await self.driver.close()

    async def health_check(self) -> bool:
        return await self.driver.health_check()

    # ------------------------------------------------------------------
    # Legacy Portfolio Repository delegations
    # ------------------------------------------------------------------

    async def save_scan(self, telemetry: list[RepoTelemetry]) -> str:
        return await self.portfolio.save_scan(telemetry)

    async def get_latest_scan(self) -> list[RepoTelemetry]:
        return await self.portfolio.get_latest_scan()

    async def add_revenue_entry(self, entry: RevenueEntry) -> RevenueEntry:
        return await self.portfolio.add_revenue_entry(entry)

    async def list_revenue_entries(self, limit: int = 100) -> list[RevenueEntry]:
        return await self.portfolio.list_revenue_entries(limit=limit)

    async def get_monthly_revenue_by_track(
        self, period_month: str | None = None
    ) -> dict[str, float]:
        return await self.portfolio.get_monthly_revenue_by_track(period_month=period_month)

    async def append_chat_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        agent_name: str = "ceo_supervisor",
    ) -> dict[str, Any]:
        return await self.portfolio.append_chat_message(
            thread_id, role, content, agent_name=agent_name
        )

    async def list_chat_messages(self, thread_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return await self.portfolio.list_chat_messages(thread_id, limit=limit)

    # ------------------------------------------------------------------
    # Execution Repository delegations
    # ------------------------------------------------------------------

    async def save_plan(self, plan: ExecutivePlan) -> None:
        await self.executions.save_plan(plan)

    async def get_latest_plan(self) -> ExecutivePlan | None:
        return await self.executions.get_latest_plan()

    async def list_plans(self, limit: int = 10) -> list[ExecutivePlan]:
        return await self.executions.list_plans(limit=limit)

    async def update_work_order_result(
        self,
        work_order: WorkOrder,
        result: DispatchResult | None = None,
    ) -> None:
        await self.executions.update_work_order_result(work_order, result)

    async def list_work_orders(
        self,
        status: WorkOrderStatus | None = None,
        thread_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return await self.executions.list_work_orders(
            status=status, thread_id=thread_id, limit=limit
        )

    async def record_approval(
        self,
        thread_id: str,
        decision: ApprovalDecision,
        *,
        actor_id: str = "",
        channel: str = "api",
    ) -> None:
        await self.executions.record_approval(
            thread_id, decision, actor_id=actor_id, channel=channel
        )

    async def list_approval_logs(
        self,
        *,
        thread_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return await self.executions.list_approval_logs(thread_id=thread_id, limit=limit)

    async def mark_inbound_event_if_new(
        self,
        *,
        event_id: str,
        channel: str,
        thread_id: str,
        actor_id: str,
    ) -> bool:
        return await self.executions.mark_inbound_event_if_new(
            event_id=event_id,
            channel=channel,
            thread_id=thread_id,
            actor_id=actor_id,
        )

    async def log_run_event(
        self,
        thread_id: str,
        node_name: str,
        event_type: str,
        summary: str,
    ) -> None:
        await self.executions.log_run_event(thread_id, node_name, event_type, summary)

    async def list_run_events(
        self, thread_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        return await self.executions.list_run_events(thread_id=thread_id, limit=limit)

    # ------------------------------------------------------------------
    # Mission Control-Plane Repository delegations
    # ------------------------------------------------------------------

    async def save_mission(
        self,
        mission: MissionSpec,
        *,
        thread_id: str = "",
        status: str = "active",
    ) -> None:
        await self.missions.save_mission(mission, thread_id=thread_id, status=status)

    async def get_mission(self, mission_id: str) -> MissionSpec | None:
        return await self.missions.get_mission(mission_id)

    async def list_missions(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[MissionSpec]:
        return await self.missions.list_missions(status=status, limit=limit)

    async def list_mission_records(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return await self.missions.list_mission_records(status=status, limit=limit)

    async def save_agent(self, agent: AgentSpec) -> None:
        await self.missions.save_agent(agent)

    async def get_agent(self, agent_id: str) -> AgentSpec | None:
        return await self.missions.get_agent(agent_id)

    async def list_agents(
        self,
        *,
        mission_id: str | None = None,
        status: AgentStatus | None = None,
        parent_id: str | None = None,
        limit: int = 100,
    ) -> list[AgentSpec]:
        return await self.missions.list_agents(
            mission_id=mission_id, status=status, parent_id=parent_id, limit=limit
        )

    async def update_agent_status(
        self,
        agent_id: str,
        status: AgentStatus,
        *,
        termination_reason: str | None = None,
    ) -> AgentSpec | None:
        return await self.missions.update_agent_status(
            agent_id, status, termination_reason=termination_reason
        )

    async def save_assignment(
        self,
        assignment: AgentAssignment,
        *,
        status: str = "running",
    ) -> None:
        await self.missions.save_assignment(assignment, status=status)

    async def update_assignment_feedback(
        self,
        assignment_id: str,
        feedback: AgentFeedback,
    ) -> None:
        await self.missions.update_assignment_feedback(assignment_id, feedback)

    async def list_assignments(
        self,
        *,
        mission_id: str | None = None,
        agent_id: str | None = None,
        round_index: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return await self.missions.list_assignments(
            mission_id=mission_id,
            agent_id=agent_id,
            round_index=round_index,
            limit=limit,
        )

    async def save_mission_round(
        self,
        mission_id: str,
        thread_id: str,
        verdict: EvaluationVerdict,
    ) -> str:
        return await self.missions.save_mission_round(mission_id, thread_id, verdict)

    async def list_mission_rounds(
        self,
        mission_id: str,
        *,
        limit: int = 50,
    ) -> list[EvaluationVerdict]:
        return await self.missions.list_mission_rounds(mission_id, limit=limit)

    # ------------------------------------------------------------------
    # Evolution & Efficiency Ledger Repository delegations
    # ------------------------------------------------------------------

    async def save_experiment(self, record: ExperimentRecord) -> None:
        await self.evolution.save_experiment(record)

    async def get_experiment(self, experiment_id: str) -> ExperimentRecord | None:
        return await self.evolution.get_experiment(experiment_id)

    async def list_experiments(
        self,
        *,
        repo_path: str | None = None,
        mission_id: str | None = None,
        mode: EvolutionMode | None = None,
        limit: int = 50,
    ) -> list[ExperimentRecord]:
        return await self.evolution.list_experiments(
            repo_path=repo_path,
            mission_id=mission_id,
            mode=mode,
            limit=limit,
        )

    async def update_experiment_verdict(
        self,
        experiment_id: str,
        verdict: ExperimentVerdict,
        *,
        lesson: str = "",
    ) -> ExperimentRecord | None:
        return await self.evolution.update_experiment_verdict(
            experiment_id,
            verdict,
            lesson=lesson,
        )

    async def get_efficiency_summary(
        self,
        *,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        return await self.evolution.get_efficiency_summary(repo_path=repo_path)


def create_app_store(
    settings: RuntimeSettings,
    *,
    demo: bool = False,
    root_dir: Path | None = None,
) -> AppStore:
    """Factory building SQLite (demo/local) or PostgreSQL (production) AppStore from Layer-1 config."""
    storage = settings.storage
    if not demo and storage.use_postgres:
        dsn = storage.normalized_database_url()
        assert dsn is not None
        return AppStore(
            PostgresSqlDriver(
                dsn,
                min_size=storage.pool_min_size,
                max_size=storage.pool_max_size,
            )
        )
    return AppStore(SqliteSqlDriver(settings.app_db_path(root=root_dir, demo=demo)))


__all__ = ["AppStore", "create_app_store"]
