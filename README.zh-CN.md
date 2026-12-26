# VentureGraph（副业多智能体总控平台）

> **基于 LangChain AI / LangGraph 的开源多智能体「副业 CEO 团队」**

简体中文 | [English](./README.md)

**VentureGraph** 面向独立开发者与多赛道副业探索者：它连接你的 GitHub 仓库与本地工具链，围绕明确的**月收入北极星目标**（例如 ¥30,000/月）自动完成**仓库扫描 → 营收瓶颈诊断 → 并行赛道专家规划 → 人工审批闸口（HITL）→ 混合派活执行 → 营收台账复盘**的完整闭环。

## 核心特性

1. **LangGraph 原生多智能体编排**：
   - 使用 `StateGraph` + `Send()` 并行扇出到多个隔离上下文的赛道专家子图；
   - 使用 `AsyncSqliteSaver` 持久化运行状态，业务数据单独存于 `AppStore` SQLite（遵循 LangChain 官方双库分离规范）；
   - 原生 `interrupt()` / `Command(resume=...)` 实现人工审批（HITL），所有写操作先预览副作用、再经批准执行；
   - 内置 `langgraph.json`，开箱兼容 `langgraph dev`、LangSmith Studio 与 `langchain-ai/agent-chat-ui`。
2. **首批 3 个可插拔赛道专家包（Track Packs）**：
   - `content_media`（自媒体增长包）：诊断选题、内容产出节奏、工具链与导流/商业化漏斗断点；
   - `quant_research`（量化研发包）：自动解析 `AGENTS.md` / `TASKS.md` 进度与下一里程碑、审查回测纪律（**内置硬性安全护栏：严禁自动实盘下单**）；
   - `opportunity_discovery`（新赛道探索包）：挖掘存量仓库中被低估的变现资产（如 SEO 工具站），设计 14 天可证伪验证实验。
3. **双层混合派活适配器（Worker Adapters）**：
   - `ExecPlanExportAdapter`：输出可直接粘贴给 Codex / Claude Code 的标准 `AGENTS.md` ExecPlan；
   - `GitHubIssueAdapter`：在目标仓库自动创建结构化任务 Issue；
   - `CliAgentAdapter`：可插拔调用本机 Codex / Claude Code / Aider CLI，未安装时自动优雅降级为 ExecPlan 导出；
   - `LocalToolAdapter`：白名单受控调用本机脚本（如热点指数抓取、发布草稿工具），防命令注入、默认 dry-run；
   - `McpWorkerAdapter`：通过 `langchain-mcp-adapters` 接入外部 MCP Server 工具。
4. **模型无关 + 零 Key 离线演示**：基于 `init_chat_model` 支持 OpenAI / DeepSeek / Claude / Gemini / 本地 OpenAI 兼容模型，并内置无 Key `--demo` 模式。
5. **公私彻底分离**：开源仓库 100% 脱敏，个人私有仓库列表、营收台账与密钥全部隔离在 `.gitignore` 的 `.local/` 目录下。

## 快速体验（无需任何第三方 API Key，也无需打开前端网页）

### 模式 A（推荐）：直接接入 Antigravity / Claude Code / Codex（MCP + Skill，零 API Key）

如果你平时就在 **Antigravity**（或 Claude Code / Codex）里工作、不想额外买模型 API Key、也不在意有没有 Web 前端画面，直接用 `vg mcp` 把 VentureGraph 挂成 MCP Server，让宿主 Agent 本身充当实时推理大脑：

```bash
uv sync --extra dev

# 1. 从 GitHub 生成仅存于本地隔离目录的 .local/portfolio.yaml
uv run vg init --from-github <你的GitHub用户名> --target 30000 --currency CNY --hours 20
```

然后在 Antigravity 的 `mcp_config.json` 或本地插件中注册 `vg mcp --root <VentureGraph目录>`，配合仓库内置的 `.agents/skills/venturegraph-ceo/SKILL.md`，直接在对话窗口说：*“扫描我的副业仓库，围绕 3w/月目标制定本周工作计划并准备派活”* 即可。

### 模式 B：独立 CLI / LangGraph Studio / 可选 Web 指挥台

```bash
# 终端跑通完整离线 LangGraph 扫描 -> 诊断 -> HITL 审批 -> 派活演示
uv run vg demo

# （可选）构建并启动 Web CEO 指挥台
cd web && npm install && npm run build && cd ..
uv run vg serve --demo
```

## 接入你的真实 GitHub 仓库

如果你本机已登录 `gh` CLI（或配置了 `.env` 中的 `GITHUB_TOKEN`）：

```bash
# 自动扫描仓库并生成仅存于本地 .local/portfolio.yaml 的私有画像
uv run vg init --from-github <你的GitHub用户名> --target 30000 --currency CNY --hours 20

# 扫描所有映射仓库的健康度、TASKS.md 进度与变现信号
uv run vg scan

# 启动多 Agent 规划并进入人工审批派活
uv run vg plan

# 记录副业营收并启动 Web 指挥台
uv run vg revenue log --track content_matrix --amount 3000 --note "首单广告模板验证"
uv run vg serve
```

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源，欢迎提交新的 `TrackPack` 与 `WorkerAdapter`！
