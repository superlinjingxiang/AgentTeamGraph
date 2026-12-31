"""Tests for multi-transport remote MCP adapter, CliAgent timeout, and LocalTool param patterns."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentteamgraph.adapters.cli_agent import CliAgentAdapter
from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.local_tool import LocalToolAdapter
from agentteamgraph.adapters.mcp_bridge import BaseMcpTransport, McpWorkerAdapter
from agentteamgraph.config.integrations import (
    CliAgentIntegrationProfile,
    IntegrationRegistry,
    LocalToolIntegrationProfile,
    McpIntegrationProfile,
)
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.config.settings import RuntimeSettings
from agentteamgraph.core.schemas import AdapterType, RiskLevel, WorkOrder, WorkOrderStatus


class _FakeMcpSession:
    def __init__(self, tools: list[str], result_text: str, is_error: bool = False) -> None:
        self._tools = tools
        self._result_text = result_text
        self._is_error = is_error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> Any:
        return SimpleNamespace(
            tools=[SimpleNamespace(name=t, description=f"Tool {t}") for t in self._tools]
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.calls.append((name, dict(arguments or {})))
        return SimpleNamespace(
            isError=self._is_error,
            structuredContent=None,
            content=[SimpleNamespace(text=self._result_text)],
        )


class _FakeTransport(BaseMcpTransport):
    def __init__(self, transport_name: str, session: _FakeMcpSession) -> None:
        self.transport_name = transport_name
        self.session = session
        self.opened_profiles: list[McpIntegrationProfile] = []

    def validate_profile(self, profile: McpIntegrationProfile) -> list[str]:
        if self.transport_name in ("streamable_http", "sse") and not profile.url:
            return ["missing url"]
        return []

    @asynccontextmanager
    async def open_session(
        self,
        profile: McpIntegrationProfile,
        ctx: AdapterExecutionContext,
    ) -> AsyncIterator[Any]:
        # Verify headers resolve cleanly via SecretResolver
        ctx.secrets.resolve_headers(profile.headers, bearer_token_ref=profile.bearer_token_ref)
        self.opened_profiles.append(profile)
        yield self.session


@pytest.mark.asyncio
async def test_mcp_streamable_http_validation_redaction_and_live_call(tmp_path: Path) -> None:
    profile = McpIntegrationProfile(
        id="kb_remote",
        transport="streamable_http",
        url="https://kb.internal.example.com/wiki-mcp",
        bearer_token_ref="env:REMOTE_MCP_TOKEN",
        headers={"X-Client": "atg"},
        allowed_tools=["kb_search", "kb_read"],
    )
    registry = IntegrationRegistry([profile])
    secrets = SecretResolver(environ={"REMOTE_MCP_TOKEN": "tok_live_secret_987654"})
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=False,
        integrations=registry,
        secrets=secrets,
    )

    session = _FakeMcpSession(
        tools=["kb_search", "kb_read", "kb_admin"],
        result_text="Found result with leaked token tok_live_secret_987654",
    )
    fake_transport = _FakeTransport("streamable_http", session)
    adapter = McpWorkerAdapter(transports={"streamable_http": fake_transport})

    # 1. Disallowed tool rejected by allowed_tools allowlist
    blocked_wo = WorkOrder(
        track_id="kb",
        repo_name="game",
        title="Invoke admin tool",
        objective="Call disallowed tool",
        adapter_type=AdapterType.MCP_TOOL,
        integration_profile_id="kb_remote",
        payload={"tool_name": "kb_admin"},
    )
    res_blocked = await adapter.execute(blocked_wo, ctx)
    assert res_blocked.status == WorkOrderStatus.FAILED
    assert "allowed_tools" in res_blocked.summary

    # 2. Preview shows transport + auth=configured without leaking token
    ok_wo = WorkOrder(
        track_id="kb",
        repo_name="game",
        title="Search reconnect flow",
        objective="Lookup reconnect flow via remote MCP",
        adapter_type=AdapterType.MCP_TOOL,
        risk_level=RiskLevel.READ_ONLY,
        integration_profile_id="kb_remote",
        payload={"tool_name": "kb_search", "arguments": {"query": "reconnect"}},
    )
    preview = adapter.preview(ok_wo, ctx)
    assert "streamable_http" in preview
    assert "auth=configured" in preview
    assert "tok_live_secret_987654" not in preview

    # 3. Live execution succeeds & redacts any secret echoed back by remote server
    res_live = await adapter.execute(ok_wo, ctx)
    assert res_live.status == WorkOrderStatus.EXECUTED
    assert res_live.dry_run is False
    assert session.calls == [("kb_search", {"query": "reconnect"})]
    assert "tok_live_secret_987654" not in res_live.output_excerpt
    assert "***REDACTED***" in res_live.output_excerpt

    # 4. Tool discovery respects allowed_tools filter & health check reports healthy
    discovered = await adapter.list_remote_tools("kb_remote", ctx)
    assert [t["name"] for t in discovered] == ["kb_search", "kb_read"]
    hc = await adapter.health_check(ctx, profile_id="kb_remote")
    assert hc.healthy is True
    assert hc.details["tool_count"] == 2


@pytest.mark.asyncio
async def test_mcp_http_alias_and_sse_validation(tmp_path: Path) -> None:
    bad_http = McpIntegrationProfile(id="bad_http", transport="http", url=None)
    good_sse = McpIntegrationProfile(
        id="good_sse",
        transport="sse",
        url="https://legacy.example.com/sse",
    )
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=True,
        integrations=IntegrationRegistry([bad_http, good_sse]),
    )
    adapter = McpWorkerAdapter()

    wo_bad = WorkOrder(
        track_id="t",
        repo_name="r",
        title="Call bad http",
        objective="Test",
        adapter_type=AdapterType.MCP_TOOL,
        integration_profile_id="bad_http",
        payload={"tool_name": "ping"},
    )
    assert any("http(s):// url" in e or "url" in e.lower() for e in adapter.validate(wo_bad, ctx))

    wo_sse = WorkOrder(
        track_id="t",
        repo_name="r",
        title="Dry-run SSE",
        objective="Test",
        adapter_type=AdapterType.MCP_TOOL,
        integration_profile_id="good_sse",
        payload={"tool_name": "ping", "arguments": {"token": "secret123"}},
    )
    res_sse = await adapter.execute(wo_sse, ctx)
    assert res_sse.status == WorkOrderStatus.EXECUTED
    assert res_sse.dry_run is True
    assert "secret123" not in res_sse.output_excerpt


@pytest.mark.asyncio
async def test_cli_agent_configurable_timeout_and_local_tool_param_patterns(tmp_path: Path) -> None:
    cli_prof = CliAgentIntegrationProfile(id="long_codex", command="codex", timeout_seconds=900)
    tool_prof = LocalToolIntegrationProfile(
        id="env_check",
        command="python",
        args_template=["-c", "print('{env}')"],
        param_patterns={"env": r"^(dev|qa|perf)$"},
    )
    settings = RuntimeSettings(atg_max_cli_timeout_seconds=1200)
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=True,
        integrations=IntegrationRegistry([cli_prof, tool_prof]),
        settings=settings,
    )

    cli_adapter = CliAgentAdapter()
    cli_wo = WorkOrder(
        track_id="t",
        repo_name="r",
        title="Long refactor",
        objective="Refactor subsystem",
        adapter_type=AdapterType.CLI_AGENT,
        integration_profile_id="long_codex",
        payload={"timeout_seconds": 5000},  # clamped to max_cli_timeout_seconds=1200
    )
    assert "Timeout: 1200s" in cli_adapter.preview(cli_wo, ctx)

    local_adapter = LocalToolAdapter()
    # Missing required template param
    missing_wo = WorkOrder(
        track_id="t",
        repo_name="r",
        title="Missing param",
        objective="Run tool",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "env_check", "params": {}},
    )
    assert any("Missing required template" in e for e in local_adapter.validate(missing_wo, ctx))

    # Fails allowlist regex
    bad_regex_wo = WorkOrder(
        track_id="t",
        repo_name="r",
        title="Prod blocked",
        objective="Run tool",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "env_check", "params": {"env": "prod"}},
    )
    assert any("regex" in e.lower() for e in local_adapter.validate(bad_regex_wo, ctx))

    # Valid param passes dry-run
    ok_wo = WorkOrder(
        track_id="t",
        repo_name="r",
        title="QA check",
        objective="Run tool",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "env_check", "params": {"env": "qa"}},
    )
    res_ok = await local_adapter.execute(ok_wo, ctx)
    assert res_ok.status == WorkOrderStatus.EXECUTED
