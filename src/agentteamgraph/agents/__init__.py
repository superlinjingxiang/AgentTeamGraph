"""Dynamic sub-agent lifecycle management, preset loading, and scoped prompt execution."""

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
    "PromptSubAgentRunner",
    "build_preset_agents",
    "list_presets",
    "load_preset",
    "load_preset_definition",
]
