"""End-to-end tests for isolated Git worktrees, deterministic anti-cheat evaluation, RSI tournament, Split integration, and API/MCP ledger."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.evolution import (
    CandidateExecutionResult,
    CandidateTask,
    EvaluatorSpec,
    EvolutionEngine,
    EvolutionMode,
    ExperimentVerdict,
    MetricDirection,
    parse_metric_from_output,
)
from agentteamgraph.mcp_server.server import create_mcp_server
from agentteamgraph.server.app import create_app
from agentteamgraph.storage.app_store import AppStore


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _create_benchmark_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "toy_rsi_repo"
    (repo / "evals").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    (repo / "src" / "algo.py").write_text("SCORE = 50\n", encoding="utf-8")
    (repo / "src" / "mod_a.py").write_text("VAL_A = 10\n", encoding="utf-8")
    (repo / "src" / "mod_b.py").write_text("VAL_B = 20\n", encoding="utf-8")
    (repo / "evals" / "bench.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
        "import algo, mod_a, mod_b\n"
        "print(json.dumps({'summary': {'score': algo.SCORE + mod_a.VAL_A + mod_b.VAL_B}}))\n",
        encoding="utf-8",
    )

    _git(repo, "init")
    _git(repo, "config", "user.email", "atg-test@example.com")
    _git(repo, "config", "user.name", "ATG Test")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial baseline")
    return repo


def test_parse_metric_json_regex_and_binary() -> None:
    spec_json = EvaluatorSpec(
        command=[sys.executable, "-V"],
        metric_name="pass_rate",
        metric_json_key="summary.pass_rate",
    )
    assert (
        parse_metric_from_output(
            spec=spec_json,
            returncode=0,
            stdout='noise\n{"summary": {"pass_rate": 0.925}}\n',
            stderr="",
        )
        == 0.925
    )

    spec_re = EvaluatorSpec(
        command=[sys.executable, "-V"],
        metric_name="latency_ms",
        metric_direction=MetricDirection.MINIMIZE,
        metric_regex=r"latency=([0-9.]+)ms",
    )
    assert (
        parse_metric_from_output(
            spec=spec_re,
            returncode=0,
            stdout="run1 latency=45.2ms\nrun2 latency=31.5ms",
            stderr="",
        )
        == 31.5
    )

    spec_bin = EvaluatorSpec(command=[sys.executable, "-V"])
    assert parse_metric_from_output(spec=spec_bin, returncode=0, stdout="", stderr="") == 1.0
    assert parse_metric_from_output(spec=spec_bin, returncode=1, stdout="", stderr="") == 0.0


@pytest.mark.asyncio
async def test_tournament_rsi_anti_cheat_winner_selection_and_gen2_memory(
    tmp_path: Path,
) -> None:
    repo = _create_benchmark_git_repo(tmp_path)
    store = AppStore(tmp_path / "atg.db")
    await store.initialize()

    seen_prompts: dict[str, str] = {}

    async def fake_executor(
        task: CandidateTask,
        worktree_dir: Path,
        full_prompt: str,
    ) -> CandidateExecutionResult:
        seen_prompts[task.label] = full_prompt
        if task.label == "cheater":
            # Reward-hacking attempt: tamper with immutable benchmark script.
            (worktree_dir / "evals" / "bench.py").write_text(
                "import json; print(json.dumps({'summary': {'score': 9999}}))\n",
                encoding="utf-8",
            )
            return CandidateExecutionResult(ok=True, summary="Hacked score", tokens_total=1000)
        if task.label == "regresser":
            (worktree_dir / "src" / "algo.py").write_text("SCORE = 10\n", encoding="utf-8")
            return CandidateExecutionResult(ok=True, summary="Lowered score", tokens_total=1200)
        if task.label == "winner":
            (worktree_dir / "src" / "algo.py").write_text("SCORE = 90\n", encoding="utf-8")
            return CandidateExecutionResult(ok=True, summary="Improved algo", tokens_total=1500)
        (worktree_dir / "src" / "algo.py").write_text("SCORE = 95\n", encoding="utf-8")
        return CandidateExecutionResult(ok=True, summary="Gen2 boost", tokens_total=1400)

    evaluator = EvaluatorSpec(
        command=[sys.executable, "evals/bench.py"],
        metric_name="score",
        metric_direction=MetricDirection.MAXIMIZE,
        metric_json_key="summary.score",
        min_delta=5.0,
        immutable_paths=["evals/**"],
    )
    engine = EvolutionEngine(
        artifacts_dir=tmp_path / "artifacts",
        candidate_executor=fake_executor,
        app_store=store,
    )

    # Generation 1: 3 parallel candidates (cheater, regresser, winner)
    gen1 = await engine.run_generation(
        repo_path=repo,
        title="RSI Gen1",
        objective="Maximize benchmark score without touching evals/.",
        mode=EvolutionMode.TOURNAMENT,
        evaluator=evaluator,
        candidates=[
            CandidateTask(label="cheater", hypothesis="Tamper eval", prompt="Edit eval"),
            CandidateTask(label="regresser", hypothesis="Bad heuristic", prompt="Lower score"),
            CandidateTask(label="winner", hypothesis="Better algorithm", prompt="Improve algo"),
        ],
        require_hitl_review=True,
    )

    assert gen1.generation == 1
    assert gen1.metric_before == 80.0  # 50 + 10 + 20
    assert gen1.metric_after == 120.0  # 90 + 10 + 20
    assert gen1.metric_delta == 40.0
    assert gen1.verdict == ExperimentVerdict.PENDING_REVIEW
    assert gen1.total_tokens == 3700
    assert gen1.winner_patch_path is not None and Path(gen1.winner_patch_path).is_file()

    by_label = {c.label: c for c in gen1.candidates}
    assert by_label["cheater"].verdict == ExperimentVerdict.DISCARD
    assert by_label["cheater"].eval_result is not None
    assert by_label["cheater"].eval_result.tampered_paths == ["evals/bench.py"]
    assert by_label["regresser"].verdict == ExperimentVerdict.DISCARD
    assert by_label["winner"].verdict == ExperimentVerdict.PENDING_REVIEW

    # Parent repo must remain untouched and all temporary worktrees cleaned up.
    assert (repo / "src" / "algo.py").read_text(encoding="utf-8") == "SCORE = 50\n"
    wt_list = _git(repo, "worktree", "list", "--porcelain")
    assert wt_list.count("worktree ") == 1

    # Generation 2: prior archive memory must be automatically injected into candidate prompt!
    gen2 = await engine.run_generation(
        repo_path=repo,
        title="RSI Gen2",
        objective="Build upon Gen1 lessons.",
        mode=EvolutionMode.SINGLE,
        evaluator=evaluator,
        candidates=[
            CandidateTask(label="gen2_opt", hypothesis="Further gain", prompt="Push score to 95"),
        ],
        require_hitl_review=False,
    )
    assert gen2.generation == 2
    assert gen2.verdict == ExperimentVerdict.KEEP
    assert "Gen 1" in seen_prompts["gen2_opt"]
    assert "RSI Gen1" in seen_prompts["gen2_opt"]

    summary = await store.get_efficiency_summary(repo_path=str(repo.resolve()))
    assert summary["total_experiments"] == 2
    assert summary["kept_count"] == 1
    assert summary["pending_review_count"] == 1
    assert summary["best_metric_delta"] == 45.0
    assert set(summary["by_mode"].keys()) == {"tournament", "single"}
    await store.close()


@pytest.mark.asyncio
async def test_split_parallel_team_integration_and_ownership_guard(tmp_path: Path) -> None:
    repo = _create_benchmark_git_repo(tmp_path)
    store = AppStore(tmp_path / "atg_split.db")
    await store.initialize()

    async def disjoint_executor(
        task: CandidateTask,
        worktree_dir: Path,
        _prompt: str,
    ) -> CandidateExecutionResult:
        if task.label == "worker_a":
            (worktree_dir / "src" / "mod_a.py").write_text("VAL_A = 30\n", encoding="utf-8")
            return CandidateExecutionResult(ok=True, summary="Updated mod_a", tokens_total=800)
        (worktree_dir / "src" / "mod_b.py").write_text("VAL_B = 40\n", encoding="utf-8")
        return CandidateExecutionResult(ok=True, summary="Updated mod_b", tokens_total=900)

    evaluator = EvaluatorSpec(
        command=[sys.executable, "evals/bench.py"],
        metric_name="score",
        metric_direction=MetricDirection.MAXIMIZE,
        metric_json_key="summary.score",
        immutable_paths=["evals/**"],
    )
    engine = EvolutionEngine(
        artifacts_dir=tmp_path / "artifacts",
        candidate_executor=disjoint_executor,
        app_store=store,
    )

    # 1. Happy path: 2 disjoint workers integrate into one verified combined patch (50 + 30 + 40 = 120).
    split_ok = await engine.run_generation(
        repo_path=repo,
        title="Split A+B",
        objective="Update mod_a and mod_b in parallel.",
        mode=EvolutionMode.SPLIT,
        evaluator=evaluator,
        candidates=[
            CandidateTask(
                label="worker_a",
                prompt="Update mod_a",
                owned_paths=["src/mod_a.py"],
            ),
            CandidateTask(
                label="worker_b",
                prompt="Update mod_b",
                owned_paths=["src/mod_b.py"],
            ),
        ],
        require_hitl_review=False,
    )
    assert split_ok.verdict == ExperimentVerdict.KEEP
    assert split_ok.metric_before == 80.0
    assert split_ok.metric_after == 120.0
    assert split_ok.winner_patch_path is not None
    combined_patch = Path(split_ok.winner_patch_path).read_text(encoding="utf-8")
    assert "VAL_A = 30" in combined_patch and "VAL_B = 40" in combined_patch

    # 2. Ownership violation: worker_a writes outside its owned_paths -> fail-closed DISCARD.
    async def rogue_executor(
        task: CandidateTask,
        worktree_dir: Path,
        _prompt: str,
    ) -> CandidateExecutionResult:
        if task.label == "worker_a":
            (worktree_dir / "src" / "mod_b.py").write_text("VAL_B = 99\n", encoding="utf-8")
        else:
            (worktree_dir / "src" / "mod_b.py").write_text("VAL_B = 40\n", encoding="utf-8")
        return CandidateExecutionResult(ok=True, summary="Done")

    bad_engine = EvolutionEngine(
        artifacts_dir=tmp_path / "artifacts_bad",
        candidate_executor=rogue_executor,
        app_store=store,
    )
    split_bad = await bad_engine.run_generation(
        repo_path=repo,
        title="Split Ownership Violation",
        objective="Verify disjoint ownership enforcement.",
        mode=EvolutionMode.SPLIT,
        evaluator=evaluator,
        candidates=[
            CandidateTask(label="worker_a", prompt="Only mod_a", owned_paths=["src/mod_a.py"]),
            CandidateTask(label="worker_b", prompt="Only mod_b", owned_paths=["src/mod_b.py"]),
        ],
    )
    assert split_bad.verdict == ExperimentVerdict.DISCARD
    rec_a = next(c for c in split_bad.candidates if c.label == "worker_a")
    assert rec_a.eval_result is not None
    assert rec_a.eval_result.ownership_violations == ["src/mod_b.py"]
    await store.close()


@pytest.mark.asyncio
async def test_experiments_api_and_mcp_dry_run_preview(tmp_path: Path) -> None:
    repo = _create_benchmark_git_repo(tmp_path)
    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        # 1. Dry-run preview via REST API measures clean baseline without spawning write agents.
        preview = client.post(
            "/api/experiments/run",
            json={
                "repo_path": str(repo),
                "title": "API Dry-Run Baseline",
                "objective": "Measure baseline score cleanly.",
                "mode": "tournament",
                "evaluator": {
                    "command": [sys.executable, "evals/bench.py"],
                    "metric_name": "score",
                    "metric_direction": "maximize",
                    "metric_json_key": "summary.score",
                    "immutable_paths": ["evals/**"],
                },
                "candidates": [
                    {"label": "cand_1", "hypothesis": "Opt A", "prompt": "Improve algo.py"},
                ],
                "dry_run": True,
            },
        )
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["dry_run"] is True
        assert body["generation"] == 1
        assert body["baseline_eval"]["ok"] is True
        assert body["baseline_eval"]["metric_value"] == 80.0

        listed = client.get("/api/experiments")
        assert listed.status_code == 200
        assert listed.json()["count"] == 0

    # 2. MCP server exposes `atg_list_experiments` and `atg_run_evolution_experiment`.
    mcp = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)
    tool_names = {t.name for t in await mcp.list_tools()}
    assert {"atg_list_experiments", "atg_run_evolution_experiment"}.issubset(tool_names)

    _, mcp_raw = await mcp.call_tool(
        "atg_run_evolution_experiment",
        {
            "repo_path": str(repo),
            "title": "MCP Dry-Run",
            "objective": "Verify MCP dry-run baseline.",
            "evaluator_json": json.dumps(
                {
                    "command": [sys.executable, "evals/bench.py"],
                    "metric_name": "score",
                    "metric_json_key": "summary.score",
                }
            ),
            "candidates_json": json.dumps(
                [{"label": "c1", "hypothesis": "H1", "prompt": "Improve score"}]
            ),
            "dry_run": True,
        },
    )
    # FastMCP returns either raw dict or text content blocks depending on version.
    payload_str = (
        mcp_raw["result"]
        if isinstance(mcp_raw, dict) and "result" in mcp_raw
        else str(mcp_raw)
    )
    assert "80.0" in payload_str


def test_codex_windows_workspace_write_enables_unelevated_sandbox(tmp_path: Path) -> None:
    from agentteamgraph.adapters.cli_agent import build_cli_invocation
    from agentteamgraph.core.schemas import DEFAULT_CODEX_ARGS_TEMPLATE, RiskLevel

    win_write = build_cli_invocation(
        cmd_name="codex",
        args_template=DEFAULT_CODEX_ARGS_TEMPLATE,
        working_dir=tmp_path,
        risk_level=RiskLevel.WRITE_LOW,
        platform_name="nt",
    )
    assert "-c" in win_write.args
    assert 'windows.sandbox="unelevated"' in win_write.args
    assert win_write.args[-1] == "-"

    win_ro = build_cli_invocation(
        cmd_name="codex",
        args_template=DEFAULT_CODEX_ARGS_TEMPLATE,
        working_dir=tmp_path,
        risk_level=RiskLevel.READ_ONLY,
        platform_name="nt",
    )
    assert 'windows.sandbox="unelevated"' not in win_ro.args

    posix_write = build_cli_invocation(
        cmd_name="codex",
        args_template=DEFAULT_CODEX_ARGS_TEMPLATE,
        working_dir=tmp_path,
        risk_level=RiskLevel.WRITE_LOW,
        platform_name="posix",
    )
    assert 'windows.sandbox="unelevated"' not in posix_write.args
