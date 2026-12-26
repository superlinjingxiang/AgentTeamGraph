# VentureGraph

> **Open-Source LangGraph Multi-Agent Chief-of-Staff for Solo Founders & Side-Hustle Portfolios**

[简体中文](./README.zh-CN.md) | English

**VentureGraph** turns your scattered GitHub repositories, planning docs (`AGENTS.md`, `TASKS.md`, `PLANS.md`, `SEO_STRATEGY.md`), and local automation scripts into a coordinated **LangGraph Multi-Agent Executive Team** laser-focused on reaching your monthly revenue North Star (e.g., `¥30,000/mo` or `\$5,000/mo`).

## Why VentureGraph?

Solo builders running multiple side-hustle tracks (creator media, quant research, SEO micro-tools, indie SaaS) rarely fail from lack of coding ability — they stall from **context fragmentation** and **engineering procrastination**:

1. **Multi-Repo Blindness**: Progress, blockers, and revenue hypotheses are scattered across 5–10 repositories.
2. **Cashflow Drift**: Spending weeks refactoring infrastructure instead of executing the single bottleneck closest to revenue.
3. **Disconnected Agents & Scripts**: Coding agents (Codex / Claude Code), GitHub Issues, and local automation CLIs operate in silos without a revenue-aware supervisor or safety approval gate.

VentureGraph solves this with **LangChain AI / LangGraph** primitives:

- **Parallel Multi-Agent Fan-Out (`Send`)**: Scans repositories concurrently and dispatches specialist **Track Packs** (`content_media`, `quant_research`, `opportunity_discovery`) in isolated LangGraph subgraphs.
- **Native Human-in-the-Loop Safety (`interrupt()` + `Command(resume=...)`)**: Every external side effect (GitHub Issues, CLI coding agents, allow-listed local scripts, MCP tools) pauses durably in SQLite (`AsyncSqliteSaver`) with a side-effect preview until you approve, edit, or reject it in the Web Command Center or CLI.
- **Dual-Layer Hybrid Dispatch**: Internal LangGraph specialists diagnose bottlenecks and author specs; pluggable Layer-2 **Worker Adapters** (`ExecPlanExport`, `GitHubIssue`, `CliAgent`, `LocalTool`, `MCP`) delegate execution cleanly.
- **Model-Agnostic + Zero-Key Offline Demo**: Built on LangChain `init_chat_model` with tiered routing (`fast` / `reasoning` / `worker`) across OpenAI, DeepSeek, Anthropic, Gemini, and OpenAI-compatible endpoints — plus an offline `--demo` mode requiring zero API keys.
- **Strict Open-Source / Private Separation**: Your personal GitHub repos, revenue ledger, and tokens stay strictly inside gitignored `.local/` while the engine remains 100% shareable.

## Architecture

```mermaid
flowchart LR
    START(["START"]) --> Load["load_portfolio_context"]
    Load --> Scan["portfolio_scanner (GitHub / Local)"]
    Scan --> Strat["revenue_strategist (North Star ROI)"]
    Strat -->|"LangGraph Send() Fan-Out"| Packs["Pluggable Track Packs (Content / Quant / Discovery)"]
    Packs --> Synth["work_plan_synthesizer"]
    Synth --> HITL["hitl_approval_gate (LangGraph interrupt)"]
    HITL -->|"Command(resume)"| Dispatch["worker_dispatcher (ExecPlan / Issue / CLI / Tool / MCP)"]
    Dispatch --> Brief["executive_brief_writer"]
    Brief --> END(["END"])
```

## 30-Second Quickstart

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

### Mode A (Recommended): Zero-API-Key Host-Agent Mode (Antigravity / Claude Code / Codex via MCP)

No external LLM API key and no standalone frontend needed — let your coding agent (Antigravity, Claude Code, Codex) act as the live reasoning brain over VentureGraph's **LangGraph + MCP** engine:

```bash
git clone https://github.com/superlinjingxiang/VentureGraph.git
cd VentureGraph
uv sync --extra dev

# 1. Generate your private gitignored .local/portfolio.yaml from GitHub
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20

# 2. Register `vg mcp` in your MCP host (e.g., Antigravity plugin or ~/.gemini/config/mcp_config.json):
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

Bundle `.agents/skills/venturegraph-ceo/SKILL.md` with it and chat directly in Antigravity: *"Scan my side-hustle portfolio and plan this week's highest-ROI work orders toward 30k/mo."*

### Mode B: Standalone CLI, LangGraph Studio, or Optional Web Dashboard

```bash
# Run a complete offline LangGraph multi-agent demo (zero API keys needed)
uv run vg demo

# (Optional) Launch the Web CEO Command Center
cd web && npm install && npm run build && cd ..
uv run vg serve --demo
```

## Connect Your Own GitHub Portfolio (Private-Safe)

VentureGraph automatically reuses your local `gh` CLI authentication (`gh auth status`) or `GITHUB_TOKEN`:

```bash
# Auto-discover repos and write a gitignored .local/portfolio.yaml
uv run vg init --from-github <your-github-username> --target 30000 --currency CNY --hours 20

# Inspect real repository health, TASKS.md progress, and monetization signals
uv run vg scan

# Run the LangGraph CEO team and interactively review/approve work orders
uv run vg plan

# Track monthly revenue progress toward your North Star
uv run vg revenue log --track content_matrix --amount 4500 --note "First commercial template pilot"

# Start the Web Command Center backed by your local portfolio
uv run vg serve
```

## LangGraph Studio & `agent-chat-ui` Compatibility

`langgraph.json` exports both the main `venture_ceo` graph and all three specialist Track Pack subgraphs:

```bash
uv sync --extra studio
uv run langgraph dev
```

Connect **LangSmith Studio** or [`langchain-ai/agent-chat-ui`](https://github.com/langchain-ai/agent-chat-ui) directly to `http://localhost:2024`.

## Built-In Safety & Compliance Guardrails

- **Quant Research Pack (`quant_research`)**: Strictly scoped to spec/backlog auditing, backtest bias hygiene, and paper-trading discipline. A programmatic guardrail blocks any work order attempting automated live broker order execution.
- **Allow-Listed Local Tools (`LocalToolAdapter`)**: Only commands explicitly declared in your local `portfolio.yaml` can execute, without `shell=True`, with shell-metacharacter rejection, timeouts, and mandatory HITL approval.
- **Privacy Guard (`tests/test_privacy_guard.py`)**: Prevents private `.local/` profiles or secrets from leaking into public commits.

## Extending VentureGraph

- **Add a Track Pack**: Implement `TrackPack` in `src/venturegraph/packs/<your_pack>/graph.py` returning a compiled LangGraph `StateGraph` and register it in `PackRegistry`.
- **Add a Worker Adapter**: Subclass `BaseWorkerAdapter` in `src/venturegraph/adapters/` implementing `validate()`, `preview()`, and `execute()`.

See [CONTRIBUTING.md](./CONTRIBUTING.md) for details.

## License

MIT License — see [LICENSE](./LICENSE).
