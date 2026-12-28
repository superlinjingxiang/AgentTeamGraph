"""Preset loader bridging declarative YAML presets under src/agentteamgraph/presets/ to AgentSpec."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentteamgraph.core.schemas import (
    AdapterType,
    AgentSpec,
    AgentStatus,
    ExecutionMode,
    MissionSpec,
    RiskLevel,
    SubAgentProfile,
)
from agentteamgraph.presets import (
    PresetDefinition,
)
from agentteamgraph.presets import (
    list_presets as _list_preset_ids,
)
from agentteamgraph.presets import (
    load_preset as _load_preset_definition,
)


def _tmpl_get(tmpl: Any, key: str, default: Any = None) -> Any:
    if isinstance(tmpl, dict):
        return tmpl.get(key, default)
    return getattr(tmpl, key, default)


def _coerce_subagent_profiles(raw_profiles: Any) -> list[SubAgentProfile]:
    if not raw_profiles:
        return []
    profiles: list[SubAgentProfile] = []
    for item in raw_profiles:
        if isinstance(item, SubAgentProfile):
            profiles.append(item)
        elif hasattr(item, "model_dump"):
            profiles.append(SubAgentProfile.model_validate(item.model_dump()))
        else:
            profiles.append(SubAgentProfile.model_validate(item))
    return profiles


def load_preset_definition(preset_id: str) -> PresetDefinition:
    """Return the validated Pydantic PresetDefinition for `preset_id`."""
    return _load_preset_definition(preset_id)


def list_presets() -> list[dict[str, Any]]:
    """Return metadata summaries for all declarative presets under `src/agentteamgraph/presets/`."""
    summaries: list[dict[str, Any]] = []
    for preset_id in _list_preset_ids():
        definition = _load_preset_definition(preset_id)
        summaries.append(
            {
                "preset_id": definition.preset_id,
                "display_name": definition.display_name,
                "version": definition.version,
                "description": definition.description,
                "executive_role": definition.executive_role,
                "default_objective": definition.default_objective,
                "default_agent_count": len(definition.default_agents),
                "default_agents": [agent.name for agent in definition.default_agents],
                "guardrails": list(definition.guardrails),
                "metadata": dict(definition.metadata),
            }
        )
    return summaries


def load_preset(preset_id: str) -> dict[str, Any]:
    """Load and validate a declarative YAML preset manifest as a JSON-compatible dict."""
    definition = _load_preset_definition(preset_id)
    return definition.model_dump(mode="json")


def build_preset_agents(
    preset_id: str,
    mission: MissionSpec,
    parent: AgentSpec,
) -> list[AgentSpec]:
    """Instantiate specialist AgentSpecs defined by `preset_id`, attenuated under `parent`."""
    definition = _load_preset_definition(preset_id)
    parent_adapters = set(parent.allowed_adapters)
    parent_tools = set(parent.allowed_local_tools)
    parent_mcp = set(parent.allowed_mcp_servers)

    # Filter parent allowed_paths to valid paths inside parent workspace_ids.
    ws_roots = {
        ws.id: Path(ws.root_path).expanduser().resolve(strict=False) for ws in mission.workspaces
    }
    scoped_ws_ids = [wid for wid in parent.workspace_ids if wid in ws_roots]
    scoped_paths = list(parent.allowed_paths)

    agents: list[AgentSpec] = []
    for tmpl in definition.default_agents:
        raw_adapters = _tmpl_get(tmpl, "allowed_adapters", [AdapterType.EXECPLAN_EXPORT]) or []
        parsed_adapters = [
            a if isinstance(a, AdapterType) else AdapterType(a) for a in raw_adapters
        ]
        adapters = [a for a in parsed_adapters if a in parent_adapters]
        if not adapters and AdapterType.EXECPLAN_EXPORT in parent_adapters:
            adapters = [AdapterType.EXECPLAN_EXPORT]

        raw_risk = _tmpl_get(tmpl, "risk_ceiling", RiskLevel.READ_ONLY)
        risk_ceiling = raw_risk if isinstance(raw_risk, RiskLevel) else RiskLevel(raw_risk)

        raw_mode = _tmpl_get(tmpl, "execution_mode", ExecutionMode.LANGGRAPH_PROMPT)
        execution_mode = (
            raw_mode if isinstance(raw_mode, ExecutionMode) else ExecutionMode(raw_mode)
        )

        subagent_profiles = _coerce_subagent_profiles(_tmpl_get(tmpl, "subagent_profiles", ()))
        use_code_interpreter = bool(_tmpl_get(tmpl, "use_code_interpreter", True))

        agents.append(
            AgentSpec(
                mission_id=mission.mission_id,
                parent_id=parent.agent_id,
                depth=parent.depth + 1,
                name=str(_tmpl_get(tmpl, "name", "")),
                role=str(_tmpl_get(tmpl, "role", "")),
                mission=str(_tmpl_get(tmpl, "mission", "")),
                system_prompt=str(_tmpl_get(tmpl, "system_prompt", "")),
                output_contract=str(
                    _tmpl_get(
                        tmpl,
                        "output_contract",
                        "Return concise structured findings, evidence paths, and actionable recommendations.",
                    )
                ),
                workspace_ids=list(scoped_ws_ids),
                allowed_paths=list(scoped_paths),
                allowed_adapters=adapters,
                allowed_local_tools=[
                    t
                    for t in (_tmpl_get(tmpl, "allowed_local_tools", ()) or ())
                    if t in parent_tools
                ],
                allowed_mcp_servers=[
                    s for s in (_tmpl_get(tmpl, "allowed_mcp_servers", ()) or ()) if s in parent_mcp
                ],
                risk_ceiling=risk_ceiling,
                execution_mode=execution_mode,
                pack_id=_tmpl_get(tmpl, "pack_id", None),
                model_tier=_tmpl_get(tmpl, "model_tier", "worker"),
                context_mode=_tmpl_get(tmpl, "context_mode", "isolated"),
                subagent_profiles=subagent_profiles,
                use_code_interpreter=use_code_interpreter,
                timeout_seconds=int(_tmpl_get(tmpl, "timeout_seconds", 180)),
                max_retries=int(_tmpl_get(tmpl, "max_retries", 1)),
                status=AgentStatus.PROPOSED,
                created_by=f"preset:{preset_id}",
            )
        )
    return agents
