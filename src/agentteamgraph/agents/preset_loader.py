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
        adapters = [a for a in tmpl.allowed_adapters if a in parent_adapters]
        if not adapters and AdapterType.EXECPLAN_EXPORT in parent_adapters:
            adapters = [AdapterType.EXECPLAN_EXPORT]

        agents.append(
            AgentSpec(
                mission_id=mission.mission_id,
                parent_id=parent.agent_id,
                depth=parent.depth + 1,
                name=tmpl.name,
                role=tmpl.role,
                mission=tmpl.mission,
                system_prompt=tmpl.system_prompt,
                output_contract=tmpl.output_contract,
                workspace_ids=list(scoped_ws_ids),
                allowed_paths=list(scoped_paths),
                allowed_adapters=adapters,
                allowed_local_tools=[t for t in tmpl.allowed_local_tools if t in parent_tools],
                allowed_mcp_servers=[s for s in tmpl.allowed_mcp_servers if s in parent_mcp],
                risk_ceiling=tmpl.risk_ceiling,
                execution_mode=ExecutionMode(tmpl.execution_mode),
                pack_id=tmpl.pack_id,
                model_tier=tmpl.model_tier,
                context_mode=tmpl.context_mode,
                timeout_seconds=tmpl.timeout_seconds,
                max_retries=tmpl.max_retries,
                status=AgentStatus.PROPOSED,
                created_by=f"preset:{preset_id}",
            )
        )
    return agents
