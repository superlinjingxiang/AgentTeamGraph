# AgentTeamGraph v0.2 架构蓝图

[English](./ARCHITECTURE_V0.2.md) | 简体中文

> **从垂直的“独立开发者副业参谋”演进为“提示词驱动的通用分层多智能体控制面（Prompt-Driven Hierarchical Multi-Agent Control Plane）”**

---

## 1. 设计目标与定位升级

### 背景
AgentTeamGraph v0.1 已经具备完整的生产级 LangGraph 运行时底座（`StateGraph`、`Send()` 并行扇出、原生 `interrupt()` + `Command(resume=...)` HITL 人工审批、`AsyncSqliteSaver` 持久化、双层 `WorkerAdapters` 以及零 API Key 的 `FastMCP` 模式）。但目前的领域模型和内置模块仍与“独立开发者副业营收（3 条固定赛道）”紧耦合。

### v0.2 目标愿景
将 AgentTeamGraph 抽象为**通用顶层决策 Agent 团队控制面**：
1. **极简输入**：用户只需提供简洁的 **Prompt + 本地/远程工程路径**（声明顶层角色、目标、工程范围与安全边界）。
2. **动态创建与管理下层 Agent**：顶层决策团队在运行时按需动态创建（Spawn）、配置权限、派发任务、纠偏重定向以及终止下层专职 Agent——新增业务场景无需每次手写 Python 子图。
3. **有界自主反馈闭环**：下层 Agent 在受限工程路径内执行调研/分析/协作并返回结构化反馈；顶层决策团队据此评估达成度，自主迭代重派或追加新 Agent，最终收敛输出决策报告。
4. **默认关闭（Fail-Closed）的安全治理**：只读分析类 Agent 可全自主运行；涉及写权限的子 Agent 创建与所有外部副作用均强制执行**权限单调衰减**、**目录路径沙箱**与 **LangGraph `interrupt()` 人工闸门**。

### 核心架构不变量
- **原生 LangGraph 原语（不使用废弃接口）**：严格基于官方推荐的 `StateGraph`、`Command(update=..., goto=...)`、`Send(node, arg, timeout=...)`、`interrupt(value, ...)` 与 `AsyncSqliteSaver` 构建，显式避开已停止维护的 `langgraph-supervisor`。
- **双存储分离（延续 v0.1 设计）**：图执行检查点与可恢复中断保存在 `AsyncSqliteSaver`（`checkpoints.sqlite`），可查询的 Agent 组织树、Spec、轮次记录与前端展示数据保存在 `AppStore`（`app.sqlite`）。
- **平滑向后兼容**：v0.1 的副业营收工作流（`content_media`、`quant_research`、`opportunity_discovery`、`RevenueLedger` 以及现有 `atg_portfolio_*` MCP 工具）整体迁移至 `presets/solo_founder/`，作为官方内置参考预设，不破坏现有用法和测试。

---

## 2. 系统架构与运行时闭环

### 2.1 分层控制面架构

```mermaid
flowchart TD
    User["用户输入：Prompt + 角色定义 + 工程路径"] --> Entry["接入层（atg CLI / 零 Key FastMCP / Web UI / LangGraph Studio）"]
    Entry --> Compile["Prompt 编译器与清单校验"]
    Compile --> Policy["PolicyEngine（路径沙箱 + 权限单调衰减 + 预算熔断）"]
    Policy --> Exec["顶层决策 Agent 团队（LangGraph StateGraph）"]

    subgraph ControlPlane["安全治理与双持久化层"]
        CP["AsyncSqliteSaver（检查点与中断恢复）"]
        Store["AppStore SQLite（Missions / Agents / Assignments / Rounds / Approvals）"]
        HITL["HITL 审批闸门（LangGraph interrupt + Command resume）"]
    end

    Exec <--> ControlPlane
    Exec -->|"Command(goto=[Send(...)]) 并行扇出"| Sub["动态下层 Agent 执行池"]

    subgraph Runners["可插拔执行后端"]
        R1["PromptSubAgentRunner（动态 Prompt 驱动子 Agent）"]
        R2["Preset 子图（presets/solo_founder 等）"]
        R3["Layer-2 执行适配器（ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP）"]
    end

    Sub --> R1
    Sub --> R2
    Sub --> R3
    R1 --> Eval["反馈评估器与监督闭环"]
    R2 --> Eval
    R3 --> Eval
    Eval -->|"继续迭代 / 动态派生 / 重定向"| Exec
    Eval -->|"收敛完成"| Report["最终决策报告与产物"]
```

### 2.2 LangGraph 自主闭环状态机（`orchestrator_graph.py`）

```mermaid
flowchart LR
    START(["START"]) --> Compile["compile_mission_manifest"]
    Compile --> Scan["scan_workspaces"]
    Scan --> Plan["executive_orchestrator"]

    Plan -->|"只读任务：Send(..., timeout=...)"| RunSub["execute_subagent"]
    Plan -->|"写权限创建或工单需审批"| HITL["hitl_approval_gate (interrupt)"]
    Plan -->|"无需进一步执行"| Report["executive_report_writer"]

    RunSub --> Eval["feedback_evaluator"]
    Eval -->|"iterate / spawn_and_iterate（预算内）"| Plan
    Eval -->|"提交写工单或升级人类介入"| HITL
    Eval -->|"converge / abort_budget"| Report

    HITL -->|"Command(resume)：已批准工单"| Dispatch["worker_dispatcher"]
    HITL -->|"Command(resume)：已批准写权限子 Agent"| Plan
    HITL -->|"Command(resume)：全部拒绝"| Report

    Dispatch --> Eval
    Report --> END(["END"])
```

> **为什么选择 `StateGraph` + `Send()`，而不是把子 Agent 藏在普通 Tool 函数里？**
> 通过显式图节点与 `Send()` 调度子 Agent，可完整保留 LangGraph 的静态子图状态检查（`get_state(config, subgraphs=True)`）、单任务硬超时（`Send(node, arg, timeout=...)`）、并行 Map-Reduce 以及父子 Checkpointer 继承机制；同时每个子 Agent 可按需运行在隔离模式（`compile()`）或有状态延续模式（`compile(checkpointer=True)`）。

### 2.3 受管子 Agent 生命周期状态机

```mermaid
stateDiagram-v2
    [*] --> PROPOSED: 顶层调用 spawn_agent
    PROPOSED --> IDLE: 策略校验通过（只读）或 HITL 审批通过
    PROPOSED --> TERMINATED: 策略拒绝或 HITL 驳回

    IDLE --> RUNNING: 分配 AgentAssignment 任务
    RUNNING --> WAITING_HITL: 提交写工单或请求人工拍板
    WAITING_HITL --> RUNNING: Command(resume) 批准或编辑后继续
    WAITING_HITL --> BLOCKED: 驳回并附带返工意见
    RUNNING --> BLOCKED: 不可恢复错误或缺少输入
    RUNNING --> IDLE: 本轮任务完成，下轮可复用
    BLOCKED --> RUNNING: 顶层重定向或更新 Spec

    IDLE --> COMPLETED: 任务目标收敛完成
    RUNNING --> COMPLETED: 最终产物验收通过
    IDLE --> TERMINATED: 顶层调用 terminate_agent
    BLOCKED --> TERMINATED: 预算耗尽或被替代
    RUNNING --> FAILED: 超时或超过最大重试次数
```

---

## 3. 核心数据模型（`src/agentteamgraph/core/schemas.py`）

所有新增模型均采用 Pydantic v2（`>=2.8.0`），并**必须**同步注册到 `src/agentteamgraph/graph/runtime.py` 的 `_ALLOWED_MSGPACK_MODULES` 白名单中，确保 `JsonPlusSerializer` 安全反序列化检查点。

### 3.1 通用控制面 Schema

```python
class AgentStatus(StrEnum):
    PROPOSED = "proposed"
    IDLE = "idle"
    RUNNING = "running"
    WAITING_HITL = "waiting_hitl"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    TERMINATED = "terminated"
    FAILED = "failed"


class ExecutionMode(StrEnum):
    LANGGRAPH_PROMPT = "langgraph_prompt"  # 动态 Prompt 驱动子 Agent
    PACK_SUBGRAPH = "pack_subgraph"        # 内置/预设编译子图
    WORKER_ADAPTER = "worker_adapter"      # 直接调度 Layer-2 执行适配器
    DEEP_AGENT = "deep_agent"              # v0.3-dev：L1 Deep Agents 团队主管（可驱动 L2 子成员）


class WorkspaceAccessMode(StrEnum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class WorkspaceMount(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ws"))
    name: str
    root_path: str                         # 本地工程根目录（由 PolicyEngine 规范化校验）
    repo_url: str | None = None            # 可选 GitHub/远程仓库地址
    access_mode: WorkspaceAccessMode = WorkspaceAccessMode.READ_ONLY
    allowed_globs: list[str] = Field(default_factory=lambda: ["**/*"])
    denied_globs: list[str] = Field(
        default_factory=lambda: [".env*", ".local/**", ".git/**", "**/*.pem", "**/*.key"]
    )
    description: str = ""


class ExecutionBudget(BaseModel):
    max_rounds: int = Field(default=3, ge=1, le=20)
    max_spawned_agents: int = Field(default=8, ge=1, le=32)
    max_tree_depth: int = Field(default=2, ge=1, le=4)
    max_concurrent_agents: int = Field(default=4, ge=1, le=16)
    default_task_timeout_seconds: int = Field(default=180, ge=10, le=1800)


class AgentSpec(BaseModel):
    agent_id: str = Field(default_factory=lambda: new_id("agt"))
    mission_id: str = ""
    parent_id: str | None = None           # 顶层决策 Agent 为 None
    depth: int = Field(default=0, ge=0)
    name: str
    role: str
    mission: str
    system_prompt: str
    output_contract: str = "Return concise structured findings, evidence paths, and actionable recommendations."

    # 权限边界（严格从父级单调衰减）
    workspace_ids: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    allowed_adapters: list[AdapterType] = Field(default_factory=lambda: [AdapterType.EXECPLAN_EXPORT])
    allowed_local_tools: list[str] = Field(default_factory=list)
    allowed_mcp_servers: list[str] = Field(default_factory=list)
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY

    # 运行时配置
    execution_mode: ExecutionMode = ExecutionMode.LANGGRAPH_PROMPT
    pack_id: str | None = None             # 仅 execution_mode == PACK_SUBGRAPH 时使用
    model_tier: Literal["fast", "reasoning", "worker"] = "worker"
    context_mode: Literal["isolated", "fork"] = "isolated"
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=1, ge=0, le=3)

    # 生命周期元数据
    status: AgentStatus = AgentStatus.PROPOSED
    created_by: str = "executive_orchestrator"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    termination_reason: str = ""


class AgentAssignment(BaseModel):
    assignment_id: str = Field(default_factory=lambda: new_id("asg"))
    mission_id: str
    agent_id: str
    round_index: int = Field(default=1, ge=1)
    title: str
    instruction: str
    focus_paths: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    dry_run: bool = True


class AgentFeedback(BaseModel):
    assignment_id: str
    agent_id: str
    agent_name: str
    round_index: int
    status: Literal["completed", "blocked", "failed"]
    summary: str
    key_findings: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    proposed_work_orders: list[WorkOrder] = Field(default_factory=list)
    proposed_subagents: list[AgentSpec] = Field(default_factory=list)
    needs_human_input: bool = False
    human_question: str = ""
    completed_at: str = Field(default_factory=utc_now_iso)


class MissionSpec(BaseModel):
    mission_id: str = Field(default_factory=lambda: new_id("msn"))
    title: str
    raw_prompt: str                        # 用户输入的自然语言原始提示词
    executive_role: str = "Chief Engineering & Strategy Orchestrator"
    objective: str
    success_criteria: list[str] = Field(default_factory=list)
    workspaces: list[WorkspaceMount] = Field(default_factory=list)
    budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    preset: str | None = None              # 可选预设 ID（如 solo_founder、software_delivery）
    policy_rules: list[str] = Field(default_factory=list)
    adapters: AdaptersConfig = Field(default_factory=AdaptersConfig)
    metadata: dict[str, Any] = Field(default_factory=dict)  # 预设扩展字段（如 RevenueGoal）


class EvaluationVerdict(BaseModel):
    round_index: int
    decision: Literal["converge", "iterate", "spawn_and_iterate", "escalate_hitl", "abort_budget"]
    summary: str
    completed_criteria: list[str] = Field(default_factory=list)
    remaining_gaps: list[str] = Field(default_factory=list)
    next_assignments: list[AgentAssignment] = Field(default_factory=list)
    spawn_requests: list[AgentSpec] = Field(default_factory=list)
    terminate_agent_ids: list[str] = Field(default_factory=list)
    work_orders_for_approval: list[WorkOrder] = Field(default_factory=list)
```

### 3.2 v0.1 → v0.2 模型兼容映射

| v0.1 概念 | v0.2 通用概念 | 向后兼容策略 |
| --- | --- | --- |
| `PortfolioConfig` | `MissionSpec` | `MissionSpec.from_portfolio(portfolio)` 将 `RevenueGoal` 存入 `metadata["north_star"]`，并将仓库挂载为 `WorkspaceMount`。 |
| `TrackConfig` + `TrackPack` | `AgentSpec`（`PACK_SUBGRAPH` 或 `LANGGRAPH_PROMPT`） | 旧赛道转换为预注册 `AgentSpec`，指向 `presets/solo_founder/*`。 |
| `TrackDiagnosis` | `AgentFeedback` | 保留在 `presets/solo_founder`；`AgentFeedback` 统一承载发现、证据路径与阻塞项。 |
| `WorkOrder` | `WorkOrder`（外部副作用工单） | 保持不变；仅增量补充可选默认值字段 `agent_id: str = ""` 与 `workspace_id: str = ""`，确保现有适配器与测试零破坏。 |
| `ExecutivePlan` | 泛化后的 `ExecutivePlan` | 增量可选字段扩展，保证现有 CLI、Web UI 与 `AppStore` 查询平滑兼容。 |

---

## 4. LangGraph 状态与节点契约（`src/agentteamgraph/graph/`）

### 4.1 `MissionGraphState`（`src/agentteamgraph/graph/state.py`）

```python
def _merge_agents(
    existing: dict[str, AgentSpec] | None,
    incoming: dict[str, AgentSpec] | None,
) -> dict[str, AgentSpec]:
    merged = dict(existing or {})
    if incoming:
        merged.update(incoming)
    return merged


class MissionGraphState(TypedDict, total=False):
    mission: MissionSpec
    thread_id: str
    plan_id: str
    round_index: int
    demo_mode: bool
    dry_run: bool

    telemetry: list[RepoTelemetry]
    agents_by_id: Annotated[dict[str, AgentSpec], _merge_agents]
    pending_spawns: list[AgentSpec]
    active_assignments: list[AgentAssignment]

    all_feedbacks: Annotated[list[AgentFeedback], operator.add]
    verdicts: Annotated[list[EvaluationVerdict], operator.add]

    work_orders: list[WorkOrder]
    approval_decisions: list[ApprovalDecision]
    dispatch_results: list[DispatchResult]

    executive_plan: ExecutivePlan | None
    node_trace: Annotated[list[str], operator.add]
```

> **检查点重放说明**：在 `feedback_evaluator` 中按 `round_index` 过滤当前轮次反馈（`[f for f in state["all_feedbacks"] if f.round_index == state["round_index"]]`），避免直接修改 `operator.add` 累加列表，确保 `AsyncSqliteSaver` 断点恢复具备确定性。

### 4.2 节点职责与 LangGraph 原语映射

| 节点 | 核心职责 | 使用的 LangGraph 原语 |
| --- | --- | --- |
| `compile_mission_manifest` | 将自然语言 Prompt + 工程路径编译为 `MissionSpec`，初始化顶层决策 Agent（`depth=0`），加载可选预设。 | 异步节点 + `ModelRouter.structured_invoke(..., fallback_factory=...)`。 |
| `scan_workspaces` | 在 `WorkspaceMount` 白名单范围内扫描本地目录与可选 GitHub 仓库（`AGENTS.md`、`TASKS.md`、提交记录、目录结构）。 | 异步节点（`LocalWorkspaceScanner` + 现有 `PortfolioScanner`）。 |
| `executive_orchestrator` | 规划本轮 Agent 编排：经 `PolicyEngine` 校验并注册 `spawn_requests`，终止冗余 Agent，生成本轮 `AgentAssignment`。 | 返回 `Command(update=..., goto=[Send("execute_subagent", payload, timeout=spec.timeout_seconds), ...])` 或转交 `hitl_approval_gate`。 |
| `execute_subagent` | 按 `AgentSpec.execution_mode`（`LANGGRAPH_PROMPT` / `PACK_SUBGRAPH` / `WORKER_ADAPTER`）执行单个受限子 Agent 并返回 `AgentFeedback`。 | 并行 `Send()` 目标节点，继承父图 Checkpointer。 |
| `feedback_evaluator` | 对照 `mission.success_criteria` 与 `mission.budget` 验收本轮反馈，输出 `EvaluationVerdict`。 | 返回 `Command(update=..., goto=...)` 决定继续迭代、触发 HITL 还是收敛结束。 |
| `hitl_approval_gate` | 拦截写权限子 Agent 创建与外部副作用 `WorkOrder`，输出精确预览并等待人工决策。 | `interrupt(payload.model_dump(mode="json"))` + `Command(resume=...)`，缺省默认 `REJECT`，编辑后重跑策略与护栏校验。 |
| `worker_dispatcher` | 通过 `AdapterRegistry` 执行已批准的 `WorkOrder`（`execplan_export`、`github_issue`、`cli_agent`、`local_tool`、`mcp_tool`），强制路径边界检查。 | 异步节点，将 `DispatchResult` 回传 `feedback_evaluator`。 |
| `executive_report_writer` | 汇总最终 Markdown 决策报告（Agent 组织树、验收结论、关键发现、已执行动作、遗留阻塞）写入 `.local/artifacts/briefs/` 并落库 `AppStore`。 | 异步节点 → `END`。 |

---

## 5. 安全治理、路径沙箱与护栏（`src/agentteamgraph/core/policy.py`）

顶层 Agent 一旦具备“动态创建子 Agent + 绑定真实本地工程路径”的能力，安全边界必须靠代码硬约束，绝不能依赖提示词自觉。

### 5.1 权限单调衰减（Monotonic Permission Attenuation）
当父级 Agent `P` 请求创建子 Agent `C` 时，`PolicyEngine.validate_spawn(mission, P, C, active_agents)` 强制校验：
1. **树深与数量上限**：`C.depth == P.depth + 1 <= mission.budget.max_tree_depth` 且 `len(active_agents) < mission.budget.max_spawned_agents`。
2. **风险等级不升权**（`READ_ONLY < WRITE_LOW < WRITE_HIGH`）：`RISK_ORDER[C.risk_ceiling] <= RISK_ORDER[P.risk_ceiling]`。
3. **工程路径沙箱**：`set(C.workspace_ids) <= set(P.workspace_ids)`；所有 `C.allowed_paths` 经 `Path(p).resolve(strict=False)` 规范化后必须满足 `is_relative_to(mounted_root)`，拦截 `..` 路径穿越、跨盘符与符号链接逃逸；`.env*`、`.local/**`、`.git/**`、私钥文件默认全局禁止。
4. **适配器与工具子集化**：`C.allowed_adapters`、`C.allowed_local_tools`、`C.allowed_mcp_servers` 必须严格为 `P` 权限的子集。

### 5.2 两级自主与审批策略
- **自动放行（零打扰）**：创建 `READ_ONLY` 子 Agent（`allowed_adapters <= {EXECPLAN_EXPORT}`）并在挂载目录内执行只读分析与反馈闭环。
- **强制 HITL 中断（`interrupt()`）**：
  - 创建申请 `WRITE_LOW` / `WRITE_HIGH` 或 `READ_WRITE` 目录权限的子 Agent；
  - 派发任何外部副作用 `WorkOrder`，保留默认 `REJECT` 的 Fail-Closed 语义，并在人工编辑后重新执行可插拔 `GuardrailHook`（将 v0.1 的 `enforce_quant_safety_guardrail` 泛化为通用护栏协议）。

---

## 6. 顶层管理 Tool 契约（内部编排 + 零 Key MCP）

统一的业务服务层（`MissionService` 与 `AgentManagerService`）同时支撑内部 LangGraph 编排、`atg` CLI 以及零 API Key 的 `FastMCP` 服务端（`src/agentteamgraph/mcp_server/server.py`）。

### 6.1 v0.2 控制面 MCP 工具清单

| 工具名 | 关键参数 | 行为与安全约束 |
| --- | --- | --- |
| `atg_init_mission` | `prompt`, `workspace_paths`, `executive_role=""`, `preset=""`, `max_rounds=3` | 将自然语言 Prompt 与工程路径编译为 `MissionSpec`，初始化顶层决策 Agent 并落库。 |
| `atg_spawn_agent` | `mission_id`, `parent_id`, `name`, `role`, `system_prompt`, `workspace_ids`, `allowed_paths=[]`, `allowed_adapters=["execplan_export"]`, `risk_ceiling="read_only"` | 经 `PolicyEngine.validate_spawn` 校验；只读立即激活，写权限置为 `PROPOSED` 等待 HITL。 |
| `atg_list_agents` | `mission_id=""`, `status=""`, `parent_id=""` | 返回分层 Agent 组织树与实时生命周期状态。 |
| `atg_update_agent` | `agent_id`, `system_prompt=""`, `status=""`, `allowed_paths_json=""`, `timeout_seconds=0` | 暂停、恢复或重定向子 Agent，禁止任何形式提权。 |
| `atg_terminate_agent` | `agent_id`, `reason`, `cascade=True` | 终止目标子 Agent（可选级联终止其下级 Agent）并写入审计日志。 |
| `atg_assign_task` | `agent_id`, `title`, `instruction`, `acceptance_criteria_json="[]"`, `dry_run=True` | 向指定受管子 Agent 派发 `AgentAssignment` 并记录结构化 `AgentFeedback`。 |
| `atg_run_mission` | `mission_id`, `instruction=""`, `dry_run=True` | 启动 LangGraph 自主反馈闭环，运行至收敛或触发 HITL `interrupt()`。 |
| `atg_resume_approval` | `thread_id`, `action="approve_all"`, `decisions_json=""` | 通过 `Command(resume=...)` 恢复中断，同时支持审批 `WorkOrder` 与写权限子 Agent 创建。 |
| `atg_get_mission_report` | `mission_id`, `include_agent_feedbacks=True` | 获取决策摘要、各轮验收结论、Agent 状态树、阻塞项与产物路径。 |

### 6.2 v0.1 兼容保留
现有 8 个 `atg_portfolio_*` MCP 工具继续保留为轻量兼容封装，底层转发至 `presets/solo_founder`，在 v0.x 周期内保持兼容。

---

## 7. SQLite 存储演进（`src/agentteamgraph/storage/app_store.py`）

保留现有 7 张表不动，增量追加 **4 张控制面表**：

```sql
CREATE TABLE IF NOT EXISTS missions (
    mission_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_prompt TEXT NOT NULL,
    preset TEXT,
    status TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS managed_agents (
    agent_id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    parent_id TEXT,
    depth INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    risk_ceiling TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_assignments (
    assignment_id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    round_index INTEGER NOT NULL,
    status TEXT NOT NULL,
    assignment_json TEXT NOT NULL,
    feedback_json TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS mission_rounds (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    round_index INTEGER NOT NULL,
    decision TEXT NOT NULL,
    verdict_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_managed_agents_mission ON managed_agents(mission_id, parent_id);
CREATE INDEX IF NOT EXISTS idx_assignments_mission_round ON agent_assignments(mission_id, round_index);
```

---

## 8. 目录结构与 `presets/` 迁移方案

```text
src/agentteamgraph/
├── core/
│   ├── config.py                  # RuntimeSettings（保持不变）
│   ├── llm.py                     # ModelRouter（保持不变）
│   ├── schemas.py                 # v0.2 通用 Schema + v0.1 兼容模型
│   ├── policy.py                  # 新增：PolicyEngine、路径沙箱、权限衰减、GuardrailHook
│   └── prompt_compiler.py         # 新增：自然语言 Prompt + 工程路径 -> MissionSpec 与初始 AgentSpec
├── agents/                        # 新增：动态子 Agent 运行时与生命周期管理
│   ├── manager.py                 # AgentManagerService（spawn / list / update / terminate）
│   ├── prompt_runner.py           # 受限 Prompt 驱动子 Agent 执行器
│   └── preset_loader.py           # 声明式 YAML/MD 预设与可选 TrackPack 加载器
├── graph/
│   ├── state.py                   # MissionGraphState + 旧版 PortfolioGraphState
│   ├── orchestrator_graph.py      # 新增：v0.2 通用自主监督与反馈闭环图
│   ├── ceo_graph.py               # 兼容封装，转发至 orchestrator_graph + solo_founder 预设
│   └── runtime.py                 # 兼容 MissionSpec 与 PortfolioConfig，扩展 msgpack 白名单
├── adapters/                      # 复用现有 5 类 Layer-2 适配器（补齐 PolicyEngine 路径校验）
├── scanners/
│   ├── local_scanner.py           # 新增：通用本地工程目录 / Git / Markdown / 测试扫描器
│   ├── github_scanner.py          # 复用现有 GitHub 扫描器
│   └── spec_parser.py           # 复用现有 AGENTS.md / TASKS.md / PLANS.md 解析器
├── presets/                       # 新增：可插拔领域预设
│   ├── software_delivery/         # 声明式 YAML 预设（Tech Lead + 架构/测试/发布子 Agent）
│   ├── research_team/             # 声明式 YAML 预设（首席研究员 + 资料/质疑/综合子 Agent）
│   └── solo_founder/              # 从 v0.1 packs/ 迁移而来（content_media / quant_research / opportunity_discovery）
├── packs/                         # 向 presets/solo_founder/packs/ 的兼容重导出层
├── mcp_server/server.py           # 9 个通用 atg_* 控制面工具 + 8 个旧版 atg_portfolio_* 兼容别名
├── cli/main.py                    # 新增 `atg mission` 与 `atg agent` 子命令，保留旧命令
├── server/app.py                  # 新增 `/api/missions`、`/api/agents`、`/api/rounds` 接口
└── storage/app_store.py           # 新增 4 张控制面表
```

---

## 9. 分阶段实施路线与验收测试

| 里程碑 | 核心范围 | 关键验收测试 |
| --- | --- | --- |
| **v0.2.0 — 通用控制面与动态派生** | 通用 Schema、`PolicyEngine`、`AgentManagerService`、`prompt_runner.py`、4 张新 `AppStore` 表、`presets/solo_founder/` 迁移、`atg mission`/`atg agent` CLI、9 个 `atg_*` MCP 工具。 | `test_policy_attenuation.py`、`test_agent_lifecycle.py`，以及现有 7 套 v0.1 测试全绿。 |
| **v0.3.0 — 有界自主闭环与前端组织树** | `orchestrator_graph.py`、单任务 `Send(..., timeout=...)`、预算熔断、`MissionPromptBar.tsx` + `AgentTreePanel.tsx`、`software_delivery` 与 `research_team` 声明式预设。 | `test_autonomous_feedback_loop.py`、`test_offline_demo_mission.py`。 |
| **v0.4.0 — 完整演示与社区发布** | 多仓库 `Software Delivery` 60 秒 GIF 演示、LangSmith Studio 视图、Release Notes 与社区首发。 | `ruff check`、`mypy src`、`pytest`、`atg demo` 与 `atg mcp` 端到端冒烟测试。 |

---

## 10. 设计权衡与非目标（Non-Goals）

- **有界自主而非失控死循环**：每个任务必须显式配置 `max_rounds`、`max_spawned_agents`、`max_tree_depth` 与单任务超时；无限制自我繁殖是明确的非目标。
- **做控制面，不重复造编码 CLI 轮子**：AgentTeamGraph 并非要替代 Claude Code、Codex 或 IDE Agent，而是通过 Layer-2 `WorkerAdapters` 与 `FastMCP` 统一编排、限权、审计并把关它们的执行。
- **本地优先与隐私隔离**：工程路径、凭证、SQLite 数据库与生成的决策简报始终严格隔离在 gitignored 的 `.local/` 目录中。

---

## 11. `v0.3.0-dev` 扩展：三层 Deep Agents 团队主管架构（`dev` 分支）

在不破坏任何 v0.1 / v0.2 接口的前提下，`v0.3.0-dev` 新增了 `ExecutionMode.DEEP_AGENT`，使 L1 专职主管可作为 **Deep Agents 团队主管**（通过 `uv sync --extra deepagents` 安装可选依赖 `deepagents[quickjs]`）运行，并在受限沙箱内动态调度 **L2 子 Agent 团队成员**。

### 11.1 三层执行拓扑

```mermaid
flowchart TD
    L0["L0：AgentTeamGraph 顶层决策控制面 (LangGraph StateGraph + PolicyEngine + HITL + AppStore)"]
    L0 -->|"Send() 扇出"| L1A["L1：architecture_security_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]
    L0 -->|"Send() 扇出"| L1B["L1：qa_release_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]

    L1A -->|"task() 并行扇出"| L2A1["L2：code_reviewer (SubAgentProfile)"]
    L1A -->|"task() 并行扇出"| L2A2["L2：security_auditor (SubAgentProfile)"]
    L1B -->|"task() 并行扇出"| L2B1["L2：test_gap_analyst (SubAgentProfile)"]
    L1B -->|"task() 并行扇出"| L2B2["L2：release_checker (SubAgentProfile)"]

    L1A -->|"AgentFeedback"| L0Eval["L0：feedback_evaluator 与默认拒绝 HITL 闸门"]
    L1B -->|"AgentFeedback"| L0Eval
    L0Eval -->|"批准后的工单"| Adapters["Layer-2 执行适配器 (ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP)"]
```

### 11.2 Schema、策略映射与接入契约
- **增量 Schema（`core/schemas.py`）**：
  - `ExecutionMode.DEEP_AGENT = "deep_agent"`
  - `SubAgentProfile(BaseModel)`：包含 `name`、`description`、`system_prompt`、`mode: Literal["isolated", "fork"] = "isolated"` 与可选 `model_tier: Literal["fast", "reasoning", "worker"] | None = None`。
  - `AgentSpec` 增量扩展 `subagent_profiles: list[SubAgentProfile]`（默认 `[]`）与 `use_code_interpreter: bool = True`。
- **安全边界桥接（`PolicyEngine` → Deep Agents）**：
  - 将 `AgentSpec.risk_ceiling`、`allowed_paths` 与 `WorkspaceMount.denied_globs`（`.env*`、`.local/**`、`.git/**`、`*.pem`、`*.key`）映射为 Deep Agents `FilesystemPermission` 规则，确保 L1 主管与 L2 成员均无法越权读写或访问敏感文件。
  - 当 `use_code_interpreter=True` 且安装了 `deepagents[quickjs]` 时，L1 主管可通过 QuickJS `CodeInterpreterMiddleware` 使用 `task()` 并行扇出 L2 `SubAgentProfile` 成员；在 `--demo` 模式或未安装该可选依赖时，自动优雅回退至确定性执行路径。
- **旗舰三层预设（`presets/deep_engineering_team/preset.yaml`）**：
  - 在 `BUILTIN_PRESET_IDS` 中注册 `deep_engineering_team`，内置两位只读 L1 Deep Agent 团队主管：
    - `architecture_security_lead` → L2 `code_reviewer`、`security_auditor`
    - `qa_release_lead` → L2 `test_gap_analyst`、`release_checker`
- **CLI 与 MCP 透出**：
  - `atg agent spawn` 增量新增 `--execution-mode`、`--members-json` 与 `--code-interpreter/--no-code-interpreter`。
  - `atg_spawn_agent` MCP 工具增量新增向后兼容的可选参数 `execution_mode="langgraph_prompt"`、`subagent_profiles_json="[]"` 与 `use_code_interpreter=True`。
