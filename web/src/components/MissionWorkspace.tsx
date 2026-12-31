import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  FileText,
  FolderGit2,
  GitBranch,
  History,
  MessageSquareText,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import type {
  AgentSpawnPayload,
  ApprovalDecisionPayload,
  MissionPendingApproval,
  MissionReportResponse,
  MissionSummary,
} from "../types";
import { AgentTreePanel } from "./AgentTreePanel";
import {
  formatShortTime,
  MISSION_STATUS_STYLES,
  RISK_STYLES,
  VERDICT_STYLES,
} from "./statusStyles";

type DetailTab = "tree" | "rounds" | "feedbacks" | "report";

interface Props {
  summary: MissionSummary | null;
  report: MissionReportResponse | null;
  pendingApproval: MissionPendingApproval | null;
  loading: boolean;
  busy: string | null;
  autoRefresh: boolean;
  onToggleAutoRefresh: () => void;
  onRefresh: () => void;
  onRunMission: (missionId: string, dryRun: boolean) => Promise<void>;
  onResumeApproval: (
    threadId: string,
    payload: {
      mode?: "approve_all" | "reject_all";
      decisions?: ApprovalDecisionPayload[];
      spawn_decisions?: ApprovalDecisionPayload[];
    },
  ) => Promise<void>;
  onSpawnAgent: (payload: AgentSpawnPayload) => Promise<{ requires_hitl: boolean } | null>;
  onTerminateAgent: (agentId: string, reason: string, cascade: boolean) => Promise<boolean>;
}

export function MissionWorkspace({
  summary,
  report,
  pendingApproval,
  loading,
  busy,
  autoRefresh,
  onToggleAutoRefresh,
  onRefresh,
  onRunMission,
  onResumeApproval,
  onSpawnAgent,
  onTerminateAgent,
}: Props) {
  const { t } = useI18n();
  const [detailTab, setDetailTab] = useState<DetailTab>("tree");
  const [dryRun, setDryRun] = useState(true);
  const [spawnChoices, setSpawnChoices] = useState<Record<string, "approve" | "reject">>({});
  const [woChoices, setWoChoices] = useState<Record<string, "approve" | "reject">>({});

  useEffect(() => {
    setSpawnChoices({});
    setWoChoices({});
  }, [pendingApproval?.thread_id]);

  if (!summary && !report) {
    return (
      <div className="flex min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center">
        <GitBranch className="h-9 w-9 text-slate-500" aria-hidden="true" />
        <h3 className="mt-3 text-sm font-semibold text-slate-200">{t("workspace.emptyTitle")}</h3>
        <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-400">
          {t("workspace.emptyDesc")}
        </p>
      </div>
    );
  }

  const mission = report?.mission;
  const effectiveStatus = summary?.status ?? (pendingApproval ? "waiting_hitl" : "active");
  const statusCls = MISSION_STATUS_STYLES[effectiveStatus] ?? MISSION_STATUS_STYLES.active;
  const pendingSpawns = pendingApproval?.pending_spawns ?? [];
  const pendingOrders = pendingApproval?.work_orders ?? [];
  const hasPendingHitl = pendingSpawns.length > 0 || pendingOrders.length > 0;
  const activeThreadId = pendingApproval?.thread_id ?? summary?.thread_id ?? "";

  const submitHitl = async () => {
    if (!activeThreadId) return;
    const decisions: ApprovalDecisionPayload[] = pendingOrders.map((wo) => ({
      work_order_id: wo.id,
      action: woChoices[wo.id] ?? "approve",
      reviewer_note: "Reviewed in AgentTeamGraph Control Plane",
    }));
    const spawnDecisions: ApprovalDecisionPayload[] = pendingSpawns.map((sp) => ({
      work_order_id: sp.agent_id,
      action: spawnChoices[sp.agent_id] ?? "approve",
      reviewer_note: "Reviewed in AgentTeamGraph Control Plane",
    }));
    await onResumeApproval(activeThreadId, {
      decisions,
      ...(spawnDecisions.length > 0 ? { spawn_decisions: spawnDecisions } : {}),
    });
  };

  const detailTabs: Array<{
    id: DetailTab;
    label: string;
    icon: React.ReactNode;
    badge?: number;
  }> = [
    {
      id: "tree",
      label: t("workspace.tabTree"),
      icon: <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />,
      badge: report?.agent_count ?? 0,
    },
    {
      id: "rounds",
      label: t("workspace.tabRounds"),
      icon: <History className="h-3.5 w-3.5" aria-hidden="true" />,
      badge: report?.rounds.length ?? 0,
    },
    {
      id: "feedbacks",
      label: t("workspace.tabFeedbacks"),
      icon: <MessageSquareText className="h-3.5 w-3.5" aria-hidden="true" />,
      badge: report?.assignments.length ?? 0,
    },
    {
      id: "report",
      label: t("workspace.tabReport"),
      icon: <FileText className="h-3.5 w-3.5" aria-hidden="true" />,
    },
  ];

  const missionId = summary?.mission_id ?? mission?.mission_id ?? "";

  return (
    <div className="space-y-4">
      {/* Mission Header */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase ${statusCls}`}>
                {effectiveStatus}
              </span>
              {(summary?.preset || mission?.preset) && (
                <span className="rounded-full border border-violet-500/35 bg-violet-500/10 px-2.5 py-0.5 font-mono text-[10px] text-violet-200">
                  {summary?.preset || mission?.preset}
                </span>
              )}
              <span className="font-mono text-[11px] text-slate-500">{missionId}</span>
              {activeThreadId && (
                <span className="font-mono text-[11px] text-slate-500">
                  thread: {activeThreadId}
                </span>
              )}
            </div>
            <h3 className="text-lg font-bold tracking-tight text-white">
              {mission?.title ?? summary?.title}
            </h3>
            <p className="text-xs leading-relaxed text-slate-300">
              {mission?.objective ?? summary?.objective}
            </p>
            {mission && mission.workspaces.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {mission.workspaces.map((ws) => (
                  <span
                    key={ws.id}
                    title={ws.root_path}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950/80 px-2 py-0.5 font-mono text-[10px] text-slate-300"
                  >
                    <FolderGit2 className="h-3 w-3 text-cyan-400" />
                    {ws.name}
                    <span className="text-slate-500">({ws.access_mode})</span>
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950/80 px-2.5 py-2 text-[11px] text-slate-300">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
                className="accent-cyan-400"
              />
              Dry Run
            </label>
            <button
              type="button"
              onClick={onToggleAutoRefresh}
              className={`rounded-xl border px-3 py-2 text-[11px] font-medium transition ${
                autoRefresh
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : "border-slate-700 bg-slate-950/80 text-slate-400 hover:text-slate-200"
              }`}
            >
              {t("workspace.autoRefresh", { state: autoRefresh ? "ON" : "OFF" })}
            </button>
            <button
              type="button"
              disabled={loading}
              onClick={onRefresh}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              {t("live.refresh")}
            </button>
            <button
              type="button"
              disabled={busy !== null || !missionId}
              onClick={() => void onRunMission(missionId, dryRun)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-cyan-500 to-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 shadow-lg hover:brightness-110 disabled:opacity-50"
            >
              {busy === "run-mission" ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {t("workspace.runMission")}
            </button>
          </div>
        </div>
      </div>

      {/* Inline Mission HITL Interrupt Gate */}
      {hasPendingHitl && (
        <div className="space-y-3 rounded-2xl border border-amber-500/50 bg-amber-500/10 p-5">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2.5">
              <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
              <div>
                <h4 className="text-sm font-semibold text-amber-200">
                  {t("workspace.hitlTitle", {
                    spawns: pendingSpawns.length,
                    orders: pendingOrders.length,
                  })}
                </h4>
                <p className="mt-0.5 text-xs text-amber-100/80">
                  {pendingApproval?.prompt || t("workspace.hitlDefaultPrompt")}
                </p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void submitHitl()}
                className="rounded-xl bg-emerald-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
              >
                {busy === "resume" ? t("workspace.hitlResuming") : t("workspace.hitlSubmit")}
              </button>
              <button
                type="button"
                disabled={busy !== null}
                onClick={() =>
                  void onResumeApproval(activeThreadId, { mode: "reject_all" })
                }
                className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
              >
                {t("workspace.hitlRejectAll")}
              </button>
            </div>
          </div>

          {pendingSpawns.map((sp) => {
            const choice = spawnChoices[sp.agent_id] ?? "approve";
            const preview = pendingApproval?.previews?.[sp.agent_id];
            return (
              <div
                key={sp.agent_id}
                className="rounded-xl border border-amber-500/30 bg-slate-950/85 p-3.5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-200">
                        SPAWN
                      </span>
                      <span className="text-sm font-semibold text-white">{sp.name}</span>
                      <span className="text-xs text-slate-400">{sp.role}</span>
                      <span
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                          RISK_STYLES[sp.risk_ceiling] ?? RISK_STYLES.write_low
                        }`}
                      >
                        {sp.risk_ceiling}
                      </span>
                    </div>
                    {preview && (
                      <p className="mt-1 font-mono text-[11px] text-slate-300">{preview}</p>
                    )}
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        setSpawnChoices((prev) => ({ ...prev, [sp.agent_id]: "approve" }))
                      }
                      className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold ${
                        choice === "approve"
                          ? "bg-emerald-500 text-slate-950"
                          : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      <Check className="h-3 w-3" aria-hidden="true" /> {t("workspace.approve")}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setSpawnChoices((prev) => ({ ...prev, [sp.agent_id]: "reject" }))
                      }
                      className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold ${
                        choice === "reject"
                          ? "bg-rose-500 text-white"
                          : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      <X className="h-3 w-3" aria-hidden="true" /> {t("workspace.reject")}
                    </button>
                  </div>
                </div>
              </div>
            );
          })}

          {pendingOrders.map((wo) => {
            const choice = woChoices[wo.id] ?? "approve";
            const preview = pendingApproval?.previews?.[wo.id];
            return (
              <div
                key={wo.id}
                className="rounded-xl border border-amber-500/30 bg-slate-950/85 p-3.5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-bold text-cyan-200">
                        WORK ORDER
                      </span>
                      <span className="text-sm font-semibold text-white">{wo.title}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {wo.adapter_type}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-300">{wo.objective}</p>
                    {preview && (
                      <pre className="mt-2 max-h-28 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-2 font-mono text-[10px] text-slate-300">
                        {preview}
                      </pre>
                    )}
                  </div>
                  <div className="flex shrink-0 gap-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        setWoChoices((prev) => ({ ...prev, [wo.id]: "approve" }))
                      }
                      className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold ${
                        choice === "approve"
                          ? "bg-emerald-500 text-slate-950"
                          : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      <Check className="h-3 w-3" aria-hidden="true" /> {t("workspace.approve")}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setWoChoices((prev) => ({ ...prev, [wo.id]: "reject" }))
                      }
                      className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold ${
                        choice === "reject"
                          ? "bg-rose-500 text-white"
                          : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      <X className="h-3 w-3" aria-hidden="true" /> {t("workspace.reject")}
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Sub-navigation */}
      <div className="flex flex-wrap gap-1.5 rounded-2xl border border-slate-800 bg-slate-900/60 p-1.5">
        {detailTabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setDetailTab(t.id)}
            className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition ${
              detailTab === t.id
                ? "bg-slate-800 text-cyan-300"
                : "text-slate-400 hover:bg-slate-800/40 hover:text-slate-200"
            }`}
          >
            {t.icon}
            <span>{t.label}</span>
            {t.badge !== undefined && (
              <span className="rounded-full bg-slate-950/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                {t.badge}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Sub-tab Body */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
        {loading && !report ? (
          <div className="py-10 text-center text-xs text-slate-400">
            {t("workspace.loading")}
          </div>
        ) : detailTab === "tree" ? (
          <AgentTreePanel
            missionId={missionId}
            tree={report?.agent_tree ?? []}
            agents={report?.agents ?? []}
            busy={busy}
            onSpawnAgent={onSpawnAgent}
            onTerminateAgent={onTerminateAgent}
          />
        ) : detailTab === "rounds" ? (
          <div className="space-y-4">
            {report && report.open_blockers.length > 0 && (
              <div className="rounded-xl border border-orange-500/40 bg-orange-500/10 p-3.5">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-orange-300">
                  <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                  {t("workspace.openBlockers", { count: report.open_blockers.length })}
                </div>
                <ul className="mt-1.5 list-disc space-y-1 pl-5 text-xs text-orange-100/90">
                  {report.open_blockers.map((blk, i) => (
                    <li key={`${blk}-${i}`}>{blk}</li>
                  ))}
                </ul>
              </div>
            )}

            {!report || report.rounds.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-400">
                {t("workspace.noRounds")}
              </p>
            ) : (
              report.rounds.map((r) => (
                <div
                  key={`${r.round_index}-${r.decision}`}
                  className="rounded-xl border border-slate-800 bg-slate-950/75 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-bold text-slate-200">
                        {t("workspace.roundLabel", { index: r.round_index })}
                      </span>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase ${
                          VERDICT_STYLES[r.decision] ?? VERDICT_STYLES.iterate
                        }`}
                      >
                        {r.decision}
                      </span>
                    </div>
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-slate-200">{r.summary}</p>
                  {r.completed_criteria.length > 0 && (
                    <div className="mt-2.5 text-[11px] text-emerald-300">
                      <span className="font-semibold">{t("workspace.completed")}</span>
                      {r.completed_criteria.join(" · ")}
                    </div>
                  )}
                  {r.remaining_gaps.length > 0 && (
                    <div className="mt-1 text-[11px] text-amber-300">
                      <span className="font-semibold">{t("workspace.remainingGaps")}</span>
                      {r.remaining_gaps.join(" · ")}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        ) : detailTab === "feedbacks" ? (
          <div className="space-y-4">
            {report && report.artifact_paths.length > 0 && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/75 p-3.5">
                <div className="text-xs font-semibold text-cyan-300">
                  {t("workspace.artifacts")}
                </div>
                <div className="mt-1.5 space-y-1 font-mono text-[11px] text-slate-300">
                  {report.artifact_paths.map((p) => (
                    <div key={p} className="truncate" title={p}>
                      {p}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {!report || report.assignments.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-400">
                {t("workspace.noFeedbacks")}
              </p>
            ) : (
              report.assignments.map((row) => {
                const fb = row.feedback;
                return (
                  <div
                    key={row.assignment_id}
                    className="rounded-xl border border-slate-800 bg-slate-950/75 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          R{row.round_index}
                        </span>
                        <span className="text-xs font-semibold text-white">
                          {fb?.agent_name || row.agent_id}
                        </span>
                        {row.assignment?.title && (
                          <span className="text-xs text-slate-400">— {row.assignment.title}</span>
                        )}
                      </div>
                      <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                        {fb?.status ?? row.status}
                      </span>
                    </div>
                    {fb ? (
                      <div className="mt-2 space-y-2 text-xs text-slate-300">
                        <p className="leading-relaxed">{fb.summary}</p>
                        {fb.key_findings.length > 0 && (
                          <ul className="list-disc space-y-0.5 pl-5 text-[11px] text-slate-300">
                            {fb.key_findings.map((item, i) => (
                              <li key={`${row.assignment_id}-kf-${i}`}>{item}</li>
                            ))}
                          </ul>
                        )}
                        {fb.evidence_paths.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-0.5">
                            {fb.evidence_paths.map((ep) => (
                              <span
                                key={ep}
                                className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400"
                              >
                                {ep}
                              </span>
                            ))}
                          </div>
                        )}
                        {fb.blockers.length > 0 && (
                          <div className="text-[11px] text-orange-300">
                            Blockers: {fb.blockers.join(" · ")}
                          </div>
                        )}
                        <div className="text-[10px] text-slate-400">
                          {formatShortTime(fb.completed_at)}
                        </div>
                      </div>
                    ) : (
                      <p className="mt-1.5 text-[11px] text-slate-400">
                        {t("workspace.noFeedbackItem")}
                      </p>
                    )}
                  </div>
                );
              })
            )}
          </div>
        ) : (
          <pre className="max-h-[540px] overflow-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-200">
            {report?.markdown_report || t("workspace.noReport")}
          </pre>
        )}
      </div>
    </div>
  );
}
