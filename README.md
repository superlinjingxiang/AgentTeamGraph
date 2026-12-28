# VentureGraph

> **Prompt-Driven Hierarchical Multi-Agent Control Plane on LangGraph — Top-Level Executive Orchestration, Scoped Sub-Agent Delegation, Fail-Closed HITL Approvals & Zero-API-Key MCP Mode**

[简体中文](./README.zh-CN.md) | English

**VentureGraph** is an open-source **LangGraph multi-agent executive control plane**. Give a top-level decision team minimal inputs — **prompts defining roles, goals, and local workspace paths** — and let it dynamically spawn and manage scoped sub-agents across projects, iterate in a bounded autonomous feedback loop, delegate execution through pluggable Layer-2 adapters, and gate every write-capable spawn or external side effect behind durable human-in-the-loop (HITL) approvals.

> **Project Status (`v0.2.0` Released → `v0.3.0` Roadmap)**
> - **Implemented (`v0.2.0` — Live in `main`)**: Generic `MissionSpec` & `AgentSpec`, `PolicyEngine` (local workspace path sandboxing + monotonic permission attenuation), `AgentManagerService` (runtime spawn / update / cascade-terminate), `orchestrator_graph.py` bounded autonomous feedback loop (`StateGraph` + `Send()` + `Command` + `interrupt()` + `AsyncSqliteSaver`), `LocalWorkspaceScanner`, declarative `software_delivery` & `research_team` presets + migrated `solo_founder` preset, `vg mission` / `vg agent` CLI, 9 `vg_*` MCP tools (17 total on `vg mcp` with full v0.1 compatibility), and v0.2 REST API + HITL approval resume. See the architecture specs: [v0.2 Architecture Blueprint (EN)](./docs/ARCHITECTURE_V0.2.md) | [v0.2 架构蓝图 (中文)](./docs/ARCHITECTURE_V0.2.zh-CN.md).
> - **Planned (`v0.3.0`)**: Web UI `MissionPromptBar` + live `AgentTreePanel` org chart, GIF demo & launch polish.

---

## Why VentureGraph?

Most multi-agent setups break down in real engineering environments for three reasons:

1. **Fragmented Context Across Projects**: Planning docs (`AGENTS.md`, `TASKS.md`, `PLANS.md`), Git history, and local tools are scattered across multiple repositories with no top-level coordinator.
2. **Unconstrained Autonomy vs. Manual Micromanagement**: Either agents run without guardrails and mutate real files/repos unpredictably, or humans have to hand-hold every read-only inspection step.
3. **Disconnected Coding Agents & Scripts**: CLI coding agents (Codex / Claude Code), GitHub Issues, local scripts, and MCP servers operate in silos without a unified supervisor, preview gate, or audit trail.

VentureGraph addresses this with native **LangChain / LangGraph** primitives:

- **Bounded Autonomous Feedback Loop (`StateGraph` + `Send` + `Command`)**: Compiles natural-language prompts and local workspace paths into a `MissionSpec`, scans workspaces with `LocalWorkspaceScanner`, fans out scoped sub-agents via `Send()`, and iterates with `feedback_evaluator` until convergence or hard round/budget limits.
- **Runtime Sub-Agent Lifecycle & `PolicyEngine`**: `AgentManagerService` supports dynamic `spawn`, `update`, `assign`, and `cascade-terminate` while `PolicyEngine` enforces local workspace path containment, symlink/dotfile blocking, and strict monotonic permission attenuation (`child <= parent`).
- **Fail-Closed Human-in-the-Loop Safety (`interrupt()` + `Command(resume=...)`)**: Write-capable sub-agent spawns and external WorkOrders (GitHub Issues, CLI coding agents, allow-listed local tools, MCP tools) pause durably in SQLite (`AsyncSqliteSaver`) with side-effect previews until approved, edited, or rejected — defaulting omitted items to `REJECT`.
- **Dual-Layer Hybrid Execution**: Top-level LangGraph nodes reason, audit, and author structured work orders; pluggable Layer-2 **Worker Adapters** (`ExecPlanExport`, `GitHubIssue`, `CliAgent`, `LocalTool`, `MCP`) execute cleanly without `shell=True`.
- **Zero-API-Key Host-Agent MCP Mode (17 Tools)**: Expose VentureGraph directly via `FastMCP` (`vg mcp`) — featuring 9 v0.2 `vg_*` control-plane tools alongside 8 preserved v0.1 `venturegraph_*` tools — so your existing coding agent (Antigravity, Claude Code, Codex) acts as the live executive brain with zero extra LLM API keys.
- **Model-Agnostic + Offline Demo**: Supports OpenAI, DeepSeek, Anthropic, Gemini, and OpenAI-compatible endpoints via LangChain `init_chat_model` tiered routing (`fast` / `reasoning` / `worker`), plus a deterministic `--demo` mode requiring zero API keys.
- **Strict Open-Source / Private Separation**: Personal project paths, portfolios, SQLite state, and tokens remain strictly inside gitignored `.local/` (enforced by `tests/test_privacy_guard.py`).

---

## Architecture

### Autonomous Control Plane (`v0.2.0` — Live in `main`, [Full Spec](./docs/ARCHITECTURE_V0.2.md))

`src/venturegraph/graph/orchestrator_graph.py` implements the prompt-driven hierarchical feedback loop using native LangGraph primitives (`StateGraph`, `Send`, `Command`, `interrupt`, `AsyncSqliteSaver`):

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

The `v0.1.0` Solo-Founder portfolio workflow (`venture_ceo` graph, Track Packs, `vg demo` / `vg init` / `vg plan` CLI, and `venturegraph_*` MCP tools) remains fully preserved alongside `v0.2.0`, with its preset migrated into `src/venturegraph/presets/solo_founder/` alongside the declarative `software_delivery` and `research_team` presets.

---

## Quickstart (`v0.2.0`)

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/superlinjingxiang/VentureGraph.git
cd VentureGraph
uv sync --extra dev
```

### Mode A: `v0.2.0` Prompt-Driven Mission CLI (Zero-Key Offline `--demo` or Live LLM)

Launch a hierarchical mission against any local workspace using built-in declarative presets (`software_delivery`, `research_team`, `solo_founder`):

```bash
# 1. Inspect available v0.2 domain presets
uv run vg mission presets

# 2. Initialize a mission + root executive + preset sub-agents (omit --demo to use live LLMs)
uv run vg mission init \
  --prompt "Act as Tech Lead and audit this repo for architecture and test gaps" \
  --workspace . \
  --preset software_delivery \
  --max-rounds 3 \
  --demo

# 3. Inspect the managed agent hierarchy (use the mission_id printed by `vg mission init`)
uv run vg agent list --mission <mission_id> --demo

# 4. Run the bounded LangGraph autonomous feedback loop
uv run vg mission run <mission_id> --demo

# 5. View the executive report, round verdicts, and specialist feedback
uv run vg mission report <mission_id> --demo
```

Additional lifecycle commands include `vg mission list`, `vg agent spawn`, `vg agent update`, `vg agent assign`, and `vg agent terminate` (with `--cascade/--no-cascade`).

### Mode B (Recommended for Coding Agents): Zero-API-Key Host-Agent Mode via MCP

Register `vg mcp` in your MCP host (Antigravity, Claude Code, Codex — e.g., `~/.gemini/config/mcp_config.json`) so your host agent drives VentureGraph with zero external LLM API keys:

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

**`v0.2.0` Control-Plane MCP Tools (9 `vg_*` tools)**:
- Mission orchestration: `vg_init_mission`, `vg_run_mission`, `vg_resume_approval`, `vg_get_mission_report`
- Runtime agent management: `vg_spawn_agent`, `vg_list_agents`, `vg_update_agent`, `vg_terminate_agent`, `vg_assign_task`

**Preserved `v0.1` Compatibility MCP Tools (8 `venturegraph_*` tools)**:
- `venturegraph_overview`, `venturegraph_scan_portfolio`, `venturegraph_run_ceo_graph`, `venturegraph_resume_approval`, `venturegraph_save_executive_plan`, `venturegraph_dispatch_work_order`, `venturegraph_log_revenue`, `venturegraph_list_packs` (pair with `.agents/skills/venturegraph-ceo/SKILL.md`).

### Mode C: REST API, Web Command Center & Preserved `v0.1` Portfolio CLI

```bash
# Run the preserved v0.1 offline solo-founder demo (zero API keys needed)
uv run vg demo

# Or connect your own GitHub repositories into gitignored .local/portfolio.yaml
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20
uv run vg scan     # Inspect repo health, AGENTS.md / TASKS.md progress & signals
uv run vg plan     # Run the v0.1 executive graph & review/approve work orders

# Launch FastAPI (v0.2 /api/missions, /api/agents, /api/presets, /api/approvals/{thread_id}/resume) + Web UI
cd web && npm install && npm run build && cd ..
uv run vg serve --demo
```

---

## LangGraph Studio & `agent-chat-ui` Compatibility

`langgraph.json` exports the v0.2 `mission_orchestrator` graph alongside the v0.1 `venture_ceo` graph and specialist subgraphs (`content_media_pack`, `quant_research_pack`, `opportunity_discovery_pack`):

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
| **v0.1.0** | LangGraph `StateGraph` + `Send()` + `interrupt()` HITL, 5 Layer-2 Worker Adapters, Zero-Key `FastMCP` (8 `venturegraph_*` tools), Web UI, Solo-Founder reference preset | Implemented |
| **v0.2.0** | Generic `MissionSpec` & `AgentSpec`, `PolicyEngine` (path sandboxing + monotonic permission attenuation), `AgentManagerService` (runtime spawn/update/cascade-terminate), `orchestrator_graph.py` bounded autonomous feedback loop, `LocalWorkspaceScanner`, declarative `software_delivery` & `research_team` + migrated `solo_founder` presets, `vg mission` / `vg agent` CLI, 9 `vg_*` MCP tools, and v0.2 REST API + HITL approval resume ([Blueprint](./docs/ARCHITECTURE_V0.2.md)) | Implemented |
| **v0.3.0** | Web UI `MissionPromptBar` + live `AgentTreePanel` org chart, GIF demo & launch polish | Planned |

---

## Extending VentureGraph

- **Add a Declarative Preset**: Create `src/venturegraph/presets/<your_preset>/preset.yaml` defining the default executive role, workspace access mode, and specialist sub-agent templates.
- **Add a Specialist Pack**: Implement `TrackPack` in `src/venturegraph/packs/<your_pack>/graph.py` returning a compiled LangGraph `StateGraph` and register it in `PackRegistry`.
- **Add a Worker Adapter**: Subclass `BaseWorkerAdapter` in `src/venturegraph/adapters/` implementing `validate()`, `preview()`, and `execute()`.

See [CONTRIBUTING.md](./CONTRIBUTING.md) and [docs/ARCHITECTURE_V0.2.md](./docs/ARCHITECTURE_V0.2.md) for details.

## License

MIT License — see [LICENSE](./LICENSE).
