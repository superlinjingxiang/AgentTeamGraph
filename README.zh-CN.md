# AgentTeamGraph

> **基于 LangGraph 的提示词驱动分层多智能体控制面 —— 顶层决策编排、受限子 Agent 协同、默认关闭的 HITL 人工审批与零 API Key MCP 模式**

[English](./README.md) | 简体中文

**AgentTeamGraph** 是一个开源的 **LangGraph 多智能体顶层决策控制面（Executive Control Plane）**。你只需提供极简输入——**规定角色、目标与本地工程路径的 Prompt**——即可让顶层决策团队跨工程动态派生并管理受限子 Agent，在有界自主反馈闭环中迭代验收，通过可插拔的 Layer-2 执行适配器落地干活，并将所有可写子 Agent 派生与外部副作用严格收口在可持久化的 HITL 人工审批闸门之后。

> **项目当前状态（`v0.2.0` 已发布至 `main` → `v0.3.0-dev` 已在 `dev` 分支落地）**
> - **已实现（`v0.2.0` — `main` 分支已上线）**：通用 `MissionSpec` 与 `AgentSpec`、`PolicyEngine`（本地目录路径沙箱 + 权限单调衰减）、`AgentManagerService`（运行时动态派生 / 更新 / 级联终止）、`orchestrator_graph.py` 有界自主反馈闭环（`StateGraph` + `Send()` + `Command` + `interrupt()` + `AsyncSqliteSaver`）、`LocalWorkspaceScanner`、声明式 `software_delivery` 与 `research_team` 预设及迁移后的 `solo_founder` 预设、`atg mission` / `atg agent` 命令行、9 个 `atg_*` MCP 工具（与 8 个 `atg_portfolio_*` 独立开发者预设工具共 17 个），以及 v0.2 REST API 与 HITL 审批恢复。完整设计见：[架构蓝图 (中文)](./docs/ARCHITECTURE_V0.2.zh-CN.md) | [Architecture Blueprint (EN)](./docs/ARCHITECTURE_V0.2.md)。
> - **已实现（`v0.3.0-dev` — `dev` 分支已落地）**：三层 **Deep Agents 团队主管**运行时（`ExecutionMode.DEEP_AGENT`、可选依赖 `uv sync --extra deepagents` / `deepagents[quickjs]`、`SubAgentProfile`、QuickJS `CodeInterpreterMiddleware` 的 `task()` 并行扇出 + 由 `PolicyEngine` 映射的 `FilesystemPermission`）、旗舰三层预设 `deep_engineering_team`，以及 CLI / MCP 派生透出（`atg agent spawn --execution-mode deep_agent --members-json ...`、`atg_spawn_agent`）。
> - **规划中（`v0.3.0` 后续）**：Web UI `MissionPromptBar` 与实时 `AgentTreePanel` 组织架构树面板、GIF 演示与发布打磨。

---

## 为什么做 AgentTeamGraph？

多智能体系统在真实工程环境里落地，通常会卡在三个问题上：

1. **多工程上下文割裂**：规划文档（`AGENTS.md`、`TASKS.md`、`PLANS.md`）、Git 提交记录与本地自动化脚本分散在多个仓库里，缺少统一的顶层协调大脑。
2. **要么失控、要么处处人工盯盘**：完全放任自主容易误改真实文件或线上状态；全手动确认又会让只读调研步骤效率极低。
3. **编码 Agent 与本地脚本各自为战**：CLI 编码 Agent（Codex / Claude Code）、GitHub Issues、本地脚本和 MCP Server 缺乏统一的任务调度、副作用预览与审批审计链。

AgentTeamGraph 基于原生 **LangChain / LangGraph** 原语解决这些问题：

- **有界自主反馈闭环（`StateGraph` + `Send` + `Command`）**：将自然语言 Prompt 与本地目录编译为 `MissionSpec`，通过 `LocalWorkspaceScanner` 扫描工程上下文，以 `Send()` 并行扇出受限子 Agent，并经由 `feedback_evaluator` 迭代直至收敛或触发最大轮次熔断。
- **运行时子 Agent 生命周期与 `PolicyEngine`**：`AgentManagerService` 支持运行时动态派生（spawn）、更新（update）、定向派单（assign）与级联终止（cascade-terminate）；`PolicyEngine` 强制执行工作区路径沙箱、符号链接/敏感点文件拦截与严格的权限单调衰减（`child <= parent`）。
- **默认关闭的 HITL 安全闸门（`interrupt()` + `Command(resume=...)`）**：可写子 Agent 派生与所有外部副作用工单（创建 GitHub Issue、调用 CLI 编码 Agent、白名单本地工具、MCP 工具）均在 SQLite（`AsyncSqliteSaver`）中持久化挂起并展示预览，等待人类批准、编辑或驳回；未显式批准项默认 `REJECT`。
- **双层混合执行架构**：顶层 LangGraph 节点负责推理、审计与工单编排；可插拔 Layer-2 **执行适配器**（`ExecPlanExport`、`GitHubIssue`、`CliAgent`、`LocalTool`、`MCP`）负责安全执行（禁用 `shell=True`）。
- **订阅优先、无需单独买 API（17 个 MCP 工具 + CLI 执行派单）**：通过 `FastMCP`（`atg mcp`）直接挂载到你已订阅的 **Antigravity**、**Codex** 或 **Claude Code** 中（提供 9 个 v0.2 `atg_*` 控制面工具 + 8 个 `atg_portfolio_*` 预设工具），由宿主订阅模型充当 L0 顶层大脑；同时通过 `CliAgentAdapter` 将批准后的工单派发给本机已登录的 `codex` / `claude` CLI 落地执行——**不必额外掏按 Token 计费的 API 账单**。
- **模型无关 + 零 Key 离线演示**：当脱离宿主客户端独立运行（例如直接由 Python 进程跑实时 `atg mission run` 或独立拉起 `ExecutionMode.DEEP_AGENT`）时，基于 LangChain `init_chat_model` 支持 OpenAI、DeepSeek、Anthropic、Gemini 及本地/OpenAI 兼容端点；同时也内置零 API Key 的确定性 `--demo` 离线演示。
- **严格的开源/隐私隔离**：个人工程路径、配置、SQLite 状态与凭证严格留在 gitignored 的 `.local/` 目录（由 `tests/test_privacy_guard.py` 强制守护）。

### 支持直接复用 Codex / Antigravity / Claude Code 订阅（不强制依赖 API）

很多开源多智能体框架一上来就要求配高昂的按量 API Key；AgentTeamGraph 将运行方式清晰划分为三档，**日常研发可以直接复用你已有的订阅额度**：

| 运行模式 | 是否需要额外 LLM API Key | 工作方式与适用场景 |
| --- | --- | --- |
| **订阅宿主模式（`atg mcp` + `CliAgentAdapter`）** | **不需要（直接复用 Antigravity / Codex / Claude Code 订阅）** | 宿主机已订阅 Agent 通过 17 个 MCP 工具驱动 AgentTeamGraph 的 LangGraph 状态、路径沙箱、Agent 组织树与 HITL 审批；批准后的编码工单可直接交给本机已登录的 `codex` / `claude` CLI 执行。 |
| **离线确定性演示（`atg demo` / `--demo`）** | **不需要** | 零凭证 10 秒体验完整 LangGraph 闭环、权限衰减校验与审批流。 |
| **独立 Python / Deep Agents 模式（实时 `atg mission run` / `ExecutionMode.DEEP_AGENT`）** | **需要（API Key 或本地 Ollama / OpenAI 兼容端点）** | 适合脱离宿主客户端的 CI、定时任务，或由 Python 进程直接拉起 `create_deep_agent` L1 团队主管与 L2 动态组员。 |

---

## 架构概览

### 自主控制面运行时（`v0.2.0` — `main` 分支已上线，见[完整架构蓝图](./docs/ARCHITECTURE_V0.2.zh-CN.md)）

`src/agentteamgraph/graph/orchestrator_graph.py` 基于原生 LangGraph 原语（`StateGraph`、`Send`、`Command`、`interrupt`、`AsyncSqliteSaver`）实现了提示词驱动的分层反馈闭环：

```mermaid
flowchart LR
    START(["START"]) --> Compile["compile_mission_manifest"]
    Compile --> Scan["scan_workspaces (LocalWorkspaceScanner)"]
    Scan --> Orch["executive_orchestrator (PolicyEngine + AgentManager)"]
    Orch -->|"LangGraph Send() 并行扇出"| Sub["execute_subagent (受限子 Agent)"]
    Sub --> Eval["feedback_evaluator (有界轮次验收)"]
    Eval -->|"iterate / spawn_and_iterate"| Orch
    Eval -->|"escalate_hitl"| HITL["hitl_approval_gate (LangGraph interrupt)"]
    Orch -->|"可写子 Agent 派生审批"| HITL
    HITL -->|"Command(resume): 执行工单"| Dispatch["worker_dispatcher (5 类适配器)"]
    HITL -->|"Command(resume): 放行派生"| Orch
    Dispatch --> Eval
    Eval -->|"converge / abort_budget"| Report["executive_report_writer"]
    HITL -->|"全部驳回"| Report
    Report --> END(["END"])
```

`v0.1.0` 的独立开发者多仓库工作流（`solo_founder_ceo` 图、Track Packs、`atg demo` / `atg init` / `atg plan` 命令与 `atg_portfolio_*` MCP 工具）已完整保留兼容；其预设已迁移至 `src/agentteamgraph/presets/solo_founder/`，与声明式预设 `software_delivery`、`research_team` 以及 `v0.3.0-dev` 的三层预设 `deep_engineering_team` 并列提供。

### 三层 Deep Agents 团队主管架构（`v0.3.0-dev` — `dev` 分支）

当 L1 专职主管采用 `execution_mode="deep_agent"`（例如旗舰预设 `deep_engineering_team`）时，AgentTeamGraph 在 L0 `PolicyEngine` 硬边界约束下组合出 **L0 顶层控制面 → L1 Deep Agents 团队主管 → L2 动态子 Agent 成员** 三层协作架构：

```mermaid
flowchart TD
    L0["L0：AgentTeamGraph 顶层决策控制面 (LangGraph StateGraph + PolicyEngine + HITL + AppStore)"]
    L0 -->|"Send() 扇出 + 衰减后的 FilesystemPermission"| L1A["L1：架构与安全主管 architecture_security_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]
    L0 -->|"Send() 扇出 + 衰减后的 FilesystemPermission"| L1B["L1：测试与发布主管 qa_release_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]

    L1A -->|"并行 task() 扇出"| L2A1["L2：code_reviewer (SubAgentProfile)"]
    L1A -->|"并行 task() 扇出"| L2A2["L2：security_auditor (SubAgentProfile)"]

    L1B -->|"并行 task() 扇出"| L2B1["L2：test_gap_analyst (SubAgentProfile)"]
    L1B -->|"并行 task() 扇出"| L2B2["L2：release_checker (SubAgentProfile)"]

    L1A -->|"结构化 AgentFeedback + 候选工单"| Eval["L0：feedback_evaluator 与默认拒绝 HITL 审批闸门"]
    L1B -->|"结构化 AgentFeedback + 候选工单"| Eval
    Eval -->|"人工批准后的工单"| L2Adapters["Layer-2 异构执行适配器 (ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP)"]
```

---

## AgentTeamGraph 与 LangGraph、Deep Agents 的关系

AgentTeamGraph **并非** LangGraph 或 Deep Agents 的替代品，而是架设在两者之上的**多工程顶层控制面与治理层**，三者各司其职、无缝组合：

| 维度 | **LangGraph** | **Deep Agents (`deepagents`)** | **AgentTeamGraph** |
| --- | --- | --- | --- |
| **定位与层级** | 有状态图运行时与持久化执行引擎 | 深度单团队执行框架（中间件 + 子 Agent 扇出） | 跨多工程的**顶层决策控制面**与安全治理面 |
| **核心原语** | `StateGraph`、`Send()`、`Command`、`interrupt()`、`AsyncSqliteSaver` | 规划/文件系统工具、QuickJS `CodeInterpreterMiddleware` `task()` 扇出、`FilesystemPermission` | `MissionSpec`、`AgentSpec`、持久化组织树（`AppStore`）、`PolicyEngine`、默认拒绝 HITL、Layer-2 执行适配器 |
| **核心职责** | 状态流转、并行调度、断点检查点与人工中断恢复 | 团队内部的深度多步探索、代码/文档检索与 L1→L2 子 Agent 委派 | 跨仓库顶层编排、权限单调衰减（`child <= parent`）、运行时动态派生/更新/级联终止与零 Key MCP |
| **协作方式** | 驱动 AgentTeamGraph L0 `orchestrator_graph.py` 主闭环与 HITL 持久化 | 驱动 L1 团队主管（`ExecutionMode.DEEP_AGENT`）及其 L2 `SubAgentProfile` 成员 | 在统一审计链下编排 L1 Deep Agent 主管、Prompt 子 Agent、预设子图与外部 CLI/GitHub/MCP 适配器 |

---

## 快速上手（`v0.2.0`）

环境要求：**Python 3.11+** 与 [`uv`](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/superlinjingxiang/AgentTeamGraph.git
cd AgentTeamGraph
uv sync --extra dev

# 可选（`dev` 分支 v0.3.0-dev）：安装 Deep Agents 与 QuickJS CodeInterpreterMiddleware
uv sync --extra deepagents
```

### 模式 A：`v0.2.0` / `v0.3.0-dev` 提示词驱动任务 CLI（支持零 Key 离线 `--demo` 或实时大模型）

基于内置声明式预设（`software_delivery`、`research_team`、`solo_founder`，以及 `dev` 分支新增的三层预设 `deep_engineering_team`），针对任意本地目录快速启动分层多智能体任务：

```bash
# 1. 查看内置领域预设（`dev` 分支含三层预设 deep_engineering_team）
uv run atg mission presets

# 2. 编译提示词并初始化任务、L0 顶层主管与 L1 Deep Agent 团队主管（去掉 --demo 即可使用实时 LLM）
uv run atg mission init \
  --prompt "Act as VP of Engineering and run a 3-tier architecture, security, QA, and release audit" \
  --workspace . \
  --preset deep_engineering_team \
  --max-rounds 3 \
  --demo

# 3. 查看当前托管的 Agent 层级树（替换为上一步输出的 mission_id）
uv run atg agent list --mission <mission_id> --demo

# 4. 运行 LangGraph 有界自主反馈闭环
uv run atg mission run <mission_id> --demo

# 5. 查看顶层执行报告、每轮验收结论与子 Agent 反馈
uv run atg mission report <mission_id> --demo

# 可选：在运行时动态派生带 L2 SubAgentProfile 成员的 Deep Agent L1 团队主管
uv run atg agent spawn \
  --mission <mission_id> \
  --parent <root_agent_id> \
  --name "platform_lead" \
  --role "Platform Architecture Lead" \
  --prompt "Coordinate L2 specialists to audit platform reliability." \
  --execution-mode deep_agent \
  --members-json '[{"name":"perf_analyst","description":"Profiles hot paths","system_prompt":"Audit latency risks."}]' \
  --code-interpreter \
  --demo
```

更多运行时管理命令：`atg mission list`、`atg agent spawn`、`atg agent update`、`atg agent assign` 与 `atg agent terminate`（支持 `--cascade/--no-cascade` 级联终止）。可通过 `ATG_*` 环境变量配置运行模式、数据目录和分级模型（见 `.env.example`）。

### 模式 B（编码 Agent 推荐）：零 API Key MCP 宿主模式

在 MCP 宿主配置中注册 `atg mcp`（Antigravity / Claude Code / Codex，例如 `~/.gemini/config/mcp_config.json`），直接由宿主 Agent 驱动 AgentTeamGraph，无需额外大模型 API Key：

```json
{
  "mcpServers": {
    "agentteamgraph": {
      "command": "/path/to/AgentTeamGraph/.venv/bin/atg",
      "args": ["mcp", "--root", "/path/to/AgentTeamGraph"]
    }
  }
}
```

**`v0.2.0` 控制面 MCP 工具（9 个 `atg_*` 工具）**：
- 任务编排：`atg_init_mission`、`atg_run_mission`、`atg_resume_approval`、`atg_get_mission_report`
- 运行时 Agent 管理：`atg_spawn_agent`、`atg_list_agents`、`atg_update_agent`、`atg_terminate_agent`、`atg_assign_task`

**Solo Founder 预设 MCP 工具（8 个 `atg_portfolio_*` 工具）**：
- `atg_portfolio_overview`、`atg_portfolio_scan`、`atg_portfolio_run_ceo_graph`、`atg_portfolio_resume_approval`、`atg_portfolio_save_plan`、`atg_portfolio_dispatch_work_order`、`atg_portfolio_log_revenue`、`atg_portfolio_list_packs`（可配合 `.agents/skills/agentteamgraph/SKILL.md` 使用）。

### 模式 C：REST API、Web 指挥中心与 Solo Founder 组合管理 CLI

```bash
# 运行完整保留的独立开发者离线演示（无需任何 API Key）
uv run atg demo

# 或将个人 GitHub 仓库初始化到 gitignored 的 .local/portfolio.yaml
uv run atg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20
uv run atg scan     # 扫描仓库健康度、AGENTS.md / TASKS.md 进度与工程信号
uv run atg plan     # 运行独立开发者顶层决策图并交互式审批工单

# 启动 FastAPI（含 v0.2 /api/missions、/api/agents、/api/presets、/api/approvals/{thread_id}/resume）与 Web UI
cd web && npm install && npm run build && cd ..
uv run atg serve --demo
```

---

## LangGraph Studio 与 `agent-chat-ui` 兼容

`langgraph.json` 已导出 v0.2 主控制面图 `mission_orchestrator`，以及 Solo Founder 预设图 `solo_founder_ceo` 与各专职子图（`content_media_pack`、`quant_research_pack`、`opportunity_discovery_pack`）：

```bash
uv sync --extra studio
uv run langgraph dev
```

启动后可直接用 **LangSmith Studio** 或 [`langchain-ai/agent-chat-ui`](https://github.com/langchain-ai/agent-chat-ui) 连接 `http://localhost:2024`。

---

## 内置安全与治理护栏

- **本地路径沙箱与权限单调衰减（`PolicyEngine`）**：强制约束工作区边界（拦截 `..` 路径穿越、逃逸符号链接/目录联接及 `.env`/`.git`/`.local` 等敏感点文件），限制层级深度与总 Agent 数，严禁子 Agent 越权（风险上限与适配器集合不得超过父节点），并对可写子 Agent 的派生强制走 HITL 审批。
- **默认拒绝（Fail-Closed）HITL 闸门**：在 `Command(resume=...)` 中未显式批准的子 Agent 派生请求或工单默认 `REJECT`；人工编辑后的参数在派发前仍会重新经过 `PolicyEngine` 与领域护栏校验。
- **白名单本地工具（`LocalToolAdapter`）**：仅允许运行显式声明的命令，禁用 `shell=True`，拦截 Shell 元字符，强制超时与人工审批。
- **领域合规护栏**：`solo_founder` / `quant_research` 护栏以代码级规则拦截任何自动实盘下单意图（`tests/test_quant_guardrail.py`）。
- **隐私防泄漏守护（`tests/test_privacy_guard.py`）**：防止私有 `.local/` 配置或密钥进入公开提交。

---

## 演进路线（Roadmap）

| 版本 | 核心目标 | 状态 |
| --- | --- | --- |
| **v0.1.0** | LangGraph `StateGraph` + `Send()` + `interrupt()` HITL、5 类 Layer-2 适配器、零 Key `FastMCP`（8 个 `atg_portfolio_*` 工具）、Web UI、Solo Founder 参考预设 | 已实现 |
| **v0.2.0** | 通用 `MissionSpec` & `AgentSpec`、`PolicyEngine`（路径沙箱 + 权限单调衰减）、`AgentManagerService`（运行时派生/更新/级联终止）、`orchestrator_graph.py` 有界自主反馈闭环、`LocalWorkspaceScanner`、声明式 `software_delivery` & `research_team` 及迁移后的 `solo_founder` 预设、`atg mission` / `atg agent` CLI、9 个 `atg_*` MCP 工具，以及 v0.2 REST API + HITL 审批恢复（[架构蓝图](./docs/ARCHITECTURE_V0.2.zh-CN.md)） | 已实现 |
| **v0.3.0-dev（`dev`）** | 三层 Deep Agents 团队主管运行时（`ExecutionMode.DEEP_AGENT`、`SubAgentProfile`、可选依赖 `uv sync --extra deepagents` / `deepagents[quickjs]` QuickJS `CodeInterpreterMiddleware` + `FilesystemPermission`）、旗舰预设 `deep_engineering_team`、CLI/MCP 派生透出 | `dev` 分支已实现 |
| **v0.3.0（后续）** | Web UI `MissionPromptBar` 与实时 `AgentTreePanel` 组织架构树面板、GIF 演示与发布打磨 | 规划中 |

---

## 扩展开发

- **新增声明式预设（Preset）**：在 `src/agentteamgraph/presets/<your_preset>/preset.yaml` 中声明顶层角色、工作区访问模式与默认专职子 Agent 模板。
- **新增专职子图（Track Pack）**：在 `src/agentteamgraph/packs/<your_pack>/graph.py` 实现 `TrackPack` 并注册到 `PackRegistry`。
- **新增执行适配器（Worker Adapter）**：继承 `src/agentteamgraph/adapters/` 下的 `BaseWorkerAdapter`，实现 `validate()`、`preview()` 与 `execute()`。

详见 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [docs/ARCHITECTURE_V0.2.zh-CN.md](./docs/ARCHITECTURE_V0.2.zh-CN.md)。

## 开源协议

MIT License — 详见 [LICENSE](./LICENSE)。
