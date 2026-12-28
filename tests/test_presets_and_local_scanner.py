"""Unit tests for v0.2 presets migration, packs backward-compatibility shims, and LocalWorkspaceScanner."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from agentteamgraph.core.schemas import (
    AdapterType,
    RepoTelemetry,
    RiskLevel,
    TrackConfig,
    WorkOrder,
)
from agentteamgraph.packs.base import TrackPack, TrackPackState
from agentteamgraph.packs.content_media import graph as legacy_content_graph
from agentteamgraph.packs.opportunity_discovery import graph as legacy_discovery_graph
from agentteamgraph.packs.quant_research import graph as legacy_quant_graph
from agentteamgraph.packs.registry import PackRegistry
from agentteamgraph.presets import (
    BUILTIN_PRESET_IDS,
    PresetDefinition,
    get_preset_path,
    list_presets,
    load_all_presets,
    load_preset,
)
from agentteamgraph.presets.solo_founder import (
    FORBIDDEN_LIVE_TRADING_PATTERNS,
    QuantSafetyViolation,
    enforce_quant_safety_guardrail,
)
from agentteamgraph.presets.solo_founder.packs.content_media import (
    graph as preset_content_graph,
)
from agentteamgraph.presets.solo_founder.packs.opportunity_discovery import (
    graph as preset_discovery_graph,
)
from agentteamgraph.presets.solo_founder.packs.quant_research import (
    graph as preset_quant_graph,
)
from agentteamgraph.scanners.local_scanner import LocalWorkspaceScanner


@dataclass
class _StubWorkspaceMount:
    id: str
    name: str
    root_path: str
    description: str = ""
    allowed_globs: list[str] = field(default_factory=lambda: ["**/*"])
    denied_globs: list[str] = field(default_factory=list)


def test_all_three_builtin_presets_load_cleanly() -> None:
    discovered = list_presets()
    for preset_id in BUILTIN_PRESET_IDS:
        assert preset_id in discovered

    presets = load_all_presets()
    assert set(BUILTIN_PRESET_IDS).issubset(presets.keys())
    for preset_id, definition in presets.items():
        assert isinstance(definition, PresetDefinition)
        assert definition.preset_id == preset_id
        assert definition.executive_role
        assert definition.default_objective
        assert definition.default_agents
        for agent in definition.default_agents:
            assert agent.risk_ceiling == RiskLevel.READ_ONLY
            assert agent.allowed_adapters == [AdapterType.EXECPLAN_EXPORT]


def test_software_delivery_and_research_team_preset_specs() -> None:
    sw = load_preset("software_delivery")
    assert "Tech Lead" in sw.executive_role
    assert [a.name for a in sw.default_agents] == [
        "architect_reviewer",
        "qa_test_engineer",
        "release_auditor",
    ]
    assert all(a.execution_mode == "langgraph_prompt" for a in sw.default_agents)
    assert "architecture_review" in sw.acceptance_templates
    assert "qa_verification" in sw.acceptance_templates
    assert "release_readiness" in sw.acceptance_templates

    research = load_preset("research_team")
    assert "Lead Research Orchestrator" in research.executive_role
    assert [a.name for a in research.default_agents] == [
        "evidence_collector",
        "red_team_critic",
        "report_synthesizer",
    ]
    assert all(a.execution_mode == "langgraph_prompt" for a in research.default_agents)
    assert "evidence_dossier" in research.acceptance_templates
    assert "red_team_review" in research.acceptance_templates

    solo = load_preset("solo_founder")
    assert [a.pack_id for a in solo.default_agents] == [
        "content_media",
        "quant_research",
        "opportunity_discovery",
    ]
    assert all(a.execution_mode == "pack_subgraph" for a in solo.default_agents)
    assert any("enforce_quant_safety_guardrail" in g for g in solo.guardrails)


def test_preset_loader_rejects_invalid_or_missing_ids() -> None:
    with pytest.raises(ValueError):
        get_preset_path("../secrets")
    with pytest.raises(FileNotFoundError):
        load_preset("nonexistent_preset")


def test_packs_backward_compatible_shims_match_presets_identically() -> None:
    assert TrackPack is not None
    assert TrackPackState is not None

    assert legacy_content_graph.ContentMediaPack is preset_content_graph.ContentMediaPack
    assert (
        legacy_content_graph.build_content_media_subgraph
        is preset_content_graph.build_content_media_subgraph
    )
    assert legacy_content_graph.graph is preset_content_graph.graph

    assert legacy_quant_graph.QuantResearchPack is preset_quant_graph.QuantResearchPack
    assert (
        legacy_quant_graph.build_quant_research_subgraph
        is preset_quant_graph.build_quant_research_subgraph
    )
    assert legacy_quant_graph.graph is preset_quant_graph.graph
    assert legacy_quant_graph.FORBIDDEN_LIVE_TRADING_PATTERNS is FORBIDDEN_LIVE_TRADING_PATTERNS
    assert legacy_quant_graph.QuantSafetyViolation is QuantSafetyViolation
    assert legacy_quant_graph.enforce_quant_safety_guardrail is enforce_quant_safety_guardrail

    assert (
        legacy_discovery_graph.OpportunityDiscoveryPack
        is preset_discovery_graph.OpportunityDiscoveryPack
    )
    assert (
        legacy_discovery_graph.build_opportunity_discovery_subgraph
        is preset_discovery_graph.build_opportunity_discovery_subgraph
    )
    assert legacy_discovery_graph.graph is preset_discovery_graph.graph

    # Direct `from ...graph import graph` must yield the compiled LangGraph instance
    from agentteamgraph.packs.content_media.graph import graph as compiled_content_graph
    from agentteamgraph.packs.opportunity_discovery.graph import graph as compiled_discovery_graph
    from agentteamgraph.packs.quant_research.graph import graph as compiled_quant_graph

    assert compiled_content_graph is preset_content_graph.graph
    assert compiled_quant_graph is preset_quant_graph.graph
    assert compiled_discovery_graph is preset_discovery_graph.graph

    registry = PackRegistry()
    pack_ids = [item["pack_id"] for item in registry.list_packs()]
    assert pack_ids == ["content_media", "quant_research", "opportunity_discovery"]
    assert registry.get("unknown_custom_pack").pack_id == "opportunity_discovery"


@pytest.mark.asyncio
async def test_migrated_quant_pack_subgraph_runs_offline() -> None:
    track = TrackConfig(id="quant_lab", name="Quant Lab", pack="quant_research")
    telemetry = RepoTelemetry(
        repo_name="demo-quant",
        track_id="quant_lab",
        source="local",
        has_agents_md=True,
        has_tasks_md=True,
    )
    res = await legacy_quant_graph.graph.ainvoke({"track": track, "repos": [telemetry]})
    assert res["diagnosis"].pack == "quant_research"
    assert len(res["work_orders"]) == 1
    assert res["work_orders"][0].created_by_pack == "quant_research"


def test_solo_founder_quant_guardrail_blocks_live_trading() -> None:
    safe_order = WorkOrder(
        track_id="quant_lab",
        repo_name="quant-workbench",
        title="Run walk-forward backtest and paper-trading review",
        objective="Validate out-of-sample slippage and survivorship bias.",
        payload={"mode": "paper_validation"},
        created_by_pack="quant_research",
    )
    assert enforce_quant_safety_guardrail([safe_order]) == [safe_order]

    for bad_token in (
        "place_live_order",
        "submit_live_order",
        "broker_api_execute",
        "实盘自动下单",
        "live_broker_order",
    ):
        unsafe = WorkOrder(
            track_id="quant_lab",
            repo_name="quant-workbench",
            title="Routine update",
            objective="Test live block",
            payload={"command": bad_token},
            created_by_pack="quant_research",
        )
        with pytest.raises(QuantSafetyViolation):
            enforce_quant_safety_guardrail([unsafe])


def test_local_scanner_denied_globs_filter() -> None:
    scanner = LocalWorkspaceScanner()

    denied_paths = [
        ".env",
        ".env.local",
        ".env.production",
        "config/.env.prod",
        ".local",
        ".local/app.sqlite",
        ".git",
        ".git/config",
        "node_modules/pkg/index.js",
        "web/node_modules/react/index.js",
        ".venv/lib/site.py",
        "src/__pycache__/main.cpython-311.pyc",
        "cert.pem",
        "certs/tls/server.pem",
        "private.key",
        "keys/signing.key",
    ]
    for path in denied_paths:
        assert scanner.is_path_denied(path), f"Expected `{path}` to be denied"

    allowed_paths = [
        "README.md",
        "AGENTS.md",
        "TASKS.md",
        "PLANS.md",
        "src/app.py",
        "tests/test_app.py",
        ".github",
        ".github/workflows/ci.yml",
        "env.py",
        "env_loader.py",
        "local/app.py",
        "src/local/foo.py",
        "git/utils.py",
        "./env.py",
    ]
    for path in allowed_paths:
        assert not scanner.is_path_denied(path), f"Expected `{path}` to be allowed"

    # Leading-dot extra denied globs must match dotfiles and not be stripped by lstrip
    assert scanner.is_path_denied("subdir/.secret", extra_denied_globs=[".secret*"])
    assert scanner.is_path_denied("./.env")
    assert not scanner.is_path_denied("subdir/secret.py", extra_denied_globs=[".secret*"])


def test_local_scanner_preserves_legitimate_env_and_local_named_files(tmp_path: Path) -> None:
    project = tmp_path / "legit-names"
    project.mkdir()
    (project / "env.py").write_text("VALUE = 1\n", encoding="utf-8")
    (project / "env_loader.py").write_text("VALUE = 2\n", encoding="utf-8")
    local_pkg = project / "local"
    local_pkg.mkdir()
    (local_pkg / "app.py").write_text("APP = True\n", encoding="utf-8")
    git_pkg = project / "git"
    git_pkg.mkdir()
    (git_pkg / "utils.py").write_text("GIT_UTIL = True\n", encoding="utf-8")
    subdir = project / "subdir"
    subdir.mkdir()
    (subdir / ".secret").write_text("HIDDEN_TOKEN=1\n", encoding="utf-8")

    scanner = LocalWorkspaceScanner()
    telemetry = scanner.scan_path(project, denied_globs=[".secret*"])

    assert telemetry.scan_error is None
    assert telemetry.primary_language == "Python"
    assert "env.py" in telemetry.top_level_files
    assert "env_loader.py" in telemetry.top_level_files
    assert "local" in telemetry.top_level_files
    assert "git" in telemetry.top_level_files
    assert (
        scanner._safe_read_text(
            project.resolve(strict=False), "subdir/.secret", extra_denied_globs=[".secret*"]
        )
        == ""
    )


def test_local_scanner_blocks_traversal_and_symlink_to_denied_or_outside(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "symlink-workspace"
    project.mkdir()
    secret_env = project / ".env"
    secret_env.write_text("TOP_SECRET=do_not_leak\n", encoding="utf-8")
    readme = project / "README.md"
    readme.write_text("# Innocent\n", encoding="utf-8")
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("OUTSIDE_SECRET=do_not_leak\n", encoding="utf-8")

    scanner = LocalWorkspaceScanner()
    root_resolved = project.resolve(strict=False)

    # 1. Direct `..` traversal must be rejected in _safe_read_text
    assert scanner._safe_read_text(root_resolved, "../outside_secret.txt") == ""
    assert scanner._safe_read_text(root_resolved, "sub/../../outside_secret.txt") == ""

    # 2. Simulate symlink README.md -> .env (works reliably even on Windows without symlink privilege)
    orig_is_symlink = Path.is_symlink
    orig_readlink = os.readlink
    orig_resolve = Path.resolve

    def _fake_is_symlink(self: Path) -> bool:
        if self.name == "README.md" and self.parent == root_resolved:
            return True
        return orig_is_symlink(self)

    def _fake_readlink(path: os.PathLike[str] | str) -> str:
        if Path(path) == root_resolved / "README.md":
            return ".env"
        return orig_readlink(path)

    def _fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == root_resolved / "README.md":
            return secret_env.resolve(strict=False)
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "is_symlink", _fake_is_symlink)
    monkeypatch.setattr(os, "readlink", _fake_readlink)
    monkeypatch.setattr(Path, "resolve", _fake_resolve)

    assert scanner._safe_read_text(root_resolved, "README.md") == ""
    telemetry = scanner.scan_path(project)
    assert "README.md" not in telemetry.top_level_files
    assert "do_not_leak" not in telemetry.readme_excerpt

    # 3. Simulate dangling outside-root symlink (target does not exist on disk)
    def _fake_dangling_readlink(path: os.PathLike[str] | str) -> str:
        if Path(path) == root_resolved / "README.md":
            return "../../nonexistent_outside_dir/secret.txt"
        return orig_readlink(path)

    monkeypatch.setattr(os, "readlink", _fake_dangling_readlink)
    monkeypatch.setattr(Path, "resolve", orig_resolve)
    assert scanner._resolve_safe_entry(root_resolved, Path("README.md")) is None
    assert scanner._safe_read_text(root_resolved, "README.md") == ""

    # 4. Also test real OS symlink if host permissions allow creating symlinks
    monkeypatch.undo()
    real_link = project / "PLANS.md"
    try:
        real_link.symlink_to(secret_env)
    except (OSError, NotImplementedError):
        return

    assert scanner._safe_read_text(root_resolved, "PLANS.md") == ""
    real_telemetry = scanner.scan_path(project)
    assert "PLANS.md" not in real_telemetry.top_level_files
    assert "do_not_leak" not in real_telemetry.plan_excerpt


def test_local_scanner_scans_project_and_excludes_secrets(tmp_path: Path) -> None:
    project = tmp_path / "sample-service"
    project.mkdir()

    (project / "README.md").write_text(
        "# Sample Service\n\nModular local analytics service with automated tests.\n",
        encoding="utf-8",
    )
    (project / "AGENTS.md").write_text(
        "# Agent Contract\nFollow spec strictly.\n", encoding="utf-8"
    )
    (project / "PLANS.md").write_text(
        "# Execution Plan\nDeliver milestone 1 safely.\n", encoding="utf-8"
    )
    (project / "TASKS.md").write_text(
        """# Backlog
### [x] TASK-001——Bootstrap project
### [x] TASK-002——Add domain models
### [-] TASK-003——Implement local scanner
### [ ] TASK-004——Write release checklist
### [!] TASK-005——Await staging credentials
""",
        encoding="utf-8",
    )

    # Real source and test files (Python)
    src_dir = project / "src"
    src_dir.mkdir()
    (src_dir / "main.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    (src_dir / "helpers.py").write_text("def helper() -> str:\n    return 'ok'\n", encoding="utf-8")

    tests_dir = project / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_main.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )

    workflows = project / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("name: CI\non: [push]\n", encoding="utf-8")

    # Denied secret & noisy directories/files that MUST be skipped completely
    (project / ".env").write_text("API_SECRET=super_secret_env_value\n", encoding="utf-8")
    (project / ".env.local").write_text("LOCAL_SECRET=should_not_appear\n", encoding="utf-8")
    (project / "tls.pem").write_text("DUMMY PEM MATERIAL\n", encoding="utf-8")
    (project / "signing.key").write_text("DUMMY KEY MATERIAL\n", encoding="utf-8")

    local_dir = project / ".local"
    local_dir.mkdir()
    (local_dir / "private.json").write_text('{"secret": true}\n', encoding="utf-8")

    pycache = src_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "main.cpython-311.pyc").write_bytes(b"compiled")

    # Put many .js files in node_modules and .rb files in .venv to confirm pruning works
    nm_dir = project / "node_modules" / "heavy-lib"
    nm_dir.mkdir(parents=True)
    for idx in range(12):
        (nm_dir / f"mod_{idx}.js").write_text("export const x = 1;\n", encoding="utf-8")

    venv_dir = project / ".venv" / "lib"
    venv_dir.mkdir(parents=True)
    for idx in range(10):
        (venv_dir / f"pkg_{idx}.rb").write_text("puts 'ignored'\n", encoding="utf-8")

    scanner = LocalWorkspaceScanner()
    telemetry = scanner.scan_path(project, track_id="ws_sample", role="Backend service")

    assert telemetry.scan_error is None
    assert telemetry.repo_name == "sample-service"
    assert telemetry.source == "local"
    assert telemetry.primary_language == "Python"
    assert telemetry.has_agents_md is True
    assert telemetry.has_plans_md is True
    assert telemetry.has_tasks_md is True
    assert telemetry.has_tests is True
    assert telemetry.has_ci is True
    assert telemetry.description == "Modular local analytics service with automated tests."

    # Verify denied entries never leak into top_level_files
    for forbidden in (
        ".env",
        ".env.local",
        ".local",
        "node_modules",
        ".venv",
        "tls.pem",
        "signing.key",
    ):
        assert forbidden not in telemetry.top_level_files
    assert ".github" in telemetry.top_level_files
    assert "README.md" in telemetry.top_level_files
    assert "TASKS.md" in telemetry.top_level_files

    # Verify backlog parsed by spec_parser.py
    assert telemetry.backlog.source_file == "TASKS.md"
    assert telemetry.backlog.completed == 2
    assert telemetry.backlog.in_progress == 1
    assert telemetry.backlog.pending == 1
    assert telemetry.backlog.blocked == 1
    assert telemetry.backlog.next_task_id == "TASK-003"
    assert telemetry.backlog.next_task_title == "Implement local scanner"

    # Verify signals and no secret leakage
    assert "agent_spec_ready" in telemetry.detected_signals
    assert "structured_backlog" in telemetry.detected_signals
    assert "has_automated_tests" in telemetry.detected_signals
    assert "has_github_workflows" in telemetry.detected_signals
    assert "super_secret_env_value" not in telemetry.readme_excerpt
    assert "super_secret_env_value" not in telemetry.plan_excerpt


@pytest.mark.skipif(shutil.which("git") is None, reason="git CLI not available")
def test_local_scanner_reads_git_branch_and_recent_commits(tmp_path: Path) -> None:
    repo = tmp_path / "git-project"
    repo.mkdir()
    (repo / "README.md").write_text("# Git Project\nTracks commits locally.\n", encoding="utf-8")
    (repo / "app.ts").write_text("export const answer: number = 42;\n", encoding="utf-8")

    def _git(*args: str) -> None:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"

    _git("init", "-b", "main")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "Test Builder")
    _git("add", "README.md")
    _git("commit", "-m", "Initial commit")
    _git("add", "app.ts")
    _git("commit", "-m", "Add TypeScript entrypoint")

    scanner = LocalWorkspaceScanner()
    telemetry = scanner.scan_path(repo)

    assert telemetry.scan_error is None
    assert ".git" not in telemetry.top_level_files
    assert telemetry.primary_language == "TypeScript"
    assert len(telemetry.recent_commits) == 2
    assert telemetry.recent_commits[0].message == "Add TypeScript entrypoint"
    assert telemetry.recent_commits[1].message == "Initial commit"
    assert telemetry.last_pushed_at is not None
    assert telemetry.days_since_last_push == 0
    assert "git_branch:main" in telemetry.detected_signals


@pytest.mark.asyncio
async def test_local_scanner_async_workspaces_and_missing_paths(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws-one"
    ws_dir.mkdir()
    (ws_dir / "README.md").write_text("# Workspace One\nAsync scan check.\n", encoding="utf-8")
    (ws_dir / "secret.custom").write_text("hidden", encoding="utf-8")
    (ws_dir / "service.go").write_text("package main\n", encoding="utf-8")

    mount = _StubWorkspaceMount(
        id="ws_1",
        name="workspace-one",
        root_path=str(ws_dir),
        description="Go microservice",
        denied_globs=["*.custom"],
    )
    missing_path = tmp_path / "does-not-exist"

    scanner = LocalWorkspaceScanner()
    results = await scanner.scan_workspaces([mount, missing_path])
    assert len(results) == 2

    first, second = results
    assert first.repo_name == "workspace-one"
    assert first.track_id == "ws_1"
    assert first.primary_language == "Go"
    assert "secret.custom" not in first.top_level_files

    assert second.scan_error is not None
    assert "not found" in second.scan_error.lower()
