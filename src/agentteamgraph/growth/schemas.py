"""Domain schemas for multi-repo open-source growth, channel account config, and launch queues."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class ChannelDeliveryMode(StrEnum):
    """How a distribution channel publishes content safely under platform rules."""

    OFFICIAL_API = "official_api"
    LOCAL_BRIDGE = "local_bridge"
    COPILOT_ASSIST = "copilot_assist"


class ChannelPlatform(StrEnum):
    """Supported developer forums, open-source newsletters, and social channels."""

    DEVTO = "devto"
    HASHNODE = "hashnode"
    DISCOURSE = "discourse"
    GITHUB_ISSUE = "github_issue"
    SHOW_HN = "show_hn"
    REDDIT = "reddit"
    V2EX = "v2ex"
    LINUX_DO = "linux_do"
    RUANYF_WEEKLY = "ruanyf_weekly"
    JUEJIN = "juejin"
    ZHIHU = "zhihu"
    X_TWITTER = "x_twitter"
    XIAOHONGSHU = "xiaohongshu"
    AWESOME_PR = "awesome_pr"
    CUSTOM = "custom"


class DraftStatus(StrEnum):
    """Lifecycle status for a channel launch post."""

    DRAFT = "draft"
    READY = "ready"
    PUBLISHED = "published"
    FAILED = "failed"


class PlatformCatalogItem(BaseModel):
    """Metadata describing a supported promotion channel for UI guidance."""

    platform: ChannelPlatform
    display_name: str
    locale: str = "zh"
    default_mode: ChannelDeliveryMode
    submit_url: str
    default_base_url: str = ""
    default_target_section: str = ""
    credential_hint: str = ""
    anti_ban_note: str = ""
    max_title_len: int = 120


class GrowthProject(BaseModel):
    """A public GitHub repository managed for open-source growth and Star conversion."""

    project_id: str = Field(min_length=1)
    repo_full_name: str = Field(
        min_length=3, description="GitHub `owner/repo` slug (e.g. `org/project`)."
    )
    display_name: str = Field(min_length=1)
    repo_url: str = ""
    tagline_zh: str = ""
    tagline_en: str = ""
    highlights: list[str] = Field(default_factory=list)
    demo_url: str = ""
    topics: list[str] = Field(default_factory=list)
    target_audience: str = ""
    enabled: bool = True
    updated_at: str = Field(default_factory=_utc_now_iso)


class ChannelAccountProfile(BaseModel):
    """Layer-2 channel account configuration stored strictly inside gitignored `.local/`."""

    channel_id: str = Field(min_length=1)
    platform: ChannelPlatform
    display_name: str = Field(min_length=1)
    delivery_mode: ChannelDeliveryMode = ChannelDeliveryMode.COPILOT_ASSIST
    enabled: bool = True
    account_handle: str = ""
    profile_url: str = ""
    submit_url: str = ""
    base_url: str = ""
    target_section: str = ""
    credential_ref: str | None = Field(
        default=None,
        description="SecretRef (`env:VAR`, `dotenv:VAR`, or `file:<local_vault>`). Never raw secrets.",
    )
    secondary_secret_ref: str | None = Field(
        default=None,
        description="Optional secondary SecretRef (e.g. Hashnode publication ID or API username).",
    )
    default_tags: list[str] = Field(default_factory=list)
    tone_notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=_utc_now_iso)

    def safe_summary(self, *, has_resolved_credential: bool | None = None) -> dict[str, Any]:
        """Return UI/log-safe summary with zero raw secret values."""
        hint = ""
        if self.credential_ref:
            ref = self.credential_ref.strip()
            if ref.startswith("file:"):
                hint = "local-vault"
            elif ":" in ref:
                hint = ref
            else:
                hint = f"env:{ref}"
        return {
            "channel_id": self.channel_id,
            "platform": self.platform.value,
            "display_name": self.display_name,
            "delivery_mode": self.delivery_mode.value,
            "enabled": self.enabled,
            "account_handle": self.account_handle,
            "profile_url": self.profile_url,
            "submit_url": self.submit_url,
            "base_url": self.base_url,
            "target_section": self.target_section,
            "has_credential": (
                has_resolved_credential
                if has_resolved_credential is not None
                else bool(self.credential_ref)
            ),
            "credential_ref_hint": hint,
            "default_tags": list(self.default_tags),
            "tone_notes": self.tone_notes,
            "metadata": dict(self.metadata),
            "updated_at": self.updated_at,
        }


class ChannelDraftPost(BaseModel):
    """Platform-tailored launch post draft bound to a GitHub project and channel."""

    draft_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    platform: ChannelPlatform
    locale: str = "zh"
    title: str = Field(min_length=1)
    body_markdown: str = ""
    tags: list[str] = Field(default_factory=list)
    submit_url: str = ""
    status: DraftStatus = DraftStatus.DRAFT
    published_url: str = ""
    published_at: str | None = None
    notes: str = ""
    updated_at: str = Field(default_factory=_utc_now_iso)


class RepoReferrer(BaseModel):
    """Single GitHub Traffic API referrer entry."""

    referrer: str
    count: int = 0
    uniques: int = 0


class RepoTrafficSnapshot(BaseModel):
    """Point-in-time GitHub stars, forks, views, clones, and referral breakdown."""

    project_id: str
    repo_full_name: str
    stars: int = 0
    forks: int = 0
    open_issues: int = 0
    views_14d: int = 0
    unique_visitors_14d: int = 0
    clones_14d: int = 0
    unique_cloners_14d: int = 0
    referrers: list[RepoReferrer] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    has_description: bool = False
    captured_at: str = Field(default_factory=_utc_now_iso)
    error: str | None = None


class ChannelPublishResult(BaseModel):
    """Normalized outcome of previewing or executing a channel publication."""

    ok: bool
    dry_run: bool
    channel_id: str
    platform: ChannelPlatform
    delivery_mode: ChannelDeliveryMode
    status: DraftStatus
    summary: str
    published_url: str = ""
    submit_url: str = ""
    preview: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class GrowthHubState(BaseModel):
    """Root persisted document inside `.local/growth_hub.yaml`."""

    version: int = 1
    projects: list[GrowthProject] = Field(default_factory=list)
    channels: list[ChannelAccountProfile] = Field(default_factory=list)
    drafts: list[ChannelDraftPost] = Field(default_factory=list)
    traffic: dict[str, RepoTrafficSnapshot] = Field(default_factory=dict)
