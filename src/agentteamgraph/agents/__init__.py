"""Dynamic sub-agent lifecycle management, preset loading, and scoped prompt/deep execution."""

from agentteamgraph.agents.deep_runner import (
    DeepAgentTeamLeadRunner,
    build_deep_agent_backend,
    build_deep_agent_permission_specs,
    build_subagent_dicts,
    is_deepagents_available,
    is_quickjs_available,
)
from agentteamgraph.agents.manager import AgentManagerService
from agentteamgraph.agents.preset_loader import (
    build_preset_agents,
    list_presets,
    load_preset,
    load_preset_definition,
)
from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner

__all__ = [
    "AgentManagerService",
    "DeepAgentTeamLeadRunner",
    "PromptSubAgentRunner",
    "build_deep_agent_backend",
    "build_deep_agent_permission_specs",
    "build_preset_agents",
    "build_subagent_dicts",
    "is_deepagents_available",
    "is_quickjs_available",
    "list_presets",
    "load_preset",
    "load_preset_definition",
]
