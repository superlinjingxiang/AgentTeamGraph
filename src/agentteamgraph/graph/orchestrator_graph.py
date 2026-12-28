"""AgentTeamGraph v0.2 autonomous executive control-plane LangGraph StateGraph.

Built strictly on native LangGraph primitives (`StateGraph`, `Command`, `Send`, `interrupt`,
and `AsyncSqliteSaver`) without deprecated `langgraph-supervisor`.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Literal, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel, Field

from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.agents.deep_runner import DeepAgentTeamLeadRunner
from agentteamgraph.agents.preset_loader import build_preset_agents
from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.prompt_compiler import compile_mission_manifest
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    AgentStatus,
    ApprovalAction,
    ApprovalDecision,
    DispatchResult,
    EvaluationVerdict,
    ExecutionMode,
    ExecutivePlan,
    MissionSpec,
    PortfolioConfig,
    RepoRef,
    RepoTelemetry,
    RevenueGoal,
    RiskLevel,
    TrackConfig,
    WorkOrder,
    WorkOrderStatus,
    new_id,
    utc_now_iso,
)
from agentteamgraph.graph.state import MissionGraphState
from agentteamgraph.presets.solo_founder.guardrails import enforce_quant_safety_guardrail
from agentteamgraph.scanners.local_scanner import LocalWorkspaceScanner

_SEND_SUPPORTS_TIMEOUT: bool = "timeout" in inspect.signature(Send.__init__).parameters
_WORK_ORDER_PATH_KEYS: tuple[str, ...] = ("target_path", "working_dir", "output_path")


class _EvaluatorLLMVerdict(BaseModel):
    decision: Literal[
        "converge",
        "iterate",
        "spawn_and_iterate",
        "escalate_hitl",
        "abort_budget",
    ]
    summary: str
    completed_criteria: list[str] = Field(default_factory=list)
    remaining_gaps: list[str] = Field(default_factory=list)


def _make_send(node: str, arg: Any, *, timeout_seconds: int) -> Send:
    if _SEND_SUPPORTS_TIMEOUT:
        return Send(node, arg, timeout=float(timeout_seconds))
    return Send(node, arg)


def _portfolio_for_mission(mission: MissionSpec) -> PortfolioConfig:
    """Create a compatible PortfolioConfig adapter bridge from a MissionSpec."""
    raw_ns = mission.metadata.get("north_star")
    north_star = (
        RevenueGoal.model_validate(raw_ns)
        if isinstance(raw_ns, dict)
        else RevenueGoal(target_monthly_revenue=1.0, current_monthly_revenue=0.0, currency="USD")
    )
    repos = [
        RepoRef(
            name=ws.name,
            source="local",
            local_path=ws.root_path,
            role=ws.description,
        )
        for ws in mission.workspaces
    ]
    tracks = [
        TrackConfig(
            id=mission.mission_id,
            name=mission.title,
            pack="opportunity_discovery",
            repos=repos,
        )
    ]
    return PortfolioConfig(
        founder_name=mission.executive_role,
        north_star=north_star,
        tracks=tracks,
        adapters=mission.adapters.model_copy(deep=True),
    )


def _find_root_agent(agents_by_id: dict[str, AgentSpec]) -> AgentSpec | None:
    roots = [a for a in agents_by_id.values() if a.parent_id is None and a.depth == 0]
    if roots:
        return roots[0]
    if agents_by_id:
        return sorted(agents_by_id.values(), key=lambda a: (a.depth, a.created_at))[0]
    return None


def _normalize_mission_resume(
    raw_resume: Any,
    pending_spawns: list[AgentSpec],
    work_orders: list[WorkOrder],
) -> tuple[dict[str, ApprovalDecision], dict[str, ApprovalDecision]]:
    """Normalize Command(resume=...) payloads with strict fail-closed REJECT defaults."""
    spawn_decisions: dict[str, ApprovalDecision] = {}
    order_decisions: dict[str, ApprovalDecision] = {}

    if raw_resume == "approve_all":
        for sp in pending_spawns:
            spawn_decisions[sp.agent_id] = ApprovalDecision(
                work_order_id=sp.agent_id,
                action=ApprovalAction.APPROVE,
                reviewer_note="Approved all",
            )
        for wo in work_orders:
            order_decisions[wo.id] = ApprovalDecision(
                work_order_id=wo.id,
                action=ApprovalAction.APPROVE,
                reviewer_note="Approved all",
            )
        return spawn_decisions, order_decisions

    if raw_resume == "reject_all":
        for sp in pending_spawns:
            spawn_decisions[sp.agent_id] = ApprovalDecision(
                work_order_id=sp.agent_id,
                action=ApprovalAction.REJECT,
                reviewer_note="Rejected all",
            )
        for wo in work_orders:
            order_decisions[wo.id] = ApprovalDecision(
                work_order_id=wo.id,
                action=ApprovalAction.REJECT,
                reviewer_note="Rejected all",
            )
        return spawn_decisions, order_decisions

    raw_items: list[Any] = []
    if isinstance(raw_resume, dict):
        if "action" in raw_resume and "decisions" not in raw_resume:
            act = ApprovalAction(raw_resume["action"])
            note = str(raw_resume.get("reviewer_note", ""))
            for sp in pending_spawns:
                spawn_decisions[sp.agent_id] = ApprovalDecision(
                    work_order_id=sp.agent_id, action=act, reviewer_note=note
                )
            for wo in work_orders:
                order_decisions[wo.id] = ApprovalDecision(
                    work_order_id=wo.id, action=act, reviewer_note=note
                )
            return spawn_decisions, order_decisions
        if isinstance(raw_resume.get("decisions"), list):
            raw_items.extend(raw_resume["decisions"])
        if isinstance(raw_resume.get("spawn_decisions"), list):
            raw_items.extend(raw_resume["spawn_decisions"])
    elif isinstance(raw_resume, list):
        raw_items = raw_resume

    parsed: dict[str, ApprovalDecision] = {}
    for entry in raw_items:
        dec = (
            entry if isinstance(entry, ApprovalDecision) else ApprovalDecision.model_validate(entry)
        )
        parsed[dec.work_order_id] = dec

    for sp in pending_spawns:
        spawn_decisions[sp.agent_id] = parsed.get(
            sp.agent_id,
            ApprovalDecision(
                work_order_id=sp.agent_id,
                action=ApprovalAction.REJECT,
                reviewer_note="Not explicitly approved; fail-closed default.",
            ),
        )

    for wo in work_orders:
        order_decisions[wo.id] = parsed.get(
            wo.id,
            ApprovalDecision(
                work_order_id=wo.id,
                action=ApprovalAction.REJECT,
                reviewer_note="Not explicitly approved; fail-closed default.",
            ),
        )

    return spawn_decisions, order_decisions


def _render_mission_report(
    *,
    mission: MissionSpec,
    plan_id: str,
    agents_by_id: dict[str, AgentSpec],
    verdicts: list[EvaluationVerdict],
    feedbacks: list[AgentFeedback],
    work_orders: list[WorkOrder],
    dispatch_results: list[DispatchResult],
) -> str:
    latest_verdict = verdicts[-1] if verdicts else None
    lines = [
        f"# AgentTeamGraph Mission Report: {mission.title}",
        "",
        f"- **Mission ID**: `{mission.mission_id}`",
        f"- **Plan ID**: `{plan_id}`",
        f"- **Executive Role**: {mission.executive_role}",
        f"- **Preset**: `{mission.preset or 'custom'}`",
        f"- **Final Decision**: `{latest_verdict.decision if latest_verdict else 'converge'}`",
        f"- **Objective**: {mission.objective}",
        "",
        "## Mounted Workspaces",
        "",
    ]
    if mission.workspaces:
        for ws in mission.workspaces:
            lines.append(f"- `{ws.name}` (`{ws.id}`, `{ws.access_mode.value}`): `{ws.root_path}`")
    else:
        lines.append("- *(No local workspaces mounted)*")

    lines.extend(["", "## Managed Agent Organization", ""])
    ordered_agents = sorted(
        agents_by_id.values(), key=lambda a: (a.depth, a.parent_id or "", a.name)
    )
    for agent in ordered_agents:
        indent = "  " * agent.depth
        lines.append(
            f"{indent}- **{agent.name}** (`{agent.agent_id}`, role=`{agent.role}`, "
            f"risk=`{agent.risk_ceiling.value}`, status=`{agent.status.value}`)"
        )

    lines.extend(["", "## Round Verdicts", ""])
    for verdict in verdicts:
        lines.append(f"- **Round {verdict.round_index}** (`{verdict.decision}`): {verdict.summary}")
        if verdict.remaining_gaps:
            lines.append(f"  - Remaining gaps: {'; '.join(verdict.remaining_gaps)}")

    lines.extend(["", "## Specialist Feedback & Evidence", ""])
    if feedbacks:
        for fb in feedbacks:
            lines.append(f"### Round {fb.round_index} — {fb.agent_name} (`{fb.status}`)")
            lines.append(fb.summary)
            if fb.key_findings:
                lines.append("- **Findings**:")
                for finding in fb.key_findings:
                    lines.append(f"  - {finding}")
            if fb.evidence_paths:
                lines.append("- **Evidence**: " + ", ".join(f"`{p}`" for p in fb.evidence_paths))
            if fb.blockers:
                lines.append("- **Blockers**: " + "; ".join(fb.blockers))
            lines.append("")
    else:
        lines.append("- *(No specialist feedback recorded)*")

    if work_orders:
        lines.extend(["", "## Work Orders & Dispatches", ""])
        res_map = {r.work_order_id: r for r in dispatch_results}
        for wo in work_orders:
            res = res_map.get(wo.id)
            extra = ""
            if res and res.artifact_path:
                extra = f" -> `{res.artifact_path}`"
            lines.append(
                f"- `{wo.id}` [{wo.adapter_type.value}] **{wo.title}** (`{wo.status.value}`){extra}"
            )

    return "\n".join(lines).strip() + "\n"


def build_mission_graph(
    *,
    settings: RuntimeSettings | None = None,
    checkpointer: Any = None,
    force_demo: bool = False,
    artifacts_dir: Path | None = None,
    runner: PromptSubAgentRunner | None = None,
    deep_runner: DeepAgentTeamLeadRunner | None = None,
    policy: PolicyEngine | None = None,
) -> Any:
    """Compile the v0.2 autonomous mission control-plane LangGraph StateGraph."""
    cfg_settings = settings or RuntimeSettings()
    router = ModelRouter(settings=cfg_settings, force_demo=force_demo)
    policy_engine = policy or PolicyEngine()
    subagent_runner = runner or PromptSubAgentRunner(router=router, policy=policy_engine)
    team_lead_runner = deep_runner or DeepAgentTeamLeadRunner(
        router=getattr(subagent_runner, "router", None) or router,
        policy=policy_engine,
        fallback_runner=subagent_runner,
    )
    scanner = LocalWorkspaceScanner()
    adapter_registry = AdapterRegistry(settings=cfg_settings)
    out_artifacts_dir = artifacts_dir or cfg_settings.artifacts_dir()

    async def compile_mission_manifest_node(state: MissionGraphState) -> dict[str, Any]:
        demo_mode = bool(state.get("demo_mode", force_demo))
        mission = state.get("mission")
        agents_by_id = dict(state.get("agents_by_id") or {})

        if mission is None:
            mission, root_agent = await compile_mission_manifest(
                state.get("instruction") or "Audit mounted workspace and summarize findings.",
                [],
                router=router,
                demo=demo_mode,
            )
            agents_by_id[root_agent.agent_id] = root_agent
        elif _find_root_agent(agents_by_id) is None:
            _, compiled_root = await compile_mission_manifest(
                mission.raw_prompt,
                [ws.root_path for ws in mission.workspaces],
                executive_role=mission.executive_role,
                preset=mission.preset,
                max_rounds=mission.budget.max_rounds,
                router=router,
                demo=True,
            )
            root_agent = compiled_root.model_copy(
                update={
                    "mission_id": mission.mission_id,
                    "workspace_ids": [ws.id for ws in mission.workspaces],
                    "allowed_paths": [ws.root_path for ws in mission.workspaces],
                }
            )
            agents_by_id[root_agent.agent_id] = root_agent

        root = _find_root_agent(agents_by_id)
        # If a preset is configured and no specialist sub-agents exist yet, materialize preset agents.
        non_root = [a for a in agents_by_id.values() if a.depth > 0]
        pending_spawns = list(state.get("pending_spawns") or [])
        if mission.preset and root is not None and not non_root and not pending_spawns:
            try:
                preset_agents = build_preset_agents(mission.preset, mission, root)
                for candidate in preset_agents:
                    policy_engine.validate_spawn(
                        mission, root, candidate, list(agents_by_id.values())
                    )
                    if policy_engine.requires_hitl_for_spawn(candidate, mission):
                        pending_spawns.append(
                            candidate.model_copy(update={"status": AgentStatus.PROPOSED})
                        )
                    else:
                        active_spec = candidate.model_copy(update={"status": AgentStatus.IDLE})
                        agents_by_id[active_spec.agent_id] = active_spec
            except (FileNotFoundError, ValueError, PolicyViolation):
                pass

        return {
            "mission": mission,
            "thread_id": state.get("thread_id") or new_id("thread"),
            "plan_id": state.get("plan_id") or new_id("plan"),
            "round_index": int(state.get("round_index", 1)),
            "demo_mode": demo_mode,
            "dry_run": bool(state.get("dry_run", demo_mode)),
            "agents_by_id": agents_by_id,
            "pending_spawns": pending_spawns,
            "node_trace": [
                f"compile_mission_manifest: mission `{mission.mission_id}` ready with "
                f"{len(agents_by_id)} agent(s)"
            ],
        }

    async def scan_workspaces_node(state: MissionGraphState) -> dict[str, Any]:
        existing = state.get("telemetry")
        if existing:
            return {
                "telemetry": existing,
                "node_trace": [f"scan_workspaces: reused {len(existing)} telemetry record(s)"],
            }
        mission = state["mission"]
        if not mission.workspaces:
            return {
                "telemetry": [],
                "node_trace": ["scan_workspaces: no local workspaces mounted"],
            }
        telemetry = await scanner.scan_workspaces(mission.workspaces)
        return {
            "telemetry": telemetry,
            "node_trace": [f"scan_workspaces: scanned {len(telemetry)} workspace(s)"],
        }

    async def executive_orchestrator_node(
        state: MissionGraphState,
    ) -> Command[Literal["execute_subagent", "hitl_approval_gate", "executive_report_writer"]]:
        mission = state["mission"]
        round_index = int(state.get("round_index", 1))
        agents_by_id = dict(state.get("agents_by_id") or {})
        root = _find_root_agent(agents_by_id)
        telemetry = list(state.get("telemetry") or [])
        instruction = state.get("instruction", "")

        # 1. Validate & classify pending_spawns (auto-approve READ_ONLY; gate write spawns via HITL).
        pending_raw = list(state.get("pending_spawns") or [])
        # Also pick up any PROPOSED agents sitting in agents_by_id not yet approved.
        seen_pending_ids = {sp.agent_id for sp in pending_raw}
        for existing_agent in agents_by_id.values():
            if (
                existing_agent.status == AgentStatus.PROPOSED
                and existing_agent.depth > 0
                and existing_agent.agent_id not in seen_pending_ids
            ):
                pending_raw.append(existing_agent)
                seen_pending_ids.add(existing_agent.agent_id)

        hitl_spawns: list[AgentSpec] = []
        updated_agents: dict[str, AgentSpec] = {}
        spawn_notes: list[str] = []

        for candidate in pending_raw:
            parent = agents_by_id.get(candidate.parent_id) if candidate.parent_id else root
            if parent is None:
                continue
            normalized_candidate = candidate.model_copy(
                update={
                    "mission_id": mission.mission_id,
                    "parent_id": parent.agent_id,
                    "depth": candidate.depth if candidate.depth > 0 else parent.depth + 1,
                }
            )
            # Exclude candidate itself from active_agents if already stored as PROPOSED.
            others = [
                a
                for aid, a in {**agents_by_id, **updated_agents}.items()
                if aid != normalized_candidate.agent_id
            ]
            try:
                policy_engine.validate_spawn(mission, parent, normalized_candidate, others)
            except PolicyViolation as exc:
                rejected_spec = normalized_candidate.model_copy(
                    update={
                        "status": AgentStatus.TERMINATED,
                        "termination_reason": f"PolicyViolation: {exc}",
                        "updated_at": utc_now_iso(),
                    }
                )
                updated_agents[rejected_spec.agent_id] = rejected_spec
                spawn_notes.append(f"denied `{normalized_candidate.name}` ({exc})")
                continue

            if policy_engine.requires_hitl_for_spawn(normalized_candidate, mission):
                proposed = normalized_candidate.model_copy(
                    update={"status": AgentStatus.PROPOSED, "updated_at": utc_now_iso()}
                )
                updated_agents[proposed.agent_id] = proposed
                hitl_spawns.append(proposed)
            else:
                activated = normalized_candidate.model_copy(
                    update={"status": AgentStatus.IDLE, "updated_at": utc_now_iso()}
                )
                updated_agents[activated.agent_id] = activated
                spawn_notes.append(f"auto-approved `{activated.name}`")

        if hitl_spawns:
            return Command(
                update={
                    "agents_by_id": updated_agents,
                    "pending_spawns": hitl_spawns,
                    "node_trace": [
                        f"executive_orchestrator: routing {len(hitl_spawns)} write-capable spawn(s) "
                        "to hitl_approval_gate"
                    ],
                },
                goto="hitl_approval_gate",
            )

        merged_agents = {**agents_by_id, **updated_agents}

        # 2. Enforce round budget hard ceiling before dispatching another round.
        if round_index > mission.budget.max_rounds:
            verdict = EvaluationVerdict(
                round_index=mission.budget.max_rounds,
                decision="abort_budget",
                summary=f"Stopped: round {round_index} exceeds max_rounds={mission.budget.max_rounds}.",
                remaining_gaps=["Max autonomous rounds reached before full convergence."],
            )
            return Command(
                update={
                    "agents_by_id": updated_agents,
                    "pending_spawns": [],
                    "verdicts": [verdict],
                    "node_trace": [
                        f"executive_orchestrator: max_rounds={mission.budget.max_rounds} exceeded; aborting"
                    ],
                },
                goto="executive_report_writer",
            )

        # 3. Ensure at least one runnable specialist sub-agent exists.
        runnable_specialists = [
            a
            for a in merged_agents.values()
            if a.depth > 0 and a.status in {AgentStatus.IDLE, AgentStatus.BLOCKED}
        ]
        if not runnable_specialists and root is not None:
            default_specialist = AgentSpec(
                mission_id=mission.mission_id,
                parent_id=root.agent_id,
                depth=root.depth + 1,
                name="workspace_analyst",
                role="Workspace Analyst",
                mission=f"Inspect mounted workspaces for mission `{mission.title}`.",
                system_prompt=(
                    f"You are the Workspace Analyst for `{mission.title}`. "
                    "Inspect mounted workspaces within allowed paths and report evidence-backed findings."
                ),
                workspace_ids=list(root.workspace_ids),
                allowed_paths=list(root.allowed_paths),
                allowed_adapters=[AdapterType.EXECPLAN_EXPORT],
                risk_ceiling=RiskLevel.READ_ONLY,
                status=AgentStatus.IDLE,
                created_by=root.agent_id,
            )
            try:
                policy_engine.validate_spawn(
                    mission, root, default_specialist, list(merged_agents.values())
                )
                updated_agents[default_specialist.agent_id] = default_specialist
                merged_agents[default_specialist.agent_id] = default_specialist
                runnable_specialists.append(default_specialist)
            except PolicyViolation:
                pass

        # 4. Build or reuse current-round AgentAssignment batch.
        preplanned = [
            a
            for a in (state.get("active_assignments") or [])
            if a.round_index == round_index and a.agent_id in merged_agents
        ]
        batch: list[AgentAssignment] = []
        if preplanned:
            batch = preplanned[: mission.budget.max_concurrent_agents]
        else:
            targets = runnable_specialists[: mission.budget.max_concurrent_agents]
            if not targets and root is not None:
                targets = [root]

            latest_verdict = state["verdicts"][-1] if state.get("verdicts") else None
            gap_note = (
                f" Address remaining gaps: {'; '.join(latest_verdict.remaining_gaps)}."
                if latest_verdict and latest_verdict.remaining_gaps
                else ""
            )
            extra_instr = f" Focus: {instruction}." if instruction else ""

            for target_agent in targets:
                batch.append(
                    AgentAssignment(
                        mission_id=mission.mission_id,
                        agent_id=target_agent.agent_id,
                        round_index=round_index,
                        title=f"Round {round_index}: {target_agent.role} inspection",
                        instruction=(
                            f"Execute your `{target_agent.role}` mandate for `{mission.title}`: "
                            f"{mission.objective}.{extra_instr}{gap_note}"
                        ),
                        acceptance_criteria=list(mission.success_criteria),
                        dry_run=bool(state.get("dry_run", True)),
                    )
                )

        if not batch:
            return Command(
                update={
                    "agents_by_id": updated_agents,
                    "pending_spawns": [],
                    "node_trace": [
                        "executive_orchestrator: no eligible agents to assign; writing report"
                    ],
                },
                goto="executive_report_writer",
            )

        sends: list[Send] = []
        demo_mode = bool(state.get("demo_mode", force_demo))
        for asg in batch:
            agent_spec = merged_agents[asg.agent_id]
            running_spec = agent_spec.model_copy(
                update={"status": AgentStatus.RUNNING, "updated_at": utc_now_iso()}
            )
            updated_agents[running_spec.agent_id] = running_spec
            sends.append(
                _make_send(
                    "execute_subagent",
                    {
                        "mission": mission,
                        "agent": running_spec,
                        "assignment": asg,
                        "telemetry": telemetry,
                        "demo_mode": demo_mode,
                    },
                    timeout_seconds=running_spec.timeout_seconds,
                )
            )

        note_suffix = f" ({'; '.join(spawn_notes)})" if spawn_notes else ""
        return Command(
            update={
                "agents_by_id": updated_agents,
                "active_assignments": batch,
                "pending_spawns": [],
                "node_trace": [
                    f"executive_orchestrator: round {round_index} fanned out {len(sends)} "
                    f"sub-agent task(s){note_suffix}"
                ],
            },
            goto=cast(Any, sends),
        )

    async def execute_subagent_node(payload: Any) -> dict[str, Any]:
        mission: MissionSpec = payload["mission"]
        agent: AgentSpec = payload["agent"]
        assignment: AgentAssignment = payload["assignment"]
        telemetry: list[RepoTelemetry] = payload.get("telemetry", [])
        demo_mode: bool = bool(payload.get("demo_mode", force_demo))

        if agent.execution_mode == ExecutionMode.DEEP_AGENT:
            feedback = await team_lead_runner.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=demo_mode,
            )
        else:
            feedback = await subagent_runner.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=demo_mode,
            )

        next_status = (
            AgentStatus.IDLE
            if feedback.status == "completed"
            else (AgentStatus.BLOCKED if feedback.status == "blocked" else AgentStatus.FAILED)
        )
        updated_agent = agent.model_copy(
            update={"status": next_status, "updated_at": utc_now_iso()}
        )
        return {
            "all_feedbacks": [feedback],
            "agents_by_id": {updated_agent.agent_id: updated_agent},
            "node_trace": [
                f"execute_subagent[{agent.name}]: round {assignment.round_index} -> {feedback.status}"
            ],
        }

    async def feedback_evaluator_node(
        state: MissionGraphState,
    ) -> Command[
        Literal["executive_orchestrator", "hitl_approval_gate", "executive_report_writer"]
    ]:
        mission = state["mission"]
        round_index = int(state.get("round_index", 1))
        demo_mode = bool(state.get("demo_mode", force_demo))
        agents_by_id = dict(state.get("agents_by_id") or {})

        # Filter current-round feedback cleanly for deterministic AsyncSqliteSaver checkpoint replay.
        round_feedbacks = [
            f for f in (state.get("all_feedbacks") or []) if f.round_index == round_index
        ]

        # Collect newly proposed work orders that have not yet been tracked in state["work_orders"].
        existing_orders = list(state.get("work_orders") or [])
        existing_order_ids = {wo.id for wo in existing_orders}
        new_orders: list[WorkOrder] = []
        for fb in round_feedbacks:
            for wo in fb.proposed_work_orders:
                if wo.id not in existing_order_ids:
                    new_orders.append(
                        wo.model_copy(
                            update={
                                "status": WorkOrderStatus.AWAITING_APPROVAL,
                                "agent_id": wo.agent_id or fb.agent_id,
                            }
                        )
                    )
                    existing_order_ids.add(wo.id)

        all_orders = [*existing_orders, *new_orders]
        awaiting_orders = [
            wo for wo in all_orders if wo.status == WorkOrderStatus.AWAITING_APPROVAL
        ]

        # Collect proposed follow-up sub-agents not yet spawned in agents_by_id.
        proposed_subagents: list[AgentSpec] = []
        for fb in round_feedbacks:
            for sp in fb.proposed_subagents:
                if sp.agent_id not in agents_by_id:
                    proposed_subagents.append(sp)

        blockers = [b for fb in round_feedbacks for b in fb.blockers]
        needs_human = [fb.human_question for fb in round_feedbacks if fb.needs_human_input]
        failed_or_blocked = [fb for fb in round_feedbacks if fb.status in {"blocked", "failed"}]

        # Determine heuristic verdict first (also serves as deterministic offline fallback).
        if awaiting_orders:
            fallback_verdict = _EvaluatorLLMVerdict(
                decision="escalate_hitl",
                summary=(
                    f"Round {round_index} proposed {len(awaiting_orders)} WorkOrder(s) "
                    "requiring explicit HITL approval."
                ),
                completed_criteria=[],
                remaining_gaps=[f"Approve or reject {len(awaiting_orders)} pending WorkOrder(s)."],
            )
        elif proposed_subagents:
            if round_index < mission.budget.max_rounds:
                fallback_verdict = _EvaluatorLLMVerdict(
                    decision="spawn_and_iterate",
                    summary=(
                        f"Round {round_index} proposed {len(proposed_subagents)} specialist "
                        f"sub-agent(s); continuing to round {round_index + 1}."
                    ),
                    remaining_gaps=blockers
                    or [f"Execute follow-up specialist round {round_index + 1}."],
                )
            else:
                fallback_verdict = _EvaluatorLLMVerdict(
                    decision="abort_budget",
                    summary=(
                        f"Round {round_index} reached max_rounds={mission.budget.max_rounds} "
                        "with pending specialist follow-ups unresolved."
                    ),
                    remaining_gaps=blockers
                    or ["Follow-up sub-agents could not run within round budget."],
                )
        elif failed_or_blocked or blockers or needs_human:
            gaps = [*blockers, *needs_human] or [
                f"{len(failed_or_blocked)} agent(s) did not complete cleanly in round {round_index}."
            ]
            if round_index < mission.budget.max_rounds:
                fallback_verdict = _EvaluatorLLMVerdict(
                    decision="iterate",
                    summary=(
                        f"Round {round_index} reported {len(gaps)} unresolved blocker/gap(s); "
                        f"re-iterating in round {round_index + 1}."
                    ),
                    remaining_gaps=gaps,
                )
            else:
                fallback_verdict = _EvaluatorLLMVerdict(
                    decision="abort_budget",
                    summary=(
                        f"Budget circuit-breaker triggered at round {round_index}/"
                        f"{mission.budget.max_rounds} with unresolved blockers."
                    ),
                    remaining_gaps=gaps,
                )
        else:
            fallback_verdict = _EvaluatorLLMVerdict(
                decision="converge",
                summary=(
                    f"Round {round_index} converged across {len(round_feedbacks)} specialist "
                    "report(s) with no open blockers."
                ),
                completed_criteria=list(mission.success_criteria),
                remaining_gaps=[],
            )

        # In live LLM mode, ask the reasoning tier for evaluation (unless awaiting_orders must go to HITL).
        if not demo_mode and not router.is_demo and not awaiting_orders:
            fb_summary = "\n".join(
                f"- {fb.agent_name} ({fb.status}): {fb.summary} | blockers={fb.blockers}"
                for fb in round_feedbacks
            )
            eval_out = await router.structured_invoke(
                tier="reasoning",
                schema=_EvaluatorLLMVerdict,
                system_prompt=(
                    "You are the AgentTeamGraph Feedback Evaluator. Evaluate round specialist "
                    "feedback strictly against success_criteria and budget. Choose `converge` "
                    "when criteria are satisfied, `iterate` when another bounded round will close "
                    "concrete gaps, or `abort_budget` when budget is exhausted."
                ),
                user_prompt=(
                    f"Mission: {mission.title}\nObjective: {mission.objective}\n"
                    f"Round: {round_index}/{mission.budget.max_rounds}\n"
                    f"Success Criteria: {mission.success_criteria}\n"
                    f"Round Feedback:\n{fb_summary or '- (none)'}"
                ),
                fallback_factory=lambda: fallback_verdict,
            )
        else:
            eval_out = fallback_verdict

        # Hard circuit breaker: never allow iteration past max_rounds even if LLM requests it.
        decision = eval_out.decision
        if (
            decision in {"iterate", "spawn_and_iterate"}
            and round_index >= mission.budget.max_rounds
        ):
            decision = "abort_budget"
        if awaiting_orders:
            decision = "escalate_hitl"

        verdict = EvaluationVerdict(
            round_index=round_index,
            decision=decision,
            summary=eval_out.summary,
            completed_criteria=eval_out.completed_criteria,
            remaining_gaps=eval_out.remaining_gaps,
            spawn_requests=proposed_subagents if decision == "spawn_and_iterate" else [],
            work_orders_for_approval=awaiting_orders if decision == "escalate_hitl" else [],
        )

        if decision == "escalate_hitl":
            return Command(
                update={
                    "work_orders": all_orders,
                    "verdicts": [verdict],
                    "node_trace": [
                        f"feedback_evaluator: round {round_index} -> escalate_hitl "
                        f"({len(awaiting_orders)} work order(s))"
                    ],
                },
                goto="hitl_approval_gate",
            )

        if decision in {"iterate", "spawn_and_iterate"}:
            next_round = round_index + 1
            return Command(
                update={
                    "round_index": next_round,
                    "pending_spawns": proposed_subagents if decision == "spawn_and_iterate" else [],
                    "active_assignments": [],
                    "work_orders": all_orders,
                    "verdicts": [verdict],
                    "node_trace": [
                        f"feedback_evaluator: round {round_index} -> {decision} (next round={next_round})"
                    ],
                },
                goto="executive_orchestrator",
            )

        return Command(
            update={
                "work_orders": all_orders,
                "verdicts": [verdict],
                "node_trace": [f"feedback_evaluator: round {round_index} -> {decision}"],
            },
            goto="executive_report_writer",
        )

    async def hitl_approval_gate_node(
        state: MissionGraphState,
    ) -> Command[Literal["executive_orchestrator", "worker_dispatcher", "executive_report_writer"]]:
        mission = state["mission"]
        agents_by_id = dict(state.get("agents_by_id") or {})
        pending_spawns = list(state.get("pending_spawns") or [])
        all_orders = list(state.get("work_orders") or [])
        awaiting_orders = [
            wo for wo in all_orders if wo.status == WorkOrderStatus.AWAITING_APPROVAL
        ]

        portfolio_bridge = _portfolio_for_mission(mission)
        previews: dict[str, str] = {
            wo.id: adapter_registry.preview(wo, portfolio_bridge) for wo in awaiting_orders
        }
        for sp in pending_spawns:
            previews[sp.agent_id] = (
                f"Spawn sub-agent `{sp.name}` ({sp.role}) | risk={sp.risk_ceiling.value} | "
                f"adapters={[a.value for a in sp.allowed_adapters]} | workspaces={sp.workspace_ids}"
            )

        interrupt_payload = {
            "kind": "mission_hitl",
            "thread_id": state["thread_id"],
            "plan_id": state["plan_id"],
            "mission_id": mission.mission_id,
            "prompt": (
                "Review proposed write-capable sub-agent spawns and/or WorkOrders before execution. "
                "Omitted items default to REJECT (fail-closed)."
            ),
            "pending_spawns": [sp.model_dump(mode="json") for sp in pending_spawns],
            "work_orders": [wo.model_dump(mode="json") for wo in awaiting_orders],
            "previews": previews,
        }

        raw_resume = interrupt(interrupt_payload)
        spawn_dec_map, order_dec_map = _normalize_mission_resume(
            raw_resume, pending_spawns, awaiting_orders
        )

        # Apply spawn decisions with post-resume PolicyEngine re-validation.
        updated_agents: dict[str, AgentSpec] = {}
        approved_spawns = 0
        root = _find_root_agent(agents_by_id)
        for sp in pending_spawns:
            dec = spawn_dec_map[sp.agent_id]
            if dec.action in {ApprovalAction.APPROVE, ApprovalAction.EDIT}:
                parent = agents_by_id.get(sp.parent_id) if sp.parent_id else root
                if parent is None:
                    raise PolicyViolation(
                        f"Cannot approve spawn `{sp.agent_id}` (`{sp.name}`): parent agent "
                        f"`{sp.parent_id}` not found in mission `{mission.mission_id}`."
                    )
                others = [
                    a for aid, a in {**agents_by_id, **updated_agents}.items() if aid != sp.agent_id
                ]
                policy_engine.validate_spawn(mission, parent, sp, others)
                updated_agents[sp.agent_id] = sp.model_copy(
                    update={"status": AgentStatus.IDLE, "updated_at": utc_now_iso()}
                )
                approved_spawns += 1
            else:
                updated_agents[sp.agent_id] = sp.model_copy(
                    update={
                        "status": AgentStatus.TERMINATED,
                        "termination_reason": dec.reviewer_note or "Rejected at HITL approval gate",
                        "updated_at": utc_now_iso(),
                    }
                )

        # Apply work order decisions with post-edit guardrail re-validation.
        updated_orders: list[WorkOrder] = []
        approved_orders = 0
        for wo in all_orders:
            if wo.id not in order_dec_map:
                updated_orders.append(wo)
                continue
            dec = order_dec_map[wo.id]
            if dec.action == ApprovalAction.REJECT:
                updated_orders.append(wo.model_copy(update={"status": WorkOrderStatus.REJECTED}))
            elif dec.action == ApprovalAction.EDIT:
                merged_payload = {**wo.payload, **(dec.edited_payload or {})}
                updated_orders.append(
                    wo.model_copy(
                        update={"payload": merged_payload, "status": WorkOrderStatus.APPROVED}
                    )
                )
                approved_orders += 1
            else:
                updated_orders.append(wo.model_copy(update={"status": WorkOrderStatus.APPROVED}))
                approved_orders += 1

        approved_list = [wo for wo in updated_orders if wo.status == WorkOrderStatus.APPROVED]
        if approved_list:
            policy_engine.validate_work_orders(approved_list, mission=mission)
            quant_orders = [
                wo
                for wo in approved_list
                if wo.created_by_pack == "quant_research" or mission.preset == "solo_founder"
            ]
            if quant_orders:
                enforce_quant_safety_guardrail(quant_orders)

        all_decisions = [*spawn_dec_map.values(), *order_dec_map.values()]
        update_dict: dict[str, Any] = {
            "agents_by_id": updated_agents,
            "pending_spawns": [],
            "work_orders": updated_orders,
            "approval_decisions": all_decisions,
            "node_trace": [
                f"hitl_approval_gate: resumed ({approved_spawns}/{len(pending_spawns)} spawns, "
                f"{approved_orders}/{len(awaiting_orders)} work orders approved)"
            ],
        }

        if approved_orders > 0:
            return Command(update=update_dict, goto="worker_dispatcher")
        if approved_spawns > 0:
            return Command(update=update_dict, goto="executive_orchestrator")
        return Command(update=update_dict, goto="executive_report_writer")

    async def worker_dispatcher_node(state: MissionGraphState) -> dict[str, Any]:
        mission = state["mission"]
        work_orders = list(state.get("work_orders") or [])
        dry_run = bool(state.get("dry_run", True))
        portfolio_bridge = _portfolio_for_mission(mission)

        results: list[DispatchResult] = list(state.get("dispatch_results") or [])
        final_orders: list[WorkOrder] = []
        dispatched_count = 0

        for wo in work_orders:
            if wo.status != WorkOrderStatus.APPROVED:
                final_orders.append(wo)
                continue

            # Enforce workspace path containment on any path payload entries before dispatch
            # (fail-closed even when a mission has no mounted workspaces).
            path_error: str | None = None
            for key in _WORK_ORDER_PATH_KEYS:
                raw_val = wo.payload.get(key)
                if isinstance(raw_val, str) and raw_val.strip():
                    try:
                        ws_scope = [wo.workspace_id] if wo.workspace_id else None
                        policy_engine.validate_path_in_workspaces(
                            raw_val, mission.workspaces, workspace_ids=ws_scope
                        )
                    except PolicyViolation as exc:
                        path_error = str(exc)
                        break

            if path_error is not None:
                res = DispatchResult(
                    work_order_id=wo.id,
                    adapter_type=wo.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    dry_run=dry_run,
                    summary=f"Blocked by PolicyEngine path containment: {path_error}",
                )
            else:
                res = await adapter_registry.dispatch(
                    work_order=wo,
                    config=portfolio_bridge,
                    artifacts_dir=out_artifacts_dir,
                    dry_run=dry_run,
                )
            results.append(res)
            final_orders.append(wo.model_copy(update={"status": res.status}))
            dispatched_count += 1

        return {
            "work_orders": final_orders,
            "dispatch_results": results,
            "node_trace": [
                f"worker_dispatcher: executed {dispatched_count} approved work order(s) (dry_run={dry_run})"
            ],
        }

    async def executive_report_writer_node(state: MissionGraphState) -> dict[str, Any]:
        mission = state["mission"]
        plan_id = state["plan_id"]
        agents_by_id = dict(state.get("agents_by_id") or {})
        verdicts = list(state.get("verdicts") or [])
        feedbacks = list(state.get("all_feedbacks") or [])
        work_orders = list(state.get("work_orders") or [])
        dispatch_results = list(state.get("dispatch_results") or [])

        latest_decision = verdicts[-1].decision if verdicts else "converge"
        completed_updates: dict[str, AgentSpec] = {}
        if latest_decision == "converge":
            for aid, agent in agents_by_id.items():
                if agent.status in {AgentStatus.IDLE, AgentStatus.RUNNING}:
                    completed_updates[aid] = agent.model_copy(
                        update={"status": AgentStatus.COMPLETED, "updated_at": utc_now_iso()}
                    )
        final_agents = {**agents_by_id, **completed_updates}

        markdown = _render_mission_report(
            mission=mission,
            plan_id=plan_id,
            agents_by_id=final_agents,
            verdicts=verdicts,
            feedbacks=feedbacks,
            work_orders=work_orders,
            dispatch_results=dispatch_results,
        )

        briefs_dir = out_artifacts_dir / "briefs"
        briefs_dir.mkdir(parents=True, exist_ok=True)
        report_file = briefs_dir / f"{mission.mission_id}_{plan_id}.md"
        report_file.write_text(markdown, encoding="utf-8")

        verdict_summary = (
            verdicts[-1].summary if verdicts else f"Mission `{mission.title}` finalized."
        )
        plan = ExecutivePlan(
            plan_id=plan_id,
            thread_id=state["thread_id"],
            north_star_summary=f"Mission `{mission.title}` ({mission.preset or 'custom'})",
            strategic_verdict=verdict_summary,
            work_orders=work_orders,
            markdown_brief=markdown,
        )

        return {
            "agents_by_id": completed_updates,
            "executive_plan": plan,
            "report_path": str(report_file),
            "node_trace": [f"executive_report_writer: wrote mission report `{report_file.name}`"],
        }

    builder = StateGraph(MissionGraphState)
    builder.add_node("compile_mission_manifest", compile_mission_manifest_node)
    builder.add_node("scan_workspaces", scan_workspaces_node)
    builder.add_node("executive_orchestrator", executive_orchestrator_node)
    builder.add_node("execute_subagent", cast(Any, execute_subagent_node))
    builder.add_node("feedback_evaluator", feedback_evaluator_node)
    builder.add_node("hitl_approval_gate", hitl_approval_gate_node)
    builder.add_node("worker_dispatcher", worker_dispatcher_node)
    builder.add_node("executive_report_writer", executive_report_writer_node)

    builder.add_edge(START, "compile_mission_manifest")
    builder.add_edge("compile_mission_manifest", "scan_workspaces")
    builder.add_edge("scan_workspaces", "executive_orchestrator")
    builder.add_edge("execute_subagent", "feedback_evaluator")
    builder.add_edge("worker_dispatcher", "feedback_evaluator")
    builder.add_edge("executive_report_writer", END)

    return builder.compile(checkpointer=checkpointer)


# Compiled graph without external checkpointer for `langgraph dev` / LangSmith Studio
mission_studio_graph = build_mission_graph()
