# AgentTeamGraph — Agent Instructions

This repository is an open-source **LangGraph** hierarchical multi-agent executive control plane (`agentteamgraph`).

## Key Paths

- `src/agentteamgraph/core/`: Pydantic domain schemas, runtime config (`ATG_*` env vars), tiered `ModelRouter`, `PolicyEngine`, `prompt_compiler`.
- `src/agentteamgraph/agents/`: Dynamic sub-agent lifecycle manager (`AgentManagerService`), `PromptSubAgentRunner`, declarative `preset_loader`.
- `src/agentteamgraph/storage/app_store.py`: App-level SQLite domain store (never read UI chat/history from LangGraph checkpoint blobs).
- `src/agentteamgraph/scanners/`: `LocalWorkspaceScanner`, GitHub API / `gh` CLI scanner, and `TASKS.md` spec parser.
- `src/agentteamgraph/presets/`: Declarative presets (`software_delivery`, `research_team`, `solo_founder`).
- `src/agentteamgraph/packs/`: Pluggable LangGraph Track Pack subgraphs (`content_media`, `quant_research`, `opportunity_discovery`) re-exported from `presets/solo_founder`.
- `src/agentteamgraph/adapters/`: Layer-2 worker dispatch adapters (`execplan_export`, `github_issue`, `cli_agent`, `local_tool`, `mcp_bridge`).
- `src/agentteamgraph/graph/`: Autonomous mission control-plane `StateGraph` (`orchestrator_graph.py`), solo-founder `ceo_graph.py` with `Send()` fan-out + `interrupt()` HITL, and `AgentTeamRuntime` (`runtime.py`).
- `src/agentteamgraph/mcp_server/server.py`: Zero-API-key FastMCP server (`atg mcp`) exposing 9 `atg_*` control-plane tools and 8 `atg_portfolio_*` solo-founder tools.
- `src/agentteamgraph/cli/main.py` & `src/agentteamgraph/server/app.py`: Typer CLI (`atg`) and FastAPI backend.
- `web/`: Vite + React + TypeScript + Tailwind Command Center UI.

## Mandatory Quality & Safety Checks

Before finishing any change:

1. `uv run ruff check src tests`
2. `uv run mypy src`
3. `uv run pytest -v` (must pass `test_quant_guardrail.py` and `test_privacy_guard.py`)
4. Never commit anything inside `.local/` or hardcode private repository names/tokens.
