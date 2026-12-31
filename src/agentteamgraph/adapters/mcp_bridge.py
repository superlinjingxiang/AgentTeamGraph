"""Protocol-bridge MCP adapter supporting stdio, Streamable HTTP, and SSE natively via `mcp` SDK."""

from __future__ import annotations

import importlib.util
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from agentteamgraph.adapters.base import BaseProtocolBridgeAdapter, _format_exception_chain
from agentteamgraph.adapters.context import AdapterExecutionContext, HealthCheckResult
from agentteamgraph.config.integrations import McpIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    WorkOrder,
    WorkOrderStatus,
)


def is_mcp_installed() -> bool:
    """Return True if the core official `mcp` client SDK is importable."""
    return importlib.util.find_spec("mcp") is not None


class BaseMcpTransport(ABC):
    """Strategy interface opening an initialized MCP ClientSession over a concrete transport."""

    transport_name: str

    @abstractmethod
    def validate_profile(self, profile: McpIntegrationProfile) -> list[str]:
        """Validate transport-specific fields on `McpIntegrationProfile`."""

    @abstractmethod
    @asynccontextmanager
    def open_session(
        self,
        profile: McpIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> AsyncIterator[Any]:
        """Yield an initialized `mcp.ClientSession`."""


class StdioMcpTransport(BaseMcpTransport):
    """Local subprocess MCP transport over stdin/stdout."""

    transport_name = "stdio"

    def validate_profile(self, profile: McpIntegrationProfile) -> list[str]:
        if not profile.command or not profile.command.strip():
            return [f"MCP stdio profile `{profile.id}` requires a non-empty `command`."]
        return []

    @asynccontextmanager
    async def open_session(
        self,
        profile: McpIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> AsyncIterator[Any]:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        assert profile.command is not None
        expanded_env = {k: ctx.secrets.expand_template(v) for k, v in profile.env.items()}
        params = StdioServerParameters(
            command=profile.command,
            args=list(profile.args),
            env=expanded_env or None,
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            yield session


class StreamableHttpMcpTransport(BaseMcpTransport):
    """Remote MCP transport over Streamable HTTP with custom headers & Bearer auth."""

    transport_name = "streamable_http"

    def validate_profile(self, profile: McpIntegrationProfile) -> list[str]:
        if not profile.url or not profile.url.strip().startswith(("http://", "https://")):
            return [
                f"MCP Streamable HTTP profile `{profile.id}` requires a valid `http(s)://` url."
            ]
        return []

    @asynccontextmanager
    async def open_session(
        self,
        profile: McpIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> AsyncIterator[Any]:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        assert profile.url is not None
        headers = ctx.secrets.resolve_headers(
            profile.headers,
            bearer_token_ref=profile.bearer_token_ref,
            required=False,
        )
        timeout = httpx.Timeout(
            connect=float(profile.timeout_seconds),
            read=float(profile.sse_read_timeout_seconds),
            write=float(profile.timeout_seconds),
            pool=float(profile.timeout_seconds),
        )
        async with (
            httpx.AsyncClient(
                headers=headers or None,
                timeout=timeout,
                verify=profile.verify_ssl,
                follow_redirects=True,
            ) as http_client,
            streamable_http_client(profile.url, http_client=http_client) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session


class SseMcpTransport(BaseMcpTransport):
    """Legacy SSE remote MCP transport with custom headers & Bearer auth."""

    transport_name = "sse"

    def validate_profile(self, profile: McpIntegrationProfile) -> list[str]:
        if not profile.url or not profile.url.strip().startswith(("http://", "https://")):
            return [f"MCP SSE profile `{profile.id}` requires a valid `http(s)://` url."]
        return []

    @asynccontextmanager
    async def open_session(
        self,
        profile: McpIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> AsyncIterator[Any]:
        from mcp import ClientSession
        from mcp.client.sse import sse_client

        assert profile.url is not None
        headers = ctx.secrets.resolve_headers(
            profile.headers,
            bearer_token_ref=profile.bearer_token_ref,
            required=False,
        )
        async with (
            sse_client(
                profile.url,
                headers=headers or None,
                timeout=float(profile.timeout_seconds),
                sse_read_timeout=float(profile.sse_read_timeout_seconds),
            ) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session


def _extract_mcp_result_text(call_result: Any) -> tuple[str, bool]:
    """Normalize `mcp.types.CallToolResult` into `(text, is_error)`."""
    is_error = bool(getattr(call_result, "isError", False))
    structured = getattr(call_result, "structuredContent", None)
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False), is_error

    content = getattr(call_result, "content", None)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if isinstance(text, str):
                parts.append(text)
            elif hasattr(item, "model_dump"):
                parts.append(json.dumps(item.model_dump(mode="json"), ensure_ascii=False))
            else:
                parts.append(str(item))
        if parts:
            return "\n".join(parts), is_error
    return str(call_result), is_error


class McpWorkerAdapter(BaseProtocolBridgeAdapter):
    """Unified MCP Worker Adapter supporting stdio, Streamable HTTP, and SSE transports."""

    adapter_type = AdapterType.MCP_TOOL

    def __init__(self, transports: dict[str, BaseMcpTransport] | None = None) -> None:
        self._transports: dict[str, BaseMcpTransport] = transports or {
            "stdio": StdioMcpTransport(),
            "streamable_http": StreamableHttpMcpTransport(),
            "sse": SseMcpTransport(),
        }

    def _resolve_profile(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> McpIntegrationProfile | None:
        server_id = (
            (work_order.integration_profile_id or "").strip()
            or str(work_order.payload.get("server_id") or "").strip()
            or str(work_order.payload.get("profile_id") or "").strip()
        )
        if not server_id:
            return None
        return ctx.integrations.get_typed(server_id, McpIntegrationProfile)

    def _get_transport(self, profile: McpIntegrationProfile) -> BaseMcpTransport | None:
        return self._transports.get(profile.normalized_transport)

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        errors: list[str] = []
        profile = self._resolve_profile(work_order, ctx)
        server_id = (
            work_order.integration_profile_id
            or str(work_order.payload.get("server_id") or "")
            or str(work_order.payload.get("profile_id") or "")
        )
        if profile is None:
            errors.append(
                f"MCP server `{server_id}` is not configured in integrations or portfolio.yaml."
            )
            return errors
        if not profile.enabled:
            errors.append(f"MCP server profile `{profile.id}` is disabled.")

        transport = self._get_transport(profile)
        if transport is None:
            errors.append(f"Unsupported MCP transport `{profile.transport}` on `{profile.id}`.")
        else:
            errors.extend(transport.validate_profile(profile))

        tool_name = str(work_order.payload.get("tool_name") or "").strip()
        if not tool_name:
            errors.append("Missing `tool_name` in MCP work order payload.")
        elif profile.allowed_tools and tool_name not in profile.allowed_tools:
            errors.append(
                f"MCP tool `{tool_name}` is not in allowed_tools for server `{profile.id}` "
                f"({profile.allowed_tools})."
            )
        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        server_id = (
            profile.id
            if profile is not None
            else str(work_order.integration_profile_id or work_order.payload.get("server_id") or "")
        )
        tool_name = str(work_order.payload.get("tool_name") or "")
        sdk_status = "ready" if is_mcp_installed() else "install `mcp` package"
        if profile is None:
            return f"[MCP Worker] Server `{server_id}` -> tool `{tool_name}` (unconfigured)."
        endpoint = profile.url or profile.command or ""
        auth_note = (
            "auth=configured" if (profile.bearer_token_ref or profile.headers) else "auth=none"
        )
        return (
            f"[MCP Worker:{profile.normalized_transport}] Server `{server_id}` ({endpoint}, {auth_note}) "
            f"-> tool `{tool_name}` ({sdk_status})."
        )

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        safe_payload = ctx.secrets.redact_mapping(work_order.payload)
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"MCP invocation skipped (dry-run): {self._build_preview(work_order, ctx)}",
            output_excerpt=json.dumps(safe_payload, ensure_ascii=False)[:400],
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        if not is_mcp_installed():
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary="Official `mcp` SDK is not installed; cannot execute live MCP call.",
            )

        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        transport = self._get_transport(profile)
        assert transport is not None

        tool_name = str(work_order.payload["tool_name"]).strip()
        tool_args: dict[str, Any] = dict(work_order.payload.get("arguments") or {})

        async with transport.open_session(profile, ctx) as session:
            # Verify tool exists on remote server before calling when list_tools is supported
            listed = await session.list_tools()
            remote_tools = getattr(listed, "tools", listed) or []
            available_names = {getattr(t, "name", "") for t in remote_tools}
            if available_names and tool_name not in available_names:
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    dry_run=False,
                    summary=f"Tool `{tool_name}` not found on MCP server `{profile.id}`.",
                )

            call_result = await session.call_tool(tool_name, arguments=tool_args)

        output_text, is_error = _extract_mcp_result_text(call_result)
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.FAILED if is_error else WorkOrderStatus.EXECUTED,
            dry_run=False,
            summary=(
                f"MCP tool `{profile.id}:{tool_name}` returned an error."
                if is_error
                else f"Executed MCP tool `{profile.id}:{tool_name}` via {profile.normalized_transport}."
            ),
            output_excerpt=output_text[:800],
        )

    async def list_remote_tools(
        self,
        profile_id: str,
        ctx: AdapterExecutionContext,
    ) -> list[dict[str, Any]]:
        profile = ctx.integrations.get_typed(profile_id, McpIntegrationProfile)
        if profile is None:
            raise ValueError(f"MCP profile `{profile_id}` is not registered.")
        transport = self._get_transport(profile)
        if transport is None:
            raise ValueError(f"Unsupported MCP transport `{profile.transport}`.")
        async with transport.open_session(profile, ctx) as session:
            listed = await session.list_tools()
            remote_tools = getattr(listed, "tools", listed) or []
            result: list[dict[str, Any]] = []
            for tool in remote_tools:
                name = str(getattr(tool, "name", ""))
                if profile.allowed_tools and name not in profile.allowed_tools:
                    continue
                result.append(
                    {
                        "name": name,
                        "description": str(getattr(tool, "description", "") or ""),
                    }
                )
            return result

    async def health_check(
        self,
        ctx: AdapterExecutionContext,
        *,
        profile_id: str | None = None,
    ) -> HealthCheckResult:
        if not profile_id:
            return HealthCheckResult(
                healthy=is_mcp_installed(),
                adapter_type=self.adapter_type,
                summary="MCP SDK available" if is_mcp_installed() else "MCP SDK missing",
            )
        try:
            tools = await self.list_remote_tools(profile_id, ctx)
            return HealthCheckResult(
                healthy=True,
                adapter_type=self.adapter_type,
                profile_id=profile_id,
                summary=f"Connected to MCP `{profile_id}` ({len(tools)} accessible tool(s)).",
                details={"tool_count": len(tools)},
            )
        except Exception as exc:  # noqa: BLE001
            return HealthCheckResult(
                healthy=False,
                adapter_type=self.adapter_type,
                profile_id=profile_id,
                summary=ctx.secrets.redact_text(
                    f"MCP `{profile_id}` probe failed: {_format_exception_chain(exc)}"
                ),
            )


__all__ = [
    "BaseMcpTransport",
    "McpWorkerAdapter",
    "SseMcpTransport",
    "StdioMcpTransport",
    "StreamableHttpMcpTransport",
    "is_mcp_installed",
]
