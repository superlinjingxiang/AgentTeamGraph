"""Unit tests for v0.2 PolicyEngine, PromptCompiler, MissionSpec, msgpack serde, and AppStore CRUD."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.prompt_compiler import compile_mission_manifest
from agentteamgraph.core.schemas import (
    AdaptersConfig,
    AdapterType,
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    AgentStatus,
    EvaluationVerdict,
    ExecutionBudget,
    ExecutionMode,
    GitHubConfig,
    MissionSpec,
    PortfolioConfig,
    RepoRef,
    RevenueGoal,
    RiskLevel,
    TrackConfig,
    WorkOrder,
    WorkspaceAccessMode,
    WorkspaceMount,
)
from agentteamgraph.graph.runtime import _ALLOWED_MSGPACK_MODULES
from agentteamgraph.storage.app_store import AppStore


def _make_workspace_and_mission(
    tmp_path: Path,
    *,
    access_mode: WorkspaceAccessMode = WorkspaceAccessMode.READ_ONLY,
    max_tree_depth: int = 2,
    max_spawned_agents: int = 4,
    denied_globs: list[str] | None = None,
) -> tuple[Path, WorkspaceMount, MissionSpec, AgentSpec]:
    repo_root = tmp_path / "repo"
    (repo_root / "src" / "api").mkdir(parents=True)
    (repo_root / "tests").mkdir(parents=True)
    (repo_root / "src" / "api" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (repo_root / "tests" / "test_app.py").write_text("assert True\n", encoding="utf-8")
    (repo_root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo_root / ".local").mkdir()
    (repo_root / ".local" / "app.db").write_text("db", encoding="utf-8")
    (repo_root / ".git").mkdir()
    (repo_root / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    ws_kwargs: dict[str, Any] = {
        "name": "repo",
        "root_path": str(repo_root),
        "access_mode": access_mode,
    }
    if denied_globs is not None:
        ws_kwargs["denied_globs"] = denied_globs
    ws = WorkspaceMount(**ws_kwargs)

    mission = MissionSpec(
        title="Audit Repo",
        raw_prompt="Inspect architecture and test coverage",
        objective="Inspect architecture and test coverage",
        workspaces=[ws],
        budget=ExecutionBudget(
            max_rounds=3,
            max_spawned_agents=max_spawned_agents,
            max_tree_depth=max_tree_depth,
        ),
    )

    parent = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=None,
        depth=0,
        name="Executive Lead",
        role="Tech Lead",
        mission="Coordinate repo inspection",
        system_prompt="Coordinate specialist agents safely.",
        workspace_ids=[ws.id],
        allowed_paths=[str(repo_root)],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT, AdapterType.GITHUB_ISSUE],
        allowed_local_tools=["pytest_runner"],
        allowed_mcp_servers=["docs_mcp"],
        risk_ceiling=RiskLevel.WRITE_LOW,
        status=AgentStatus.IDLE,
    )
    return repo_root, ws, mission, parent


def _make_child(
    mission: MissionSpec,
    parent: AgentSpec,
    *,
    name: str = "QA Specialist",
    depth: int | None = None,
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY,
    workspace_ids: list[str] | None = None,
    allowed_paths: list[str] | None = None,
    allowed_adapters: list[AdapterType] | None = None,
    allowed_local_tools: list[str] | None = None,
    allowed_mcp_servers: list[str] | None = None,
) -> AgentSpec:
    return AgentSpec(
        mission_id=mission.mission_id,
        parent_id=parent.agent_id,
        depth=parent.depth + 1 if depth is None else depth,
        name=name,
        role="Specialist",
        mission="Inspect scoped files",
        system_prompt="Return evidence-backed findings.",
        workspace_ids=list(parent.workspace_ids) if workspace_ids is None else workspace_ids,
        allowed_paths=list(parent.allowed_paths) if allowed_paths is None else allowed_paths,
        allowed_adapters=(
            [AdapterType.EXECPLAN_EXPORT] if allowed_adapters is None else allowed_adapters
        ),
        allowed_local_tools=[] if allowed_local_tools is None else allowed_local_tools,
        allowed_mcp_servers=[] if allowed_mcp_servers is None else allowed_mcp_servers,
        risk_ceiling=risk_ceiling,
    )


def _create_link_or_junction(link_path: Path, target_dir: Path) -> bool:
    """Create a directory symlink if permitted, or an NTFS junction on Windows as fallback."""
    try:
        link_path.symlink_to(target_dir, target_is_directory=True)
        return True
    except OSError:
        if os.name == "nt":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            return res.returncode == 0
        return False


# ---------------------------------------------------------------------------
# Path sandboxing, traversal, symlinks, and denied globs
# ---------------------------------------------------------------------------


def test_path_traversal_and_outside_root_rejected(tmp_path: Path) -> None:
    repo_root, ws, _, _ = _make_workspace_and_mission(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("top secret", encoding="utf-8")

    engine = PolicyEngine()
    # Valid relative & absolute paths inside workspace pass
    assert (
        engine.resolve_workspace_path("src/api/app.py", ws)
        == (repo_root / "src" / "api" / "app.py").resolve()
    )
    assert engine.resolve_workspace_path(repo_root / "tests", ws) == (repo_root / "tests").resolve()

    # Relative `..` traversal escaping workspace
    with pytest.raises(PolicyViolation, match="traversal"):
        engine.resolve_workspace_path("../outside.txt", ws)

    with pytest.raises(PolicyViolation, match="traversal"):
        engine.resolve_workspace_path("src/../../outside.txt", ws)

    # Explicit `..` segment even when staying inside workspace is rejected
    with pytest.raises(PolicyViolation, match="traversal"):
        engine.resolve_workspace_path("src/api/../api/app.py", ws)

    # Absolute path outside workspace root
    with pytest.raises(PolicyViolation, match="outside workspace"):
        engine.resolve_workspace_path(outside, ws)


def test_symlink_escape_outside_root_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root, ws, _, _ = _make_workspace_and_mission(tmp_path)
    outside_dir = tmp_path / "outside_secrets"
    outside_dir.mkdir()
    (outside_dir / "token.txt").write_text("leaked", encoding="utf-8")

    engine = PolicyEngine()
    escape_link = repo_root / "escape_link"
    created = _create_link_or_junction(escape_link, outside_dir)
    assert created, "Expected either symlink or NTFS junction creation to succeed"

    with pytest.raises(PolicyViolation, match="outside workspace|Symlink escape"):
        engine.resolve_workspace_path(escape_link / "token.txt", ws)

    with pytest.raises(PolicyViolation, match="outside workspace|Symlink escape"):
        engine.resolve_workspace_path("escape_link", ws)

    # Also verify dangling symlink detection via os.readlink path
    fake_link = repo_root / "dangling_link"
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: self == fake_link,
    )
    monkeypatch.setattr(
        os,
        "readlink",
        lambda p: str(tmp_path / "nonexistent_outside_target"),
    )
    with pytest.raises(PolicyViolation, match="Symlink escape"):
        engine.resolve_workspace_path("dangling_link", ws)


@pytest.mark.parametrize(
    "blocked_rel",
    [
        ".env",
        ".env.local",
        "src/.env.production",
        ".ENV",
        ".local",
        ".local/app.db",
        ".local/artifacts/brief.md",
        ".git",
        ".git/config",
        ".git/objects/ab/cd",
        "server.pem",
        "certs/prod/server.pem",
        "id.key",
        "keys/signing.key",
    ],
)
def test_denied_globs_unconditionally_blocked(tmp_path: Path, blocked_rel: str) -> None:
    # Even if WorkspaceMount.denied_globs is explicitly emptied, sensitive patterns remain denied.
    _, ws, _, _ = _make_workspace_and_mission(tmp_path, denied_globs=[])
    engine = PolicyEngine()

    with pytest.raises(PolicyViolation, match="denied glob"):
        engine.resolve_workspace_path(blocked_rel, ws)


# ---------------------------------------------------------------------------
# Monotonic permission attenuation: validate_spawn & validate_update
# ---------------------------------------------------------------------------


def test_spawn_depth_and_agent_count_budget_caps(tmp_path: Path) -> None:
    _, _, mission, root = _make_workspace_and_mission(
        tmp_path, max_tree_depth=2, max_spawned_agents=3
    )
    engine = PolicyEngine()

    child_d1 = _make_child(mission, root, name="Level1", depth=1)
    engine.validate_spawn(mission, root, child_d1, active_agents=[root])

    # Depth jump (skipping a level) rejected
    bad_jump = _make_child(mission, root, name="Jump", depth=2)
    with pytest.raises(PolicyViolation, match="depth"):
        engine.validate_spawn(mission, root, bad_jump, active_agents=[root])

    # Depth exceeding max_tree_depth (parent at depth=2 -> child at depth=3 > 2)
    depth2_parent = child_d1.model_copy(
        update={"depth": 2, "status": AgentStatus.IDLE, "agent_id": "agt_d2"}
    )
    depth3_child = _make_child(mission, depth2_parent, name="TooDeep", depth=3)
    with pytest.raises(PolicyViolation, match="max_tree_depth"):
        engine.validate_spawn(mission, depth2_parent, depth3_child, active_agents=[root])

    # Active agent count cap enforced (3 live agents reaches max_spawned_agents=3)
    live_a = child_d1.model_copy(update={"agent_id": "agt_a", "status": AgentStatus.IDLE})
    live_b = child_d1.model_copy(update={"agent_id": "agt_b", "status": AgentStatus.RUNNING})
    with pytest.raises(PolicyViolation, match="max_spawned_agents"):
        engine.validate_spawn(mission, root, child_d1, active_agents=[root, live_a, live_b])

    # Terminated agents do NOT consume active budget
    term_b = live_b.model_copy(update={"status": AgentStatus.TERMINATED})
    engine.validate_spawn(mission, root, child_d1, active_agents=[root, live_a, term_b])


def test_spawn_rejects_risk_adapter_tool_mcp_workspace_and_path_escalation(tmp_path: Path) -> None:
    repo_root, ws, mission, root = _make_workspace_and_mission(tmp_path)
    other_root = tmp_path / "other_repo"
    other_root.mkdir()
    other_ws = WorkspaceMount(name="other_repo", root_path=str(other_root))
    mission = mission.model_copy(update={"workspaces": [ws, other_ws]})
    engine = PolicyEngine()

    # Risk escalation: WRITE_LOW parent cannot spawn WRITE_HIGH child
    high_risk_child = _make_child(mission, root, risk_ceiling=RiskLevel.WRITE_HIGH)
    with pytest.raises(PolicyViolation, match="Risk escalation"):
        engine.validate_spawn(mission, root, high_risk_child, active_agents=[root])

    # READ_ONLY parent cannot spawn WRITE_LOW child
    ro_parent = _make_child(mission, root, risk_ceiling=RiskLevel.READ_ONLY)
    ro_parent = ro_parent.model_copy(update={"status": AgentStatus.IDLE})
    write_grandchild = _make_child(mission, ro_parent, risk_ceiling=RiskLevel.WRITE_LOW)
    with pytest.raises(PolicyViolation, match="Risk escalation"):
        engine.validate_spawn(mission, ro_parent, write_grandchild, active_agents=[root, ro_parent])

    # Adapter escalation (CLI_AGENT not in parent)
    bad_adapter = _make_child(mission, root, allowed_adapters=[AdapterType.CLI_AGENT])
    with pytest.raises(PolicyViolation, match="Adapter escalation"):
        engine.validate_spawn(mission, root, bad_adapter, active_agents=[root])

    # Local tool escalation
    bad_tool = _make_child(mission, root, allowed_local_tools=["rm_rf_tool"])
    with pytest.raises(PolicyViolation, match="Local tool escalation"):
        engine.validate_spawn(mission, root, bad_tool, active_agents=[root])

    # MCP server escalation
    bad_mcp = _make_child(mission, root, allowed_mcp_servers=["prod_db_mcp"])
    with pytest.raises(PolicyViolation, match="MCP server escalation"):
        engine.validate_spawn(mission, root, bad_mcp, active_agents=[root])

    # Workspace escalation (other_ws not granted to root)
    bad_ws = _make_child(
        mission, root, workspace_ids=[ws.id, other_ws.id], allowed_paths=[str(repo_root)]
    )
    with pytest.raises(PolicyViolation, match="Workspace escalation"):
        engine.validate_spawn(mission, root, bad_ws, active_agents=[root])

    # Path attenuation: parent restricted to `src` cannot spawn child on `tests` or full root
    src_parent = _make_child(
        mission,
        root,
        allowed_paths=[str(repo_root / "src")],
    ).model_copy(update={"status": AgentStatus.IDLE})

    valid_grandchild = _make_child(
        mission,
        src_parent,
        allowed_paths=[str(repo_root / "src" / "api")],
    )
    engine.validate_spawn(mission, src_parent, valid_grandchild, active_agents=[root, src_parent])

    sibling_escape = _make_child(
        mission,
        src_parent,
        allowed_paths=[str(repo_root / "tests")],
    )
    with pytest.raises(PolicyViolation, match="exceeds parent allowed_paths"):
        engine.validate_spawn(mission, src_parent, sibling_escape, active_agents=[root, src_parent])

    widening_empty = _make_child(mission, src_parent, allowed_paths=[])
    with pytest.raises(PolicyViolation, match="widen access"):
        engine.validate_spawn(mission, src_parent, widening_empty, active_agents=[root, src_parent])


def test_validate_update_forbids_privilege_escalation_and_allows_narrowing(tmp_path: Path) -> None:
    repo_root, _, mission, root = _make_workspace_and_mission(tmp_path)
    engine = PolicyEngine()

    existing = _make_child(
        mission,
        root,
        risk_ceiling=RiskLevel.READ_ONLY,
        allowed_paths=[str(repo_root / "src")],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
        allowed_local_tools=["pytest_runner"],
    ).model_copy(update={"status": AgentStatus.IDLE})

    # Narrowing scope and redirecting prompt is allowed
    narrowed = existing.model_copy(
        update={
            "system_prompt": "Focus strictly on src/api error handling.",
            "allowed_paths": [str(repo_root / "src" / "api")],
            "allowed_local_tools": [],
        }
    )
    engine.validate_update(mission, root, existing, narrowed)

    # Risk escalation rejected even though parent has WRITE_LOW
    with pytest.raises(PolicyViolation, match="Privilege escalation"):
        engine.validate_update(
            mission,
            root,
            existing,
            existing.model_copy(update={"risk_ceiling": RiskLevel.WRITE_LOW}),
        )

    # Adapter escalation rejected even though parent has GITHUB_ISSUE
    with pytest.raises(PolicyViolation, match="Adapter escalation"):
        engine.validate_update(
            mission,
            root,
            existing,
            existing.model_copy(
                update={"allowed_adapters": [AdapterType.EXECPLAN_EXPORT, AdapterType.GITHUB_ISSUE]}
            ),
        )

    # Path widening rejected
    with pytest.raises(PolicyViolation, match="exceeds existing allowed_paths"):
        engine.validate_update(
            mission,
            root,
            existing,
            existing.model_copy(update={"allowed_paths": [str(repo_root / "tests")]}),
        )

    # Reactivating terminated agent rejected
    terminated = existing.model_copy(update={"status": AgentStatus.TERMINATED})
    with pytest.raises(PolicyViolation, match="reactivate terminated"):
        engine.validate_update(
            mission,
            root,
            terminated,
            terminated.model_copy(update={"status": AgentStatus.RUNNING}),
        )

    # Activating a PROPOSED agent via update is rejected (prevents HITL bypass)
    proposed = existing.model_copy(
        update={"status": AgentStatus.PROPOSED, "risk_ceiling": RiskLevel.WRITE_LOW}
    )
    for illegal_status in (AgentStatus.IDLE, AgentStatus.RUNNING, AgentStatus.BLOCKED):
        with pytest.raises(PolicyViolation, match="PROPOSED"):
            engine.validate_update(
                mission,
                root,
                proposed,
                proposed.model_copy(update={"status": illegal_status}),
            )
    # Keeping PROPOSED (e.g. prompt refinement) or terminating PROPOSED is allowed
    engine.validate_update(
        mission, root, proposed, proposed.model_copy(update={"system_prompt": "Refined prompt."})
    )
    engine.validate_update(
        mission, root, proposed, proposed.model_copy(update={"status": AgentStatus.TERMINATED})
    )

    # Bypassing WAITING_HITL via update is rejected
    waiting = existing.model_copy(update={"status": AgentStatus.WAITING_HITL})
    with pytest.raises(PolicyViolation, match="WAITING_HITL"):
        engine.validate_update(
            mission, root, waiting, waiting.model_copy(update={"status": AgentStatus.RUNNING})
        )

    # validate_assignment rejects PROPOSED, TERMINATED, and WAITING_HITL even with no focus_paths
    for blocked_status in (
        AgentStatus.PROPOSED,
        AgentStatus.TERMINATED,
        AgentStatus.WAITING_HITL,
    ):
        blocked_agent = existing.model_copy(update={"status": blocked_status})
        asg = AgentAssignment(
            mission_id=mission.mission_id,
            agent_id=blocked_agent.agent_id,
            title="Attempted direct dispatch",
            instruction="Do work without approval",
        )
        with pytest.raises(PolicyViolation, match="Cannot assign task"):
            engine.validate_assignment(mission, blocked_agent, asg)


def test_requires_hitl_for_spawn_read_only_vs_write_and_guardrail_hook(tmp_path: Path) -> None:
    _, ws_ro, mission_ro, root_ro = _make_workspace_and_mission(
        tmp_path, access_mode=WorkspaceAccessMode.READ_ONLY
    )
    engine = PolicyEngine()

    # Read-only agent on READ_ONLY workspace with EXECPLAN_EXPORT -> auto-approved (False)
    ro_agent = _make_child(
        mission_ro,
        root_ro,
        risk_ceiling=RiskLevel.READ_ONLY,
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
    )
    assert engine.requires_hitl_for_spawn(ro_agent, mission_ro) is False

    # WRITE_LOW agent -> requires HITL (True)
    write_low_agent = _make_child(mission_ro, root_ro, risk_ceiling=RiskLevel.WRITE_LOW)
    assert engine.requires_hitl_for_spawn(write_low_agent, mission_ro) is True

    # External write adapter (GITHUB_ISSUE) even with READ_ONLY -> requires HITL (True)
    gh_agent = _make_child(
        mission_ro,
        root_ro,
        risk_ceiling=RiskLevel.READ_ONLY,
        allowed_adapters=[AdapterType.GITHUB_ISSUE],
    )
    assert engine.requires_hitl_for_spawn(gh_agent, mission_ro) is True

    # READ_WRITE workspace -> requires HITL (True) even for READ_ONLY risk_ceiling
    ws_rw = ws_ro.model_copy(update={"access_mode": WorkspaceAccessMode.READ_WRITE})
    mission_rw = mission_ro.model_copy(update={"workspaces": [ws_rw]})
    assert engine.requires_hitl_for_spawn(ro_agent, mission_rw) is True

    # Pluggable GuardrailHook integration
    class _BlockProdDeployHook:
        @property
        def name(self) -> str:
            return "block_prod_deploy"

        def validate_work_orders(
            self,
            work_orders: list[WorkOrder],
            *,
            mission: MissionSpec | None = None,
            agent: AgentSpec | None = None,
        ) -> list[WorkOrder]:
            for wo in work_orders:
                if "deploy_prod" in wo.title.lower():
                    raise PolicyViolation("Production deploy blocked by guardrail hook.")
            return work_orders

    engine.register_guardrail(_BlockProdDeployHook())
    bad_wo = WorkOrder(
        track_id="delivery",
        repo_name="repo",
        title="Run deploy_prod immediately",
        objective="Push to production",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        risk_level=RiskLevel.READ_ONLY,
        agent_id=ro_agent.agent_id,
        workspace_id=ws_ro.id,
    )
    with pytest.raises(PolicyViolation, match="Production deploy blocked"):
        engine.validate_work_orders([bad_wo], mission=mission_ro, agent=ro_agent)


# ---------------------------------------------------------------------------
# Prompt compiler, MissionSpec.from_portfolio, and msgpack allowlist
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compile_mission_manifest_offline_and_live_router(tmp_path: Path) -> None:
    proj_a = tmp_path / "service_a"
    proj_b = tmp_path / "service_b"
    proj_a.mkdir()
    proj_b.mkdir()

    # Offline fallback when router=None (also deduplicates repeated path)
    mission, root = await compile_mission_manifest(
        "Audit API security and test coverage across both services.",
        [str(proj_a), str(proj_b), str(proj_a)],
        executive_role="Principal Security Lead",
        preset="software_delivery",
        max_rounds=4,
        router=None,
        demo=True,
    )

    assert mission.preset == "software_delivery"
    assert mission.executive_role == "Principal Security Lead"
    assert mission.budget.max_rounds == 4
    assert len(mission.workspaces) == 2
    assert all(ws.access_mode == WorkspaceAccessMode.READ_ONLY for ws in mission.workspaces)
    assert root.depth == 0
    assert root.parent_id is None
    assert root.mission_id == mission.mission_id
    assert root.status == AgentStatus.IDLE
    assert root.workspace_ids == [ws.id for ws in mission.workspaces]
    assert root.allowed_paths == [ws.root_path for ws in mission.workspaces]

    # Verify router.structured_invoke path when a live router is supplied
    called = False

    class _FakeLiveRouter(ModelRouter):
        @property
        def is_demo(self) -> bool:
            return False

        async def structured_invoke(self, **kwargs: Any) -> Any:
            nonlocal called
            called = True
            schema_cls = kwargs["schema"]
            return schema_cls(
                title="Custom LLM Compiled Title",
                executive_role="Ignored Because Explicit",
                objective="Deep audit of service_a",
                success_criteria=["Verify auth middleware"],
                policy_rules=["Never read secrets"],
                executive_name="Security Orchestrator",
                executive_system_prompt="Lead the security audit.",
                output_contract="Structured JSON summary.",
            )

    mission_live, root_live = await compile_mission_manifest(
        "Deep audit of service_a",
        [str(proj_a)],
        executive_role="Explicit Chief Auditor",
        router=_FakeLiveRouter(settings=RuntimeSettings(atg_mode="demo")),
        demo=False,
    )
    assert called is True
    assert mission_live.title == "Custom LLM Compiled Title"
    assert mission_live.executive_role == "Explicit Chief Auditor"
    assert root_live.name == "Security Orchestrator"


def test_mission_from_portfolio_and_msgpack_roundtrip(tmp_path: Path) -> None:
    portfolio = PortfolioConfig(
        founder_name="Indie Builder",
        weekly_hours_budget=18.0,
        north_star=RevenueGoal(
            target_monthly_revenue=30000.0,
            current_monthly_revenue=5000.0,
            currency="CNY",
        ),
        github=GitHubConfig(owner="demo-user"),
        tracks=[
            TrackConfig(
                id="quant_lab",
                name="Quant Lab",
                pack="quant_research",
                repos=[RepoRef(name="quant-core", source="local", local_path=str(tmp_path))],
            )
        ],
        adapters=AdaptersConfig(),
    )
    mission = MissionSpec.from_portfolio(portfolio)
    assert mission.preset == "solo_founder"
    assert mission.metadata["north_star"]["target_monthly_revenue"] == 30000.0
    assert len(mission.workspaces) == 1
    assert mission.workspaces[0].name == "quant-core"

    # Verify WorkOrder backward compatibility + new optional fields
    wo_default = WorkOrder(track_id="t1", repo_name="r1", title="Test", objective="Obj")
    assert wo_default.agent_id == ""
    assert wo_default.workspace_id == ""

    # Verify all new v0.2 models serialize & deserialize cleanly via LangGraph JsonPlusSerializer
    serde = JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_MSGPACK_MODULES)
    agent = AgentSpec(
        mission_id=mission.mission_id,
        name="Reviewer",
        role="Code Reviewer",
        mission="Review",
        system_prompt="Review safely.",
        execution_mode=ExecutionMode.LANGGRAPH_PROMPT,
    )
    verdict = EvaluationVerdict(
        round_index=1,
        decision="converge",
        summary="All criteria satisfied.",
    )
    for obj in (mission, agent, verdict):
        type_tag, blob = serde.dumps_typed(obj)
        restored = serde.loads_typed((type_tag, blob))
        assert restored == obj


# ---------------------------------------------------------------------------
# AppStore v0.2 CRUD persistence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_app_store_v02_crud_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    store = AppStore(db_path)
    await store.initialize()

    mission, root = await compile_mission_manifest(
        "Review billing module and generate test report.",
        [str(tmp_path)],
        preset="software_delivery",
        demo=True,
    )

    # 1. Mission CRUD
    await store.save_mission(mission, thread_id="thread_001", status="active")
    loaded_mission = await store.get_mission(mission.mission_id)
    assert loaded_mission == mission

    # Upsert status update preserves mission data
    await store.save_mission(mission, status="completed")
    assert len(await store.list_missions(status="completed")) == 1
    assert len(await store.list_missions(status="active")) == 0

    # 2. Managed Agent CRUD
    await store.save_agent(root)
    child = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        depth=1,
        name="QA Agent",
        role="QA Engineer",
        mission="Verify billing tests",
        system_prompt="Inspect pytest suite.",
        workspace_ids=root.workspace_ids,
        allowed_paths=root.allowed_paths,
        risk_ceiling=RiskLevel.READ_ONLY,
        status=AgentStatus.IDLE,
    )
    await store.save_agent(child)

    loaded_child = await store.get_agent(child.agent_id)
    assert loaded_child is not None
    assert loaded_child.name == "QA Agent"

    all_agents = await store.list_agents(mission_id=mission.mission_id)
    assert [a.agent_id for a in all_agents] == [root.agent_id, child.agent_id]
    assert len(await store.list_agents(mission_id=mission.mission_id, parent_id=root.agent_id)) == 1

    updated = await store.update_agent_status(
        child.agent_id,
        AgentStatus.TERMINATED,
        termination_reason="Task complete",
    )
    assert updated is not None
    assert updated.status == AgentStatus.TERMINATED
    assert updated.termination_reason == "Task complete"
    refetched = await store.get_agent(child.agent_id)
    assert refetched is not None
    assert refetched.status == AgentStatus.TERMINATED
    assert refetched.termination_reason == "Task complete"
    assert len(await store.list_agents(status=AgentStatus.TERMINATED)) == 1

    # 3. Assignment & Feedback CRUD
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=child.agent_id,
        round_index=1,
        title="Inspect billing tests",
        instruction="Check test coverage in billing module.",
        acceptance_criteria=["List untested edge cases"],
    )
    await store.save_assignment(assignment)
    pending_rows = await store.list_assignments(mission_id=mission.mission_id, round_index=1)
    assert len(pending_rows) == 1
    assert pending_rows[0]["status"] == "running"
    assert pending_rows[0]["feedback"] is None

    feedback = AgentFeedback(
        assignment_id=assignment.assignment_id,
        agent_id=child.agent_id,
        agent_name=child.name,
        round_index=1,
        status="completed",
        summary="Found 2 missing edge-case tests.",
        key_findings=["Missing refund idempotency test"],
        evidence_paths=["tests/test_billing.py"],
    )
    await store.update_assignment_feedback(assignment.assignment_id, feedback)
    finished_rows = await store.list_assignments(agent_id=child.agent_id)
    assert len(finished_rows) == 1
    assert finished_rows[0]["status"] == "completed"
    assert finished_rows[0]["feedback"]["summary"] == "Found 2 missing edge-case tests."
    assert finished_rows[0]["finished_at"] is not None

    # 4. Mission Round Verdict CRUD
    verdict_r1 = EvaluationVerdict(
        round_index=1,
        decision="iterate",
        summary="Need deeper validation on edge cases.",
        remaining_gaps=["Verify webhook signature check"],
    )
    verdict_r2 = EvaluationVerdict(
        round_index=2,
        decision="converge",
        summary="All billing audit criteria met.",
        completed_criteria=["Verify webhook signature check"],
    )
    rnd1_id = await store.save_mission_round(mission.mission_id, "thread_001", verdict_r1)
    rnd2_id = await store.save_mission_round(mission.mission_id, "thread_001", verdict_r2)
    assert rnd1_id.startswith("rnd_")
    assert rnd2_id.startswith("rnd_")

    rounds = await store.list_mission_rounds(mission.mission_id)
    assert [r.round_index for r in rounds] == [1, 2]
    assert rounds[1].decision == "converge"
