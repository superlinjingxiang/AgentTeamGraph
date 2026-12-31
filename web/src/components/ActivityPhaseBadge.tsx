import {
  AlertTriangle,
  Code2,
  FlaskConical,
  Globe,
  Hourglass,
  ListTodo,
  PauseCircle,
  Search,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { type I18nKey, type Locale, translate, useI18n } from "../i18n";
import type { ActivityPhase, ObservedSessionSummary } from "../types";

export interface ActivityPhaseVisual {
  labelKey: I18nKey;
  icon: LucideIcon;
  /** High-contrast WCAG AA (>=6.4:1) pill for light parchment cards */
  cardPill: string;
  /** High-contrast WCAG AA (>=6.8:1) pill for dark inspector / HUD surfaces */
  darkPill: string;
  /** Compact inline pill classes for Three.js CSS2D overlays */
  css2dPill: string;
}

export const ACTIVITY_PHASE_META: Record<ActivityPhase, ActivityPhaseVisual> = {
  coding: {
    labelKey: "phase.coding",
    icon: Code2,
    cardPill: "bg-[#F3E8FF] text-[#6B21A8] border-[#D8B4FE]",
    darkPill: "bg-[#3B0764] text-[#E9D5FF] border-[#A855F7]/50",
    css2dPill: "bg-[#3B0764] text-[#E9D5FF] border-[#A855F7]/60",
  },
  testing: {
    labelKey: "phase.testing",
    icon: FlaskConical,
    cardPill: "bg-[#D1FAE5] text-[#065F46] border-[#6EE7B7]",
    darkPill: "bg-[#064E3B] text-[#A7F3D0] border-[#34D399]/50",
    css2dPill: "bg-[#064E3B] text-[#A7F3D0] border-[#34D399]/60",
  },
  researching: {
    labelKey: "phase.researching",
    icon: Search,
    cardPill: "bg-[#CFFAFE] text-[#155E75] border-[#67E8F9]",
    darkPill: "bg-[#164E63] text-[#A5F3FC] border-[#22D3EE]/50",
    css2dPill: "bg-[#164E63] text-[#A5F3FC] border-[#22D3EE]/60",
  },
  browsing: {
    labelKey: "phase.browsing",
    icon: Globe,
    cardPill: "bg-[#E0F2FE] text-[#075985] border-[#7DD3FC]",
    darkPill: "bg-[#0C4A6E] text-[#BAE6FD] border-[#38BDF8]/50",
    css2dPill: "bg-[#0C4A6E] text-[#BAE6FD] border-[#38BDF8]/60",
  },
  reviewing: {
    labelKey: "phase.reviewing",
    icon: ShieldCheck,
    cardPill: "bg-[#CCFBF1] text-[#115E59] border-[#5EEAD4]",
    darkPill: "bg-[#134E4A] text-[#99F6E4] border-[#2DD4BF]/50",
    css2dPill: "bg-[#134E4A] text-[#99F6E4] border-[#2DD4BF]/60",
  },
  planning: {
    labelKey: "phase.planning",
    icon: ListTodo,
    cardPill: "bg-[#E0E7FF] text-[#3730A3] border-[#A5B4FC]",
    darkPill: "bg-[#312E81] text-[#C7D2FE] border-[#818CF8]/50",
    css2dPill: "bg-[#312E81] text-[#C7D2FE] border-[#818CF8]/60",
  },
  waiting: {
    labelKey: "phase.waiting",
    icon: Hourglass,
    cardPill: "bg-[#FEF3C7] text-[#92400E] border-[#FCD34D]",
    darkPill: "bg-[#78350F] text-[#FDE68A] border-[#FBBF24]/50",
    css2dPill: "bg-[#78350F] text-[#FDE68A] border-[#FBBF24]/60",
  },
  idle: {
    labelKey: "phase.idle",
    icon: PauseCircle,
    cardPill: "bg-[#E2E8F0] text-[#334155] border-[#CBD5E1]",
    darkPill: "bg-[#1E293B] text-[#CBD5E1] border-[#64748B]/60",
    css2dPill: "bg-[#1E293B] text-[#CBD5E1] border-[#64748B]/60",
  },
  error: {
    labelKey: "phase.error",
    icon: AlertTriangle,
    cardPill: "bg-[#FFE4E6] text-[#9F1239] border-[#FDA4AF]",
    darkPill: "bg-[#881337] text-[#FECDD3] border-[#FB7185]/60",
    css2dPill: "bg-[#881337] text-[#FECDD3] border-[#FB7185]/60",
  },
};

export function getActivityPhaseLabel(phase: ActivityPhase, locale: Locale): string {
  const meta = ACTIVITY_PHASE_META[phase] ?? ACTIVITY_PHASE_META.idle;
  return translate(locale, meta.labelKey);
}

export function resolveActivityPhase(
  session: Pick<ObservedSessionSummary, "activity_phase" | "status">,
): ActivityPhase {
  if (session.activity_phase && session.activity_phase in ACTIVITY_PHASE_META) {
    return session.activity_phase;
  }
  if (session.status === "error") return "error";
  if (session.status === "waiting") return "waiting";
  return "idle";
}

export function getWorkHeadline(
  session: Pick<
    ObservedSessionSummary,
    "current_task" | "current_focus" | "latest_action" | "is_subagent" | "role"
  >,
  locale: Locale = "zh",
): string {
  const candidates = [
    session.current_task,
    session.current_focus,
    session.latest_action,
    session.is_subagent ? session.role : "",
  ];
  for (const candidate of candidates) {
    const cleaned = candidate?.trim();
    if (cleaned) return cleaned;
  }
  return translate(locale, "work.awaitingTask");
}

export function getMissionChip(
  session: Pick<ObservedSessionSummary, "mission_label" | "workspace">,
): string {
  const label = session.mission_label?.trim();
  if (label) return label;
  const ws = session.workspace?.trim();
  if (ws) return ws;
  return "";
}

export function hasActiveInSubtree(session: ObservedSessionSummary): boolean {
  if (session.status === "active") return true;
  return session.children.some((child) => hasActiveInSubtree(child));
}

export interface FlattenedSubagent {
  session: ObservedSessionSummary;
  depth: number;
}

export function collectSubtreeDescendants(
  root: ObservedSessionSummary,
  depth = 1,
): FlattenedSubagent[] {
  const out: FlattenedSubagent[] = [];
  for (const child of root.children) {
    out.push({ session: child, depth });
    if (child.children.length > 0) {
      out.push(...collectSubtreeDescendants(child, depth + 1));
    }
  }
  return out;
}

interface BadgeProps {
  phase: ActivityPhase;
  surface?: "card" | "dark";
  size?: "xs" | "sm";
  locale?: Locale;
}

export function ActivityPhaseBadge({
  phase,
  surface = "card",
  size = "sm",
  locale: localeOverride,
}: BadgeProps) {
  const { locale: ctxLocale } = useI18n();
  const locale = localeOverride ?? ctxLocale;
  const meta = ACTIVITY_PHASE_META[phase] ?? ACTIVITY_PHASE_META.idle;
  const Icon = meta.icon;
  const label = translate(locale, meta.labelKey);
  const tone = surface === "card" ? meta.cardPill : meta.darkPill;
  const sizeCls =
    size === "xs"
      ? "gap-1 px-1.5 py-0.5 text-[10px]"
      : "gap-1 px-2 py-0.5 text-[10.5px]";
  const iconCls = size === "xs" ? "h-2.5 w-2.5 shrink-0" : "h-3 w-3 shrink-0";

  return (
    <span
      className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-full border font-bold leading-none ${sizeCls} ${tone}`}
    >
      <Icon className={iconCls} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

/** Compact HTML pill for Three.js CSS2D labels. */
export function activityPhaseBadgeHtml(phase: ActivityPhase, locale: Locale = "zh"): string {
  const meta = ACTIVITY_PHASE_META[phase] ?? ACTIVITY_PHASE_META.idle;
  const label = translate(locale, meta.labelKey);
  return `<span class="shrink-0 whitespace-nowrap rounded-full border px-1.5 py-0.5 text-[9px] font-bold leading-none ${meta.css2dPill}">${label}</span>`;
}
