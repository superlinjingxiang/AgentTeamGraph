"""Adapter registry mapping AdapterType to concrete WorkerAdapter implementations."""

from __future__ import annotations

from pathlib import Path

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.cli_agent import CliAgentAdapter
from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.adapters.feishu import FeishuAdapter
from agentteamgraph.adapters.github_issue import GitHubAdapter
from agentteamgraph.adapters.gitlab import GitLabAdapter
from agentteamgraph.adapters.jenkins import JenkinsAdapter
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
    """Extensible registry resolving `AdapterType` to concrete `BaseWorkerAdapter` instances."""

    def __init__(self, settings: RuntimeSettings | None = None) -> None:
        self.settings = settings or RuntimeSettings()
        self._adapters: dict[AdapterType, BaseWorkerAdapter] = {
            AdapterType.EXECPLAN_EXPORT: ExecPlanExportAdapter(),
            AdapterType.GITHUB_ISSUE: GitHubAdapter(settings=self.settings),
            AdapterType.CLI_AGENT: CliAgentAdapter(),
            AdapterType.LOCAL_TOOL: LocalToolAdapter(),
            AdapterType.MCP_TOOL: McpWorkerAdapter(),
            AdapterType.FEISHU: FeishuAdapter(),
            AdapterType.GITLAB: GitLabAdapter(),
            AdapterType.JENKINS: JenkinsAdapter(),
        }

    def register(self, adapter: BaseWorkerAdapter) -> None:
        """Register or override an adapter implementation dynamically."""
        self._adapters[adapter.adapter_type] = adapter

    def list_adapter_types(self) -> list[AdapterType]:
        return list(self._adapters.keys())

    def get(self, adapter_type: AdapterType) -> BaseWorkerAdapter:
        if adapter_type not in self._adapters:
            raise KeyError(f"Adapter `{adapter_type.value}` is not registered.")
        return self._adapters[adapter_type]

    def preview(
        self,
        work_order: WorkOrder,
        config: AdapterExecutionContext | PortfolioConfig | None = None,
        *,
        ctx: AdapterExecutionContext | None = None,
    ) -> str:
        target = ctx if ctx is not None else config
        if target is None:
            raise ValueError("AdapterRegistry.preview requires either `ctx` or `config`.")
        adapter = self.get(work_order.adapter_type)
        errors = adapter.validate(work_order, target)
        base_preview = adapter.preview(work_order, target)
        if errors:
            return f"{base_preview}\n  [Validation Warnings]: {'; '.join(errors)}"
        return base_preview

    async def dispatch(
        self,
        work_order: WorkOrder,
        config: AdapterExecutionContext | PortfolioConfig | None = None,
        artifacts_dir: Path | None = None,
        dry_run: bool | None = None,
        *,
        ctx: AdapterExecutionContext | None = None,
    ) -> DispatchResult:
        adapter = self.get(work_order.adapter_type)
        target = ctx if ctx is not None else config
        if target is None:
            raise ValueError("AdapterRegistry.dispatch requires either `ctx` or `config`.")
        if isinstance(target, AdapterExecutionContext):
            resolved_ctx = target
            if artifacts_dir is not None or dry_run is not None:
                resolved_ctx = target.model_copy(
                    update={
                        **({"artifacts_dir": artifacts_dir} if artifacts_dir is not None else {}),
                        **({"dry_run": dry_run} if dry_run is not None else {}),
                    }
                )
        else:
            resolved_ctx = AdapterExecutionContext.from_legacy(
                target,
                artifacts_dir=artifacts_dir or self.settings.artifacts_dir(),
                dry_run=bool(dry_run),
                settings=self.settings,
            )

        errors = adapter.validate(work_order, resolved_ctx)
        if errors:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=work_order.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=resolved_ctx.dry_run,
                summary="Validation failed before dispatch: " + "; ".join(errors),
            )
        return await adapter.execute(work_order, resolved_ctx)


__all__ = ["AdapterRegistry"]
