"""Domain schemas for VentureGraph portfolios, telemetry, plans, work orders, and HITL."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


class LifecycleStage(StrEnum):
    IDEA = "idea"
    MVP = "mvp"
    VALIDATION = "validation"
    DISTRIBUTION = "distribution"
    MONETIZATION = "monetization"
    SCALE = "scale"


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    WRITE_LOW = "write_low"
    WRITE_HIGH = "write_high"


class AdapterType(StrEnum):
    EXECPLAN_EXPORT = "execplan_export"
    GITHUB_ISSUE = "github_issue"
    CLI_AGENT = "cli_agent"
    LOCAL_TOOL = "local_tool"
    MCP_TOOL = "mcp_tool"


class WorkOrderStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


class ApprovalAction(StrEnum):
    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class RevenueGoal(BaseModel):
    target_monthly_revenue: float = Field(gt=0, description="Monthly revenue North Star target.")
    current_monthly_revenue: float = Field(default=0.0, ge=0)
    currency: str = Field(default="CNY")
    target_date: str | None = None
    notes: str = ""

    @property
    def gap_monthly_revenue(self) -> float:
        return max(0.0, self.target_monthly_revenue - self.current_monthly_revenue)

    @property
    def progress_pct(self) -> float:
        if self.target_monthly_revenue <= 0:
            return 0.0
        return round(
            min(100.0, (self.current_monthly_revenue / self.target_monthly_revenue) * 100.0), 1
        )


class RepoRef(BaseModel):
    name: str
    owner: str | None = None
    role: str = ""
    source: str = Field(default="github", description="github | local | demo")
    local_path: str | None = None
    default_branch: str | None = None


class LocalToolConfig(BaseModel):
    id: str
    description: str = ""
    command: str
    args_template: list[str] = Field(default_factory=list)
    working_dir: str | None = None
    allow_write: bool = False
    timeout_seconds: int = Field(default=60, ge=5, le=600)


class CliAgentConfig(BaseModel):
    command: str = "codex"
    args_template: list[str] = Field(default_factory=lambda: ["exec", "{prompt_file}"])
    working_dir_policy: str = "repo_local_path"


class McpServerConfig(BaseModel):
    id: str
    transport: str = Field(default="stdio", description="stdio | sse")
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class AdaptersConfig(BaseModel):
    default_coding_adapter: AdapterType = AdapterType.EXECPLAN_EXPORT
    github_issues_enabled: bool = True
    cli_agent: CliAgentConfig = Field(default_factory=CliAgentConfig)
    local_tools: list[LocalToolConfig] = Field(default_factory=list)
    mcp_servers: list[McpServerConfig] = Field(default_factory=list)


class GitHubConfig(BaseModel):
    owner: str = ""
    use_gh_cli: bool = True
    include_private: bool = True


class TrackConfig(BaseModel):
    id: str
    name: str
    pack: str = Field(description="content_media | quant_research | opportunity_discovery")
    priority: int = Field(default=1, ge=1, le=10)
    weekly_hours_cap: float = Field(default=6.0, ge=0.5, le=80.0)
    target_monthly_revenue: float = Field(default=10000.0, ge=0.0)
    current_monthly_revenue: float = Field(default=0.0, ge=0.0)
    monetization_model: str = ""
    repos: list[RepoRef] = Field(default_factory=list)


class PortfolioConfig(BaseModel):
    founder_name: str = "Solo Builder"
    timezone: str = "UTC"
    weekly_hours_budget: float = Field(default=20.0, gt=0)
    north_star: RevenueGoal
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    tracks: list[TrackConfig] = Field(default_factory=list)
    adapters: AdaptersConfig = Field(default_factory=AdaptersConfig)


class TaskBacklogSummary(BaseModel):
    source_file: str = ""
    completed: int = 0
    in_progress: int = 0
    pending: int = 0
    blocked: int = 0
    next_task_id: str | None = None
    next_task_title: str | None = None
    blocked_items: list[str] = Field(default_factory=list)

    @property
    def total(self) -> int:
        return self.completed + self.in_progress + self.pending + self.blocked

    @property
    def completion_pct(self) -> float:
        if self.total == 0:
            return 0.0
        return round((self.completed / self.total) * 100.0, 1)


class CommitSummary(BaseModel):
    sha: str
    date: str
    message: str


class RepoTelemetry(BaseModel):
    repo_name: str
    owner: str = ""
    track_id: str = ""
    role: str = ""
    source: str = "github"
    is_private: bool = False
    primary_language: str = ""
    description: str = ""
    last_pushed_at: str | None = None
    days_since_last_push: int | None = None
    top_level_files: list[str] = Field(default_factory=list)
    has_agents_md: bool = False
    has_plans_md: bool = False
    has_tasks_md: bool = False
    has_tests: bool = False
    has_ci: bool = False
    readme_excerpt: str = ""
    plan_excerpt: str = ""
    recent_commits: list[CommitSummary] = Field(default_factory=list)
    backlog: TaskBacklogSummary = Field(default_factory=TaskBacklogSummary)
    open_issues_count: int = 0
    detected_signals: list[str] = Field(default_factory=list)
    scan_error: str | None = None


class TrackDiagnosis(BaseModel):
    track_id: str
    track_name: str
    pack: str
    stage: LifecycleStage
    health_score: int = Field(ge=0, le=100)
    cashflow_proximity_score: int = Field(ge=0, le=100)
    recommended_weekly_hours: float = Field(ge=0)
    bottleneck: str
    revenue_thesis: str
    key_findings: list[str] = Field(default_factory=list)
    immediate_focus: list[str] = Field(default_factory=list)


class WorkOrder(BaseModel):
    id: str = Field(default_factory=lambda: new_id("wo"))
    track_id: str
    repo_name: str
    title: str
    objective: str
    rationale: str = ""
    expected_revenue_impact: str = ""
    effort_hours: float = Field(default=2.0, gt=0)
    priority_rank: int = Field(default=1, ge=1)
    adapter_type: AdapterType = AdapterType.EXECPLAN_EXPORT
    risk_level: RiskLevel = RiskLevel.READ_ONLY
    payload: dict[str, Any] = Field(default_factory=dict)
    acceptance_criteria: list[str] = Field(default_factory=list)
    status: WorkOrderStatus = WorkOrderStatus.DRAFT
    created_by_pack: str = ""


class ApprovalDecision(BaseModel):
    work_order_id: str
    action: ApprovalAction
    edited_payload: dict[str, Any] | None = None
    reviewer_note: str = ""


class DispatchResult(BaseModel):
    work_order_id: str
    adapter_type: AdapterType
    status: WorkOrderStatus
    dry_run: bool = False
    summary: str
    artifact_path: str | None = None
    external_url: str | None = None
    output_excerpt: str = ""
    executed_at: str = Field(default_factory=utc_now_iso)


class RevenueEntry(BaseModel):
    id: str = Field(default_factory=lambda: new_id("rev"))
    track_id: str
    period_month: str = Field(description="YYYY-MM")
    amount: float
    currency: str = "CNY"
    category: str = Field(default="revenue", description="revenue | expense")
    note: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class ExecutivePlan(BaseModel):
    plan_id: str = Field(default_factory=lambda: new_id("plan"))
    thread_id: str
    created_at: str = Field(default_factory=utc_now_iso)
    north_star_summary: str
    strategic_verdict: str
    weekly_time_allocation: dict[str, float] = Field(default_factory=dict)
    diagnoses: list[TrackDiagnosis] = Field(default_factory=list)
    work_orders: list[WorkOrder] = Field(default_factory=list)
    markdown_brief: str = ""


class PendingApprovalPayload(BaseModel):
    thread_id: str
    plan_id: str
    prompt: str
    work_orders: list[WorkOrder]
    previews: dict[str, str] = Field(default_factory=dict)
