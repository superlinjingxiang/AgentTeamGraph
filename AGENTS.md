# VentureGraph — Agent Instructions

This repository is an open-source **LangGraph** multi-agent orchestration platform (`venturegraph`).

## Key Paths

- `src/venturegraph/core/`: Pydantic domain schemas, runtime config, tiered `ModelRouter`.
- `src/venturegraph/storage/app_store.py`: App-level SQLite domain store (never read UI chat/history from LangGraph checkpoint blobs).
- `src/venturegraph/scanners/`: GitHub API / `gh` CLI / local repo scanner and `TASKS.md` spec parser.
- `src/venturegraph/packs/`: Pluggable LangGraph Track Pack subgraphs (`content_media`, `quant_research`, `opportunity_discovery`).
- `src/venturegraph/adapters/`: Layer-2 worker dispatch adapters (`execplan_export`, `github_issue`, `cli_agent`, `local_tool`, `mcp_bridge`).
- `src/venturegraph/graph/`: Main CEO `StateGraph` (`ceo_graph.py`) with `Send()` fan-out + `interrupt()` HITL and `VentureRuntime` (`runtime.py`).
- `src/venturegraph/cli/main.py` & `src/venturegraph/server/app.py`: Typer CLI (`vg`) and FastAPI backend.
- `web/`: Vite + React + TypeScript + Tailwind CEO Command Center UI.

## Mandatory Quality & Safety Checks

Before finishing any change:

1. `uv run ruff check src tests`
2. `uv run mypy src`
3. `uv run pytest -v` (must pass `test_quant_guardrail.py` and `test_privacy_guard.py`)
4. Never commit anything inside `.local/` or hardcode private repository names/tokens.
