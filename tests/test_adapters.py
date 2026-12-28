"""Unit tests for Layer-2 Worker Adapters (ExecPlan, GitHub Issue, CLI Agent, Local Tool, MCP)."""

from pathlib import Path

import pytest

from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.core.config import load_portfolio_config
from agentteamgraph.core.schemas import AdapterType, WorkOrder, WorkOrderStatus


@pytest.mark.asyncio
async def test_execplan_export_adapter(tmp_path: Path) -> None:
    portfolio, _ = load_portfolio_config(demo=True)
    registry = AdapterRegistry()
    wo = WorkOrder(
        track_id="quant_lab",
        repo_name="demo-quant-workbench",
        title="Ship TASK-008 walk-forward tests",
        objective="Implement deterministic out-of-sample test cases.",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        acceptance_criteria=["pytest passes"],
    )
    res = await registry.dispatch(wo, portfolio, tmp_path, dry_run=False)
    assert res.status == WorkOrderStatus.EXECUTED
    assert res.artifact_path is not None
    content = Path(res.artifact_path).read_text(encoding="utf-8")
    assert "Ship TASK-008 walk-forward tests" in content
    assert "pytest passes" in content


@pytest.mark.asyncio
async def test_local_tool_allowlist_and_injection_protection(tmp_path: Path) -> None:
    portfolio, _ = load_portfolio_config(demo=True)
    registry = AdapterRegistry()

    # Unregistered tool must fail validation
    unknown_wo = WorkOrder(
        track_id="content_matrix",
        repo_name="demo-topic-radar",
        title="Run unknown binary",
        objective="Attempt unregistered tool",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "rm_rf_evil"},
    )
    res_bad = await registry.dispatch(unknown_wo, portfolio, tmp_path, dry_run=False)
    assert res_bad.status == WorkOrderStatus.FAILED

    # Shell metacharacter injection must fail validation
    inject_wo = WorkOrder(
        track_id="content_matrix",
        repo_name="demo-topic-radar",
        title="Run injected topic scan",
        objective="Attempt shell injection",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "topic_index_scan", "params": {"keywords": "tesla; whoami"}},
    )
    res_inj = await registry.dispatch(inject_wo, portfolio, tmp_path, dry_run=False)
    assert res_inj.status == WorkOrderStatus.FAILED
    assert "metacharacter" in res_inj.summary.lower()

    # Valid allow-listed dry-run succeeds
    ok_wo = WorkOrder(
        track_id="content_matrix",
        repo_name="demo-topic-radar",
        title="Run safe topic scan",
        objective="Query EV trends",
        adapter_type=AdapterType.LOCAL_TOOL,
        payload={"tool_id": "topic_index_scan", "params": {"keywords": "EV tech"}},
    )
    res_ok = await registry.dispatch(ok_wo, portfolio, tmp_path, dry_run=True)
    assert res_ok.status == WorkOrderStatus.EXECUTED
    assert res_ok.dry_run is True


@pytest.mark.asyncio
async def test_cli_agent_graceful_fallback_when_missing(tmp_path: Path) -> None:
    portfolio, _ = load_portfolio_config(demo=True)
    registry = AdapterRegistry()
    wo = WorkOrder(
        track_id="quant_lab",
        repo_name="demo-quant-workbench",
        title="Delegate spec milestone",
        objective="Run coding agent on TASK-008",
        adapter_type=AdapterType.CLI_AGENT,
        payload={"command": "nonexistent_coding_agent_binary_xyz"},
    )
    res = await registry.dispatch(wo, portfolio, tmp_path, dry_run=False)
    assert res.status == WorkOrderStatus.EXECUTED
    assert res.dry_run is True
    assert res.artifact_path is not None and Path(res.artifact_path).exists()
    assert "graceful fallback" in res.summary.lower()


@pytest.mark.asyncio
async def test_github_issue_adapter_demo_dry_run(tmp_path: Path) -> None:
    portfolio, _ = load_portfolio_config(demo=True)
    registry = AdapterRegistry()
    wo = WorkOrder(
        track_id="content_matrix",
        repo_name="demo-gear-guide",
        title="Replace sample gear rows with verified SKUs",
        objective="Publish 10 verified SKUs with affiliate tracking.",
        adapter_type=AdapterType.GITHUB_ISSUE,
        payload={"owner": "demo-builder"},
    )
    res = await registry.dispatch(wo, portfolio, tmp_path, dry_run=True)
    assert res.status == WorkOrderStatus.EXECUTED
    assert res.dry_run is True
    assert res.artifact_path is not None and Path(res.artifact_path).exists()
