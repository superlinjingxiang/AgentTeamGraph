import { useEffect, useState } from "react";
import { Bot, GitCommitHorizontal, SendHorizontal } from "lucide-react";
import { api } from "../api";
import type { ChatMessage, RunEvent } from "../types";

interface Props {
  threadId: string;
  runEvents: RunEvent[];
}

export function WarRoomChat({ threadId, runEvents }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    api
      .getChat(threadId)
      .then((res) => setMessages(res.messages))
      .catch(() => setMessages([]));
  }, [threadId]);

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || sending) return;
    const text = input.trim();
    setInput("");
    setSending(true);
    try {
      await api.sendChat(threadId, text);
      const updated = await api.getChat(threadId);
      setMessages(updated.messages);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="flex h-[520px] flex-col rounded-2xl border border-slate-800 bg-slate-900/70 lg:col-span-2">
        <div className="flex items-center gap-2 border-b border-slate-800 px-5 py-3.5">
          <Bot className="h-4 w-4 text-cyan-400" />
          <span className="text-sm font-semibold text-white">CEO Supervisor War Room</span>
          <span className="ml-auto text-xs text-slate-500">thread: {threadId}</span>
        </div>

        <div className="flex-1 space-y-3 overflow-y-auto p-5">
          {messages.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-400">
              Ask the AgentTeamGraph CEO about weekly hour allocation, which repo gets closest to 30k/mo, or Track 3 ideas.
            </div>
          ) : (
            messages.map((m) => (
              <div
                key={m.id}
                className={`max-w-[88%] rounded-2xl p-3.5 text-sm leading-relaxed whitespace-pre-wrap ${
                  m.role === "user"
                    ? "ml-auto bg-cyan-500/20 text-cyan-50"
                    : "border border-slate-800 bg-slate-950 text-slate-200"
                }`}
              >
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  {m.agent_name}
                </div>
                {m.content}
              </div>
            ))
          )}
        </div>

        <form onSubmit={handleSend} className="flex gap-2 border-t border-slate-800 p-3.5">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask CEO: How should I split 20h this week to accelerate cashflow?"
            className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-white placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
          />
          <button
            type="submit"
            disabled={sending || !input.trim()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
          >
            <SendHorizontal className="h-4 w-4" /> Send
          </button>
        </form>
      </div>

      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <GitCommitHorizontal className="h-4 w-4 text-emerald-400" />
          <span>LangGraph Execution Trace</span>
        </div>
        <div className="mt-4 max-h-[440px] space-y-2.5 overflow-y-auto pr-1">
          {runEvents.length === 0 ? (
            <p className="text-xs text-slate-500">No graph runs recorded yet.</p>
          ) : (
            runEvents.map((ev) => (
              <div key={ev.id} className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="text-xs font-semibold text-cyan-300">{ev.node_name}</div>
                <div className="mt-0.5 text-xs text-slate-300">{ev.summary}</div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
