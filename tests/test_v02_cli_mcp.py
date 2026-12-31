"""Tests for v0.2 CLI (`atg mission`, `atg agent`), 9 `atg_*` MCP tools, REST API, and adapter workspace policy."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.cli.main import app as cli_app
from agentteamgraph.core.config import RuntimeSettings, load_portfolio_config
from agentteamgraph.core.policy import PolicyEngine
from agentteamgraph.core.schemas import (
    AdapterType,
    MissionSpec,
    WorkOrder,
    WorkspaceAccessMode,
    WorkspaceMount,
)
from agentteamgraph.mcp_server.server import create_mcp_server
from agentteamgraph.server.app import create_app

LEGACY_MCP_TOOLS: set[str] = {
    "atg_portfolio_overview",
    "atg_portfolio_scan",
    "atg_portfolio_run_ceo_graph",
    "atg_portfolio_resume_approval",
    "atg_portfolio_save_plan",
    "atg_portfolio_dispatch_work_order",
    "atg_portfolio_log_revenue",
    "atg_portfolio_list_packs",
}

V02_MCP_TOOLS: set[str] = {
    "atg_init_mission",
    "atg_spawn_agent",
    "atg_list_agents",
    "atg_update_agent",
    "atg_terminate_agent",
    "atg_assign_task",
    "atg_run_mission",
    "atg_resume_approval",
    "atg_get_mission_report",
    "atg_list_integrations",
    "atg_check_integration",
    "atg_dispatch_work_order",
}


def _create_sample_workspace(base: Path, name: str = "demo_project") -> Path:
    ws = base / name
    (ws / "src").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "README.md").write_text(
        "# Demo Project\n\nService architecture overview.\n", encoding="utf-8"
    )
    (ws / "TASKS.md").write_text(
        "- [x] TASK-001 Bootstrap repo\n- [ ] TASK-002 Harden release checks\n",
        encoding="utf-8",
    )
    (ws / "src" / "service.py").write_text(
        "def health() -> str:\n    return 'ok'\n", encoding="utf-8"
    )
    (ws / "tests" / "test_service.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    return ws


def _prepare_demo_root(tmp_path: Path) -> RuntimeSettings:
    examples_dir = tmp_path / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    repo_example = Path(__file__).resolve().parents[1] / "examples" / "solo_founder_portfolio.yaml"
    (examples_dir / "solo_founder_portfolio.yaml").write_text(
        repo_example.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
    )


async def _call_tool_json(server: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    raw = await server.call_tool(name, arguments)
    content_list = raw[0] if isinstance(raw, tuple) else raw
    text = content_list[0].text
    return dict(json.loads(text))


# ---------------------------------------------------------------------------
# 1. Adapter Workspace Path Policy Integration
# ---------------------------------------------------------------------------


def test_adapter_validate_workspace_paths(tmp_path: Path) -> None:
    ws_a = _create_sample_workspace(tmp_path, "repo_a")
    ws_b = _create_sample_workspace(tmp_path, "repo_b")
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True, exist_ok=True)

    mount_a = WorkspaceMount(
        id="ws_a",
        name="repo_a",
        root_path=str(ws_a),
        access_mode=WorkspaceAccessMode.READ_ONLY,
    )
    mount_b = WorkspaceMount(
        id="ws_b",
        name="repo_b",
        root_path=str(ws_b),
        access_mode=WorkspaceAccessMode.READ_ONLY,
    )
    mission = MissionSpec(
        title="Path Validation Mission",
        raw_prompt="Validate adapter payload paths",
        objective="Ensure fail-closed workspace path enforcement",
        workspaces=[mount_a, mount_b],
    )
    adapter = ExecPlanExportAdapter()
    policy = PolicyEngine()
    portfolio, _ = load_portfolio_config(demo=True)

    # Backward-compatible no-mission call returns empty error list
    base_wo = WorkOrder(
        track_id="delivery",
        repo_name="repo_a",
        title="Inspect service",
        objective="Verify service module",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        payload={"target_path": str(outside_dir / "secret.txt")},
    )
    assert adapter.validate(base_wo, portfolio) == []
    assert adapter.validate_workspace_paths(base_wo, mission=None) == []

    # Valid paths inside mounted workspaces pass
    valid_wo = WorkOrder(
        track_id="delivery",
        repo_name="repo_a",
        title="Valid paths",
        objective="Inspect files inside ws_a",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        workspace_id="ws_a",
        payload={
            "target_path": str(ws_a / "src" / "service.py"),
            "working_dir": str(ws_a),
            "output_path": str(ws_a / "README.md"),
        },
    )
    assert adapter.validate_workspace_paths(valid_wo, mission=mission, policy=policy) == []

    # Escape, traversal, and denied-glob payloads are all rejected
    bad_wo = WorkOrder(
        track_id="delivery",
        repo_name="repo_a",
        title="Unsafe paths",
        objective="Attempt escape and secret access",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        workspace_id="ws_a",
        payload={
            "target_path": "../outside/secret.txt",
            "working_dir": str(outside_dir),
            "output_path": str(ws_a / ".env.local"),
        },
    )
    errors = adapter.validate_workspace_paths(bad_wo, mission=mission, policy=policy)
    assert len(errors) == 3
    assert any("target_path" in err for err in errors)
    assert any("working_dir" in err for err in errors)
    assert any("output_path" in err for err in errors)

    # Cross-workspace path rejected when work_order.workspace_id scopes to ws_a
    cross_ws_wo = WorkOrder(
        track_id="delivery",
        repo_name="repo_a",
        title="Cross workspace target",
        objective="Point at ws_b while scoped to ws_a",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        workspace_id="ws_a",
        payload={"target_path": str(ws_b / "README.md")},
    )
    cross_errors = adapter.validate_workspace_paths(cross_ws_wo, mission=mission, policy=policy)
    assert len(cross_errors) == 1
    assert "target_path" in cross_errors[0]


# ---------------------------------------------------------------------------
# 2. MCP Server: All 9 v0.2 `atg_*` Tools + All 8 Solo-Founder `atg_portfolio_*` Tools
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_registers_all_v02_and_legacy_tools(tmp_path: Path) -> None:
    settings = _prepare_demo_root(tmp_path)
    server = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)
    registered = {tool.name for tool in await server.list_tools()}

    assert LEGACY_MCP_TOOLS.issubset(registered)
    assert V02_MCP_TOOLS.issubset(registered)


@pytest.mark.asyncio
async def test_mcp_v02_end_to_end_control_plane_workflow(tmp_path: Path) -> None:
    settings = _prepare_demo_root(tmp_path)
    ws_one = _create_sample_workspace(tmp_path, "service_alpha")
    ws_two = _create_sample_workspace(tmp_path, "service_beta")
    server = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)

    # 1. atg_init_mission with newline/comma-separated workspace_paths_json
    init_res = await _call_tool_json(
        server,
        "atg_init_mission",
        {
            "prompt": "Audit architecture, tests, and release readiness across services.",
            "workspace_paths_json": f"{ws_one}\n{ws_two}",
            "executive_role": "VP of Engineering",
            "preset": "software_delivery",
            "max_rounds": 2,
        },
    )
    assert "error" not in init_res
    mission_id = init_res["mission"]["mission_id"]
    root_agent_id = init_res["root_agent"]["agent_id"]
    ws_ids = [ws["id"] for ws in init_res["mission"]["workspaces"]]
    assert len(ws_ids) == 2

    # Also verify JSON-list workspace_paths_json parsing
    init_json_res = await _call_tool_json(
        server,
        "atg_init_mission",
        {
            "prompt": "Single workspace JSON list check.",
            "workspace_paths_json": json.dumps([str(ws_one)]),
            "max_rounds": 1,
        },
    )
    assert "error" not in init_json_res
    assert len(init_json_res["mission"]["workspaces"]) == 1

    # 2. atg_list_agents returns root + preset agents and org tree
    listed = await _call_tool_json(server, "atg_list_agents", {"mission_id": mission_id})
    assert listed["count"] >= 1
    assert any(a["agent_id"] == root_agent_id for a in listed["agents"])
    assert isinstance(listed["tree"], list)

    # 3. atg_spawn_agent: read-only activates immediately; write_low awaits HITL; write_high rejected
    ro_spawn = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_agent_id,
            "name": "Security Auditor",
            "role": "AppSec Specialist",
            "system_prompt": "Inspect service code for security gaps.",
            "workspace_ids_json": json.dumps([ws_ids[0]]),
            "allowed_paths_json": json.dumps([str(ws_one / "src")]),
            "allowed_adapters_json": json.dumps(["execplan_export"]),
            "risk_ceiling": "read_only",
        },
    )
    assert ro_spawn["requires_hitl"] is False
    assert ro_spawn["status"] == "idle"
    ro_agent_id = ro_spawn["agent"]["agent_id"]

    write_spawn = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_agent_id,
            "name": "Release Patcher",
            "role": "Release Engineer",
            "system_prompt": "Prepare release patch work orders.",
            "workspace_ids_json": json.dumps([ws_ids[0]]),
            "risk_ceiling": "write_low",
        },
    )
    assert write_spawn["requires_hitl"] is True
    assert write_spawn["status"] == "proposed"

    escalated = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_agent_id,
            "name": "Overprivileged Agent",
            "role": "Admin",
            "system_prompt": "Try escalating beyond parent risk ceiling.",
            "workspace_ids_json": json.dumps([ws_ids[0]]),
            "risk_ceiling": "write_high",
        },
    )
    assert escalated.get("error_type") == "policy_violation"

    # 4. atg_update_agent modifies prompt and timeout safely
    updated = await _call_tool_json(
        server,
        "atg_update_agent",
        {
            "agent_id": ro_agent_id,
            "system_prompt": "Inspect service code and verify test coverage.",
            "timeout_seconds": 120,
        },
    )
    assert updated["status"] == "updated"
    assert updated["agent"]["timeout_seconds"] == 120

    # 5. atg_assign_task dispatches assignment and returns structured feedback
    assigned = await _call_tool_json(
        server,
        "atg_assign_task",
        {
            "agent_id": ro_agent_id,
            "title": "Audit src/service.py",
            "instruction": "Check health endpoint and report findings.",
            "acceptance_criteria_json": json.dumps(["Inspect service.py", "Cite evidence paths"]),
            "dry_run": True,
        },
    )
    assert "error" not in assigned
    feedback = assigned.get("feedback", assigned)
    assert feedback["agent_id"] == ro_agent_id
    assert feedback["status"] in ("completed", "blocked", "failed")

    # 6. atg_terminate_agent cascades termination to descendants while agents are active
    grandchild = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": ro_agent_id,
            "name": "Static Scanner",
            "role": "SAST Helper",
            "system_prompt": "Check static rules.",
            "workspace_ids_json": json.dumps([ws_ids[0]]),
            "allowed_paths_json": json.dumps([str(ws_one / "src")]),
            "risk_ceiling": "read_only",
        },
    )
    assert grandchild["requires_hitl"] is False
    grandchild_id = grandchild["agent"]["agent_id"]

    term_res = await _call_tool_json(
        server,
        "atg_terminate_agent",
        {
            "agent_id": ro_agent_id,
            "reason": "audit complete",
            "cascade": True,
        },
    )
    assert term_res["status"] == "terminated"
    assert term_res["terminated_count"] == 2
    assert set(term_res["terminated_agent_ids"]) == {ro_agent_id, grandchild_id}

    # 7. atg_run_mission pauses at HITL for proposed write-capable agent, then atg_resume_approval completes it
    run_res = await _call_tool_json(
        server,
        "atg_run_mission",
        {
            "mission_id": mission_id,
            "instruction": "Complete full audit and synthesize report.",
            "dry_run": True,
        },
    )
    assert run_res["status"] == "interrupted"

    resumed = await _call_tool_json(
        server,
        "atg_resume_approval",
        {
            "thread_id": run_res["thread_id"],
            "action": "approve_all",
        },
    )
    assert resumed["status"] in ("completed", "interrupted")

    # Exercise atg_resume_approval validation on invalid action / nonexistent thread
    bad_action = await _call_tool_json(
        server,
        "atg_resume_approval",
        {
            "thread_id": "thread_nonexistent",
            "action": "invalid_mode",
        },
    )
    assert "error" in bad_action

    # 8. atg_get_mission_report returns structured summary, rounds, agent tree, and feedbacks
    report = await _call_tool_json(
        server,
        "atg_get_mission_report",
        {"mission_id": mission_id, "include_agent_feedbacks": True},
    )
    assert report["mission"]["mission_id"] == mission_id
    assert report["agent_count"] >= 2
    assert isinstance(report["agent_tree"], list)
    assert len(report["assignments"]) >= 1

    report_no_fb = await _call_tool_json(
        server,
        "atg_get_mission_report",
        {"mission_id": mission_id, "include_agent_feedbacks": False},
    )
    assert report_no_fb["assignments"] == []


@pytest.mark.asyncio
async def test_mcp_integration_tools_use_dotenv_and_enforce_policy(tmp_path: Path) -> None:
    local_dir = tmp_path / ".local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / ".env").write_text(
        "SMOKE_CHAT_FEISHU_URL=https://open.feishu.cn/open-apis/bot/v2/hook/mock-dotenv\n",
        encoding="utf-8",
    )
    (local_dir / "integrations.yaml").write_text(
        """
version: "1"
profiles:
  - id: chat_feishu
    kind: feishu
    mode: webhook
    webhook_url_ref: env:SMOKE_CHAT_FEISHU_URL
  - id: chat_feishu_missing
    kind: feishu
    mode: webhook
    webhook_url_ref: env:MISSING_FEISHU_URL_999
""",
        encoding="utf-8",
    )
    settings = _prepare_demo_root(tmp_path)
    # demo=False so runtime loads .env and .local/integrations.yaml
    server = create_mcp_server(root_dir=tmp_path, demo=False, settings=settings)

    listed = await _call_tool_json(server, "atg_list_integrations", {"kind": "feishu"})
    assert listed["count"] == 2
    assert {p["id"] for p in listed["profiles"]} == {"chat_feishu", "chat_feishu_missing"}
    assert all("webhook_url_ref" not in p for p in listed["profiles"])

    hc_ok = await _call_tool_json(server, "atg_check_integration", {"profile_id": "chat_feishu"})
    assert hc_ok["healthy"] is True
    assert "webhook_url_ref" in hc_ok["details"]["resolved_ref_fields"]

    hc_missing = await _call_tool_json(
        server, "atg_check_integration", {"profile_id": "chat_feishu_missing"}
    )
    assert hc_missing["healthy"] is False
    assert "webhook_url_ref" in hc_missing["details"]["missing_ref_fields"]

    # Dry-run dispatch through generic MCP tool succeeds safely
    dispatched = await _call_tool_json(
        server,
        "atg_dispatch_work_order",
        {
            "adapter_type": "feishu",
            "integration_profile_id": "chat_feishu",
            "title": "Smoke card",
            "objective": "Verify MCP integration dispatch",
            "risk_level": "write_low",
            "payload_json": json.dumps({"action": "send_message", "message": "hello"}),
            "dry_run": True,
        },
    )
    assert dispatched["result"]["status"] == "executed"
    assert dispatched["result"]["dry_run"] is True
    assert "mock-dotenv" not in dispatched["preview"]


# ---------------------------------------------------------------------------
# 3. Typer CLI (`atg mission` & `atg agent`) via CliRunner
# ---------------------------------------------------------------------------


def test_cli_mission_and_agent_subcommands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "cli_repo")
    monkeypatch.setenv("ATG_DATA_DIR", str(tmp_path / ".local"))
    monkeypatch.setenv("ATG_MODE", "demo")
    runner = CliRunner()

    # Legacy command still works
    packs_res = runner.invoke(cli_app, ["packs"])
    assert packs_res.exit_code == 0

    # atg mission presets
    presets_res = runner.invoke(cli_app, ["mission", "presets"])
    assert presets_res.exit_code == 0
    assert "software_delivery" in presets_res.output
    assert "research_team" in presets_res.output
    assert "solo_founder" in presets_res.output

    # atg mission init
    init_res = runner.invoke(
        cli_app,
        [
            "mission",
            "init",
            "--prompt",
            "Review CLI repo quality and readiness.",
            "--workspace",
            str(ws),
            "--role",
            "Engineering Lead",
            "--preset",
            "software_delivery",
            "--max-rounds",
            "2",
            "--demo",
        ],
    )
    assert init_res.exit_code == 0, init_res.output
    mission_match = re.search(r"Mission ID:\s*(msn_[a-f0-9]+)", init_res.output)
    root_match = re.search(r"Root Agent ID:\s*(agt_[a-f0-9]+)", init_res.output)
    assert mission_match is not None, init_res.output
    assert root_match is not None, init_res.output
    mission_id = mission_match.group(1)
    root_agent_id = root_match.group(1)

    # atg mission list
    list_res = runner.invoke(cli_app, ["mission", "list", "--demo"])
    assert list_res.exit_code == 0, list_res.output
    assert mission_id in list_res.output

    # atg agent spawn
    spawn_res = runner.invoke(
        cli_app,
        [
            "agent",
            "spawn",
            "--mission",
            mission_id,
            "--parent",
            root_agent_id,
            "--name",
            "CLI QA Agent",
            "--role",
            "QA Engineer",
            "--prompt",
            "Inspect test coverage.",
            "--path",
            str(ws / "tests"),
            "--risk",
            "read_only",
            "--demo",
        ],
    )
    assert spawn_res.exit_code == 0, spawn_res.output
    agent_match = re.search(r"Agent ID:\s*(agt_[a-f0-9]+)", spawn_res.output)
    assert agent_match is not None, spawn_res.output
    spawned_agent_id = agent_match.group(1)

    # atg agent list
    agent_list_res = runner.invoke(
        cli_app,
        ["agent", "list", "--mission", mission_id, "--status", "idle", "--demo"],
    )
    assert agent_list_res.exit_code == 0, agent_list_res.output
    assert spawned_agent_id in agent_list_res.output

    # atg agent update
    update_res = runner.invoke(
        cli_app,
        [
            "agent",
            "update",
            spawned_agent_id,
            "--prompt",
            "Inspect unit and integration tests.",
            "--timeout",
            "90",
            "--demo",
        ],
    )
    assert update_res.exit_code == 0, update_res.output
    assert "90s" in update_res.output

    # atg agent assign
    assign_res = runner.invoke(
        cli_app,
        [
            "agent",
            "assign",
            spawned_agent_id,
            "--title",
            "Check tests directory",
            "--instruction",
            "Summarize existing test coverage.",
            "--demo",
        ],
    )
    assert assign_res.exit_code == 0, assign_res.output
    assert spawned_agent_id in assign_res.output

    # atg mission run
    run_res = runner.invoke(
        cli_app,
        [
            "mission",
            "run",
            mission_id,
            "--instruction",
            "Run quick offline audit.",
            "--dry-run",
            "--demo",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    assert mission_id in run_res.output

    # atg mission report
    report_res = runner.invoke(cli_app, ["mission", "report", mission_id, "--demo"])
    assert report_res.exit_code == 0, report_res.output
    assert mission_id in report_res.output

    # atg agent terminate
    term_res = runner.invoke(
        cli_app,
        [
            "agent",
            "terminate",
            spawned_agent_id,
            "--reason",
            "sprint finished",
            "--cascade",
            "--demo",
        ],
    )
    assert term_res.exit_code == 0, term_res.output
    assert spawned_agent_id in term_res.output


# ---------------------------------------------------------------------------
# 4. FastAPI v0.2 REST Endpoints via TestClient
# ---------------------------------------------------------------------------


def test_api_v02_mission_agent_and_preset_endpoints(tmp_path: Path) -> None:
    settings = _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "api_repo")
    api = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(api) as client:
        # Legacy health endpoint preserved
        health = client.get("/api/health")
        assert health.status_code == 200

        # GET /api/presets
        presets_resp = client.get("/api/presets")
        assert presets_resp.status_code == 200
        preset_ids = {p["preset_id"] for p in presets_resp.json()["presets"]}
        assert {"software_delivery", "research_team", "solo_founder"}.issubset(preset_ids)

        # POST /api/missions
        create_resp = client.post(
            "/api/missions",
            json={
                "prompt": "Evaluate api_repo architecture and test quality.",
                "workspace_paths": [str(ws)],
                "executive_role": "Staff Tech Lead",
                "preset": "software_delivery",
                "max_rounds": 2,
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        created = create_resp.json()
        mission_id = created["mission"]["mission_id"]
        root_agent_id = created["root_agent"]["agent_id"]
        ws_id = created["mission"]["workspaces"][0]["id"]

        # GET /api/missions
        list_resp = client.get("/api/missions")
        assert list_resp.status_code == 200
        assert any(m["mission_id"] == mission_id for m in list_resp.json()["missions"])

        # POST /api/agents (valid read_only spawn)
        spawn_resp = client.post(
            "/api/agents",
            json={
                "mission_id": mission_id,
                "parent_id": root_agent_id,
                "name": "API Reviewer",
                "role": "Backend Auditor",
                "system_prompt": "Audit API handlers.",
                "workspace_ids": [ws_id],
                "allowed_paths": [str(ws / "src")],
                "risk_ceiling": "read_only",
            },
        )
        assert spawn_resp.status_code == 200, spawn_resp.text
        spawn_body = spawn_resp.json()
        assert spawn_body["requires_hitl"] is False
        agent_id = spawn_body["agent"]["agent_id"]

        # POST /api/agents (policy escalation rejected with 403)
        esc_resp = client.post(
            "/api/agents",
            json={
                "mission_id": mission_id,
                "parent_id": root_agent_id,
                "name": "Escalated Agent",
                "role": "Root",
                "system_prompt": "Escalate privileges.",
                "workspace_ids": [ws_id],
                "risk_ceiling": "write_high",
            },
        )
        assert esc_resp.status_code == 403

        # GET /api/agents?mission_id=...&status=idle
        agents_resp = client.get("/api/agents", params={"mission_id": mission_id, "status": "idle"})
        assert agents_resp.status_code == 200
        agents_body = agents_resp.json()
        assert any(a["agent_id"] == agent_id for a in agents_body["agents"])
        assert isinstance(agents_body["tree"], list)

        # POST /api/missions/{mission_id}/run
        run_resp = client.post(
            f"/api/missions/{mission_id}/run",
            json={"instruction": "Run offline audit", "dry_run": True},
        )
        assert run_resp.status_code == 200, run_resp.text

        # GET /api/missions/{mission_id}/rounds
        rounds_resp = client.get(f"/api/missions/{mission_id}/rounds")
        assert rounds_resp.status_code == 200
        assert rounds_resp.json()["mission_id"] == mission_id
        assert isinstance(rounds_resp.json()["rounds"], list)

        # GET /api/missions/{mission_id}/report
        report_resp = client.get(f"/api/missions/{mission_id}/report")
        assert report_resp.status_code == 200
        assert report_resp.json()["mission"]["mission_id"] == mission_id

        # POST /api/agents/{agent_id}/terminate
        term_resp = client.post(
            f"/api/agents/{agent_id}/terminate",
            json={"reason": "finished review", "cascade": True},
        )
        assert term_resp.status_code == 200
        assert agent_id in term_resp.json()["terminated_agent_ids"]


def test_api_v02_mission_hitl_approval_get_and_resume(tmp_path: Path) -> None:
    settings = _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "hitl_api_repo")
    api = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(api) as client:
        # 1. Create mission + propose write-capable agent -> requires HITL
        create_resp = client.post(
            "/api/missions",
            json={
                "prompt": "Audit hitl_api_repo and prepare a write-capable patcher.",
                "workspace_paths": [str(ws)],
                "max_rounds": 1,
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        created = create_resp.json()
        mission_id = created["mission"]["mission_id"]
        root_agent_id = created["root_agent"]["agent_id"]
        ws_id = created["mission"]["workspaces"][0]["id"]

        write_resp = client.post(
            "/api/agents",
            json={
                "mission_id": mission_id,
                "parent_id": root_agent_id,
                "name": "API Patcher",
                "role": "Release Engineer",
                "system_prompt": "Prepare patch work orders.",
                "workspace_ids": [ws_id],
                "risk_ceiling": "write_low",
            },
        )
        assert write_resp.status_code == 200, write_resp.text
        assert write_resp.json()["requires_hitl"] is True
        assert write_resp.json()["status"] == "proposed"
        write_agent_id = write_resp.json()["agent"]["agent_id"]

        # 2. Run mission -> pauses at v0.2 HITL interrupt
        run_resp = client.post(
            f"/api/missions/{mission_id}/run",
            json={"instruction": "Audit and dispatch if approved", "dry_run": True},
        )
        assert run_resp.status_code == 200, run_resp.text
        run_body = run_resp.json()
        assert run_body["status"] == "interrupted"
        thread_id = run_body["thread_id"]

        # 3. GET /api/approvals/{thread_id} returns v0.2 mission HITL payload
        pending_resp = client.get(f"/api/approvals/{thread_id}")
        assert pending_resp.status_code == 200, pending_resp.text
        pending_body = pending_resp.json()
        assert pending_body["kind"] == "mission_hitl"
        assert pending_body["mission_id"] == mission_id
        assert any(sp["agent_id"] == write_agent_id for sp in pending_body["pending_spawns"])

        # Invalid mode returns 400
        bad_mode = client.post(
            f"/api/approvals/{thread_id}/resume",
            json={"mode": "invalid_shortcut"},
        )
        assert bad_mode.status_code == 400

        # 4. POST /api/approvals/{thread_id}/resume approves and completes mission
        resume_resp = client.post(
            f"/api/approvals/{thread_id}/resume",
            json={"mode": "approve_all"},
        )
        assert resume_resp.status_code == 200, resume_resp.text
        assert resume_resp.json()["status"] in ("completed", "interrupted")

        # 5. Also verify per-item spawn rejection via decisions list on a second mission
        create2 = client.post(
            "/api/missions",
            json={
                "prompt": "Second HITL mission testing explicit reject.",
                "workspace_paths": [str(ws)],
                "max_rounds": 1,
            },
        ).json()
        m2_id = create2["mission"]["mission_id"]
        r2_id = create2["root_agent"]["agent_id"]
        ws2_id = create2["mission"]["workspaces"][0]["id"]

        sp2 = client.post(
            "/api/agents",
            json={
                "mission_id": m2_id,
                "parent_id": r2_id,
                "name": "Rejected Patcher",
                "role": "Patcher",
                "system_prompt": "Write patch.",
                "workspace_ids": [ws2_id],
                "risk_ceiling": "write_low",
            },
        ).json()
        sp2_id = sp2["agent"]["agent_id"]

        run2 = client.post(f"/api/missions/{m2_id}/run", json={"dry_run": True}).json()
        assert run2["status"] == "interrupted"
        t2_id = run2["thread_id"]

        rej_resp = client.post(
            f"/api/approvals/{t2_id}/resume",
            json={
                "decisions": [
                    {
                        "work_order_id": sp2_id,
                        "action": "reject",
                        "reviewer_note": "Keep read-only only",
                    }
                ]
            },
        )
        assert rej_resp.status_code == 200, rej_resp.text
        agents2 = client.get("/api/agents", params={"mission_id": m2_id}).json()["agents"]
        rejected_agent = next(a for a in agents2 if a["agent_id"] == sp2_id)
        assert rejected_agent["status"] == "terminated"
