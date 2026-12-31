"""Layer-2 Integration Profile Registry isolated from MissionSpec persistence and LLM prompts."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import yaml
from pydantic import BaseModel, Field

from agentteamgraph.core.schemas import (
    DEFAULT_CODEX_ARGS_TEMPLATE,
    AdaptersConfig,
    GitHubConfig,
)

ProfileT = TypeVar("ProfileT", bound="BaseIntegrationProfile")


class BaseIntegrationProfile(BaseModel):
    """Base contract for all named external integration profiles (stored outside MissionSpec)."""

    id: str = Field(min_length=1, description="Unique profile identifier referenced by WorkOrders.")
    kind: str
    description: str = ""
    enabled: bool = True
    timeout_seconds: int = Field(default=30, ge=1, le=3600)
    verify_ssl: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)

    def safe_summary(self) -> dict[str, Any]:
        """Return non-sensitive metadata safe to expose to UI, logs, and LLM planning prompts."""
        return {
            "id": self.id,
            "kind": self.kind,
            "description": self.description,
            "enabled": self.enabled,
            "timeout_seconds": self.timeout_seconds,
        }


class McpIntegrationProfile(BaseIntegrationProfile):
    """Remote or local MCP server profile supporting stdio, Streamable HTTP, and SSE."""

    kind: Literal["mcp"] = "mcp"
    transport: Literal["stdio", "streamable_http", "http", "sse"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="HTTP headers; supports `${ENV_VAR}` placeholders resolved at runtime.",
    )
    bearer_token_ref: str | None = Field(
        default=None,
        description="SecretRef (e.g. `env:MCP_ACCESS_TOKEN`) injected as Authorization Bearer header.",
    )
    sse_read_timeout_seconds: int = Field(default=300, ge=5, le=3600)
    allowed_tools: list[str] = Field(
        default_factory=list,
        description="Optional strict allowlist of MCP tool names. Empty list allows all server tools.",
    )

    @property
    def normalized_transport(self) -> Literal["stdio", "streamable_http", "sse"]:
        if self.transport in ("http", "streamable_http"):
            return "streamable_http"
        if self.transport == "sse":
            return "sse"
        return "stdio"

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "transport": self.normalized_transport,
            "url": self.url,
            "command": self.command,
            "has_auth": bool(self.bearer_token_ref or self.headers),
            "allowed_tools": list(self.allowed_tools),
        }


class FeishuIntegrationProfile(BaseIntegrationProfile):
    """Feishu / Lark notification and HITL interactive approval card integration profile."""

    kind: Literal["feishu"] = "feishu"
    mode: Literal["webhook", "app", "cli"] = "webhook"
    base_url: str = "https://open.feishu.cn"
    cli_binary: str = Field(
        default="lark-cli",
        description="Executable name for local authenticated Feishu/Lark CLI (`mode=cli`).",
    )
    cli_identity: Literal["bot", "user", "auto"] = Field(
        default="auto",
        description="Identity passed to `--as` when using `mode=cli` (`auto` omits `--as`).",
    )
    webhook_url_ref: str | None = Field(
        default=None,
        description="SecretRef (e.g. `env:FEISHU_WEBHOOK_URL`) for custom bot webhook.",
    )
    webhook_secret_ref: str | None = Field(
        default=None,
        description="Optional SecretRef for custom bot HMAC-SHA256 signing secret.",
    )
    app_id_ref: str | None = Field(default=None, description="SecretRef for Feishu App ID.")
    app_secret_ref: str | None = Field(default=None, description="SecretRef for Feishu App Secret.")
    verification_token_ref: str | None = Field(
        default=None,
        description="SecretRef for verifying inbound interactive card callback events.",
    )
    default_receive_id_type: Literal["chat_id", "open_id", "user_id", "email"] = "chat_id"
    default_receive_id: str | None = None
    allowed_receive_ids: list[str] = Field(
        default_factory=list,
        description="Optional allowlist of permitted chat_id/open_id targets.",
    )

    def safe_summary(self) -> dict[str, Any]:
        summary = {
            **super().safe_summary(),
            "mode": self.mode,
            "base_url": self.base_url,
            "default_receive_id_type": self.default_receive_id_type,
            "allowed_receive_ids_count": len(self.allowed_receive_ids),
        }
        if self.mode == "cli":
            summary["cli_binary"] = self.cli_binary
            summary["cli_identity"] = self.cli_identity
        return summary


class GitLabIntegrationProfile(BaseIntegrationProfile):
    """Self-hosted or SaaS GitLab REST v4 integration profile with project allowlisting."""

    kind: Literal["gitlab"] = "gitlab"
    base_url: str = Field(min_length=1, description="GitLab instance base URL.")
    token_ref: str = Field(default="env:GITLAB_TOKEN")
    allowed_projects: list[str] = Field(
        default_factory=list,
        description="Allowlisted GitLab project paths (e.g. `group/repo`) or numeric IDs.",
    )
    default_labels: list[str] = Field(default_factory=lambda: ["agentteamgraph"])

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "base_url": self.base_url,
            "allowed_projects": list(self.allowed_projects),
        }


class GitHubIntegrationProfile(BaseIntegrationProfile):
    """GitHub REST / `gh` CLI integration profile."""

    kind: Literal["github"] = "github"
    base_url: str = "https://api.github.com"
    owner: str = ""
    token_ref: str = Field(default="env:GITHUB_TOKEN")
    use_gh_cli: bool = True
    allowed_repos: list[str] = Field(default_factory=list)
    default_labels: list[str] = Field(default_factory=lambda: ["agentteamgraph-dispatched"])

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "base_url": self.base_url,
            "owner": self.owner,
            "use_gh_cli": self.use_gh_cli,
            "allowed_repos": list(self.allowed_repos),
        }


class JenkinsIntegrationProfile(BaseIntegrationProfile):
    """Jenkins CI/CD integration profile with strict job allowlisting and CSRF Crumb support."""

    kind: Literal["jenkins"] = "jenkins"
    base_url: str = Field(min_length=1, description="Jenkins server base URL.")
    user_ref: str = Field(default="env:JENKINS_USER")
    token_ref: str = Field(default="env:JENKINS_API_TOKEN")
    allowed_jobs: list[str] = Field(
        default_factory=list,
        description="Strict allowlist of Jenkins job paths allowed to be triggered or queried.",
    )
    use_crumb: bool = True

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "base_url": self.base_url,
            "allowed_jobs": list(self.allowed_jobs),
            "use_crumb": self.use_crumb,
        }


class LocalToolIntegrationProfile(BaseIntegrationProfile):
    """Allow-listed local CLI executable profile (shell=True strictly forbidden)."""

    kind: Literal["local_tool"] = "local_tool"
    command: str
    args_template: list[str] = Field(default_factory=list)
    working_dir: str | None = None
    allow_write: bool = False
    param_patterns: dict[str, str] = Field(
        default_factory=dict,
        description="Optional regex validation patterns keyed by template parameter name.",
    )

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "command": self.command,
            "allow_write": self.allow_write,
        }


class CliAgentIntegrationProfile(BaseIntegrationProfile):
    """Local coding CLI agent profile (Codex CLI, Claude Code, Aider)."""

    kind: Literal["cli_agent"] = "cli_agent"
    command: str = "codex"
    args_template: list[str] = Field(default_factory=lambda: list(DEFAULT_CODEX_ARGS_TEMPLATE))
    model: str | None = None
    working_dir_policy: str = "repo_local_path"
    timeout_seconds: int = Field(default=600, ge=30, le=3600)

    def safe_summary(self) -> dict[str, Any]:
        return {
            **super().safe_summary(),
            "command": self.command,
            "model": self.model,
            "working_dir_policy": self.working_dir_policy,
        }


IntegrationProfile = Annotated[
    McpIntegrationProfile
    | FeishuIntegrationProfile
    | GitLabIntegrationProfile
    | GitHubIntegrationProfile
    | JenkinsIntegrationProfile
    | LocalToolIntegrationProfile
    | CliAgentIntegrationProfile,
    Field(discriminator="kind"),
]


class IntegrationsManifest(BaseModel):
    """Top-level schema for `.local/integrations.yaml` (strictly isolated from MissionSpec)."""

    version: str = "1"
    profiles: list[IntegrationProfile] = Field(default_factory=list)


class IntegrationRegistry:
    """In-memory registry of Layer-2 external integration profiles."""

    def __init__(self, profiles: list[BaseIntegrationProfile] | None = None) -> None:
        self._profiles: dict[str, BaseIntegrationProfile] = {}
        for profile in profiles or ():
            self.register(profile)

    def register(self, profile: BaseIntegrationProfile, *, replace: bool = True) -> None:
        if not replace and profile.id in self._profiles:
            raise ValueError(f"Integration profile `{profile.id}` is already registered.")
        self._profiles[profile.id] = profile

    def get(
        self,
        profile_id: str,
        *,
        expected_kind: str | None = None,
    ) -> BaseIntegrationProfile | None:
        profile = self._profiles.get(profile_id)
        if profile is None:
            return None
        if expected_kind is not None and profile.kind != expected_kind:
            return None
        return profile

    def get_typed(self, profile_id: str, cls: type[ProfileT]) -> ProfileT | None:
        profile = self._profiles.get(profile_id)
        if isinstance(profile, cls):
            return profile
        return None

    def first_of_kind(self, cls: type[ProfileT]) -> ProfileT | None:
        for profile in self._profiles.values():
            if isinstance(profile, cls) and profile.enabled:
                return profile
        return None

    def list_profiles(self, *, kind: str | None = None) -> list[BaseIntegrationProfile]:
        items = list(self._profiles.values())
        if kind is not None:
            items = [p for p in items if p.kind == kind]
        return items

    def list_safe_summaries(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        return [p.safe_summary() for p in self.list_profiles(kind=kind)]

    def has_profile(self, profile_id: str) -> bool:
        return profile_id in self._profiles

    def merge(self, other: IntegrationRegistry, *, override: bool = False) -> IntegrationRegistry:
        """Return a new registry combining `self` and `other` without mutating either."""
        merged = IntegrationRegistry(list(self._profiles.values()))
        for profile in other.list_profiles():
            if override or not merged.has_profile(profile.id):
                merged.register(profile, replace=True)
        return merged

    @classmethod
    def from_yaml(cls, path: str | Path) -> IntegrationRegistry:
        file_path = Path(path)
        if not file_path.exists():
            return cls()
        raw = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
        manifest = IntegrationsManifest.model_validate(raw)
        return cls(list(manifest.profiles))

    @classmethod
    def from_legacy_adapters_config(
        cls,
        adapters: AdaptersConfig,
        *,
        github: GitHubConfig | None = None,
    ) -> IntegrationRegistry:
        """Bridge v0.1/v0.2 AdaptersConfig into clean Layer-2 IntegrationProfiles."""
        profiles: list[BaseIntegrationProfile] = []

        # CLI agent default profile
        profiles.append(
            CliAgentIntegrationProfile(
                id="default_cli_agent",
                command=adapters.cli_agent.command,
                args_template=list(adapters.cli_agent.args_template),
                working_dir_policy=adapters.cli_agent.working_dir_policy,
                timeout_seconds=adapters.cli_agent.timeout_seconds,
            )
        )

        # GitHub default profile
        if github is not None or adapters.github_issues_enabled:
            profiles.append(
                GitHubIntegrationProfile(
                    id="default_github",
                    enabled=adapters.github_issues_enabled,
                    owner=github.owner if github else "",
                    use_gh_cli=github.use_gh_cli if github else True,
                )
            )

        # Local tools
        for tool in adapters.local_tools:
            profiles.append(
                LocalToolIntegrationProfile(
                    id=tool.id,
                    description=tool.description,
                    command=tool.command,
                    args_template=list(tool.args_template),
                    working_dir=tool.working_dir,
                    allow_write=tool.allow_write,
                    timeout_seconds=tool.timeout_seconds,
                    param_patterns=dict(tool.param_patterns),
                )
            )

        # MCP servers
        for srv in adapters.mcp_servers:
            transport_val: Literal["stdio", "streamable_http", "http", "sse"]
            if srv.transport in ("streamable_http", "http", "sse", "stdio"):
                transport_val = srv.transport  # type: ignore[assignment]
            else:
                transport_val = "stdio"
            profiles.append(
                McpIntegrationProfile(
                    id=srv.id,
                    transport=transport_val,
                    command=srv.command,
                    args=list(srv.args),
                    url=srv.url,
                    env=dict(srv.env),
                    headers=dict(srv.headers),
                    bearer_token_ref=srv.bearer_token_ref,
                    timeout_seconds=srv.timeout_seconds,
                    sse_read_timeout_seconds=srv.sse_read_timeout_seconds,
                    allowed_tools=list(srv.allowed_tools),
                )
            )

        return cls(profiles)


def load_integration_registry(
    path: str | Path | None = None,
    *,
    legacy_adapters: AdaptersConfig | None = None,
    legacy_github: GitHubConfig | None = None,
) -> IntegrationRegistry:
    """Load Layer-2 integrations from YAML and merge any legacy config without overwriting YAML."""
    primary = IntegrationRegistry.from_yaml(path) if path is not None else IntegrationRegistry()
    if legacy_adapters is None:
        return primary
    legacy = IntegrationRegistry.from_legacy_adapters_config(legacy_adapters, github=legacy_github)
    # Isolated `.local/integrations.yaml` always takes precedence over legacy embedded config.
    return primary.merge(legacy, override=False)


__all__ = [
    "BaseIntegrationProfile",
    "CliAgentIntegrationProfile",
    "FeishuIntegrationProfile",
    "GitHubIntegrationProfile",
    "GitLabIntegrationProfile",
    "IntegrationProfile",
    "IntegrationRegistry",
    "IntegrationsManifest",
    "JenkinsIntegrationProfile",
    "LocalToolIntegrationProfile",
    "McpIntegrationProfile",
    "load_integration_registry",
]
