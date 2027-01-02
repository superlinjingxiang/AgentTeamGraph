import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

export type Locale = "zh" | "en";

const LOCALE_STORAGE_KEY = "atg_ui_locale_v1";

const ZH_DICT = {
  // Global / Header / Tabs
  "app.connecting": "正在连接 AgentTeamGraph 引擎...",
  "app.errorPrefix": "错误：{message}",
  "app.close": "关闭",
  "app.headerSubtitle": "多智能体执行控制面 · {ready}/{total} 外部集成已就绪",
  "app.navAria": "主导航",
  "app.langGroupAria": "语言切换 / Language",
  "app.portfolioMode": "副业模式",
  "app.portfolioModeTitle": "显示或隐藏 Solo-Founder 副业预设页面（组合概览 / 营收台账 / 简报）",
  "tab.live": "实时动态",
  "tab.missions": "任务与组织树",
  "tab.evolution": "进化实验",
  "tab.growth": "开源推广",
  "tab.approvals": "人工审批",
  "tab.overview": "组合概览",
  "tab.warroom": "作战室",
  "tab.revenue": "营收台账",
  "tab.brief": "简报",
  "missions.sidebarTitle": "任务列表 ({count})",
  "missions.refreshTitle": "刷新任务列表",
  "missions.empty": "还没有持久化任务。使用上方 Mission Prompt Bar 创建第一个分层任务。",
  "missions.wsCount": "{count} 个工作区",
  "missions.maxRounds": "最多 {count} 轮",
  "approvals.waitingTitle": "等待人工审批的任务（{count}）",
  "approvals.reviewAction": "去审批",
  "brief.title": "最新执行简报",
  "brief.empty": "尚未生成执行简报，请先运行 CEO Plan。",

  // Activity Phases (9)
  "phase.coding": "编码中",
  "phase.testing": "测试中",
  "phase.researching": "调研中",
  "phase.browsing": "巡检中",
  "phase.reviewing": "评审中",
  "phase.planning": "规划中",
  "phase.waiting": "等待中",
  "phase.idle": "空闲",
  "phase.error": "异常",

  // Agent Visual Kinds
  "agentKind.antigravity": "Antigravity",
  "agentKind.codex": "Codex",
  "agentKind.browser": "浏览器子代理",
  "agentKind.research": "调研子代理",
  "agentKind.review": "评审子代理",
  "agentKind.coder": "编码子代理",
  "agentKind.image": "视觉子代理",
  "agentKind.deep_agent": "深度主管 Agent",
  "agentKind.subagent": "子代理",

  // Work Fallbacks
  "work.awaitingTask": "等待任务分配",

  // LiveActivityPanel
  "live.title": "Agent 团队实时工作看板",
  "live.subtitle":
    "默认仅聚焦正在工作的 Antigravity 与 Codex Agent——一眼看清当前阶段、实时任务、涉及文件、思路与子代理协作。",
  "live.managedBannerTitle": "ATG 托管任务团队",
  "live.managedBannerDesc": "{missions} 个托管任务 · {agents} 个编排节点（{cli} 个本地 CLI）",
  "live.managedPendingHitl": "{count} 项待审批",
  "live.managedLatest": "最近：{title}",
  "live.managedOpenTree": "查看组织树",
  "live.activeBadge": "{count} 活跃",
  "live.subagentBadge": "{count} 子代理",
  "live.viewGroupAria": "看板视图模式",
  "live.viewDeck": "牌桌看板",
  "live.viewSplit": "分栏列表",
  "live.view3d": "3D 星图",
  "live.pause": "暂停",
  "live.resume": "恢复",
  "live.refresh": "刷新",
  "live.scopeGroupAria": "会话显示范围",
  "live.scopeActive": "仅看活跃",
  "live.scopeAll": "全部会话",
  "live.sourceGroupAria": "来源过滤",
  "live.sourceAll": "全部来源",
  "live.searchLabel": "搜索任务、文件、思路、工作区或模型",
  "live.searchPlaceholder": "搜索当前任务、文件、思路、工作区...",
  "live.clearSearch": "清空搜索",
  "live.srStatus":
    "当前已观测 {total} 个 Agent 会话，其中 {active} 个活跃，{subagents} 个子代理。当前显示模式：{scope}。",
  "live.inspectorSectionLabel": "选中 Agent 工作状态透视（实时同步）",
  "live.inspectorLoading": "正在读取 Agent 实时工作状态...",
  "live.inspectorEmpty": "点击任意 Agent 卡牌或子代理，查看它的当前阶段、涉及文件、进度与动作流。",
  "live.inspectorClose": "收起详情面板",
  "live.backToParent": "返回父 Agent：{name}",
  "live.activeFilesTitle": "当前涉及文件与目标",
  "live.progressTitle": "实时进度",
  "live.progressShort": "进度",
  "live.currentActionPrefix": "当前动作：",
  "live.latestToolAction": "最近工具动作",
  "live.noSteps": "当前 Agent 暂无结构化步骤清单。",
  "live.thoughtsTitle": "当前思路",
  "live.thoughtCount": "{count} 条记录",
  "live.noThoughts": "该 Agent 尚未输出推理摘要或执行旁白（Codex commentary / Antigravity thinking）。",
  "live.subagentsTitle": "协作子代理 ({count})",
  "live.subagentReady": "子代理已就绪",
  "live.timelineTitle": "团队工作动作流 ({count})",
  "live.timelineFilterAria": "动作流筛选",
  "live.filterWork": "动作与思路",
  "live.filterTool": "工具",
  "live.filterThought": "思路",
  "live.filterError": "错误",
  "live.filterMessage": "对话",
  "live.filterAll": "全部",
  "live.sortNewest": "最新在前",
  "live.sortOldest": "按时间正序",
  "live.timelineEmpty": "当前筛选条件下没有工作动作记录。可点击「全部」或「对话」查看完整会话记录。",
  "live.eventError": "异常",
  "live.eventThought": "思路",
  "live.eventUser": "指令",
  "live.eventTool": "工具",
  "live.eventSystem": "子代理",
  "live.eventAssistant": "输出",
  "live.loadingHeading": "正在同步实时 Agent 状态...",
  "live.loadingSub": "正在读取本地 Antigravity 与 Codex 的活跃工作栈，请稍候。",
  "live.emptyActiveHeading": "当前暂无活跃中的 Agent",
  "live.emptyActiveSub": "Antigravity 或 Codex 开始执行任务后，会自动实时出现在此视图。",
  "live.observedRecent": "当前已观测到 {count} 个近期会话。",
  "live.viewRecentBtn": "查看近期会话 ({count})",
  "live.switchAllBtn": "切换到全部会话",
  "live.emptyFilteredHeading": "没有匹配当前筛选条件的 Agent",
  "live.emptyFilteredSub": "请调整搜索关键词、来源过滤器或切换显示范围。",
  "live.resetFiltersBtn": "重置筛选",

  // StacklandsBoard
  "board.ariaLabel": "Agent 牌桌看板",
  "board.pillLoading": "正在同步实时 Agent 状态...",
  "board.pillActiveOnly": "活跃牌桌：{active} 叠运行中",
  "board.pillAll": "牌桌：{active} 叠运行中 · 共 {total} 叠卡牌",
  "board.hint": "（Ctrl+滚轮缩放 · 拖桌布平移 · 拖卡头摆牌）",
  "board.zoomGroupAria": "牌桌缩放控制",
  "board.zoomOutAria": "缩小牌桌",
  "board.zoomOutTitle": "缩小 (-)",
  "board.zoomResetAria": "当前缩放 {pct}%，点击重置为 100% 与默认视角",
  "board.zoomResetTitle": "点击重置缩放为 100% 并回到原点 (0)",
  "board.zoomInAria": "放大牌桌",
  "board.zoomInTitle": "放大 (+)",
  "board.fit": "适应",
  "board.fitAria": "适应屏幕显示全部卡牌",
  "board.fitTitle": "自动缩放并居中显示全部卡牌",
  "board.expandAll": "展开全部子卡",
  "board.compactStacks": "紧凑堆叠",
  "board.tidyTable": "整理牌桌",
  "board.progressAria": "{label} 执行进度",
  "board.running": "执行中",
  "board.done": "已完成",
  "board.dragHandleAria": "{label} 卡牌拖动句柄：按住拖动或用方向键移动卡牌，按 R 复位，按回车查看详情",
  "board.dragHandleTitle": "按住拖动整叠卡牌，或聚焦后用方向键微调位置（R 键复位）",
  "board.reset": "复位",
  "board.resetCardAria": "复位 {label} 卡牌位置",
  "board.resetCardTitle": "复位这张卡牌的位置",
  "board.thoughtLabel": "当前思路",
  "board.toolCallsTitle": "工具调用次数",
  "board.stackCount": "叠 {count}",
  "board.errorCount": "异常 {count}",
  "board.expand": "展开",
  "board.expandDetails": "展开详情",
  "board.collapse": "收起",
  "board.loadingSub": "正在读取本地 Antigravity 与 Codex 的活跃工作栈、任务进度与子代理协作。",
  "board.emptyIdleHeading": "牌桌当前空闲 — 暂无活跃中的 Agent",
  "board.emptyIdleSub": "Antigravity 或 Codex 开始执行任务后，卡牌会自动落到牌桌上并实时同步进度。",
  "board.emptyFilteredSub": "当前搜索词、来源过滤或活跃范围内暂无可显示的 Agent 卡牌。",
  "board.viewportAria":
    "可缩放和平移的牌桌画布：按加号或减号缩放，按 0 重置视角，按住空白桌布拖动平移",
  "board.historyDeck": "历史牌堆（{count} 张归档卡牌）",

  // AgentTopology3D
  "topo.webglFallback": "当前环境暂不支持 WebGL（{error}），可切换至「牌桌看板」查看全部实时会话。",
  "topo.legendTitle": "三层层级：",
  "topo.legendDesc": "顶层 HUB → 中层主 Agent（左青 Antigravity / 右琥珀 Codex）→ 正下方紫红子代理",
  "topo.reducedMotion": "减少动态",
  "topo.autoOrbit": "自动公转",
  "topo.pausedOrbit": "已定格",
  "topo.resetView": "重置视角",
  "topo.subCountShort": "{count}子",
  "topo.progress": "进度 {done}/{total}",
  "topo.createdBy": "归属父 Agent：",
  "topo.spawnedSubagents": "派生 {count} 个子代理：",

  // MissionPromptBar
  "promptBar.title": "任务指令栏",
  "promptBar.subtitle": "编译 Prompt 与本地工作区为受限分层 Agent 组织树 · 默认 Fail-Closed HITL",
  "promptBar.advanced": "高级参数",
  "promptBar.promptLabel": "任务目标 Prompt",
  "promptBar.promptPlaceholder":
    "例如：作为工程 VP，组织 3 层架构/安全/测试/发布团队审计指定仓库并给出优先整改工单。",
  "promptBar.pathPlaceholder": "添加本地工作区路径（回车确认，如 D:\\path\\to\\repo）",
  "promptBar.addPath": "添加",
  "promptBar.presetLabel": "领域预设",
  "promptBar.customPreset": "自定义（仅初始化 L0 顶层节点）",
  "promptBar.presetAgents": "{count} 个 Agent",
  "promptBar.initMission": "初始化任务",
  "promptBar.initAndRun": "初始化并运行",
  "promptBar.execRoleLabel": "顶层角色（可选覆盖）",
  "promptBar.maxRoundsLabel": "最大轮次 (1–20)",
  "promptBar.dryRunToggle": "初始化并运行时使用 Dry Run（安全预览）",
  "promptBar.emptyError": "请输入任务目标 Prompt。",

  // MissionWorkspace
  "workspace.emptyTitle": "暂无选中的任务",
  "workspace.emptyDesc":
    "在上方任务指令栏输入目标并选择预设（例如 deep_engineering_team）即可编译并查看实时 L0 → L1 → L2 Agent 组织树。",
  "workspace.autoRefresh": "自动刷新：{state}",
  "workspace.runMission": "运行任务",
  "workspace.tabTree": "组织树",
  "workspace.tabRounds": "轮次与裁决",
  "workspace.tabFeedbacks": "反馈与产物",
  "workspace.tabReport": "Markdown 报告",
  "workspace.hitlTitle": "HITL 审批闸门已挂起（{spawns} 个派生申请 · {orders} 个工单）",
  "workspace.hitlDefaultPrompt": "未显式批准项默认 REJECT（fail-closed）。",
  "workspace.hitlSubmit": "提交决定并继续",
  "workspace.hitlResuming": "恢复中...",
  "workspace.hitlRejectAll": "全部拒绝",
  "workspace.approve": "批准",
  "workspace.reject": "拒绝",
  "workspace.loading": "正在加载任务组织树与报告...",
  "workspace.openBlockers": "待解决阻塞项 ({count})",
  "workspace.noRounds": "尚未产生轮次评估记录，点击「运行任务」执行有界自主反馈闭环。",
  "workspace.roundLabel": "第 {index} 轮",
  "workspace.completed": "已完成：",
  "workspace.remainingGaps": "剩余缺口：",
  "workspace.artifacts": "已生成产物",
  "workspace.noFeedbacks": "暂无子 Agent 任务反馈记录。",
  "workspace.noFeedbackItem": "尚无回传反馈。",
  "workspace.noReport": "暂无 Markdown 报告，请先执行运行任务。",

  // AgentTreePanel
  "tree.empty": "当前任务还没有托管 Agent 节点。",
  "tree.managedNodes": "托管节点：{count}",
  "tree.l2Profiles": "L2 子代理画像：{count}",
  "tree.l2Members": "{count} 个 L2 成员",
  "tree.directChildren": "{count} 个直属",
  "tree.selectHint": "点击左侧任意节点查看权限、Prompt 与操作。",
  "tree.riskCeiling": "风险上限",
  "tree.execMode": "执行模式",
  "tree.modelTimeout": "模型档位 / 超时",
  "tree.quickjsContext": "QuickJS / 上下文",
  "tree.allowedAdapters": "允许的适配器",
  "tree.none": "无",
  "tree.scopedPaths": "受限路径范围",
  "tree.systemPrompt": "系统提示词",
  "tree.terminationReason": "终止原因：",
  "tree.spawnChild": "派生子节点",
  "tree.terminate": "终止节点",
  "tree.spawnHeader": "在 {name} 下派生子节点（自动受父节点权限衰减约束）",
  "tree.cancel": "取消",
  "tree.submitSpawn": "提交派生",
  "tree.confirmTerminate": "确认终止 {name}？",
  "tree.cascadeLabel": "级联终止全部下属子节点（cascade）",
  "tree.confirmTerminateBtn": "确认终止",
  "tree.validationMissing": "请填写子 Agent 的 Name、Role 和 System Prompt。",
  "tree.spawnHitlNotice":
    "已创建为 PROPOSED：该 Agent 具备写权限，运行任务后会在 HITL 审批闸门等待人工放行。",
  "tree.spawnActiveNotice": "只读子 Agent 已通过 PolicyEngine 校验并立即激活为 IDLE。",
  "tree.terminatedNotice": "已终止选中 Agent。",

  // IntegrationsPanel
  "integrations.title": "Layer-2 外部集成",
  "integrations.onBadge": "{ready}/{total} 已启用",
  "integrations.empty": "未检测到外部集成配置。",
} as const;

export type I18nKey = keyof typeof ZH_DICT;

const EN_DICT: Record<I18nKey, string> = {
  // Global / Header / Tabs
  "app.connecting": "Connecting to AgentTeamGraph Engine...",
  "app.errorPrefix": "Error: {message}",
  "app.close": "Dismiss",
  "app.headerSubtitle": "Executive Control Plane · {ready}/{total} integrations ready",
  "app.navAria": "Primary Navigation",
  "app.langGroupAria": "Language / 语言",
  "app.portfolioMode": "Portfolio",
  "app.portfolioModeTitle": "Show or hide Solo-Founder portfolio preset tabs (Overview / Revenue / Brief)",
  "tab.live": "Live Activity",
  "tab.missions": "Missions & Tree",
  "tab.evolution": "Evolution",
  "tab.growth": "Growth Hub",
  "tab.approvals": "HITL Approvals",
  "tab.overview": "Portfolio",
  "tab.warroom": "War Room",
  "tab.revenue": "Revenue",
  "tab.brief": "Brief",
  "missions.sidebarTitle": "Missions ({count})",
  "missions.refreshTitle": "Refresh missions",
  "missions.empty": "No persisted missions yet. Use Mission Prompt Bar above to create your first tree.",
  "missions.wsCount": "{count} ws",
  "missions.maxRounds": "max {count}r",
  "approvals.waitingTitle": "Missions Awaiting HITL Approval ({count})",
  "approvals.reviewAction": "Review",
  "brief.title": "Latest Executive Brief",
  "brief.empty": "No executive brief generated yet. Run CEO Plan first.",

  // Activity Phases (9)
  "phase.coding": "Coding",
  "phase.testing": "Testing",
  "phase.researching": "Researching",
  "phase.browsing": "Browsing",
  "phase.reviewing": "Reviewing",
  "phase.planning": "Planning",
  "phase.waiting": "Waiting",
  "phase.idle": "Idle",
  "phase.error": "Error",

  // Agent Visual Kinds
  "agentKind.antigravity": "Antigravity",
  "agentKind.codex": "Codex",
  "agentKind.browser": "Browser Agent",
  "agentKind.research": "Research Agent",
  "agentKind.review": "Review Agent",
  "agentKind.coder": "Coder Agent",
  "agentKind.image": "Image Agent",
  "agentKind.deep_agent": "Deep Agent Lead",
  "agentKind.subagent": "Subagent",

  // Work Fallbacks
  "work.awaitingTask": "Awaiting task",

  // LiveActivityPanel
  "live.title": "Live Agent Team Board",
  "live.subtitle":
    "Focused on active Antigravity & Codex agents by default — inspect current phase, active task, touched files, thoughts, and subagent stacks at a glance.",
  "live.managedBannerTitle": "ATG Managed Teams",
  "live.managedBannerDesc": "{missions} mission(s) · {agents} managed agent(s) ({cli} local CLI)",
  "live.managedPendingHitl": "{count} HITL pending",
  "live.managedLatest": "Latest: {title}",
  "live.managedOpenTree": "Open Org Tree",
  "live.activeBadge": "{count} Active",
  "live.subagentBadge": "{count} Subagents",
  "live.viewGroupAria": "Board view mode",
  "live.viewDeck": "Tabletop",
  "live.viewSplit": "Split List",
  "live.view3d": "3D Map",
  "live.pause": "Pause",
  "live.resume": "Resume",
  "live.refresh": "Refresh",
  "live.scopeGroupAria": "Session visibility scope",
  "live.scopeActive": "Active Only",
  "live.scopeAll": "All Sessions",
  "live.sourceGroupAria": "Source filter",
  "live.sourceAll": "All Sources",
  "live.searchLabel": "Search active tasks, files, thoughts, workspace, or model",
  "live.searchPlaceholder": "Search tasks, files, thoughts, workspace...",
  "live.clearSearch": "Clear search",
  "live.srStatus":
    "Observing {total} agent sessions, {active} active, {subagents} subagents. Scope: {scope}.",
  "live.inspectorSectionLabel": "Selected Agent Work Inspector (Live Sync)",
  "live.inspectorLoading": "Loading live agent work state...",
  "live.inspectorEmpty":
    "Select any agent card or subagent to inspect its phase, touched files, progress, and live activity stream.",
  "live.inspectorClose": "Collapse inspector panel",
  "live.backToParent": "Back to parent: {name}",
  "live.activeFilesTitle": "Active Files & Targets",
  "live.progressTitle": "Progress",
  "live.progressShort": "Progress",
  "live.currentActionPrefix": "Current action: ",
  "live.latestToolAction": "Latest tool action",
  "live.noSteps": "No structured step checklist reported yet.",
  "live.thoughtsTitle": "Thoughts",
  "live.thoughtCount": "{count} entries",
  "live.noThoughts":
    "No reasoning summary or commentary recorded yet (Codex commentary / Antigravity thinking).",
  "live.subagentsTitle": "Subagents ({count})",
  "live.subagentReady": "Subagent ready",
  "live.timelineTitle": "Team Activity Stream ({count})",
  "live.timelineFilterAria": "Filter activity stream",
  "live.filterWork": "Work & Thoughts",
  "live.filterTool": "Tools",
  "live.filterThought": "Thoughts",
  "live.filterError": "Errors",
  "live.filterMessage": "Chat",
  "live.filterAll": "All",
  "live.sortNewest": "Newest First",
  "live.sortOldest": "Oldest First",
  "live.timelineEmpty":
    "No work events match this filter. Switch to All or Chat to view the full transcript.",
  "live.eventError": "Error",
  "live.eventThought": "Thought",
  "live.eventUser": "Prompt",
  "live.eventTool": "Tool",
  "live.eventSystem": "Subagent",
  "live.eventAssistant": "Output",
  "live.loadingHeading": "Syncing live agent status...",
  "live.loadingSub": "Scanning local Antigravity & Codex active stacks. Please wait.",
  "live.emptyActiveHeading": "No active agents right now",
  "live.emptyActiveSub":
    "When Antigravity or Codex starts working, live cards appear here automatically.",
  "live.observedRecent": "{count} recent sessions observed.",
  "live.viewRecentBtn": "View Recent Sessions ({count})",
  "live.switchAllBtn": "Show All Sessions",
  "live.emptyFilteredHeading": "No agents match current filters",
  "live.emptyFilteredSub": "Adjust your search query, source filter, or visibility scope.",
  "live.resetFiltersBtn": "Reset Filters",

  // StacklandsBoard
  "board.ariaLabel": "Agent Tabletop Board",
  "board.pillLoading": "Syncing live agent status...",
  "board.pillActiveOnly": "Active Table: {active} running",
  "board.pillAll": "Table: {active} running · {total} stacks",
  "board.hint": "(Ctrl+wheel zoom · Drag felt to pan · Drag header to move)",
  "board.zoomGroupAria": "Tabletop zoom controls",
  "board.zoomOutAria": "Zoom out tabletop",
  "board.zoomOutTitle": "Zoom out (-)",
  "board.zoomResetAria": "Current zoom {pct}%, click to reset to 100%",
  "board.zoomResetTitle": "Reset zoom to 100% and pan to origin (0)",
  "board.zoomInAria": "Zoom in tabletop",
  "board.zoomInTitle": "Zoom in (+)",
  "board.fit": "Fit",
  "board.fitAria": "Fit all stacks into view",
  "board.fitTitle": "Auto-zoom and center all visible stacks",
  "board.expandAll": "Expand Subagents",
  "board.compactStacks": "Compact Stacks",
  "board.tidyTable": "Tidy Table",
  "board.progressAria": "{label} progress",
  "board.running": "Running",
  "board.done": "Done",
  "board.dragHandleAria":
    "{label} card drag handle: drag or use arrow keys to move, press R to reset, Enter to inspect",
  "board.dragHandleTitle": "Drag stack on tabletop, or focus and use arrow keys (R to reset)",
  "board.reset": "Reset",
  "board.resetCardAria": "Reset {label} card position",
  "board.resetCardTitle": "Reset this stack position",
  "board.thoughtLabel": "Thought",
  "board.toolCallsTitle": "Tool calls",
  "board.stackCount": "Stack {count}",
  "board.errorCount": "{count} err",
  "board.expand": "Expand",
  "board.expandDetails": "Details",
  "board.collapse": "Collapse",
  "board.loadingSub":
    "Reading local Antigravity & Codex active stacks, task progress, and subagent teams.",
  "board.emptyIdleHeading": "Tabletop Idle — No Active Agents",
  "board.emptyIdleSub":
    "Once Antigravity or Codex begins executing tasks, cards land on the felt tabletop in real time.",
  "board.emptyFilteredSub": "No cards match the current search, source filter, or scope.",
  "board.viewportAria":
    "Zoomable and pannable tabletop canvas: press + or - to zoom, 0 to reset view, drag empty felt to pan",
  "board.historyDeck": "History Deck ({count} archived)",

  // AgentTopology3D
  "topo.webglFallback":
    "WebGL is unavailable ({error}). Switch to Tabletop view to inspect live sessions.",
  "topo.legendTitle": "3-Tier Hierarchy: ",
  "topo.legendDesc":
    "Top HUB → Root Agents (Cyan Antigravity / Amber Codex) → Subagents directly below",
  "topo.reducedMotion": "Reduced Motion",
  "topo.autoOrbit": "Auto-Orbit",
  "topo.pausedOrbit": "Paused",
  "topo.resetView": "Reset View",
  "topo.subCountShort": "{count} sub",
  "topo.progress": "Progress {done}/{total}",
  "topo.createdBy": "Created by: ",
  "topo.spawnedSubagents": "Spawned {count} subagents: ",

  // MissionPromptBar
  "promptBar.title": "Mission Prompt Bar",
  "promptBar.subtitle":
    "Compile prompt & local workspaces into a bounded agent tree · Fail-Closed HITL by default",
  "promptBar.advanced": "Advanced",
  "promptBar.promptLabel": "Mission Prompt",
  "promptBar.promptPlaceholder":
    "Example: As VP of Engineering, organize a 3-tier architecture/security/QA team to audit the repo and produce prioritized work orders.",
  "promptBar.pathPlaceholder": "Add local workspace path (Enter to confirm, e.g. D:\\path\\to\\repo)",
  "promptBar.addPath": "Add",
  "promptBar.presetLabel": "Domain Preset",
  "promptBar.customPreset": "Custom (Initialize L0 Root Only)",
  "promptBar.presetAgents": "{count} agents",
  "promptBar.initMission": "Init Mission",
  "promptBar.initAndRun": "Init & Run",
  "promptBar.execRoleLabel": "Executive Role (Optional Override)",
  "promptBar.maxRoundsLabel": "Max Rounds (1–20)",
  "promptBar.dryRunToggle": "Use Dry Run for Init & Run (Safe Preview)",
  "promptBar.emptyError": "Please enter a Mission Prompt.",

  // MissionWorkspace
  "workspace.emptyTitle": "No Mission Selected",
  "workspace.emptyDesc":
    "Enter a goal in Mission Prompt Bar above and choose a preset (e.g. deep_engineering_team) to inspect the live L0 → L1 → L2 agent org tree.",
  "workspace.autoRefresh": "Auto Refresh: {state}",
  "workspace.runMission": "Run Mission",
  "workspace.tabTree": "Org Tree",
  "workspace.tabRounds": "Rounds & Verdicts",
  "workspace.tabFeedbacks": "Feedbacks & Artifacts",
  "workspace.tabReport": "Markdown Report",
  "workspace.hitlTitle":
    "HITL Approval Gate Paused ({spawns} spawn requests · {orders} work orders)",
  "workspace.hitlDefaultPrompt": "Unapproved items default to REJECT (fail-closed).",
  "workspace.hitlSubmit": "Submit Decisions & Resume",
  "workspace.hitlResuming": "Resuming...",
  "workspace.hitlRejectAll": "Reject All",
  "workspace.approve": "Approve",
  "workspace.reject": "Reject",
  "workspace.loading": "Loading mission org tree & report...",
  "workspace.openBlockers": "Open Blockers ({count})",
  "workspace.noRounds":
    "No evaluation rounds yet. Click \"Run Mission\" to execute a bounded feedback loop.",
  "workspace.roundLabel": "Round {index}",
  "workspace.completed": "Completed: ",
  "workspace.remainingGaps": "Remaining Gaps: ",
  "workspace.artifacts": "Generated Artifacts",
  "workspace.noFeedbacks": "No subagent assignment feedbacks yet.",
  "workspace.noFeedbackItem": "No feedback reported yet.",
  "workspace.noReport": "No Markdown report yet. Run the mission first.",

  // AgentTreePanel
  "tree.empty": "No managed agents in this mission yet.",
  "tree.managedNodes": "Managed Nodes: {count}",
  "tree.l2Profiles": "L2 SubAgentProfiles: {count}",
  "tree.l2Members": "{count} L2 members",
  "tree.directChildren": "{count} direct",
  "tree.selectHint": "Click any node on the left to inspect permissions, prompt, and actions.",
  "tree.riskCeiling": "Risk Ceiling",
  "tree.execMode": "Execution Mode",
  "tree.modelTimeout": "Model Tier / Timeout",
  "tree.quickjsContext": "QuickJS / Context",
  "tree.allowedAdapters": "Allowed Adapters",
  "tree.none": "None",
  "tree.scopedPaths": "Scoped Paths",
  "tree.systemPrompt": "System Prompt",
  "tree.terminationReason": "Termination Reason: ",
  "tree.spawnChild": "Spawn Child",
  "tree.terminate": "Terminate",
  "tree.spawnHeader": "Spawn child under {name} (inherits attenuated parent permissions)",
  "tree.cancel": "Cancel",
  "tree.submitSpawn": "Submit Spawn",
  "tree.confirmTerminate": "Confirm terminate {name}?",
  "tree.cascadeLabel": "Cascade terminate all descendant nodes",
  "tree.confirmTerminateBtn": "Confirm Terminate",
  "tree.validationMissing": "Please fill in child Name, Role, and System Prompt.",
  "tree.spawnHitlNotice":
    "Created as PROPOSED: write permissions require human approval at the HITL gate on next Run Mission.",
  "tree.spawnActiveNotice": "Read-only child validated by PolicyEngine and activated as IDLE.",
  "tree.terminatedNotice": "Selected agent terminated.",

  // IntegrationsPanel
  "integrations.title": "Layer-2 Integrations",
  "integrations.onBadge": "{ready}/{total} ON",
  "integrations.empty": "No external integration profiles detected.",
};

const DICTS: Record<Locale, Record<I18nKey, string>> = {
  zh: ZH_DICT,
  en: EN_DICT,
};

export function translate(
  locale: Locale,
  key: I18nKey,
  vars?: Record<string, string | number>,
): string {
  const template = DICTS[locale]?.[key] ?? ZH_DICT[key];
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (_match, name: string) =>
    name in vars ? String(vars[name]) : `{${name}}`,
  );
}

export function formatRelTime(seconds: number, locale: Locale, compact = false): string {
  const safe = Math.max(0, seconds);
  if (safe < 10) return locale === "zh" ? "刚刚" : "just now";
  const suffix = compact ? "" : locale === "zh" ? " 前" : " ago";
  if (safe < 60) return `${Math.floor(safe)}s${suffix}`;
  if (safe < 3600) return `${Math.floor(safe / 60)}m${suffix}`;
  if (safe < 86400) return `${Math.floor(safe / 3600)}h${suffix}`;
  return `${Math.floor(safe / 86400)}d${suffix}`;
}

export function formatClock(iso: string, locale: Locale): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleTimeString(locale === "zh" ? "zh-CN" : "en-US", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function loadSavedLocale(): Locale {
  if (typeof window === "undefined") return "zh";
  try {
    const raw = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    if (raw === "en" || raw === "zh") return raw;
  } catch {
    // Ignore storage errors.
  }
  return "zh";
}

interface I18nContextValue {
  locale: Locale;
  setLocale: (next: Locale) => void;
  t: (key: I18nKey, vars?: Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nContextValue>({
  locale: "zh",
  setLocale: () => {},
  t: (key, vars) => translate("zh", key, vars),
});

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(() => loadSavedLocale());

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, next);
    } catch {
      // Ignore storage quota issues.
    }
  }, []);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
    }
  }, [locale]);

  const value = useMemo<I18nContextValue>(
    () => ({
      locale,
      setLocale,
      t: (key, vars) => translate(locale, key, vars),
    }),
    [locale, setLocale],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}
