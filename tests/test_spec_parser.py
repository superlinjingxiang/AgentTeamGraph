"""Tests for TASKS.md / checklist spec parsing and repository signal extraction."""

from agentteamgraph.scanners.spec_parser import detect_repo_signals, parse_tasks_markdown


def test_parse_heading_and_checklist_tasks() -> None:
    sample = """
# MVP Backlog

### [x] TASK-001——Setup reproducible repository
### [x] TASK-002——Domain models
### [-] TASK-003——Walk-forward backtest validation
### [ ] TASK-004——Paper trading journal
### [!] TASK-005——Pending third-party quote license
"""
    summary = parse_tasks_markdown(sample, source_file="TASKS.md")
    assert summary.completed == 2
    assert summary.in_progress == 1
    assert summary.pending == 1
    assert summary.blocked == 1
    assert summary.total == 5
    assert summary.completion_pct == 40.0
    assert summary.next_task_id == "TASK-003"
    assert summary.next_task_title == "Walk-forward backtest validation"
    assert summary.blocked_items == ["TASK-005: Pending third-party quote license"]


def test_detect_repo_signals() -> None:
    signals = detect_repo_signals(
        top_level_files=["AGENTS.md", "TASKS.md", "SEO_STRATEGY.md", "tests", ".github"],
        readme_text="Self-hosted Umami analytics ready; preview stays noindex until domain purchase.",
        plan_text="14天付费验证计划",
        days_since_last_push=25,
    )
    assert "agent_spec_ready" in signals
    assert "structured_backlog" in signals
    assert "seo_monetization_ready" in signals
    assert "analytics_instrumented" in signals
    assert "unlaunched_preview_bottleneck" in signals
    assert "active_paid_validation" in signals
    assert "stalled_over_21d" in signals
