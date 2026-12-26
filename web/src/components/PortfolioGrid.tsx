import { AlertTriangle, CheckCircle2, Clock, FolderGit2, Layers } from "lucide-react";
import type { OverviewResponse } from "../types";

export function PortfolioGrid({ data }: { data: OverviewResponse }) {
  const diagnoses = data.latest_plan?.diagnoses ?? [];
  const diagnosisByTrack = new Map(diagnoses.map((d) => [d.track_id, d]));

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-3">
        {data.tracks.map((track) => {
          const diag = diagnosisByTrack.get(track.id);
          const allocated = data.latest_plan?.weekly_time_allocation[track.id] ?? track.weekly_hours_cap;
          return (
            <div
              key={track.id}
              className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 shadow-md"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="text-xs font-medium uppercase tracking-wider text-cyan-400">
                    {track.pack}
                  </span>
                  <h3 className="mt-1 text-lg font-semibold text-white">{track.name}</h3>
                </div>
                {diag && (
                  <span className="rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-0.5 text-xs font-semibold uppercase text-cyan-300">
                    {diag.stage}
                  </span>
                )}
              </div>

              <div className="mt-4 grid grid-cols-3 gap-2 rounded-xl bg-slate-950/70 p-3 text-center">
                <div>
                  <div className="text-[11px] text-slate-400">Health</div>
                  <div className="text-base font-bold text-white">{diag ? `${diag.health_score}` : "—"}</div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Cashflow</div>
                  <div className="text-base font-bold text-emerald-400">
                    {diag ? `${diag.cashflow_proximity_score}` : "—"}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Hours/wk</div>
                  <div className="text-base font-bold text-cyan-300">{allocated}h</div>
                </div>
              </div>

              <p className="mt-3 text-xs leading-relaxed text-slate-300">
                <span className="font-semibold text-amber-300">Bottleneck: </span>
                {diag?.bottleneck || track.monetization_model || "Run CEO Plan to diagnose track bottlenecks."}
              </p>
            </div>
          );
        })}
      </div>

      <div>
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-200">
          <FolderGit2 className="h-4 w-4 text-cyan-400" />
          <span>Scanned Repositories ({data.telemetry.length})</span>
        </div>

        {data.telemetry.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
            No repositories scanned yet. Click <span className="text-cyan-300">Scan Portfolio</span> or{" "}
            <span className="text-emerald-300">Run CEO Plan</span> to inspect your GitHub repos.
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {data.telemetry.map((repo) => {
              const totalTasks =
                repo.backlog.completed +
                repo.backlog.in_progress +
                repo.backlog.pending +
                repo.backlog.blocked;
              const pct = totalTasks > 0 ? Math.round((repo.backlog.completed / totalTasks) * 100) : null;
              return (
                <div
                  key={`${repo.track_id}-${repo.repo_name}`}
                  className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-white">{repo.repo_name}</span>
                        {repo.is_private && (
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                            PRIVATE
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 text-xs text-slate-400">{repo.role || repo.description}</p>
                    </div>
                    <span className="rounded-md bg-slate-800 px-2 py-1 text-xs text-cyan-300">
                      {repo.track_id}
                    </span>
                  </div>

                  <div className="mt-3 flex flex-wrap items-center gap-3 text-xs text-slate-400">
                    <span className="inline-flex items-center gap-1">
                      <Layers className="h-3.5 w-3.5" /> {repo.primary_language || "Docs"}
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5" />
                      {repo.days_since_last_push !== null ? `${repo.days_since_last_push}d ago` : "n/a"}
                    </span>
                    {repo.has_agents_md && (
                      <span className="inline-flex items-center gap-1 text-emerald-400">
                        <CheckCircle2 className="h-3.5 w-3.5" /> AGENTS.md
                      </span>
                    )}
                    {repo.scan_error && (
                      <span className="inline-flex items-center gap-1 text-rose-400">
                        <AlertTriangle className="h-3.5 w-3.5" /> {repo.scan_error}
                      </span>
                    )}
                  </div>

                  {pct !== null && (
                    <div className="mt-3">
                      <div className="flex justify-between text-[11px] text-slate-400">
                        <span>
                          Backlog ({repo.backlog.source_file}): {repo.backlog.completed}/{totalTasks}
                        </span>
                        <span>{pct}%</span>
                      </div>
                      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800">
                        <div className="h-full bg-cyan-400" style={{ width: `${pct}%` }} />
                      </div>
                      {repo.backlog.next_task_title && (
                        <div className="mt-1.5 truncate text-xs text-slate-300">
                          Next: {repo.backlog.next_task_id ? `${repo.backlog.next_task_id} — ` : ""}
                          {repo.backlog.next_task_title}
                        </div>
                      )}
                    </div>
                  )}

                  {repo.detected_signals.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {repo.detected_signals.map((sig) => (
                        <span
                          key={sig}
                          className="rounded-md border border-slate-700/80 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-300"
                        >
                          {sig}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
