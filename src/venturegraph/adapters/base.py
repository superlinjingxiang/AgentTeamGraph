"""Base protocol for pluggable WorkerAdapters with mandatory preview & validation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from venturegraph.core.schemas import AdapterType, DispatchResult, PortfolioConfig, WorkOrder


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
