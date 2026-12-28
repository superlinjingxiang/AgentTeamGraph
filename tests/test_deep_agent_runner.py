"""Tests for ExecutionMode.DEEP_AGENT (L1 Team Lead -> L2 Dynamic Subagent Team Members)."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.errors import GraphInterrupt

from agentteamgraph.agents.deep_runner import (
    SENSITIVE_DENY_PATHS,
    DeepAgentTeamLeadRunner,
    build_deep_agent_backend,
    build_deep_agent_permission_specs,
    build_subagent_dicts,
    is_deepagents_available,
    is_quickjs_available,
)
from agentteamgraph.agents.manager import AgentManagerService
from agentteamgraph.agents.preset_loader import build_preset_agents
from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentAssignment,
    AgentSpec,
    AgentStatus,
    ExecutionMode,
    MissionSpec,
    RiskLevel,
    SubAgentProfile,
    WorkspaceAccessMode,
    WorkspaceMount,
)
from agentteamgraph.graph.orchestrator_graph import build_mission_graph
from agentteamgraph.graph.runtime import _ALLOWED_MSGPACK_MODULES, open_checkpointer
from agentteamgraph.storage.app_store import AppStore


class _FakeModel:
    def __init__(self, name: str = "fake:test-model") -> None:
        self.name = name


class _FakeRouter:
    def __init__(self, *, demo: bool = False) -> None:
        self._demo = demo
        self.requested_tiers: list[str] = []

    @property
    def is_demo(self) -> bool:
        return self._demo

    def get_chat_model(self, tier: str) -> Any:
        self.requested_tiers.append(tier)
        if self._demo:
            return None
        return _FakeModel(f"fake:{tier}")

    async def structured_invoke(
        self,
        *,
        tier: str,
        schema: Any,
        system_prompt: str,
        user_prompt: str,
        fallback_factory: Any,
    ) -> Any:
        self.requested_tiers.append(f"structured:{tier}")
        return fallback_factory()


def _make_workspaces(tmp_path: Path, names: list[str]) -> list[WorkspaceMount]:
    mounts: list[WorkspaceMount] = []
    for name in names:
        ws_dir = tmp_path / name
        ws_dir.mkdir(parents=True, exist_ok=True)
        (ws_dir / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        (ws_dir / "src").mkdir(exist_ok=True)
        (ws_dir / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        mounts.append(
            WorkspaceMount(
                id=f"ws_{name}",
                name=name,
                root_path=str(ws_dir),
                access_mode=WorkspaceAccessMode.READ_ONLY,
            )
        )
    return mounts


def _make_mission_and_lead(
    tmp_path: Path,
    ws_names: list[str],
    *,
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY,
    use_code_interpreter: bool = True,
) -> tuple[MissionSpec, AgentSpec, AgentSpec]:
    workspaces = _make_workspaces(tmp_path, ws_names)
    mission = MissionSpec(
        title="Deep Engineering Audit",
        raw_prompt="Audit architecture and security.",
        objective="Produce verified architecture and security findings.",
        success_criteria=["Review code structure", "Flag security issues"],
        workspaces=workspaces,
    )
    root = AgentSpec(
        mission_id=mission.mission_id,
        depth=0,
        name="executive",
        role="Executive Orchestrator",
        mission=mission.objective,
        system_prompt="Coordinate the team leads.",
        workspace_ids=[ws.id for ws in workspaces],
        allowed_paths=[ws.root_path for ws in workspaces],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
        risk_ceiling=RiskLevel.WRITE_HIGH,
        status=AgentStatus.IDLE,
    )
    lead = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        depth=1,
        name="architecture_security_lead",
        role="Architecture & Security Team Lead",
        mission="Coordinate code review and security audit across workspaces.",
        system_prompt="You lead code review and security auditing.",
        workspace_ids=[ws.id for ws in workspaces],
        allowed_paths=[ws.root_path for ws in workspaces],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
        risk_ceiling=risk_ceiling,
        execution_mode=ExecutionMode.DEEP_AGENT,
        model_tier="reasoning",
        subagent_profiles=[
            SubAgentProfile(
                name="code_reviewer",
                description="Reviews architecture and modularity.",
                system_prompt="Inspect code modularity and design boundaries.",
                mode="isolated",
            ),
            SubAgentProfile(
                name="security_auditor",
                description="Audits security and secret handling.",
                system_prompt="Identify security flaws and unsafe patterns.",
                mode="fork",
                model_tier="fast",
            ),
        ],
        use_code_interpreter=use_code_interpreter,
        status=AgentStatus.IDLE,
    )
    return mission, root, lead


def _install_fake_deepagents(
    monkeypatch: pytest.MonkeyPatch,
    *,
    include_quickjs: bool = True,
    ainvoke_result: Any = None,
    ainvoke_error: Exception | None = None,
) -> dict[str, Any]:
    """Install lightweight mock `deepagents` (+ optional `langchain_quickjs`) into `sys.modules`."""
    captured: dict[str, Any] = {
        "create_calls": [],
        "invoke_calls": [],
        "fs_backends": [],
        "composite_backends": [],
        "state_backends": [],
        "permissions": [],
        "code_interpreters": [],
    }

    class FakeFilesystemPermission:
        def __init__(
            self,
            *,
            operations: list[str],
            paths: list[str],
            mode: str,
        ) -> None:
            self.operations = list(operations)
            self.paths = list(paths)
            self.mode = mode
            captured["permissions"].append(self)

    class FakeStateBackend:
        def __init__(self) -> None:
            captured["state_backends"].append(self)

    class FakeFilesystemBackend:
        def __init__(self, *, root_dir: str, virtual_mode: bool = False) -> None:
            self.root_dir = root_dir
            self.virtual_mode = virtual_mode
            captured["fs_backends"].append(self)

    class FakeCompositeBackend:
        def __init__(self, *, default: Any, routes: dict[str, Any]) -> None:
            self.default = default
            self.routes = dict(routes)
            captured["composite_backends"].append(self)

    class FakeDeepAgentRunnable:
        async def ainvoke(self, payload: dict[str, Any]) -> Any:
            captured["invoke_calls"].append(payload)
            if ainvoke_error is not None:
                raise ainvoke_error
            if ainvoke_result is not None:
                return ainvoke_result
            return {
                "structured_response": {
                    "status": "completed",
                    "summary": "Deep Team Lead synthesized L2 findings cleanly.",
                    "key_findings": [
                        "code_reviewer confirmed modular package boundaries.",
                        "security_auditor found no exposed secrets.",
                    ],
                    "evidence_paths": ["src/app.py", ".env"],
                    "blockers": [],
                }
            }

    def fake_create_deep_agent(**kwargs: Any) -> FakeDeepAgentRunnable:
        captured["create_calls"].append(kwargs)
        return FakeDeepAgentRunnable()

    deepagents_mod = types.ModuleType("deepagents")
    deepagents_mod.FilesystemPermission = FakeFilesystemPermission  # type: ignore[attr-defined]
    deepagents_mod.create_deep_agent = fake_create_deep_agent  # type: ignore[attr-defined]

    backends_mod = types.ModuleType("deepagents.backends")
    fs_mod = types.ModuleType("deepagents.backends.filesystem")
    fs_mod.FilesystemBackend = FakeFilesystemBackend  # type: ignore[attr-defined]
    comp_mod = types.ModuleType("deepagents.backends.composite")
    comp_mod.CompositeBackend = FakeCompositeBackend  # type: ignore[attr-defined]
    state_mod = types.ModuleType("deepagents.backends.state")
    state_mod.StateBackend = FakeStateBackend  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "deepagents", deepagents_mod)
    monkeypatch.setitem(sys.modules, "deepagents.backends", backends_mod)
    monkeypatch.setitem(sys.modules, "deepagents.backends.filesystem", fs_mod)
    monkeypatch.setitem(sys.modules, "deepagents.backends.composite", comp_mod)
    monkeypatch.setitem(sys.modules, "deepagents.backends.state", state_mod)

    if include_quickjs:

        class FakeCodeInterpreterMiddleware:
            def __init__(self, *, ptc: list[str]) -> None:
                self.ptc = list(ptc)
                captured["code_interpreters"].append(self)

        quickjs_mod = types.ModuleType("langchain_quickjs")
        quickjs_mod.CodeInterpreterMiddleware = FakeCodeInterpreterMiddleware  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "langchain_quickjs", quickjs_mod)
    else:
        monkeypatch.setitem(sys.modules, "langchain_quickjs", None)  # type: ignore[arg-type]

    return captured


def test_subagent_profile_schema_and_msgpack_roundtrip(tmp_path: Path) -> None:
    assert ExecutionMode.DEEP_AGENT == "deep_agent"
    assert ("agentteamgraph.core.schemas", "SubAgentProfile") in _ALLOWED_MSGPACK_MODULES

    _, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    assert lead.execution_mode == ExecutionMode.DEEP_AGENT
    assert lead.use_code_interpreter is True
    assert len(lead.subagent_profiles) == 2
    assert lead.subagent_profiles[0].mode == "isolated"
    assert lead.subagent_profiles[0].model_tier is None
    assert lead.subagent_profiles[1].mode == "fork"
    assert lead.subagent_profiles[1].model_tier == "fast"

    serde = JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_MSGPACK_MODULES)
    raw = serde.dumps_typed(lead)
    restored = serde.loads_typed(raw)
    assert isinstance(restored, AgentSpec)
    assert restored.execution_mode == ExecutionMode.DEEP_AGENT
    assert restored.use_code_interpreter is True
    assert [p.name for p in restored.subagent_profiles] == ["code_reviewer", "security_auditor"]
    assert restored.subagent_profiles[1].mode == "fork"
    assert restored.subagent_profiles[1].model_tier == "fast"


async def test_agent_manager_spawn_agent_with_subagent_profiles(tmp_path: Path) -> None:
    ws_dir = tmp_path / "repo_a"
    ws_dir.mkdir()
    store = AppStore(tmp_path / "app.db")
    manager = AgentManagerService(store)
    mission, root = await manager.init_mission(
        prompt="Review codebase",
        workspace_paths=[str(ws_dir)],
        demo=True,
    )
    profiles = [
        SubAgentProfile(
            name="code_reviewer",
            description="Reviews code.",
            system_prompt="Review code quality.",
            mode="isolated",
        )
    ]
    child, requires_hitl = await manager.spawn_agent(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        name="tech_lead",
        role="Tech Lead",
        system_prompt="Lead technical audit.",
        execution_mode=ExecutionMode.DEEP_AGENT,
        subagent_profiles=profiles,
        use_code_interpreter=False,
    )
    assert requires_hitl is False
    assert child.execution_mode == ExecutionMode.DEEP_AGENT
    assert child.use_code_interpreter is False
    assert len(child.subagent_profiles) == 1
    assert child.subagent_profiles[0].name == "code_reviewer"

    persisted = await store.get_agent(child.agent_id)
    assert persisted is not None
    assert persisted.execution_mode == ExecutionMode.DEEP_AGENT
    assert persisted.use_code_interpreter is False
    assert [p.name for p in persisted.subagent_profiles] == ["code_reviewer"]


def test_build_preset_agents_reads_deep_agent_fields_from_dict_and_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mission, root, _ = _make_mission_and_lead(tmp_path, ["repo_a"])

    class FakePresetDef:
        default_agents: list[Any] = [
            {
                "name": "dict_lead",
                "role": "Dict Lead",
                "mission": "Lead via dict template.",
                "system_prompt": "Inspect via dict.",
                "execution_mode": "deep_agent",
                "use_code_interpreter": False,
                "subagent_profiles": [
                    {
                        "name": "member_a",
                        "description": "Member A",
                        "system_prompt": "Do A.",
                        "mode": "fork",
                    }
                ],
            },
            types.SimpleNamespace(
                name="obj_lead",
                role="Object Lead",
                mission="Lead via object template.",
                system_prompt="Inspect via object.",
                output_contract="Return findings.",
                allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
                allowed_local_tools=[],
                allowed_mcp_servers=[],
                risk_ceiling=RiskLevel.READ_ONLY,
                execution_mode="deep_agent",
                pack_id=None,
                model_tier="reasoning",
                context_mode="isolated",
                use_code_interpreter=True,
                subagent_profiles=[
                    SubAgentProfile(
                        name="member_b",
                        description="Member B",
                        system_prompt="Do B.",
                    )
                ],
                timeout_seconds=120,
                max_retries=1,
            ),
        ]

    monkeypatch.setattr(
        "agentteamgraph.agents.preset_loader._load_preset_definition",
        lambda _preset_id: FakePresetDef(),
    )

    built = build_preset_agents("custom_deep", mission, root)
    assert len(built) == 2
    assert built[0].execution_mode == ExecutionMode.DEEP_AGENT
    assert built[0].use_code_interpreter is False
    assert built[0].subagent_profiles[0].name == "member_a"
    assert built[0].subagent_profiles[0].mode == "fork"
    assert built[1].execution_mode == ExecutionMode.DEEP_AGENT
    assert built[1].use_code_interpreter is True
    assert built[1].subagent_profiles[0].name == "member_b"


def test_permission_specs_ordering_single_and_multi_workspace(tmp_path: Path) -> None:
    # 1. Single-workspace READ_ONLY
    mission_1, _, lead_1_ro = _make_mission_and_lead(
        tmp_path, ["repo_a"], risk_ceiling=RiskLevel.READ_ONLY
    )
    specs_1_ro = build_deep_agent_permission_specs(mission_1, lead_1_ro)
    assert specs_1_ro[0]["mode"] == "deny"
    assert specs_1_ro[0]["operations"] == ["read", "write"]
    for pat in SENSITIVE_DENY_PATHS:
        assert pat in specs_1_ro[0]["paths"]
    assert specs_1_ro[1] == {"operations": ["read"], "paths": ["/**"], "mode": "allow"}
    assert specs_1_ro[2] == {"operations": ["write"], "paths": ["/**"], "mode": "deny"}

    # 2. Multi-workspace READ_ONLY
    mission_2, _, lead_2_ro = _make_mission_and_lead(
        tmp_path, ["repo_a", "repo_b"], risk_ceiling=RiskLevel.READ_ONLY
    )
    specs_2_ro = build_deep_agent_permission_specs(mission_2, lead_2_ro)
    assert specs_2_ro[0]["mode"] == "deny"
    assert specs_2_ro[1] == {
        "operations": ["read"],
        "paths": ["/repo_a/**", "/repo_b/**"],
        "mode": "allow",
    }
    assert specs_2_ro[2] == {"operations": ["write"], "paths": ["/**"], "mode": "deny"}
    assert specs_2_ro[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    # 3. Multi-workspace write-approved -> interrupt anchored per workspace + outside catch-all deny
    mission_2w, _, lead_2_w = _make_mission_and_lead(
        tmp_path, ["repo_a", "repo_b"], risk_ceiling=RiskLevel.WRITE_LOW
    )
    specs_2_w = build_deep_agent_permission_specs(mission_2w, lead_2_w)
    assert specs_2_w[0]["mode"] == "deny"
    assert specs_2_w[1] == {
        "operations": ["read"],
        "paths": ["/repo_a/**", "/repo_b/**"],
        "mode": "allow",
    }
    assert specs_2_w[2] == {
        "operations": ["write"],
        "paths": ["/repo_a/**", "/repo_b/**"],
        "mode": "interrupt",
    }
    assert specs_2_w[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    # 4. Single-workspace write-approved -> interrupt on /**
    mission_1w, _, lead_1_w = _make_mission_and_lead(
        tmp_path, ["repo_a"], risk_ceiling=RiskLevel.WRITE_LOW
    )
    specs_1_w = build_deep_agent_permission_specs(mission_1w, lead_1_w)
    assert specs_1_w[0]["mode"] == "deny"
    assert specs_1_w[1] == {"operations": ["read"], "paths": ["/**"], "mode": "allow"}
    assert specs_1_w[2] == {"operations": ["write"], "paths": ["/**"], "mode": "interrupt"}


def test_build_subagent_dicts(tmp_path: Path) -> None:
    _, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    subagents = build_subagent_dicts(lead)
    assert subagents == [
        {
            "name": "code_reviewer",
            "description": "Reviews architecture and modularity.",
            "system_prompt": "Inspect code modularity and design boundaries.",
            "mode": "isolated",
        },
        {
            "name": "security_auditor",
            "description": "Audits security and secret handling.",
            "system_prompt": "Identify security flaws and unsafe patterns.",
            "mode": "fork",
        },
    ]


async def test_mocked_deepagents_single_and_multi_workspace_and_quickjs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _install_fake_deepagents(monkeypatch, include_quickjs=True)
    assert is_deepagents_available() is True
    assert is_quickjs_available() is True

    # Single workspace -> FilesystemBackend(virtual_mode=True)
    mission_1, _, lead_1 = _make_mission_and_lead(tmp_path, ["repo_a"])
    router = _FakeRouter(demo=False)
    runner = DeepAgentTeamLeadRunner(router=router, policy=PolicyEngine())  # type: ignore[arg-type]
    assignment_1 = AgentAssignment(
        mission_id=mission_1.mission_id,
        agent_id=lead_1.agent_id,
        round_index=1,
        title="Audit repo_a",
        instruction="Inspect repo_a architecture.",
    )
    fb_1 = await runner.run_assignment(
        mission=mission_1,
        agent=lead_1,
        assignment=assignment_1,
        demo_mode=False,
    )
    assert fb_1.status == "completed"
    assert "synthesized L2 findings" in fb_1.summary
    assert len(fb_1.key_findings) == 2
    # `.env` must be filtered out while safe `src/app.py` is kept
    assert fb_1.evidence_paths == ["src/app.py"]

    call_1 = captured["create_calls"][0]
    assert call_1["model"] is not None
    assert isinstance(call_1["model"], _FakeModel)
    assert call_1["name"] == lead_1.name
    assert call_1["backend"].virtual_mode is True
    assert Path(call_1["backend"].root_dir) == (tmp_path / "repo_a").resolve()
    assert len(call_1["middleware"]) == 1
    assert call_1["middleware"][0].ptc == ["glob", "grep", "read_file"]
    assert [s["name"] for s in call_1["subagents"]] == ["code_reviewer", "security_auditor"]
    assert call_1["permissions"][0].mode == "deny"
    assert call_1["permissions"][1].mode == "allow"
    assert call_1["permissions"][2].mode == "deny"

    # Multi workspace -> CompositeBackend(default=StateBackend(), routes=...)
    mission_2, _, lead_2 = _make_mission_and_lead(
        tmp_path, ["repo_a", "repo_b"], risk_ceiling=RiskLevel.WRITE_LOW
    )
    backend_2 = build_deep_agent_backend(mission_2, lead_2)
    assert set(backend_2.routes.keys()) == {"/repo_a/", "/repo_b/"}
    for route_backend in backend_2.routes.values():
        assert route_backend.virtual_mode is True

    assignment_2 = AgentAssignment(
        mission_id=mission_2.mission_id,
        agent_id=lead_2.agent_id,
        round_index=1,
        title="Audit both repos",
        instruction="Inspect repo_a and repo_b.",
    )
    fb_2 = await runner.run_assignment(
        mission=mission_2,
        agent=lead_2,
        assignment=assignment_2,
        demo_mode=False,
    )
    assert fb_2.status == "completed"
    call_2 = captured["create_calls"][1]
    assert set(call_2["backend"].routes.keys()) == {"/repo_a/", "/repo_b/"}
    assert call_2["permissions"][2].mode == "interrupt"
    assert call_2["permissions"][2].paths == ["/repo_a/**", "/repo_b/**"]
    assert call_2["permissions"][3].mode == "deny"


async def test_graceful_skip_when_quickjs_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _install_fake_deepagents(monkeypatch, include_quickjs=False)
    assert is_deepagents_available() is True
    assert is_quickjs_available() is False

    mission, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"], use_code_interpreter=True)
    runner = DeepAgentTeamLeadRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=lead.agent_id,
        round_index=1,
        title="No quickjs audit",
        instruction="Run without quickjs.",
    )
    fb = await runner.run_assignment(mission=mission, agent=lead, assignment=assignment)
    assert fb.status == "completed"
    assert captured["create_calls"][0]["middleware"] == []


async def test_graceful_fallback_when_deepagents_absent_or_demo_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "deepagents", None)  # type: ignore[arg-type]
    assert is_deepagents_available() is False

    mission, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=lead.agent_id,
        round_index=1,
        title="Fallback audit",
        instruction="Run fallback inspection.",
    )

    # Case 1: deepagents absent with non-demo router
    runner_live = DeepAgentTeamLeadRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]
    fb_missing = await runner_live.run_assignment(
        mission=mission, agent=lead, assignment=assignment, demo_mode=False
    )
    assert fb_missing.status == "completed"
    assert any(
        "architecture_security_lead" in f and "code_reviewer" in f and "security_auditor" in f
        for f in fb_missing.key_findings
    )

    # Case 2: demo_mode=True even when deepagents is installed
    captured = _install_fake_deepagents(monkeypatch, include_quickjs=True)
    prompt_runner = PromptSubAgentRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]
    fb_demo = await prompt_runner.run_assignment(
        mission=mission, agent=lead, assignment=assignment, demo_mode=True
    )
    assert fb_demo.status == "completed"
    assert captured["create_calls"] == []
    assert any(
        "architecture_security_lead" in f and "code_reviewer" in f for f in fb_demo.key_findings
    )


async def test_graph_interrupt_propagates_and_policy_violation_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_deepagents(
        monkeypatch,
        include_quickjs=True,
        ainvoke_error=GraphInterrupt(("write_approval_needed",)),
    )
    mission, _, lead = _make_mission_and_lead(
        tmp_path, ["repo_a"], risk_ceiling=RiskLevel.WRITE_LOW
    )
    runner = DeepAgentTeamLeadRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]

    # Denied focus_path must raise PolicyViolation before invoking deep_agent
    bad_assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=lead.agent_id,
        round_index=1,
        title="Bad path",
        instruction="Read .env",
        focus_paths=[".env"],
    )
    with pytest.raises(PolicyViolation):
        await runner.run_assignment(mission=mission, agent=lead, assignment=bad_assignment)

    # Valid assignment encountering write-permission GraphInterrupt must propagate GraphInterrupt
    good_assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=lead.agent_id,
        round_index=1,
        title="Write proposal",
        instruction="Edit src/app.py",
    )
    with pytest.raises(GraphInterrupt):
        await runner.run_assignment(mission=mission, agent=lead, assignment=good_assignment)


async def test_e2e_build_mission_graph_with_deep_agent_team_lead(tmp_path: Path) -> None:
    mission, root, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    checkpoint_db = tmp_path / "checkpoints.db"
    artifacts_dir = tmp_path / "artifacts"

    async with open_checkpointer(checkpoint_db) as checkpointer:
        graph = build_mission_graph(
            checkpointer=checkpointer,
            force_demo=True,
            artifacts_dir=artifacts_dir,
        )
        config = {"configurable": {"thread_id": "thread_deep_e2e"}}
        result = await graph.ainvoke(
            {
                "mission": mission,
                "thread_id": "thread_deep_e2e",
                "plan_id": "plan_deep_e2e",
                "round_index": 1,
                "demo_mode": True,
                "dry_run": True,
                "agents_by_id": {
                    root.agent_id: root,
                    lead.agent_id: lead,
                },
            },
            config=config,
        )

    assert result["executive_plan"] is not None
    assert Path(result["report_path"]).is_file()
    feedbacks = result["all_feedbacks"]
    assert len(feedbacks) == 1
    assert feedbacks[0].agent_id == lead.agent_id
    assert feedbacks[0].status == "completed"
    assert any(
        "architecture_security_lead" in f and "code_reviewer" in f and "security_auditor" in f
        for f in feedbacks[0].key_findings
    )


async def test_deep_agent_fallback_to_message_text_when_no_structured_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_deepagents(
        monkeypatch,
        include_quickjs=True,
        ainvoke_result={
            "messages": [
                {"role": "user", "content": "Audit repo"},
                {"role": "assistant", "content": "Plain text synthesis from Deep Team Lead."},
            ]
        },
    )
    mission, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    runner = DeepAgentTeamLeadRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=lead.agent_id,
        round_index=1,
        title="Plain text fallback",
        instruction="Inspect repo.",
    )
    fb = await runner.run_assignment(mission=mission, agent=lead, assignment=assignment)
    assert fb.status == "completed"
    assert fb.summary == "Plain text synthesis from Deep Team Lead."


def test_permission_specs_narrowed_allowed_paths_single_and_multi_workspace(
    tmp_path: Path,
) -> None:
    # 1. Single-workspace narrowed to subdirectory `src` (READ_ONLY & WRITE_LOW)
    mission_1, _, lead_1_ro = _make_mission_and_lead(
        tmp_path, ["repo_a"], risk_ceiling=RiskLevel.READ_ONLY
    )
    src_dir = tmp_path / "repo_a" / "src"
    narrowed_1_ro = lead_1_ro.model_copy(update={"allowed_paths": [str(src_dir)]})
    specs_1_ro = build_deep_agent_permission_specs(mission_1, narrowed_1_ro)
    assert specs_1_ro[0]["mode"] == "deny"
    assert "/*.pem" in specs_1_ro[0]["paths"]
    assert "/*.key" in specs_1_ro[0]["paths"]
    assert "/.local" in specs_1_ro[0]["paths"]
    assert "/**/.local" in specs_1_ro[0]["paths"]
    assert "/.git" in specs_1_ro[0]["paths"]
    assert "/**/.git" in specs_1_ro[0]["paths"]
    assert specs_1_ro[1] == {
        "operations": ["read"],
        "paths": ["/src", "/src/**"],
        "mode": "allow",
    }
    assert specs_1_ro[2] == {"operations": ["write"], "paths": ["/**"], "mode": "deny"}
    assert specs_1_ro[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    narrowed_1_w = narrowed_1_ro.model_copy(update={"risk_ceiling": RiskLevel.WRITE_LOW})
    specs_1_w = build_deep_agent_permission_specs(mission_1, narrowed_1_w)
    assert specs_1_w[1] == {
        "operations": ["read"],
        "paths": ["/src", "/src/**"],
        "mode": "allow",
    }
    assert specs_1_w[2] == {
        "operations": ["write"],
        "paths": ["/src", "/src/**"],
        "mode": "interrupt",
    }
    assert specs_1_w[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    # 2. Single-workspace narrowed to an exact file path
    app_file = src_dir / "app.py"
    narrowed_file = lead_1_ro.model_copy(
        update={"allowed_paths": [str(app_file)], "risk_ceiling": RiskLevel.WRITE_LOW}
    )
    specs_file = build_deep_agent_permission_specs(mission_1, narrowed_file)
    assert specs_file[1] == {"operations": ["read"], "paths": ["/src/app.py"], "mode": "allow"}
    assert specs_file[2] == {
        "operations": ["write"],
        "paths": ["/src/app.py"],
        "mode": "interrupt",
    }
    assert specs_file[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    # 3. Multi-workspace narrowed to `repo_a/src` and `repo_b/README.md`
    mission_2, _, lead_2 = _make_mission_and_lead(
        tmp_path, ["repo_a", "repo_b"], risk_ceiling=RiskLevel.WRITE_LOW
    )
    narrowed_2 = lead_2.model_copy(
        update={
            "allowed_paths": [
                str(tmp_path / "repo_a" / "src"),
                str(tmp_path / "repo_b" / "README.md"),
            ]
        }
    )
    specs_2 = build_deep_agent_permission_specs(mission_2, narrowed_2)
    assert specs_2[1] == {
        "operations": ["read"],
        "paths": ["/repo_a/src", "/repo_a/src/**", "/repo_b/README.md"],
        "mode": "allow",
    }
    assert specs_2[2] == {
        "operations": ["write"],
        "paths": ["/repo_a/src", "/repo_a/src/**", "/repo_b/README.md"],
        "mode": "interrupt",
    }
    assert specs_2[3] == {"operations": ["read", "write"], "paths": ["/**"], "mode": "deny"}

    # 4. Escaped `allowed_paths` must fail closed in both permission specs and backend builder
    escaped_lead = lead_1_ro.model_copy(update={"allowed_paths": ["../outside_secret.txt"]})
    with pytest.raises(PolicyViolation):
        build_deep_agent_permission_specs(mission_1, escaped_lead)
    with pytest.raises(PolicyViolation):
        build_deep_agent_backend(mission_1, escaped_lead)


async def test_narrowed_allowed_paths_enforced_in_evidence_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_deepagents(
        monkeypatch,
        include_quickjs=True,
        ainvoke_result={
            "structured_response": {
                "status": "completed",
                "summary": "Narrowed subdir review complete.",
                "key_findings": ["Checked src/app.py"],
                "evidence_paths": ["src/app.py", "README.md", ".env", "repo_a"],
                "blockers": [],
            }
        },
    )
    mission, _, lead = _make_mission_and_lead(tmp_path, ["repo_a"])
    narrowed = lead.model_copy(update={"allowed_paths": [str(tmp_path / "repo_a" / "src")]})
    runner = DeepAgentTeamLeadRunner(router=_FakeRouter(demo=False))  # type: ignore[arg-type]
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=narrowed.agent_id,
        round_index=1,
        title="Narrowed review",
        instruction="Inspect src only.",
        focus_paths=[str(tmp_path / "repo_a" / "src" / "app.py")],
    )
    fb = await runner.run_assignment(mission=mission, agent=narrowed, assignment=assignment)
    assert fb.evidence_paths == ["src/app.py"]


def test_unsafe_and_colliding_workspace_route_names_and_custom_denied_globs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_deepagents(monkeypatch, include_quickjs=False)

    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    d3 = tmp_path / "d3"
    d4 = tmp_path / "d4"
    for d in (d1, d2, d3, d4):
        d.mkdir()

    workspaces = [
        WorkspaceMount(
            id="id1",
            name="foo",
            root_path=str(d1),
            denied_globs=[".env*", "**/secrets/**", "*.secret"],
        ),
        WorkspaceMount(id="id2", name="foo", root_path=str(d2)),
        WorkspaceMount(id="id3", name="foo_id1", root_path=str(d3)),
        WorkspaceMount(id="id4", name="../../evil*/[a-z]?", root_path=str(d4)),
    ]
    mission = MissionSpec(
        title="Route Safety Test",
        raw_prompt="Check route names.",
        objective="Ensure safe unique virtual route names.",
        workspaces=workspaces,
    )
    lead = AgentSpec(
        mission_id=mission.mission_id,
        depth=1,
        name="route_lead",
        role="Lead",
        mission="Inspect all.",
        system_prompt="Inspect.",
        workspace_ids=[ws.id for ws in workspaces],
        allowed_paths=[],
        execution_mode=ExecutionMode.DEEP_AGENT,
        status=AgentStatus.IDLE,
    )

    backend = build_deep_agent_backend(mission, lead)
    route_keys = list(backend.routes.keys())
    # All 4 workspaces must map to distinct, single-segment, wildcard-free routes
    assert len(route_keys) == 4
    assert len(set(route_keys)) == 4
    for key in route_keys:
        assert key.startswith("/") and key.endswith("/")
        segment = key.strip("/")
        assert "/" not in segment
        assert ".." not in segment
        for bad_char in ("*", "?", "[", "]"):
            assert bad_char not in segment

    specs = build_deep_agent_permission_specs(mission, lead)
    # Custom `**/secrets/**` must deny both root-level and nested secrets paths & dir entries
    deny_paths = specs[0]["paths"]
    assert "/secrets/**" in deny_paths
    assert "/**/secrets/**" in deny_paths
    assert "/secrets" in deny_paths
    assert "/**/secrets" in deny_paths
    assert "/*.secret" in deny_paths
    assert "/**/*.secret" in deny_paths

    # Allow-read paths must match the exact sanitized routes
    expected_allow = [f"{key}**" for key in route_keys]
    assert specs[1] == {"operations": ["read"], "paths": expected_allow, "mode": "allow"}
