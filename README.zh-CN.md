# VentureGraph

> **基于 LangGraph 的提示词驱动分层多智能体控制面 —— 顶层决策编排、受限子 Agent 协同、默认关闭的 HITL 人工审批与零 API Key MCP 模式**

[English](./README.md) | 简体中文

**VentureGraph** 是一个开源的 **LangGraph 多智能体顶层决策控制面（Executive Control Plane）**。你只需提供极简输入——**规定角色、目标与工程路径的 Prompt**——即可让顶层决策团队跨工程协调专职子 Agent，通过可插拔的 Layer-2 执行适配器落地干活，并将所有外部副作用严格收口在可持久化的 HITL 人工审批闸门之后。

> **项目当前状态（`v0.1.0` → `v0.2` 演进路线）**
> - **当前已实现（`v0.1.0`）**：完整 LangGraph 编排引擎（`StateGraph` + 并行 `Send()` 扇出 + 持久化 `interrupt()` / `Command(resume=...)` HITL + `AsyncSqliteSaver`）、5 类 Layer-2 执行适配器、零 API Key 的 `FastMCP` 服务端（8 个工具）、命令行工具（`vg`）、Web 指挥中心，以及首个完整业务参考预设（**独立开发者多仓库组合 / Solo Founder**）。
> - **正在演进（`v0.2` 蓝图）**：将顶层决策团队彻底通用化，支持**提示词驱动的运行时动态创建与管理下层 Agent**、**权限单调衰减与本地目录路径沙箱**以及**有界自主反馈闭环**。完整设计见：[v0.2 架构蓝图 (中文)](./docs/ARCHITECTURE_V0.2.zh-CN.md) | [v0.2 Architecture Blueprint (EN)](./docs/ARCHITECTURE_V0.2.md)。

---

## 为什么做 VentureGraph？

多智能体系统在真实工程环境里落地，通常会卡在三个问题上：

1. **多工程上下文割裂**：规划文档（`AGENTS.md`、`TASKS.md`、`PLANS.md`）、Git 提交记录与本地自动化脚本分散在多个仓库里，缺少统一的顶层协调大脑。
2. **要么失控、要么处处人工盯盘**：完全放任自主容易误改真实文件或线上状态；全手动确认又会让只读调研步骤效率极低。
3. **编码 Agent 与本地脚本各自为战**：CLI 编码 Agent（Codex / Claude Code）、GitHub Issues、本地脚本和 MCP Server 缺乏统一的任务调度、副作用预览与审批审计链。

VentureGraph 基于原生 **LangChain / LangGraph** 原语解决这些问题：

- **分层多智能体并行扇出（`Send`）**：并行扫描多个工程并分发给隔离的专职子图，汇总输出带优先级的可执行计划。
- **默认关闭的 HITL 安全闸门（`interrupt()` + `Command(resume=...)`）**：所有外部副作用（创建 GitHub Issue、调用 CLI 编码 Agent、白名单本地工具、MCP 工具）均在 SQLite（`AsyncSqliteSaver`）中持久化挂起并展示预览，等待人类批准、编辑或驳回；未显式批准项默认 `REJECT`。
- **双层混合执行架构**：顶层 LangGraph 节点负责推理、审计与工单编排；可插拔 Layer-2 **执行适配器**（`ExecPlanExport`、`GitHubIssue`、`CliAgent`、`LocalTool`、`MCP`）负责安全执行（禁用 `shell=True`）。
- **零 API Key 宿主 Agent MCP 模式**：通过 `FastMCP`（`vg mcp`）直接挂载到现有编码 Agent（Antigravity、Claude Code、Codex），无需额外配置大模型 API Key。
- **模型无关 + 零 Key 离线演示**：基于 LangChain `init_chat_model` 支持 `fast` / `reasoning` / `worker` 分级模型路由（OpenAI、DeepSeek、Anthropic、Gemini 及 OpenAI 兼容接口），并内置零 API Key 的确定性 `--demo` 离线演示。
- **严格的开源/隐私隔离**：个人工程路径、配置、SQLite 状态与凭证严格留在 gitignored 的 `.local/` 目录（由 `tests/test_privacy_guard.py` 强制守护）。

---

## 架构概览

### 当前运行时（`v0.1.0` — `main` 分支已上线）

```mermaid
flowchart LR
    START(["START"]) --> Load["load_portfolio_context"]
    Load --> Scan["portfolio_scanner (GitHub / Local)"]
    Scan --> Strat["executive_strategist (优先级与资源分配)"]
    Strat -->|"LangGraph Send() 并行扇出"| Packs["可插拔专职子图 (Track Packs)"]
    Packs --> Synth["work_plan_synthesizer"]
    Synth --> HITL["hitl_approval_gate (LangGraph interrupt)"]
    HITL -->|"Command(resume)"| Dispatch["worker_dispatcher (ExecPlan / Issue / CLI / Tool / MCP)"]
    Dispatch --> Brief["executive_brief_writer"]
    Brief --> END(["END"])
```

### 目标控制面架构（`v0.2` — 见[完整架构蓝图](./docs/ARCHITECTURE_V0.2.zh-CN.md)）

在 `v0.2` 中，现有的静态赛道包将作为内置参考预设迁移至 `presets/solo_founder/`，核心引擎升级为**接收自然语言 Prompt + 本地工程路径**，由顶层决策团队在有界反馈闭环（`executive_orchestrator` ↔ `execute_subagent` ↔ `feedback_evaluator`）中动态派生、限权、监督和验收下层 Agent。

---

## 30 秒快速上手（`v0.1.0`）

环境要求：**Python 3.11+** 与 [`uv`](https://docs.astral.sh/uv/)。

### 模式 A（推荐）：零 API Key MCP 宿主模式

直接把 VentureGraph 作为 MCP 工具接入你的宿主 Agent（Antigravity / Claude Code / Codex），无需额外 LLM API Key：

```bash
git clone https://github.com/superlinjingxiang/VentureGraph.git
cd VentureGraph
uv sync --extra dev

# 1. 在 gitignored 的 .local/ 目录生成私有工作区配置
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20

# 2. 在 MCP 宿主配置中注册 `vg mcp`（例如 ~/.gemini/config/mcp_config.json）：
```

```json
{
  "mcpServers": {
    "venturegraph-ceo": {
      "command": "/path/to/VentureGraph/.venv/bin/vg",
      "args": ["mcp", "--root", "/path/to/VentureGraph"]
    }
  }
}
```

配合 `.agents/skills/venturegraph-ceo/SKILL.md`，即可直接在对话中触发多仓库扫描、计划编排与受控派单。

### 模式 B：零 Key 离线演示、CLI 与可选 Web 指挥中心

```bash
# 运行完整离线 LangGraph 多智能体演示（无需任何 API Key）
uv run vg demo

# （可选）构建并启动 Web 指挥中心
cd web && npm install && npm run build && cd ..
uv run vg serve --demo
```

### 接入你自己的仓库（隐私安全）

VentureGraph 自动复用本机 `gh` CLI 登录态（`gh auth status`）或 `GITHUB_TOKEN`：

```bash
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20
uv run vg scan     # 扫描仓库健康度、AGENTS.md / TASKS.md 进度与工程信号
uv run vg plan     # 运行 LangGraph 顶层决策团队并交互式审批工单
uv run vg serve    # 启动由本地 SQLite 驱动的 Web 指挥中心
```

---

## LangGraph Studio 与 `agent-chat-ui` 兼容

`langgraph.json` 已导出主决策图与各专职子图：

```bash
uv sync --extra studio
uv run langgraph dev
```

启动后可直接用 **LangSmith Studio** 或 [`langchain-ai/agent-chat-ui`](https://github.com/langchain-ai/agent-chat-ui) 连接 `http://localhost:2024`。

---

## 内置安全与治理护栏

- **默认拒绝（Fail-Closed）HITL 闸门**：在 `Command(resume=...)` 中未显式批准的工单默认 `REJECT`；人工编辑后的参数在执行前仍会重新过策略与护栏校验。
- **白名单本地工具（`LocalToolAdapter`）**：仅允许运行显式声明的命令，禁用 `shell=True`，拦截 Shell 元字符，强制超时与人工审批。
- **领域合规护栏**：内置的 `quant_research` 参考预设以代码级规则拦截任何自动实盘下单意图（`tests/test_quant_guardrail.py`）。
- **隐私防泄漏守护（`tests/test_privacy_guard.py`）**：防止私有 `.local/` 配置或密钥进入公开提交。

---

## 演进路线（Roadmap）

| 版本 | 核心目标 | 状态 |
| --- | --- | --- |
| **v0.1.0** | LangGraph `StateGraph` + `Send()` + `interrupt()` HITL、5 类 Layer-2 适配器、零 Key `FastMCP`、Web UI、Solo Founder 参考预设 | 已实现 |
| **v0.2.0** | 通用 `MissionSpec` & `AgentSpec`、运行时 `spawn_agent` / `manage_agent`、`PolicyEngine`（路径沙箱 + 权限单调衰减）、`presets/` 迁移（[架构蓝图](./docs/ARCHITECTURE_V0.2.zh-CN.md)） | 设计完成 |
| **v0.3.0** | 有界自主反馈闭环（`feedback_evaluator`）、单任务 `Send(..., timeout=...)`、Web Agent 组织树面板、声明式 `software_delivery` 与 `research_team` 预设 | 规划中 |

---

## 扩展开发

- **新增专职子图（Track Pack）**：在 `src/venturegraph/packs/<your_pack>/graph.py` 实现 `TrackPack` 并注册到 `PackRegistry`。
- **新增执行适配器（Worker Adapter）**：继承 `src/venturegraph/adapters/` 下的 `BaseWorkerAdapter`，实现 `validate()`、`preview()` 与 `execute()`。

详见 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [docs/ARCHITECTURE_V0.2.zh-CN.md](./docs/ARCHITECTURE_V0.2.zh-CN.md)。

## 开源协议

MIT License — 详见 [LICENSE](./LICENSE)。
