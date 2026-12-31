import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  ArrowUpRight,
  Bot,
  Box,
  Brain,
  CheckCircle2,
  Circle,
  Clock,
  FileCode2,
  FolderGit2,
  GitBranch,
  Layers,
  LayoutGrid,
  LayoutList,
  Loader2,
  MessageSquare,
  Pause,
  Play,
  Radio,
  RefreshCw,
  RotateCcw,
  Search,
  Terminal,
  User,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import { formatClock, formatRelTime, type Locale, translate, useI18n } from "../i18n";
import type {
  AgentSpec,
  MissionSummary,
  ObservedEvent,
  ObservedSessionDetail,
  ObservedSessionStatus,
  ObservedSessionSummary,
  SessionsSnapshotResponse,
} from "../types";
import {
  ActivityPhaseBadge,
  getMissionChip,
  getWorkHeadline,
  hasActiveInSubtree,
  resolveActivityPhase,
} from "./ActivityPhaseBadge";
import {
  AGENT_KIND_META,
  AgentIcon,
  getAgentKindLabel,
  resolveAgentVisualKind,
} from "./AgentIcon";
import { AgentTopology3D } from "./AgentTopology3D";
import { StacklandsBoard } from "./StacklandsBoard";

interface Props {
  onSnapshot?: (snap: SessionsSnapshotResponse) => void;
  managedMissions?: MissionSummary[];
  managedAgents?: AgentSpec[];
  onOpenMission?: (missionId: string) => void;
}

type ViewMode = "deck" | "split" | "3d";
type SourceFilter = "all" | "antigravity" | "codex";
type EventFilter = "work" | "tool" | "thought" | "error" | "message" | "all";

const DARK_FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0F172A]";

const SESSION_STATUS_META: Record<
  ObservedSessionStatus,
  { badge: string; dot: string; label: string }
> = {
  active: {
    badge: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
    dot: "bg-emerald-400 animate-pulse motion-reduce:animate-none",
    label: "ACTIVE",
  },
  waiting: {
    badge: "border-amber-500/40 bg-amber-500/15 text-amber-200",
    dot: "bg-amber-400",
    label: "WAITING",
  },
  error: {
    badge: "border-rose-500/40 bg-rose-500/15 text-rose-200",
    dot: "bg-rose-400",
    label: "ERROR",
  },
  idle: {
    badge: "border-slate-700 bg-slate-800/80 text-slate-300",
    dot: "bg-slate-400",
    label: "IDLE",
  },
};

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function collectVisibleIds(nodes: ObservedSessionSummary[], out = new Set<string>()): Set<string> {
  for (const node of nodes) {
    out.add(node.session_id);
    if (node.children.length > 0) {
      collectVisibleIds(node.children, out);
    }
  }
  return out;
}

function renderEventBadge(ev: ObservedEvent, locale: Locale) {
  if (ev.kind === "error") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
        <AlertCircle className="h-3 w-3" aria-hidden="true" /> {translate(locale, "live.eventError")}
      </span>
    );
  }
  if (ev.kind === "thought") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-200">
        <Brain className="h-3 w-3" aria-hidden="true" /> {translate(locale, "live.eventThought")}
      </span>
    );
  }
  if (ev.kind === "user") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-200">
        <User className="h-3 w-3" aria-hidden="true" /> {translate(locale, "live.eventUser")}
      </span>
    );
  }
  if (ev.kind === "tool") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-violet-200">
        <Wrench className="h-3 w-3" aria-hidden="true" /> {translate(locale, "live.eventTool")}
      </span>
    );
  }
  if (ev.kind === "system") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
        <Bot className="h-3 w-3" aria-hidden="true" /> {translate(locale, "live.eventSystem")}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-200">
      <MessageSquare className="h-3 w-3" aria-hidden="true" />{" "}
      {translate(locale, "live.eventAssistant")}
    </span>
  );
}

export function LiveActivityPanel({
  onSnapshot,
  managedMissions = [],
  managedAgents = [],
  onOpenMission,
}: Props) {
  const { locale, t } = useI18n();
  const [snapshot, setSnapshot] = useState<SessionsSnapshotResponse | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [detail, setDetail] = useState<ObservedSessionDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [connMode, setConnMode] = useState<"sse" | "polling" | "paused">("sse");
  const [viewMode, setViewMode] = useState<ViewMode>("deck");
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [search, setSearch] = useState("");
  const [activeOnly, setActiveOnly] = useState(true);
  const [eventFilter, setEventFilter] = useState<EventFilter>("work");
  const [newestFirst, setNewestFirst] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const inspectorRef = useRef<HTMLDivElement | null>(null);
  const onSnapshotRef = useRef(onSnapshot);
  onSnapshotRef.current = onSnapshot;

  const applySnapshot = useCallback((next: SessionsSnapshotResponse) => {
    setSnapshot(next);
    setError(null);
    onSnapshotRef.current?.(next);
  }, []);

  const fetchSnapshotOnce = useCallback(async () => {
    try {
      const next = await api.getSessions(45, false);
      applySnapshot(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load live sessions");
    }
  }, [applySnapshot]);

  const fetchDetailOnce = useCallback(async (sessionId: string) => {
    setLoadingDetail(true);
    try {
      const next = await api.getSessionDetail(sessionId, 100);
      setDetail(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load session detail");
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  // Initial load + SSE live stream (with graceful polling fallback).
  useEffect(() => {
    if (!liveEnabled) {
      setConnMode("paused");
      return;
    }

    let cancelled = false;
    let pollTimer: number | null = null;
    let source: EventSource | null = null;

    const startPolling = () => {
      if (cancelled || pollTimer !== null) return;
      setConnMode("polling");
      pollTimer = window.setInterval(() => {
        void fetchSnapshotOnce();
      }, 3000);
    };

    void fetchSnapshotOnce();

    if (typeof EventSource !== "undefined") {
      try {
        source = new EventSource("/api/sessions/stream?limit=45&interval_seconds=2");
        source.addEventListener("snapshot", (ev) => {
          if (cancelled) return;
          try {
            const parsed = JSON.parse((ev as MessageEvent).data) as SessionsSnapshotResponse;
            setConnMode("sse");
            applySnapshot(parsed);
          } catch {
            // Ignore malformed SSE chunk.
          }
        });
        source.onerror = () => {
          if (cancelled) return;
          source?.close();
          source = null;
          startPolling();
        };
      } catch {
        startPolling();
      }
    } else {
      startPolling();
    }

    return () => {
      cancelled = true;
      source?.close();
      if (pollTimer !== null) window.clearInterval(pollTimer);
    };
  }, [liveEnabled, applySnapshot, fetchSnapshotOnce]);

  const flatById = useMemo(() => {
    const map = new Map<string, ObservedSessionSummary>();
    for (const item of snapshot?.flat_sessions ?? []) {
      map.set(item.session_id, item);
    }
    return map;
  }, [snapshot]);

  const loadedCounts = useMemo(() => {
    let agy = 0;
    let codex = 0;
    for (const s of snapshot?.flat_sessions ?? []) {
      if (s.source === "codex") codex += 1;
      else agy += 1;
    }
    return { all: agy + codex, antigravity: agy, codex };
  }, [snapshot]);

  const isInitialLoading = snapshot === null;
  const hasActiveFilters = search.trim().length > 0 || sourceFilter !== "all";
  const totalSessionCount = snapshot?.total_sessions ?? loadedCounts.all;

  const filteredRoots = useMemo(() => {
    const list = snapshot?.sessions ?? [];
    const q = search.trim().toLowerCase();

    const matchesQuery = (node: ObservedSessionSummary): boolean => {
      if (!q) return true;
      const hay = [
        node.current_task ?? "",
        node.mission_label ?? "",
        node.activity_phase ?? "",
        ...(node.active_files ?? []),
        node.current_focus,
        node.current_thought,
        node.role,
        node.agent_type,
        node.workspace,
        node.latest_action,
        node.model,
        node.title,
        node.session_id,
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q) || node.children.some((c) => matchesQuery(c));
    };

    return list.filter((root) => {
      if (sourceFilter !== "all" && root.source !== sourceFilter) {
        return false;
      }
      if (activeOnly && !hasActiveInSubtree(root)) {
        return false;
      }
      return matchesQuery(root);
    });
  }, [snapshot, sourceFilter, search, activeOnly]);

  const visibleIds = useMemo(() => collectVisibleIds(filteredRoots), [filteredRoots]);

  useEffect(() => {
    if (filteredRoots.length === 0) {
      setSelectedId(null);
      return;
    }
    setSelectedId((prev) => {
      if (prev && visibleIds.has(prev)) return prev;
      return filteredRoots[0].session_id;
    });
  }, [filteredRoots, visibleIds]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    void fetchDetailOnce(selectedId);
  }, [selectedId, fetchDetailOnce]);

  const selectedSummary = useMemo(
    () => (selectedId ? flatById.get(selectedId) ?? null : null),
    [flatById, selectedId],
  );

  const selectedStamp = `${selectedSummary?.last_activity_at ?? ""}:${selectedSummary?.step_count ?? 0}:${selectedSummary?.tool_call_count ?? 0}:${selectedSummary?.current_task ?? ""}:${selectedSummary?.current_thought ?? ""}`;
  useEffect(() => {
    if (!liveEnabled || !selectedId || !selectedSummary) return;
    void fetchDetailOnce(selectedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedStamp]);

  const filteredEvents = useMemo(() => {
    const raw = detail?.events ?? [];
    const matched = raw.filter((ev) => {
      if (eventFilter === "work") {
        return (
          ev.kind === "tool" ||
          ev.kind === "thought" ||
          ev.kind === "error" ||
          ev.kind === "system"
        );
      }
      if (eventFilter === "thought") return ev.kind === "thought";
      if (eventFilter === "tool") return ev.kind === "tool";
      if (eventFilter === "error") return ev.kind === "error";
      if (eventFilter === "message") {
        return ev.kind === "user" || ev.kind === "assistant";
      }
      return true;
    });
    return newestFirst ? [...matched].reverse() : matched;
  }, [detail, eventFilter, newestFirst]);

  const handleSelectFromDeck = (sessionId: string) => {
    setSelectedId(sessionId);
    setInspectorOpen(true);
    const reduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.setTimeout(() => {
      inspectorRef.current?.scrollIntoView({
        behavior: reduced ? "auto" : "smooth",
        block: "nearest",
      });
    }, 60);
  };

  const handleShowAllSessions = () => {
    setActiveOnly(false);
  };

  const handleResetFilters = () => {
    setSearch("");
    setSourceFilter("all");
  };

  const renderEmptyFallbackCard = () => (
    <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/70 p-8 text-center">
      {isInitialLoading ? (
        <>
          <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-2xl border border-slate-700 bg-slate-950 text-emerald-300">
            <Loader2
              className="h-5 w-5 animate-spin motion-reduce:animate-none"
              aria-hidden="true"
            />
          </div>
          <h3 className="text-sm font-bold text-slate-100">{t("live.loadingHeading")}</h3>
          <p className="mx-auto mt-1.5 max-w-md text-xs leading-relaxed text-slate-400">
            {t("live.loadingSub")}
          </p>
        </>
      ) : activeOnly && !hasActiveFilters ? (
        <>
          <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-2xl border border-slate-700 bg-slate-950 text-emerald-300">
            <Layers className="h-5 w-5" aria-hidden="true" />
          </div>
          <h3 className="text-sm font-bold text-slate-100">{t("live.emptyActiveHeading")}</h3>
          <p className="mx-auto mt-1.5 max-w-md text-xs leading-relaxed text-slate-400">
            {t("live.emptyActiveSub")}
            {totalSessionCount > 0 ? (
              <span className="tabular-nums">
                {" "}
                {t("live.observedRecent", { count: totalSessionCount })}
              </span>
            ) : null}
          </p>
          <div className="mt-4 flex justify-center">
            <button
              type="button"
              onClick={handleShowAllSessions}
              className={`inline-flex items-center gap-1.5 rounded-xl border border-cyan-400/50 bg-cyan-500/15 px-3.5 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 ${DARK_FOCUS}`}
            >
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="tabular-nums">
                {totalSessionCount > 0
                  ? t("live.viewRecentBtn", { count: totalSessionCount })
                  : t("live.switchAllBtn")}
              </span>
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-2xl border border-slate-700 bg-slate-950 text-emerald-300">
            <Layers className="h-5 w-5" aria-hidden="true" />
          </div>
          <h3 className="text-sm font-bold text-slate-100">{t("live.emptyFilteredHeading")}</h3>
          <p className="mt-1.5 text-xs text-slate-400">{t("live.emptyFilteredSub")}</p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <button
              type="button"
              onClick={handleResetFilters}
              className={`inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-semibold text-slate-100 transition hover:bg-slate-700 ${DARK_FOCUS}`}
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("live.resetFiltersBtn")}</span>
            </button>
            {activeOnly && totalSessionCount > 0 && (
              <button
                type="button"
                onClick={handleShowAllSessions}
                className={`inline-flex items-center gap-1.5 rounded-xl border border-cyan-400/50 bg-cyan-500/15 px-3.5 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 ${DARK_FOCUS}`}
              >
                <span className="tabular-nums">
                  {t("live.viewRecentBtn", { count: totalSessionCount })}
                </span>
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );

  const renderSidebarCard = (node: ObservedSessionSummary, nested = false) => {
    const meta = SESSION_STATUS_META[node.status] ?? SESSION_STATUS_META.idle;
    const phase = resolveActivityPhase(node);
    const headline = getWorkHeadline(node, locale);
    const missionChip = getMissionChip(node);
    const activeFiles = (node.active_files ?? []).slice(0, 2);
    const isSelected = node.session_id === selectedId;
    const progressPct =
      node.steps_total > 0 ? Math.round((node.steps_done / node.steps_total) * 100) : null;

    return (
      <div key={node.session_id} className={`min-w-0 ${nested ? "mt-2" : ""}`}>
        <button
          type="button"
          aria-pressed={isSelected}
          onClick={() => setSelectedId(node.session_id)}
          className={`w-full min-w-0 overflow-hidden rounded-xl border p-3 text-left transition ${DARK_FOCUS} ${
            isSelected
              ? "border-cyan-400/70 bg-cyan-500/10 shadow-[0_0_0_1px_rgba(34,211,238,0.2)]"
              : nested
                ? "border-slate-800/80 bg-slate-950/70 hover:border-slate-700"
                : "border-slate-800 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-900/70"
          }`}
        >
          <div className="flex min-w-0 items-start gap-2.5">
            <AgentIcon
              source={node.source}
              isSubagent={node.is_subagent}
              agentType={node.agent_type}
              role={node.role}
              status={node.status}
              size="sm"
              decorative
            />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <div className="flex items-center gap-1.5">
                  <ActivityPhaseBadge phase={phase} surface="dark" size="xs" />
                  <span
                    className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[9.5px] font-bold leading-none ${meta.badge}`}
                  >
                    {meta.label}
                  </span>
                </div>
                <span className="inline-flex shrink-0 items-center gap-1 text-[10.5px] tabular-nums text-slate-400">
                  <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                  {formatRelTime(node.seconds_since_activity, locale)}
                </span>
              </div>
              <div className="mt-1.5 line-clamp-2 break-words text-xs font-bold leading-snug text-slate-50">
                {headline}
              </div>
              {missionChip && (
                <div className="mt-0.5 truncate font-mono text-[10.5px] text-slate-400">
                  {missionChip}
                </div>
              )}
            </div>
          </div>

          {activeFiles.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1">
              {activeFiles.map((f) => (
                <span
                  key={f}
                  title={f}
                  className="inline-flex max-w-[140px] items-center gap-1 rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200"
                >
                  <FileCode2 className="h-2.5 w-2.5 shrink-0 text-cyan-400" aria-hidden="true" />
                  <span className="truncate">{f}</span>
                </span>
              ))}
            </div>
          )}

          {node.current_thought && (
            <div className="mt-1.5 flex min-w-0 items-start gap-1.5 rounded-lg bg-indigo-500/10 px-2 py-1 text-[10.5px] text-indigo-200">
              <Brain className="mt-0.5 h-3 w-3 shrink-0 text-indigo-300" aria-hidden="true" />
              <span className="line-clamp-2 break-words leading-snug">{node.current_thought}</span>
            </div>
          )}

          {progressPct !== null && (
            <div className="mt-2 min-w-0">
              <div className="mb-0.5 flex items-center justify-between gap-2 text-[10px] text-slate-400">
                <span>{t("live.progressShort")}</span>
                <span className="shrink-0 font-mono tabular-nums text-emerald-300">
                  {node.steps_done}/{node.steps_total} ({progressPct}%)
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-cyan-400 to-emerald-400 transition-all motion-reduce:transition-none"
                  style={{ width: `${Math.max(4, progressPct)}%` }}
                />
              </div>
            </div>
          )}
        </button>

        {node.children.length > 0 && (
          <div className="ml-3.5 min-w-0 border-l border-slate-800 pl-3">
            {node.children.map((child) => renderSidebarCard(child, true))}
          </div>
        )}
      </div>
    );
  };

  const parentSummary =
    detail?.parent_session_id ? flatById.get(detail.parent_session_id) ?? null : null;

  const renderInspector = (closable = false) => {
    if (!detail) {
      return (
        <div className="flex min-h-[240px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-8 text-center text-sm text-slate-400">
          {loadingDetail ? (
            <>
              <Loader2
                className="h-6 w-6 animate-spin text-cyan-400 motion-reduce:animate-none"
                aria-hidden="true"
              />
              <span className="mt-2 text-xs">{t("live.inspectorLoading")}</span>
            </>
          ) : (
            t("live.inspectorEmpty")
          )}
        </div>
      );
    }

    const detailKind = resolveAgentVisualKind({
      source: detail.source,
      isSubagent: detail.is_subagent,
      agentType: detail.agent_type,
      role: detail.role,
    });
    const detailKindMeta = AGENT_KIND_META[detailKind];
    const detailKindLabel = getAgentKindLabel(detailKind, locale);
    const detailPhase = resolveActivityPhase(detail);
    const detailHeadline = getWorkHeadline(detail, locale);
    const detailMission = getMissionChip(detail);
    const detailFiles = detail.active_files ?? [];

    return (
      <div className="space-y-4">
        {/* Session Work-State Header */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 flex-1 items-start gap-3.5">
              <AgentIcon
                source={detail.source}
                isSubagent={detail.is_subagent}
                agentType={detail.agent_type}
                role={detail.role}
                status={detail.status}
                size="lg"
                decorative
              />
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`text-xs font-bold ${detailKindMeta.text}`}>
                    {detailKindLabel}
                  </span>
                  <ActivityPhaseBadge phase={detailPhase} surface="dark" size="sm" />
                  <span
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold ${
                      (SESSION_STATUS_META[detail.status] ?? SESSION_STATUS_META.idle).badge
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`h-1.5 w-1.5 rounded-full ${
                        (SESSION_STATUS_META[detail.status] ?? SESSION_STATUS_META.idle).dot
                      }`}
                    />
                    {(SESSION_STATUS_META[detail.status] ?? SESSION_STATUS_META.idle).label}
                  </span>
                  {detail.workspace && (
                    <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 font-mono text-[10.5px] text-cyan-200">
                      <FolderGit2 className="h-3 w-3" aria-hidden="true" />
                      {detail.workspace}
                    </span>
                  )}
                  {detail.model && (
                    <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10.5px] text-slate-200">
                      {detail.model}
                    </span>
                  )}
                  <span className="text-[11px] tabular-nums text-slate-400">
                    {formatRelTime(detail.seconds_since_activity, locale)}
                  </span>
                </div>

                <h3 className="break-words text-base font-bold leading-snug text-slate-50">
                  {detailHeadline}
                </h3>

                <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                  {detailMission && detailMission !== detailHeadline && (
                    <span className="font-medium text-slate-300">{detailMission}</span>
                  )}
                  <span className="truncate font-mono text-[10.5px] text-slate-400">
                    {detail.session_id}
                  </span>
                </div>

                {parentSummary && (
                  <button
                    type="button"
                    onClick={() => setSelectedId(parentSummary.session_id)}
                    className={`inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-cyan-300 hover:border-cyan-500/50 ${DARK_FOCUS}`}
                  >
                    <ArrowUpRight className="h-3 w-3" aria-hidden="true" />{" "}
                    {t("live.backToParent", { name: getWorkHeadline(parentSummary, locale) })}
                  </button>
                )}
              </div>
            </div>

            <div className="flex shrink-0 items-start gap-2">
              <div className="grid grid-cols-3 gap-2.5 rounded-xl border border-slate-800 bg-slate-950/75 p-2.5 text-center text-[10.5px]">
                <div>
                  <div className="text-slate-400">In</div>
                  <div className="font-mono font-bold tabular-nums text-slate-100">
                    {formatTokens(detail.tokens.input_tokens)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-400">Cache</div>
                  <div className="font-mono font-bold tabular-nums text-cyan-300">
                    {formatTokens(detail.tokens.cache_read_tokens)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-400">Out</div>
                  <div className="font-mono font-bold tabular-nums text-emerald-300">
                    {formatTokens(detail.tokens.output_tokens)}
                  </div>
                </div>
              </div>

              {closable && (
                <button
                  type="button"
                  onClick={() => setInspectorOpen(false)}
                  aria-label={t("live.inspectorClose")}
                  title={t("live.inspectorClose")}
                  className={`rounded-xl border border-slate-700 bg-slate-950 p-2 text-slate-300 hover:bg-slate-800 hover:text-white ${DARK_FOCUS}`}
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          {/* Active Files / Targets Strip (Full Untruncated Disclosure) */}
          {detailFiles.length > 0 && (
            <div className="mt-4 border-t border-slate-800/90 pt-3">
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold text-slate-300">
                <FileCode2 className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                <span>{t("live.activeFilesTitle")}</span>
                <span className="font-mono text-[10.5px] tabular-nums text-slate-400">
                  ({detailFiles.length})
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {detailFiles.map((fileTarget) => (
                  <span
                    key={fileTarget}
                    className="inline-flex items-center gap-1.5 break-all rounded-lg border border-slate-700 bg-slate-950/90 px-2.5 py-1 font-mono text-[11px] text-cyan-200"
                  >
                    <FileCode2 className="h-3 w-3 shrink-0 text-cyan-400" aria-hidden="true" />
                    <span>{fileTarget}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Progress + Thoughts Dual Hero */}
        <div className="grid gap-4 md:grid-cols-2">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-4">
            <div className="mb-2.5 flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-cyan-300">
                <Activity className="h-4 w-4" aria-hidden="true" />
                <span>{t("live.progressTitle")}</span>
              </div>
              {detail.steps_total > 0 && (
                <span className="font-mono text-[11px] font-semibold tabular-nums text-emerald-300">
                  {detail.steps_done}/{detail.steps_total} (
                  {Math.round((detail.steps_done / Math.max(1, detail.steps_total)) * 100)}%)
                </span>
              )}
            </div>

            {(detail.current_focus || detail.latest_action) && (
              <div className="mb-3 rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-3 py-2 text-xs text-cyan-100">
                <span className="font-semibold text-cyan-300">{t("live.currentActionPrefix")}</span>
                {detail.current_focus || detail.latest_action}
              </div>
            )}

            {detail.steps.length > 0 ? (
              <div className="max-h-52 space-y-1.5 overflow-y-auto pr-0.5">
                {detail.steps.map((st, idx) => (
                  <div
                    key={`${st.title}-${idx}`}
                    className="flex items-center gap-2 rounded-lg bg-slate-950/75 px-2.5 py-1.5 text-xs"
                  >
                    {st.status === "done" ? (
                      <CheckCircle2
                        className="h-3.5 w-3.5 shrink-0 text-emerald-400"
                        aria-hidden="true"
                      />
                    ) : st.status === "in_progress" ? (
                      <Loader2
                        className="h-3.5 w-3.5 shrink-0 animate-spin text-cyan-400 motion-reduce:animate-none"
                        aria-hidden="true"
                      />
                    ) : st.status === "failed" ? (
                      <XCircle
                        className="h-3.5 w-3.5 shrink-0 text-rose-400"
                        aria-hidden="true"
                      />
                    ) : (
                      <Circle className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                    )}
                    <span
                      className={
                        st.status === "done"
                          ? "text-slate-400 line-through"
                          : st.status === "in_progress"
                            ? "font-semibold text-cyan-200"
                            : "text-slate-200"
                      }
                    >
                      {st.title}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-800 p-4 text-xs text-slate-400">
                {detail.latest_action ? (
                  <div>
                    <div className="text-[10.5px] font-semibold text-slate-400">
                      {t("live.latestToolAction")}
                    </div>
                    <div className="mt-1 break-words text-slate-200">{detail.latest_action}</div>
                  </div>
                ) : (
                  t("live.noSteps")
                )}
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-indigo-500/25 bg-slate-900/75 p-4">
            <div className="mb-2.5 flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-200">
                <Brain className="h-4 w-4 text-indigo-300" aria-hidden="true" />
                <span>{t("live.thoughtsTitle")}</span>
              </div>
              <span className="font-mono text-[10.5px] tabular-nums text-slate-400">
                {t("live.thoughtCount", { count: detail.recent_thoughts.length })}
              </span>
            </div>

            {detail.current_thought ? (
              <div className="space-y-2.5">
                <div className="rounded-xl border border-indigo-500/35 bg-indigo-500/10 p-3 text-xs leading-relaxed text-indigo-100">
                  {detail.current_thought}
                </div>
                {detail.recent_thoughts.length > 1 && (
                  <div className="max-h-36 space-y-1.5 overflow-y-auto pr-0.5">
                    {[...detail.recent_thoughts]
                      .reverse()
                      .slice(1, 6)
                      .map((th) => (
                        <div
                          key={`th-${th.step_index}-${th.timestamp}`}
                          className="rounded-lg bg-slate-950/75 px-2.5 py-1.5 text-[11px] text-slate-300"
                        >
                          <span className="mr-1.5 font-mono text-[10px] tabular-nums text-indigo-300">
                            {formatClock(th.timestamp, locale) || `#${th.step_index}`}
                          </span>
                          <span>{th.detail}</span>
                        </div>
                      ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-800 p-4 text-xs text-slate-400">
                {t("live.noThoughts")}
              </div>
            )}
          </div>
        </div>

        {/* Spawned Subagents Grid */}
        {detail.subagents.length > 0 && (
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-fuchsia-200">
              <Bot className="h-4 w-4 text-fuchsia-300" aria-hidden="true" />
              <span className="tabular-nums">
                {t("live.subagentsTitle", { count: detail.subagents.length })}
              </span>
            </div>
            <div className="grid gap-2.5 sm:grid-cols-2">
              {detail.subagents.map((ref) => {
                const liveChild = flatById.get(ref.conversation_id);
                const childMeta =
                  SESSION_STATUS_META[liveChild?.status ?? "idle"] ?? SESSION_STATUS_META.idle;
                const childPhase = liveChild ? resolveActivityPhase(liveChild) : "idle";
                return (
                  <button
                    key={ref.conversation_id}
                    type="button"
                    disabled={!liveChild}
                    onClick={() => {
                      if (liveChild) setSelectedId(liveChild.session_id);
                    }}
                    className={`flex min-w-0 items-start gap-2.5 rounded-xl border border-fuchsia-500/25 bg-slate-950/75 p-3 text-left transition hover:border-fuchsia-400/60 disabled:cursor-default disabled:opacity-75 ${DARK_FOCUS}`}
                  >
                    <AgentIcon
                      source={liveChild?.source ?? detail.source}
                      isSubagent
                      agentType={ref.type_name || liveChild?.agent_type}
                      role={ref.role || liveChild?.role}
                      status={liveChild?.status}
                      size="sm"
                      decorative
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="truncate text-xs font-semibold text-slate-50">
                          {ref.role || ref.type_name || ref.conversation_id.slice(0, 8)}
                        </span>
                        <div className="flex items-center gap-1">
                          {liveChild && (
                            <ActivityPhaseBadge phase={childPhase} surface="dark" size="xs" />
                          )}
                          <span
                            className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[9.5px] font-bold leading-none ${childMeta.badge}`}
                          >
                            {liveChild ? childMeta.label : "DETACHED"}
                          </span>
                        </div>
                      </div>
                      <p className="mt-1 line-clamp-2 text-[11px] text-slate-300">
                        {liveChild
                          ? getWorkHeadline(liveChild, locale)
                          : ref.prompt_preview || t("live.subagentReady")}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Work-Centric Activity Timeline */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-50">
              <Terminal className="h-4 w-4 text-cyan-400" aria-hidden="true" />
              <span className="tabular-nums">
                {t("live.timelineTitle", { count: filteredEvents.length })}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <div
                role="group"
                aria-label={t("live.timelineFilterAria")}
                className="flex flex-wrap items-center gap-1"
              >
                {(
                  [
                    { id: "work", label: t("live.filterWork") },
                    { id: "tool", label: t("live.filterTool") },
                    { id: "thought", label: t("live.filterThought") },
                    { id: "error", label: t("live.filterError") },
                    { id: "message", label: t("live.filterMessage") },
                    { id: "all", label: t("live.filterAll") },
                  ] as const
                ).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    aria-pressed={eventFilter === f.id}
                    onClick={() => setEventFilter(f.id)}
                    className={`rounded-lg px-2 py-1 text-[10.5px] font-medium transition ${DARK_FOCUS} ${
                      eventFilter === f.id
                        ? "bg-slate-700 text-cyan-200"
                        : "bg-slate-950 text-slate-400 hover:text-slate-100"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                aria-pressed={newestFirst}
                onClick={() => setNewestFirst((v) => !v)}
                className={`rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[10.5px] text-slate-300 hover:bg-slate-800 ${DARK_FOCUS}`}
              >
                {newestFirst ? t("live.sortNewest") : t("live.sortOldest")}
              </button>
            </div>
          </div>

          <div className="max-h-[400px] space-y-2 overflow-y-auto pr-1">
            {filteredEvents.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-400">{t("live.timelineEmpty")}</p>
            ) : (
              filteredEvents.map((ev) => (
                <div
                  key={`${ev.step_index}-${ev.kind}-${ev.timestamp}-${ev.title}`}
                  className={`rounded-xl border p-3 ${
                    ev.kind === "thought"
                      ? "border-indigo-500/25 bg-indigo-950/20"
                      : "border-slate-800/90 bg-slate-950/75"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      {renderEventBadge(ev, locale)}
                      <span className="font-mono text-[10.5px] tabular-nums text-slate-400">
                        #{ev.step_index}
                      </span>
                      <span className="break-words text-xs font-semibold text-slate-100">
                        {ev.title}
                      </span>
                    </div>
                    <span className="shrink-0 font-mono text-[10.5px] tabular-nums text-slate-400">
                      {formatClock(ev.timestamp, locale)}
                    </span>
                  </div>
                  {ev.tool_calls.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {ev.tool_calls.map((tc, i) => (
                        <span
                          key={`${ev.step_index}-tc-${i}`}
                          className="inline-flex max-w-full items-center gap-1 rounded-md border border-slate-700/80 bg-slate-900 px-2 py-0.5 font-mono text-[10.5px] text-slate-200"
                        >
                          <span className="text-violet-300">{tc.name}</span>
                          {tc.summary && tc.summary !== tc.name && (
                            <span className="truncate text-slate-400">· {tc.summary}</span>
                          )}
                        </span>
                      ))}
                    </div>
                  )}
                  {ev.detail && (
                    <p className="mt-1.5 break-words text-[11.5px] leading-relaxed text-slate-300">
                      {ev.detail}
                    </p>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-5">
      {/* Single Atomic Live Region for Screen Readers */}
      <span className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {t("live.srStatus", {
          total: loadedCounts.all,
          active: snapshot?.active_count ?? 0,
          subagents: snapshot?.subagent_count ?? 0,
          scope: activeOnly ? t("live.scopeActive") : t("live.scopeAll"),
        })}
      </span>

      {/* ATG Managed Mission Teams Bridge Banner */}
      {managedMissions.length > 0 && (
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-cyan-500/30 bg-cyan-950/20 px-4 py-3 text-xs">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-400/40 bg-cyan-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-cyan-200">
              <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              {t("live.managedBannerTitle")}
            </span>
            <span className="font-medium text-slate-200">
              {t("live.managedBannerDesc", {
                missions: managedMissions.length,
                agents: managedAgents.length,
                cli: managedAgents.filter((a) => a.execution_mode === "cli_agent").length,
              })}
            </span>
            {managedMissions.some((m) => m.status === "waiting_hitl") && (
              <span className="rounded-full border border-amber-400/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200">
                {t("live.managedPendingHitl", {
                  count: managedMissions.filter((m) => m.status === "waiting_hitl").length,
                })}
              </span>
            )}
            <span className="truncate text-slate-400">
              {t("live.managedLatest", { title: managedMissions[0].title })}
            </span>
          </div>
          {onOpenMission && (
            <button
              type="button"
              onClick={() => onOpenMission(managedMissions[0].mission_id)}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-cyan-400/50 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-100 transition hover:bg-cyan-500/25 ${DARK_FOCUS}`}
            >
              <span>{t("live.managedOpenTree")}</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </section>
      )}

      {/* Unified Multi-Source Toolbar */}
      <section className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900/95 via-slate-900/80 to-slate-950 p-4 shadow-xl sm:p-5">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase ${
                  connMode === "sse"
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200"
                    : connMode === "polling"
                      ? "border-cyan-500/40 bg-cyan-500/15 text-cyan-200"
                      : "border-slate-700 bg-slate-800 text-slate-300"
                }`}
              >
                <Radio
                  className={`h-3 w-3 ${connMode !== "paused" ? "animate-pulse motion-reduce:animate-none" : ""}`}
                  aria-hidden="true"
                />
                {connMode === "sse" ? "SSE LIVE" : connMode === "polling" ? "POLLING 3S" : "PAUSED"}
              </span>
              <h2 className="text-sm font-bold text-slate-50">{t("live.title")}</h2>
              <span className="rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 font-mono text-[10.5px] font-semibold tabular-nums text-emerald-200">
                {t("live.activeBadge", { count: snapshot?.active_count ?? 0 })}
              </span>
              <span className="rounded-lg border border-fuchsia-500/35 bg-fuchsia-500/15 px-2 py-0.5 font-mono text-[10.5px] font-semibold tabular-nums text-fuchsia-200">
                {t("live.subagentBadge", { count: snapshot?.subagent_count ?? 0 })}
              </span>
            </div>
            <p className="text-xs text-slate-400">{t("live.subtitle")}</p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* View Switcher */}
            <div
              role="group"
              aria-label={t("live.viewGroupAria")}
              className="inline-flex rounded-xl border border-slate-700 bg-slate-950 p-0.5 text-[11px]"
            >
              <button
                type="button"
                aria-pressed={viewMode === "deck"}
                onClick={() => setViewMode("deck")}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${DARK_FOCUS} ${
                  viewMode === "deck"
                    ? "bg-slate-800 text-cyan-200"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t("live.viewDeck")}</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "split"}
                onClick={() => setViewMode("split")}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${DARK_FOCUS} ${
                  viewMode === "split"
                    ? "bg-slate-800 text-cyan-200"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                <LayoutList className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t("live.viewSplit")}</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "3d"}
                onClick={() => setViewMode("3d")}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${DARK_FOCUS} ${
                  viewMode === "3d"
                    ? "bg-slate-800 text-cyan-200"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                <Box className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t("live.view3d")}</span>
              </button>
            </div>

            <button
              type="button"
              aria-pressed={liveEnabled}
              onClick={() => setLiveEnabled((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition ${DARK_FOCUS} ${
                liveEnabled
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                  : "border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700"
              }`}
            >
              {liveEnabled ? (
                <Pause className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{liveEnabled ? t("live.pause") : t("live.resume")}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                void fetchSnapshotOnce();
                if (selectedId) void fetchDetailOnce(selectedId);
              }}
              className={`inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 ${DARK_FOCUS}`}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("live.refresh")}</span>
            </button>
          </div>
        </div>

        {/* Prominent Segmented Scope Toggle + Source Pills + Search */}
        <div className="mt-3.5 flex flex-wrap items-center gap-2">
          {/* Segmented Scope Control (Default: Active Only) */}
          <div
            role="group"
            aria-label={t("live.scopeGroupAria")}
            className="inline-flex shrink-0 items-center gap-1 rounded-xl border border-slate-700 bg-slate-950 p-0.5"
          >
            <button
              type="button"
              aria-pressed={activeOnly}
              onClick={() => setActiveOnly(true)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${DARK_FOCUS} ${
                activeOnly
                  ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                  : "border-transparent text-slate-400 hover:text-slate-100"
              }`}
            >
              <span
                aria-hidden="true"
                className={`h-2 w-2 rounded-full ${activeOnly ? "bg-emerald-400" : "bg-slate-500"}`}
              />
              <span>{t("live.scopeActive")}</span>
              <span className="rounded bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-emerald-200">
                {snapshot?.active_count ?? 0}
              </span>
            </button>
            <button
              type="button"
              aria-pressed={!activeOnly}
              onClick={() => setActiveOnly(false)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${DARK_FOCUS} ${
                !activeOnly
                  ? "border-cyan-400/60 bg-slate-800 text-white"
                  : "border-transparent text-slate-400 hover:text-slate-100"
              }`}
            >
              <span>{t("live.scopeAll")}</span>
              <span className="rounded bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-slate-200">
                {loadedCounts.all}
              </span>
            </button>
          </div>

          {/* Source Filter Group */}
          <div
            role="group"
            aria-label={t("live.sourceGroupAria")}
            className="flex flex-wrap items-center gap-1.5"
          >
            <button
              type="button"
              aria-pressed={sourceFilter === "all"}
              onClick={() => setSourceFilter("all")}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition ${DARK_FOCUS} ${
                sourceFilter === "all"
                  ? "border-cyan-400/60 bg-slate-800 text-white"
                  : "border-slate-800 bg-slate-950/70 text-slate-400 hover:border-slate-700 hover:text-slate-100"
              }`}
            >
              <span>{t("live.sourceAll")}</span>
            </button>

            <button
              type="button"
              aria-pressed={sourceFilter === "antigravity"}
              onClick={() => setSourceFilter("antigravity")}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition ${DARK_FOCUS} ${
                sourceFilter === "antigravity"
                  ? "border-cyan-400/60 bg-slate-800 text-white"
                  : "border-slate-800 bg-slate-950/70 text-slate-400 hover:border-slate-700 hover:text-slate-100"
              }`}
            >
              <AgentIcon source="antigravity" size="xs" decorative />
              <span>Antigravity</span>
              <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-cyan-200">
                {loadedCounts.antigravity}
              </span>
            </button>

            <button
              type="button"
              aria-pressed={sourceFilter === "codex"}
              onClick={() => setSourceFilter("codex")}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition ${DARK_FOCUS} ${
                sourceFilter === "codex"
                  ? "border-amber-400/60 bg-slate-800 text-white"
                  : "border-slate-800 bg-slate-950/70 text-slate-400 hover:border-slate-700 hover:text-slate-100"
              }`}
            >
              <AgentIcon source="codex" size="xs" decorative />
              <span>Codex</span>
              <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-amber-200">
                {loadedCounts.codex}
              </span>
            </button>
          </div>

          <div className="flex min-w-[180px] flex-1 items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 px-3 py-1.5 focus-within:border-cyan-400/70 focus-within:ring-2 focus-within:ring-cyan-400/40">
            <label htmlFor="live-agent-search" className="sr-only">
              {t("live.searchLabel")}
            </label>
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
            <input
              id="live-agent-search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t("live.searchPlaceholder")}
              className="w-full min-w-0 bg-transparent text-xs text-slate-100 placeholder-slate-400 focus:outline-none"
            />
            {search && (
              <button
                type="button"
                aria-label={t("live.clearSearch")}
                onClick={() => setSearch("")}
                className="rounded p-0.5 text-slate-400 hover:text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}
      </section>

      {/* Mode 1 (Default): Stacklands Tactile Felt Tabletop + Work-Centric Deep Inspector */}
      {viewMode === "deck" && (
        <div className="space-y-5">
          <StacklandsBoard
            roots={filteredRoots}
            selectedId={selectedId}
            onSelect={handleSelectFromDeck}
            loading={isInitialLoading}
            activeOnly={activeOnly}
            totalSessionCount={totalSessionCount}
            hasActiveFilters={hasActiveFilters}
            onShowAllSessions={handleShowAllSessions}
            onResetFilters={handleResetFilters}
          />

          {inspectorOpen && selectedId && filteredRoots.length > 0 && (
            <div ref={inspectorRef} className="space-y-2">
              <div className="text-xs font-semibold text-slate-300">
                {t("live.inspectorSectionLabel")}
              </div>
              {renderInspector(true)}
            </div>
          )}
        </div>
      )}

      {/* Mode 2: Split List + Inspector */}
      {viewMode === "split" && (
        <div className="grid gap-5 lg:grid-cols-12">
          <aside className="min-w-0 lg:col-span-4">
            <div className="max-h-[700px] space-y-2.5 overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              {filteredRoots.length === 0 ? (
                renderEmptyFallbackCard()
              ) : (
                filteredRoots.map((root) => renderSidebarCard(root, false))
              )}
            </div>
          </aside>
          <section className="min-w-0 lg:col-span-8">
            {filteredRoots.length === 0 ? renderEmptyFallbackCard() : renderInspector(false)}
          </section>
        </div>
      )}

      {/* Mode 3: Three.js 3D Constellation + Inspector */}
      {viewMode === "3d" && (
        <div className="space-y-5">
          {filteredRoots.length === 0 ? (
            renderEmptyFallbackCard()
          ) : (
            <>
              <AgentTopology3D
                roots={filteredRoots}
                selectedId={selectedId}
                onSelect={(sid) => setSelectedId(sid)}
                heightClass="h-[400px] sm:h-[460px]"
              />
              {renderInspector(false)}
            </>
          )}
        </div>
      )}
    </div>
  );
}
