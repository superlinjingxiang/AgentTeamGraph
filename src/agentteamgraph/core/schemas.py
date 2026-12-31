"""Domain schemas for AgentTeamGraph portfolios, telemetry, plans, work orders, and HITL."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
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
    FEISHU = "feishu"
    GITLAB = "gitlab"
    JENKINS = "jenkins"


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
    param_patterns: dict[str, str] = Field(default_factory=dict)


DEFAULT_CODEX_ARGS_TEMPLATE: tuple[str, ...] = (
    "exec",
    "--sandbox",
    "{sandbox}",
    "--cd",
    "{working_dir}",
    "--skip-git-repo-check",
    "--ignore-user-config",
    "--color",
    "never",
    "-o",
    "{output_file}",
    "-",
)


class CliAgentConfig(BaseModel):
    command: str = "codex"
    args_template: list[str] = Field(default_factory=lambda: list(DEFAULT_CODEX_ARGS_TEMPLATE))
    model: str | None = None
    working_dir_policy: str = "repo_local_path"
    timeout_seconds: int = Field(default=600, ge=30, le=3600)


class McpServerConfig(BaseModel):
    id: str
    transport: str = Field(default="stdio", description="stdio | streamable_http | http | sse")
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    bearer_token_ref: str | None = None
    timeout_seconds: int = Field(default=30, ge=1, le=3600)
    sse_read_timeout_seconds: int = Field(default=300, ge=5, le=3600)
    allowed_tools: list[str] = Field(default_factory=list)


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
    agent_id: str = ""
    workspace_id: str = ""
    integration_profile_id: str | None = None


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


# ---------------------------------------------------------------------------
# v0.2 Generic Hierarchical Control-Plane Schemas
# ---------------------------------------------------------------------------


class AgentStatus(StrEnum):
    PROPOSED = "proposed"
    IDLE = "idle"
    RUNNING = "running"
    WAITING_HITL = "waiting_hitl"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    TERMINATED = "terminated"
    FAILED = "failed"


class ExecutionMode(StrEnum):
    LANGGRAPH_PROMPT = "langgraph_prompt"
    PACK_SUBGRAPH = "pack_subgraph"
    WORKER_ADAPTER = "worker_adapter"
    DEEP_AGENT = "deep_agent"
    CLI_AGENT = "cli_agent"


class WorkspaceAccessMode(StrEnum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class WorkspaceMount(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ws"))
    name: str
    root_path: str
    repo_url: str | None = None
    access_mode: WorkspaceAccessMode = WorkspaceAccessMode.READ_ONLY
    allowed_globs: list[str] = Field(default_factory=lambda: ["**/*"])
    denied_globs: list[str] = Field(
        default_factory=lambda: [".env*", ".local/**", ".git/**", "**/*.pem", "**/*.key"]
    )
    description: str = ""


class ExecutionBudget(BaseModel):
    max_rounds: int = Field(default=3, ge=1, le=20)
    max_spawned_agents: int = Field(default=8, ge=1, le=32)
    max_tree_depth: int = Field(default=2, ge=1, le=4)
    max_concurrent_agents: int = Field(default=4, ge=1, le=16)
    default_task_timeout_seconds: int = Field(default=180, ge=10, le=1800)


class SubAgentProfile(BaseModel):
    """Profile for an L2 dynamic sub-agent team member orchestrated by an L1 Deep Agent Team Lead."""

    name: str
    description: str
    system_prompt: str
    mode: Literal["isolated", "fork"] = "isolated"
    model_tier: Literal["fast", "reasoning", "worker"] | None = None


class AgentSpec(BaseModel):
    agent_id: str = Field(default_factory=lambda: new_id("agt"))
    mission_id: str = ""
    parent_id: str | None = None
    depth: int = Field(default=0, ge=0)
    name: str
    role: str
    mission: str
    system_prompt: str
    output_contract: str = (
        "Return concise structured findings, evidence paths, and actionable recommendations."
    )

    # Scoped permissions (strictly attenuated from parent)
    workspace_ids: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    allowed_adapters: list[AdapterType] = Field(
        default_factory=lambda: [AdapterType.EXECPLAN_EXPORT]
    )
    allowed_local_tools: list[str] = Field(default_factory=list)
    allowed_mcp_servers: list[str] = Field(default_factory=list)
    allowed_integration_profiles: list[str] = Field(default_factory=list)
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY

    # Execution behavior
    execution_mode: ExecutionMode = ExecutionMode.LANGGRAPH_PROMPT
    pack_id: str | None = None
    model_tier: Literal["fast", "reasoning", "worker"] = "worker"
    context_mode: Literal["isolated", "fork"] = "isolated"
    subagent_profiles: list[SubAgentProfile] = Field(default_factory=list)
    use_code_interpreter: bool = True
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=1, ge=0, le=3)

    # Lifecycle metadata
    status: AgentStatus = AgentStatus.PROPOSED
    created_by: str = "executive_orchestrator"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    termination_reason: str = ""


class AgentAssignment(BaseModel):
    assignment_id: str = Field(default_factory=lambda: new_id("asg"))
    mission_id: str
    agent_id: str
    round_index: int = Field(default=1, ge=1)
    title: str
    instruction: str
    focus_paths: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    dry_run: bool = True


class AgentFeedback(BaseModel):
    assignment_id: str
    agent_id: str
    agent_name: str
    round_index: int
    status: Literal["completed", "blocked", "failed"]
    summary: str
    key_findings: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    proposed_work_orders: list[WorkOrder] = Field(default_factory=list)
    proposed_subagents: list[AgentSpec] = Field(default_factory=list)
    needs_human_input: bool = False
    human_question: str = ""
    completed_at: str = Field(default_factory=utc_now_iso)


class MissionSpec(BaseModel):
    mission_id: str = Field(default_factory=lambda: new_id("msn"))
    title: str
    raw_prompt: str
    executive_role: str = "Chief Engineering & Strategy Orchestrator"
    objective: str
    success_criteria: list[str] = Field(default_factory=list)
    workspaces: list[WorkspaceMount] = Field(default_factory=list)
    budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    preset: str | None = None
    policy_rules: list[str] = Field(default_factory=list)
    integration_profile_ids: list[str] = Field(default_factory=list)
    adapters: AdaptersConfig = Field(default_factory=AdaptersConfig)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_portfolio(cls, portfolio: PortfolioConfig) -> MissionSpec:
        """Convert a v0.1 solo-founder PortfolioConfig into a v0.2 MissionSpec."""
        ns = portfolio.north_star
        workspaces: list[WorkspaceMount] = []
        seen_keys: set[tuple[str, str]] = set()
        for track in portfolio.tracks:
            for repo in track.repos:
                root_path = repo.local_path or repo.name
                key = (repo.name, root_path)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                repo_url: str | None = None
                if repo.source == "github" and (repo.owner or portfolio.github.owner):
                    owner = repo.owner or portfolio.github.owner
                    repo_url = f"https://github.com/{owner}/{repo.name}"
                workspaces.append(
                    WorkspaceMount(
                        name=repo.name,
                        root_path=root_path,
                        repo_url=repo_url,
                        access_mode=WorkspaceAccessMode.READ_ONLY,
                        description=repo.role or f"Track `{track.name}` ({track.pack}) repository",
                    )
                )

        raw_prompt = (
            f"Guide {portfolio.founder_name} from {ns.current_monthly_revenue:,.0f} to "
            f"{ns.target_monthly_revenue:,.0f} {ns.currency}/month across "
            f"{len(portfolio.tracks)} track(s) within {portfolio.weekly_hours_budget}h/week."
        )
        return cls(
            title=f"{portfolio.founder_name} Portfolio Mission",
            raw_prompt=raw_prompt,
            executive_role="Solo-Founder Chief-of-Staff",
            objective=(
                f"Close the {ns.gap_monthly_revenue:,.0f} {ns.currency}/month revenue gap toward "
                f"{ns.target_monthly_revenue:,.0f} {ns.currency}/month while honoring weekly time caps."
            ),
            success_criteria=[
                f"Allocate <= {portfolio.weekly_hours_budget}h/week toward highest cashflow-proximity tracks.",
                "Produce evidence-backed diagnoses and prioritized WorkOrders for active tracks.",
                "Gate all external side effects behind explicit HITL approval and pack guardrails.",
            ],
            workspaces=workspaces,
            preset="solo_founder",
            policy_rules=[
                "Read-only repository scanning and planning run autonomously.",
                "All external side-effect WorkOrders require explicit HITL approval.",
                "Quant research pack is strictly limited to research, backtesting, and paper trading.",
            ],
            adapters=portfolio.adapters.model_copy(deep=True),
            metadata={
                "founder_name": portfolio.founder_name,
                "timezone": portfolio.timezone,
                "weekly_hours_budget": portfolio.weekly_hours_budget,
                "north_star": ns.model_dump(mode="json"),
                "github": portfolio.github.model_dump(mode="json"),
                "tracks": [t.model_dump(mode="json") for t in portfolio.tracks],
            },
        )


class EvaluationVerdict(BaseModel):
    round_index: int
    decision: Literal[
        "converge",
        "iterate",
        "spawn_and_iterate",
        "escalate_hitl",
        "abort_budget",
    ]
    summary: str
    completed_criteria: list[str] = Field(default_factory=list)
    remaining_gaps: list[str] = Field(default_factory=list)
    next_assignments: list[AgentAssignment] = Field(default_factory=list)
    spawn_requests: list[AgentSpec] = Field(default_factory=list)
    terminate_agent_ids: list[str] = Field(default_factory=list)
    work_orders_for_approval: list[WorkOrder] = Field(default_factory=list)
