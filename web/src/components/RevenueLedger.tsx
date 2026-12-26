import { useState } from "react";
import { PlusCircle } from "lucide-react";
import type { OverviewResponse } from "../types";

interface Props {
  data: OverviewResponse;
  onAddRevenue: (payload: {
    track_id: string;
    period_month: string;
    amount: number;
    category: string;
    note: string;
  }) => Promise<void>;
}

export function RevenueLedger({ data, onAddRevenue }: Props) {
  const nowMonth = new Date().toISOString().slice(0, 7);
  const [trackId, setTrackId] = useState(data.tracks[0]?.id ?? "content_matrix");
  const [month, setMonth] = useState(nowMonth);
  const [amount, setAmount] = useState("");
  const [category, setCategory] = useState("revenue");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const numeric = Number(amount);
    if (!Number.isFinite(numeric) || numeric <= 0) return;
    setSaving(true);
    try {
      await onAddRevenue({
        track_id: trackId,
        period_month: month,
        amount: numeric,
        category,
        note,
      });
      setAmount("");
      setNote("");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <form
        onSubmit={handleSubmit}
        className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/70 p-5"
      >
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <PlusCircle className="h-4 w-4 text-emerald-400" />
          <span>Log Side-Hustle Cashflow</span>
        </div>

        <div>
          <label className="block text-xs text-slate-400">Track</label>
          <select
            value={trackId}
            onChange={(e) => setTrackId(e.target.value)}
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          >
            {data.tracks.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-xs text-slate-400">Month</label>
            <input
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              placeholder="2026-12"
              className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            />
          </div>
          <div>
            <label className="block text-xs text-slate-400">Type</label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            >
              <option value="revenue">Revenue (+)</option>
              <option value="expense">Expense (-)</option>
            </select>
          </div>
        </div>

        <div>
          <label className="block text-xs text-slate-400">Amount ({data.north_star.currency})</label>
          <input
            type="number"
            min="1"
            step="any"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            placeholder="e.g. 2500"
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          />
        </div>

        <div>
          <label className="block text-xs text-slate-400">Note</label>
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="e.g. First commercial ad template pilot"
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          />
        </div>

        <button
          type="submit"
          disabled={saving}
          className="w-full rounded-xl bg-emerald-500 py-2.5 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
        >
          {saving ? "Saving..." : "Record Entry"}
        </button>
      </form>

      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 lg:col-span-2">
        <h3 className="text-sm font-semibold text-white">Ledger History</h3>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <th className="pb-2">Month</th>
                <th className="pb-2">Track</th>
                <th className="pb-2">Type</th>
                <th className="pb-2 text-right">Amount</th>
                <th className="pb-2 pl-4">Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {data.revenue_entries.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-8 text-center text-xs text-slate-500">
                    No revenue entries logged yet.
                  </td>
                </tr>
              ) : (
                data.revenue_entries.map((e) => (
                  <tr key={e.id}>
                    <td className="py-2.5 text-slate-300">{e.period_month}</td>
                    <td className="py-2.5 text-cyan-300">{e.track_id}</td>
                    <td className="py-2.5 text-xs uppercase text-slate-400">{e.category}</td>
                    <td
                      className={`py-2.5 text-right font-semibold ${
                        e.category === "expense" ? "text-rose-400" : "text-emerald-400"
                      }`}
                    >
                      {e.category === "expense" ? "-" : "+"}
                      {e.amount.toLocaleString()} {e.currency}
                    </td>
                    <td className="py-2.5 pl-4 text-xs text-slate-400">{e.note}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
