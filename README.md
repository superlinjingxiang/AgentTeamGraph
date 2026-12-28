# AgentTeamGraph

> **Prompt-Driven Hierarchical Multi-Agent Control Plane on LangGraph — Top-Level Executive Orchestration, Scoped Sub-Agent Delegation, Fail-Closed HITL Approvals & Zero-API-Key MCP Mode**

[简体中文](./README.zh-CN.md) | English

**AgentTeamGraph** is an open-source **LangGraph multi-agent executive control plane**. Give a top-level decision team minimal inputs — **prompts defining roles, goals, and local workspace paths** — and let it dynamically spawn and manage scoped sub-agents across projects, iterate in a bounded autonomous feedback loop, delegate execution through pluggable Layer-2 adapters, and gate every write-capable spawn or external side effect behind durable human-in-the-loop (HITL) approvals.

> **Project Status (`v0.2.0` Released in `main` → `v0.3.0-dev` on `dev`)**
> - **Implemented (`v0.2.0` — Live in `main`)**: Generic `MissionSpec` & `AgentSpec`, `PolicyEngine` (local workspace path sandboxing + monotonic permission attenuation), `AgentManagerService` (runtime spawn / update / cascade-terminate), `orchestrator_graph.py` bounded autonomous feedback loop (`StateGraph` + `Send()` + `Command` + `interrupt()` + `AsyncSqliteSaver`), `LocalWorkspaceScanner`, declarative `software_delivery` & `research_team` presets + migrated `solo_founder` preset, `atg mission` / `atg agent` CLI, 9 `atg_*` MCP tools (17 total on `atg mcp` with 8 `atg_portfolio_*` solo-founder tools), and v0.2 REST API + HITL approval resume. See the architecture specs: [Architecture Blueprint (EN)](./docs/ARCHITECTURE_V0.2.md) | [架构蓝图 (中文)](./docs/ARCHITECTURE_V0.2.zh-CN.md).
> - **Implemented (`v0.3.0-dev` — Active on `dev` branch)**: 3-Tier **Deep Agents Team Lead** runtime (`ExecutionMode.DEEP_AGENT` with optional `uv sync --extra deepagents` / `deepagents[quickjs]`, `SubAgentProfile`, QuickJS `CodeInterpreterMiddleware` `task()` fan-out + `FilesystemPermission` bridged from `PolicyEngine`), flagship `deep_engineering_team` preset, and CLI/MCP exposure (`atg agent spawn --execution-mode deep_agent --members-json ...`, `atg_spawn_agent`).
> - **Planned (`v0.3.0` remaining)**: Web UI `MissionPromptBar` + live `AgentTreePanel` org chart, GIF demo & launch polish.

---

## Why AgentTeamGraph?

Most multi-agent setups break down in real engineering environments for three reasons:

1. **Fragmented Context Across Projects**: Planning docs (`AGENTS.md`, `TASKS.md`, `PLANS.md`), Git history, and local tools are scattered across multiple repositories with no top-level coordinator.
2. **Unconstrained Autonomy vs. Manual Micromanagement**: Either agents run without guardrails and mutate real files/repos unpredictably, or humans have to hand-hold every read-only inspection step.
3. **Disconnected Coding Agents & Scripts**: CLI coding agents (Codex / Claude Code), GitHub Issues, local scripts, and MCP servers operate in silos without a unified supervisor, preview gate, or audit trail.

AgentTeamGraph addresses this with native **LangChain / LangGraph** primitives:

- **Bounded Autonomous Feedback Loop (`StateGraph` + `Send` + `Command`)**: Compiles natural-language prompts and local workspace paths into a `MissionSpec`, scans workspaces with `LocalWorkspaceScanner`, fans out scoped sub-agents via `Send()`, and iterates with `feedback_evaluator` until convergence or hard round/budget limits.
- **Runtime Sub-Agent Lifecycle & `PolicyEngine`**: `AgentManagerService` supports dynamic `spawn`, `update`, `assign`, and `cascade-terminate` while `PolicyEngine` enforces local workspace path containment, symlink/dotfile blocking, and strict monotonic permission attenuation (`child <= parent`).
- **Fail-Closed Human-in-the-Loop Safety (`interrupt()` + `Command(resume=...)`)**: Write-capable sub-agent spawns and external WorkOrders (GitHub Issues, CLI coding agents, allow-listed local tools, MCP tools) pause durably in SQLite (`AsyncSqliteSaver`) with side-effect previews until approved, edited, or rejected — defaulting omitted items to `REJECT`.
- **Dual-Layer Hybrid Execution**: Top-level LangGraph nodes reason, audit, and author structured work orders; pluggable Layer-2 **Worker Adapters** (`ExecPlanExport`, `GitHubIssue`, `CliAgent`, `LocalTool`, `MCP`) execute cleanly without `shell=True`.
- **Subscription-First, Zero-API-Key Mode (17 MCP Tools + CLI Worker Dispatch)**: Connect `atg mcp` directly to your existing **Antigravity**, **Codex**, or **Claude Code** subscription (9 v0.2 `atg_*` control-plane tools + 8 preserved `atg_portfolio_*` tools) so your subscribed host agent acts as the live executive brain, and use `CliAgentAdapter` to dispatch approved work orders to locally signed-in `codex` / `claude` CLIs — **no separate pay-per-token API key required**.
- **Model-Agnostic + Offline Demo**: When running standalone outside a host agent (e.g., direct `atg mission run` without `--demo` or standalone `ExecutionMode.DEEP_AGENT`), supports OpenAI, DeepSeek, Anthropic, Gemini, and local/OpenAI-compatible endpoints via LangChain `init_chat_model` tiered routing (`fast` / `reasoning` / `worker`), plus a deterministic `--demo` mode requiring zero API keys.
- **Strict Open-Source / Private Separation**: Personal project paths, portfolios, SQLite state, and tokens remain strictly inside gitignored `.local/` (enforced by `tests/test_privacy_guard.py`).

### Works with Your Existing Subscriptions (Not API-Only)

Unlike multi-agent frameworks that force you to buy and burn separate pay-per-token LLM API keys before you can do real work, AgentTeamGraph supports **three clear runtime tiers**:

| Runtime Mode | Extra LLM API Key Needed? | How It Works |
| --- | --- | --- |
| **Subscription Host Mode (`atg mcp` + `CliAgentAdapter`)** | **No — reuses your Antigravity / Codex / Claude Code subscription** | Your subscribed coding agent drives AgentTeamGraph's LangGraph state, `PolicyEngine`, SQLite org tree, and HITL approvals via 17 MCP tools, and dispatches approved work orders to your locally authenticated `codex` / `claude` CLI. |
| **Offline Deterministic Demo (`atg demo` / `--demo`)** | **No** | Runs the full LangGraph control-plane loop, path sandboxing, and HITL flow offline with zero credentials. |
| **Standalone Python / Deep Agents Mode (live `atg mission run` / `ExecutionMode.DEEP_AGENT`)** | **Yes (API key or local Ollama / OpenAI-compatible endpoint)** | Used when running headless in CI, background jobs, or launching standalone `create_deep_agent` L1 Team Leads directly from Python without a host coding agent. |

---

## Architecture

### Autonomous Control Plane (`v0.2.0` — Live in `main`, [Full Spec](./docs/ARCHITECTURE_V0.2.md))

`src/agentteamgraph/graph/orchestrator_graph.py` implements the prompt-driven hierarchical feedback loop using native LangGraph primitives (`StateGraph`, `Send`, `Command`, `interrupt`, `AsyncSqliteSaver`):

```mermaid
flowchart LR
    START(["START"]) --> Compile["compile_mission_manifest"]
    Compile --> Scan["scan_workspaces (LocalWorkspaceScanner)"]
    Scan --> Orch["executive_orchestrator (PolicyEngine + AgentManager)"]
    Orch -->|"LangGraph Send() Fan-Out"| Sub["execute_subagent (Scoped Sub-Agents)"]
    Sub --> Eval["feedback_evaluator (Bounded Rounds)"]
    Eval -->|"iterate / spawn_and_iterate"| Orch
    Eval -->|"escalate_hitl"| HITL["hitl_approval_gate (LangGraph interrupt)"]
    Orch -->|"write-capable spawn"| HITL
    HITL -->|"Command(resume): WorkOrders"| Dispatch["worker_dispatcher (5 Adapters)"]
    HITL -->|"Command(resume): Approved Spawns"| Orch
    Dispatch --> Eval
    Eval -->|"converge / abort_budget"| Report["executive_report_writer"]
    HITL -->|"all rejected"| Report
    Report --> END(["END"])
```

The `v0.1.0` Solo-Founder portfolio workflow (`solo_founder_ceo` graph, Track Packs, `atg demo` / `atg init` / `atg plan` CLI, and `atg_portfolio_*` MCP tools) remains fully preserved alongside `v0.2.0`, with its preset migrated into `src/agentteamgraph/presets/solo_founder/` alongside the declarative `software_delivery`, `research_team`, and `deep_engineering_team` (`v0.3.0-dev`) presets.

### 3-Tier Deep Agents Team Lead Architecture (`v0.3.0-dev` — `dev` branch)

When `execution_mode="deep_agent"` is selected (as in the flagship `deep_engineering_team` preset), AgentTeamGraph composes a **3-tier execution hierarchy** where L1 Team Leads run inside LangChain **Deep Agents** (`deepagents[quickjs]`) under strict L0 `PolicyEngine` bounds:

```mermaid
flowchart TD
    L0["L0: AgentTeamGraph Executive Control Plane (LangGraph StateGraph + PolicyEngine + HITL + AppStore)"]
    L0 -->|"Send() Fan-Out + Attenuated FilesystemPermission"| L1A["L1: Architecture & Security Lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]
    L0 -->|"Send() Fan-Out + Attenuated FilesystemPermission"| L1B["L1: QA & Release Lead (ExecutionMode.DEEP_AGENT + QuickJS CodeInterpreterMiddleware)"]

    L1A -->|"Parallel task() Fan-Out"| L2A1["L2: code_reviewer (SubAgentProfile)"]
    L1A -->|"Parallel task() Fan-Out"| L2A2["L2: security_auditor (SubAgentProfile)"]

    L1B -->|"Parallel task() Fan-Out"| L2B1["L2: test_gap_analyst (SubAgentProfile)"]
    L1B -->|"Parallel task() Fan-Out"| L2B2["L2: release_checker (SubAgentProfile)"]

    L1A -->|"Structured AgentFeedback + Proposed WorkOrders"| Eval["L0: feedback_evaluator & Fail-Closed HITL Gate"]
    L1B -->|"Structured AgentFeedback + Proposed WorkOrders"| Eval
    Eval -->|"Approved WorkOrders"| L2Adapters["Layer-2 Worker Adapters (ExecPlan / GitHubIssue / CliAgent / LocalTool / MCP)"]
```

---

## How AgentTeamGraph Relates to LangGraph & Deep Agents

AgentTeamGraph does **not** compete with LangGraph or Deep Agents — it sits at the **executive control-plane layer** on top of both so you can govern multiple workspaces, persistent agent org trees, and heterogeneous tools safely:

| Dimension | **LangGraph** | **Deep Agents (`deepagents`)** | **AgentTeamGraph** |
| --- | --- | --- | --- |
| **Layer / Scope** | Stateful graph runtime & durable execution engine | Deep single-team agent harness (middleware + subagent fan-out) | Multi-workspace **Executive Control Plane** & governance plane |
| **Core Primitives** | `StateGraph`, `Send()`, `Command`, `interrupt()`, `AsyncSqliteSaver` | Planning/filesystem tools, QuickJS `CodeInterpreterMiddleware` `task()` fan-out, `FilesystemPermission` | `MissionSpec`, `AgentSpec`, persistent org tree (`AppStore`), `PolicyEngine`, fail-closed HITL, Layer-2 adapters |
| **Primary Role** | Durable state transitions, parallelism, checkpointing & resume | Deep multi-step reasoning, code/file exploration & L1→L2 subagent delegation inside a team | Cross-project orchestration, monotonic permission attenuation (`child <= parent`), runtime spawn/update/terminate & Zero-Key MCP |
| **How They Compose** | Powers AgentTeamGraph's L0 `orchestrator_graph.py` loop & HITL persistence | Powers L1 Team Leads (`ExecutionMode.DEEP_AGENT`) with L2 `SubAgentProfile` members | Coordinates L1 Deep Agent leads, prompt agents, preset subgraphs & external CLI/GitHub/MCP adapters under one audit trail |

---

## Quickstart (`v0.2.0`)

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/superlinjingxiang/AgentTeamGraph.git
cd AgentTeamGraph
uv sync --extra dev

# Optional (v0.3.0-dev on `dev` branch): install Deep Agents + QuickJS CodeInterpreterMiddleware
uv sync --extra deepagents
```

### Mode A: `v0.2.0` / `v0.3.0-dev` Prompt-Driven Mission CLI (Zero-Key Offline `--demo` or Live LLM)

Launch a hierarchical mission against any local workspace using built-in declarative presets (`software_delivery`, `research_team`, `solo_founder`, and `deep_engineering_team` on `dev`):

```bash
# 1. Inspect available domain presets (includes 3-tier `deep_engineering_team` on `dev`)
uv run atg mission presets

# 2. Initialize a mission + root executive + preset sub-agents (omit --demo to use live LLMs)
uv run atg mission init \
  --prompt "Act as VP of Engineering and run a 3-tier architecture, security, QA, and release audit" \
  --workspace . \
  --preset deep_engineering_team \
  --max-rounds 3 \
  --demo

# 3. Inspect the managed agent hierarchy (use the mission_id printed by `atg mission init`)
uv run atg agent list --mission <mission_id> --demo

# 4. Run the bounded LangGraph autonomous feedback loop
uv run atg mission run <mission_id> --demo

# 5. View the executive report, round verdicts, and specialist feedback
uv run atg mission report <mission_id> --demo

# Optional: dynamically spawn a Deep Agent L1 Team Lead with L2 SubAgentProfiles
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

Additional lifecycle commands include `atg mission list`, `atg agent spawn`, `atg agent update`, `atg agent assign`, and `atg agent terminate` (with `--cascade/--no-cascade`). Configure runtime mode, data directory, and tiered models via `ATG_*` environment variables (see `.env.example`).

### Mode B (Recommended for Coding Agents): Zero-API-Key Host-Agent Mode via MCP

Register `atg mcp` in your MCP host (Antigravity, Claude Code, Codex — e.g., `~/.gemini/config/mcp_config.json`) so your host agent drives AgentTeamGraph with zero external LLM API keys:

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

**`v0.2.0` Control-Plane MCP Tools (9 `atg_*` tools)**:
- Mission orchestration: `atg_init_mission`, `atg_run_mission`, `atg_resume_approval`, `atg_get_mission_report`
- Runtime agent management: `atg_spawn_agent`, `atg_list_agents`, `atg_update_agent`, `atg_terminate_agent`, `atg_assign_task`

**Solo-Founder Preset MCP Tools (8 `atg_portfolio_*` tools)**:
- `atg_portfolio_overview`, `atg_portfolio_scan`, `atg_portfolio_run_ceo_graph`, `atg_portfolio_resume_approval`, `atg_portfolio_save_plan`, `atg_portfolio_dispatch_work_order`, `atg_portfolio_log_revenue`, `atg_portfolio_list_packs` (pair with `.agents/skills/agentteamgraph/SKILL.md`).

### Mode C: REST API, Web Command Center & Solo-Founder Portfolio CLI

```bash
# Run the offline solo-founder demo (zero API keys needed)
uv run atg demo

# Or connect your own GitHub repositories into gitignored .local/portfolio.yaml
uv run atg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20
uv run atg scan     # Inspect repo health, AGENTS.md / TASKS.md progress & signals
uv run atg plan     # Run the solo-founder executive graph & review/approve work orders

# Launch FastAPI (v0.2 /api/missions, /api/agents, /api/presets, /api/approvals/{thread_id}/resume) + Web UI
cd web && npm install && npm run build && cd ..
uv run atg serve --demo
```

---

## LangGraph Studio & `agent-chat-ui` Compatibility

`langgraph.json` exports the primary v0.2 `mission_orchestrator` graph alongside the Solo-Founder `solo_founder_ceo` graph and specialist subgraphs (`content_media_pack`, `quant_research_pack`, `opportunity_discovery_pack`):

```bash
uv sync --extra studio
uv run langgraph dev
```

Connect **LangSmith Studio** or [`langchain-ai/agent-chat-ui`](https://github.com/langchain-ai/agent-chat-ui) to `http://localhost:2024`.

---

## Built-In Safety & Governance Guardrails

- **Path Sandboxing & Monotonic Permission Attenuation (`PolicyEngine`)**: Enforces strict local workspace containment (rejecting `..` traversal, escaping symlinks/junctions, and sensitive dotfiles like `.env`/`.git`/`.local`), caps agent depth/count, prevents child agents from exceeding parent risk ceilings or scopes, and requires HITL approval for write-capable sub-agent spawns.
- **Fail-Closed HITL Gate**: Any spawn request or work order omitted during `Command(resume=...)` defaults to `REJECT`, and human-edited payloads are re-validated against `PolicyEngine` and domain guardrails before dispatch.
- **Allow-Listed Local Tools (`LocalToolAdapter`)**: Only explicitly declared commands run — no `shell=True`, shell-metacharacter rejection, hard timeouts, and mandatory HITL approval.
- **Domain Compliance Guardrails**: The `solo_founder` / `quant_research` guardrail programmatically blocks any work order attempting automated live broker order execution (`tests/test_quant_guardrail.py`).
- **Privacy Guard (`tests/test_privacy_guard.py`)**: Blocks private `.local/` profiles or secrets from leaking into public commits.

---

## Roadmap

| Version | Focus | Status |
| --- | --- | --- |
| **v0.1.0** | LangGraph `StateGraph` + `Send()` + `interrupt()` HITL, 5 Layer-2 Worker Adapters, Zero-Key `FastMCP` (8 `atg_portfolio_*` tools), Web UI, Solo-Founder reference preset | Implemented |
| **v0.2.0** | Generic `MissionSpec` & `AgentSpec`, `PolicyEngine` (path sandboxing + monotonic permission attenuation), `AgentManagerService` (runtime spawn/update/cascade-terminate), `orchestrator_graph.py` bounded autonomous feedback loop, `LocalWorkspaceScanner`, declarative `software_delivery` & `research_team` + migrated `solo_founder` presets, `atg mission` / `atg agent` CLI, 9 `atg_*` MCP tools, and v0.2 REST API + HITL approval resume ([Blueprint](./docs/ARCHITECTURE_V0.2.md)) | Implemented |
| **v0.3.0-dev (`dev`)** | 3-Tier Deep Agents Team Lead runner (`ExecutionMode.DEEP_AGENT`, `SubAgentProfile`, optional `uv sync --extra deepagents` / `deepagents[quickjs]` QuickJS `CodeInterpreterMiddleware` + `FilesystemPermission`), flagship `deep_engineering_team` preset, CLI/MCP Deep Agent spawn exposure | Implemented on `dev` |
| **v0.3.0 (next)** | Web UI `MissionPromptBar` + live `AgentTreePanel` org chart, GIF demo & launch polish | Planned |

---

## Extending AgentTeamGraph

- **Add a Declarative Preset**: Create `src/agentteamgraph/presets/<your_preset>/preset.yaml` defining the default executive role, workspace access mode, and specialist sub-agent templates.
- **Add a Specialist Pack**: Implement `TrackPack` in `src/agentteamgraph/packs/<your_pack>/graph.py` returning a compiled LangGraph `StateGraph` and register it in `PackRegistry`.
- **Add a Worker Adapter**: Subclass `BaseWorkerAdapter` in `src/agentteamgraph/adapters/` implementing `validate()`, `preview()`, and `execute()`.

See [CONTRIBUTING.md](./CONTRIBUTING.md) and [docs/ARCHITECTURE_V0.2.md](./docs/ARCHITECTURE_V0.2.md) for details.

## License

MIT License — see [LICENSE](./LICENSE).
