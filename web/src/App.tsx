import { useCallback, useEffect, useState } from "react";
import { Bot, Coins, FileText, LayoutDashboard, ShieldCheck } from "lucide-react";
import { api } from "./api";
import { ApprovalInbox } from "./components/ApprovalInbox";
import { NorthStarBar } from "./components/NorthStarBar";
import { PortfolioGrid } from "./components/PortfolioGrid";
import { RevenueLedger } from "./components/RevenueLedger";
import { WarRoomChat } from "./components/WarRoomChat";
import type { OverviewResponse } from "./types";

type TabId = "overview" | "approvals" | "warroom" | "revenue" | "brief";

export function App() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [tab, setTab] = useState<TabId>("overview");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.getOverview();
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load AgentTeamGraph API");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleScan = async () => {
    setBusy("scan");
    try {
      await api.triggerScan();
      await load();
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
      await load();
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
      decisions?: Array<{ work_order_id: string; action: "approve" | "reject"; reviewer_note?: string }>;
    },
  ) => {
    setBusy("resume");
    try {
      await api.resumeApproval(threadId, payload);
      await load();
      setTab("brief");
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
    await load();
  };

  if (!data) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-300">
        {error ? `Error: ${error}` : "Connecting to AgentTeamGraph Engine..."}
      </div>
    );
  }

  const pendingCount = data.pending_approval?.work_orders.length ?? 0;
  const activeThreadId = data.latest_plan?.thread_id ?? "warroom-default";

  const tabs: Array<{ id: TabId; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: "overview", label: "Portfolio", icon: <LayoutDashboard className="h-4 w-4" /> },
    {
      id: "approvals",
      label: "HITL Approvals",
      icon: <ShieldCheck className="h-4 w-4" />,
      badge: pendingCount,
    },
    { id: "warroom", label: "War Room", icon: <Bot className="h-4 w-4" /> },
    { id: "revenue", label: "Revenue Ledger", icon: <Coins className="h-4 w-4" /> },
    { id: "brief", label: "Executive Brief", icon: <FileText className="h-4 w-4" /> },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-400 to-emerald-500 font-black text-slate-950">
              ATG
            </div>
            <div>
              <div className="text-sm font-bold tracking-tight text-white">AgentTeamGraph</div>
              <div className="text-xs text-slate-400">
                LangGraph Multi-Agent Chief-of-Staff · {data.founder_name}
              </div>
            </div>
          </div>

          <nav className="flex flex-wrap gap-1.5">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition ${
                  tab === t.id
                    ? "bg-slate-800 text-cyan-300"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                {t.icon}
                <span>{t.label}</span>
                {t.badge ? (
                  <span className="ml-1 rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-slate-950">
                    {t.badge}
                  </span>
                ) : null}
              </button>
            ))}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-6 py-6">
        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
            {error}
          </div>
        )}

        <NorthStarBar data={data} busy={busy} onScan={handleScan} onRunPlan={handleRunPlan} />

        {tab === "overview" && <PortfolioGrid data={data} />}
        {tab === "approvals" && (
          <ApprovalInbox data={data} busy={busy} onResume={handleResume} />
        )}
        {tab === "warroom" && (
          <WarRoomChat threadId={activeThreadId} runEvents={data.run_events} />
        )}
        {tab === "revenue" && <RevenueLedger data={data} onAddRevenue={handleAddRevenue} />}
        {tab === "brief" && (
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
            <h2 className="mb-3 text-sm font-semibold text-cyan-300">Latest Executive Brief</h2>
            <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-200">
              {data.latest_plan?.markdown_brief || "No executive brief generated yet. Run CEO Plan first."}
            </pre>
          </div>
        )}
      </main>
    </div>
  );
}
