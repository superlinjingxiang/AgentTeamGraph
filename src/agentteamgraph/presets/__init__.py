"""Declarative domain presets and preset loader for AgentTeamGraph v0.2."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from agentteamgraph.core.schemas import AdapterType, RiskLevel

PRESETS_DIR: Path = Path(__file__).resolve().parent
BUILTIN_PRESET_IDS: tuple[str, ...] = (
    "solo_founder",
    "software_delivery",
    "research_team",
    "deep_engineering_team",
)
_VALID_PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class PresetBudgetConfig(BaseModel):
    """Default bounded autonomy budget for missions launched from a preset."""

    max_rounds: int = Field(default=3, ge=1, le=20)
    max_spawned_agents: int = Field(default=8, ge=1, le=32)
    max_tree_depth: int = Field(default=2, ge=1, le=4)
    max_concurrent_agents: int = Field(default=4, ge=1, le=16)
    default_task_timeout_seconds: int = Field(default=180, ge=10, le=1800)


class PresetSubAgentTemplate(BaseModel):
    """Declarative L2 subagent member profile for a Deep Agent team lead."""

    name: str
    description: str
    system_prompt: str
    mode: Literal["isolated", "fork"] = "isolated"
    model_tier: Literal["fast", "reasoning", "worker"] | None = None


class PresetAgentTemplate(BaseModel):
    """Declarative sub-agent template aligned with v0.2/v0.3 AgentSpec."""

    name: str
    role: str
    mission: str
    system_prompt: str
    output_contract: str = (
        "Return concise structured findings, evidence paths, and actionable recommendations."
    )
    allowed_adapters: list[AdapterType] = Field(
        default_factory=lambda: [AdapterType.EXECPLAN_EXPORT]
    )
    allowed_local_tools: list[str] = Field(default_factory=list)
    allowed_mcp_servers: list[str] = Field(default_factory=list)
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY
    execution_mode: Literal["langgraph_prompt", "pack_subgraph", "worker_adapter", "deep_agent"] = (
        "langgraph_prompt"
    )
    pack_id: str | None = None
    model_tier: Literal["fast", "reasoning", "worker"] = "worker"
    context_mode: Literal["isolated", "fork"] = "isolated"
    use_code_interpreter: bool = True
    subagent_profiles: list[PresetSubAgentTemplate] = Field(default_factory=list)
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=1, ge=0, le=3)


class PresetDefinition(BaseModel):
    """Validated declarative preset manifest."""

    preset_id: str
    display_name: str
    version: str = "0.2.0"
    description: str
    executive_role: str
    executive_system_prompt: str = ""
    default_objective: str
    default_success_criteria: list[str] = Field(default_factory=list)
    policy_rules: list[str] = Field(default_factory=list)
    guardrails: list[str] = Field(default_factory=list)
    default_budget: PresetBudgetConfig = Field(default_factory=PresetBudgetConfig)
    default_agents: list[PresetAgentTemplate] = Field(default_factory=list)
    acceptance_templates: dict[str, list[str]] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


def list_presets() -> list[str]:
    """Return sorted IDs of all available presets containing a preset.yaml manifest."""
    if not PRESETS_DIR.exists():
        return []
    found = [
        entry.name
        for entry in PRESETS_DIR.iterdir()
        if entry.is_dir()
        and _VALID_PRESET_ID_RE.match(entry.name) is not None
        and (entry / "preset.yaml").is_file()
    ]
    return sorted(found)


def get_preset_path(preset_id: str) -> Path:
    """Resolve and validate the preset.yaml path for a given preset ID."""
    if not _VALID_PRESET_ID_RE.match(preset_id):
        raise ValueError(
            f"Invalid preset_id `{preset_id}`: expected lowercase alphanumeric/underscore."
        )
    preset_path = (PRESETS_DIR / preset_id / "preset.yaml").resolve(strict=False)
    if not preset_path.is_relative_to(PRESETS_DIR):
        raise ValueError(f"Preset path escapes presets directory: `{preset_id}`")
    if not preset_path.is_file():
        raise FileNotFoundError(f"Preset manifest not found for `{preset_id}`: {preset_path}")
    return preset_path


def load_preset(preset_id: str) -> PresetDefinition:
    """Load and validate a declarative preset YAML manifest by preset ID."""
    preset_path = get_preset_path(preset_id)
    raw = yaml.safe_load(preset_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Preset manifest `{preset_path}` must deserialize to a YAML mapping.")
    preset = PresetDefinition.model_validate(raw)
    if preset.preset_id != preset_id:
        raise ValueError(
            f"Preset ID mismatch in `{preset_path}`: expected `{preset_id}`, got `{preset.preset_id}`."
        )
    return preset


def load_all_presets() -> dict[str, PresetDefinition]:
    """Load and validate every built-in preset available under src/agentteamgraph/presets/."""
    return {preset_id: load_preset(preset_id) for preset_id in list_presets()}


__all__ = [
    "BUILTIN_PRESET_IDS",
    "PRESETS_DIR",
    "PresetAgentTemplate",
    "PresetBudgetConfig",
    "PresetDefinition",
    "PresetSubAgentTemplate",
    "get_preset_path",
    "list_presets",
    "load_all_presets",
    "load_preset",
]
