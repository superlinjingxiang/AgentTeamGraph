"""Layer-2 pluggable worker adapter hierarchy, registry, and inbound approval gateway."""

from agentteamgraph.adapters.approval_gateway import (
    BaseInboundApprovalChannel,
    FeishuCardApprovalChannel,
    InboundApprovalError,
    InboundApprovalEvent,
    InboundApprovalGateway,
)
from agentteamgraph.adapters.base import (
    BaseArtifactAdapter,
    BaseProtocolBridgeAdapter,
    BaseWorkerAdapter,
)
from agentteamgraph.adapters.cli_agent import CliAgentAdapter
from agentteamgraph.adapters.context import (
    AdapterCategory,
    AdapterExecutionContext,
    HealthCheckResult,
)
from agentteamgraph.adapters.execplan_export import ExecPlanExportAdapter
from agentteamgraph.adapters.feishu import FeishuAdapter
from agentteamgraph.adapters.github_issue import GitHubAdapter, GitHubIssueAdapter
from agentteamgraph.adapters.gitlab import GitLabAdapter
from agentteamgraph.adapters.http_base import (
    BaseCiAdapter,
    BaseHttpIntegrationAdapter,
    BaseNotificationAdapter,
    BaseScmAdapter,
    BasicAuthStrategy,
    BearerTokenAuthStrategy,
    FeishuTenantTokenAuthStrategy,
    FeishuWebhookSignAuthStrategy,
    HeaderTokenAuthStrategy,
    HttpAuthStrategy,
    JenkinsCrumbAuthStrategy,
    NoAuthStrategy,
)
from agentteamgraph.adapters.jenkins import JenkinsAdapter
from agentteamgraph.adapters.local_tool import LocalToolAdapter
from agentteamgraph.adapters.mcp_bridge import (
    BaseMcpTransport,
    McpWorkerAdapter,
    SseMcpTransport,
    StdioMcpTransport,
    StreamableHttpMcpTransport,
)
from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.adapters.subprocess_base import BaseSubprocessAdapter, ProcessRunResult

__all__ = [
    "AdapterCategory",
    "AdapterExecutionContext",
    "AdapterRegistry",
    "BaseArtifactAdapter",
    "BaseCiAdapter",
    "BaseHttpIntegrationAdapter",
    "BaseInboundApprovalChannel",
    "BaseMcpTransport",
    "BaseNotificationAdapter",
    "BaseProtocolBridgeAdapter",
    "BaseScmAdapter",
    "BaseSubprocessAdapter",
    "BaseWorkerAdapter",
    "BasicAuthStrategy",
    "BearerTokenAuthStrategy",
    "CliAgentAdapter",
    "ExecPlanExportAdapter",
    "FeishuAdapter",
    "FeishuCardApprovalChannel",
    "FeishuTenantTokenAuthStrategy",
    "FeishuWebhookSignAuthStrategy",
    "GitHubAdapter",
    "GitHubIssueAdapter",
    "GitLabAdapter",
    "HeaderTokenAuthStrategy",
    "HealthCheckResult",
    "HttpAuthStrategy",
    "InboundApprovalError",
    "InboundApprovalEvent",
    "InboundApprovalGateway",
    "JenkinsAdapter",
    "JenkinsCrumbAuthStrategy",
    "LocalToolAdapter",
    "McpWorkerAdapter",
    "NoAuthStrategy",
    "ProcessRunResult",
    "SseMcpTransport",
    "StdioMcpTransport",
    "StreamableHttpMcpTransport",
]
