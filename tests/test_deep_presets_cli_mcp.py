"""Tests for the 3-tier `deep_engineering_team` preset, CLI Deep Agent spawn, and MCP `atg_spawn_agent`."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from agentteamgraph.agents.preset_loader import build_preset_agents
from agentteamgraph.cli.main import app as cli_app
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentSpec,
    AgentStatus,
    ExecutionMode,
    MissionSpec,
    RiskLevel,
    SubAgentProfile,
    WorkspaceAccessMode,
    WorkspaceMount,
)
from agentteamgraph.graph.runtime import AgentTeamRuntime
from agentteamgraph.mcp_server.server import create_mcp_server
from agentteamgraph.presets import (
    BUILTIN_PRESET_IDS,
    PresetSubAgentTemplate,
    list_presets,
    load_preset,
)


def _create_sample_workspace(base: Path, name: str = "deep_sample_repo") -> Path:
    ws = base / name
    (ws / "src").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "README.md").write_text(
        "# Deep Sample Repo\n\nService audited by 3-tier Deep Agents team.\n",
        encoding="utf-8",
    )
    (ws / "TASKS.md").write_text(
        "- [x] TASK-001 Core service setup\n- [ ] TASK-002 Security & release audit\n",
        encoding="utf-8",
    )
    (ws / "src" / "app.py").write_text(
        "def status() -> str:\n    return 'healthy'\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_app.py").write_text(
        "def test_status() -> None:\n    assert True\n",
        encoding="utf-8",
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
# 1. `deep_engineering_team` Preset Loading & `build_preset_agents`
# ---------------------------------------------------------------------------


def test_deep_engineering_team_preset_loads_and_builds_deep_agents(tmp_path: Path) -> None:
    assert "deep_engineering_team" in BUILTIN_PRESET_IDS
    assert "deep_engineering_team" in list_presets()

    preset = load_preset("deep_engineering_team")
    assert preset.preset_id == "deep_engineering_team"
    assert [a.name for a in preset.default_agents] == [
        "architecture_security_lead",
        "qa_release_lead",
    ]
    for tmpl in preset.default_agents:
        assert tmpl.execution_mode == "deep_agent"
        assert tmpl.risk_ceiling == RiskLevel.READ_ONLY
        assert tmpl.use_code_interpreter is True
        assert len(tmpl.subagent_profiles) == 2
        assert all(isinstance(p, PresetSubAgentTemplate) for p in tmpl.subagent_profiles)

    ws = _create_sample_workspace(tmp_path, "preset_repo")
    mount = WorkspaceMount(
        id="ws_deep",
        name="preset_repo",
        root_path=str(ws),
        access_mode=WorkspaceAccessMode.READ_ONLY,
    )
    mission = MissionSpec(
        title="3-Tier Engineering Audit",
        raw_prompt="Run 3-tier audit",
        objective="Audit architecture, security, QA, and release readiness.",
        workspaces=[mount],
        preset="deep_engineering_team",
    )
    root = AgentSpec(
        mission_id=mission.mission_id,
        name="VP of Engineering",
        role=preset.executive_role,
        mission="Coordinate L1 Deep Agent leads.",
        system_prompt="Lead safely.",
        workspace_ids=[mount.id],
        allowed_paths=[str(ws)],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT, AdapterType.GITHUB_ISSUE],
        risk_ceiling=RiskLevel.WRITE_LOW,
        status=AgentStatus.IDLE,
    )

    built = build_preset_agents("deep_engineering_team", mission, root)
    assert len(built) == 2

    by_name = {agent.name: agent for agent in built}
    arch_lead = by_name["architecture_security_lead"]
    qa_lead = by_name["qa_release_lead"]

    assert arch_lead.execution_mode == ExecutionMode.DEEP_AGENT
    assert arch_lead.risk_ceiling == RiskLevel.READ_ONLY
    assert arch_lead.use_code_interpreter is True
    assert [p.name for p in arch_lead.subagent_profiles] == [
        "code_reviewer",
        "security_auditor",
    ]
    assert all(isinstance(p, SubAgentProfile) for p in arch_lead.subagent_profiles)

    assert qa_lead.execution_mode == ExecutionMode.DEEP_AGENT
    assert qa_lead.risk_ceiling == RiskLevel.READ_ONLY
    assert qa_lead.use_code_interpreter is True
    assert [p.name for p in qa_lead.subagent_profiles] == [
        "test_gap_analyst",
        "release_checker",
    ]
    assert all(isinstance(p, SubAgentProfile) for p in qa_lead.subagent_profiles)


# ---------------------------------------------------------------------------
# 2. CLI `atg agent spawn --execution-mode deep_agent --members-json ...`
# ---------------------------------------------------------------------------


def test_cli_agent_spawn_deep_agent_with_members_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "cli_deep_repo")
    monkeypatch.setenv("ATG_DATA_DIR", str(tmp_path / ".local"))
    monkeypatch.setenv("ATG_MODE", "demo")
    runner = CliRunner()

    init_res = runner.invoke(
        cli_app,
        [
            "mission",
            "init",
            "--prompt",
            "Audit repository using a custom Deep Agent team lead.",
            "--workspace",
            str(ws),
            "--max-rounds",
            "2",
            "--demo",
        ],
    )
    assert init_res.exit_code == 0, init_res.output
    mission_id = re.search(r"Mission ID:\s*(msn_[a-f0-9]+)", init_res.output)
    root_id = re.search(r"Root Agent ID:\s*(agt_[a-f0-9]+)", init_res.output)
    assert mission_id is not None and root_id is not None

    members_payload = [
        {
            "name": "static_reviewer",
            "description": "Inspects module structure and typing.",
            "system_prompt": "Review code boundaries in read-only mode.",
            "mode": "isolated",
        },
        {
            "name": "sec_checker",
            "description": "Checks security invariants and sandboxing.",
            "system_prompt": "Audit path containment and secret hygiene.",
            "mode": "fork",
            "model_tier": "reasoning",
        },
    ]

    spawn_res = runner.invoke(
        cli_app,
        [
            "agent",
            "spawn",
            "--mission",
            mission_id.group(1),
            "--parent",
            root_id.group(1),
            "--name",
            "custom_deep_lead",
            "--role",
            "Deep Architecture Lead",
            "--prompt",
            "Delegate deep review to L2 members.",
            "--path",
            str(ws / "src"),
            "--risk",
            "read_only",
            "--execution-mode",
            "deep_agent",
            "--members-json",
            json.dumps(members_payload),
            "--no-code-interpreter",
            "--demo",
        ],
    )
    assert spawn_res.exit_code == 0, spawn_res.output
    assert "Mode: deep_agent" in spawn_res.output
    assert "L2 Members: 2" in spawn_res.output
    assert "Code Interpreter: False" in spawn_res.output

    spawned_match = re.search(r"Agent ID:\s*(agt_[a-f0-9]+)", spawn_res.output)
    assert spawned_match is not None, spawn_res.output
    spawned_id = spawned_match.group(1)

    async def _load_agent() -> AgentSpec | None:
        rt = AgentTeamRuntime(demo=True)
        await rt.initialize()
        return await rt.app_store.get_agent(spawned_id)

    persisted = asyncio.run(_load_agent())
    assert persisted is not None
    assert persisted.execution_mode == ExecutionMode.DEEP_AGENT
    assert persisted.use_code_interpreter is False
    assert [p.name for p in persisted.subagent_profiles] == ["static_reviewer", "sec_checker"]
    assert persisted.subagent_profiles[1].mode == "fork"
    assert persisted.subagent_profiles[1].model_tier == "reasoning"

    # Negative checks: invalid execution mode & non-list members JSON fail cleanly
    bad_mode = runner.invoke(
        cli_app,
        [
            "agent",
            "spawn",
            "--mission",
            mission_id.group(1),
            "--parent",
            root_id.group(1),
            "--name",
            "bad_mode_agent",
            "--role",
            "Lead",
            "--prompt",
            "Test invalid mode.",
            "--execution-mode",
            "invalid_mode",
            "--demo",
        ],
    )
    assert bad_mode.exit_code != 0

    bad_members = runner.invoke(
        cli_app,
        [
            "agent",
            "spawn",
            "--mission",
            mission_id.group(1),
            "--parent",
            root_id.group(1),
            "--name",
            "bad_members_agent",
            "--role",
            "Lead",
            "--prompt",
            "Test invalid members.",
            "--execution-mode",
            "deep_agent",
            "--members-json",
            '{"not": "a list"}',
            "--demo",
        ],
    )
    assert bad_members.exit_code != 0


# ---------------------------------------------------------------------------
# 3. MCP `atg_spawn_agent` with `execution_mode="deep_agent"` & `subagent_profiles_json`
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_spawn_agent_deep_agent_and_backward_compat(tmp_path: Path) -> None:
    settings = _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "mcp_deep_repo")
    server = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)

    init_res = await _call_tool_json(
        server,
        "atg_init_mission",
        {
            "prompt": "Run MCP deep agent spawn check.",
            "workspace_paths_json": json.dumps([str(ws)]),
            "max_rounds": 2,
        },
    )
    assert "error" not in init_res
    mission_id = init_res["mission"]["mission_id"]
    root_id = init_res["root_agent"]["agent_id"]
    ws_id = init_res["mission"]["workspaces"][0]["id"]

    profiles = [
        {
            "name": "code_reviewer",
            "description": "Reviews module boundaries.",
            "system_prompt": "Inspect src/ modules in read-only mode.",
            "mode": "isolated",
        },
        {
            "name": "security_auditor",
            "description": "Checks sandbox boundaries.",
            "system_prompt": "Audit path validation and secrets handling.",
            "mode": "isolated",
            "model_tier": "reasoning",
        },
    ]

    deep_res = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_id,
            "name": "MCP Deep Lead",
            "role": "Architecture & Security Lead",
            "system_prompt": "Orchestrate L2 code and security specialists.",
            "workspace_ids_json": json.dumps([ws_id]),
            "allowed_paths_json": json.dumps([str(ws / "src")]),
            "risk_ceiling": "read_only",
            "execution_mode": "deep_agent",
            "subagent_profiles_json": json.dumps(profiles),
            "use_code_interpreter": True,
        },
    )
    assert "error" not in deep_res
    assert deep_res["requires_hitl"] is False
    assert deep_res["status"] == "idle"
    agent = deep_res["agent"]
    assert agent["execution_mode"] == "deep_agent"
    assert agent["use_code_interpreter"] is True
    assert [p["name"] for p in agent["subagent_profiles"]] == [
        "code_reviewer",
        "security_auditor",
    ]

    # Backward compatibility: omitting new optional args defaults cleanly
    legacy_res = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_id,
            "name": "Legacy Prompt Specialist",
            "role": "Reviewer",
            "system_prompt": "Review README.",
            "workspace_ids_json": json.dumps([ws_id]),
            "risk_ceiling": "read_only",
        },
    )
    assert "error" not in legacy_res
    assert legacy_res["agent"]["execution_mode"] == "langgraph_prompt"
    assert legacy_res["agent"]["subagent_profiles"] == []

    # Invalid subagent_profiles_json returns structured error
    bad_res = await _call_tool_json(
        server,
        "atg_spawn_agent",
        {
            "mission_id": mission_id,
            "parent_id": root_id,
            "name": "Broken Profiles Lead",
            "role": "Lead",
            "system_prompt": "Test validation.",
            "workspace_ids_json": json.dumps([ws_id]),
            "execution_mode": "deep_agent",
            "subagent_profiles_json": '{"invalid": true}',
        },
    )
    assert "error" in bad_res


# ---------------------------------------------------------------------------
# 4. End-to-End CLI: `atg mission init --preset deep_engineering_team --demo` -> `run` -> `report`
# ---------------------------------------------------------------------------


def test_cli_mission_deep_engineering_team_end_to_end_demo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_demo_root(tmp_path)
    ws = _create_sample_workspace(tmp_path, "e2e_deep_repo")
    monkeypatch.setenv("ATG_DATA_DIR", str(tmp_path / ".local"))
    monkeypatch.setenv("ATG_MODE", "demo")
    runner = CliRunner()

    presets_res = runner.invoke(cli_app, ["mission", "presets"])
    assert presets_res.exit_code == 0, presets_res.output
    assert "deep_engineering_team" in presets_res.output

    init_res = runner.invoke(
        cli_app,
        [
            "mission",
            "init",
            "--prompt",
            "Run a 3-tier deep engineering audit for architecture, security, QA, and release.",
            "--workspace",
            str(ws),
            "--preset",
            "deep_engineering_team",
            "--max-rounds",
            "2",
            "--demo",
        ],
    )
    assert init_res.exit_code == 0, init_res.output
    assert "Preset: deep_engineering_team" in init_res.output
    assert "Total Agents: 3" in init_res.output  # 1 L0 executive + 2 L1 Deep Agent Team Leads

    mission_match = re.search(r"Mission ID:\s*(msn_[a-f0-9]+)", init_res.output)
    assert mission_match is not None, init_res.output
    mission_id = mission_match.group(1)

    run_res = runner.invoke(
        cli_app,
        [
            "mission",
            "run",
            mission_id,
            "--instruction",
            "Execute 3-tier offline audit and synthesize executive report.",
            "--dry-run",
            "--demo",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    assert mission_id in run_res.output

    report_res = runner.invoke(
        cli_app,
        ["mission", "report", mission_id, "--demo"],
    )
    assert report_res.exit_code == 0, report_res.output
    assert mission_id in report_res.output
