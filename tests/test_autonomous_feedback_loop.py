"""Integration tests for v0.2 autonomous orchestrator_graph feedback loops, HITL spawns, and budget breakers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    AgentStatus,
    ApprovalAction,
    ApprovalDecision,
    MissionSpec,
    RepoTelemetry,
    RiskLevel,
    WorkOrder,
    WorkOrderStatus,
)
from agentteamgraph.graph.orchestrator_graph import build_mission_graph, mission_studio_graph
from agentteamgraph.graph.runtime import AgentTeamRuntime, open_checkpointer


def _make_local_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample_app"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "README.md").write_text("# Sample App\n\nClean Python service.\n", encoding="utf-8")
    (repo / "src" / "main.py").write_text("def run() -> str:\n    return 'ok'\n", encoding="utf-8")
    (repo / "tests" / "test_main.py").write_text("assert True\n", encoding="utf-8")
    return repo


@pytest.mark.asyncio
async def test_offline_demo_mission_converges_and_writes_report(tmp_path: Path) -> None:
    repo = _make_local_repo(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    init_res = await rt.init_mission(
        prompt="Audit sample_app architecture, tests, and release readiness.",
        workspace_paths=[str(repo)],
        preset="software_delivery",
        max_rounds=3,
    )
    mission_id = init_res["mission_id"]

    run_res = await rt.start_mission_run(
        mission_id=mission_id,
        instruction="Prioritize test and release checks.",
        dry_run=True,
    )
    assert run_res["status"] == "completed"
    assert len(run_res["feedbacks"]) == 3
    assert run_res["verdicts"][-1]["decision"] == "converge"
    assert run_res["report_path"] and Path(run_res["report_path"]).is_file()
    assert "# AgentTeamGraph Mission Report:" in Path(run_res["report_path"]).read_text(
        encoding="utf-8"
    )

    report = await rt.get_mission_report(mission_id, include_agent_feedbacks=True)
    assert report["mission_id"] == mission_id
    assert report["agent_count"] == 4
    assert len(report["rounds"]) == 1
    assert report["latest_verdict"]["decision"] == "converge"
    assert len(report["assignments"]) == 3
    assert report["markdown_report"].startswith("# AgentTeamGraph Mission Report:")


@pytest.mark.asyncio
async def test_write_spawn_triggers_hitl_interrupt_and_resume_approve_and_reject(
    tmp_path: Path,
) -> None:
    repo = _make_local_repo(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    # --- Path A: Approve write-capable spawn via Command(resume=...) ---
    init_a = await rt.init_mission(
        prompt="Prepare scoped refactor plan for sample_app.",
        workspace_paths=[str(repo)],
    )
    mission_id_a = init_a["mission_id"]
    root_id_a = init_a["root_agent"]["agent_id"]

    write_agent_a, needs_hitl = await rt.agent_manager.spawn_agent(
        mission_id=mission_id_a,
        parent_id=root_id_a,
        name="refactor_writer",
        role="Refactor Specialist",
        system_prompt="Draft refactor ExecPlan safely.",
        risk_ceiling=RiskLevel.WRITE_LOW,
    )
    assert needs_hitl is True
    assert write_agent_a.status == AgentStatus.PROPOSED

    start_a = await rt.start_mission_run(mission_id=mission_id_a, dry_run=True)
    assert start_a["status"] == "interrupted"
    tid_a = start_a["thread_id"]
    pending_a = await rt.get_pending_mission_approval(tid_a)
    assert pending_a is not None
    assert len(pending_a["pending_spawns"]) == 1
    assert pending_a["pending_spawns"][0]["agent_id"] == write_agent_a.agent_id

    resumed_a = await rt.resume_mission_run(
        thread_id=tid_a,
        decisions=[
            ApprovalDecision(
                work_order_id=write_agent_a.agent_id,
                action=ApprovalAction.APPROVE,
                reviewer_note="Approved write specialist",
            )
        ],
    )
    assert resumed_a["status"] == "completed"
    assert await rt.get_pending_mission_approval(tid_a) is None
    assert any(fb["agent_id"] == write_agent_a.agent_id for fb in resumed_a["feedbacks"])
    stored_a = await rt.app_store.get_agent(write_agent_a.agent_id)
    assert stored_a is not None
    assert stored_a.status == AgentStatus.COMPLETED

    # --- Path B: Omitted decision defaults fail-closed to REJECT ---
    init_b = await rt.init_mission(
        prompt="Prepare risky patch for sample_app.",
        workspace_paths=[str(repo)],
    )
    mission_id_b = init_b["mission_id"]
    root_id_b = init_b["root_agent"]["agent_id"]

    write_agent_b, _ = await rt.agent_manager.spawn_agent(
        mission_id=mission_id_b,
        parent_id=root_id_b,
        name="rejected_writer",
        role="Patcher",
        system_prompt="Attempt patch.",
        risk_ceiling=RiskLevel.WRITE_LOW,
    )
    start_b = await rt.start_mission_run(mission_id=mission_id_b, dry_run=True)
    assert start_b["status"] == "interrupted"

    # Passing empty decision list must fail-closed -> REJECT -> terminate spawn & write report
    resumed_b = await rt.resume_mission_run(thread_id=start_b["thread_id"], decisions=[])
    assert resumed_b["status"] == "completed"
    assert resumed_b["feedbacks"] == []
    stored_b = await rt.app_store.get_agent(write_agent_b.agent_id)
    assert stored_b is not None
    assert stored_b.status == AgentStatus.TERMINATED


@pytest.mark.asyncio
async def test_multi_round_feedback_convergence_and_dynamic_followup_spawn(tmp_path: Path) -> None:
    repo = _make_local_repo(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    init_res = await rt.init_mission(
        prompt="Verify sample_app over multiple refinement rounds.",
        workspace_paths=[str(repo)],
        max_rounds=3,
    )
    mission = await rt.app_store.get_mission(init_res["mission_id"])
    assert mission is not None
    root = await rt.app_store.get_agent(init_res["root_agent"]["agent_id"])
    assert root is not None

    followup_spec = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=root.agent_id,
        depth=1,
        name="followup_verifier",
        role="Follow-up Verifier",
        mission="Close round-1 verification gap",
        system_prompt="Verify edge cases.",
        workspace_ids=list(root.workspace_ids),
        allowed_paths=list(root.allowed_paths),
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
        risk_ceiling=RiskLevel.READ_ONLY,
    )

    class _TwoRoundRunner(PromptSubAgentRunner):
        async def run_assignment(
            self,
            *,
            mission: MissionSpec,
            agent: AgentSpec,
            assignment: AgentAssignment,
            telemetry: list[RepoTelemetry] | None = None,
            demo_mode: bool = False,
        ) -> AgentFeedback:
            if assignment.round_index == 1:
                return AgentFeedback(
                    assignment_id=assignment.assignment_id,
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    round_index=1,
                    status="blocked",
                    summary="Round 1 uncovered missing edge-case verification; requesting follow-up specialist.",
                    blockers=["Edge-case verification pending"],
                    proposed_subagents=[followup_spec],
                )
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="completed",
                summary=f"Round {assignment.round_index} verified all criteria cleanly.",
                key_findings=["All checks verified in round 2"],
            )

    async with open_checkpointer(tmp_path / "checkpoints.db") as checkpointer:
        graph = build_mission_graph(
            settings=settings,
            checkpointer=checkpointer,
            force_demo=True,
            artifacts_dir=tmp_path / "artifacts",
            runner=_TwoRoundRunner(policy=PolicyEngine()),
        )
        result = await graph.ainvoke(
            {
                "mission": mission,
                "thread_id": "thread_multi",
                "plan_id": "plan_multi",
                "round_index": 1,
                "demo_mode": True,
                "dry_run": True,
                "agents_by_id": {root.agent_id: root},
            },
            config={"configurable": {"thread_id": "thread_multi"}},
        )

    verdicts = result["verdicts"]
    assert [v.round_index for v in verdicts] == [1, 2]
    assert verdicts[0].decision == "spawn_and_iterate"
    assert verdicts[1].decision == "converge"
    assert followup_spec.agent_id in result["agents_by_id"]
    assert any(
        fb.agent_id == followup_spec.agent_id and fb.round_index == 2
        for fb in result["all_feedbacks"]
    )


@pytest.mark.asyncio
async def test_abort_budget_circuit_breaker_stops_at_max_rounds(tmp_path: Path) -> None:
    repo = _make_local_repo(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    init_res = await rt.init_mission(
        prompt="Run bounded loop that never clears blocker.",
        workspace_paths=[str(repo)],
        max_rounds=2,
    )
    mission = await rt.app_store.get_mission(init_res["mission_id"])
    assert mission is not None
    root = await rt.app_store.get_agent(init_res["root_agent"]["agent_id"])
    assert root is not None

    rounds_seen: list[int] = []

    class _AlwaysBlockedRunner(PromptSubAgentRunner):
        async def run_assignment(
            self,
            *,
            mission: MissionSpec,
            agent: AgentSpec,
            assignment: AgentAssignment,
            telemetry: list[RepoTelemetry] | None = None,
            demo_mode: bool = False,
        ) -> AgentFeedback:
            rounds_seen.append(assignment.round_index)
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="blocked",
                summary=f"Round {assignment.round_index} still blocked.",
                blockers=[f"Unresolved dependency in round {assignment.round_index}"],
            )

    async with open_checkpointer(tmp_path / "budget_checkpoints.db") as checkpointer:
        graph = build_mission_graph(
            settings=settings,
            checkpointer=checkpointer,
            force_demo=True,
            artifacts_dir=tmp_path / "artifacts",
            runner=_AlwaysBlockedRunner(policy=PolicyEngine()),
        )
        result = await graph.ainvoke(
            {
                "mission": mission,
                "thread_id": "thread_budget",
                "plan_id": "plan_budget",
                "round_index": 1,
                "demo_mode": True,
                "dry_run": True,
                "agents_by_id": {root.agent_id: root},
            },
            config={"configurable": {"thread_id": "thread_budget"}},
        )

    assert rounds_seen == [1, 2]
    verdicts = result["verdicts"]
    assert [v.decision for v in verdicts] == ["iterate", "abort_budget"]
    assert result["report_path"] and Path(result["report_path"]).is_file()


@pytest.mark.asyncio
async def test_work_order_hitl_dispatch_and_langgraph_json_export(tmp_path: Path) -> None:
    repo = _make_local_repo(tmp_path)
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    init_res = await rt.init_mission(
        prompt="Generate an executable plan artifact for sample_app.",
        workspace_paths=[str(repo)],
        max_rounds=2,
    )
    mission = await rt.app_store.get_mission(init_res["mission_id"])
    assert mission is not None
    root = await rt.app_store.get_agent(init_res["root_agent"]["agent_id"])
    assert root is not None

    class _ProposeWorkOrderRunner(PromptSubAgentRunner):
        async def run_assignment(
            self,
            *,
            mission: MissionSpec,
            agent: AgentSpec,
            assignment: AgentAssignment,
            telemetry: list[RepoTelemetry] | None = None,
            demo_mode: bool = False,
        ) -> AgentFeedback:
            wo = WorkOrder(
                track_id=mission.mission_id,
                repo_name=mission.workspaces[0].name,
                title="Export delivery ExecPlan",
                objective="Create step-by-step delivery ExecPlan markdown.",
                adapter_type=AdapterType.EXECPLAN_EXPORT,
                risk_level=RiskLevel.WRITE_LOW,
                agent_id=agent.agent_id,
                workspace_id=mission.workspaces[0].id,
            )
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="completed",
                summary="Proposed ExecPlan work order.",
                proposed_work_orders=[wo],
            )

    rt.prompt_runner = _ProposeWorkOrderRunner(policy=rt.policy_engine)

    start_res = await rt.start_mission_run(mission_id=mission.mission_id, dry_run=False)
    assert start_res["status"] == "interrupted"
    assert len(start_res["pending_approval"]["work_orders"]) == 1

    resumed = await rt.resume_mission_run(
        thread_id=start_res["thread_id"],
        decisions="approve_all",
    )
    assert resumed["status"] == "completed"
    assert len(resumed["dispatch_results"]) == 1
    assert resumed["dispatch_results"][0]["status"] == WorkOrderStatus.EXECUTED.value
    artifact = resumed["dispatch_results"][0]["artifact_path"]
    assert artifact and Path(artifact).is_file()

    # Verify langgraph.json registers mission_orchestrator alongside all 4 v0.1 graphs
    lg_json = json.loads(
        (Path(__file__).resolve().parents[1] / "langgraph.json").read_text(encoding="utf-8")
    )
    graphs: dict[str, Any] = lg_json["graphs"]
    assert "mission_orchestrator" in graphs
    assert (
        graphs["mission_orchestrator"]
        == "./src/agentteamgraph/graph/orchestrator_graph.py:mission_studio_graph"
    )
    assert {
        "solo_founder_ceo",
        "content_media_pack",
        "quant_research_pack",
        "opportunity_discovery_pack",
    }.issubset(graphs.keys())
    assert mission_studio_graph is not None


@pytest.mark.asyncio
async def test_empty_workspace_work_order_path_and_orphan_spawn_fail_closed(tmp_path: Path) -> None:
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    rt = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    # 1. Mission with NO mounted workspaces must fail closed on WorkOrders carrying path payloads
    init_res = await rt.init_mission(
        prompt="Zero-workspace mission proposing path-scoped work order.",
        workspace_paths=[],
        max_rounds=1,
    )
    mission_id = init_res["mission_id"]

    class _PathPayloadWorkOrderRunner(PromptSubAgentRunner):
        async def run_assignment(
            self,
            *,
            mission: MissionSpec,
            agent: AgentSpec,
            assignment: AgentAssignment,
            telemetry: list[RepoTelemetry] | None = None,
            demo_mode: bool = False,
        ) -> AgentFeedback:
            wo = WorkOrder(
                track_id=mission.mission_id,
                repo_name="unmounted",
                title="Write to arbitrary path",
                objective="Attempt writing outside any workspace.",
                adapter_type=AdapterType.EXECPLAN_EXPORT,
                risk_level=RiskLevel.WRITE_LOW,
                payload={"target_path": str(tmp_path / "escape.txt")},
                agent_id=agent.agent_id,
            )
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="completed",
                summary="Proposed path-bearing work order.",
                proposed_work_orders=[wo],
            )

    rt.prompt_runner = _PathPayloadWorkOrderRunner(policy=rt.policy_engine)
    started = await rt.start_mission_run(mission_id=mission_id, dry_run=False)
    assert started["status"] == "interrupted"

    resumed = await rt.resume_mission_run(thread_id=started["thread_id"], decisions="approve_all")
    assert resumed["status"] == "completed"
    assert len(resumed["dispatch_results"]) == 1
    assert resumed["dispatch_results"][0]["status"] == WorkOrderStatus.FAILED.value
    assert "No mounted workspace" in resumed["dispatch_results"][0]["summary"]

    # 2. Approving an orphan spawn whose parent is missing must fail closed (PolicyViolation)
    mission = await rt.app_store.get_mission(mission_id)
    assert mission is not None
    orphan_spawn = AgentSpec(
        mission_id=mission.mission_id,
        parent_id="agt_missing_parent",
        depth=1,
        name="orphan_writer",
        role="Orphan",
        mission="Should never be approved without valid parent",
        system_prompt="Orphan agent.",
        risk_ceiling=RiskLevel.WRITE_LOW,
        status=AgentStatus.PROPOSED,
    )
    async with open_checkpointer(tmp_path / "orphan_checkpoints.db") as checkpointer:
        graph = build_mission_graph(
            settings=settings,
            checkpointer=checkpointer,
            force_demo=True,
            artifacts_dir=tmp_path / "artifacts",
            policy=PolicyEngine(),
        )
        cfg = {"configurable": {"thread_id": "thread_orphan"}}
        from langgraph.types import Command

        # Route directly to hitl_approval_gate with an orphan spawn whose parent is absent
        paused = await graph.ainvoke(
            Command(
                goto="hitl_approval_gate",
                update={
                    "mission": mission,
                    "thread_id": "thread_orphan",
                    "plan_id": "plan_orphan",
                    "round_index": 1,
                    "demo_mode": True,
                    "dry_run": True,
                    "agents_by_id": {},
                    "pending_spawns": [orphan_spawn],
                },
            ),
            config=cfg,
        )
        assert paused is not None

        with pytest.raises(PolicyViolation, match="parent agent"):
            await graph.ainvoke(Command(resume="approve_all"), config=cfg)
