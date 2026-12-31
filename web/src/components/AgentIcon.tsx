import { useEffect, useState } from "react";
import { type I18nKey, type Locale, translate, useI18n } from "../i18n";
import type { ObservedSessionStatus } from "../types";

export type AgentVisualKind =
  | "antigravity"
  | "codex"
  | "browser"
  | "research"
  | "review"
  | "coder"
  | "image"
  | "deep_agent"
  | "subagent";

export interface AgentIconInput {
  source?: string;
  isSubagent?: boolean;
  agentType?: string;
  role?: string;
  executionMode?: string;
}

export function resolveAgentVisualKind(input: AgentIconInput): AgentVisualKind {
  const typeText = `${input.agentType ?? ""} ${input.role ?? ""}`.toLowerCase();

  if (input.executionMode === "deep_agent") return "deep_agent";

  if (input.isSubagent) {
    if (typeText.includes("browser") || typeText.includes("preview") || typeText.includes("web")) {
      return "browser";
    }
    if (
      typeText.includes("research") ||
      typeText.includes("explore") ||
      typeText.includes("mapper") ||
      typeText.includes("wiki")
    ) {
      return "research";
    }
    if (
      typeText.includes("review") ||
      typeText.includes("audit") ||
      typeText.includes("security") ||
      typeText.includes("ocr") ||
      typeText.includes("qa") ||
      typeText.includes("verify")
    ) {
      return "review";
    }
    if (typeText.includes("image") || typeText.includes("design") || typeText.includes("visual")) {
      return "image";
    }
    if (
      typeText.includes("self") ||
      typeText.includes("cod") ||
      typeText.includes("dev") ||
      typeText.includes("patch") ||
      typeText.includes("implement") ||
      typeText.includes("worker")
    ) {
      return "coder";
    }
    if (input.source === "codex") return "codex";
    return "subagent";
  }

  if (input.source === "codex") return "codex";
  return "antigravity";
}

export const AGENT_KIND_META: Record<
  AgentVisualKind,
  { label: string; labelKey: I18nKey; bg: string; border: string; text: string; ring: string }
> = {
  antigravity: {
    label: "Antigravity",
    labelKey: "agentKind.antigravity",
    bg: "bg-gradient-to-br from-cyan-500/25 via-teal-500/20 to-emerald-500/25",
    border: "border-cyan-400/50",
    text: "text-cyan-300",
    ring: "ring-cyan-400/40",
  },
  codex: {
    label: "Codex",
    labelKey: "agentKind.codex",
    bg: "bg-gradient-to-br from-amber-500/25 via-orange-500/20 to-yellow-500/20",
    border: "border-amber-400/55",
    text: "text-amber-300",
    ring: "ring-amber-400/40",
  },
  browser: {
    label: "Browser Agent",
    labelKey: "agentKind.browser",
    bg: "bg-gradient-to-br from-sky-500/25 to-blue-600/25",
    border: "border-sky-400/50",
    text: "text-sky-300",
    ring: "ring-sky-400/40",
  },
  research: {
    label: "Research Agent",
    labelKey: "agentKind.research",
    bg: "bg-gradient-to-br from-violet-500/25 to-indigo-500/25",
    border: "border-violet-400/50",
    text: "text-violet-300",
    ring: "ring-violet-400/40",
  },
  review: {
    label: "Review Agent",
    labelKey: "agentKind.review",
    bg: "bg-gradient-to-br from-emerald-500/25 to-teal-600/25",
    border: "border-emerald-400/50",
    text: "text-emerald-300",
    ring: "ring-emerald-400/40",
  },
  coder: {
    label: "Coder Agent",
    labelKey: "agentKind.coder",
    bg: "bg-gradient-to-br from-fuchsia-500/25 to-purple-600/25",
    border: "border-fuchsia-400/50",
    text: "text-fuchsia-300",
    ring: "ring-fuchsia-400/40",
  },
  image: {
    label: "Image Agent",
    labelKey: "agentKind.image",
    bg: "bg-gradient-to-br from-pink-500/25 to-rose-500/25",
    border: "border-pink-400/50",
    text: "text-pink-300",
    ring: "ring-pink-400/40",
  },
  deep_agent: {
    label: "Deep Agent Lead",
    labelKey: "agentKind.deep_agent",
    bg: "bg-gradient-to-br from-violet-500/30 to-fuchsia-600/25",
    border: "border-violet-400/60",
    text: "text-violet-200",
    ring: "ring-violet-400/45",
  },
  subagent: {
    label: "Subagent",
    labelKey: "agentKind.subagent",
    bg: "bg-gradient-to-br from-fuchsia-500/20 to-violet-500/25",
    border: "border-fuchsia-400/45",
    text: "text-fuchsia-300",
    ring: "ring-fuchsia-400/35",
  },
};

export function getAgentKindLabel(kind: AgentVisualKind, locale: Locale): string {
  const meta = AGENT_KIND_META[kind] ?? AGENT_KIND_META.antigravity;
  return translate(locale, meta.labelKey);
}

function renderGlyph(kind: AgentVisualKind, svgClass: string) {
  switch (kind) {
    case "antigravity":
      // Sleek geometric Antigravity prism-delta mark
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <path
            d="M12 2.75L20.25 19.25C18.2 17.6 15.4 16.5 12 16.5C8.6 16.5 5.8 17.6 3.75 19.25L12 2.75Z"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinejoin="round"
          />
          <circle cx="12" cy="11.2" r="2.2" fill="currentColor" />
        </svg>
      );
    case "codex":
      // Recognizable Codex hexagonal terminal-knot mark
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <path
            d="M12 2.8L19.6 7.2V16.8L12 21.2L4.4 16.8V7.2L12 2.8Z"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <path
            d="M9 10L11.2 12L9 14M12.6 14H15.4"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "browser":
      // Globe + webview frame
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <circle cx="12" cy="12" r="8.5" stroke="currentColor" strokeWidth="1.8" />
          <ellipse cx="12" cy="12" rx="3.8" ry="8.5" stroke="currentColor" strokeWidth="1.6" />
          <path d="M3.8 12H20.2" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      );
    case "research":
      // Radar / Magnifying lens
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <circle cx="10.8" cy="10.8" r="6.3" stroke="currentColor" strokeWidth="1.9" />
          <path d="M15.6 15.6L20.4 20.4" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
          <circle cx="10.8" cy="10.8" r="2" fill="currentColor" />
        </svg>
      );
    case "review":
      // Shield with checkmark
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <path
            d="M12 3L19 6V11.8C19 16.3 15.9 19.8 12 21C8.1 19.8 5 16.3 5 11.8V6L12 3Z"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <path
            d="M9 12.2L11.1 14.3L15.3 9.8"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "coder":
      // Code angle brackets
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <path
            d="M8.5 7.5L4 12L8.5 16.5M15.5 7.5L20 12L15.5 16.5M13.5 5.5L10.5 18.5"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "image":
      // Image sparkle frame
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.8" />
          <circle cx="9" cy="9.5" r="1.5" fill="currentColor" />
          <path
            d="M5.5 17L10 12.5L13.5 15.5L16.5 12.8L19 16.5"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "deep_agent":
      // 3-tier multi-agent hub
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <circle cx="12" cy="5.5" r="2.5" stroke="currentColor" strokeWidth="1.8" />
          <circle cx="6" cy="17.5" r="2.3" stroke="currentColor" strokeWidth="1.8" />
          <circle cx="18" cy="17.5" r="2.3" stroke="currentColor" strokeWidth="1.8" />
          <path
            d="M10.8 7.8L7.2 15.3M13.2 7.8L16.8 15.3M8.5 17.5H15.5"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
        </svg>
      );
    default:
      // Generic subagent spark node
      return (
        <svg viewBox="0 0 24 24" fill="none" className={svgClass} aria-hidden="true">
          <path
            d="M12 3.5L14.3 9.7L20.5 12L14.3 14.3L12 20.5L9.7 14.3L3.5 12L9.7 9.7L12 3.5Z"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}

interface Props extends AgentIconInput {
  status?: ObservedSessionStatus | string;
  size?: "xs" | "sm" | "md" | "lg" | "xl";
  surface?: "dark" | "card";
  /** Set true when rendered immediately adjacent to a visible brand/role label. */
  decorative?: boolean;
}

export function AgentIcon({
  source,
  isSubagent,
  agentType,
  role,
  executionMode,
  status,
  size = "md",
  surface = "dark",
  decorative = false,
}: Props) {
  const { locale } = useI18n();
  const kind = resolveAgentVisualKind({ source, isSubagent, agentType, role, executionMode });
  const meta = AGENT_KIND_META[kind];
  const localizedLabel = getAgentKindLabel(kind, locale);
  const hasRealBrandIcon = kind === "antigravity" || kind === "codex";
  const iconTheme = surface === "card" ? "light" : "dark";
  const brandIconUrl = hasRealBrandIcon
    ? `/api/observers/icons/${kind}?theme=${iconTheme}`
    : null;
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [brandIconUrl]);

  const boxSize =
    size === "xs"
      ? "h-5 w-5 rounded-md"
      : size === "sm"
        ? "h-7 w-7 rounded-lg"
        : size === "lg"
          ? "h-11 w-11 rounded-2xl"
          : size === "xl"
            ? "h-14 w-14 rounded-2xl"
            : "h-9 w-9 rounded-xl";

  const svgSize =
    size === "xs"
      ? "h-3 w-3"
      : size === "sm"
        ? "h-4 w-4"
        : size === "lg"
          ? "h-6 w-6"
          : size === "xl"
            ? "h-9 w-9"
            : "h-5 w-5";

  const imgSize =
    size === "xs"
      ? "h-3.5 w-3.5"
      : size === "sm"
        ? "h-[18px] w-[18px]"
        : size === "lg"
          ? "h-7 w-7"
          : size === "xl"
            ? "h-10 w-10"
            : "h-5 w-5";

  const cardSurfaceTone: Record<AgentVisualKind, string> = {
    antigravity: "bg-white/85 border-[#cbbda0] text-cyan-800 shadow-sm",
    codex: "bg-white/85 border-[#cbbda0] text-amber-800 shadow-sm",
    browser: "bg-sky-600/15 border-sky-700/35 text-sky-800",
    research: "bg-violet-600/15 border-violet-700/35 text-violet-800",
    review: "bg-emerald-700/15 border-emerald-700/35 text-emerald-800",
    coder: "bg-fuchsia-700/15 border-fuchsia-700/35 text-fuchsia-800",
    image: "bg-pink-600/15 border-pink-700/35 text-pink-800",
    deep_agent: "bg-violet-700/15 border-violet-700/40 text-violet-900",
    subagent: "bg-purple-700/15 border-purple-700/35 text-purple-800",
  };

  const isRunning = status === "active" || status === "running";
  const isError = status === "error" || status === "failed";
  const isWaiting = status === "waiting" || status === "waiting_hitl" || status === "proposed";

  const statusDotColor = isRunning
    ? "bg-emerald-400"
    : isError
      ? "bg-rose-500"
      : isWaiting
        ? "bg-amber-400"
        : null;

  const toneClasses =
    surface === "card"
      ? cardSurfaceTone[kind]
      : `${meta.bg} ${meta.border} ${meta.text}`;

  return (
    <div
      title={decorative ? undefined : localizedLabel}
      aria-hidden={decorative ? "true" : undefined}
      className={`relative flex shrink-0 items-center justify-center border ${boxSize} ${toneClasses} ${
        isRunning && surface === "dark" ? `ring-2 ${meta.ring}` : ""
      }`}
    >
      {brandIconUrl && !imgFailed ? (
        <img
          src={brandIconUrl}
          alt={decorative ? "" : localizedLabel}
          onError={() => setImgFailed(true)}
          className={`${imgSize} object-contain`}
          draggable={false}
        />
      ) : (
        renderGlyph(kind, svgSize)
      )}
      {statusDotColor && size !== "xs" && (
        <span className="absolute -bottom-0.5 -right-0.5 flex h-2.5 w-2.5" aria-hidden="true">
          {isRunning && (
            <span className="absolute -inset-0.5 rounded-full bg-emerald-400/35 motion-reduce:hidden" />
          )}
          <span
            className={`relative inline-flex h-2.5 w-2.5 rounded-full border-2 ${
              surface === "card" ? "border-[#f5efe0]" : "border-slate-950"
            } ${statusDotColor}`}
          />
        </span>
      )}
    </div>
  );
}

/** Compact inline icon markup for Three.js CSS2D labels (reuses real local app icons when present). */
export function agentBadgeSvgHtml(input: AgentIconInput): string {
  const kind = resolveAgentVisualKind(input);
  switch (kind) {
    case "codex":
      return '<img src="/api/observers/icons/codex?theme=dark" alt="" aria-hidden="true" class="h-3.5 w-3.5 shrink-0 object-contain" />';
    case "antigravity":
      return '<img src="/api/observers/icons/antigravity?theme=dark" alt="" aria-hidden="true" class="h-3.5 w-3.5 shrink-0 object-contain" />';
    case "browser":
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-sky-300 shrink-0"><circle cx="12" cy="12" r="8.5" stroke="currentColor" stroke-width="2"/><ellipse cx="12" cy="12" rx="3.8" ry="8.5" stroke="currentColor" stroke-width="1.8"/><path d="M3.8 12H20.2" stroke="currentColor" stroke-width="1.8"/></svg>';
    case "research":
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-violet-300 shrink-0"><circle cx="10.8" cy="10.8" r="6.3" stroke="currentColor" stroke-width="2"/><path d="M15.6 15.6L20.4 20.4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';
    case "review":
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-emerald-300 shrink-0"><path d="M12 3L19 6V11.8C19 16.3 15.9 19.8 12 21C8.1 19.8 5 16.3 5 11.8V6L12 3Z" stroke="currentColor" stroke-width="2"/><path d="M9 12.2L11.1 14.3L15.3 9.8" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
    case "coder":
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-fuchsia-300 shrink-0"><path d="M8.5 7.5L4 12L8.5 16.5M15.5 7.5L20 12L15.5 16.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
    case "subagent":
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-fuchsia-300 shrink-0"><path d="M12 3.5L14.3 9.7L20.5 12L14.3 14.3L12 20.5L9.7 14.3L3.5 12L9.7 9.7L12 3.5Z" stroke="currentColor" stroke-width="2"/></svg>';
    default:
      return '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true" class="h-3.5 w-3.5 text-cyan-300 shrink-0"><path d="M12 2.75L20.25 19.25C18.2 17.6 15.4 16.5 12 16.5C8.6 16.5 5.8 17.6 3.75 19.25L12 2.75Z" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="11.2" r="2.2" fill="currentColor"/></svg>';
  }
}
