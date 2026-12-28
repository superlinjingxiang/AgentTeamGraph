"""Optional MCP worker adapter leveraging langchain-mcp-adapters."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    McpServerConfig,
    PortfolioConfig,
    WorkOrder,
    WorkOrderStatus,
)


def is_mcp_installed() -> bool:
    return (
        importlib.util.find_spec("langchain_mcp_adapters") is not None
        and importlib.util.find_spec("mcp") is not None
    )


def _find_mcp_server(server_id: str, config: PortfolioConfig) -> McpServerConfig | None:
    for srv in config.adapters.mcp_servers:
        if srv.id == server_id:
            return srv
    return None


class McpWorkerAdapter(BaseWorkerAdapter):
    adapter_type = AdapterType.MCP_TOOL

    def validate(self, work_order: WorkOrder, config: PortfolioConfig) -> list[str]:
        errors = super().validate(work_order, config)
        server_id = str(work_order.payload.get("server_id", ""))
        if not _find_mcp_server(server_id, config):
            errors.append(f"MCP server `{server_id}` is not configured in portfolio.yaml.")
        if not work_order.payload.get("tool_name"):
            errors.append("Missing `tool_name` in MCP work order payload.")
        return errors

    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        server_id = str(work_order.payload.get("server_id", ""))
        tool_name = str(work_order.payload.get("tool_name", ""))
        installed = (
            "ready" if is_mcp_installed() else "install optional extra `agentteamgraph[mcp]`"
        )
        return f"[MCP Worker] Server `{server_id}` -> tool `{tool_name}` ({installed})."

    async def execute(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        errors = self.validate(work_order, config)
        if errors:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=dry_run,
                summary="MCP validation failed: " + "; ".join(errors),
            )

        if dry_run or not is_mcp_installed():
            reason = (
                "dry-run" if dry_run else "optional package `langchain-mcp-adapters` not installed"
            )
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=f"MCP invocation skipped ({reason}); install `uv sync --extra mcp` to enable live calls.",
                output_excerpt=str(work_order.payload)[:400],
            )

        # Live invocation via official langchain-mcp-adapters when installed
        from langchain_mcp_adapters.tools import load_mcp_tools
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        srv = _find_mcp_server(str(work_order.payload["server_id"]), config)
        assert srv is not None
        if srv.transport != "stdio" or not srv.command:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                summary="Only `stdio` MCP transport with an explicit command is supported in v0.1.",
            )

        params = StdioServerParameters(command=srv.command, args=srv.args, env=srv.env or None)
        tool_name = str(work_order.payload["tool_name"])
        tool_args: dict[str, Any] = dict(work_order.payload.get("arguments") or {})

        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await load_mcp_tools(session)
            target = next((t for t in tools if t.name == tool_name), None)
            if target is None:
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    summary=f"Tool `{tool_name}` not found on MCP server `{srv.id}`.",
                )
            output = await target.ainvoke(tool_args)
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=False,
                summary=f"Executed MCP tool `{srv.id}:{tool_name}`.",
                output_excerpt=str(output)[:600],
            )
