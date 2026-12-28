# Contributing to AgentTeamGraph

We welcome community **Track Packs**, **Worker Adapters**, scanner parsers, and UI improvements!

## Development Setup

```bash
uv sync --extra dev
uv run ruff check src tests
uv run mypy src
uv run pytest -v
```

For the Web Command Center:

```bash
cd web
npm install
npm run build
```

## Adding a New Track Pack

1. Create `src/agentteamgraph/packs/<pack_id>/graph.py`.
2. Build a compiled LangGraph `StateGraph(TrackPackState)` that returns `diagnosis: TrackDiagnosis` and `work_orders: list[WorkOrder]`.
3. Register the pack in `src/agentteamgraph/packs/registry.py` and optionally expose it in `langgraph.json`.
4. Add deterministic offline fallback logic so `atg demo` and unit tests work with zero API keys.

## Privacy & Safety Rules

- Never commit `.local/`, `.env`, private repository names, cookies, or personal financial figures.
- All automated financial/quant packs must remain strictly research and paper-trading scoped — no automated live broker execution.
- Ensure `tests/test_privacy_guard.py` and `tests/test_quant_guardrail.py` pass before opening a pull request.
