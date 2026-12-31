import type { AgentStatus, EvaluationVerdict, RiskLevel } from "../types";

export const AGENT_STATUS_STYLES: Record<AgentStatus, { badge: string; dot: string; label: string }> = {
  proposed: {
    badge: "border-amber-500/40 bg-amber-500/10 text-amber-300",
    dot: "bg-amber-400",
    label: "PROPOSED",
  },
  idle: {
    badge: "border-slate-700 bg-slate-800/80 text-slate-300",
    dot: "bg-slate-400",
    label: "IDLE",
  },
  running: {
    badge: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
    dot: "bg-cyan-400 animate-pulse",
    label: "RUNNING",
  },
  waiting_hitl: {
    badge: "border-amber-500/50 bg-amber-500/15 text-amber-200",
    dot: "bg-amber-400 animate-pulse",
    label: "WAITING HITL",
  },
  blocked: {
    badge: "border-orange-500/40 bg-orange-500/15 text-orange-300",
    dot: "bg-orange-400",
    label: "BLOCKED",
  },
  completed: {
    badge: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
    dot: "bg-emerald-400",
    label: "COMPLETED",
  },
  terminated: {
    badge: "border-slate-800 bg-slate-900 text-slate-500",
    dot: "bg-slate-600",
    label: "TERMINATED",
  },
  failed: {
    badge: "border-rose-500/40 bg-rose-500/15 text-rose-300",
    dot: "bg-rose-400",
    label: "FAILED",
  },
};

export const MISSION_STATUS_STYLES: Record<string, string> = {
  active: "border-slate-700 bg-slate-800 text-slate-200",
  running: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
  waiting_hitl: "border-amber-500/50 bg-amber-500/15 text-amber-200",
  completed: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  failed: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

export const RISK_STYLES: Record<RiskLevel, string> = {
  read_only: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  write_low: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  write_high: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

export const VERDICT_STYLES: Record<EvaluationVerdict["decision"], string> = {
  converge: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  iterate: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
  spawn_and_iterate: "border-violet-500/40 bg-violet-500/15 text-violet-300",
  escalate_hitl: "border-amber-500/40 bg-amber-500/15 text-amber-200",
  abort_budget: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

export function formatShortTime(iso: string | undefined | null): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
