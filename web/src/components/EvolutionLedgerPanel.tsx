import { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Cpu,
  FlaskConical,
  GitBranch,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api";
import { useI18n } from "../i18n";
import type {
  CandidateTaskInput,
  EfficiencySummary,
  EvolutionMode,
  ExperimentRecord,
  ExperimentVerdict,
  MetricDirection,
} from "../types";
import { formatShortTime } from "./statusStyles";

const VERDICT_BADGE: Record<ExperimentVerdict, string> = {
  keep: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  pending_review: "border-amber-500/40 bg-amber-500/15 text-amber-200",
  discard: "border-slate-700 bg-slate-800/80 text-slate-300",
  error: "border-rose-500/40 bg-rose-500/15 text-rose-200",
};

const MODE_BADGE: Record<EvolutionMode, string> = {
  tournament: "border-violet-500/40 bg-violet-500/15 text-violet-200",
  split: "border-cyan-500/40 bg-cyan-500/15 text-cyan-200",
  single: "border-slate-600 bg-slate-800 text-slate-200",
};

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

interface DraftCandidate {
  id: string;
  label: string;
  hypothesis: string;
  prompt: string;
  ownedPathsText: string;
}

export function EvolutionLedgerPanel() {
  const { locale } = useI18n();
  const zh = locale === "zh";

  const [experiments, setExperiments] = useState<ExperimentRecord[]>([]);
  const [summary, setSummary] = useState<EfficiencySummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [showLauncher, setShowLauncher] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [previewResult, setPreviewResult] = useState<Record<string, unknown> | null>(null);

  // Launch form state
  const [repoPath, setRepoPath] = useState("");
  const [title, setTitle] = useState("");
  const [objective, setObjective] = useState("");
  const [mode, setMode] = useState<EvolutionMode>("tournament");
  const [evalCommand, setEvalCommand] = useState("pytest -q");
  const [metricName, setMetricName] = useState("score");
  const [metricDirection, setMetricDirection] = useState<MetricDirection>("maximize");
  const [metricJsonKey, setMetricJsonKey] = useState("");
  const [metricRegex, setMetricRegex] = useState("");
  const [immutablePathsText, setImmutablePathsText] = useState("evals/**\ntests/test_security*");
  const [candidates, setCandidates] = useState<DraftCandidate[]>([
    {
      id: "c1",
      label: "strategy_a",
      hypothesis: "Minimal targeted optimization",
      prompt: "",
      ownedPathsText: "",
    },
    {
      id: "c2",
      label: "strategy_b",
      hypothesis: "Alternative algorithmic approach",
      prompt: "",
      ownedPathsText: "",
    },
  ]);

  const loadLedger = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.listExperiments({ limit: 50 });
      setExperiments(res.experiments);
      setSummary(res.summary);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load experiments");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadLedger();
  }, [loadLedger]);

  const buildRunPayload = (dryRun: boolean) => {
    const argv = evalCommand
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    const immutablePaths = immutablePathsText
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const parsedCandidates: CandidateTaskInput[] = candidates
      .filter((c) => c.label.trim() && c.prompt.trim())
      .map((c) => ({
        label: c.label.trim(),
        hypothesis: c.hypothesis.trim(),
        prompt: c.prompt.trim(),
        owned_paths: c.ownedPathsText
          .split(/\r?\n|,/)
          .map((s) => s.trim())
          .filter(Boolean),
      }));
    return {
      repo_path: repoPath.trim(),
      title: title.trim(),
      objective: objective.trim(),
      mode,
      evaluator: {
        command: argv,
        metric_name: metricName.trim() || "score",
        metric_direction: metricDirection,
        metric_json_key: metricJsonKey.trim() || null,
        metric_regex: metricRegex.trim() || null,
        immutable_paths: immutablePaths,
        require_improvement: mode !== "split",
        require_zero_exit: true,
      },
      candidates: parsedCandidates,
      dry_run: dryRun,
      require_hitl_review: true,
    };
  };

  const handleLaunch = async (dryRun: boolean) => {
    const payload = buildRunPayload(dryRun);
    if (!payload.repo_path || !payload.title || !payload.objective) {
      setError(zh ? "请先填写仓库路径、实验标题与目标。" : "Repo path, title, and objective are required.");
      return;
    }
    if (payload.evaluator.command.length === 0) {
      setError(zh ? "请填写确定性评估命令（如 pytest -q）。" : "Evaluator command is required.");
      return;
    }
    if (payload.candidates.length === 0) {
      setError(zh ? "请至少填写 1 个候选 Agent 的名称与提示词。" : "Provide at least 1 candidate with label and prompt.");
      return;
    }

    setBusyAction(dryRun ? "preview" : "run");
    setError(null);
    try {
      const res = await api.runExperiment(payload);
      if (dryRun) {
        setPreviewResult(res);
      } else {
        setPreviewResult(null);
        setShowLauncher(false);
        await loadLedger();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Experiment request failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleVerdict = async (experimentId: string, verdict: ExperimentVerdict) => {
    setBusyAction(`${experimentId}:${verdict}`);
    setError(null);
    try {
      await api.updateExperimentVerdict(experimentId, verdict);
      await loadLedger();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update verdict");
    } finally {
      setBusyAction(null);
    }
  };

  const addCandidateRow = () => {
    if (candidates.length >= 6) return;
    const idx = candidates.length + 1;
    setCandidates((prev) => [
      ...prev,
      {
        id: `c${Date.now()}`,
        label: `strategy_${idx}`,
        hypothesis: "",
        prompt: "",
        ownedPathsText: "",
      },
    ]);
  };

  const modeEntries = Object.entries(summary?.by_mode ?? {});

  return (
    <div className="space-y-5">
      {/* Header & Controls */}
      <section className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900/95 via-slate-900/80 to-slate-950 p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <FlaskConical className="h-5 w-5 text-cyan-400" aria-hidden="true" />
              <h2 className="text-base font-bold text-white">
                {zh ? "RSI 进化与并行效率台账" : "RSI Evolution & Team Efficiency Ledger"}
              </h2>
            </div>
            <p className="mt-1 text-xs text-slate-400">
              {zh
                ? "每个候选 Agent 独享隔离 Git Worktree，经只读确定性裁判打分与防作弊校验；仅保留客观指标提升的补丁，并沉淀跨代经验与单兵/并行效率对比。"
                : "Each candidate executes in an isolated Git worktree scored by an immutable deterministic evaluator. Only verified gains survive into the cross-generation archive."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void loadLedger()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{zh ? "刷新" : "Refresh"}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setShowLauncher((v) => !v);
                setPreviewResult(null);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{zh ? "新建隔离实验" : "New Experiment"}</span>
            </button>
          </div>
        </div>

        {/* KPI Cards */}
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
            <div className="text-[11px] text-slate-400">{zh ? "累计实验代数" : "Total Generations"}</div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-white">
              {summary?.total_experiments ?? 0}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              KEEP {summary?.kept_count ?? 0} · {zh ? "待复核" : "Review"}{" "}
              {summary?.pending_review_count ?? 0} · DISCARD {summary?.discarded_count ?? 0}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
            <div className="text-[11px] text-slate-400">{zh ? "有效保留率" : "Verified Keep Rate"}</div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-emerald-300">
              {summary ? `${summary.keep_rate_pct}%` : "0%"}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              {zh ? "硬裁判通过且无防作弊违规" : "Passed hard evaluator & anti-cheat"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
            <div className="text-[11px] text-slate-400">{zh ? "最佳单代提升" : "Best Metric Delta"}</div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-cyan-300">
              {summary?.best_metric_delta != null
                ? `${summary.best_metric_delta >= 0 ? "+" : ""}${summary.best_metric_delta}`
                : "—"}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              {zh ? "正值代表相对基线客观改进" : "Positive delta always indicates gain"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
            <div className="text-[11px] text-slate-400">{zh ? "累计算力开销" : "Total Token Spend"}</div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-slate-100">
              {formatTokens(summary?.total_tokens ?? 0)}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              {zh ? "真实记录自本地 CLI 会话日志" : "Measured from local CLI rollouts"}
            </div>
          </div>
        </div>

        {/* Efficiency Comparison by Mode */}
        {modeEntries.length > 0 && (
          <div className="mt-3 rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
            <div className="mb-2 text-[11px] font-semibold text-slate-300">
              {zh ? "单兵 vs 并行团队效率对比（按模式统计）" : "Single vs Parallel Team Efficiency by Mode"}
            </div>
            <div className="grid gap-2.5 sm:grid-cols-3">
              {modeEntries.map(([mKey, stats]) => (
                <div
                  key={mKey}
                  className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-xs"
                >
                  <div>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${
                        MODE_BADGE[mKey as EvolutionMode] ?? MODE_BADGE.single
                      }`}
                    >
                      {mKey}
                    </span>
                    <div className="mt-1 text-[11px] text-slate-400">
                      {stats.runs} {zh ? "次" : "runs"} · {zh ? "均值" : "avg"} {stats.avg_agents} Agent
                    </div>
                  </div>
                  <div className="text-right font-mono text-[11px] tabular-nums">
                    <div className="text-cyan-200">{stats.avg_wall_seconds}s</div>
                    <div className="text-slate-400">{formatTokens(stats.avg_tokens)} tok</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      {error && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-rose-200 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* Experiment Launcher */}
      {showLauncher && (
        <section className="space-y-4 rounded-2xl border border-cyan-500/35 bg-slate-900/85 p-5 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-cyan-200">
              {zh ? "发起隔离 Worktree 实验（先预览基线，再确认实跑）" : "Launch Isolated Worktree Experiment"}
            </h3>
            <button
              type="button"
              onClick={() => setShowLauncher(false)}
              className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="grid gap-3 md:grid-cols-3">
            <label className="space-y-1">
              <span className="text-slate-300">{zh ? "协作拓扑模式" : "Mode"}</span>
              <select
                value={mode}
                onChange={(e) => setMode(e.target.value as EvolutionMode)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-slate-100"
              >
                <option value="tournament">
                  tournament ({zh ? "RSI 多方案竞优 Best-of-N" : "RSI Best-of-N"})
                </option>
                <option value="split">
                  split ({zh ? "并行分工，各自负责独立路径" : "Disjoint Parallel Split"})
                </option>
                <option value="single">single ({zh ? "单兵基线对照" : "Single Agent Baseline"})</option>
              </select>
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="text-slate-300">{zh ? "本地 Git 仓库路径" : "Local Git Repo Path"}</span>
              <input
                value={repoPath}
                onChange={(e) => setRepoPath(e.target.value)}
                placeholder="e.g. D:\StressTest"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-slate-100 placeholder-slate-500"
              />
            </label>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            <label className="space-y-1">
              <span className="text-slate-300">{zh ? "实验标题" : "Title"}</span>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={zh ? "例如：优化 wiki-mcp 检索命中率 Gen1" : "e.g. Optimize retrieval score Gen1"}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-slate-100 placeholder-slate-500"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-300">{zh ? "目标说明" : "Objective"}</span>
              <input
                value={objective}
                onChange={(e) => setObjective(e.target.value)}
                placeholder={zh ? "明确指标优化或重构目标" : "Clear measurable objective"}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-slate-100 placeholder-slate-500"
              />
            </label>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 space-y-3">
            <div className="font-semibold text-emerald-300">
              {zh ? "确定性裁判配置（Deterministic Evaluator）" : "Deterministic Evaluator"}
            </div>
            <div className="grid gap-3 md:grid-cols-4">
              <label className="space-y-1 md:col-span-2">
                <span className="text-slate-400">{zh ? "评估命令（无 Shell 注入）" : "Command (argv)"}</span>
                <input
                  value={evalCommand}
                  onChange={(e) => setEvalCommand(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-slate-100"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">{zh ? "指标名" : "Metric Name"}</span>
                <input
                  value={metricName}
                  onChange={(e) => setMetricName(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-slate-100"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">{zh ? "方向" : "Direction"}</span>
                <select
                  value={metricDirection}
                  onChange={(e) => setMetricDirection(e.target.value as MetricDirection)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                >
                  <option value="maximize">maximize ({zh ? "越大越好" : "higher"})</option>
                  <option value="minimize">minimize ({zh ? "越小越好" : "lower"})</option>
                </select>
              </label>
            </div>
            <div className="grid gap-3 md:grid-cols-3">
              <label className="space-y-1">
                <span className="text-slate-400">JSON Key ({zh ? "可选" : "optional"})</span>
                <input
                  value={metricJsonKey}
                  onChange={(e) => setMetricJsonKey(e.target.value)}
                  placeholder="e.g. summary.pass_rate"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-slate-100 placeholder-slate-500"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Regex ({zh ? "可选，1 捕获组" : "optional"})</span>
                <input
                  value={metricRegex}
                  onChange={(e) => setMetricRegex(e.target.value)}
                  placeholder="e.g. score=([0-9.]+)"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-slate-100 placeholder-slate-500"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">
                  {zh ? "防作弊不可变路径（每行一条）" : "Immutable Paths (anti-cheat)"}
                </span>
                <textarea
                  rows={2}
                  value={immutablePathsText}
                  onChange={(e) => setImmutablePathsText(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-[11px] text-slate-100"
                />
              </label>
            </div>
          </div>

          {/* Candidates */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-200">
                {zh ? `候选并行 Agent (${candidates.length})` : `Candidate Agents (${candidates.length})`}
              </span>
              {candidates.length < 6 && (
                <button
                  type="button"
                  onClick={addCandidateRow}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-cyan-200 hover:bg-slate-800"
                >
                  <Plus className="h-3 w-3" /> {zh ? "添加候选" : "Add Candidate"}
                </button>
              )}
            </div>

            {candidates.map((cand, idx) => (
              <div
                key={cand.id}
                className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/70 p-3"
              >
                <div className="flex items-center gap-2">
                  <input
                    value={cand.label}
                    onChange={(e) =>
                      setCandidates((prev) =>
                        prev.map((c) => (c.id === cand.id ? { ...c, label: e.target.value } : c)),
                      )
                    }
                    placeholder={`strategy_${idx + 1}`}
                    className="w-40 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-slate-100"
                  />
                  <input
                    value={cand.hypothesis}
                    onChange={(e) =>
                      setCandidates((prev) =>
                        prev.map((c) =>
                          c.id === cand.id ? { ...c, hypothesis: e.target.value } : c,
                        ),
                      )
                    }
                    placeholder={zh ? "假设 / 思路简述" : "Hypothesis summary"}
                    className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 placeholder-slate-500"
                  />
                  {candidates.length > 1 && (
                    <button
                      type="button"
                      onClick={() => setCandidates((prev) => prev.filter((c) => c.id !== cand.id))}
                      className="rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-200"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                <textarea
                  rows={2}
                  value={cand.prompt}
                  onChange={(e) =>
                    setCandidates((prev) =>
                      prev.map((c) => (c.id === cand.id ? { ...c, prompt: e.target.value } : c)),
                    )
                  }
                  placeholder={zh ? "给这个候选 Agent 的具体任务指令..." : "Concrete instruction for this candidate..."}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100 placeholder-slate-500"
                />
                {mode === "split" && (
                  <input
                    value={cand.ownedPathsText}
                    onChange={(e) =>
                      setCandidates((prev) =>
                        prev.map((c) =>
                          c.id === cand.id ? { ...c, ownedPathsText: e.target.value } : c,
                        ),
                      )
                    }
                    placeholder={zh ? "允许修改路径（逗号分隔，防并行冲突）如 backend/modules/ai/**" : "Owned paths (comma-separated globs)"}
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 font-mono text-[11px] text-slate-200 placeholder-slate-500"
                  />
                )}
              </div>
            ))}
          </div>

          {previewResult && (
            <div className="rounded-xl border border-emerald-500/35 bg-emerald-950/20 p-3 text-[11px]">
              <div className="font-semibold text-emerald-200">
                {zh ? "基线干跑预览（未启动写入 Agent）" : "Baseline Dry-Run Preview"}
              </div>
              <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap font-mono text-[10.5px] text-slate-200">
                {JSON.stringify(previewResult, null, 2)}
              </pre>
            </div>
          )}

          <div className="flex flex-wrap justify-end gap-2">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void handleLaunch(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-3.5 py-2 font-semibold text-slate-100 hover:bg-slate-700 disabled:opacity-50"
            >
              {busyAction === "preview" ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FlaskConical className="h-3.5 w-3.5" />
              )}
              <span>{zh ? "先跑基线预览 (Dry-Run)" : "Preview Baseline (Dry-Run)"}</span>
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void handleLaunch(false)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 py-2 font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              {busyAction === "run" ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              <span>{zh ? "启动隔离 Worktree 实跑" : "Run in Isolated Worktrees"}</span>
            </button>
          </div>
        </section>
      )}

      {/* Experiment Archive List */}
      <section className="space-y-3">
        {loading ? (
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center text-xs text-slate-400">
            {zh ? "正在加载实验进化台账..." : "Loading evolution experiment archive..."}
          </div>
        ) : experiments.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center">
            <FlaskConical className="mx-auto h-8 w-8 text-slate-500" aria-hidden="true" />
            <h3 className="mt-3 text-sm font-semibold text-slate-200">
              {zh ? "还没有进化/并行实验记录" : "No evolution experiments recorded yet"}
            </h3>
            <p className="mx-auto mt-1 max-w-md text-xs text-slate-400">
              {zh
                ? "点击右上角「新建隔离实验」或通过 MCP 工具 `atg_run_evolution_experiment` 发起第一代隔离 Worktree 对照实验。"
                : "Click New Experiment or invoke MCP tool `atg_run_evolution_experiment` to run your first isolated worktree generation."}
            </p>
          </div>
        ) : (
          experiments.map((exp) => {
            const expanded = Boolean(expandedIds[exp.experiment_id]);
            const verdictCls = VERDICT_BADGE[exp.verdict] ?? VERDICT_BADGE.discard;
            const modeCls = MODE_BADGE[exp.mode] ?? MODE_BADGE.single;
            return (
              <div
                key={exp.experiment_id}
                className="rounded-2xl border border-slate-800 bg-slate-900/75 p-4"
              >
                <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] font-bold text-cyan-300">
                        GEN {exp.generation}
                      </span>
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${modeCls}`}>
                        {exp.mode}
                      </span>
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${verdictCls}`}>
                        {exp.verdict}
                      </span>
                      <span className="font-mono text-[10px] text-slate-500">
                        {exp.experiment_id} · {exp.base_commit.slice(0, 7)}
                      </span>
                    </div>
                    <h3 className="text-sm font-bold text-white">{exp.title}</h3>
                    <p className="text-xs text-slate-300">{exp.lesson || exp.objective}</p>
                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
                      <span className="inline-flex items-center gap-1 font-mono text-cyan-200">
                        {exp.metric_name}: {exp.metric_before ?? "n/a"} → {exp.metric_after ?? "n/a"}
                        {exp.metric_delta != null && (
                          <span
                            className={
                              exp.metric_delta > 0
                                ? "text-emerald-300"
                                : exp.metric_delta < 0
                                  ? "text-rose-300"
                                  : "text-slate-400"
                            }
                          >
                            ({exp.metric_delta >= 0 ? "+" : ""}
                            {exp.metric_delta})
                          </span>
                        )}
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Cpu className="h-3.5 w-3.5" /> {exp.agent_count} Agent
                      </span>
                      <span className="inline-flex items-center gap-1 font-mono">
                        <Clock className="h-3.5 w-3.5" /> {exp.wall_seconds}s
                      </span>
                      <span className="font-mono">{formatTokens(exp.total_tokens)} tok</span>
                      <span>{formatShortTime(exp.created_at)}</span>
                    </div>
                    {exp.winner_patch_path && (
                      <div className="truncate font-mono text-[10.5px] text-emerald-300/90" title={exp.winner_patch_path}>
                        Patch: {exp.winner_patch_path}
                      </div>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    {exp.verdict === "pending_review" && (
                      <>
                        <button
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => void handleVerdict(exp.experiment_id, "keep")}
                          className="inline-flex items-center gap-1 rounded-xl bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                        >
                          <Check className="h-3.5 w-3.5" />
                          <span>{zh ? "批准 KEEP" : "Approve KEEP"}</span>
                        </button>
                        <button
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => void handleVerdict(exp.experiment_id, "discard")}
                          className="inline-flex items-center gap-1 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                        >
                          <X className="h-3.5 w-3.5" />
                          <span>{zh ? "丢弃" : "Discard"}</span>
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedIds((prev) => ({
                          ...prev,
                          [exp.experiment_id]: !prev[exp.experiment_id],
                        }))
                      }
                      className="inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
                    >
                      {expanded ? (
                        <ChevronDown className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" />
                      )}
                      <span>
                        {zh
                          ? `候选明细 (${exp.candidates.length})`
                          : `Candidates (${exp.candidates.length})`}
                      </span>
                    </button>
                  </div>
                </div>

                {expanded && exp.candidates.length > 0 && (
                  <div className="mt-4 space-y-2 border-t border-slate-800 pt-3">
                    {exp.candidates.map((cand) => (
                      <div
                        key={cand.candidate_id}
                        className="rounded-xl border border-slate-800 bg-slate-950/75 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <GitBranch className="h-3.5 w-3.5 text-cyan-400" />
                            <span className="font-mono font-bold text-white">{cand.label}</span>
                            <span
                              className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${
                                VERDICT_BADGE[cand.verdict] ?? VERDICT_BADGE.discard
                              }`}
                            >
                              {cand.verdict}
                            </span>
                            {cand.eval_result?.tampered_paths.length ? (
                              <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/50 bg-rose-500/20 px-2 py-0.5 text-[10px] font-bold text-rose-200">
                                <ShieldAlert className="h-3 w-3" />
                                {zh ? "触发防作弊拦截" : "Anti-Cheat Blocked"}
                              </span>
                            ) : null}
                          </div>
                          <div className="flex items-center gap-3 font-mono text-[11px] text-slate-400">
                            <span>
                              {exp.metric_name}={cand.eval_result?.metric_value ?? "n/a"}
                            </span>
                            <span>{cand.agent_elapsed_s}s</span>
                            <span>{formatTokens(cand.tokens_total)} tok</span>
                          </div>
                        </div>
                        {cand.hypothesis && (
                          <div className="mt-1 text-[11px] text-slate-400">
                            {zh ? "假设：" : "Hypothesis: "}
                            {cand.hypothesis}
                          </div>
                        )}
                        <div className="mt-1 text-[11px] text-slate-300">{cand.reason}</div>
                        {cand.changed_files.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {cand.changed_files.map((f) => (
                              <span
                                key={f}
                                className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200"
                              >
                                {f}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })
        )}
      </section>
    </div>
  );
}
