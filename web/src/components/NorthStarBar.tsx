import { Play, Radar, Sparkles, Target } from "lucide-react";
import type { OverviewResponse } from "../types";

interface Props {
  data: OverviewResponse;
  busy: string | null;
  onScan: () => void;
  onRunPlan: () => void;
}

export function NorthStarBar({ data, busy, onScan, onRunPlan }: Props) {
  const ns = data.north_star;
  const pct = Math.min(100, Math.max(0, ns.progress_pct));

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 shadow-xl">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-cyan-400">
            <Target className="h-4 w-4" />
            <span>North Star Monthly Revenue Goal</span>
            <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
              LLM: {data.llm_mode.toUpperCase()}
            </span>
            {data.demo_mode && (
              <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300">
                DEMO MODE
              </span>
            )}
          </div>
          <div className="mt-2 flex flex-wrap items-baseline gap-3">
            <h1 className="text-3xl font-bold tracking-tight text-white">
              {ns.current_monthly_revenue.toLocaleString()}
              <span className="mx-1.5 text-lg font-normal text-slate-400">/</span>
              {ns.target_monthly_revenue.toLocaleString()} {ns.currency}
            </h1>
            <span className="rounded-md bg-emerald-500/15 px-2.5 py-1 text-sm font-semibold text-emerald-300">
              {pct}% reached
            </span>
            <span className="text-sm text-slate-400">
              Gap: {ns.gap_monthly_revenue.toLocaleString()} {ns.currency}/mo · Budget: {data.weekly_hours_budget}h/wk
            </span>
          </div>
        </div>

        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            disabled={busy !== null}
            onClick={onScan}
            className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-800 px-4 py-2.5 text-sm font-medium text-slate-100 transition hover:bg-slate-700 disabled:opacity-50"
          >
            <Radar className="h-4 w-4 text-cyan-400" />
            {busy === "scan" ? "Scanning Repos..." : "Scan Portfolio"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={onRunPlan}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-500 to-emerald-500 px-4 py-2.5 text-sm font-semibold text-slate-950 shadow-lg transition hover:brightness-110 disabled:opacity-50"
          >
            {busy === "plan" ? (
              <Sparkles className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            {busy === "plan" ? "Running LangGraph Team..." : "Run CEO Plan"}
          </button>
        </div>
      </div>

      <div className="mt-5">
        <div className="h-3 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className="h-full rounded-full bg-gradient-to-r from-cyan-400 via-teal-400 to-emerald-400 transition-all duration-500"
            style={{ width: `${Math.max(3, pct)}%` }}
          />
        </div>
        {data.latest_plan?.strategic_verdict && (
          <p className="mt-3 rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-sm leading-relaxed text-slate-300">
            <span className="font-semibold text-cyan-300">CEO Verdict: </span>
            {data.latest_plan.strategic_verdict}
          </p>
        )}
      </div>
    </section>
  );
}
