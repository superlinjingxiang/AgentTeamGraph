# AgentTeamGraph v0.2 Architecture Blueprint

[简体中文](./ARCHITECTURE_V0.2.zh-CN.md) | English

> **Evolving AgentTeamGraph from a Vertical Solo-Founder Chief-of-Staff into a Prompt-Driven Hierarchical Multi-Agent Control Plane**

---

## 1. Design Goal & Positioning Shift

### Background
AgentTeamGraph v0.1 already implements a production-oriented LangGraph runtime (`StateGraph`, parallel `Send()` fan-out, native `interrupt()` + `Command(resume=...)` HITL approvals, `AsyncSqliteSaver`, dual-layer `WorkerAdapters`, and zero-API-key `FastMCP` mode). However, its domain schemas and built-in packs are tightly coupled to a 3-track solo-founder revenue narrative (`PortfolioConfig`, `RevenueGoal`, `content_media` / `quant_research` / `opportunity_discovery`).

### v0.2 Target Vision
Generalize AgentTeamGraph into a **prompt-driven, top-level executive multi-agent control plane** where:
1. **Minimal User Input**: The user provides a concise **Prompt + local/remote project paths** (defining top-level roles, objectives, workspace boundaries, and guardrails).
2. **Dynamic Sub-Agent Creation & Lifecycle Management**: The top-level executive team dynamically spawns, configures, scopes, assigns, redirects, and terminates specialist sub-agents at runtime — without writing custom Python subgraphs for every new domain.
3. **Bounded Autonomous Feedback Loop**: Sub-agents inspect or act within scoped project paths and return structured feedback; the executive team evaluates results, iterates/re-assigns or spawns follow-up specialists autonomously, and converges into a concise executive report.
4. **Fail-Closed Governance**: Read-only discovery runs autonomously, while write-capable spawns and external side effects enforce **monotonic permission attenuation**, **path sandboxing**, and **LangGraph `interrupt()` HITL approval**.

### Core Architectural Invariants
- **Native LangGraph Primitives (No Deprecated APIs)**: Built on LangGraph `StateGraph`, `Command(update=..., goto=...)`, `Send(node, arg, timeout=...)`, `interrupt(value, ...)`, and `AsyncSqliteSaver`. Explicitly avoids the deprecated `langgraph-supervisor` package.
- **Dual-Store Separation (Preserved from v0.1)**: Execution checkpoints and resumable interrupts live in LangGraph's `AsyncSqliteSaver` (`checkpoints.sqlite`), while queryable agent trees, specs, round histories, and UI views live in `AppStore` (`app.sqlite`).
- **Backward-Compatible Evolution**: The existing solo-founder workflow (`content_media`, `quant_research`, `opportunity_discovery`, `RevenueLedger`, and `atg_portfolio_*` MCP tools) migrates cleanly into `presets/solo_founder/` as an official reference preset.

---

## 2. System Architecture & Runtime Loops

### 2.1 Layered Control Plane

```mermaid
flowchart TD
    User["User Input: Prompt + Roles + Project Paths"] --> Entry["Entry Layer (atg CLI / FastMCP Zero-Key / Web UI / LangGraph Studio)"]
    Entry --> Compile["Prompt Compiler & Manifest Validator"]
    Compile --> Policy["PolicyEngine (Path Sandbox + Permission Attenuation + Budgets)"]
    Policy --> Exec["Top-Level Executive Team (LangGraph StateGraph)"]

    subgraph ControlPlane["Governance & Dual Persistence"]
        CP["AsyncSqliteSaver (Checkpoints & Interrupts)"]
        Store["AppStore SQLite (Missions / Agents / Assignments / Rounds / Approvals)"]
        HITL["HITL Gate (LangGraph interrupt + Command resume)"]
    end

    Exec <--> ControlPlane
    Exec -->|"Command(goto=[Send(...)]) Parallel Fan-Out"| Sub["Dynamic Sub-Agent Runner Pool"]

    subgraph Runners["Pluggable Execution Backends"]
        R1["PromptSubAgentRunner (Dynamic LLM / Subgraph)"]
        R2["Preset Pack Subgraphs (presets/solo_founder etc.)"]
        R3["Layer-2 Worker Adapters (ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP)"]
    end

    Sub --> R1
    Sub --> R2
    Sub --> R3
    R1 --> Eval["Feedback Evaluator & Supervisor Loop"]
    R2 --> Eval
    R3 --> Eval
    Eval -->|"Iterate / Spawn / Redirect"| Exec
    Eval -->|"Converged"| Report["Executive Report & Artifacts"]
```

### 2.2 LangGraph Autonomous State Machine (`orchestrator_graph.py`)

```mermaid
flowchart LR
    START(["START"]) --> Compile["compile_mission_manifest"]
    Compile --> Scan["scan_workspaces"]
    Scan --> Plan["executive_orchestrator"]

    Plan -->|"Read-only tasks: Send(..., timeout=...)"| RunSub["execute_subagent"]
    Plan -->|"Write spawn or WorkOrder needs approval"| HITL["hitl_approval_gate (interrupt)"]
    Plan -->|"No further actions"| Report["executive_report_writer"]

    RunSub --> Eval["feedback_evaluator"]
    Eval -->|"iterate / spawn_and_iterate (within budget)"| Plan
    Eval -->|"proposed WorkOrders / escalation"| HITL
    Eval -->|"converge / abort_budget"| Report

    HITL -->|"Command(resume): approved WorkOrders"| Dispatch["worker_dispatcher"]
    HITL -->|"Command(resume): approved write-agent spawns"| Plan
    HITL -->|"Command(resume): all rejected"| Report

    Dispatch --> Eval
    Report --> END(["END"])
```

> **Why `StateGraph` + `Send()` instead of hiding sub-agents inside opaque tool calls?**
> Invoking sub-agents through explicit graph edges and `Send()` preserves static subgraph inspection (`get_state(config, subgraphs=True)`), per-task hard timeouts (`Send(node, arg, timeout=...)`), parallel map-reduce execution, and clean checkpointer propagation — while letting each sub-agent run either isolated (`compile()`) or stateful (`compile(checkpointer=True)`).

### 2.3 Managed Sub-Agent Lifecycle

```mermaid
stateDiagram-v2
    [*] --> PROPOSED: Executive calls spawn_agent
    PROPOSED --> IDLE: Policy check passed (read_only) or HITL approved
    PROPOSED --> TERMINATED: Policy denied or HITL rejected

    IDLE --> RUNNING: Assigned AgentAssignment
    RUNNING --> WAITING_HITL: Proposes write WorkOrder or escalates
    WAITING_HITL --> RUNNING: Command(resume) approved / edited
    WAITING_HITL --> BLOCKED: Rejected with rework note
    RUNNING --> BLOCKED: Unrecoverable error / missing input
    RUNNING --> IDLE: Assignment completed, reusable in next round
    BLOCKED --> RUNNING: Executive redirects or updates spec

    IDLE --> COMPLETED: Mission converged
    RUNNING --> COMPLETED: Final deliverable accepted
    IDLE --> TERMINATED: Executive calls terminate_agent
    BLOCKED --> TERMINATED: Budget exhausted or superseded
    RUNNING --> FAILED: Exceeds timeout or max_retries
```

---

## 3. Core Data Models (`src/agentteamgraph/core/schemas.py`)

All new models follow Pydantic v2 (`>=2.8.0`) and **must** be registered in `_ALLOWED_MSGPACK_MODULES` in `src/agentteamgraph/graph/runtime.py` so `JsonPlusSerializer` safely deserializes checkpoints.

### 3.1 Generic Control-Plane Schemas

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
    LANGGRAPH_PROMPT = "langgraph_prompt"  # Dynamic prompt-driven sub-agent
    PACK_SUBGRAPH = "pack_subgraph"        # Built-in / preset compiled subgraph
    WORKER_ADAPTER = "worker_adapter"      # Direct Layer-2 adapter invocation
    DEEP_AGENT = "deep_agent"              # v0.3-dev: L1 Deep Agents Team Lead with L2 subagents


class WorkspaceAccessMode(StrEnum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class WorkspaceMount(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ws"))
    name: str
    root_path: str                         # Local directory path (canonicalized by PolicyEngine)
    repo_url: str | None = None            # Optional GitHub/remote reference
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
    parent_id: str | None = None           # None for top-level executive agents
    depth: int = Field(default=0, ge=0)
    name: str
    role: str
    mission: str
    system_prompt: str
    output_contract: str = "Return concise structured findings, evidence paths, and actionable recommendations."

    # Scoped permissions (strictly attenuated from parent)
    workspace_ids: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    allowed_adapters: list[AdapterType] = Field(default_factory=lambda: [AdapterType.EXECPLAN_EXPORT])
    allowed_local_tools: list[str] = Field(default_factory=list)
    allowed_mcp_servers: list[str] = Field(default_factory=list)
    risk_ceiling: RiskLevel = RiskLevel.READ_ONLY

    # Execution behavior
    execution_mode: ExecutionMode = ExecutionMode.LANGGRAPH_PROMPT
    pack_id: str | None = None             # Only when execution_mode == PACK_SUBGRAPH
    model_tier: Literal["fast", "reasoning", "worker"] = "worker"
    context_mode: Literal["isolated", "fork"] = "isolated"
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=1, ge=0, le=3)

    # Lifecycle metadata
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
    raw_prompt: str                        # Original natural-language user prompt
    executive_role: str = "Chief Engineering & Strategy Orchestrator"
    objective: str
    success_criteria: list[str] = Field(default_factory=list)
    workspaces: list[WorkspaceMount] = Field(default_factory=list)
    budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    preset: str | None = None              # Optional preset ID (e.g. "solo_founder", "software_delivery")
    policy_rules: list[str] = Field(default_factory=list)
    adapters: AdaptersConfig = Field(default_factory=AdaptersConfig)
    metadata: dict[str, Any] = Field(default_factory=dict)  # Preset-specific config (e.g. RevenueGoal)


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

### 3.2 v0.1 → v0.2 Model Mapping

| v0.1 Concept | v0.2 General Concept | Backward Compatibility Strategy |
| --- | --- | --- |
| `PortfolioConfig` | `MissionSpec` | `MissionSpec.from_portfolio(portfolio)` stores `RevenueGoal` in `metadata["north_star"]` and mounts repos as `WorkspaceMount`. |
| `TrackConfig` + `TrackPack` | `AgentSpec` (`execution_mode=PACK_SUBGRAPH` or `LANGGRAPH_PROMPT`) | Legacy tracks convert into pre-registered `AgentSpec` records backed by `presets/solo_founder/*`. |
| `TrackDiagnosis` | `AgentFeedback` | Preserved in `presets/solo_founder`; `AgentFeedback` carries generic findings, evidence paths, and blockers. |
| `WorkOrder` | `WorkOrder` (external side-effect action) | Unchanged; adds optional `agent_id: str = ""` and `workspace_id: str = ""` with defaults so existing adapters and tests remain compatible. |
| `ExecutivePlan` | Generalized `ExecutivePlan` | Additive optional fields keep existing CLI, Web UI, and `AppStore` queries working seamlessly. |

---

## 4. LangGraph State & Node Contracts (`src/agentteamgraph/graph/`)

### 4.1 `MissionGraphState` (`src/agentteamgraph/graph/state.py`)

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

> **Deterministic Replay Note**: Filter current-round feedback by `round_index` (`[f for f in state["all_feedbacks"] if f.round_index == state["round_index"]]`) instead of mutating an `operator.add` reducer list, ensuring safe checkpoint replay on `AsyncSqliteSaver` resume.

### 4.2 Node Responsibilities

| Node | Primary Responsibility | LangGraph Primitive |
| --- | --- | --- |
| `compile_mission_manifest` | Parse raw prompt + workspace paths into validated `MissionSpec`, initialize root executive `AgentSpec` (`depth=0`), and load optional preset agents. | Async node + `ModelRouter.structured_invoke(..., fallback_factory=...)`. |
| `scan_workspaces` | Scan mounted local directories and optional GitHub repos (`AGENTS.md`, `TASKS.md`, git commits, directory structure) within `WorkspaceMount` globs. | Async node (`LocalWorkspaceScanner` + existing `PortfolioScanner`). |
| `executive_orchestrator` | Decide team topology for `round_index`: validate `spawn_requests` via `PolicyEngine`, terminate unneeded agents, emit `AgentAssignment` batch. | `Command(update=..., goto=[Send("execute_subagent", payload, timeout=spec.timeout_seconds), ...])` or `Command(goto="hitl_approval_gate")`. |
| `execute_subagent` | Execute one scoped sub-agent via `LANGGRAPH_PROMPT`, `PACK_SUBGRAPH`, or `WORKER_ADAPTER` and emit structured `AgentFeedback`. | Parallel `Send()` target with inherited checkpointer. |
| `feedback_evaluator` | Evaluate current-round `AgentFeedback` against `mission.success_criteria` and `mission.budget`; emit `EvaluationVerdict`. | `Command(update=..., goto=...)` to iterate, escalate to HITL, or converge. |
| `hitl_approval_gate` | Pause execution for write-capable `AgentSpec` spawns or external side-effect `WorkOrder`s with exact previews. | `interrupt(payload.model_dump(mode="json"))` + `Command(resume=...)` with fail-closed `REJECT` default and post-edit policy re-validation. |
| `worker_dispatcher` | Execute approved `WorkOrder`s via `AdapterRegistry` (`execplan_export`, `github_issue`, `cli_agent`, `local_tool`, `mcp_tool`) with path-containment enforcement. | Async node feeding `DispatchResult` back into `feedback_evaluator`. |
| `executive_report_writer` | Synthesize final Markdown executive report (team org tree, criteria coverage, findings, executed actions, open gaps) to `.local/artifacts/briefs/` and persist to `AppStore`. | Async node → `END`. |

---

## 5. Security, Path Sandboxing & Guardrails (`src/agentteamgraph/core/policy.py`)

Because top-level agents dynamically spawn sub-agents targeting real local directories, security is enforced programmatically — never by prompt instruction alone.

### 5.1 Monotonic Permission Attenuation
When parent agent `P` requests spawning child agent `C`, `PolicyEngine.validate_spawn(mission, P, C, active_agents)` enforces:
1. **Tree & Budget Bounds**: `C.depth == P.depth + 1 <= mission.budget.max_tree_depth` and `len(active_agents) < mission.budget.max_spawned_agents`.
2. **Risk Ceiling Monotonicity** (`READ_ONLY < WRITE_LOW < WRITE_HIGH`): `RISK_ORDER[C.risk_ceiling] <= RISK_ORDER[P.risk_ceiling]`.
3. **Workspace & Path Containment**: `set(C.workspace_ids) <= set(P.workspace_ids)`; every path in `C.allowed_paths` is canonicalized via `Path(p).resolve(strict=False)` and checked with `is_relative_to(mounted_root)` to reject `..` traversal, cross-drive access, and symlink escapes. Sensitive patterns (`.env*`, `.local/**`, `.git/**`, private keys) remain unconditionally denied.
4. **Adapter & Tool Subsetting**: `C.allowed_adapters`, `C.allowed_local_tools`, and `C.allowed_mcp_servers` must all be subsets of `P`'s entitlements.

### 5.2 Two-Tier Autonomy Policy
- **Auto-Approved (Zero Friction)**: Spawning `READ_ONLY` sub-agents (`allowed_adapters <= {EXECPLAN_EXPORT}`) inside mounted paths and running read-only analysis loops.
- **Mandatory HITL Interrupt (`interrupt()`)**:
  - Spawning any sub-agent requesting `WRITE_LOW` / `WRITE_HIGH` privileges or `READ_WRITE` workspace access.
  - Dispatching any external side-effect `WorkOrder`, preserving fail-closed `REJECT` defaults and post-edit re-validation via pluggable `GuardrailHook`s (generalizing v0.1's `enforce_quant_safety_guardrail`).

---

## 6. Management Tool Contracts (Internal + Zero-Key MCP)

The shared service layer (`MissionService` & `AgentManagerService`) powers internal LangGraph orchestration, the `atg` CLI, and the Zero-Key `FastMCP` server (`src/agentteamgraph/mcp_server/server.py`).

### 6.1 v0.2 Control-Plane MCP Tools

| Tool Name | Key Arguments | Behavior & Safety Rule |
| --- | --- | --- |
| `atg_init_mission` | `prompt`, `workspace_paths`, `executive_role=""`, `preset=""`, `max_rounds=3` | Compiles prompt + project paths into a validated `MissionSpec`, creates root executive agent, persists to `AppStore`. |
| `atg_spawn_agent` | `mission_id`, `parent_id`, `name`, `role`, `system_prompt`, `workspace_ids`, `allowed_paths=[]`, `allowed_adapters=["execplan_export"]`, `risk_ceiling="read_only"` | Enforces `PolicyEngine.validate_spawn`. Activates immediately if `read_only`; marks `PROPOSED` (awaiting HITL) if write-privileged. |
| `atg_list_agents` | `mission_id=""`, `status=""`, `parent_id=""` | Returns hierarchical agent org tree and live lifecycle state. |
| `atg_update_agent` | `agent_id`, `system_prompt=""`, `status=""`, `allowed_paths_json=""`, `timeout_seconds=0` | Pauses, resumes, or redirects a managed sub-agent; blocks privilege escalation. |
| `atg_terminate_agent` | `agent_id`, `reason`, `cascade=True` | Terminates target sub-agent (and optionally its descendants) with an audit log entry. |
| `atg_assign_task` | `agent_id`, `title`, `instruction`, `acceptance_criteria_json="[]"`, `dry_run=True` | Dispatches an `AgentAssignment` to a managed sub-agent and records structured `AgentFeedback`. |
| `atg_run_mission` | `mission_id`, `instruction=""`, `dry_run=True` | Runs the LangGraph autonomous feedback loop until convergence or HITL `interrupt()`. |
| `atg_resume_approval` | `thread_id`, `action="approve_all"`, `decisions_json=""` | Resumes paused `interrupt()` via `Command(resume=...)` for both `WorkOrder`s and write-capable spawns. |
| `atg_get_mission_report` | `mission_id`, `include_agent_feedbacks=True` | Returns executive summary, round verdicts, agent tree, open blockers, and artifact paths. |

### 6.2 Legacy Compatibility
All 8 v0.1 `atg_portfolio_*` MCP tools remain registered as thin compatibility wrappers backed by `presets/solo_founder` through v0.x.

---

## 7. SQLite Storage Evolution (`src/agentteamgraph/storage/app_store.py`)

All 7 existing v0.1 tables remain untouched. v0.2 appends **4 additive tables**:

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

## 8. Directory & `presets/` Migration Plan

```text
src/agentteamgraph/
├── core/
│   ├── config.py                  # RuntimeSettings (preserved)
│   ├── llm.py                     # ModelRouter (preserved)
│   ├── schemas.py                 # v0.2 generic schemas + v0.1 compatibility models
│   ├── policy.py                  # NEW: PolicyEngine, path sandboxing, permission attenuation, GuardrailHook
│   └── prompt_compiler.py         # NEW: Natural-language prompt + paths -> MissionSpec & initial AgentSpecs
├── agents/                        # NEW: Dynamic sub-agent runtime & lifecycle
│   ├── manager.py                 # AgentManagerService (spawn / list / update / terminate)
│   ├── prompt_runner.py           # Scoped prompt-driven sub-agent runner
│   └── preset_loader.py           # Declarative YAML/MD preset + optional TrackPack loader
├── graph/
│   ├── state.py                   # MissionGraphState + legacy PortfolioGraphState
│   ├── orchestrator_graph.py      # NEW: v0.2 general autonomous supervisor + feedback loop graph
│   ├── ceo_graph.py               # Compatibility wrapper delegating to orchestrator_graph + solo_founder preset
│   └── runtime.py                 # AgentTeamRuntime supporting MissionSpec & PortfolioConfig + msgpack allowlist
├── adapters/                      # Existing 5 Layer-2 adapters (adds PolicyEngine path validation)
├── scanners/
│   ├── local_scanner.py           # NEW: Generic local project tree / git / markdown / test scanner
│   ├── github_scanner.py          # Existing GitHub scanner
│   └── spec_parser.py           # Existing AGENTS.md / TASKS.md / PLANS.md parser
├── presets/                       # NEW: Pluggable domain presets
│   ├── software_delivery/         # Declarative YAML preset (Tech Lead + Architect / QA / Release Agents)
│   ├── research_team/             # Declarative YAML preset (Lead Analyst + Evidence / Critic / Synthesizer)
│   └── solo_founder/              # Migrated from v0.1 packs/ (content_media, quant_research, opportunity_discovery)
├── packs/                         # Re-export shim to presets/solo_founder/packs/
├── mcp_server/server.py           # 9 generic atg_* control-plane tools + 8 legacy atg_portfolio_* aliases
├── cli/main.py                    # Adds `atg mission` & `atg agent` commands alongside existing CLI
├── server/app.py                  # Adds `/api/missions`, `/api/agents`, `/api/rounds` endpoints
└── storage/app_store.py           # Adds 4 additive control-plane tables
```

---

## 9. Phased Roadmap & Verification Plan

| Milestone | Scope | Key Acceptance Tests |
| --- | --- | --- |
| **v0.2.0 — Core Control Plane & Dynamic Spawning** | Generic schemas, `PolicyEngine`, `AgentManagerService`, `prompt_runner.py`, 4 new `AppStore` tables, `presets/solo_founder/` migration, `atg mission` / `atg agent` CLI, 9 `atg_*` MCP tools. | `test_policy_attenuation.py`, `test_agent_lifecycle.py`, plus all 7 existing v0.1 test suites staying green. |
| **v0.3.0 — Autonomous Feedback Loop & Web Org Tree** | `orchestrator_graph.py`, per-task `Send(..., timeout=...)`, budget circuit-breakers, `MissionPromptBar.tsx` + `AgentTreePanel.tsx`, declarative `software_delivery` & `research_team` presets. | `test_autonomous_feedback_loop.py`, `test_offline_demo_mission.py`. |
| **v0.4.0 — Launch Polish & Demo Package** | Multi-repo `Software Delivery` 60s GIF demo, LangSmith Studio showcase, release notes & community launch. | `ruff check`, `mypy src`, `pytest`, end-to-end `atg demo` & `atg mcp` verification. |

---

## 10. Design Trade-offs & Non-Goals

- **Bounded Autonomy over Unconstrained Loops**: Every autonomous mission requires explicit `max_rounds`, `max_spawned_agents`, `max_tree_depth`, and per-task `timeout_seconds` limits. Unbounded self-spawning is an explicit non-goal.
- **Control Plane over Reinventing Coding CLIs**: AgentTeamGraph does not try to replace Claude Code, Codex, or IDE coding agents; it orchestrates, scopes, audits, and gates them cleanly through Layer-2 `WorkerAdapters` and `FastMCP`.
- **Local-First & Private-Safe**: Project paths, credentials, SQLite databases, and generated executive briefs remain strictly inside gitignored `.local/`.

---

## 11. `v0.3.0-dev` Extension: 3-Tier Deep Agents Team Lead Execution (`dev` Branch)

Building directly on the v0.2 control plane without breaking any v0.1/v0.2 APIs, `v0.3.0-dev` introduces `ExecutionMode.DEEP_AGENT` so L1 specialists can run as **Deep Agents Team Leads** (`deepagents[quickjs]`, installed optionally via `uv sync --extra deepagents`) that dynamically delegate to **L2 subagent team members**.

### 11.1 3-Tier Execution Topology

```mermaid
flowchart TD
    L0["L0: AgentTeamGraph Executive Control Plane (LangGraph StateGraph + PolicyEngine + HITL + AppStore)"]
    L0 -->|"Send() Fan-Out"| L1A["L1: architecture_security_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]
    L0 -->|"Send() Fan-Out"| L1B["L1: qa_release_lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]

    L1A -->|"task() Fan-Out"| L2A1["L2: code_reviewer (SubAgentProfile)"]
    L1A -->|"task() Fan-Out"| L2A2["L2: security_auditor (SubAgentProfile)"]
    L1B -->|"task() Fan-Out"| L2B1["L2: test_gap_analyst (SubAgentProfile)"]
    L1B -->|"task() Fan-Out"| L2B2["L2: release_checker (SubAgentProfile)"]

    L1A -->|"AgentFeedback"| L0Eval["L0: feedback_evaluator & Fail-Closed HITL Gate"]
    L1B -->|"AgentFeedback"| L0Eval
    L0Eval -->|"Approved WorkOrders"| Adapters["Layer-2 Worker Adapters (ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP)"]
```

### 11.2 Schema, Policy & Runner Contract
- **Additive Schemas (`core/schemas.py`)**:
  - `ExecutionMode.DEEP_AGENT = "deep_agent"`
  - `SubAgentProfile(BaseModel)` with `name`, `description`, `system_prompt`, `mode: Literal["isolated", "fork"] = "isolated"`, and optional `model_tier: Literal["fast", "reasoning", "worker"] | None = None`.
  - `AgentSpec` gains `subagent_profiles: list[SubAgentProfile]` (default `[]`) and `use_code_interpreter: bool = True`.
- **Policy Bridging (`PolicyEngine` → Deep Agents)**:
  - `AgentSpec.risk_ceiling`, `allowed_paths`, and `WorkspaceMount.denied_globs` (`.env*`, `.local/**`, `.git/**`, `*.pem`, `*.key`) are translated into Deep Agents `FilesystemPermission` rules so neither L1 leads nor L2 subagents can escape mounted workspaces or read secrets.
  - When `use_code_interpreter=True` and `deepagents[quickjs]` is installed, L1 leads use QuickJS `CodeInterpreterMiddleware` for parallel `task()` fan-out across L2 `SubAgentProfile` members; in `--demo` mode or when `deepagents` is not installed, execution degrades deterministically without breaking offline workflows.
- **Flagship Preset (`presets/deep_engineering_team/preset.yaml`)**:
  - Registers `deep_engineering_team` in `BUILTIN_PRESET_IDS` with two read-only L1 Deep Agent Team Leads:
    - `architecture_security_lead` → L2 `code_reviewer`, `security_auditor`
    - `qa_release_lead` → L2 `test_gap_analyst`, `release_checker`
- **CLI & MCP Surface**:
  - `atg agent spawn` adds `--execution-mode`, `--members-json`, and `--code-interpreter/--no-code-interpreter`.
  - `atg_spawn_agent` MCP tool adds backward-compatible optional params `execution_mode="langgraph_prompt"`, `subagent_profiles_json="[]"`, and `use_code_interpreter=True`.
