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
