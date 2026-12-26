import type { ChatMessage, OverviewResponse } from "./types";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(body || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export const api = {
  getOverview: () => jsonFetch<OverviewResponse>("/api/overview"),
  triggerScan: () => jsonFetch<{ scanned_count: number }>("/api/scan", { method: "POST" }),
  runPlan: (focusTrack?: string, instruction = "") =>
    jsonFetch<Record<string, unknown>>("/api/runs/plan", {
      method: "POST",
      body: JSON.stringify({
        focus_track: focusTrack || null,
        focus_instruction: instruction,
      }),
    }),
  resumeApproval: (
    threadId: string,
    payload: {
      mode?: "approve_all" | "reject_all";
      decisions?: Array<{ work_order_id: string; action: "approve" | "reject"; reviewer_note?: string }>;
    },
  ) =>
    jsonFetch<Record<string, unknown>>(`/api/approvals/${threadId}/resume`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  addRevenue: (body: {
    track_id: string;
    period_month: string;
    amount: number;
    category: string;
    note: string;
  }) =>
    jsonFetch<Record<string, unknown>>("/api/revenue", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getChat: (threadId: string) =>
    jsonFetch<{ thread_id: string; messages: ChatMessage[] }>(`/api/chat/${threadId}`),
  sendChat: (threadId: string, message: string) =>
    jsonFetch<ChatMessage>(`/api/chat/${threadId}`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),
};
