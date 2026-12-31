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
async def test_cli_agent_codex_stdin_sandbox_and_last_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentteamgraph.adapters import cli_agent as cli_mod
    from agentteamgraph.adapters.subprocess_base import BaseSubprocessAdapter, ProcessRunResult
    from agentteamgraph.core.schemas import RiskLevel

    assert cli_mod.map_risk_to_codex_sandbox(RiskLevel.READ_ONLY) == "read-only"
    assert cli_mod.map_risk_to_codex_sandbox(RiskLevel.WRITE_LOW) == "workspace-write"
    assert cli_mod.map_risk_to_codex_sandbox(RiskLevel.WRITE_HIGH) == "workspace-write"

    upgraded = cli_mod.normalize_cli_args_template("codex", ["exec", "{prompt_file}"])
    assert "--sandbox" in upgraded and "-o" in upgraded and upgraded[-1] == "-"
    assert cli_mod.normalize_cli_args_template("aider", ["--message-file", "{prompt_file}"]) == [
        "--message-file",
        "{prompt_file}",
    ]

    captured: dict[str, object] = {}

    async def fake_run_subprocess(
        executable: str,
        args: list[str],
        *,
        cwd: str | Path | None = None,
        timeout_seconds: int = 120,
        input_data: bytes | None = None,
        artifacts_dir: Path | None = None,
        log_subdir: str = "tool_logs",
        log_filename: str | None = None,
    ) -> ProcessRunResult:
        captured["executable"] = executable
        captured["args"] = list(args)
        captured["cwd"] = str(cwd)
        captured["input_data"] = input_data
        out_idx = args.index("-o") + 1
        Path(args[out_idx]).write_text("Clean Codex summary result", encoding="utf-8")
        return ProcessRunResult(returncode=0, stdout="verbose banner noise", stderr="")

    monkeypatch.setattr(cli_mod, "resolve_cli_binary", lambda _cmd: "C:/fake/codex.CMD")
    monkeypatch.setattr(BaseSubprocessAdapter, "_run_subprocess", staticmethod(fake_run_subprocess))

    repo_dir = tmp_path / "target_repo"
    repo_dir.mkdir()
    portfolio, _ = load_portfolio_config(demo=True)
    registry = AdapterRegistry()
    wo = WorkOrder(
        track_id="quant_lab",
        repo_name="target_repo",
        title="Audit target repo",
        objective="Inspect repository health safely.",
        adapter_type=AdapterType.CLI_AGENT,
        risk_level=RiskLevel.READ_ONLY,
        payload={"working_dir": str(repo_dir), "model": "gpt-5.4"},
    )
    res = await registry.dispatch(wo, portfolio, tmp_path, dry_run=False)
    assert res.status == WorkOrderStatus.EXECUTED
    assert res.dry_run is False
    assert res.output_excerpt == "Clean Codex summary result"
    args = captured["args"]
    assert isinstance(args, list)
    assert "--sandbox" in args and args[args.index("--sandbox") + 1] == "read-only"
    assert "--cd" in args and args[args.index("--cd") + 1] == str(repo_dir)
    assert "-m" in args and args[args.index("-m") + 1] == "gpt-5.4"
    assert args[-1] == "-"
    assert isinstance(captured["input_data"], bytes)
    assert b"Audit target repo" in captured["input_data"]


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
