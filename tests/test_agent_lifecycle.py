"""Unit tests for v0.2 AgentManagerService lifecycle, preset_loader, and PromptSubAgentRunner."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from agentteamgraph.agents import (
    AgentManagerService,
    PromptSubAgentRunner,
    build_preset_agents,
    list_presets,
    load_preset,
)
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentAssignment,
    AgentSpec,
    AgentStatus,
    MissionSpec,
    RiskLevel,
)
from agentteamgraph.graph.runtime import AgentTeamRuntime
from agentteamgraph.scanners.local_scanner import LocalWorkspaceScanner
from agentteamgraph.storage.app_store import AppStore


def _create_sample_project(tmp_path: Path) -> Path:
    proj = tmp_path / "demo_service"
    (proj / "src" / "billing").mkdir(parents=True)
    (proj / "tests").mkdir(parents=True)
    (proj / "README.md").write_text("# Demo Service\n\nBilling API service.\n", encoding="utf-8")
    (proj / "src" / "billing" / "invoice.py").write_text(
        "def total(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (proj / "tests" / "test_invoice.py").write_text("assert True\n", encoding="utf-8")
    (proj / ".env").write_text("SECRET_KEY=do_not_read\n", encoding="utf-8")
    return proj


def test_preset_loader_lists_loads_and_builds_agents(tmp_path: Path) -> None:
    presets = list_presets()
    preset_ids = {p["preset_id"] for p in presets}
    assert {"solo_founder", "software_delivery", "research_team"}.issubset(preset_ids)

    sd = load_preset("software_delivery")
    assert sd["preset_id"] == "software_delivery"
    assert len(sd["default_agents"]) == 3

    mission = MissionSpec(
        title="Delivery Audit",
        raw_prompt="Audit delivery readiness",
        objective="Audit delivery readiness",
    )
    root = AgentSpec(
        mission_id=mission.mission_id,
        name="Tech Lead",
        role="Tech Lead",
        mission="Lead delivery audit",
        system_prompt="Lead safely.",
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT, AdapterType.GITHUB_ISSUE],
        risk_ceiling=RiskLevel.WRITE_LOW,
        status=AgentStatus.IDLE,
    )
    built = build_preset_agents("software_delivery", mission, root)
    assert len(built) == 3
    assert all(a.parent_id == root.agent_id for a in built)
    assert all(a.depth == 1 for a in built)
    assert all(a.risk_ceiling == RiskLevel.READ_ONLY for a in built)


@pytest.mark.asyncio
async def test_agent_manager_spawn_list_update_and_cascade_terminate(tmp_path: Path) -> None:
    proj = _create_sample_project(tmp_path)
    store = AppStore(tmp_path / "app.db")
    await store.initialize()
    manager = AgentManagerService(store, policy=PolicyEngine())

    # 1. Init mission with software_delivery preset -> root + 3 read-only preset agents
    mission, root = await manager.init_mission(
        prompt="Audit billing service architecture and test coverage",
        workspace_paths=[str(proj)],
        preset="software_delivery",
        demo=True,
    )
    initial_agents = await manager.list_agents(mission_id=mission.mission_id)
    assert len(initial_agents) == 4
    assert root.depth == 0
    assert root.status == AgentStatus.IDLE
    assert sum(1 for a in initial_agents if a.depth == 1 and a.status == AgentStatus.IDLE) == 3

    # 2. Spawn read-only specialist -> auto-approved (requires_hitl=False, status=IDLE)
    ro_spec, ro_hitl = await manager.spawn_agent(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        name="security_reviewer",
        role="Security Reviewer",
        system_prompt="Inspect src/billing for auth issues.",
        allowed_paths=[str(proj / "src")],
        risk_ceiling=RiskLevel.READ_ONLY,
    )
    assert ro_hitl is False
    assert ro_spec.status == AgentStatus.IDLE
    assert ro_spec.depth == 1

    # 3. Spawn write-capable specialist -> HITL required (requires_hitl=True, status=PROPOSED)
    wr_spec, wr_hitl = await manager.spawn_agent(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        name="patch_author",
        role="Patch Author",
        system_prompt="Draft patch ExecPlan for billing fixes.",
        allowed_paths=[str(proj / "src")],
        risk_ceiling=RiskLevel.WRITE_LOW,
    )
    assert wr_hitl is True
    assert wr_spec.status == AgentStatus.PROPOSED

    # Cannot bypass HITL by promoting PROPOSED write agent via update_agent
    with pytest.raises(PolicyViolation, match="PROPOSED"):
        await manager.update_agent(wr_spec.agent_id, status=AgentStatus.IDLE)
    with pytest.raises(PolicyViolation, match="PROPOSED"):
        await manager.update_agent(wr_spec.agent_id, status=AgentStatus.RUNNING)
    still_proposed = await store.get_agent(wr_spec.agent_id)
    assert still_proposed is not None
    assert still_proposed.status == AgentStatus.PROPOSED

    # 4. Escalation attempts rejected via PolicyEngine
    with pytest.raises(PolicyViolation, match="Risk escalation"):
        await manager.spawn_agent(
            mission_id=mission.mission_id,
            parent_id=root.agent_id,
            name="dangerous_writer",
            role="Admin",
            system_prompt="Modify everything.",
            risk_ceiling=RiskLevel.WRITE_HIGH,
        )

    with pytest.raises(PolicyViolation, match="traversal|denied glob"):
        await manager.spawn_agent(
            mission_id=mission.mission_id,
            parent_id=root.agent_id,
            name="env_snoop",
            role="Snooper",
            system_prompt="Read secrets.",
            allowed_paths=[str(proj / ".env")],
        )

    # 5. Spawn depth-2 grandchild under ro_spec
    grandchild, gc_hitl = await manager.spawn_agent(
        mission_id=mission.mission_id,
        parent_id=ro_spec.agent_id,
        name="invoice_checker",
        role="Invoice Auditor",
        system_prompt="Inspect src/billing/invoice.py.",
        allowed_paths=[str(proj / "src" / "billing")],
        risk_ceiling=RiskLevel.READ_ONLY,
    )
    assert gc_hitl is False
    assert grandchild.depth == 2
    assert grandchild.parent_id == ro_spec.agent_id

    # Verify nested org tree structure
    tree = await manager.get_agent_tree(mission.mission_id)
    assert len(tree) == 1
    assert tree[0]["agent_id"] == root.agent_id
    ro_node = next(c for c in tree[0]["children"] if c["agent_id"] == ro_spec.agent_id)
    assert [c["agent_id"] for c in ro_node["children"]] == [grandchild.agent_id]

    # 6. Update agent: narrowing path & changing prompt succeeds; widening path fails
    updated_ro = await manager.update_agent(
        ro_spec.agent_id,
        system_prompt="Focus strictly on src/billing.",
        allowed_paths=[str(proj / "src" / "billing")],
        timeout_seconds=120,
    )
    assert updated_ro.timeout_seconds == 120
    assert updated_ro.allowed_paths == [str(proj / "src" / "billing")]

    with pytest.raises(PolicyViolation, match="exceeds existing allowed_paths"):
        await manager.update_agent(
            ro_spec.agent_id,
            allowed_paths=[str(proj / "tests")],
        )

    # 7. Cascade termination marks both ro_spec and grandchild TERMINATED
    terminated = await manager.terminate_agent(
        ro_spec.agent_id,
        reason="Audit branch superseded",
        cascade=True,
    )
    assert {a.agent_id for a in terminated} == {ro_spec.agent_id, grandchild.agent_id}
    assert all(a.status == AgentStatus.TERMINATED for a in terminated)
    assert all(a.termination_reason == "Audit branch superseded" for a in terminated)

    # Terminated agent cannot be reactivated via update_agent
    with pytest.raises(PolicyViolation, match="reactivate terminated"):
        await manager.update_agent(ro_spec.agent_id, status=AgentStatus.IDLE)

    # Non-cascade termination only terminates the single target
    single_term = await manager.terminate_agent(
        wr_spec.agent_id,
        reason="Single stop",
        cascade=False,
    )
    assert [a.agent_id for a in single_term] == [wr_spec.agent_id]


@pytest.mark.asyncio
async def test_prompt_runner_sandbox_offline_and_timeout(tmp_path: Path) -> None:
    proj = _create_sample_project(tmp_path)
    store = AppStore(tmp_path / "app.db")
    await store.initialize()
    policy = PolicyEngine()
    manager = AgentManagerService(store, policy=policy)

    mission, root = await manager.init_mission(
        prompt="Inspect billing module",
        workspace_paths=[str(proj)],
        demo=True,
    )
    agent, _ = await manager.spawn_agent(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        name="billing_inspector",
        role="Code Inspector",
        system_prompt="Inspect src/billing safely.",
        allowed_paths=[str(proj / "src")],
        timeout_seconds=10,
    )

    telemetry = await LocalWorkspaceScanner().scan_workspaces(mission.workspaces)
    runner = PromptSubAgentRunner(router=None, policy=policy)

    # Valid scoped assignment executes offline and cites safe evidence without leaking `.env`
    good_asg = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=agent.agent_id,
        round_index=1,
        title="Inspect billing code",
        instruction="Check invoice calculation logic.",
        focus_paths=[str(proj / "src" / "billing" / "invoice.py")],
        acceptance_criteria=["Verify invoice.py has deterministic return type"],
    )
    fb = await runner.run_assignment(
        mission=mission,
        agent=agent,
        assignment=good_asg,
        telemetry=telemetry,
        demo_mode=True,
    )
    assert fb.status == "completed"
    assert any("demo_service" in f for f in fb.key_findings)
    assert all(".env" not in p.lower() for p in fb.evidence_paths)

    # Out-of-scope focus_path rejected by PolicyEngine before execution
    bad_asg = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=agent.agent_id,
        round_index=1,
        title="Illegal read",
        instruction="Read .env",
        focus_paths=[str(proj / ".env")],
    )
    with pytest.raises(PolicyViolation, match="denied glob"):
        await runner.run_assignment(
            mission=mission, agent=agent, assignment=bad_asg, telemetry=telemetry, demo_mode=True
        )

    # Hard timeout enforcement via asyncio.wait_for
    class _SlowRunner(PromptSubAgentRunner):
        async def _execute_assignment(self, **kwargs: Any) -> Any:
            await asyncio.sleep(2.0)
            raise AssertionError("Should have timed out")

    slow_runner = _SlowRunner(router=None, policy=policy)
    fast_timeout_agent = agent.model_copy(update={"timeout_seconds": 10})

    # Monkeypatch wait_for to use a short timeout to keep tests snappy
    orig_wait_for = asyncio.wait_for

    async def _fast_wait_for(coro: Any, timeout: float | None = None) -> Any:
        assert timeout == 10.0
        return await orig_wait_for(coro, timeout=0.05)

    monkey = pytest.MonkeyPatch()
    monkey.setattr(asyncio, "wait_for", _fast_wait_for)
    try:
        timed_out_fb = await slow_runner.run_assignment(
            mission=mission,
            agent=fast_timeout_agent,
            assignment=good_asg,
            telemetry=telemetry,
            demo_mode=True,
        )
    finally:
        monkey.undo()

    assert timed_out_fb.status == "failed"
    assert "timed out" in timed_out_fb.summary.lower()
    assert any("timeout_seconds=10" in b for b in timed_out_fb.blockers)


@pytest.mark.asyncio
async def test_runtime_init_mission_and_assign_task_end_to_end(tmp_path: Path) -> None:
    proj = _create_sample_project(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    init_res = await rt.init_mission(
        prompt="Audit billing service",
        workspace_paths=[str(proj)],
        preset="research_team",
    )
    assert init_res["mission_id"].startswith("msn_")
    assert init_res["thread_id"].startswith("thread_")
    assert len(init_res["agents"]) == 4  # root + 3 research_team agents

    specialist_id = next(a["agent_id"] for a in init_res["agents"] if a["depth"] == 1)
    assign_res = await rt.assign_task(
        agent_id=specialist_id,
        title="Collect billing evidence",
        instruction="Catalog files and test status.",
        acceptance_criteria=["Cite files in src/billing"],
    )
    assert assign_res["feedback"]["status"] == "completed"
    assert assign_res["agent_status"] == AgentStatus.IDLE.value

    stored = await rt.app_store.list_assignments(agent_id=specialist_id)
    assert len(stored) == 1
    assert stored[0]["feedback"]["summary"] == assign_res["feedback"]["summary"]

    # PROPOSED write-capable agent cannot be executed directly via assign_task (prevents HITL bypass)
    root_id = init_res["root_agent"]["agent_id"]
    proposed_writer, needs_hitl = await rt.agent_manager.spawn_agent(
        mission_id=init_res["mission_id"],
        parent_id=root_id,
        name="unapproved_writer",
        role="Writer",
        system_prompt="Write patch.",
        risk_ceiling=RiskLevel.WRITE_LOW,
    )
    assert needs_hitl is True
    assert proposed_writer.status == AgentStatus.PROPOSED

    with pytest.raises(PolicyViolation, match="Cannot assign task"):
        await rt.assign_task(
            agent_id=proposed_writer.agent_id,
            title="Bypass attempt",
            instruction="Run without HITL approval.",
        )

    persisted_writer = await rt.app_store.get_agent(proposed_writer.agent_id)
    assert persisted_writer is not None
    assert persisted_writer.status == AgentStatus.PROPOSED
    assert await rt.app_store.list_assignments(agent_id=proposed_writer.agent_id) == []


@pytest.mark.asyncio
async def test_prompt_runner_filters_cache_dirs_and_runs_cli_agent_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentteamgraph.adapters.cli_agent import CliExecutionOutcome
    from agentteamgraph.agents import prompt_runner as pr_mod
    from agentteamgraph.core.schemas import ExecutionMode, WorkspaceMount

    proj = _create_sample_project(tmp_path)
    for cache_dir in (".mypy_cache", ".pytest_cache", ".ruff_cache", ".uv-cache", ".venv"):
        (proj / cache_dir).mkdir(exist_ok=True)
        (proj / cache_dir / "junk.txt").write_text("cache", encoding="utf-8")

    ws = WorkspaceMount(name="demo_service", root_path=str(proj))
    mission = MissionSpec(
        title="CLI Subagent Audit",
        raw_prompt="Inspect demo_service via local Codex CLI.",
        objective="Inspect demo_service via local Codex CLI.",
        workspaces=[ws],
    )
    agent = AgentSpec(
        mission_id=mission.mission_id,
        parent_id="agt_root",
        depth=1,
        name="codex_reader",
        role="Codex Code Auditor",
        mission="Audit demo_service",
        system_prompt="Audit demo_service read-only.",
        workspace_ids=[ws.id],
        allowed_paths=[str(proj)],
        risk_ceiling=RiskLevel.WRITE_LOW,
        execution_mode=ExecutionMode.CLI_AGENT,
        status=AgentStatus.IDLE,
    )
    assignment = AgentAssignment(
        mission_id=mission.mission_id,
        agent_id=agent.agent_id,
        title="Inspect billing module",
        instruction="Verify invoice.py and tests.",
        dry_run=False,
    )

    runner = PromptSubAgentRunner(policy=PolicyEngine(), artifacts_dir=tmp_path / "artifacts")

    # 1. Cache directories must never crowd out real source files in collected evidence.
    evidence = runner._collect_safe_evidence_paths(
        scoped_workspaces=[ws],
        agent=agent,
        assignment=assignment,
        telemetry=[],
    )
    assert all(
        bad not in item
        for item in evidence
        for bad in (".mypy_cache", ".pytest_cache", ".ruff_cache", ".uv-cache", ".venv")
    )
    assert any("README.md" in item or "src" in item for item in evidence)

    # 2. Live CLI_AGENT run clamps read-only workspace to READ_ONLY sandbox & strips denied paths.
    seen: dict[str, Any] = {}

    async def fake_run_cli_prompt(**kwargs: Any) -> CliExecutionOutcome:
        seen.update(kwargs)
        return CliExecutionOutcome(
            ok=True,
            returncode=0,
            final_message=(
                '{"status":"completed","summary":"Verified billing invoice helper.",'
                '"key_findings":["total() adds a and b cleanly."],'
                f'"evidence_paths":["{(proj / "src" / "billing" / "invoice.py").as_posix()}","demo_service/.env"],'
                '"blockers":[],"needs_human_input":false,"human_question":""}'
            ),
        )

    monkeypatch.setattr(pr_mod, "run_cli_agent_prompt", fake_run_cli_prompt)

    feedback = await runner.run_assignment(
        mission=mission,
        agent=agent,
        assignment=assignment,
        telemetry=[],
        demo_mode=False,
    )
    assert seen["risk_level"] == RiskLevel.READ_ONLY
    assert seen["output_schema_file"] is not None
    assert feedback.status == "completed"
    assert feedback.summary == "Verified billing invoice helper."
    assert feedback.key_findings == ["total() adds a and b cleanly."]
    assert "demo_service/src/billing/invoice.py" in feedback.evidence_paths
    assert all(".env" not in p for p in feedback.evidence_paths)
