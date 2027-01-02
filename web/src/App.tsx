import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Bot,
  Briefcase,
  Coins,
  FileText,
  FlaskConical,
  GitBranch,
  Globe,
  LayoutDashboard,
  Megaphone,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { api } from "./api";
import { useI18n } from "./i18n";
import { ApprovalInbox } from "./components/ApprovalInbox";
import { EvolutionLedgerPanel } from "./components/EvolutionLedgerPanel";
import { GrowthHubPanel } from "./components/GrowthHubPanel";
import { IntegrationsPanel } from "./components/IntegrationsPanel";
import { LiveActivityPanel } from "./components/LiveActivityPanel";
import { MissionPromptBar } from "./components/MissionPromptBar";
import { MissionWorkspace } from "./components/MissionWorkspace";
import { NorthStarBar } from "./components/NorthStarBar";
import { PortfolioGrid } from "./components/PortfolioGrid";
import { RevenueLedger } from "./components/RevenueLedger";
import { formatShortTime, MISSION_STATUS_STYLES } from "./components/statusStyles";
import { WarRoomChat } from "./components/WarRoomChat";
import type {
  AgentSpec,
  AgentSpawnPayload,
  ApprovalDecisionPayload,
  HealthResponse,
  IntegrationSummary,
  MissionPendingApproval,
  MissionReportResponse,
  MissionSummary,
  OverviewResponse,
  PresetSummary,
} from "./types";

type TabId =
  | "live"
  | "missions"
  | "evolution"
  | "growth"
  | "approvals"
  | "overview"
  | "warroom"
  | "revenue"
  | "brief";

const PORTFOLIO_MODE_STORAGE_KEY = "atg_ui_portfolio_mode_v1";
const PORTFOLIO_ONLY_TABS: ReadonlySet<TabId> = new Set(["overview", "revenue", "brief"]);

function readInitialPortfolioMode(): boolean {
  try {
    return window.localStorage.getItem(PORTFOLIO_MODE_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function App() {
  const { locale, setLocale, t } = useI18n();
  const [tab, setTab] = useState<TabId>("live");
  const [portfolioMode, setPortfolioMode] = useState<boolean>(readInitialPortfolioMode);
  const [liveActiveCount, setLiveActiveCount] = useState(0);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [presets, setPresets] = useState<PresetSummary[]>([]);
  const [integrations, setIntegrations] = useState<IntegrationSummary[]>([]);
  const [missions, setMissions] = useState<MissionSummary[]>([]);
  const [managedAgents, setManagedAgents] = useState<AgentSpec[]>([]);
  const [selectedMissionId, setSelectedMissionId] = useState<string | null>(null);
  const [missionReport, setMissionReport] = useState<MissionReportResponse | null>(null);
  const [missionPending, setMissionPending] = useState<MissionPendingApproval | null>(null);
  const [missionLoading, setMissionLoading] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadBase = useCallback(async () => {
    try {
      const [hRes, ovRes, pRes, iRes, mRes, aRes] = await Promise.all([
        api.getHealth(),
        api.getOverview(),
        api.getPresets(),
        api.getIntegrations().catch(() => ({ count: 0, profiles: [] as IntegrationSummary[] })),
        api.listMissions(),
        api.listAgents().catch(() => ({ count: 0, agents: [] as AgentSpec[], tree: [] })),
      ]);
      setHealth(hRes);
      setData(ovRes);
      setPresets(pRes.presets);
      setIntegrations(iRes.profiles);
      setManagedAgents(aRes.agents);

      const summaries: MissionSummary[] =
        mRes.summaries ??
        mRes.missions.map((m) => ({
          mission_id: m.mission_id,
          thread_id: m.mission_id,
          title: m.title,
          preset: m.preset,
          status: "active",
          executive_role: m.executive_role,
          objective: m.objective,
          workspace_count: m.workspaces.length,
          max_rounds: m.budget.max_rounds,
          created_at: "",
          updated_at: "",
        }));
      setMissions(summaries);
      setSelectedMissionId((prev) => {
        if (prev && summaries.some((s) => s.mission_id === prev)) return prev;
        return summaries[0]?.mission_id ?? null;
      });
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load AgentTeamGraph API");
    }
  }, []);

  const loadSelectedMission = useCallback(
    async (missionId: string, threadId?: string) => {
      setMissionLoading(true);
      try {
        const rep = await api.getMissionReport(missionId);
        setMissionReport(rep);
        if (threadId) {
          try {
            const pending = await api.getPendingApproval(threadId);
            setMissionPending(pending);
          } catch {
            setMissionPending(null);
          }
        } else {
          setMissionPending(null);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load mission report");
      } finally {
        setMissionLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    void loadBase();
  }, [loadBase]);

  const selectedSummary = useMemo(
    () => missions.find((m) => m.mission_id === selectedMissionId) ?? null,
    [missions, selectedMissionId],
  );

  useEffect(() => {
    if (!selectedMissionId) {
      setMissionReport(null);
      setMissionPending(null);
      return;
    }
    void loadSelectedMission(selectedMissionId, selectedSummary?.thread_id);
  }, [selectedMissionId, selectedSummary?.thread_id, loadSelectedMission]);

  // Live polling when autoRefresh is enabled and user is viewing Control Plane.
  useEffect(() => {
    if (!autoRefresh || tab !== "missions") return;
    const timer = window.setInterval(() => {
      void loadBase();
      if (selectedMissionId) {
        void loadSelectedMission(selectedMissionId, selectedSummary?.thread_id);
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, tab, selectedMissionId, selectedSummary?.thread_id, loadBase, loadSelectedMission]);

  const handleCreateMission = async (
    payload: {
      prompt: string;
      workspace_paths: string[];
      executive_role?: string;
      preset?: string | null;
      max_rounds: number;
    },
    autoRun: boolean,
    dryRun: boolean,
  ): Promise<boolean> => {
    setBusy(autoRun ? "init-run-mission" : "init-mission");
    setError(null);
    try {
      const created = await api.createMission(payload);
      const mid = created.mission_id;
      const tid = created.thread_id;
      if (autoRun) {
        await api.runMission(mid, { dry_run: dryRun });
      }
      await loadBase();
      setSelectedMissionId(mid);
      await loadSelectedMission(mid, tid);
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Mission init failed");
      return false;
    } finally {
      setBusy(null);
    }
  };

  const handleRunMission = async (missionId: string, dryRun: boolean) => {
    setBusy("run-mission");
    setError(null);
    try {
      const res = await api.runMission(missionId, { dry_run: dryRun });
      const tid = typeof res.thread_id === "string" ? res.thread_id : selectedSummary?.thread_id;
      await loadBase();
      await loadSelectedMission(missionId, tid);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Mission run failed");
    } finally {
      setBusy(null);
    }
  };

  const handleSpawnAgent = async (
    payload: AgentSpawnPayload,
  ): Promise<{ requires_hitl: boolean } | null> => {
    setBusy("spawn-agent");
    setError(null);
    try {
      const res = await api.spawnAgent(payload);
      await loadSelectedMission(payload.mission_id, selectedSummary?.thread_id);
      return { requires_hitl: res.requires_hitl };
    } catch (err) {
      setError(err instanceof Error ? err.message : "Spawn agent failed");
      return null;
    } finally {
      setBusy(null);
    }
  };

  const handleTerminateAgent = async (
    agentId: string,
    reason: string,
    cascade: boolean,
  ): Promise<boolean> => {
    setBusy("terminate-agent");
    setError(null);
    try {
      await api.terminateAgent(agentId, reason, cascade);
      if (selectedMissionId) {
        await loadSelectedMission(selectedMissionId, selectedSummary?.thread_id);
      }
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Terminate agent failed");
      return false;
    } finally {
      setBusy(null);
    }
  };

  const handleScan = async () => {
    setBusy("scan");
    try {
      await api.triggerScan();
      await loadBase();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scan failed");
    } finally {
      setBusy(null);
    }
  };

  const handleRunPlan = async () => {
    setBusy("plan");
    try {
      const res = await api.runPlan();
      await loadBase();
      if (res.status === "interrupted") {
        setTab("approvals");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Plan run failed");
    } finally {
      setBusy(null);
    }
  };

  const handleResume = async (
    threadId: string,
    payload: {
      mode?: "approve_all" | "reject_all";
      decisions?: ApprovalDecisionPayload[];
      spawn_decisions?: ApprovalDecisionPayload[];
    },
  ) => {
    setBusy("resume");
    setError(null);
    try {
      await api.resumeApproval(threadId, payload);
      await loadBase();
      if (selectedMissionId) {
        await loadSelectedMission(
          selectedMissionId,
          selectedSummary?.thread_id ?? threadId,
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval resume failed");
    } finally {
      setBusy(null);
    }
  };

  const handleAddRevenue = async (payload: {
    track_id: string;
    period_month: string;
    amount: number;
    category: string;
    note: string;
  }) => {
    await api.addRevenue(payload);
    await loadBase();
  };

  const waitingMissions = useMemo(
    () => missions.filter((m) => m.status === "waiting_hitl"),
    [missions],
  );
  const legacyPendingCount = data?.pending_approval?.work_orders.length ?? 0;
  const totalApprovalBadge = legacyPendingCount + waitingMissions.length;
  const activeThreadId = data?.latest_plan?.thread_id ?? "warroom-default";

  const togglePortfolioMode = () => {
    setPortfolioMode((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(PORTFOLIO_MODE_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // Ignore storage restrictions.
      }
      if (!next && PORTFOLIO_ONLY_TABS.has(tab)) {
        setTab("live");
      }
      return next;
    });
  };

  const tabs: Array<{ id: TabId; label: string; icon: React.ReactNode; badge?: number }> = [
    {
      id: "live",
      label: t("tab.live"),
      icon: <Activity className="h-4 w-4" aria-hidden="true" />,
      badge: liveActiveCount > 0 ? liveActiveCount : undefined,
    },
    {
      id: "missions",
      label: t("tab.missions"),
      icon: <GitBranch className="h-4 w-4" aria-hidden="true" />,
      badge: missions.length > 0 ? missions.length : undefined,
    },
    {
      id: "evolution",
      label: t("tab.evolution"),
      icon: <FlaskConical className="h-4 w-4" aria-hidden="true" />,
    },
    {
      id: "growth",
      label: t("tab.growth"),
      icon: <Megaphone className="h-4 w-4" aria-hidden="true" />,
    },
    {
      id: "approvals",
      label: t("tab.approvals"),
      icon: <ShieldCheck className="h-4 w-4" aria-hidden="true" />,
      badge: totalApprovalBadge > 0 ? totalApprovalBadge : undefined,
    },
    { id: "warroom", label: t("tab.warroom"), icon: <Bot className="h-4 w-4" aria-hidden="true" /> },
    ...(portfolioMode
      ? [
          {
            id: "overview" as const,
            label: t("tab.overview"),
            icon: <LayoutDashboard className="h-4 w-4" aria-hidden="true" />,
          },
          {
            id: "revenue" as const,
            label: t("tab.revenue"),
            icon: <Coins className="h-4 w-4" aria-hidden="true" />,
          },
          {
            id: "brief" as const,
            label: t("tab.brief"),
            icon: <FileText className="h-4 w-4" aria-hidden="true" />,
          },
        ]
      : []),
  ];

  if (!data) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-sm text-slate-300">
        {error ? t("app.errorPrefix", { message: error }) : t("app.connecting")}
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-3.5 sm:px-6 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-400 to-emerald-500 font-black text-slate-950">
                ATG
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-bold tracking-tight text-white">
                    AgentTeamGraph
                  </span>
                  {health && (
                    <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                      {health.storage_backend} · LLM:{health.llm_mode.toUpperCase()}
                    </span>
                  )}
                </div>
                <div className="text-xs text-slate-400">
                  {t("app.headerSubtitle", {
                    ready: integrations.filter((p) => p.enabled).length,
                    total: integrations.length,
                  })}
                </div>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <nav aria-label={t("app.navAria")} className="flex flex-wrap gap-1.5">
              {tabs.map((tItem) => (
                <button
                  key={tItem.id}
                  type="button"
                  aria-current={tab === tItem.id ? "page" : undefined}
                  onClick={() => setTab(tItem.id)}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950 ${
                    tab === tItem.id
                      ? "bg-slate-800 text-cyan-200"
                      : "text-slate-400 hover:bg-slate-900 hover:text-slate-100"
                  }`}
                >
                  {tItem.icon}
                  <span>{tItem.label}</span>
                  {tItem.badge ? (
                    <span
                      className={`ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${
                        tItem.id === "approvals"
                          ? "bg-amber-500 text-slate-950"
                          : tItem.id === "live"
                            ? "bg-emerald-500 text-slate-950"
                            : "bg-slate-700 text-slate-100"
                      }`}
                    >
                      {tItem.badge}
                    </span>
                  ) : null}
                </button>
              ))}
            </nav>

            {/* Optional Solo-Founder Portfolio Preset Toggle (Hidden by default) */}
            <button
              type="button"
              aria-pressed={portfolioMode}
              title={t("app.portfolioModeTitle")}
              onClick={togglePortfolioMode}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-1 focus-visible:ring-offset-slate-950 ${
                portfolioMode
                  ? "border-amber-400/60 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                  : "border-slate-700 bg-slate-900/90 text-slate-400 hover:border-slate-600 hover:text-slate-100"
              }`}
            >
              <Briefcase className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("app.portfolioMode")}</span>
            </button>

            {/* Top Header Language Toggle (中文 / EN) */}
            <div
              role="group"
              aria-label={t("app.langGroupAria")}
              className="inline-flex shrink-0 items-center gap-0.5 rounded-xl border border-slate-700 bg-slate-900/90 p-0.5"
            >
              <span
                aria-hidden="true"
                className="inline-flex items-center px-1.5 text-slate-400"
              >
                <Globe className="h-3.5 w-3.5" />
              </span>
              <button
                type="button"
                aria-pressed={locale === "zh"}
                onClick={() => setLocale("zh")}
                className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-1 focus-visible:ring-offset-slate-950 ${
                  locale === "zh"
                    ? "border-cyan-400/60 bg-slate-800 text-cyan-200"
                    : "border-transparent text-slate-300 hover:text-white"
                }`}
              >
                中文
              </button>
              <button
                type="button"
                aria-pressed={locale === "en"}
                onClick={() => setLocale("en")}
                className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-1 focus-visible:ring-offset-slate-950 ${
                  locale === "en"
                    ? "border-cyan-400/60 bg-slate-800 text-cyan-200"
                    : "border-transparent text-slate-300 hover:text-white"
                }`}
              >
                EN
              </button>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5 sm:px-6">
        {error && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => setError(null)}
              className="shrink-0 text-rose-200 hover:text-white"
            >
              {t("app.close")}
            </button>
          </div>
        )}

        {tab === "live" && (
          <LiveActivityPanel
            onSnapshot={(snap) => setLiveActiveCount(snap.active_count)}
            managedMissions={missions}
            managedAgents={managedAgents}
            onOpenMission={(mid) => {
              setSelectedMissionId(mid);
              setTab("missions");
            }}
          />
        )}

        {tab === "missions" && (
          <div className="space-y-5">
            <MissionPromptBar
              presets={presets}
              busy={busy}
              llmMode={health?.llm_mode ?? data.llm_mode}
              onCreateMission={handleCreateMission}
            />

            <div className="grid gap-5 lg:grid-cols-12">
              <aside className="space-y-4 lg:col-span-3">
                <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
                  <div className="mb-3 flex items-center justify-between">
                    <span className="text-xs font-semibold text-white">
                      {t("missions.sidebarTitle", { count: missions.length })}
                    </span>
                    <button
                      type="button"
                      onClick={() => void loadBase()}
                      className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                      title={t("missions.refreshTitle")}
                      aria-label={t("missions.refreshTitle")}
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>

                  {missions.length === 0 ? (
                    <p className="rounded-xl border border-dashed border-slate-800 p-4 text-center text-[11px] leading-relaxed text-slate-400">
                      {t("missions.empty")}
                    </p>
                  ) : (
                    <div className="max-h-[420px] space-y-2 overflow-y-auto pr-0.5">
                      {missions.map((m) => {
                        const active = m.mission_id === selectedMissionId;
                        const stCls =
                          MISSION_STATUS_STYLES[m.status] ?? MISSION_STATUS_STYLES.active;
                        return (
                          <button
                            key={m.mission_id}
                            type="button"
                            onClick={() => setSelectedMissionId(m.mission_id)}
                            className={`w-full rounded-xl border p-3 text-left transition ${
                              active
                                ? "border-cyan-400/70 bg-cyan-500/10"
                                : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span
                                className={`rounded-full border px-2 py-0.5 text-[9px] font-bold uppercase ${stCls}`}
                              >
                                {m.status}
                              </span>
                              <span className="text-[10px] tabular-nums text-slate-400">
                                {formatShortTime(m.updated_at)}
                              </span>
                            </div>
                            <div className="mt-1.5 line-clamp-2 text-xs font-semibold text-white">
                              {m.title}
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
                              {m.preset && (
                                <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-mono text-violet-200">
                                  {m.preset}
                                </span>
                              )}
                              <span>{t("missions.wsCount", { count: m.workspace_count })}</span>
                              <span>· {t("missions.maxRounds", { count: m.max_rounds })}</span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <IntegrationsPanel profiles={integrations} />
              </aside>

              <section className="lg:col-span-9">
                <MissionWorkspace
                  summary={selectedSummary}
                  report={missionReport}
                  pendingApproval={missionPending}
                  loading={missionLoading}
                  busy={busy}
                  autoRefresh={autoRefresh}
                  onToggleAutoRefresh={() => setAutoRefresh((v) => !v)}
                  onRefresh={() => {
                    void loadBase();
                    if (selectedMissionId) {
                      void loadSelectedMission(selectedMissionId, selectedSummary?.thread_id);
                    }
                  }}
                  onRunMission={handleRunMission}
                  onResumeApproval={handleResume}
                  onSpawnAgent={handleSpawnAgent}
                  onTerminateAgent={handleTerminateAgent}
                />
              </section>
            </div>
          </div>
        )}

        {tab === "evolution" && <EvolutionLedgerPanel />}

        {tab === "growth" && <GrowthHubPanel />}

        {tab === "approvals" && (
          <div className="space-y-5">
            {waitingMissions.length > 0 && (
              <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4">
                <h3 className="text-xs font-semibold text-amber-200">
                  {t("approvals.waitingTitle", { count: waitingMissions.length })}
                </h3>
                <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
                  {waitingMissions.map((m) => (
                    <button
                      key={m.mission_id}
                      type="button"
                      onClick={() => {
                        setSelectedMissionId(m.mission_id);
                        setTab("missions");
                      }}
                      className="flex items-center justify-between rounded-xl border border-amber-500/30 bg-slate-950/80 px-3.5 py-2.5 text-left transition hover:border-amber-400"
                    >
                      <div className="min-w-0">
                        <div className="truncate text-xs font-semibold text-white">{m.title}</div>
                        <div className="truncate font-mono text-[10px] text-slate-400">
                          {m.thread_id}
                        </div>
                      </div>
                      <span className="ml-2 shrink-0 rounded-lg bg-amber-500/20 px-2 py-1 text-[10px] font-semibold text-amber-200">
                        {t("approvals.reviewAction")}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            <ApprovalInbox data={data} busy={busy} onResume={handleResume} />
          </div>
        )}

        {portfolioMode && tab === "overview" && (
          <div className="space-y-6">
            <NorthStarBar data={data} busy={busy} onScan={handleScan} onRunPlan={handleRunPlan} />
            <PortfolioGrid data={data} />
          </div>
        )}

        {tab === "warroom" && (
          <WarRoomChat threadId={activeThreadId} runEvents={data.run_events} />
        )}

        {portfolioMode && tab === "revenue" && (
          <RevenueLedger data={data} onAddRevenue={handleAddRevenue} />
        )}

        {portfolioMode && tab === "brief" && (
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
            <h2 className="mb-3 text-sm font-semibold text-cyan-300">{t("brief.title")}</h2>
            <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-200">
              {data.latest_plan?.markdown_brief || t("brief.empty")}
            </pre>
          </div>
        )}
      </main>
    </div>
  );
}
