import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Brain,
  ChevronDown,
  ChevronRight,
  Clock,
  FileCode2,
  FolderGit2,
  GripHorizontal,
  Layers,
  LayoutGrid,
  Loader2,
  Maximize2,
  Minus,
  Plus,
  RotateCcw,
  Sparkles,
  Wrench,
} from "lucide-react";
import { formatRelTime, useI18n } from "../i18n";
import type { ObservedSessionSummary } from "../types";
import {
  ActivityPhaseBadge,
  collectSubtreeDescendants,
  getMissionChip,
  getWorkHeadline,
  hasActiveInSubtree,
  resolveActivityPhase,
} from "./ActivityPhaseBadge";
import {
  AgentIcon,
  type AgentVisualKind,
  getAgentKindLabel,
  resolveAgentVisualKind,
} from "./AgentIcon";

interface Props {
  roots: ObservedSessionSummary[];
  selectedId: string | null;
  onSelect: (sessionId: string) => void;
  loading?: boolean;
  activeOnly: boolean;
  totalSessionCount: number;
  hasActiveFilters: boolean;
  onShowAllSessions: () => void;
  onResetFilters: () => void;
}

interface Point {
  x: number;
  y: number;
}

const STORAGE_KEY = "atg_stacklands_canvas_v2";
const STACK_GAP_X = 20;
const STACK_GAP_Y = 24;
const TABLE_PAD = 16;

const MIN_ZOOM = 0.45;
const MAX_ZOOM = 1.5;
const ZOOM_STEP = 0.1;

const WORLD_MIN_X = -1200;
const WORLD_MAX_X = 3200;
const WORLD_MIN_Y = -400;
const WORLD_MAX_Y = 2600;

const HEADER_BAND_STYLES: Record<AgentVisualKind, string> = {
  antigravity: "bg-[#0e7490] text-[#f0fdfa]",
  codex: "bg-[#9a3412] text-[#fffbeb]",
  browser: "bg-[#0369a1] text-[#f0f9ff]",
  research: "bg-[#6d28d9] text-[#f5f3ff]",
  review: "bg-[#047857] text-[#ecfdf5]",
  coder: "bg-[#a21caf] text-[#fdf4ff]",
  image: "bg-[#be185d] text-[#fdf2f8]",
  deep_agent: "bg-[#5b21b6] text-[#f5f3ff]",
  subagent: "bg-[#7e22ce] text-[#faf5ff]",
};

function clampZoom(value: number): number {
  return Math.round(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, value)) * 100) / 100;
}

function clampWorldX(x: number): number {
  return Math.max(WORLD_MIN_X, Math.min(WORLD_MAX_X, x));
}

function clampWorldY(y: number): number {
  return Math.max(WORLD_MIN_Y, Math.min(WORLD_MAX_Y, y));
}

function loadSavedPositions(): Record<string, Point> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return typeof parsed === "object" && parsed !== null
      ? (parsed as Record<string, Point>)
      : {};
  } catch {
    return {};
  }
}

function estimateStackHeight(
  session: ObservedSessionSummary,
  expandedChildren: Record<string, boolean>,
  expandAll: boolean,
): number {
  const hasProgressBar = hasActiveInSubtree(session) || session.steps_total > 0;
  const hasFiles = (session.active_files?.length ?? 0) > 0;
  const parentHeight =
    (hasProgressBar ? 38 : 0) +
    194 +
    (hasFiles ? 34 : 0) +
    (session.current_thought ? 76 : 0);

  const descendants = collectSubtreeDescendants(session);
  let childrenHeight = 0;
  for (const { session: child } of descendants) {
    const isExpanded = expandAll || Boolean(expandedChildren[child.session_id]);
    const childHasFiles = (child.active_files?.length ?? 0) > 0;
    const childActive = child.status === "active";
    if (isExpanded) {
      childrenHeight += 152 + (childHasFiles ? 30 : 0) + (child.current_thought ? 72 : 0);
    } else if (childActive) {
      childrenHeight += 112 + (childHasFiles || child.current_thought ? 28 : 0);
    } else {
      childrenHeight += 74;
    }
  }
  return parentHeight + childrenHeight;
}

export function StacklandsBoard({
  roots,
  selectedId,
  onSelect,
  loading = false,
  activeOnly,
  totalSessionCount,
  hasActiveFilters,
  onShowAllSessions,
  onResetFilters,
}: Props) {
  const { locale, t } = useI18n();
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const stackElRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const [canvasWidth, setCanvasWidth] = useState(960);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({
    width: 960,
    height: 540,
  });
  const [savedPos, setSavedPos] = useState<Record<string, Point>>(() => loadSavedPositions());
  const [zOrder, setZOrder] = useState<Record<string, number>>({});
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [expandedChildren, setExpandedChildren] = useState<Record<string, boolean>>({});
  const [expandAllStacks, setExpandAllStacks] = useState(false);
  const [showDeck, setShowDeck] = useState(false);

  // Tabletop zoom & pan state
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const [isPanning, setIsPanning] = useState(false);
  const [animateTransform, setAnimateTransform] = useState(false);

  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const panRef = useRef(pan);
  panRef.current = pan;
  const viewportSizeRef = useRef(viewportSize);
  viewportSizeRef.current = viewportSize;

  const zCounterRef = useRef(10);
  const dragStateRef = useRef<{
    id: string;
    startClientX: number;
    startClientY: number;
    originX: number;
    originY: number;
    moved: boolean;
  } | null>(null);

  const panStateRef = useRef<{
    pointerId: number;
    startClientX: number;
    startClientY: number;
    originPanX: number;
    originPanY: number;
  } | null>(null);

  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const update = () => {
      setCanvasWidth(Math.max(300, Math.floor(el.clientWidth)));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(savedPos));
    } catch {
      // Ignore storage quota issues.
    }
  }, [savedPos]);

  const { activeRoots, tableRoots, deckRoots } = useMemo(() => {
    const active = roots.filter((r) => hasActiveInSubtree(r));
    if (activeOnly) {
      return { activeRoots: active, tableRoots: active, deckRoots: [] as ObservedSessionSummary[] };
    }
    const idle = roots.filter((r) => !active.includes(r));
    const onTable =
      active.length >= 6 ? active : [...active, ...idle.slice(0, Math.max(0, 6 - active.length))];
    const onTableIds = new Set(onTable.map((r) => r.session_id));
    const inDeck = roots.filter((r) => !onTableIds.has(r.session_id));
    return { activeRoots: active, tableRoots: onTable, deckRoots: inDeck };
  }, [roots, activeOnly]);

  const hasCards = tableRoots.length > 0;

  useEffect(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    const update = () => {
      setViewportSize({
        width: Math.max(300, Math.floor(vp.clientWidth)),
        height: Math.max(320, Math.floor(vp.clientHeight)),
      });
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(vp);
    return () => ro.disconnect();
  }, [hasCards]);

  const { cardWidth, autoPositions } = useMemo(() => {
    const innerWidth = Math.max(264, canvasWidth - TABLE_PAD * 2);
    const cols =
      innerWidth >= 1140 ? 4 : innerWidth >= 840 ? 3 : innerWidth >= 560 ? 2 : 1;
    const width =
      cols === 1
        ? Math.min(360, innerWidth)
        : Math.max(264, Math.min(296, Math.floor((innerWidth - STACK_GAP_X * (cols - 1)) / cols)));

    const totalGridWidth = cols * width + (cols - 1) * STACK_GAP_X;
    const startX = TABLE_PAD + Math.max(0, Math.floor((innerWidth - totalGridWidth) / 2));

    const colY = Array<number>(cols).fill(TABLE_PAD);
    const positions: Record<string, Point> = {};

    for (const root of tableRoots) {
      let bestCol = 0;
      for (let c = 1; c < cols; c++) {
        if (colY[c] < colY[bestCol]) bestCol = c;
      }
      const x = startX + bestCol * (width + STACK_GAP_X);
      const y = colY[bestCol];
      positions[root.session_id] = { x, y };
      colY[bestCol] =
        y + estimateStackHeight(root, expandedChildren, expandAllStacks) + STACK_GAP_Y;
    }

    return {
      cardWidth: width,
      autoPositions: positions,
    };
  }, [canvasWidth, tableRoots, expandedChildren, expandAllStacks]);

  const hasCustomLayout = tableRoots.some((r) => Boolean(savedPos[r.session_id]));
  const isViewportTransformed = zoom !== 1 || pan.x !== 0 || pan.y !== 0;
  const totalSubagentsOnTable = useMemo(
    () =>
      tableRoots.reduce((acc, root) => acc + collectSubtreeDescendants(root).length, 0),
    [tableRoots],
  );

  const zoomAround = useCallback(
    (nextZoomRaw: number, anchorX: number, anchorY: number, animate = false) => {
      const prevZoom = zoomRef.current;
      const nextZoom = clampZoom(nextZoomRaw);
      if (nextZoom === prevZoom) return;
      const prevPan = panRef.current;
      const worldX = (anchorX - prevPan.x) / prevZoom;
      const worldY = (anchorY - prevPan.y) / prevZoom;
      const nextPan = {
        x: Math.round(anchorX - worldX * nextZoom),
        y: Math.round(anchorY - worldY * nextZoom),
      };
      setAnimateTransform(animate);
      zoomRef.current = nextZoom;
      panRef.current = nextPan;
      setZoom(nextZoom);
      setPan(nextPan);
    },
    [],
  );

  const zoomByStep = useCallback(
    (delta: number) => {
      const vp = viewportSizeRef.current;
      zoomAround(zoomRef.current + delta, vp.width / 2, vp.height / 2, true);
    },
    [zoomAround],
  );

  const resetViewport = useCallback(() => {
    setAnimateTransform(true);
    zoomRef.current = 1;
    panRef.current = { x: 0, y: 0 };
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }, []);

  const tidyTable = useCallback(() => {
    setSavedPos({});
    setZOrder({});
    resetViewport();
  }, [resetViewport]);

  const getPosition = useCallback(
    (sessionId: string): Point => {
      const custom = savedPos[sessionId];
      if (custom) {
        return {
          x: clampWorldX(custom.x),
          y: clampWorldY(custom.y),
        };
      }
      return autoPositions[sessionId] ?? { x: TABLE_PAD, y: TABLE_PAD };
    },
    [savedPos, autoPositions],
  );

  const fitToView = useCallback(() => {
    if (tableRoots.length === 0) {
      resetViewport();
      return;
    }

    const vpEl = viewportRef.current;
    const vpW = Math.max(300, vpEl?.clientWidth ?? viewportSizeRef.current.width);
    const vpH = Math.max(320, vpEl?.clientHeight ?? viewportSizeRef.current.height);

    let minX = Number.POSITIVE_INFINITY;
    let minY = Number.POSITIVE_INFINITY;
    let maxX = Number.NEGATIVE_INFINITY;
    let maxY = Number.NEGATIVE_INFINITY;

    for (const root of tableRoots) {
      const pos = getPosition(root.session_id);
      const el = stackElRefs.current[root.session_id];
      const w = el && el.offsetWidth > 0 ? el.offsetWidth : cardWidth;
      const h =
        el && el.offsetHeight > 0
          ? el.offsetHeight
          : estimateStackHeight(root, expandedChildren, expandAllStacks);
      minX = Math.min(minX, pos.x);
      minY = Math.min(minY, pos.y);
      maxX = Math.max(maxX, pos.x + w);
      maxY = Math.max(maxY, pos.y + h);
    }

    if (!Number.isFinite(minX) || !Number.isFinite(minY)) {
      resetViewport();
      return;
    }

    const contentW = Math.max(1, maxX - minX);
    const contentH = Math.max(1, maxY - minY);
    const pad = 24;
    const availW = Math.max(120, vpW - pad * 2);
    const availH = Math.max(120, vpH - pad * 2);

    const fitZoom = clampZoom(Math.min(availW / contentW, availH / contentH, 1.0));
    const scaledW = contentW * fitZoom;
    const scaledH = contentH * fitZoom;
    const nextPan = {
      x: Math.round((vpW - scaledW) / 2 - minX * fitZoom),
      y:
        scaledH <= availH
          ? Math.round((vpH - scaledH) / 2 - minY * fitZoom)
          : Math.round(pad - minY * fitZoom),
    };

    setAnimateTransform(true);
    zoomRef.current = fitZoom;
    panRef.current = nextPan;
    setZoom(fitZoom);
    setPan(nextPan);
  }, [tableRoots, getPosition, cardWidth, expandedChildren, expandAllStacks, resetViewport]);

  // Native non-passive Ctrl/Meta + Wheel (and trackpad pinch) zoom around pointer coordinates.
  useEffect(() => {
    const vp = viewportRef.current;
    if (!vp) return;

    const handleWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const rect = vp.getBoundingClientRect();
      const anchorX = e.clientX - rect.left;
      const anchorY = e.clientY - rect.top;
      const clampedDelta = Math.max(-120, Math.min(120, e.deltaY));
      const factor = Math.exp(-clampedDelta * 0.0024);
      zoomAround(zoomRef.current * factor, anchorX, anchorY, false);
    };

    vp.addEventListener("wheel", handleWheel, { passive: false });
    return () => vp.removeEventListener("wheel", handleWheel);
  }, [hasCards, zoomAround]);

  const resetCardPosition = (sessionId: string) => {
    setSavedPos((prev) => {
      if (!(sessionId in prev)) return prev;
      const next = { ...prev };
      delete next[sessionId];
      return next;
    });
  };

  const nudgeCard = (sessionId: string, dx: number, dy: number) => {
    const cur = getPosition(sessionId);
    zCounterRef.current += 1;
    setZOrder((prev) => ({ ...prev, [sessionId]: zCounterRef.current }));
    setSavedPos((prev) => ({
      ...prev,
      [sessionId]: {
        x: clampWorldX(cur.x + dx),
        y: clampWorldY(cur.y + dy),
      },
    }));
  };

  // Pan empty felt background
  const beginPan = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest("[data-card-stack]")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setAnimateTransform(false);
    setIsPanning(true);
    panStateRef.current = {
      pointerId: e.pointerId,
      startClientX: e.clientX,
      startClientY: e.clientY,
      originPanX: panRef.current.x,
      originPanY: panRef.current.y,
    };
  };

  const movePan = (e: React.PointerEvent<HTMLDivElement>) => {
    const st = panStateRef.current;
    if (!st || st.pointerId !== e.pointerId) return;
    const nextPan = {
      x: Math.round(st.originPanX + (e.clientX - st.startClientX)),
      y: Math.round(st.originPanY + (e.clientY - st.startClientY)),
    };
    panRef.current = nextPan;
    setPan(nextPan);
  };

  const endPan = (e: React.PointerEvent<HTMLDivElement>) => {
    const st = panStateRef.current;
    if (!st || st.pointerId !== e.pointerId) return;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // Ignore if capture already released.
    }
    panStateRef.current = null;
    setIsPanning(false);
  };

  // 1:1 Zoom-aware card stack dragging
  const beginDrag = (e: React.PointerEvent, id: string) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const cur = getPosition(id);
    zCounterRef.current += 1;
    setZOrder((prev) => ({ ...prev, [id]: zCounterRef.current }));
    setDraggingId(id);
    dragStateRef.current = {
      id,
      startClientX: e.clientX,
      startClientY: e.clientY,
      originX: cur.x,
      originY: cur.y,
      moved: false,
    };
  };

  const moveDrag = (e: React.PointerEvent) => {
    const st = dragStateRef.current;
    if (!st) return;
    e.stopPropagation();
    const rawDx = e.clientX - st.startClientX;
    const rawDy = e.clientY - st.startClientY;
    if (!st.moved && Math.hypot(rawDx, rawDy) > 5) {
      st.moved = true;
    }
    if (!st.moved) return;
    const currentZoom = zoomRef.current || 1;
    const worldDx = rawDx / currentZoom;
    const worldDy = rawDy / currentZoom;
    setSavedPos((prev) => ({
      ...prev,
      [st.id]: {
        x: clampWorldX(Math.round(st.originX + worldDx)),
        y: clampWorldY(Math.round(st.originY + worldDy)),
      },
    }));
  };

  const endDrag = (e: React.PointerEvent, fallbackSelectId: string) => {
    const st = dragStateRef.current;
    if (!st) return;
    e.stopPropagation();
    try {
      (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
    } catch {
      // Ignore if capture already released.
    }
    const wasDrag = st.moved;
    dragStateRef.current = null;
    setDraggingId(null);
    if (!wasDrag) {
      onSelect(fallbackSelectId);
    }
  };

  const handleDragHandleKeyDown = (e: React.KeyboardEvent, sessionId: string) => {
    const step = e.shiftKey ? 64 : 24;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      nudgeCard(sessionId, -step, 0);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      nudgeCard(sessionId, step, 0);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      nudgeCard(sessionId, 0, -step);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      nudgeCard(sessionId, 0, step);
    } else if (e.key === "r" || e.key === "R" || e.key === "Home") {
      e.preventDefault();
      resetCardPosition(sessionId);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelect(sessionId);
    }
  };

  const handleViewportKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement | null;
    if (
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable)
    ) {
      return;
    }
    if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      zoomByStep(ZOOM_STEP);
    } else if (e.key === "-" || e.key === "_") {
      e.preventDefault();
      zoomByStep(-ZOOM_STEP);
    } else if (e.key === "0") {
      e.preventDefault();
      resetViewport();
    }
  };

  const handleSubagentClick = (childId: string) => {
    setExpandedChildren((prev) => ({ ...prev, [childId]: !prev[childId] }));
    onSelect(childId);
  };

  const renderCardStack = (session: ObservedSessionSummary) => {
    const kind = resolveAgentVisualKind({
      source: session.source,
      isSubagent: session.is_subagent,
      agentType: session.agent_type,
      role: session.role,
    });
    const kindLabel = getAgentKindLabel(kind, locale);
    const headerCls = HEADER_BAND_STYLES[kind];
    const phase = resolveActivityPhase(session);
    const workHeadline = getWorkHeadline(session, locale);
    const missionChip = getMissionChip(session);
    const activeFiles = session.active_files ?? [];
    const visibleFiles = activeFiles.slice(0, 3);
    const extraFilesCount = Math.max(0, activeFiles.length - visibleFiles.length);
    const descendants = collectSubtreeDescendants(session);

    const isSelected = session.session_id === selectedId;
    const isSelfActive = session.status === "active";
    const isStackActive = hasActiveInSubtree(session);
    const isDragging = draggingId === session.session_id;
    const isCustomPositioned = Boolean(savedPos[session.session_id]);
    const pos = getPosition(session.session_id);
    const zIndex = isDragging ? 80 : (zOrder[session.session_id] ?? (isSelected ? 30 : 2));
    const progressPct =
      session.steps_total > 0
        ? Math.round((session.steps_done / session.steps_total) * 100)
        : null;

    const footerSecondaryLabel =
      session.model ||
      (session.workspace && session.workspace !== missionChip ? session.workspace : "");

    return (
      <div
        key={session.session_id}
        data-card-stack={session.session_id}
        ref={(el) => {
          stackElRefs.current[session.session_id] = el;
        }}
        style={{
          width: `${cardWidth}px`,
          transform: `translate3d(${pos.x}px, ${pos.y}px, 0)`,
          zIndex,
        }}
        className={`absolute left-0 top-0 select-none motion-reduce:transition-none ${
          isDragging ? "transition-none" : "transition-transform duration-200 ease-out"
        }`}
      >
        {/* Layer 0: Signature Stacklands Floating Crafting Progress Bar */}
        {(isStackActive || progressPct !== null) && (
          <div className="mb-2 flex justify-center px-1">
            <div
              role="progressbar"
              aria-label={t("board.progressAria", { label: kindLabel })}
              aria-valuenow={progressPct ?? (isStackActive ? 65 : 100)}
              aria-valuemin={0}
              aria-valuemax={100}
              className="flex w-full max-w-[244px] items-center gap-2 rounded-full border-2 border-[#162320] bg-[#F6F1E3] px-2.5 py-1 shadow-[0_3px_0_#0B1513]"
            >
              <span
                aria-hidden="true"
                className={`h-2 w-2 shrink-0 rounded-full ${
                  isStackActive
                    ? "animate-pulse bg-emerald-600 motion-reduce:animate-none"
                    : "bg-[#475569]"
                }`}
              />
              <div className="h-2 flex-1 overflow-hidden rounded-full bg-[#DFD5BD]">
                <div
                  className={`h-full rounded-full transition-all duration-500 motion-reduce:transition-none ${
                    isStackActive
                      ? "bg-gradient-to-r from-emerald-600 to-teal-500"
                      : "bg-[#475569]"
                  }`}
                  style={{
                    width:
                      progressPct !== null
                        ? `${Math.max(8, progressPct)}%`
                        : isStackActive
                          ? "65%"
                          : "100%",
                  }}
                />
              </div>
              <span className="shrink-0 font-mono text-[10px] font-bold tabular-nums text-[#14201E]">
                {progressPct !== null
                  ? `${session.steps_done}/${session.steps_total}`
                  : isStackActive
                    ? t("board.running")
                    : t("board.done")}
              </span>
            </div>
          </div>
        )}

        {/* Unified Physical Stack Wrapper */}
        <div
          className={`flex flex-col transition-transform duration-150 motion-reduce:transition-none ${
            isDragging
              ? "scale-[1.02] rotate-[1deg] motion-reduce:scale-100 motion-reduce:rotate-0"
              : ""
          }`}
        >
          {/* Card 0: Creator / Parent Playing Card */}
          <div
            style={{ zIndex: 1 }}
            className={`relative overflow-hidden rounded-[20px] border-[2.5px] bg-[#F5EFE0] text-[#14201E] ${
              isDragging
                ? "border-[#FEF3C7] shadow-[0_14px_0_#0B1513,0_24px_38px_rgba(0,0,0,0.62)]"
                : isSelected
                  ? "border-[#38BDF8] shadow-[0_6px_0_#0B1513,0_0_0_3px_rgba(56,189,248,0.45),0_14px_24px_rgba(0,0,0,0.48)]"
                  : "border-[#22302D] shadow-[0_6px_0_#0B1513,0_12px_20px_rgba(0,0,0,0.40)]"
            }`}
          >
            {/* Layer 1: Colored Drag-Handle Header Band (Pointer Drag + Keyboard Nudge) */}
            <div className={`flex items-center justify-between gap-1.5 px-3 py-2 ${headerCls}`}>
              <div
                tabIndex={0}
                role="button"
                aria-label={t("board.dragHandleAria", { label: kindLabel })}
                onPointerDown={(e) => beginDrag(e, session.session_id)}
                onPointerMove={moveDrag}
                onPointerUp={(e) => endDrag(e, session.session_id)}
                onPointerCancel={(e) => endDrag(e, session.session_id)}
                onKeyDown={(e) => handleDragHandleKeyDown(e, session.session_id)}
                className="flex min-w-0 flex-1 cursor-grab items-center justify-between gap-2 rounded-md py-0.5 active:cursor-grabbing focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-1 focus-visible:ring-offset-black/40"
                title={t("board.dragHandleTitle")}
              >
                <div className="flex min-w-0 items-center gap-1.5">
                  <GripHorizontal
                    className="h-3.5 w-3.5 shrink-0 opacity-80"
                    aria-hidden="true"
                  />
                  <span className="truncate text-xs font-extrabold tracking-wide">
                    {kindLabel}
                  </span>
                  {isSelfActive && (
                    <span className="shrink-0 rounded-full bg-[#86EFAC] px-1.5 py-0.5 text-[9.5px] font-black uppercase leading-none text-[#052E16]">
                      LIVE
                    </span>
                  )}
                </div>

                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-black/30 px-2 py-0.5 font-mono text-[10px] font-bold tabular-nums text-white">
                  <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                  {formatRelTime(session.seconds_since_activity, locale, true)}
                </span>
              </div>

              {isCustomPositioned && (
                <button
                  type="button"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={() => resetCardPosition(session.session_id)}
                  aria-label={t("board.resetCardAria", { label: kindLabel })}
                  title={t("board.resetCardTitle")}
                  className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-black/35 px-1.5 py-0.5 text-[10px] font-bold text-white transition hover:bg-black/55 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
                >
                  <RotateCcw className="h-2.5 w-2.5" aria-hidden="true" />
                  <span>{t("board.reset")}</span>
                </button>
              )}
            </div>

            {/* Layers 2-5: Work-Centric Card Face Button */}
            <button
              type="button"
              onClick={() => onSelect(session.session_id)}
              aria-pressed={isSelected}
              className="block w-full space-y-2 p-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
            >
              {/* Layer 2a: Identity + Activity Phase Pill + Mission/Workspace Chip */}
              <div className="flex min-w-0 items-center gap-2">
                <AgentIcon
                  source={session.source}
                  isSubagent={session.is_subagent}
                  agentType={session.agent_type}
                  role={session.role}
                  status={session.status}
                  size="md"
                  surface="card"
                  decorative
                />
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                  <ActivityPhaseBadge phase={phase} surface="card" size="sm" />
                  {missionChip && (
                    <span
                      title={missionChip}
                      className="inline-flex min-w-0 max-w-full items-center gap-1 truncate text-[11px] font-semibold text-[#3D4E4B]"
                    >
                      <FolderGit2 className="h-3 w-3 shrink-0 text-[#3D4E4B]" aria-hidden="true" />
                      <span className="truncate">{missionChip}</span>
                    </span>
                  )}
                </div>
              </div>

              {/* Layer 2b: Primary Current Task Headline Well */}
              <div className="rounded-xl border border-[#D6CCB4] bg-[#FDFBF4] px-2.5 py-2">
                <span className="block line-clamp-2 break-words text-[13.5px] font-extrabold leading-snug text-[#14201E]">
                  {workHeadline}
                </span>
              </div>

              {/* Layer 3: Active Files / Targets Chips (up to 3 + +N) */}
              {visibleFiles.length > 0 && (
                <div className="flex flex-wrap items-center gap-1">
                  {visibleFiles.map((fileTarget) => (
                    <span
                      key={fileTarget}
                      title={fileTarget}
                      className="inline-flex min-w-0 max-w-[132px] items-center gap-1 whitespace-nowrap rounded-md border border-[#C8BA9B] bg-[#E5DAC2] px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-[#1E3330]"
                    >
                      <FileCode2 className="h-2.5 w-2.5 shrink-0 text-[#3D4E4B]" aria-hidden="true" />
                      <span className="truncate">{fileTarget}</span>
                    </span>
                  ))}
                  {extraFilesCount > 0 && (
                    <span className="shrink-0 whitespace-nowrap rounded-md border border-[#C8BA9B] bg-[#EAE0C9] px-1.5 py-0.5 font-mono text-[10.5px] font-bold tabular-nums text-[#1E3330]">
                      +{extraFilesCount}
                    </span>
                  )}
                </div>
              )}

              {/* Layer 4: Concise Current Thought Note */}
              {session.current_thought && (
                <div className="rounded-xl border border-[#C4B5FD] bg-[#ECE8FC] px-2.5 py-1.5 text-[11.5px] text-[#2E1065]">
                  <div className="flex items-center gap-1 text-[10px] font-bold text-[#4338CA]">
                    <Brain className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>{t("board.thoughtLabel")}</span>
                  </div>
                  <p className="mt-0.5 line-clamp-2 break-words leading-relaxed">
                    {session.current_thought}
                  </p>
                </div>
              )}

              {/* Layer 5: Compact Telemetry Footer */}
              <div className="flex flex-wrap items-center justify-between gap-1.5 pt-0.5">
                <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                  <span
                    title={t("board.toolCallsTitle")}
                    className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#C8BA9B] bg-[#E5DAC2] px-2 py-0.5 font-mono text-[10.5px] font-bold tabular-nums text-[#1E3330]"
                  >
                    <Wrench className="h-2.5 w-2.5 text-[#3D4E4B]" aria-hidden="true" />
                    {session.tool_call_count}
                  </span>
                  {footerSecondaryLabel && (
                    <span
                      title={footerSecondaryLabel}
                      className="inline-flex max-w-[136px] items-center truncate rounded-full border border-[#C8BA9B] bg-[#EAE0C9] px-2 py-0.5 font-mono text-[10.5px] font-semibold text-[#3D4E4B]"
                    >
                      <span className="truncate">{footerSecondaryLabel}</span>
                    </span>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  {descendants.length > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-[#F0ABFC] bg-[#FAE8FF] px-2 py-0.5 font-mono text-[10.5px] font-extrabold tabular-nums text-[#86198F]">
                      <Layers className="h-2.5 w-2.5" aria-hidden="true" />
                      {t("board.stackCount", { count: descendants.length })}
                    </span>
                  )}
                  {session.error_count > 0 && (
                    <span className="rounded-full border border-[#FDA4AF] bg-[#FFE4E6] px-2 py-0.5 font-mono text-[10.5px] font-extrabold tabular-nums text-[#9F1239]">
                      {t("board.errorCount", { count: session.error_count })}
                    </span>
                  )}
                </div>
              </div>
            </button>
          </div>

          {/* Cards 1..N: Same-Width Physical Subagent Cards Cascading Directly Underneath Creator */}
          {descendants.map(({ session: child, depth }, idx) => {
            const childKind = resolveAgentVisualKind({
              source: child.source,
              isSubagent: true,
              agentType: child.agent_type,
              role: child.role,
            });
            const childKindLabel = getAgentKindLabel(childKind, locale);
            const childHeader = HEADER_BAND_STYLES[childKind];
            const childPhase = resolveActivityPhase(child);
            const childHeadline = getWorkHeadline(child, locale);
            const childFiles = (child.active_files ?? []).slice(0, 2);
            const childExtraFiles = Math.max(0, (child.active_files?.length ?? 0) - childFiles.length);
            const childSelected = child.session_id === selectedId;
            const childActive = child.status === "active";
            const isExpanded =
              expandAllStacks || Boolean(expandedChildren[child.session_id]);

            return (
              <div
                key={child.session_id}
                style={{ zIndex: idx + 2 }}
                className={`relative -mt-3 overflow-hidden rounded-[20px] border-[2.5px] bg-[#F5EFE0] text-[#14201E] transition hover:translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${
                  childSelected
                    ? "border-[#38BDF8] shadow-[0_6px_0_#0B1513,0_0_0_3px_rgba(56,189,248,0.45)]"
                    : "border-[#22302D] shadow-[0_6px_0_#0B1513,0_8px_16px_rgba(0,0,0,0.38)]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => handleSubagentClick(child.session_id)}
                  aria-expanded={isExpanded}
                  className="block w-full text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
                >
                  {/* Stacked Subagent Colored Top Header Band */}
                  <div className={`flex items-center justify-between gap-2 px-3 py-1.5 ${childHeader}`}>
                    <div className="flex min-w-0 items-center gap-1.5">
                      <AgentIcon
                        source={child.source}
                        isSubagent
                        agentType={child.agent_type}
                        role={child.role}
                        status={child.status}
                        size="xs"
                        surface="dark"
                        decorative
                      />
                      <span className="truncate text-[11px] font-extrabold">
                        {depth > 1 ? `↳ ` : ""}
                        {child.role || child.agent_type || child.title}
                      </span>
                    </div>
                    <span
                      className={`shrink-0 rounded-full px-1.5 py-0.5 font-mono text-[9.5px] font-black uppercase tabular-nums leading-none ${
                        childActive
                          ? "bg-[#86EFAC] text-[#052E16]"
                          : "bg-black/30 text-white"
                      }`}
                    >
                      {childActive
                        ? "LIVE"
                        : formatRelTime(child.seconds_since_activity, locale, true)}
                    </span>
                  </div>

                  {/* Compact Peek vs Full Playing Card Face */}
                  {isExpanded ? (
                    <div className="space-y-2 p-3">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <ActivityPhaseBadge phase={childPhase} surface="card" size="xs" />
                          <span className="truncate text-[11px] font-semibold text-[#3D4E4B]">
                            {childKindLabel}
                          </span>
                        </div>
                        <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#C8BA9B] bg-[#E5DAC2] px-2 py-0.5 font-mono text-[10px] font-bold tabular-nums text-[#1E3330]">
                          <Wrench className="h-2.5 w-2.5 text-[#3D4E4B]" aria-hidden="true" />
                          {child.tool_call_count}
                        </span>
                      </div>

                      <div className="rounded-xl border border-[#D6CCB4] bg-[#FDFBF4] px-2.5 py-1.5">
                        <p className="line-clamp-2 break-words text-[12.5px] font-extrabold leading-snug text-[#14201E]">
                          {childHeadline}
                        </p>
                      </div>

                      {childFiles.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1">
                          {childFiles.map((f) => (
                            <span
                              key={f}
                              title={f}
                              className="inline-flex min-w-0 max-w-[126px] items-center gap-1 whitespace-nowrap rounded-md border border-[#C8BA9B] bg-[#E5DAC2] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#1E3330]"
                            >
                              <FileCode2
                                className="h-2.5 w-2.5 shrink-0 text-[#3D4E4B]"
                                aria-hidden="true"
                              />
                              <span className="truncate">{f}</span>
                            </span>
                          ))}
                          {childExtraFiles > 0 && (
                            <span className="shrink-0 rounded-md border border-[#C8BA9B] bg-[#EAE0C9] px-1.5 py-0.5 font-mono text-[10px] font-bold tabular-nums text-[#1E3330]">
                              +{childExtraFiles}
                            </span>
                          )}
                        </div>
                      )}

                      {child.current_thought && (
                        <div className="rounded-xl border border-[#C4B5FD] bg-[#ECE8FC] px-2.5 py-1.5 text-[11px] text-[#2E1065]">
                          <div className="flex items-center gap-1 text-[10px] font-bold text-[#4338CA]">
                            <Brain className="h-3 w-3 shrink-0" aria-hidden="true" />
                            <span>{t("board.thoughtLabel")}</span>
                          </div>
                          <p className="mt-0.5 line-clamp-2 break-words leading-relaxed">
                            {child.current_thought}
                          </p>
                        </div>
                      )}

                      <div className="flex items-center justify-between text-[10.5px] font-bold text-[#3D4E4B]">
                        <span className="truncate font-mono">
                          {child.model || child.agent_type || "subagent"}
                        </span>
                        <span className="shrink-0">{t("board.collapse")}</span>
                      </div>
                    </div>
                  ) : childActive ? (
                    /* Active stacked subagent: always surface 2-3 readable lines without clicking */
                    <div className="space-y-1.5 px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <ActivityPhaseBadge phase={childPhase} surface="card" size="xs" />
                        <span className="shrink-0 font-mono text-[10px] font-bold text-[#3D4E4B]">
                          {t("board.expandDetails")}
                        </span>
                      </div>
                      <div className="rounded-lg border border-[#D6CCB4] bg-[#FDFBF4] px-2 py-1">
                        <span className="block line-clamp-2 break-words text-[12px] font-extrabold leading-snug text-[#14201E]">
                          {childHeadline}
                        </span>
                      </div>
                      {childFiles.length > 0 ? (
                        <div className="flex flex-wrap items-center gap-1">
                          {childFiles.map((f) => (
                            <span
                              key={f}
                              title={f}
                              className="inline-flex min-w-0 max-w-[122px] items-center gap-1 whitespace-nowrap rounded-md border border-[#C8BA9B] bg-[#E5DAC2] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#1E3330]"
                            >
                              <FileCode2
                                className="h-2.5 w-2.5 shrink-0 text-[#3D4E4B]"
                                aria-hidden="true"
                              />
                              <span className="truncate">{f}</span>
                            </span>
                          ))}
                          {childExtraFiles > 0 && (
                            <span className="shrink-0 rounded-md border border-[#C8BA9B] bg-[#EAE0C9] px-1.5 py-0.5 font-mono text-[10px] font-bold tabular-nums text-[#1E3330]">
                              +{childExtraFiles}
                            </span>
                          )}
                        </div>
                      ) : child.current_thought ? (
                        <div className="flex min-w-0 items-center gap-1 rounded-lg border border-[#C4B5FD] bg-[#ECE8FC] px-2 py-1 text-[10.5px] text-[#2E1065]">
                          <Brain className="h-3 w-3 shrink-0 text-[#4338CA]" aria-hidden="true" />
                          <span className="line-clamp-1 min-w-0 flex-1 break-words">
                            {child.current_thought}
                          </span>
                        </div>
                      ) : null}
                    </div>
                  ) : (
                    /* Idle stacked subagent: compact 1-line peek + expand cue */
                    <div className="flex items-center justify-between gap-2 px-3 py-2 text-[11px]">
                      <div className="flex min-w-0 flex-1 items-center gap-1.5">
                        <ActivityPhaseBadge phase={childPhase} surface="card" size="xs" />
                        <span className="block line-clamp-1 min-w-0 flex-1 font-bold text-[#14201E]">
                          {childHeadline}
                        </span>
                      </div>
                      <span className="shrink-0 font-mono text-[10px] font-bold text-[#3D4E4B]">
                        {t("board.expand")}
                      </span>
                    </div>
                  )}
                </button>
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const zoomPct = Math.round(zoom * 100);
  const feltGridSpacing = Math.max(8, Math.round(22 * zoom * 10) / 10);

  return (
    <section
      aria-label={t("board.ariaLabel")}
      className="relative overflow-hidden rounded-3xl border-2 border-[#2A4741] bg-[#132320] shadow-[inset_0_0_80px_rgba(0,0,0,0.45)]"
    >
      <div ref={canvasRef} className="relative">
        {/* Top Stacklands Felt Tabletop Toolbar */}
        <div className="relative z-20 flex flex-wrap items-center justify-between gap-3 border-b border-[#213A35] bg-[#10201D]/85 px-4 py-3 backdrop-blur-sm sm:px-5">
          <div className="inline-flex flex-wrap items-center gap-2 rounded-2xl border-2 border-[#22302D] bg-[#F5EFE0] px-3.5 py-1.5 text-xs font-bold text-[#14201E] shadow-[0_3px_0_#0B1513]">
            <Sparkles className="h-4 w-4 text-amber-700" aria-hidden="true" />
            <span className="tabular-nums">
              {loading
                ? t("board.pillLoading")
                : activeOnly
                  ? t("board.pillActiveOnly", { active: activeRoots.length })
                  : t("board.pillAll", { active: activeRoots.length, total: tableRoots.length })}
            </span>
            <span className="hidden text-[11px] font-semibold text-[#3D4E4B] md:inline">
              {t("board.hint")}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Stacklands Parchment Zoom Controls (- | 100% | + | Fit) */}
            {hasCards && (
              <div
                role="group"
                aria-label={t("board.zoomGroupAria")}
                className="inline-flex items-center overflow-hidden rounded-xl border-2 border-[#22302D] bg-[#F5EFE0] text-xs font-extrabold text-[#14201E] shadow-[0_3px_0_#0B1513]"
              >
                <button
                  type="button"
                  disabled={zoom <= MIN_ZOOM}
                  onClick={() => zoomByStep(-ZOOM_STEP)}
                  aria-label={t("board.zoomOutAria")}
                  title={t("board.zoomOutTitle")}
                  className="inline-flex items-center justify-center px-2.5 py-1.5 text-[#14201E] transition hover:bg-white active:bg-[#EAE0C9] disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
                >
                  <Minus className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  onClick={resetViewport}
                  aria-label={t("board.zoomResetAria", { pct: zoomPct })}
                  title={t("board.zoomResetTitle")}
                  className="min-w-[52px] border-x border-[#C8BA9B] bg-[#FDFBF4] px-2 py-1.5 text-center font-mono text-[11px] font-extrabold tabular-nums text-[#14201E] transition hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
                >
                  {zoomPct}%
                </button>
                <button
                  type="button"
                  disabled={zoom >= MAX_ZOOM}
                  onClick={() => zoomByStep(ZOOM_STEP)}
                  aria-label={t("board.zoomInAria")}
                  title={t("board.zoomInTitle")}
                  className="inline-flex items-center justify-center px-2.5 py-1.5 text-[#14201E] transition hover:bg-white active:bg-[#EAE0C9] disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  onClick={fitToView}
                  aria-label={t("board.fitAria")}
                  title={t("board.fitTitle")}
                  className="inline-flex items-center gap-1 border-l border-[#C8BA9B] bg-[#EAE0C9] px-2.5 py-1.5 text-[11px] font-extrabold text-[#14201E] transition hover:bg-[#F5EFE0] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0E7490]"
                >
                  <Maximize2 className="h-3 w-3 text-[#0E7490]" aria-hidden="true" />
                  <span>{t("board.fit")}</span>
                </button>
              </div>
            )}

            {totalSubagentsOnTable > 0 && (
              <button
                type="button"
                aria-pressed={expandAllStacks}
                onClick={() => setExpandAllStacks((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-xl border-2 border-[#22302D] bg-[#EAE0C9] px-3 py-1.5 text-xs font-extrabold text-[#14201E] shadow-[0_3px_0_#0B1513] transition hover:bg-[#F5EFE0] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#132320]"
              >
                <Layers className="h-3.5 w-3.5 text-[#86198F]" aria-hidden="true" />
                <span>{expandAllStacks ? t("board.compactStacks") : t("board.expandAll")}</span>
              </button>
            )}

            {(hasCustomLayout || isViewportTransformed) && (
              <button
                type="button"
                onClick={tidyTable}
                className="inline-flex items-center gap-1.5 rounded-xl border-2 border-[#22302D] bg-[#F5EFE0] px-3 py-1.5 text-xs font-extrabold text-[#14201E] shadow-[0_3px_0_#0B1513] transition hover:bg-white active:translate-y-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#132320]"
              >
                <LayoutGrid className="h-3.5 w-3.5 text-[#0E7490]" aria-hidden="true" />
                <span>{t("board.tidyTable")}</span>
              </button>
            )}
          </div>
        </div>

        {/* Cold Loading / Empty State vs Zoomable & Pannable Clipped Tabletop Viewport */}
        {!hasCards ? (
          <div className="relative px-4 py-12 sm:px-6 sm:py-16">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 opacity-25"
              style={{
                backgroundImage:
                  "radial-gradient(rgba(167, 243, 208, 0.28) 1px, transparent 1px)",
                backgroundSize: "22px 22px",
              }}
            />
            <div className="relative mx-auto max-w-md rounded-3xl border-2 border-dashed border-[#2A4741] bg-[#10201D]/90 p-8 text-center">
              {loading ? (
                <>
                  <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[#2A4741] bg-[#132320] text-[#86EFAC]">
                    <Loader2
                      className="h-6 w-6 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  </div>
                  <h3 className="text-sm font-bold text-[#ECFDF5]">{t("live.loadingHeading")}</h3>
                  <p className="mt-2 text-xs leading-relaxed text-[#B2CEC5]">
                    {t("board.loadingSub")}
                  </p>
                </>
              ) : activeOnly && !hasActiveFilters ? (
                <>
                  <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[#2A4741] bg-[#132320] text-[#86EFAC]">
                    <Layers className="h-6 w-6" aria-hidden="true" />
                  </div>
                  <h3 className="text-sm font-bold text-[#ECFDF5]">
                    {t("board.emptyIdleHeading")}
                  </h3>
                  <p className="mt-2 text-xs leading-relaxed text-[#B2CEC5]">
                    {t("board.emptyIdleSub")}
                    {totalSessionCount > 0 ? (
                      <span className="tabular-nums">
                        {" "}
                        {t("live.observedRecent", { count: totalSessionCount })}
                      </span>
                    ) : null}
                  </p>
                  <div className="mt-5 flex justify-center">
                    <button
                      type="button"
                      onClick={onShowAllSessions}
                      className="inline-flex items-center gap-1.5 rounded-xl border-2 border-[#22302D] bg-[#F5EFE0] px-4 py-2 text-xs font-extrabold text-[#14201E] shadow-[0_4px_0_#0B1513] transition hover:bg-white active:translate-y-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#10201D]"
                    >
                      <Layers className="h-3.5 w-3.5 text-[#0E7490]" aria-hidden="true" />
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
                  <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[#2A4741] bg-[#132320] text-[#86EFAC]">
                    <Layers className="h-6 w-6" aria-hidden="true" />
                  </div>
                  <h3 className="text-sm font-bold text-[#ECFDF5]">
                    {t("live.emptyFilteredHeading")}
                  </h3>
                  <p className="mt-2 text-xs leading-relaxed text-[#B2CEC5]">
                    {t("board.emptyFilteredSub")}
                  </p>
                  <div className="mt-5 flex flex-wrap justify-center gap-2">
                    <button
                      type="button"
                      onClick={onResetFilters}
                      className="inline-flex items-center gap-1.5 rounded-xl border-2 border-[#22302D] bg-[#F5EFE0] px-4 py-2 text-xs font-extrabold text-[#14201E] shadow-[0_4px_0_#0B1513] transition hover:bg-white active:translate-y-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#10201D]"
                    >
                      <RotateCcw className="h-3.5 w-3.5 text-[#0E7490]" aria-hidden="true" />
                      <span>{t("live.resetFiltersBtn")}</span>
                    </button>
                    {activeOnly && totalSessionCount > 0 && (
                      <button
                        type="button"
                        onClick={onShowAllSessions}
                        className="inline-flex items-center gap-1.5 rounded-xl border-2 border-[#2A4741] bg-[#16302B] px-4 py-2 text-xs font-bold text-[#ECFDF5] transition hover:bg-[#1E3F39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#10201D]"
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
          </div>
        ) : (
          <div
            ref={viewportRef}
            tabIndex={0}
            aria-label={t("board.viewportAria")}
            onPointerDown={beginPan}
            onPointerMove={movePan}
            onPointerUp={endPan}
            onPointerCancel={endPan}
            onKeyDown={handleViewportKeyDown}
            style={{ height: "clamp(460px, 66vh, 760px)" }}
            className={`relative w-full select-none overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-cyan-400 ${
              isPanning ? "cursor-grabbing" : "cursor-grab"
            }`}
          >
            {/* Pan + Zoom Synchronized Tactile Craft Felt Dot Grid */}
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 opacity-25"
              style={{
                backgroundImage:
                  "radial-gradient(rgba(167, 243, 208, 0.30) 1px, transparent 1px)",
                backgroundSize: `${feltGridSpacing}px ${feltGridSpacing}px`,
                backgroundPosition: `${pan.x}px ${pan.y}px`,
              }}
            />

            {/* Transformed World Layer */}
            <div
              data-tabletop-world="true"
              style={{
                transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
                transformOrigin: "0 0",
              }}
              className={`absolute left-0 top-0 h-0 w-0 will-change-transform motion-reduce:transition-none ${
                animateTransform && !isPanning && draggingId === null
                  ? "transition-transform duration-150 ease-out"
                  : "transition-none"
              }`}
            >
              {tableRoots.map((root) => renderCardStack(root))}
            </div>
          </div>
        )}

        {/* Bottom Stacked History Deck */}
        {deckRoots.length > 0 && (
          <div className="relative z-20 border-t border-[#213A35] bg-[#10201D]/85 px-4 py-4 sm:px-5">
            <button
              type="button"
              aria-expanded={showDeck}
              onClick={() => setShowDeck((v) => !v)}
              className="inline-flex items-center gap-3 rounded-2xl border-2 border-[#22302D] bg-[#EAE0C9] px-4 py-2 text-left text-xs font-extrabold text-[#14201E] shadow-[0_4px_0_#C9BC9F,0_8px_0_#0C1614] transition hover:-translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#132320]"
            >
              <Layers className="h-4 w-4 text-amber-800" aria-hidden="true" />
              <span className="tabular-nums">
                {t("board.historyDeck", { count: deckRoots.length })}
              </span>
              {showDeck ? (
                <ChevronDown className="h-4 w-4 text-[#3D4E4B]" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-4 w-4 text-[#3D4E4B]" aria-hidden="true" />
              )}
            </button>

            {showDeck && (
              <div className="mt-4 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                {deckRoots.map((card) => {
                  const isSelected = card.session_id === selectedId;
                  const kind = resolveAgentVisualKind({
                    source: card.source,
                    isSubagent: card.is_subagent,
                    agentType: card.agent_type,
                    role: card.role,
                  });
                  const headerBg = HEADER_BAND_STYLES[kind].split(" ")[0];
                  const cardPhase = resolveActivityPhase(card);
                  const cardHeadline = getWorkHeadline(card, locale);
                  const cardMission = getMissionChip(card);
                  const subCount = collectSubtreeDescendants(card).length;

                  return (
                    <button
                      key={card.session_id}
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => onSelect(card.session_id)}
                      className={`flex min-w-0 items-center gap-2.5 overflow-hidden rounded-2xl border-2 bg-[#F5EFE0] p-2.5 text-left transition hover:-translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#132320] ${
                        isSelected
                          ? "border-[#38BDF8] shadow-[0_4px_0_#0B1513,0_0_0_2px_rgba(56,189,248,0.45)]"
                          : "border-[#22302D] shadow-[0_4px_0_#0B1513]"
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className={`h-9 w-1.5 shrink-0 rounded-full ${headerBg}`}
                      />
                      <AgentIcon
                        source={card.source}
                        isSubagent={card.is_subagent}
                        agentType={card.agent_type}
                        role={card.role}
                        status={card.status}
                        size="sm"
                        surface="card"
                        decorative
                      />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-xs font-extrabold text-[#14201E]">
                          {cardHeadline}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10.5px] font-semibold text-[#3D4E4B]">
                          <ActivityPhaseBadge phase={cardPhase} surface="card" size="xs" />
                          <span className="tabular-nums">
                            {formatRelTime(card.seconds_since_activity, locale)}
                          </span>
                          {subCount > 0 && (
                            <span className="font-mono font-bold text-[#86198F] tabular-nums">
                              {t("board.stackCount", { count: subCount })}
                            </span>
                          )}
                          {cardMission && (
                            <span className="truncate font-mono">{cardMission}</span>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
