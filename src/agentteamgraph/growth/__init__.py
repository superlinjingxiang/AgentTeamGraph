"""Open-source Growth & Multi-Forum Channel Distribution Hub (Layer-2 isolated)."""

from agentteamgraph.growth.channels import (
    PLATFORM_CATALOG,
    BaseGrowthChannelAdapter,
    CopilotAssistChannelAdapter,
    DevtoChannelAdapter,
    DiscourseChannelAdapter,
    GitHubIssueChannelAdapter,
    GrowthChannelAdapterRegistry,
    HashnodeChannelAdapter,
)
from agentteamgraph.growth.generator import GitHubGrowthService, generate_channel_draft
from agentteamgraph.growth.schemas import (
    ChannelAccountProfile,
    ChannelDeliveryMode,
    ChannelDraftPost,
    ChannelPlatform,
    ChannelPublishResult,
    DraftStatus,
    GrowthHubState,
    GrowthProject,
    PlatformCatalogItem,
    RepoReferrer,
    RepoTrafficSnapshot,
)
from agentteamgraph.growth.store import GrowthHubStore

__all__ = [
    "PLATFORM_CATALOG",
    "BaseGrowthChannelAdapter",
    "ChannelAccountProfile",
    "ChannelDeliveryMode",
    "ChannelDraftPost",
    "ChannelPlatform",
    "ChannelPublishResult",
    "CopilotAssistChannelAdapter",
    "DevtoChannelAdapter",
    "DiscourseChannelAdapter",
    "DraftStatus",
    "GitHubGrowthService",
    "GitHubIssueChannelAdapter",
    "GrowthChannelAdapterRegistry",
    "GrowthHubState",
    "GrowthHubStore",
    "GrowthProject",
    "HashnodeChannelAdapter",
    "PlatformCatalogItem",
    "RepoReferrer",
    "RepoTrafficSnapshot",
    "generate_channel_draft",
]
