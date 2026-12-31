"""Unified execution context decoupling Layer-2 WorkerAdapters from v0.1 PortfolioConfig."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentteamgraph.config.integrations import IntegrationRegistry, load_integration_registry
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.config.settings import RuntimeSettings
from agentteamgraph.core.auth import ActorContext
from agentteamgraph.core.policy import PolicyEngine
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentSpec,
    MissionSpec,
    PortfolioConfig,
)


class AdapterCategory(StrEnum):
    """High-level architectural category for Layer-2 worker adapters."""

    ARTIFACT = "artifact"
    SUBPROCESS = "subprocess"
    PROTOCOL_BRIDGE = "protocol_bridge"
    NOTIFICATION = "notification"
    SCM = "scm"
    CI_CD = "ci_cd"


class HealthCheckResult(BaseModel):
    """Standardized probe response from an adapter or integration profile."""

    healthy: bool
    adapter_type: AdapterType
    profile_id: str | None = None
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class AdapterExecutionContext(BaseModel):
    """Immutable runtime context supplied to all WorkerAdapters (decoupled from PortfolioConfig)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    artifacts_dir: Path
    dry_run: bool = False
    integrations: IntegrationRegistry = Field(default_factory=IntegrationRegistry)
    secrets: SecretResolver = Field(default_factory=SecretResolver)
    settings: RuntimeSettings = Field(default_factory=RuntimeSettings)
    mission: MissionSpec | None = None
    agent: AgentSpec | None = None
    policy: PolicyEngine | None = None
    actor: ActorContext | None = None
    legacy_portfolio: PortfolioConfig | None = None

    @classmethod
    def from_legacy(
        cls,
        config: PortfolioConfig,
        artifacts_dir: Path | None = None,
        *,
        dry_run: bool = False,
        settings: RuntimeSettings | None = None,
        integrations: IntegrationRegistry | None = None,
        secrets: SecretResolver | None = None,
        actor: ActorContext | None = None,
    ) -> AdapterExecutionContext:
        cfg_settings = settings or RuntimeSettings()
        resolved_integrations = (
            integrations
            if integrations is not None
            else load_integration_registry(
                None,
                legacy_adapters=config.adapters,
                legacy_github=config.github,
            )
        )
        return cls(
            artifacts_dir=artifacts_dir or cfg_settings.artifacts_dir(),
            dry_run=dry_run,
            integrations=resolved_integrations,
            secrets=secrets or SecretResolver(),
            settings=cfg_settings,
            actor=actor,
            legacy_portfolio=config,
        )

    @classmethod
    def from_mission(
        cls,
        mission: MissionSpec,
        artifacts_dir: Path | None = None,
        *,
        dry_run: bool = False,
        settings: RuntimeSettings | None = None,
        integrations: IntegrationRegistry | None = None,
        secrets: SecretResolver | None = None,
        agent: AgentSpec | None = None,
        policy: PolicyEngine | None = None,
        actor: ActorContext | None = None,
    ) -> AdapterExecutionContext:
        cfg_settings = settings or RuntimeSettings()
        if integrations is not None:
            # Merge mission legacy adapters as low-priority fallback under isolated registry
            legacy = IntegrationRegistry.from_legacy_adapters_config(mission.adapters)
            resolved_integrations = integrations.merge(legacy, override=False)
        else:
            resolved_integrations = load_integration_registry(
                cfg_settings.integrations_path(),
                legacy_adapters=mission.adapters,
            )
        return cls(
            artifacts_dir=artifacts_dir or cfg_settings.artifacts_dir(),
            dry_run=dry_run,
            integrations=resolved_integrations,
            secrets=secrets or SecretResolver(),
            settings=cfg_settings,
            mission=mission,
            agent=agent,
            policy=policy,
            actor=actor,
        )


__all__ = [
    "AdapterCategory",
    "AdapterExecutionContext",
    "HealthCheckResult",
]
