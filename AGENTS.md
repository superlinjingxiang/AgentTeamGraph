# AgentTeamGraph — Agent Instructions

This repository is an open-source **LangGraph** hierarchical multi-agent executive control plane (`agentteamgraph`).

## Key Paths

- `src/agentteamgraph/config/`: Isolated 3-tier configuration — Layer-1 `RuntimeSettings` (`StorageSettings` / `LlmSettings` / `AuthSettings` / `ExecutionSettings`), Layer-2 `IntegrationRegistry` (`.local/integrations.yaml`), and `SecretResolver` (`env:` / `file:` + output redaction).
- `src/agentteamgraph/core/`: Pydantic domain schemas, `PolicyEngine`, `GuardrailRegistry`, pluggable `auth.py` (RBAC), tiered `ModelRouter`, and `prompt_compiler`.
- `src/agentteamgraph/agents/`: Dynamic sub-agent lifecycle manager (`AgentManagerService`), `PromptSubAgentRunner`, `DeepAgentTeamLeadRunner` (`deep_runner.py`), declarative `preset_loader`.
- `src/agentteamgraph/storage/`: Dual-engine persistence — `BaseSqlDriver` (`SqliteSqlDriver` / `PostgresSqlDriver`), idempotent `migrations.py`, domain repositories (`MissionRepository` / `ExecutionRepository` / `LegacyPortfolioRepository`), `AppStore` facade, and `BaseCheckpointerProvider` (`SqliteCheckpointerProvider` / `PostgresCheckpointerProvider`).
- `src/agentteamgraph/scanners/`: `LocalWorkspaceScanner`, extensible `WorkspaceScanProfile` registry (Unity / Unreal / .NET / Default), GitHub API / `gh` CLI scanner, and `TASKS.md` spec parser.
- `src/agentteamgraph/presets/`: Declarative presets (`deep_engineering_team`, `software_delivery`, `research_team`, `solo_founder`).
- `src/agentteamgraph/packs/`: Pluggable LangGraph Track Pack subgraphs (`content_media`, `quant_research`, `opportunity_discovery`) re-exported from `presets/solo_founder`.
- `src/agentteamgraph/adapters/`: Layered Layer-2 worker adapter hierarchy (`BaseWorkerAdapter` -> `BaseHttpIntegrationAdapter` / `BaseSubprocessAdapter` / `BaseProtocolBridgeAdapter` / `BaseArtifactAdapter`), concrete adapters (`execplan_export`, `github_issue`, `gitlab`, `jenkins`, `feishu`, `cli_agent`, `local_tool`, multi-transport `mcp_bridge`), and `InboundApprovalGateway`.
- `src/agentteamgraph/graph/`: Autonomous mission control-plane `StateGraph` (`orchestrator_graph.py`), solo-founder `ceo_graph.py` with `Send()` fan-out + `interrupt()` HITL, and `AgentTeamRuntime` (`runtime.py`).
- `src/agentteamgraph/mcp_server/server.py`: Zero-API-key FastMCP server (`atg mcp`) exposing 9 `atg_*` control-plane tools and 8 `atg_portfolio_*` solo-founder tools.
- `src/agentteamgraph/cli/main.py` & `src/agentteamgraph/server/app.py`: Typer CLI (`atg`) and FastAPI backend (with optional RBAC and inbound approval webhooks).
- `web/`: Vite + React + TypeScript + Tailwind Command Center UI.

## Technical Planning & Reuse-First Policy

When doing technical planning, architecture design, or adding new capabilities:

1. **Reference Existing Technologies First**: Always research mature open-source solutions and upstream ecosystem primitives (e.g., LangGraph, Deep Agents, LangChain middleware, FastMCP, Pydantic) before designing a custom component — do not reinvent the wheel.
2. **Verify Adoptability Before Rejecting**: Explicitly check whether a candidate open-source package can be integrated cleanly:
   - **License compatibility** with this project's MIT License (prefer MIT / Apache-2.0 / BSD; avoid incompatible copyleft in core dependencies).
   - **Version & runtime compatibility** (Python 3.11+, dependency footprint, optional extra support when heavy).
   - **Security & governance fit** (must respect `PolicyEngine` path sandboxing and HITL boundaries).
3. **Build Custom Only When Necessary**: Implement custom code only when existing open-source solutions cannot be legally/technically integrated or cannot solve the core problem/security requirement, and briefly document why existing options were insufficient.

## Commit & Upload Standards

### 1. Commit Message Format
Every commit message **must** follow `[module] description` (e.g., `[deep_runner] add Deep Agents L1 Team Lead backend`, `[policy] harden workspace path containment`, `[docs] update AGENTS.md commit rules`).

### 2. Mandatory Pre-Commit Checks
Before every `git commit` or `git push`:

1. `uv run ruff check src tests`
2. `uv run ruff format --check src tests`
3. `uv run mypy src`
4. `uv run pytest -v` (must pass `test_policy_attenuation.py`, `test_quant_guardrail.py`, and `test_privacy_guard.py`)
5. Inspect `git status -sb` — never commit anything inside `.local/`, build artifacts, or hardcoded private repository names/tokens.
