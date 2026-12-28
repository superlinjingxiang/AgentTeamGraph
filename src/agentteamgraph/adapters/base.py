"""Base protocol for pluggable WorkerAdapters with mandatory preview & validation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    MissionSpec,
    PortfolioConfig,
    WorkOrder,
)

_WORKSPACE_PATH_FIELDS: tuple[str, ...] = ("target_path", "working_dir", "output_path")


class BaseWorkerAdapter(ABC):
    adapter_type: AdapterType

    def validate(self, work_order: WorkOrder, config: PortfolioConfig) -> list[str]:
        """Return a list of validation errors; empty list means valid."""
        errors: list[str] = []
        if not work_order.title.strip():
            errors.append("WorkOrder title cannot be empty.")
        if not work_order.objective.strip():
            errors.append("WorkOrder objective cannot be empty.")
        return errors

    def validate_workspace_paths(
        self,
        work_order: WorkOrder,
        mission: MissionSpec | None = None,
        policy: PolicyEngine | None = None,
    ) -> list[str]:
        """Validate optional path fields in `work_order.payload` against `mission.workspaces`."""
        if mission is None:
            return []

        payload = work_order.payload or {}
        active_policy = policy or PolicyEngine()
        raw_ws_id = (
            work_order.workspace_id.strip() or str(payload.get("workspace_id") or "").strip()
        )
        workspace_ids = [raw_ws_id] if raw_ws_id else None

        errors: list[str] = []
        for field_name in _WORKSPACE_PATH_FIELDS:
            raw_value = payload.get(field_name)
            if raw_value is None:
                continue
            if isinstance(raw_value, str) and not raw_value.strip():
                continue
            if not isinstance(raw_value, (str, Path)):
                errors.append(
                    f"Payload field `{field_name}` must be a path string, got {type(raw_value).__name__}."
                )
                continue
            try:
                active_policy.validate_path_in_workspaces(
                    raw_value,
                    mission.workspaces,
                    workspace_ids=workspace_ids,
                )
            except PolicyViolation as exc:
                errors.append(f"Payload field `{field_name}` failed workspace policy: {exc}")
        return errors

    @abstractmethod
    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        """Return a human-readable side-effect preview displayed during HITL approval."""

    @abstractmethod
    async def execute(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        """Execute (or dry-run) the approved work order and return structured DispatchResult."""
