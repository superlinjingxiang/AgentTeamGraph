export interface NorthStar {
  target_monthly_revenue: number;
  current_monthly_revenue: number;
  gap_monthly_revenue: number;
  progress_pct: number;
  currency: string;
  target_date?: string | null;
  notes: string;
}

export interface TrackConfig {
  id: string;
  name: string;
  pack: string;
  priority: number;
  weekly_hours_cap: number;
  target_monthly_revenue: number;
  current_monthly_revenue: number;
  monetization_model: string;
}

export interface RepoTelemetry {
  repo_name: string;
  owner: string;
  track_id: string;
  role: string;
  source: string;
  is_private: boolean;
  primary_language: string;
  description: string;
  days_since_last_push: number | null;
  has_agents_md: boolean;
  has_tasks_md: boolean;
  has_tests: boolean;
  backlog: {
    source_file: string;
    completed: number;
    in_progress: number;
    pending: number;
    blocked: number;
    next_task_id?: string | null;
    next_task_title?: string | null;
  };
  detected_signals: string[];
  scan_error?: string | null;
}

export interface TrackDiagnosis {
  track_id: string;
  track_name: string;
  pack: string;
  stage: string;
  health_score: number;
  cashflow_proximity_score: number;
  recommended_weekly_hours: number;
  bottleneck: string;
  revenue_thesis: string;
  key_findings: string[];
  immediate_focus: string[];
}

export interface WorkOrder {
  id: string;
  track_id: string;
  repo_name: string;
  title: string;
  objective: string;
  rationale: string;
  expected_revenue_impact: string;
  effort_hours: number;
  priority_rank: number;
  adapter_type: string;
  risk_level: string;
  status: string;
  acceptance_criteria: string[];
  created_by_pack: string;
}

export interface PendingApprovalPayload {
  thread_id: string;
  plan_id: string;
  prompt: string;
  work_orders: WorkOrder[];
  previews: Record<string, string>;
}

export interface ExecutivePlan {
  plan_id: string;
  thread_id: string;
  created_at: string;
  north_star_summary: string;
  strategic_verdict: string;
  weekly_time_allocation: Record<string, number>;
  diagnoses: TrackDiagnosis[];
  work_orders: WorkOrder[];
  markdown_brief: string;
}

export interface RevenueEntry {
  id: string;
  track_id: string;
  period_month: string;
  amount: number;
  currency: string;
  category: string;
  note: string;
  created_at: string;
}

export interface RunEvent {
  id: string;
  thread_id: string;
  node_name: string;
  event_type: string;
  summary: string;
  created_at: string;
}

export interface ChatMessage {
  id: string;
  thread_id: string;
  role: string;
  agent_name: string;
  content: string;
  created_at: string;
}

export interface OverviewResponse {
  founder_name: string;
  weekly_hours_budget: number;
  demo_mode: boolean;
  llm_mode: string;
  north_star: NorthStar;
  tracks: TrackConfig[];
  telemetry: RepoTelemetry[];
  latest_plan: ExecutivePlan | null;
  pending_approval: PendingApprovalPayload | null;
  work_orders: Array<{
    work_order: WorkOrder;
    dispatch_result: {
      status: string;
      summary: string;
      artifact_path?: string | null;
      external_url?: string | null;
    } | null;
    thread_id: string;
    plan_id: string;
  }>;
  revenue_entries: RevenueEntry[];
  monthly_by_track: Record<string, number>;
  run_events: RunEvent[];
}

// ---------------------------------------------------------------------------
// v0.2 / v0.3 Hierarchical Control-Plane Types
// ---------------------------------------------------------------------------

export interface HealthResponse {
  status: string;
  demo_mode: boolean;
  llm_mode: string;
  storage_backend: string;
  checkpointer_backend: string;
  db_healthy: boolean;
  auth_mode: string;
  integrations_count: number;
  portfolio_file: string;
  tracks_count: number;
}

export interface IntegrationSummary {
  id: string;
  kind: string;
  description?: string;
  enabled: boolean;
  timeout_seconds?: number;
  mode?: string;
  command?: string | null;
  base_url?: string | null;
  owner?: string | null;
  use_gh_cli?: boolean;
  cli_binary?: string | null;
  cli_identity?: string | null;
  transport?: string | null;
  url?: string | null;
  has_auth?: boolean;
  allowed_tools?: string[];
  allow_write?: boolean;
}

export interface PresetSummary {
  preset_id: string;
  display_name: string;
  version: string;
  description: string;
  executive_role: string;
  default_objective: string;
  default_agent_count: number;
  default_agents: string[];
  guardrails: string[];
  metadata?: Record<string, unknown>;
}

export interface WorkspaceMount {
  id: string;
  name: string;
  root_path: string;
  repo_url?: string | null;
  access_mode: "read_only" | "read_write";
  allowed_globs: string[];
  denied_globs: string[];
  description: string;
}

export interface ExecutionBudget {
  max_rounds: number;
  max_spawned_agents: number;
  max_tree_depth: number;
  max_concurrent_agents: number;
  default_task_timeout_seconds: number;
}

export type AgentStatus =
  | "proposed"
  | "idle"
  | "running"
  | "waiting_hitl"
  | "blocked"
  | "completed"
  | "terminated"
  | "failed";

export type ExecutionMode =
  | "langgraph_prompt"
  | "pack_subgraph"
  | "worker_adapter"
  | "deep_agent";

export type RiskLevel = "read_only" | "write_low" | "write_high";

export interface SubAgentProfile {
  name: string;
  description: string;
  system_prompt: string;
  mode?: "isolated" | "fork";
  model_tier?: "fast" | "reasoning" | "worker" | null;
}

export interface AgentSpec {
  agent_id: string;
  mission_id: string;
  parent_id: string | null;
  depth: number;
  name: string;
  role: string;
  mission: string;
  system_prompt: string;
  output_contract: string;
  workspace_ids: string[];
  allowed_paths: string[];
  allowed_adapters: string[];
  allowed_local_tools: string[];
  allowed_mcp_servers: string[];
  allowed_integration_profiles: string[];
  risk_ceiling: RiskLevel;
  execution_mode: ExecutionMode;
  pack_id: string | null;
  model_tier: "fast" | "reasoning" | "worker";
  context_mode: "isolated" | "fork";
  subagent_profiles: SubAgentProfile[];
  use_code_interpreter: boolean;
  timeout_seconds: number;
  max_retries: number;
  status: AgentStatus;
  created_by: string;
  created_at: string;
  updated_at: string;
  termination_reason: string;
}

export interface AgentTreeNode extends AgentSpec {
  children: AgentTreeNode[];
}

export interface MissionSpec {
  mission_id: string;
  title: string;
  raw_prompt: string;
  executive_role: string;
  objective: string;
  success_criteria: string[];
  workspaces: WorkspaceMount[];
  budget: ExecutionBudget;
  preset: string | null;
  policy_rules: string[];
  integration_profile_ids: string[];
  metadata?: Record<string, unknown>;
}

export interface MissionSummary {
  mission_id: string;
  thread_id: string;
  title: string;
  preset: string | null;
  status: string;
  executive_role: string;
  objective: string;
  workspace_count: number;
  max_rounds: number;
  created_at: string;
  updated_at: string;
}

export interface MissionListResponse {
  count: number;
  missions: MissionSpec[];
  summaries?: MissionSummary[];
}

export interface MissionCreateResponse {
  mission_id: string;
  thread_id: string;
  mission: MissionSpec;
  root_agent: AgentSpec;
  agents: AgentSpec[];
}

export interface EvaluationVerdict {
  round_index: number;
  decision:
    | "converge"
    | "iterate"
    | "spawn_and_iterate"
    | "escalate_hitl"
    | "abort_budget";
  summary: string;
  completed_criteria: string[];
  remaining_gaps: string[];
  terminate_agent_ids?: string[];
  work_orders_for_approval?: WorkOrder[];
}

export interface AgentFeedback {
  assignment_id: string;
  agent_id: string;
  agent_name: string;
  round_index: number;
  status: "completed" | "blocked" | "failed";
  summary: string;
  key_findings: string[];
  evidence_paths: string[];
  blockers: string[];
  needs_human_input: boolean;
  human_question: string;
  completed_at: string;
}

export interface AssignmentRecord {
  assignment_id: string;
  mission_id: string;
  agent_id: string;
  round_index: number;
  status: string;
  assignment?: {
    title?: string;
    instruction?: string;
    focus_paths?: string[];
    acceptance_criteria?: string[];
  };
  feedback?: AgentFeedback | null;
  started_at?: string;
  finished_at?: string | null;
}

export interface MissionReportResponse {
  mission_id: string;
  mission: MissionSpec;
  agents: AgentSpec[];
  agent_tree: AgentTreeNode[];
  agent_count: number;
  rounds: EvaluationVerdict[];
  latest_verdict: EvaluationVerdict | null;
  open_blockers: string[];
  assignments: AssignmentRecord[];
  artifact_paths: string[];
  markdown_report: string;
}

export interface MissionPendingApproval {
  kind?: string;
  mission_id?: string;
  thread_id?: string;
  plan_id?: string;
  prompt?: string;
  pending_spawns?: AgentSpec[];
  work_orders?: WorkOrder[];
  previews?: Record<string, string>;
}

export interface ApprovalDecisionPayload {
  work_order_id: string;
  action: "approve" | "reject";
  reviewer_note?: string;
}

export interface AgentSpawnPayload {
  mission_id: string;
  parent_id: string;
  name: string;
  role: string;
  system_prompt: string;
  mission?: string;
  workspace_ids?: string[];
  allowed_paths?: string[];
  allowed_adapters?: string[];
  risk_ceiling: RiskLevel;
  execution_mode: ExecutionMode;
  subagent_profiles?: SubAgentProfile[];
  use_code_interpreter?: boolean;
  timeout_seconds?: number;
}

// ---------------------------------------------------------------------------
// Live Read-Only Session Observer Types (Antigravity, etc.)
// ---------------------------------------------------------------------------

export type ObservedSessionStatus = "active" | "idle" | "waiting" | "error";

export type ActivityPhase =
  | "coding"
  | "testing"
  | "researching"
  | "browsing"
  | "reviewing"
  | "planning"
  | "waiting"
  | "idle"
  | "error";

export interface ObservedStep {
  title: string;
  status: string;
}

export interface ObservedToolCall {
  name: string;
  summary: string;
  target: string;
}

export interface ObservedEvent {
  step_index: number;
  timestamp: string;
  kind: "user" | "thought" | "assistant" | "tool" | "system" | "error";
  title: string;
  detail: string;
  status: string;
  exit_code?: number | null;
  tool_calls: ObservedToolCall[];
}

export interface ObservedSubagentRef {
  conversation_id: string;
  role: string;
  type_name: string;
  model: string;
  spawned_at: string;
  prompt_preview: string;
}

export interface ObservedTokenUsage {
  input_tokens: number;
  cache_read_tokens: number;
  output_tokens: number;
}

export interface ObservedSessionSummary {
  session_id: string;
  source: string;
  title: string;
  status: ObservedSessionStatus;
  activity_phase?: ActivityPhase;
  current_task?: string;
  active_files?: string[];
  mission_label?: string;
  is_subagent: boolean;
  parent_session_id?: string | null;
  role: string;
  agent_type: string;
  model: string;
  workspace: string;
  current_focus: string;
  current_thought: string;
  latest_action: string;
  latest_event_kind: string;
  steps_total: number;
  steps_done: number;
  step_count: number;
  tool_call_count: number;
  error_count: number;
  last_activity_at: string;
  seconds_since_activity: number;
  child_ids: string[];
  children: ObservedSessionSummary[];
  tokens: ObservedTokenUsage;
}

export interface ObservedSessionDetail extends ObservedSessionSummary {
  steps: ObservedStep[];
  recent_thoughts: ObservedEvent[];
  subagents: ObservedSubagentRef[];
  events: ObservedEvent[];
}

export interface ObserverSourceStatus {
  source_id: string;
  label: string;
  available: boolean;
  session_count: number;
  active_count: number;
  detail: string;
}

export interface SessionsSnapshotResponse {
  total_sessions: number;
  root_count: number;
  active_count: number;
  subagent_count: number;
  error_count: number;
  sources: ObserverSourceStatus[];
  sessions: ObservedSessionSummary[];
  flat_sessions: ObservedSessionSummary[];
}
