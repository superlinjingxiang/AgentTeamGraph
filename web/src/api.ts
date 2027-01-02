import type {
  AgentSpec,
  AgentSpawnPayload,
  AgentTreeNode,
  ApprovalDecisionPayload,
  ChannelAccountSummary,
  ChannelDeliveryMode,
  ChannelDraftPost,
  ChannelPlatform,
  ChannelPublishResult,
  ChatMessage,
  DraftStatus,
  ExperimentListResponse,
  ExperimentRecord,
  ExperimentRunPayload,
  ExperimentVerdict,
  GrowthHubStateResponse,
  GrowthProject,
  HealthResponse,
  IntegrationSummary,
  MissionCreateResponse,
  MissionListResponse,
  MissionPendingApproval,
  MissionReportResponse,
  ObservedSessionDetail,
  OverviewResponse,
  PresetSummary,
  RepoTrafficSnapshot,
  SessionsSnapshotResponse,
} from "./types";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const raw = await res.text();
    let message = raw || `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(raw) as { detail?: unknown };
      if (typeof parsed.detail === "string") {
        message = parsed.detail;
      }
    } catch {
      // Keep raw text when response body is not JSON.
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export const api = {
  getHealth: () => jsonFetch<HealthResponse>("/api/health"),
  getIntegrations: () =>
    jsonFetch<{ count: number; profiles: IntegrationSummary[] }>("/api/integrations"),
  getPresets: () => jsonFetch<{ count: number; presets: PresetSummary[] }>("/api/presets"),
  getOverview: () => jsonFetch<OverviewResponse>("/api/overview"),
  triggerScan: () => jsonFetch<{ scanned_count: number }>("/api/scan", { method: "POST" }),
  runPlan: (focusTrack?: string, instruction = "") =>
    jsonFetch<Record<string, unknown>>("/api/runs/plan", {
      method: "POST",
      body: JSON.stringify({
        focus_track: focusTrack || null,
        focus_instruction: instruction,
      }),
    }),
  getPendingApproval: (threadId: string) =>
    jsonFetch<MissionPendingApproval>(`/api/approvals/${encodeURIComponent(threadId)}`),
  resumeApproval: (
    threadId: string,
    payload: {
      mode?: "approve_all" | "reject_all";
      decisions?: ApprovalDecisionPayload[];
      spawn_decisions?: ApprovalDecisionPayload[];
    },
  ) =>
    jsonFetch<Record<string, unknown>>(`/api/approvals/${encodeURIComponent(threadId)}/resume`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  addRevenue: (body: {
    track_id: string;
    period_month: string;
    amount: number;
    category: string;
    note: string;
  }) =>
    jsonFetch<Record<string, unknown>>("/api/revenue", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getChat: (threadId: string) =>
    jsonFetch<{ thread_id: string; messages: ChatMessage[] }>(
      `/api/chat/${encodeURIComponent(threadId)}`,
    ),
  sendChat: (threadId: string, message: string) =>
    jsonFetch<ChatMessage>(`/api/chat/${encodeURIComponent(threadId)}`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),

  // v0.2 / v0.3 Control Plane API
  listMissions: () => jsonFetch<MissionListResponse>("/api/missions"),
  listAgents: (missionId?: string) =>
    jsonFetch<{ count: number; agents: AgentSpec[]; tree: AgentTreeNode[] }>(
      missionId ? `/api/agents?mission_id=${encodeURIComponent(missionId)}` : "/api/agents",
    ),
  createMission: (body: {
    prompt: string;
    workspace_paths: string[];
    executive_role?: string;
    preset?: string | null;
    max_rounds?: number;
  }) =>
    jsonFetch<MissionCreateResponse>("/api/missions", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  runMission: (missionId: string, body?: { instruction?: string; dry_run?: boolean }) =>
    jsonFetch<Record<string, unknown>>(
      `/api/missions/${encodeURIComponent(missionId)}/run`,
      {
        method: "POST",
        body: JSON.stringify({
          instruction: body?.instruction ?? "",
          dry_run: body?.dry_run ?? true,
        }),
      },
    ),
  getMissionReport: (missionId: string) =>
    jsonFetch<MissionReportResponse>(
      `/api/missions/${encodeURIComponent(missionId)}/report?include_agent_feedbacks=true`,
    ),
  spawnAgent: (body: AgentSpawnPayload) =>
    jsonFetch<{ status: string; requires_hitl: boolean; agent: AgentSpec }>("/api/agents", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  terminateAgent: (agentId: string, reason: string, cascade = true) =>
    jsonFetch<{
      status: string;
      terminated_count: number;
      terminated_agent_ids: string[];
    }>(`/api/agents/${encodeURIComponent(agentId)}/terminate`, {
      method: "POST",
      body: JSON.stringify({ reason, cascade }),
    }),

  // Evolution & Parallel Worktree Experiment Ledger API
  listExperiments: (params?: { repoPath?: string; mode?: string; limit?: number }) => {
    const q = new URLSearchParams();
    if (params?.repoPath) q.set("repo_path", params.repoPath);
    if (params?.mode) q.set("mode", params.mode);
    if (params?.limit) q.set("limit", String(params.limit));
    const qs = q.toString();
    return jsonFetch<ExperimentListResponse>(`/api/experiments${qs ? `?${qs}` : ""}`);
  },
  runExperiment: (payload: ExperimentRunPayload) =>
    jsonFetch<Record<string, unknown>>("/api/experiments/run", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateExperimentVerdict: (experimentId: string, verdict: ExperimentVerdict, lesson = "") =>
    jsonFetch<ExperimentRecord>(
      `/api/experiments/${encodeURIComponent(experimentId)}/verdict`,
      {
        method: "POST",
        body: JSON.stringify({ verdict, lesson }),
      },
    ),

  // Live Read-Only Session Observer API
  getSessions: (limit = 40, activeOnly = false, source?: string) => {
    const params = new URLSearchParams({
      limit: String(limit),
      active_only: activeOnly ? "true" : "false",
    });
    if (source && source !== "all") params.set("source", source);
    return jsonFetch<SessionsSnapshotResponse>(`/api/sessions?${params.toString()}`);
  },
  getSessionDetail: (sessionId: string, eventsLimit = 80) =>
    jsonFetch<ObservedSessionDetail>(
      `/api/sessions/${encodeURIComponent(sessionId)}?events_limit=${eventsLimit}`,
    ),

  // Open-Source Growth & Multi-Forum Channel Hub API
  getGrowthState: () => jsonFetch<GrowthHubStateResponse>("/api/growth/state"),
  upsertGrowthProject: (body: {
    project_id?: string;
    repo_full_name: string;
    display_name: string;
    repo_url?: string;
    tagline_zh?: string;
    tagline_en?: string;
    highlights?: string[];
    demo_url?: string;
    topics?: string[];
    target_audience?: string;
    enabled?: boolean;
  }) =>
    jsonFetch<{ project: GrowthProject }>("/api/growth/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteGrowthProject: (projectId: string) =>
    jsonFetch<{ deleted: boolean }>(`/api/growth/projects/${encodeURIComponent(projectId)}`, {
      method: "DELETE",
    }),
  importGitHubProjects: (owner?: string, limit = 15) =>
    jsonFetch<{ imported_count: number; imported: GrowthProject[] }>(
      "/api/growth/projects/import-github",
      {
        method: "POST",
        body: JSON.stringify({ owner: owner || null, limit }),
      },
    ),
  syncGrowthTraffic: (projectId: string) =>
    jsonFetch<{ traffic: RepoTrafficSnapshot }>(
      `/api/growth/projects/${encodeURIComponent(projectId)}/sync-traffic`,
      { method: "POST" },
    ),
  upsertGrowthChannel: (body: {
    channel_id?: string;
    platform: ChannelPlatform;
    display_name: string;
    delivery_mode: ChannelDeliveryMode;
    enabled: boolean;
    account_handle?: string;
    profile_url?: string;
    submit_url?: string;
    base_url?: string;
    target_section?: string;
    credential_ref?: string | null;
    secret_value?: string | null;
    clear_secret?: boolean;
    default_tags?: string[];
    tone_notes?: string;
    metadata?: Record<string, unknown>;
  }) =>
    jsonFetch<{ channel: ChannelAccountSummary }>("/api/growth/channels", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteGrowthChannel: (channelId: string) =>
    jsonFetch<{ deleted: boolean }>(`/api/growth/channels/${encodeURIComponent(channelId)}`, {
      method: "DELETE",
    }),
  generateGrowthDrafts: (projectId: string, channelIds: string[] = [], overwriteExisting = false) =>
    jsonFetch<{ generated_count: number; drafts: ChannelDraftPost[] }>(
      "/api/growth/drafts/generate",
      {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          channel_ids: channelIds,
          overwrite_existing: overwriteExisting,
        }),
      },
    ),
  upsertGrowthDraft: (body: {
    draft_id: string;
    project_id: string;
    channel_id: string;
    platform: ChannelPlatform;
    locale: string;
    title: string;
    body_markdown: string;
    tags: string[];
    submit_url: string;
    status: DraftStatus;
    published_url: string;
    notes: string;
  }) =>
    jsonFetch<{ draft: ChannelDraftPost }>("/api/growth/drafts", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteGrowthDraft: (draftId: string) =>
    jsonFetch<{ deleted: boolean }>(`/api/growth/drafts/${encodeURIComponent(draftId)}`, {
      method: "DELETE",
    }),
  publishGrowthDraft: (draftId: string, dryRun = true) =>
    jsonFetch<{ result: ChannelPublishResult; draft: ChannelDraftPost }>(
      `/api/growth/drafts/${encodeURIComponent(draftId)}/publish`,
      {
        method: "POST",
        body: JSON.stringify({ dry_run: dryRun }),
      },
    ),
};
