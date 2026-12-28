"""Adapter registry mapping AdapterType to concrete WorkerAdapter implementations."""

from __future__ import annotations

from pathlib import Path

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.cli_agent import CliAgentAdapter
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.adapters.github_issue import GitHubIssueAdapter
from agentteamgraph.adapters.local_tool import LocalToolAdapter
from agentteamgraph.adapters.mcp_bridge import McpWorkerAdapter
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    PortfolioConfig,
    WorkOrder,
    WorkOrderStatus,
)


class AdapterRegistry:
    def __init__(self, settings: RuntimeSettings | None = None) -> None:
        self._adapters: dict[AdapterType, BaseWorkerAdapter] = {
            AdapterType.EXECPLAN_EXPORT: ExecPlanExportAdapter(),
            AdapterType.GITHUB_ISSUE: GitHubIssueAdapter(settings=settings),
            AdapterType.CLI_AGENT: CliAgentAdapter(),
            AdapterType.LOCAL_TOOL: LocalToolAdapter(),
            AdapterType.MCP_TOOL: McpWorkerAdapter(),
        }

    def get(self, adapter_type: AdapterType) -> BaseWorkerAdapter:
        return self._adapters[adapter_type]

    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        adapter = self.get(work_order.adapter_type)
        errors = adapter.validate(work_order, config)
        base_preview = adapter.preview(work_order, config)
        if errors:
            return f"{base_preview}\n  [Validation Warnings]: {'; '.join(errors)}"
        return base_preview

    async def dispatch(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        adapter = self.get(work_order.adapter_type)
        errors = adapter.validate(work_order, config)
        if errors:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=work_order.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=dry_run,
                summary="Validation failed before dispatch: " + "; ".join(errors),
            )
        return await adapter.execute(work_order, config, artifacts_dir, dry_run=dry_run)
