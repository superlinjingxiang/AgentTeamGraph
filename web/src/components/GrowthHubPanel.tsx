import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Eye,
  GitFork,
  KeyRound,
  Megaphone,
  Plus,
  RefreshCw,
  Send,
  Settings2,
  Sparkles,
  Star,
  Trash2,
} from "lucide-react";
import { api } from "../api";
import { useI18n } from "../i18n";
import type {
  ChannelAccountSummary,
  ChannelDeliveryMode,
  ChannelDraftPost,
  ChannelPlatform,
  ChannelPublishResult,
  DraftStatus,
  GrowthHubStateResponse,
  GrowthProject,
} from "../types";

type SubView = "projects" | "channels" | "composer";

const STATUS_BADGE: Record<DraftStatus, string> = {
  draft: "border-slate-700 bg-slate-800/80 text-slate-300",
  ready: "border-cyan-500/40 bg-cyan-500/15 text-cyan-200",
  published: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  failed: "border-rose-500/40 bg-rose-500/15 text-rose-200",
};

export function GrowthHubPanel() {
  const { locale } = useI18n();
  const zh = locale === "zh";

  const [state, setState] = useState<GrowthHubStateResponse | null>(null);
  const [subView, setSubView] = useState<SubView>("projects");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Project add/edit form
  const [showAddProject, setShowAddProject] = useState(false);
  const [projRepo, setProjRepo] = useState("");
  const [projName, setProjName] = useState("");
  const [projTaglineZh, setProjTaglineZh] = useState("");
  const [projTaglineEn, setProjTaglineEn] = useState("");
  const [projHighlights, setProjHighlights] = useState("");
  const [projTopics, setProjTopics] = useState("");
  const [projAudience, setProjAudience] = useState("");

  // Channel account config editor
  const [selectedChannelId, setSelectedChannelId] = useState<string | null>(null);
  const [chForm, setChForm] = useState<{
    channel_id: string;
    platform: ChannelPlatform;
    display_name: string;
    delivery_mode: ChannelDeliveryMode;
    enabled: boolean;
    account_handle: string;
    profile_url: string;
    submit_url: string;
    base_url: string;
    target_section: string;
    credential_ref: string;
    secret_value: string;
    default_tags: string;
    tone_notes: string;
  } | null>(null);

  // Composer state
  const [filterProjectId, setFilterProjectId] = useState<string>("all");
  const [selectedDraftId, setSelectedDraftId] = useState<string | null>(null);
  const [draftEdit, setDraftEdit] = useState<ChannelDraftPost | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [lastPublishResult, setLastPublishResult] = useState<ChannelPublishResult | null>(null);

  const loadState = useCallback(async () => {
    try {
      const res = await api.getGrowthState();
      setState(res);
      setError(null);
      if (!selectedChannelId && res.channels.length > 0) {
        setSelectedChannelId(res.channels[0].channel_id);
      }
      if (!selectedDraftId && res.drafts.length > 0) {
        setSelectedDraftId(res.drafts[0].draft_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load Growth Hub");
    }
  }, [selectedChannelId, selectedDraftId]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  // Sync channel form when selected channel changes
  useEffect(() => {
    if (!state || !selectedChannelId) return;
    const ch = state.channels.find((c) => c.channel_id === selectedChannelId);
    if (!ch) return;
    setChForm({
      channel_id: ch.channel_id,
      platform: ch.platform,
      display_name: ch.display_name,
      delivery_mode: ch.delivery_mode,
      enabled: ch.enabled,
      account_handle: ch.account_handle,
      profile_url: ch.profile_url,
      submit_url: ch.submit_url,
      base_url: ch.base_url,
      target_section: ch.target_section,
      credential_ref:
        ch.credential_ref_hint && ch.credential_ref_hint !== "local-vault"
          ? ch.credential_ref_hint
          : "",
      secret_value: "",
      default_tags: ch.default_tags.join(", "),
      tone_notes: ch.tone_notes,
    });
  }, [state, selectedChannelId]);

  // Sync draft editor when selected draft changes
  useEffect(() => {
    if (!state || !selectedDraftId) {
      setDraftEdit(null);
      return;
    }
    const found = state.drafts.find((d) => d.draft_id === selectedDraftId) ?? null;
    setDraftEdit(found ? { ...found } : null);
    setLastPublishResult(null);
  }, [state, selectedDraftId]);

  const filteredDrafts = useMemo(() => {
    if (!state) return [];
    if (filterProjectId === "all") return state.drafts;
    return state.drafts.filter((d) => d.project_id === filterProjectId);
  }, [state, filterProjectId]);

  const totalStars = useMemo(() => {
    if (!state) return 0;
    return Object.values(state.traffic).reduce((acc, t) => acc + (t.stars || 0), 0);
  }, [state]);

  const publishedCount = useMemo(
    () => (state ? state.drafts.filter((d) => d.status === "published").length : 0),
    [state],
  );

  const enabledChannelsCount = useMemo(
    () => (state ? state.channels.filter((c) => c.enabled).length : 0),
    [state],
  );

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1800);
    } catch {
      setError(zh ? "浏览器剪贴板写入失败，请手动复制" : "Clipboard copy failed");
    }
  };

  const handleImportGitHub = async () => {
    setBusy("import");
    setNotice(null);
    setError(null);
    try {
      const res = await api.importGitHubProjects(undefined, 15);
      await loadState();
      setNotice(
        zh
          ? `已从 GitHub 导入 ${res.imported_count} 个公开仓库。`
          : `Imported ${res.imported_count} public repo(s) from GitHub.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "GitHub import failed");
    } finally {
      setBusy(null);
    }
  };

  const handleSyncTraffic = async (projectId: string) => {
    setBusy(`traffic:${projectId}`);
    setError(null);
    try {
      await api.syncGrowthTraffic(projectId);
      await loadState();
      setNotice(zh ? `已同步 ${projectId} 的最新 GitHub Stars 与流量数据。` : `Synced traffic for ${projectId}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Traffic sync failed");
    } finally {
      setBusy(null);
    }
  };

  const handleSyncAllTraffic = async () => {
    if (!state) return;
    setBusy("traffic:all");
    setError(null);
    try {
      for (const proj of state.projects) {
        await api.syncGrowthTraffic(proj.project_id);
      }
      await loadState();
      setNotice(zh ? "已刷新全部项目的 GitHub 实时流量与 Stars。" : "Synced GitHub traffic for all projects.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Traffic sync failed");
    } finally {
      setBusy(null);
    }
  };

  const handleCreateProject = async () => {
    if (!projRepo.trim() || !projName.trim()) return;
    setBusy("save_project");
    setError(null);
    try {
      await api.upsertGrowthProject({
        repo_full_name: projRepo.trim(),
        display_name: projName.trim(),
        tagline_zh: projTaglineZh.trim(),
        tagline_en: projTaglineEn.trim(),
        highlights: projHighlights
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        topics: projTopics
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        target_audience: projAudience.trim(),
      });
      setShowAddProject(false);
      setProjRepo("");
      setProjName("");
      setProjTaglineZh("");
      setProjTaglineEn("");
      setProjHighlights("");
      setProjTopics("");
      setProjAudience("");
      await loadState();
      setNotice(zh ? "已保存推广项目。" : "Saved growth project.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save project");
    } finally {
      setBusy(null);
    }
  };

  const handleSaveChannel = async (clearSecret = false) => {
    if (!chForm) return;
    setBusy("save_channel");
    setError(null);
    try {
      const res = await api.upsertGrowthChannel({
        channel_id: chForm.channel_id,
        platform: chForm.platform,
        display_name: chForm.display_name,
        delivery_mode: chForm.delivery_mode,
        enabled: chForm.enabled,
        account_handle: chForm.account_handle,
        profile_url: chForm.profile_url,
        submit_url: chForm.submit_url,
        base_url: chForm.base_url,
        target_section: chForm.target_section,
        credential_ref: chForm.credential_ref.trim() || null,
        secret_value: clearSecret ? null : chForm.secret_value.trim() || null,
        clear_secret: clearSecret,
        default_tags: chForm.default_tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        tone_notes: chForm.tone_notes,
      });
      setSelectedChannelId(res.channel.channel_id);
      await loadState();
      setNotice(
        clearSecret
          ? zh
            ? `已清除 ${res.channel.display_name} 的本地凭据。`
            : `Cleared local secret for ${res.channel.display_name}.`
          : zh
            ? `已保存渠道账号配置「${res.channel.display_name}」（凭据已隔离保存在 .local/）。`
            : `Saved channel "${res.channel.display_name}" (credentials isolated in .local/).`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save channel");
    } finally {
      setBusy(null);
    }
  };

  const handleNewCustomChannel = () => {
    const cid = `custom-${Date.now().toString(36).slice(-4)}`;
    setSelectedChannelId(null);
    setChForm({
      channel_id: cid,
      platform: "discourse",
      display_name: zh ? "自定义开发者论坛" : "Custom Dev Forum",
      delivery_mode: "copilot_assist",
      enabled: true,
      account_handle: "",
      profile_url: "",
      submit_url: "",
      base_url: "",
      target_section: "",
      credential_ref: "",
      secret_value: "",
      default_tags: "open-source, ai-agents",
      tone_notes: "",
    });
  };

  const handleGenerateDrafts = async (projectId: string, overwrite = false) => {
    setBusy(`gen:${projectId}`);
    setError(null);
    try {
      const res = await api.generateGrowthDrafts(projectId, [], overwrite);
      await loadState();
      setFilterProjectId(projectId);
      setSubView("composer");
      if (res.drafts.length > 0) {
        setSelectedDraftId(res.drafts[0].draft_id);
      }
      setNotice(
        zh
          ? `已为 ${projectId} 生成 ${res.generated_count} 篇差异化渠道帖子草稿。`
          : `Generated ${res.generated_count} tailored channel draft(s) for ${projectId}.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Draft generation failed");
    } finally {
      setBusy(null);
    }
  };

  const handleSaveDraft = async (overrideStatus?: DraftStatus) => {
    if (!draftEdit) return;
    setBusy("save_draft");
    setError(null);
    try {
      const nextStatus = overrideStatus ?? draftEdit.status;
      const res = await api.upsertGrowthDraft({
        draft_id: draftEdit.draft_id,
        project_id: draftEdit.project_id,
        channel_id: draftEdit.channel_id,
        platform: draftEdit.platform,
        locale: draftEdit.locale,
        title: draftEdit.title,
        body_markdown: draftEdit.body_markdown,
        tags: draftEdit.tags,
        submit_url: draftEdit.submit_url,
        status: nextStatus,
        published_url: draftEdit.published_url,
        notes: draftEdit.notes,
      });
      setDraftEdit({ ...res.draft });
      await loadState();
      setNotice(
        nextStatus === "published"
          ? zh
            ? "已标记为「已发布」并记录帖子链接！"
            : "Marked as published and recorded live URL!"
          : zh
            ? "帖子草稿已保存。"
            : "Draft saved.",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save draft");
    } finally {
      setBusy(null);
    }
  };

  const handlePublishDraft = async (dryRun: boolean) => {
    if (!draftEdit) return;
    if (!dryRun) {
      const ok = window.confirm(
        zh
          ? `确认执行发布/就绪操作？\n标题：${draftEdit.title}\n渠道：${draftEdit.channel_id}`
          : `Confirm publish action?\nTitle: ${draftEdit.title}\nChannel: ${draftEdit.channel_id}`,
      );
      if (!ok) return;
    }
    setBusy(dryRun ? "dry_run" : "publish");
    setError(null);
    try {
      // Save latest edits first
      await api.upsertGrowthDraft({
        draft_id: draftEdit.draft_id,
        project_id: draftEdit.project_id,
        channel_id: draftEdit.channel_id,
        platform: draftEdit.platform,
        locale: draftEdit.locale,
        title: draftEdit.title,
        body_markdown: draftEdit.body_markdown,
        tags: draftEdit.tags,
        submit_url: draftEdit.submit_url,
        status: draftEdit.status,
        published_url: draftEdit.published_url,
        notes: draftEdit.notes,
      });
      const res = await api.publishGrowthDraft(draftEdit.draft_id, dryRun);
      setLastPublishResult(res.result);
      setDraftEdit({ ...res.draft });
      await loadState();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Publish action failed");
    } finally {
      setBusy(null);
    }
  };

  if (!state) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center text-xs text-slate-400">
        {zh ? "正在加载开源项目推广与渠道配置台..." : "Loading Growth Hub..."}
      </div>
    );
  }

  const activeChannelForDraft: ChannelAccountSummary | undefined = draftEdit
    ? state.channels.find((c) => c.channel_id === draftEdit.channel_id)
    : undefined;
  const catalogForDraft = draftEdit
    ? state.catalog.find((c) => c.platform === draftEdit.platform)
    : undefined;

  return (
    <div className="space-y-5">
      {/* Top Hero & Sub-Nav */}
      <div className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900/95 to-cyan-950/30 p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-400/40 bg-cyan-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-cyan-200">
                <Megaphone className="h-3.5 w-3.5" aria-hidden="true" />
                {zh ? "多项目开源推广控制面" : "Multi-Repo Growth Control Plane"}
              </span>
              <span className="rounded-full border border-slate-700 bg-slate-950/80 px-2.5 py-0.5 font-mono text-[10px] text-slate-400">
                .local/{state.state_file} · Secret Isolation
              </span>
            </div>
            <h2 className="mt-2 text-lg font-bold text-white">
              {zh
                ? "GitHub 收藏增长 · 多论坛账号配置与一源多稿发帖台"
                : "GitHub Star Growth · Channel Accounts & Multi-Forum Composer"}
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              {zh
                ? "集中推广你名下所有开源仓库：官方 API 渠道经审批直发，高风控社区（HN / Reddit / V2EX / Linux.do / 掘金 / 阮一峰周刊）用人机协同安全副驾，零明文密钥泄露。"
                : "Promote all your public GitHub repos from one hub: HITL official API publishing + anti-ban Copilot Assist for HN, Reddit, V2EX, Linux.do & newsletters."}
            </p>
          </div>

          <div className="grid grid-cols-3 gap-2.5 text-center">
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 px-3.5 py-2">
              <div className="text-[10px] text-slate-400">{zh ? "推广仓库" : "Repos"}</div>
              <div className="text-lg font-bold tabular-nums text-white">{state.projects.length}</div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 px-3.5 py-2">
              <div className="text-[10px] text-slate-400">{zh ? "累计 Stars" : "Total Stars"}</div>
              <div className="text-lg font-bold tabular-nums text-amber-300">{totalStars}</div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 px-3.5 py-2">
              <div className="text-[10px] text-slate-400">{zh ? "已发 / 草稿" : "Published / Drafts"}</div>
              <div className="text-lg font-bold tabular-nums text-emerald-300">
                {publishedCount}/{state.drafts.length}
              </div>
            </div>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3.5">
          <div className="flex flex-wrap gap-1.5">
            {(
              [
                {
                  id: "projects" as const,
                  label: zh ? `项目与流量 (${state.projects.length})` : `Projects & Traffic (${state.projects.length})`,
                  icon: <Star className="h-3.5 w-3.5" />,
                },
                {
                  id: "channels" as const,
                  label: zh
                    ? `渠道与账号配置 (${enabledChannelsCount}/${state.channels.length})`
                    : `Channel Accounts (${enabledChannelsCount}/${state.channels.length})`,
                  icon: <Settings2 className="h-3.5 w-3.5" />,
                },
                {
                  id: "composer" as const,
                  label: zh ? `多平台发帖工作台 (${state.drafts.length})` : `Launch Composer (${state.drafts.length})`,
                  icon: <Send className="h-3.5 w-3.5" />,
                },
              ]
            ).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setSubView(item.id)}
                className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
                  subView === item.id
                    ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-400/50"
                    : "bg-slate-950/70 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => void loadState()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950/80 px-3 py-1.5 text-xs text-slate-300 hover:border-slate-500 hover:text-white"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span>{zh ? "刷新" : "Refresh"}</span>
          </button>
        </div>
      </div>

      {notice && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-emerald-300 hover:text-white">
            ×
          </button>
        </div>
      )}
      {error && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-rose-300 hover:text-white">
            ×
          </button>
        </div>
      )}

      {/* ==================== SUBVIEW 1: PROJECTS & TRAFFIC ==================== */}
      {subView === "projects" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void handleImportGitHub()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500 px-3.5 py-2 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>
                {busy === "import"
                  ? zh
                    ? "正在扫描 GitHub 公开仓库..."
                    : "Importing..."
                  : zh
                    ? "从 GitHub 导入公开仓库"
                    : "Import Public GitHub Repos"}
              </span>
            </button>
            <button
              type="button"
              onClick={() => setShowAddProject((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:border-slate-500"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>{zh ? "手动添加仓库" : "Add Repository"}</span>
            </button>
            {state.projects.length > 0 && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void handleSyncAllTraffic()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3.5 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${busy === "traffic:all" ? "animate-spin" : ""}`} />
                <span>{zh ? "同步全部 GitHub 流量" : "Sync All Traffic"}</span>
              </button>
            )}
          </div>

          {showAddProject && (
            <div className="rounded-2xl border border-cyan-500/40 bg-slate-900/90 p-4 space-y-3">
              <div className="text-xs font-bold text-cyan-200">
                {zh ? "添加要推广的 GitHub 开源项目" : "Add Public GitHub Repository"}
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <input
                  value={projRepo}
                  onChange={(e) => setProjRepo(e.target.value)}
                  placeholder="owner/repo (e.g. superlinjingxiang/gamedev-kb)"
                  className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
                <input
                  value={projName}
                  onChange={(e) => setProjName(e.target.value)}
                  placeholder={zh ? "展示名称（如 GameDevKB）" : "Display Name"}
                  className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
                <input
                  value={projTaglineZh}
                  onChange={(e) => setProjTaglineZh(e.target.value)}
                  placeholder={zh ? "中文一句话卖点" : "Chinese Tagline"}
                  className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
                <input
                  value={projTaglineEn}
                  onChange={(e) => setProjTaglineEn(e.target.value)}
                  placeholder={zh ? "英文一句话卖点" : "English Tagline"}
                  className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
                <textarea
                  rows={3}
                  value={projHighlights}
                  onChange={(e) => setProjHighlights(e.target.value)}
                  placeholder={zh ? "核心亮点（每行一条）" : "Key highlights (one per line)"}
                  className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
                <div className="space-y-2">
                  <input
                    value={projTopics}
                    onChange={(e) => setProjTopics(e.target.value)}
                    placeholder="Topics: unity, unreal, mcp, ai-agents"
                    className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                  <input
                    value={projAudience}
                    onChange={(e) => setProjAudience(e.target.value)}
                    placeholder={zh ? "目标受众（如 Unity/Unreal 游戏开发者）" : "Target Audience"}
                    className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowAddProject(false)}
                  className="rounded-xl px-3 py-1.5 text-xs text-slate-400 hover:text-white"
                >
                  {zh ? "取消" : "Cancel"}
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void handleCreateProject()}
                  className="rounded-xl bg-emerald-500 px-4 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400"
                >
                  {zh ? "保存项目" : "Save Project"}
                </button>
              </div>
            </div>
          )}

          {state.projects.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/40 p-8 text-center text-xs text-slate-400">
              {zh
                ? "还没有配置要推广的 GitHub 仓库。点击上方「从 GitHub 导入公开仓库」或「手动添加仓库」开始。"
                : "No repositories configured yet. Click 'Import Public GitHub Repos' above to get started."}
            </div>
          ) : (
            <div className="grid gap-4 lg:grid-cols-2">
              {state.projects.map((proj: GrowthProject) => {
                const traffic = state.traffic[proj.project_id];
                const projDrafts = state.drafts.filter((d) => d.project_id === proj.project_id);
                const projPublished = projDrafts.filter((d) => d.status === "published").length;
                const effectiveTopics =
                  traffic && traffic.topics.length > 0 ? traffic.topics : proj.topics;

                return (
                  <div
                    key={proj.project_id}
                    className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <h3 className="text-base font-bold text-white">{proj.display_name}</h3>
                            <a
                              href={proj.repo_url || `https://github.com/${proj.repo_full_name}`}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-md bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300 hover:bg-slate-700"
                            >
                              <span>{proj.repo_full_name}</span>
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          </div>
                          <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
                            {zh ? proj.tagline_zh || proj.tagline_en : proj.tagline_en || proj.tagline_zh}
                          </p>
                        </div>
                        <button
                          type="button"
                          title={zh ? "移除项目" : "Remove"}
                          onClick={async () => {
                            await api.deleteGrowthProject(proj.project_id);
                            await loadState();
                          }}
                          className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-800 hover:text-rose-300"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      {/* GitHub Metrics Row */}
                      <div className="mt-4 grid grid-cols-4 gap-2">
                        <div className="rounded-xl border border-slate-800 bg-slate-950/75 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-slate-400">
                            <Star className="h-3 w-3 text-amber-400" />
                            <span>Stars</span>
                          </div>
                          <div className="mt-0.5 text-base font-bold tabular-nums text-amber-300">
                            {traffic ? traffic.stars : "—"}
                          </div>
                        </div>
                        <div className="rounded-xl border border-slate-800 bg-slate-950/75 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-slate-400">
                            <GitFork className="h-3 w-3 text-cyan-400" />
                            <span>Forks</span>
                          </div>
                          <div className="mt-0.5 text-base font-bold tabular-nums text-white">
                            {traffic ? traffic.forks : "—"}
                          </div>
                        </div>
                        <div className="rounded-xl border border-slate-800 bg-slate-950/75 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-slate-400">
                            <Eye className="h-3 w-3 text-emerald-400" />
                            <span>{zh ? "14天访客" : "14d Uniques"}</span>
                          </div>
                          <div className="mt-0.5 text-base font-bold tabular-nums text-emerald-300">
                            {traffic ? `${traffic.unique_visitors_14d}` : "—"}
                          </div>
                        </div>
                        <div className="rounded-xl border border-slate-800 bg-slate-950/75 p-2.5">
                          <div className="text-[10px] text-slate-400">{zh ? "已发帖" : "Posts"}</div>
                          <div className="mt-0.5 text-base font-bold tabular-nums text-cyan-200">
                            {projPublished}/{projDrafts.length}
                          </div>
                        </div>
                      </div>

                      {/* Topics & Conversion Health */}
                      <div className="mt-3 flex flex-wrap gap-1.5">
                        {effectiveTopics.length > 0 ? (
                          effectiveTopics.map((topic) => (
                            <span
                              key={topic}
                              className="rounded-md border border-slate-800 bg-slate-950/90 px-2 py-0.5 font-mono text-[10px] text-slate-300"
                            >
                              #{topic}
                            </span>
                          ))
                        ) : (
                          <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-200">
                            {zh
                              ? "⚠ GitHub Topics 为空，建议先补充标签提升搜索曝光"
                              : "⚠ Missing GitHub Topics — add tags to boost discovery"}
                          </span>
                        )}
                      </div>

                      {traffic && traffic.referrers.length > 0 && (
                        <div className="mt-3 rounded-xl border border-slate-800/80 bg-slate-950/60 p-2.5">
                          <div className="text-[10px] font-semibold text-slate-400">
                            {zh ? "最近 14 天来源渠道（Referrers）" : "14-Day Referrers"}
                          </div>
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {traffic.referrers.map((r) => (
                              <span
                                key={r.referrer}
                                className="rounded-md bg-slate-800/80 px-2 py-0.5 text-[10px] text-slate-200"
                              >
                                {r.referrer}: {r.uniques} ({r.count})
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-3">
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void handleGenerateDrafts(proj.project_id, false)}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500/20 px-3 py-1.5 text-xs font-semibold text-cyan-200 ring-1 ring-cyan-400/40 hover:bg-cyan-500/30 disabled:opacity-50"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        <span>{zh ? "生成多平台发帖草稿" : "Generate Channel Drafts"}</span>
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void handleSyncTraffic(proj.project_id)}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-300 hover:border-slate-500 hover:text-white disabled:opacity-50"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${busy === `traffic:${proj.project_id}` ? "animate-spin" : ""}`}
                        />
                        <span>{zh ? "同步数据" : "Sync"}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setFilterProjectId(proj.project_id);
                          setSubView("composer");
                        }}
                        className="ml-auto text-xs text-cyan-300 hover:underline"
                      >
                        {zh ? `查看草稿 (${projDrafts.length}) →` : `Open Drafts (${projDrafts.length}) →`}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* ==================== SUBVIEW 2: CHANNEL ACCOUNTS CONFIG ==================== */}
      {subView === "channels" && (
        <div className="grid gap-5 lg:grid-cols-12">
          <div className="space-y-2.5 lg:col-span-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-300">
                {zh ? "已配置论坛与分发渠道" : "Configured Forums & Channels"}
              </span>
              <button
                type="button"
                onClick={handleNewCustomChannel}
                className="inline-flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>{zh ? "新增渠道" : "Add Channel"}</span>
              </button>
            </div>

            <div className="space-y-2">
              {state.channels.map((ch) => {
                const selected = chForm?.channel_id === ch.channel_id;
                return (
                  <button
                    key={ch.channel_id}
                    type="button"
                    onClick={() => setSelectedChannelId(ch.channel_id)}
                    className={`w-full rounded-xl border p-3 text-left transition ${
                      selected
                        ? "border-cyan-400/60 bg-slate-800/90"
                        : "border-slate-800 bg-slate-900/70 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span
                          className={`h-2 w-2 rounded-full ${ch.enabled ? "bg-emerald-400" : "bg-slate-600"}`}
                        />
                        <span className="text-xs font-bold text-white">{ch.display_name}</span>
                      </div>
                      <span
                        className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                          ch.delivery_mode === "official_api"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-amber-500/15 text-amber-200"
                        }`}
                      >
                        {ch.delivery_mode === "official_api"
                          ? zh
                            ? "官方 API"
                            : "Official API"
                          : zh
                            ? "安全副驾"
                            : "Copilot"}
                      </span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                      <span>{ch.account_handle ? `@${ch.account_handle}` : zh ? "未填账号名" : "No handle"}</span>
                      {ch.target_section && <span>· {ch.target_section}</span>}
                      {ch.has_credential && (
                        <span className="inline-flex items-center gap-0.5 text-emerald-300">
                          <KeyRound className="h-3 w-3" />
                          {ch.credential_ref_hint || "vault"}
                        </span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="lg:col-span-7">
            {chForm ? (
              <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-bold text-white">
                      {zh ? "渠道账号与安全凭据配置" : "Channel Account & Secret Config"}
                    </h3>
                    <p className="mt-0.5 text-[11px] text-slate-400">
                      {zh
                        ? "所有账号配置与 API Key 均保存在 gitignored `.local/` 中，绝不写入公开仓库，接口也永不回传明文密钥。"
                        : "Stored strictly in gitignored `.local/`; raw tokens are never returned over HTTP or committed."}
                    </p>
                  </div>
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-200">
                    <input
                      type="checkbox"
                      checked={chForm.enabled}
                      onChange={(e) => setChForm({ ...chForm, enabled: e.target.checked })}
                      className="rounded border-slate-600"
                    />
                    <span>{zh ? "启用渠道" : "Enabled"}</span>
                  </label>
                </div>

                <div className="grid gap-3 md:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "平台类型" : "Platform"}
                    </label>
                    <select
                      value={chForm.platform}
                      onChange={(e) => {
                        const plat = e.target.value as ChannelPlatform;
                        const cat = state.catalog.find((c) => c.platform === plat);
                        setChForm({
                          ...chForm,
                          platform: plat,
                          delivery_mode: cat?.default_mode ?? chForm.delivery_mode,
                          submit_url: chForm.submit_url || cat?.submit_url || "",
                          base_url: chForm.base_url || cat?.default_base_url || "",
                        });
                      }}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    >
                      {state.catalog.map((cat) => (
                        <option key={cat.platform} value={cat.platform}>
                          {cat.display_name} ({cat.platform})
                        </option>
                      ))}
                      <option value="custom">Custom Forum</option>
                    </select>
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "渠道显示名" : "Display Name"}
                    </label>
                    <input
                      value={chForm.display_name}
                      onChange={(e) => setChForm({ ...chForm, display_name: e.target.value })}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "发布方式（防封策略）" : "Delivery Mode"}
                    </label>
                    <select
                      value={chForm.delivery_mode}
                      onChange={(e) =>
                        setChForm({ ...chForm, delivery_mode: e.target.value as ChannelDeliveryMode })
                      }
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    >
                      <option value="copilot_assist">
                        {zh ? "半自动安全副驾（推荐高风控论坛）" : "Copilot Assist (Anti-Ban Safe)"}
                      </option>
                      <option value="official_api">
                        {zh ? "官方 API 直发（Dev.to / Hashnode / Discourse / gh）" : "Official API Direct"}
                      </option>
                    </select>
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "账号用户名 / Handle" : "Account Handle / Username"}
                    </label>
                    <input
                      value={chForm.account_handle}
                      onChange={(e) => setChForm({ ...chForm, account_handle: e.target.value })}
                      placeholder={zh ? "如 superlinjingxiang" : "e.g. your_handle"}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "目标板块 / Subreddit / PublicationId" : "Target Section / Board / PubId"}
                    </label>
                    <input
                      value={chForm.target_section}
                      onChange={(e) => setChForm({ ...chForm, target_section: e.target.value })}
                      placeholder="e.g. r/LocalLLaMA / create / ruanyf/weekly"
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "个人主页 URL（可选）" : "Profile URL (optional)"}
                    </label>
                    <input
                      value={chForm.profile_url}
                      onChange={(e) => setChForm({ ...chForm, profile_url: e.target.value })}
                      placeholder="https://..."
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "发帖直达链接 (Submit URL)" : "Submit Page URL"}
                    </label>
                    <input
                      value={chForm.submit_url}
                      onChange={(e) => setChForm({ ...chForm, submit_url: e.target.value })}
                      placeholder="https://..."
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "官方 API Base URL（仅 API 模式）" : "API Base URL (API mode only)"}
                    </label>
                    <input
                      value={chForm.base_url}
                      onChange={(e) => setChForm({ ...chForm, base_url: e.target.value })}
                      placeholder="https://dev.to/api"
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>
                </div>

                {/* Isolated Secret Vault Section */}
                <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/15 p-3.5 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-200">
                      <KeyRound className="h-3.5 w-3.5" />
                      <span>{zh ? "API Key / Token 安全凭据（Layer-2 隔离）" : "API Key / Token (Layer-2 Isolated)"}</span>
                    </div>
                    {state.channels.find((c) => c.channel_id === chForm.channel_id)?.has_credential && (
                      <button
                        type="button"
                        onClick={() => void handleSaveChannel(true)}
                        className="text-[11px] text-rose-300 hover:underline"
                      >
                        {zh ? "清除已存凭据" : "Clear Secret"}
                      </button>
                    )}
                  </div>
                  <div className="grid gap-2.5 md:grid-cols-2">
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={chForm.secret_value}
                      onChange={(e) => setChForm({ ...chForm, secret_value: e.target.value })}
                      placeholder={
                        zh
                          ? "输入 API Key 存入 .local/secrets/（留空则保持原凭据）"
                          : "Paste API Key to store in .local/secrets/ (blank keeps current)"
                      }
                      className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                    <input
                      value={chForm.credential_ref}
                      onChange={(e) => setChForm({ ...chForm, credential_ref: e.target.value })}
                      placeholder="Or SecretRef: env:DEVTO_API_KEY"
                      className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-200"
                    />
                  </div>
                  {state.catalog.find((c) => c.platform === chForm.platform)?.credential_hint && (
                    <p className="text-[11px] text-slate-400">
                      {zh ? "获取方式：" : "Hint: "}
                      {state.catalog.find((c) => c.platform === chForm.platform)?.credential_hint}
                    </p>
                  )}
                </div>

                <div className="grid gap-3 md:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "默认标签（逗号分隔）" : "Default Tags (comma separated)"}
                    </label>
                    <input
                      value={chForm.default_tags}
                      onChange={(e) => setChForm({ ...chForm, default_tags: e.target.value })}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "社区规则与调性备注" : "Community Rules & Tone Notes"}
                    </label>
                    <input
                      value={chForm.tone_notes}
                      onChange={(e) => setChForm({ ...chForm, tone_notes: e.target.value })}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between border-t border-slate-800 pt-3">
                  <button
                    type="button"
                    onClick={async () => {
                      await api.deleteGrowthChannel(chForm.channel_id);
                      setSelectedChannelId(null);
                      setChForm(null);
                      await loadState();
                    }}
                    className="inline-flex items-center gap-1 text-xs text-rose-300 hover:text-rose-200"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>{zh ? "删除渠道" : "Delete"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => void handleSaveChannel(false)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    <span>{zh ? "保存渠道配置" : "Save Channel Config"}</span>
                  </button>
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-400">
                {zh ? "在左侧选择一个论坛渠道，或点击「新增渠道」。" : "Select a channel on the left."}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== SUBVIEW 3: MULTI-PLATFORM COMPOSER ==================== */}
      {subView === "composer" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setFilterProjectId("all")}
                className={`rounded-xl px-3 py-1.5 text-xs font-semibold ${
                  filterProjectId === "all"
                    ? "bg-slate-800 text-cyan-200"
                    : "text-slate-400 hover:bg-slate-900"
                }`}
              >
                {zh ? `全部项目 (${state.drafts.length})` : `All (${state.drafts.length})`}
              </button>
              {state.projects.map((p) => (
                <button
                  key={p.project_id}
                  type="button"
                  onClick={() => setFilterProjectId(p.project_id)}
                  className={`rounded-xl px-3 py-1.5 text-xs font-semibold ${
                    filterProjectId === p.project_id
                      ? "bg-slate-800 text-cyan-200"
                      : "text-slate-400 hover:bg-slate-900"
                  }`}
                >
                  {p.display_name} ({state.drafts.filter((d) => d.project_id === p.project_id).length})
                </button>
              ))}
            </div>

            {filterProjectId !== "all" && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void handleGenerateDrafts(filterProjectId, false)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-500/20 px-3 py-1.5 text-xs font-semibold text-cyan-200 ring-1 ring-cyan-400/40 hover:bg-cyan-500/30"
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>{zh ? "补齐缺失渠道草稿" : "Generate Missing Drafts"}</span>
              </button>
            )}
          </div>

          <div className="grid gap-5 lg:grid-cols-12">
            {/* Draft List */}
            <div className="space-y-2 lg:col-span-4">
              {filteredDrafts.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-400">
                  {zh
                    ? "当前项目还没有草稿。点击上方「补齐缺失渠道草稿」或回项目页一键生成。"
                    : "No drafts yet. Click Generate to create tailored forum posts."}
                </div>
              ) : (
                filteredDrafts.map((d) => {
                  const selected = draftEdit?.draft_id === d.draft_id;
                  const projNameLabel =
                    state.projects.find((p) => p.project_id === d.project_id)?.display_name ??
                    d.project_id;
                  return (
                    <button
                      key={d.draft_id}
                      type="button"
                      onClick={() => setSelectedDraftId(d.draft_id)}
                      className={`w-full rounded-xl border p-3 text-left transition ${
                        selected
                          ? "border-cyan-400/60 bg-slate-800/90"
                          : "border-slate-800 bg-slate-900/70 hover:border-slate-700"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[10px] font-semibold uppercase text-cyan-300">
                          {projNameLabel} · {d.platform}
                        </span>
                        <span
                          className={`rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${STATUS_BADGE[d.status]}`}
                        >
                          {d.status}
                        </span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-xs font-semibold text-white">
                        {d.title}
                      </div>
                    </button>
                  );
                })
              )}
            </div>

            {/* Draft Editor & Launch Actions */}
            <div className="lg:col-span-8">
              {draftEdit ? (
                <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="rounded-lg bg-slate-800 px-2.5 py-1 text-xs font-bold text-cyan-200">
                        {activeChannelForDraft?.display_name ?? draftEdit.platform}
                      </span>
                      <span
                        className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${STATUS_BADGE[draftEdit.status]}`}
                      >
                        {draftEdit.status}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => void copyText("title", draftEdit.title)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200 hover:border-cyan-400"
                      >
                        {copiedKey === "title" ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                        <span>{zh ? "复制标题" : "Copy Title"}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => void copyText("body", draftEdit.body_markdown)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200 hover:border-cyan-400"
                      >
                        {copiedKey === "body" ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                        <span>{zh ? "复制正文" : "Copy Body"}</span>
                      </button>
                      {(draftEdit.submit_url || activeChannelForDraft?.submit_url) && (
                        <a
                          href={draftEdit.submit_url || activeChannelForDraft?.submit_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 ring-1 ring-emerald-400/40 hover:bg-emerald-500/30"
                        >
                          <span>{zh ? "打开发帖页" : "Open Submit Page"}</span>
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  </div>

                  {catalogForDraft?.anti_ban_note && (
                    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
                      {catalogForDraft.anti_ban_note}
                    </div>
                  )}

                  <div>
                    <div className="mb-1 flex items-center justify-between text-[11px] text-slate-400">
                      <span>{zh ? "帖子标题" : "Post Title"}</span>
                      <span
                        className={
                          catalogForDraft && draftEdit.title.length > catalogForDraft.max_title_len
                            ? "text-rose-300"
                            : "text-slate-400"
                        }
                      >
                        {draftEdit.title.length}
                        {catalogForDraft ? ` / ${catalogForDraft.max_title_len}` : ""}
                      </span>
                    </div>
                    <input
                      value={draftEdit.title}
                      onChange={(e) => setDraftEdit({ ...draftEdit, title: e.target.value })}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-semibold text-white"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {zh ? "正文内容（Markdown）" : "Body (Markdown)"}
                    </label>
                    <textarea
                      rows={11}
                      value={draftEdit.body_markdown}
                      onChange={(e) => setDraftEdit({ ...draftEdit, body_markdown: e.target.value })}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100"
                    />
                  </div>

                  <div className="grid gap-3 md:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-[11px] text-slate-400">
                        {zh ? "标签（逗号分隔）" : "Tags"}
                      </label>
                      <input
                        value={draftEdit.tags.join(", ")}
                        onChange={(e) =>
                          setDraftEdit({
                            ...draftEdit,
                            tags: e.target.value
                              .split(",")
                              .map((s) => s.trim())
                              .filter(Boolean),
                          })
                        }
                        className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] text-slate-400">
                        {zh ? "发布后回填帖子链接（用于追踪转化）" : "Live Post URL (after publishing)"}
                      </label>
                      <input
                        value={draftEdit.published_url}
                        onChange={(e) => setDraftEdit({ ...draftEdit, published_url: e.target.value })}
                        placeholder="https://v2ex.com/t/... or https://news.ycombinator.com/item?id=..."
                        className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                      />
                    </div>
                  </div>

                  {lastPublishResult && (
                    <div
                      className={`rounded-xl border px-3.5 py-2.5 text-xs ${
                        lastPublishResult.ok
                          ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                          : "border-rose-500/40 bg-rose-500/10 text-rose-200"
                      }`}
                    >
                      <div className="font-semibold">{lastPublishResult.summary}</div>
                      {lastPublishResult.published_url && (
                        <a
                          href={lastPublishResult.published_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-1 inline-flex items-center gap-1 underline"
                        >
                          {lastPublishResult.published_url}
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-3">
                    <button
                      type="button"
                      onClick={async () => {
                        await api.deleteGrowthDraft(draftEdit.draft_id);
                        setSelectedDraftId(null);
                        await loadState();
                      }}
                      className="inline-flex items-center gap-1 text-xs text-rose-300 hover:text-rose-200"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      <span>{zh ? "删除草稿" : "Delete"}</span>
                    </button>

                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void handleSaveDraft()}
                        className="rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:border-slate-500"
                      >
                        {zh ? "保存草稿" : "Save"}
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void handlePublishDraft(true)}
                        className="rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-3.5 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/20"
                      >
                        {zh ? "校验预览 (Dry-Run)" : "Dry-Run Preview"}
                      </button>
                      {activeChannelForDraft?.delivery_mode === "official_api" ? (
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handlePublishDraft(false)}
                          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400"
                        >
                          <Send className="h-3.5 w-3.5" />
                          <span>{zh ? "通过官方 API 发布" : "Publish via Official API"}</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handleSaveDraft("published")}
                          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          <span>{zh ? "标记为已发布" : "Mark Published"}</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-400">
                  {zh ? "在左侧选择一篇帖子草稿即可编辑、一键复制或发布。" : "Select a draft on the left."}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
