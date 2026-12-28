import { useState } from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import type { OverviewResponse } from "../types";

interface Props {
  data: OverviewResponse;
  busy: string | null;
  onResume: (
    threadId: string,
    payload: {
      mode?: "approve_all" | "reject_all";
      decisions?: Array<{ work_order_id: string; action: "approve" | "reject"; reviewer_note?: string }>;
    },
  ) => void;
}

export function ApprovalInbox({ data, busy, onResume }: Props) {
  const pending = data.pending_approval;
  const [choices, setChoices] = useState<Record<string, "approve" | "reject">>({});

  if (!pending) {
    return (
      <div className="space-y-4">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center">
          <p className="text-sm text-slate-300">No LangGraph HITL approvals are currently paused.</p>
          <p className="mt-1 text-xs text-slate-500">
            Click &quot;Run CEO Plan&quot; to generate prioritized work orders and inspect them at the interrupt gate.
          </p>
        </div>

        {data.work_orders.length > 0 && (
          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-200">Recent Work Orders</h3>
            {data.work_orders.map((item) => (
              <div
                key={item.work_order.id}
                className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-white">
                    #{item.work_order.priority_rank} [{item.work_order.track_id}] {item.work_order.title}
                  </div>
                  <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
                    {item.work_order.status}
                  </span>
                </div>
                <p className="mt-1.5 text-xs text-slate-400">{item.work_order.objective}</p>
                {item.dispatch_result && (
                  <div className="mt-2 rounded-lg bg-slate-950 p-2.5 text-xs text-cyan-200">
                    {item.dispatch_result.summary}
                    {item.dispatch_result.artifact_path && (
                      <div className="mt-1 truncate text-slate-400">
                        Artifact: {item.dispatch_result.artifact_path}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  const getChoice = (id: string) => choices[id] ?? "approve";

  const submitCustom = () => {
    onResume(pending.thread_id, {
      decisions: pending.work_orders.map((wo) => ({
        work_order_id: wo.id,
        action: getChoice(wo.id),
        reviewer_note: "Reviewed in AgentTeamGraph Command Center",
      })),
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 p-5 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
          <div>
            <h2 className="font-semibold text-amber-200">
              LangGraph Paused at HITL Interrupt Gate (`{pending.thread_id}`)
            </h2>
            <p className="mt-0.5 text-xs text-amber-100/80">{pending.prompt}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy !== null}
            onClick={submitCustom}
            className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            {busy === "resume" ? "Resuming Graph..." : "Submit Decisions & Resume"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => onResume(pending.thread_id, { mode: "reject_all" })}
            className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
          >
            Reject All
          </button>
        </div>
      </div>

      {pending.work_orders.map((wo) => {
        const selected = getChoice(wo.id);
        return (
          <div
            key={wo.id}
            className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 shadow-md"
          >
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-cyan-500/15 px-2 py-0.5 text-xs font-semibold text-cyan-300">
                    #{wo.priority_rank} · {wo.track_id}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                    {wo.adapter_type}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-amber-300">
                    risk: {wo.risk_level}
                  </span>
                  <span className="text-xs text-slate-400">{wo.effort_hours}h est.</span>
                </div>
                <h3 className="mt-2 text-base font-semibold text-white">{wo.title}</h3>
                <p className="mt-1 text-sm text-slate-300">{wo.objective}</p>
              </div>

              <div className="flex shrink-0 gap-2">
                <button
                  type="button"
                  onClick={() => setChoices((prev) => ({ ...prev, [wo.id]: "approve" }))}
                  className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    selected === "approve"
                      ? "bg-emerald-500 text-slate-950"
                      : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  <Check className="h-3.5 w-3.5" /> Approve
                </button>
                <button
                  type="button"
                  onClick={() => setChoices((prev) => ({ ...prev, [wo.id]: "reject" }))}
                  className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    selected === "reject"
                      ? "bg-rose-500 text-white"
                      : "border border-slate-700 text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  <X className="h-3.5 w-3.5" /> Reject
                </button>
              </div>
            </div>

            <div className="mt-3 rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-xs text-cyan-200">
              {pending.previews[wo.id] || "No preview provided."}
            </div>
          </div>
        );
      })}
    </div>
  );
}
