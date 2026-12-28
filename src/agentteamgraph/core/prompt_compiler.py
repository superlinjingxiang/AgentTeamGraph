"""Natural-language prompt + workspace path compiler into validated MissionSpec and root AgentSpec."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentSpec,
    AgentStatus,
    ExecutionBudget,
    ExecutionMode,
    MissionSpec,
    RiskLevel,
    WorkspaceAccessMode,
    WorkspaceMount,
)

_PRESET_DEFAULT_ROLES: dict[str, str] = {
    "software_delivery": "Principal Engineering & Delivery Lead",
    "research_team": "Lead Research & Evidence Orchestrator",
    "solo_founder": "Solo-Founder Chief-of-Staff",
}

_DEFAULT_EXECUTIVE_ROLE = "Chief Engineering & Strategy Orchestrator"


class _CompiledMissionDraft(BaseModel):
    title: str
    executive_role: str
    objective: str
    success_criteria: list[str] = Field(default_factory=list)
    policy_rules: list[str] = Field(default_factory=list)
    executive_name: str
    executive_system_prompt: str
    output_contract: str


def _build_workspace_mounts(workspace_paths: list[str]) -> list[WorkspaceMount]:
    """Canonicalize and deduplicate local workspace paths into fail-closed READ_ONLY mounts."""
    mounts: list[WorkspaceMount] = []
    seen_roots: set[str] = set()
    used_names: dict[str, int] = {}

    for idx, raw_path in enumerate(workspace_paths, start=1):
        cleaned = raw_path.strip()
        if not cleaned:
            continue
        resolved = Path(cleaned).expanduser().resolve(strict=False)
        root_key = str(resolved).lower()
        if root_key in seen_roots:
            continue
        seen_roots.add(root_key)

        base_name = resolved.name or f"workspace_{idx}"
        count = used_names.get(base_name, 0) + 1
        used_names[base_name] = count
        unique_name = base_name if count == 1 else f"{base_name}_{count}"

        mounts.append(
            WorkspaceMount(
                name=unique_name,
                root_path=str(resolved),
                access_mode=WorkspaceAccessMode.READ_ONLY,
                description=f"Mounted local workspace: {resolved}",
            )
        )
    return mounts


def _derive_title(prompt_clean: str) -> str:
    first_clause = prompt_clean.split("\n", 1)[0].strip()
    for sep in (". ", "。", "; ", "；"):
        if sep in first_clause:
            first_clause = first_clause.split(sep, 1)[0].strip()
            break
    if len(first_clause) > 80:
        first_clause = first_clause[:77].rstrip() + "..."
    return first_clause.rstrip(".,;:。；") or "AgentTeamGraph Mission"


def _heuristic_compile(
    *,
    prompt: str,
    mounts: list[WorkspaceMount],
    executive_role: str,
    preset: str | None,
) -> _CompiledMissionDraft:
    prompt_clean = " ".join(prompt.strip().split())
    preset_key = (preset or "").strip()
    effective_role = executive_role.strip() or _PRESET_DEFAULT_ROLES.get(
        preset_key, _DEFAULT_EXECUTIVE_ROLE
    )
    title = _derive_title(prompt_clean)
    ws_names = [ws.name for ws in mounts]
    ws_summary = ", ".join(ws_names) if ws_names else "no local workspaces mounted"

    criteria = [
        f"Address the core objective completely: {title}.",
        (
            f"Ground every finding in concrete evidence from mounted workspace(s): {ws_summary}."
            if mounts
            else "Ground every finding in verifiable evidence and explicit assumptions."
        ),
        "Deliver prioritized, actionable recommendations with clear verification criteria.",
        "Maintain fail-closed path sandboxing and route write-capable actions through HITL approval.",
    ]

    policy_rules = [
        "Inspect only paths strictly contained within mounted workspaces; never access .env*, .local/**, .git/**, or private keys.",
        "Enforce monotonic permission attenuation whenever spawning or updating specialist sub-agents.",
        "Read-only discovery runs autonomously; write-capable sub-agent spawns and external WorkOrders require explicit HITL approval.",
    ]

    executive_name = effective_role if len(effective_role) <= 48 else "Executive Orchestrator"
    system_prompt = (
        f"You are the top-level `{effective_role}` for mission `{title}`.\n"
        f"Objective: {prompt_clean}\n"
        f"Mounted workspaces: {ws_summary}.\n"
        "Decompose the objective into bounded, scoped specialist assignments, enforce strict "
        "path sandboxing and monotonic permission attenuation, evaluate structured sub-agent "
        "feedback objectively across rounds, and converge into a concise executive report."
    )

    return _CompiledMissionDraft(
        title=title,
        executive_role=effective_role,
        objective=prompt_clean,
        success_criteria=criteria,
        policy_rules=policy_rules,
        executive_name=executive_name,
        executive_system_prompt=system_prompt,
        output_contract=(
            "Return a concise executive synthesis with criteria coverage, key evidence paths, "
            "open risks/blockers, and prioritized next actions."
        ),
    )


async def compile_mission_manifest(
    prompt: str,
    workspace_paths: list[str],
    *,
    executive_role: str = "",
    preset: str | None = None,
    max_rounds: int = 3,
    router: ModelRouter | None = None,
    demo: bool = False,
) -> tuple[MissionSpec, AgentSpec]:
    """Compile a user prompt and workspace paths into a validated MissionSpec and root AgentSpec.

    Uses `router.structured_invoke` when a live `ModelRouter` is supplied and `demo=False`;
    otherwise produces a deterministic offline manifest and root `depth=0` executive agent.
    """
    if not prompt or not prompt.strip():
        raise ValueError("Mission prompt must not be empty.")

    mounts = _build_workspace_mounts(workspace_paths)
    normalized_preset = preset.strip() if preset and preset.strip() else None
    budget = ExecutionBudget(max_rounds=max_rounds)

    fallback_draft = _heuristic_compile(
        prompt=prompt,
        mounts=mounts,
        executive_role=executive_role,
        preset=normalized_preset,
    )

    if router is not None and not demo and not router.is_demo:
        ws_lines = "\n".join(
            f"- {ws.name}: {ws.root_path} ({ws.access_mode.value})" for ws in mounts
        )
        system_prompt = (
            "You are the AgentTeamGraph Mission Manifest Compiler. Transform a concise user prompt "
            "and mounted workspace list into a clear, bounded MissionSpec draft and top-level "
            "executive agent prompt. Keep criteria measurable and fail-closed."
        )
        user_prompt = (
            f"User prompt: {prompt.strip()}\n"
            f"Requested executive_role: {executive_role.strip() or '(auto)'}\n"
            f"Preset: {normalized_preset or '(none)'}\n"
            f"Max rounds: {max_rounds}\n"
            f"Workspaces:\n{ws_lines or '- (none)'}"
        )
        draft = await router.structured_invoke(
            tier="reasoning",
            schema=_CompiledMissionDraft,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            fallback_factory=lambda: fallback_draft,
        )
    else:
        draft = fallback_draft

    # Preserve caller-supplied executive_role verbatim when specified.
    final_role = executive_role.strip() or draft.executive_role.strip() or _DEFAULT_EXECUTIVE_ROLE
    final_title = draft.title.strip() or fallback_draft.title
    final_objective = draft.objective.strip() or fallback_draft.objective
    final_criteria = [
        c.strip() for c in draft.success_criteria if c.strip()
    ] or fallback_draft.success_criteria
    final_policy_rules = [
        r.strip() for r in draft.policy_rules if r.strip()
    ] or fallback_draft.policy_rules

    mission = MissionSpec(
        title=final_title,
        raw_prompt=prompt.strip(),
        executive_role=final_role,
        objective=final_objective,
        success_criteria=final_criteria,
        workspaces=mounts,
        budget=budget,
        preset=normalized_preset,
        policy_rules=final_policy_rules,
    )

    root_adapters: list[AdapterType] = [AdapterType.EXECPLAN_EXPORT]
    if mission.adapters.github_issues_enabled:
        root_adapters.append(AdapterType.GITHUB_ISSUE)
    if mission.adapters.local_tools:
        root_adapters.append(AdapterType.LOCAL_TOOL)
    if mission.adapters.mcp_servers:
        root_adapters.append(AdapterType.MCP_TOOL)

    root_agent = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=None,
        depth=0,
        name=draft.executive_name.strip() or final_role,
        role=final_role,
        mission=final_objective,
        system_prompt=draft.executive_system_prompt.strip()
        or fallback_draft.executive_system_prompt,
        output_contract=draft.output_contract.strip() or fallback_draft.output_contract,
        workspace_ids=[ws.id for ws in mounts],
        allowed_paths=[ws.root_path for ws in mounts],
        allowed_adapters=root_adapters,
        allowed_local_tools=[t.id for t in mission.adapters.local_tools],
        allowed_mcp_servers=[s.id for s in mission.adapters.mcp_servers],
        risk_ceiling=RiskLevel.WRITE_LOW,
        execution_mode=ExecutionMode.LANGGRAPH_PROMPT,
        model_tier="reasoning",
        timeout_seconds=budget.default_task_timeout_seconds,
        status=AgentStatus.IDLE,
        created_by="prompt_compiler",
    )

    return mission, root_agent
