import { useEffect, useMemo, useState } from "react";
import {
  Bot,
  ChevronDown,
  ChevronRight,
  Cpu,
  GitBranch,
  Plus,
  Shield,
  Sparkles,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import type {
  AgentSpec,
  AgentSpawnPayload,
  AgentTreeNode,
  ExecutionMode,
  RiskLevel,
  SubAgentProfile,
} from "../types";
import { AGENT_STATUS_STYLES, RISK_STYLES } from "./statusStyles";
import { AgentIcon } from "./AgentIcon";

interface Props {
  missionId: string;
  tree: AgentTreeNode[];
  agents: AgentSpec[];
  busy: string | null;
  onSpawnAgent: (payload: AgentSpawnPayload) => Promise<{ requires_hitl: boolean } | null>;
  onTerminateAgent: (agentId: string, reason: string, cascade: boolean) => Promise<boolean>;
}

function flattenIds(nodes: AgentTreeNode[]): string[] {
  const result: string[] = [];
  const walk = (list: AgentTreeNode[]) => {
    for (const n of list) {
      result.push(n.agent_id);
      if (n.children?.length) walk(n.children);
    }
  };
  walk(nodes);
  return result;
}

function countByStatus(agents: AgentSpec[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const a of agents) {
    counts[a.status] = (counts[a.status] ?? 0) + 1;
  }
  return counts;
}

export function AgentTreePanel({
  missionId,
  tree,
  agents,
  busy,
  onSpawnAgent,
  onTerminateAgent,
}: Props) {
  const { t } = useI18n();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [showSpawnForm, setShowSpawnForm] = useState(false);
  const [confirmTerminate, setConfirmTerminate] = useState(false);
  const [terminateCascade, setTerminateCascade] = useState(true);
  const [terminateReason, setTerminateReason] = useState("terminated from Control Plane UI");
  const [actionNotice, setActionNotice] = useState<{ kind: "ok" | "warn" | "err"; text: string } | null>(null);

  // Spawn child form state
  const [childName, setChildName] = useState("");
  const [childRole, setChildRole] = useState("");
  const [childPrompt, setChildPrompt] = useState("");
  const [childMode, setChildMode] = useState<ExecutionMode>("langgraph_prompt");
  const [childRisk, setChildRisk] = useState<RiskLevel>("read_only");
  const [childCodeInterp, setChildCodeInterp] = useState(true);
  const [childPaths, setChildPaths] = useState("");
  const [childMembersJson, setChildMembersJson] = useState("");

  useEffect(() => {
    const allIds = flattenIds(tree);
    if (allIds.length === 0) {
      setSelectedId(null);
      return;
    }
    if (!selectedId || !allIds.includes(selectedId)) {
      setSelectedId(allIds[0]);
    }
  }, [tree, selectedId]);

  useEffect(() => {
    setShowSpawnForm(false);
    setConfirmTerminate(false);
    setActionNotice(null);
  }, [selectedId, missionId]);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.agent_id === selectedId) ?? null,
    [agents, selectedId],
  );

  const statusCounts = useMemo(() => countByStatus(agents), [agents]);

  const l2ProfileCount = useMemo(
    () => agents.reduce((acc, a) => acc + (a.subagent_profiles?.length ?? 0), 0),
    [agents],
  );

  const toggleCollapse = (agentId: string) => {
    setCollapsed((prev) => ({ ...prev, [agentId]: !prev[agentId] }));
  };

  const handleSpawnSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedAgent) return;
    setActionNotice(null);

    if (!childName.trim() || !childRole.trim() || !childPrompt.trim()) {
      setActionNotice({ kind: "err", text: t("tree.validationMissing") });
      return;
    }

    let parsedProfiles: SubAgentProfile[] = [];
    if (childMode === "deep_agent" && childMembersJson.trim()) {
      try {
        const raw = JSON.parse(childMembersJson) as unknown;
        if (!Array.isArray(raw)) {
          throw new Error("Members JSON 必须是数组。");
        }
        parsedProfiles = raw as SubAgentProfile[];
      } catch (err) {
        setActionNotice({
          kind: "err",
          text: err instanceof Error ? `Members JSON 解析失败：${err.message}` : "Members JSON 无效。",
        });
        return;
      }
    }

    const explicitPaths = childPaths
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);

    const res = await onSpawnAgent({
      mission_id: missionId,
      parent_id: selectedAgent.agent_id,
      name: childName.trim(),
      role: childRole.trim(),
      system_prompt: childPrompt.trim(),
      execution_mode: childMode,
      risk_ceiling: childRisk,
      use_code_interpreter: childCodeInterp,
      subagent_profiles: parsedProfiles,
      ...(explicitPaths.length > 0 ? { allowed_paths: explicitPaths } : {}),
    });

    if (res) {
      setChildName("");
      setChildRole("");
      setChildPrompt("");
      setChildPaths("");
      setChildMembersJson("");
      setShowSpawnForm(false);
      setActionNotice(
        res.requires_hitl
          ? {
              kind: "warn",
              text: t("tree.spawnHitlNotice"),
            }
          : { kind: "ok", text: t("tree.spawnActiveNotice") },
      );
    }
  };

  const handleTerminateConfirm = async () => {
    if (!selectedAgent) return;
    const ok = await onTerminateAgent(
      selectedAgent.agent_id,
      terminateReason.trim() || "terminated from Control Plane UI",
      terminateCascade,
    );
    if (ok) {
      setConfirmTerminate(false);
      setActionNotice({ kind: "ok", text: t("tree.terminatedNotice") });
    }
  };

  const renderNode = (node: AgentTreeNode) => {
    const st = AGENT_STATUS_STYLES[node.status] ?? AGENT_STATUS_STYLES.idle;
    const riskCls = RISK_STYLES[node.risk_ceiling] ?? RISK_STYLES.read_only;
    const isSelected = node.agent_id === selectedId;
    const hasChildren = (node.children?.length ?? 0) > 0;
    const hasProfiles = (node.subagent_profiles?.length ?? 0) > 0;
    const isCollapsed = Boolean(collapsed[node.agent_id]);
    const isDeep = node.execution_mode === "deep_agent";

    return (
      <div key={node.agent_id} className="select-none">
        <div
          onClick={() => setSelectedId(node.agent_id)}
          className={`group flex cursor-pointer items-start gap-2 rounded-xl border p-3 transition ${
            isSelected
              ? "border-cyan-400/70 bg-cyan-500/10 shadow-[0_0_0_1px_rgba(34,211,238,0.2)]"
              : "border-slate-800/90 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-900/80"
          } ${node.status === "terminated" ? "opacity-60" : ""}`}
        >
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              if (hasChildren || hasProfiles) toggleCollapse(node.agent_id);
            }}
            className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md transition ${
              hasChildren || hasProfiles
                ? "text-slate-400 hover:bg-slate-800 hover:text-white"
                : "text-transparent pointer-events-none"
            }`}
            aria-label={isCollapsed ? "Expand node" : "Collapse node"}
          >
            {isCollapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>

          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <AgentIcon
                isSubagent={node.depth > 0}
                role={node.role}
                executionMode={node.execution_mode}
                status={node.status}
                size="xs"
              />
              <span
                className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                  node.depth === 0
                    ? "bg-cyan-500/20 text-cyan-300"
                    : isDeep
                      ? "bg-violet-500/20 text-violet-300"
                      : "bg-slate-800 text-slate-300"
                }`}
              >
                L{node.depth}
              </span>
              <span className={`h-2 w-2 shrink-0 rounded-full ${st.dot}`} />
              <span className="truncate text-sm font-semibold text-white">{node.name}</span>
              <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${st.badge}`}>
                {st.label}
              </span>
              <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${riskCls}`}>
                {node.risk_ceiling}
              </span>
              {isDeep && (
                <span className="inline-flex items-center gap-1 rounded border border-violet-500/40 bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-medium text-violet-200">
                  <Cpu className="h-3 w-3" />
                  deep_agent
                  {node.use_code_interpreter ? " · QuickJS" : ""}
                </span>
              )}
            </div>

            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
              <span>{node.role}</span>
              <span className="font-mono text-[10px] text-slate-500">{node.agent_id}</span>
              {hasProfiles && (
                <span className="inline-flex items-center gap-1 text-fuchsia-300">
                  <Users className="h-3 w-3" aria-hidden="true" />{" "}
                  {t("tree.l2Members", { count: node.subagent_profiles.length })}
                </span>
              )}
              {hasChildren && (
                <span className="inline-flex items-center gap-1 text-slate-400">
                  <GitBranch className="h-3 w-3" aria-hidden="true" />{" "}
                  {t("tree.directChildren", { count: node.children.length })}
                </span>
              )}
            </div>
          </div>
        </div>

        {!isCollapsed && (hasChildren || hasProfiles) && (
          <div className="ml-5 mt-2 space-y-2 border-l border-slate-800 pl-4">
            {hasProfiles && (
              <div className="flex flex-wrap gap-1.5 py-1">
                {node.subagent_profiles.map((prof) => (
                  <div
                    key={`${node.agent_id}-${prof.name}`}
                    title={prof.description}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-fuchsia-500/30 bg-fuchsia-500/10 px-2.5 py-1 text-[11px] text-fuchsia-200"
                  >
                    <span className="rounded bg-fuchsia-500/20 px-1 py-0.5 font-mono text-[9px] font-bold text-fuchsia-200">
                      L{node.depth + 1}
                    </span>
                    <Bot className="h-3 w-3 text-fuchsia-300" />
                    <span className="font-semibold">{prof.name}</span>
                    <span className="text-[10px] text-fuchsia-300/70">
                      {prof.mode ?? "isolated"}
                      {prof.model_tier ? ` · ${prof.model_tier}` : ""}
                    </span>
                  </div>
                ))}
              </div>
            )}
            {node.children.map((child) => renderNode(child))}
          </div>
        )}
      </div>
    );
  };

  if (tree.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
        {t("tree.empty")}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Compact Org Tree Summary Strip */}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 font-medium text-slate-200">
          {t("tree.managedNodes", { count: agents.length })}
        </span>
        {l2ProfileCount > 0 && (
          <span className="rounded-full border border-fuchsia-500/30 bg-fuchsia-500/10 px-2.5 py-1 font-medium text-fuchsia-200">
            {t("tree.l2Profiles", { count: l2ProfileCount })}
          </span>
        )}
        {Object.entries(statusCounts).map(([st, cnt]) => {
          const style = AGENT_STATUS_STYLES[st as AgentSpec["status"]] ?? AGENT_STATUS_STYLES.idle;
          return (
            <span
              key={st}
              className={`rounded-full border px-2.5 py-1 text-[11px] font-medium ${style.badge}`}
            >
              {style.label}: {cnt}
            </span>
          );
        })}
      </div>

      <div className="grid gap-4 xl:grid-cols-5">
        {/* Org Tree View */}
        <div className="space-y-2.5 xl:col-span-3">
          {tree.map((root) => renderNode(root))}
        </div>

        {/* Selected Agent Inspector */}
        <div className="rounded-2xl border border-slate-800 bg-slate-950/80 p-4 xl:col-span-2">
          {!selectedAgent ? (
            <p className="text-xs text-slate-400">{t("tree.selectHint")}</p>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-cyan-300">
                      L{selectedAgent.depth}
                    </span>
                    <h4 className="truncate text-sm font-bold text-white">{selectedAgent.name}</h4>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-400">{selectedAgent.role}</p>
                  <p className="mt-0.5 font-mono text-[10px] text-slate-500">
                    {selectedAgent.agent_id}
                  </p>
                </div>
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-[10px] font-semibold ${
                    (AGENT_STATUS_STYLES[selectedAgent.status] ?? AGENT_STATUS_STYLES.idle).badge
                  }`}
                >
                  {(AGENT_STATUS_STYLES[selectedAgent.status] ?? AGENT_STATUS_STYLES.idle).label}
                </span>
              </div>

              {actionNotice && (
                <div
                  className={`flex items-start justify-between gap-2 rounded-xl border px-3 py-2 text-xs ${
                    actionNotice.kind === "ok"
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                      : actionNotice.kind === "warn"
                        ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                        : "border-rose-500/40 bg-rose-500/10 text-rose-200"
                  }`}
                >
                  <span>{actionNotice.text}</span>
                  <button
                    type="button"
                    onClick={() => setActionNotice(null)}
                    className="shrink-0 opacity-70 hover:opacity-100"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              {/* Policy & Runtime Grid */}
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div className="rounded-lg bg-slate-900/90 p-2">
                  <div className="text-slate-400">{t("tree.riskCeiling")}</div>
                  <div className="mt-0.5 font-mono font-semibold text-slate-100">
                    {selectedAgent.risk_ceiling}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900/90 p-2">
                  <div className="text-slate-400">{t("tree.execMode")}</div>
                  <div className="mt-0.5 font-mono font-semibold text-slate-100">
                    {selectedAgent.execution_mode}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900/90 p-2">
                  <div className="text-slate-400">{t("tree.modelTimeout")}</div>
                  <div className="mt-0.5 font-mono text-slate-200">
                    {selectedAgent.model_tier} · {selectedAgent.timeout_seconds}s
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900/90 p-2">
                  <div className="text-slate-400">{t("tree.quickjsContext")}</div>
                  <div className="mt-0.5 font-mono text-slate-200">
                    {selectedAgent.use_code_interpreter ? "ON" : "OFF"} · {selectedAgent.context_mode}
                  </div>
                </div>
              </div>

              <div>
                <div className="mb-1 flex items-center gap-1 text-[11px] font-semibold text-slate-300">
                  <Shield className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                  <span>{t("tree.allowedAdapters")}</span>
                </div>
                <div className="flex flex-wrap gap-1">
                  {selectedAgent.allowed_adapters.length === 0 ? (
                    <span className="text-[11px] text-slate-400">{t("tree.none")}</span>
                  ) : (
                    selectedAgent.allowed_adapters.map((ad) => (
                      <span
                        key={ad}
                        className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-cyan-200"
                      >
                        {ad}
                      </span>
                    ))
                  )}
                </div>
              </div>

              {selectedAgent.allowed_paths.length > 0 && (
                <div>
                  <div className="mb-1 text-[11px] font-semibold text-slate-300">
                    {t("tree.scopedPaths")}
                  </div>
                  <div className="max-h-24 space-y-1 overflow-y-auto rounded-lg bg-slate-900/80 p-2 font-mono text-[10px] text-slate-300">
                    {selectedAgent.allowed_paths.map((p) => (
                      <div key={p} className="truncate" title={p}>
                        {p}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-300">
                  {t("tree.systemPrompt")}
                </div>
                <pre className="max-h-32 overflow-y-auto whitespace-pre-wrap rounded-lg bg-slate-900/80 p-2.5 font-mono text-[10px] leading-relaxed text-slate-300">
                  {selectedAgent.system_prompt}
                </pre>
              </div>

              {selectedAgent.subagent_profiles.length > 0 && (
                <div>
                  <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-fuchsia-300">
                    <Users className="h-3.5 w-3.5" />
                    <span>L2 SubAgentProfiles ({selectedAgent.subagent_profiles.length})</span>
                  </div>
                  <div className="space-y-2">
                    {selectedAgent.subagent_profiles.map((prof) => (
                      <div
                        key={prof.name}
                        className="rounded-lg border border-fuchsia-500/25 bg-fuchsia-500/5 p-2.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-fuchsia-100">{prof.name}</span>
                          <span className="font-mono text-[10px] text-fuchsia-300/80">
                            {prof.mode ?? "isolated"}
                            {prof.model_tier ? ` · ${prof.model_tier}` : ""}
                          </span>
                        </div>
                        <p className="mt-1 text-slate-400">{prof.description}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {selectedAgent.termination_reason && (
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5 text-[11px] text-slate-400">
                  <span className="font-semibold text-slate-300">
                    {t("tree.terminationReason")}
                  </span>
                  {selectedAgent.termination_reason}
                </div>
              )}

              {/* Actions */}
              {selectedAgent.status !== "terminated" && (
                <div className="space-y-2 border-t border-slate-800 pt-3">
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => {
                        setShowSpawnForm((v) => !v);
                        setConfirmTerminate(false);
                      }}
                      className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/20 disabled:opacity-50"
                    >
                      <Plus className="h-3.5 w-3.5" aria-hidden="true" /> {t("tree.spawnChild")}
                    </button>
                    {selectedAgent.depth > 0 && (
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => {
                          setConfirmTerminate((v) => !v);
                          setShowSpawnForm(false);
                        }}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/20 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" /> {t("tree.terminate")}
                      </button>
                    )}
                  </div>

                  {showSpawnForm && (
                    <form
                      onSubmit={(e) => void handleSpawnSubmit(e)}
                      className="space-y-2.5 rounded-xl border border-slate-700 bg-slate-900/90 p-3 text-xs"
                    >
                      <div className="font-semibold text-cyan-300">
                        {t("tree.spawnHeader", { name: selectedAgent.name })}
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          value={childName}
                          onChange={(e) => setChildName(e.target.value)}
                          placeholder="Name (如 perf_lead)"
                          className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
                        />
                        <input
                          value={childRole}
                          onChange={(e) => setChildRole(e.target.value)}
                          placeholder="Role (如 Perf Auditor)"
                          className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
                        />
                      </div>
                      <textarea
                        rows={2}
                        value={childPrompt}
                        onChange={(e) => setChildPrompt(e.target.value)}
                        placeholder="System prompt..."
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
                      />
                      <div className="grid grid-cols-2 gap-2">
                        <select
                          value={childMode}
                          onChange={(e) => setChildMode(e.target.value as ExecutionMode)}
                          className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-100"
                        >
                          <option value="langgraph_prompt">langgraph_prompt</option>
                          <option value="cli_agent">cli_agent (本地 Codex CLI)</option>
                          <option value="deep_agent">deep_agent (L1主管)</option>
                        </select>
                        <select
                          value={childRisk}
                          onChange={(e) => setChildRisk(e.target.value as RiskLevel)}
                          className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-100"
                        >
                          <option value="read_only">read_only（立即激活）</option>
                          <option value="write_low">write_low（需 HITL）</option>
                          <option value="write_high">write_high（需 HITL）</option>
                        </select>
                      </div>
                      {childMode === "deep_agent" && (
                        <>
                          <label className="inline-flex items-center gap-2 text-[11px] text-slate-300">
                            <input
                              type="checkbox"
                              checked={childCodeInterp}
                              onChange={(e) => setChildCodeInterp(e.target.checked)}
                              className="accent-violet-400"
                            />
                            启用 QuickJS CodeInterpreterMiddleware
                          </label>
                          <textarea
                            rows={2}
                            value={childMembersJson}
                            onChange={(e) => setChildMembersJson(e.target.value)}
                            placeholder='L2 members JSON (可选), 例: [{"name":"analyst","description":"...","system_prompt":"..."}]'
                            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-[10px] text-slate-100 placeholder-slate-500"
                          />
                        </>
                      )}
                      <textarea
                        rows={1}
                        value={childPaths}
                        onChange={(e) => setChildPaths(e.target.value)}
                        placeholder="限定路径（可选，每行一条；留空继承父节点范围）"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-[10px] text-slate-100 placeholder-slate-500"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setShowSpawnForm(false)}
                          className="rounded-lg border border-slate-700 px-3 py-1 text-slate-300 hover:bg-slate-800"
                        >
                          {t("tree.cancel")}
                        </button>
                        <button
                          type="submit"
                          disabled={busy !== null}
                          className="inline-flex items-center gap-1 rounded-lg bg-cyan-500 px-3 py-1 font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
                        >
                          {busy === "spawn-agent" && (
                            <Sparkles className="h-3 w-3 animate-spin" aria-hidden="true" />
                          )}
                          {t("tree.submitSpawn")}
                        </button>
                      </div>
                    </form>
                  )}

                  {confirmTerminate && (
                    <div className="space-y-2 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs">
                      <div className="font-semibold text-rose-200">
                        {t("tree.confirmTerminate", { name: selectedAgent.name })}
                      </div>
                      <input
                        value={terminateReason}
                        onChange={(e) => setTerminateReason(e.target.value)}
                        className="w-full rounded-lg border border-rose-500/30 bg-slate-950 px-2.5 py-1 text-slate-100"
                      />
                      <label className="inline-flex items-center gap-2 text-[11px] text-rose-100">
                        <input
                          type="checkbox"
                          checked={terminateCascade}
                          onChange={(e) => setTerminateCascade(e.target.checked)}
                          className="accent-rose-500"
                        />
                        {t("tree.cascadeLabel")}
                      </label>
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setConfirmTerminate(false)}
                          className="rounded-lg border border-slate-700 px-3 py-1 text-slate-300 hover:bg-slate-800"
                        >
                          {t("tree.cancel")}
                        </button>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handleTerminateConfirm()}
                          className="rounded-lg bg-rose-500 px-3 py-1 font-semibold text-white hover:bg-rose-400 disabled:opacity-50"
                        >
                          {t("tree.confirmTerminateBtn")}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
