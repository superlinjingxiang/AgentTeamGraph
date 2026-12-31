import { useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  FolderPlus,
  Layers,
  Play,
  Plus,
  Rocket,
  Sparkles,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import type { PresetSummary } from "../types";

interface Props {
  presets: PresetSummary[];
  busy: string | null;
  llmMode: string;
  onCreateMission: (
    payload: {
      prompt: string;
      workspace_paths: string[];
      executive_role?: string;
      preset?: string | null;
      max_rounds: number;
    },
    autoRun: boolean,
    dryRun: boolean,
  ) => Promise<boolean>;
}

export function MissionPromptBar({ presets, busy, llmMode, onCreateMission }: Props) {
  const { t } = useI18n();
  const [prompt, setPrompt] = useState("");
  const [preset, setPreset] = useState<string>("deep_engineering_team");
  const [pathInput, setPathInput] = useState("");
  const [workspacePaths, setWorkspacePaths] = useState<string[]>([]);
  const [executiveRole, setExecutiveRole] = useState("");
  const [maxRounds, setMaxRounds] = useState(3);
  const [dryRun, setDryRun] = useState(true);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  const selectedPreset = presets.find((p) => p.preset_id === preset) ?? null;

  const addPaths = (raw: string) => {
    const items = raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (items.length === 0) return;
    setWorkspacePaths((prev) => {
      const next = [...prev];
      for (const item of items) {
        if (!next.includes(item)) next.push(item);
      }
      return next;
    });
    setPathInput("");
  };

  const removePath = (target: string) => {
    setWorkspacePaths((prev) => prev.filter((p) => p !== target));
  };

  const submit = async (autoRun: boolean) => {
    const trimmedPrompt = prompt.trim();
    if (!trimmedPrompt) {
      setLocalError(t("promptBar.emptyError"));
      return;
    }
    const pendingPath = pathInput.trim();
    const effectivePaths = pendingPath
      ? Array.from(new Set([...workspacePaths, pendingPath]))
      : workspacePaths;
    if (pendingPath) {
      setWorkspacePaths(effectivePaths);
      setPathInput("");
    }
    setLocalError(null);
    const ok = await onCreateMission(
      {
        prompt: trimmedPrompt,
        workspace_paths: effectivePaths,
        executive_role: executiveRole.trim() || undefined,
        preset: preset || null,
        max_rounds: Math.min(20, Math.max(1, Number(maxRounds) || 3)),
      },
      autoRun,
      dryRun,
    );
    if (ok) {
      setPrompt("");
    }
  };

  const effectivePreset =
    preset && presets.some((p) => p.preset_id === preset) ? preset : preset === "" ? "" : presets[0]?.preset_id ?? "";

  return (
    <section className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900/95 via-slate-900/80 to-slate-950 p-5 shadow-xl">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-cyan-500/15 text-cyan-300">
            <Rocket className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-white">{t("promptBar.title")}</h2>
            <p className="text-[11px] text-slate-400">{t("promptBar.subtitle")}</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 text-[11px] text-slate-300">
            LLM: {llmMode.toUpperCase()}
          </span>
          <button
            type="button"
            aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/70 px-2.5 py-1 text-xs text-slate-300 transition hover:bg-slate-800"
          >
            {showAdvanced ? (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {t("promptBar.advanced")}
          </button>
        </div>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <label className="mb-1.5 block text-[11px] font-medium uppercase tracking-wider text-slate-400">
            {t("promptBar.promptLabel")}
          </label>
          <textarea
            rows={3}
            value={prompt}
            onChange={(e) => {
              setPrompt(e.target.value);
              if (localError) setLocalError(null);
            }}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && busy === null) {
                void submit(false);
              }
            }}
            placeholder={t("promptBar.promptPlaceholder")}
            className="w-full resize-y rounded-xl border border-slate-700/90 bg-slate-950/90 px-3.5 py-2.5 text-sm leading-relaxed text-slate-100 placeholder-slate-400 focus:border-cyan-400 focus:outline-none"
          />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <div className="flex min-w-[220px] flex-1 items-center gap-1.5 rounded-xl border border-slate-700/90 bg-slate-950/90 px-3 py-1.5">
              <FolderPlus className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
              <input
                value={pathInput}
                onChange={(e) => setPathInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addPaths(pathInput);
                  }
                }}
                placeholder={t("promptBar.pathPlaceholder")}
                className="w-full bg-transparent text-xs text-slate-100 placeholder-slate-400 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => addPaths(pathInput)}
                className="inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded-lg bg-slate-800 px-2 py-1 text-[11px] font-medium text-cyan-300 hover:bg-slate-700"
              >
                <Plus className="h-3 w-3" aria-hidden="true" /> {t("promptBar.addPath")}
              </button>
            </div>
          </div>

          {workspacePaths.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {workspacePaths.map((p) => (
                <span
                  key={p}
                  className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 font-mono text-[11px] text-cyan-200"
                >
                  <span className="truncate">{p}</span>
                  <button
                    type="button"
                    onClick={() => removePath(p)}
                    aria-label={`Remove ${p}`}
                    className="rounded text-cyan-300/70 hover:text-white"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
          <div>
            <label className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
              <Layers className="h-3.5 w-3.5 text-violet-400" aria-hidden="true" />
              {t("promptBar.presetLabel")}
            </label>
            <select
              value={effectivePreset}
              onChange={(e) => setPreset(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
            >
              <option value="">{t("promptBar.customPreset")}</option>
              {presets.map((p) => (
                <option key={p.preset_id} value={p.preset_id}>
                  {p.display_name} ({t("promptBar.presetAgents", { count: p.default_agent_count })})
                </option>
              ))}
            </select>
            {selectedPreset && (
              <div className="mt-2 space-y-1 text-[11px] text-slate-400">
                <p className="line-clamp-2 leading-relaxed">{selectedPreset.description}</p>
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {selectedPreset.default_agents.map((name) => (
                    <span
                      key={name}
                      className="rounded bg-violet-500/10 px-1.5 py-0.5 font-mono text-[10px] text-violet-300"
                    >
                      {name}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void submit(false)}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-100 transition hover:bg-slate-700 disabled:opacity-50"
            >
              {busy === "init-mission" ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin text-cyan-300" aria-hidden="true" />
              ) : (
                <Plus className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
              )}
              {t("promptBar.initMission")}
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void submit(true)}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-cyan-500 to-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 shadow-lg transition hover:brightness-110 disabled:opacity-50"
            >
              {busy === "init-run-mission" ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {t("promptBar.initAndRun")}
            </button>
          </div>
        </div>
      </div>

      {showAdvanced && (
        <div className="mt-4 grid gap-3 rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 sm:grid-cols-3">
          <div>
            <label className="block text-[11px] text-slate-400">
              {t("promptBar.execRoleLabel")}
            </label>
            <input
              value={executiveRole}
              onChange={(e) => setExecutiveRole(e.target.value)}
              placeholder={selectedPreset?.executive_role || "Chief Engineering Orchestrator"}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 placeholder-slate-400 focus:border-cyan-400 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-[11px] text-slate-400">
              {t("promptBar.maxRoundsLabel")}
            </label>
            <input
              type="number"
              min={1}
              max={20}
              value={maxRounds}
              onChange={(e) => setMaxRounds(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
            />
          </div>
          <div className="flex items-end">
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
                className="accent-cyan-400"
              />
              <span>{t("promptBar.dryRunToggle")}</span>
            </label>
          </div>
        </div>
      )}

      {localError && (
        <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {localError}
        </div>
      )}
    </section>
  );
}
