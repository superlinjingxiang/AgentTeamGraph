# VentureGraph

> **Prompt-Driven Hierarchical Multi-Agent Control Plane on LangGraph — Top-Level Executive Orchestration, Scoped Sub-Agent Delegation, Fail-Closed HITL Approvals & Zero-API-Key MCP Mode**

[简体中文](./README.zh-CN.md) | English

**VentureGraph** is an open-source **LangGraph multi-agent executive control plane**. Give a top-level decision team minimal inputs — **prompts defining roles, goals, and project paths** — and let it coordinate specialist sub-agents across repositories, delegate execution through pluggable Layer-2 adapters, and gate every external side effect behind durable human-in-the-loop (HITL) approvals.

> **Project Status (`v0.1.0` → `v0.2` Roadmap)**
> - **Implemented today (`v0.1.0`)**: Full LangGraph orchestration engine (`StateGraph` + parallel `Send()` fan-out + durable `interrupt()` / `Command(resume=...)` HITL + `AsyncSqliteSaver`), 5 Layer-2 Worker Adapters, Zero-API-Key `FastMCP` server (8 tools), CLI (`vg`), Web Command Center, and our first complete domain preset (**Solo Founder / Multi-Repo Portfolio**).
> - **In progress (`v0.2` Blueprint)**: Generalizing the top-level executive team into runtime **prompt-driven dynamic sub-agent spawning & lifecycle management**, **monotonic permission attenuation & local path sandboxing**, and **bounded autonomous feedback loops**. See the full architecture specs: [v0.2 Architecture Blueprint (EN)](./docs/ARCHITECTURE_V0.2.md) | [v0.2 架构蓝图 (中文)](./docs/ARCHITECTURE_V0.2.zh-CN.md).

---

## Why VentureGraph?

Most multi-agent setups break down in real engineering environments for three reasons:

1. **Fragmented Context Across Projects**: Planning docs (`AGENTS.md`, `TASKS.md`, `PLANS.md`), Git history, and local tools are scattered across multiple repositories with no top-level coordinator.
2. **Unconstrained Autonomy vs. Manual Micromanagement**: Either agents run without guardrails and mutate real files/repos unpredictably, or humans have to hand-hold every read-only inspection step.
3. **Disconnected Coding Agents & Scripts**: CLI coding agents (Codex / Claude Code), GitHub Issues, local scripts, and MCP servers operate in silos without a unified supervisor, preview gate, or audit trail.

VentureGraph addresses this with native **LangChain / LangGraph** primitives:

- **Hierarchical Multi-Agent Fan-Out (`Send`)**: Scans projects and dispatches isolated specialist subgraphs concurrently, then synthesizes prioritized, executable plans.
- **Fail-Closed Human-in-the-Loop Safety (`interrupt()` + `Command(resume=...)`)**: External side effects (GitHub Issues, CLI coding agents, allow-listed local tools, MCP tools) pause durably in SQLite (`AsyncSqliteSaver`) with side-effect previews until approved, edited, or rejected — defaulting omitted items to `REJECT`.
- **Dual-Layer Hybrid Execution**: Top-level LangGraph nodes reason, audit, and author structured work orders; pluggable Layer-2 **Worker Adapters** (`ExecPlanExport`, `GitHubIssue`, `CliAgent`, `LocalTool`, `MCP`) execute cleanly without `shell=True`.
- **Zero-API-Key Host-Agent MCP Mode**: Expose VentureGraph directly via `FastMCP` (`vg mcp`) so your existing coding agent (Antigravity, Claude Code, Codex) acts as the live executive brain with zero extra LLM API keys.
- **Model-Agnostic + Offline Demo**: Supports OpenAI, DeepSeek, Anthropic, Gemini, and OpenAI-compatible endpoints via LangChain `init_chat_model` tiered routing (`fast` / `reasoning` / `worker`), plus a deterministic `--demo` mode requiring zero API keys.
- **Strict Open-Source / Private Separation**: Personal project paths, portfolios, SQLite state, and tokens remain strictly inside gitignored `.local/` (enforced by `tests/test_privacy_guard.py`).

---

## Architecture

### Current Runtime (`v0.1.0` — Live in `main`)

```mermaid
flowchart LR
    START(["START"]) --> Load["load_portfolio_context"]
    Load --> Scan["portfolio_scanner (GitHub / Local)"]
    Scan --> Strat["executive_strategist (Priority & Allocation)"]
    Strat -->|"LangGraph Send() Fan-Out"| Packs["Pluggable Specialist Subgraphs (Track Packs)"]
    Packs --> Synth["work_plan_synthesizer"]
    Synth --> HITL["hitl_approval_gate (LangGraph interrupt)"]
    HITL -->|"Command(resume)"| Dispatch["worker_dispatcher (ExecPlan / Issue / CLI / Tool / MCP)"]
    Dispatch --> Brief["executive_brief_writer"]
    Brief --> END(["END"])
```

### Target Control Plane (`v0.2` — [Full Blueprint](./docs/ARCHITECTURE_V0.2.md))

In `v0.2`, static Track Packs become a reference preset (`presets/solo_founder/`), while the core engine accepts **natural-language prompts + workspace paths** to dynamically spawn, scope, supervise, and evaluate sub-agents in a bounded feedback loop (`executive_orchestrator` ↔ `execute_subagent` ↔ `feedback_evaluator`) with strict path sandboxing and permission attenuation.

---

## 30-Second Quickstart (`v0.1.0`)

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

### Mode A (Recommended): Zero-API-Key Host-Agent Mode via MCP

Let your existing host agent (Antigravity, Claude Code, Codex) drive VentureGraph's **LangGraph + MCP** control plane with zero external API keys:

```bash
git clone https://github.com/superlinjingxiang/VentureGraph.git
cd VentureGraph
uv sync --extra dev

# 1. Initialize your private gitignored workspace config under .local/
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20

# 2. Register `vg mcp` in your MCP host (e.g., ~/.gemini/config/mcp_config.json):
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

Pair it with `.agents/skills/venturegraph-ceo/SKILL.md` to orchestrate scans, prioritized plans, and gated work-order dispatch directly from chat.

### Mode B: Standalone Offline Demo, CLI & Optional Web Command Center

```bash
# Run a complete offline LangGraph multi-agent demo (zero API keys needed)
uv run vg demo

# (Optional) Build and launch the Web Command Center
cd web && npm install && npm run build && cd ..
uv run vg serve --demo
```

### Connect Your Own Repositories (Private-Safe)

VentureGraph reuses your local `gh` CLI authentication (`gh auth status`) or `GITHUB_TOKEN`:

```bash
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20
uv run vg scan     # Inspect repo health, AGENTS.md / TASKS.md progress & signals
uv run vg plan     # Run the LangGraph executive team & review/approve work orders
uv run vg serve    # Launch the Web Command Center backed by local SQLite state
```

---

## LangGraph Studio & `agent-chat-ui` Compatibility

`langgraph.json` exports the main executive graph and specialist subgraphs:

```bash
uv sync --extra studio
uv run langgraph dev
```

Connect **LangSmith Studio** or [`langchain-ai/agent-chat-ui`](https://github.com/langchain-ai/agent-chat-ui) to `http://localhost:2024`.

---

## Built-In Safety & Governance Guardrails

- **Fail-Closed HITL Gate**: Any work order omitted during `Command(resume=...)` defaults to `REJECT`, and human-edited payloads are re-validated before execution.
- **Allow-Listed Local Tools (`LocalToolAdapter`)**: Only explicitly declared commands run — no `shell=True`, shell-metacharacter rejection, hard timeouts, and mandatory HITL approval.
- **Domain Compliance Guardrails**: The built-in `quant_research` reference pack programmatically blocks any work order attempting automated live broker order execution (`tests/test_quant_guardrail.py`).
- **Privacy Guard (`tests/test_privacy_guard.py`)**: Blocks private `.local/` profiles or secrets from leaking into public commits.

---

## Roadmap

| Version | Focus | Status |
| --- | --- | --- |
| **v0.1.0** | LangGraph `StateGraph` + `Send()` + `interrupt()` HITL, 5 Layer-2 Worker Adapters, Zero-Key `FastMCP`, Web UI, Solo-Founder reference preset | Implemented |
| **v0.2.0** | Generic `MissionSpec` & `AgentSpec`, runtime `spawn_agent` / `manage_agent`, `PolicyEngine` (path sandboxing + monotonic permission attenuation), `presets/` migration ([Blueprint](./docs/ARCHITECTURE_V0.2.md)) | In Design |
| **v0.3.0** | Bounded autonomous feedback loop (`feedback_evaluator`), per-task `Send(..., timeout=...)`, Web Agent Org Tree UI, declarative `software_delivery` & `research_team` presets | Planned |

---

## Extending VentureGraph

- **Add a Specialist Pack**: Implement `TrackPack` in `src/venturegraph/packs/<your_pack>/graph.py` returning a compiled LangGraph `StateGraph` and register it in `PackRegistry`.
- **Add a Worker Adapter**: Subclass `BaseWorkerAdapter` in `src/venturegraph/adapters/` implementing `validate()`, `preview()`, and `execute()`.

See [CONTRIBUTING.md](./CONTRIBUTING.md) and [docs/ARCHITECTURE_V0.2.md](./docs/ARCHITECTURE_V0.2.md) for details.

## License

MIT License — see [LICENSE](./LICENSE).
