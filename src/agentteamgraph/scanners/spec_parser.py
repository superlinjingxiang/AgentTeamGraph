"""Parsers for repository task backlogs (TASKS.md) and planning signals."""

from __future__ import annotations

import re

from agentteamgraph.core.schemas import TaskBacklogSummary

# Matches both heading-based tasks (### [x] TASK-001——Title) and list checklists (- [ ] Item)
_TASK_RE = re.compile(r"^\s*(?:#{1,6}\s+|[-*]\s+)\[(?P<state>[xX \-\!])\]\s+(?P<body>.+?)\s*$")
_TASK_ID_RE = re.compile(r"^(?P<id>[A-Z]+-\d+)\s*[—–\-:：]*\s*(?P<title>.+)$")


def parse_tasks_markdown(content: str, source_file: str = "TASKS.md") -> TaskBacklogSummary:
    """Parse Markdown task checklists and heading-based TASK backlogs into structured telemetry."""
    completed = 0
    in_progress = 0
    pending = 0
    blocked = 0
    next_task_id: str | None = None
    next_task_title: str | None = None
    blocked_items: list[str] = []

    for line in content.splitlines():
        match = _TASK_RE.match(line)
        if not match:
            continue
        state = match.group("state").lower()
        body = match.group("body").strip()

        task_id: str | None = None
        task_title = body
        id_match = _TASK_ID_RE.match(body)
        if id_match:
            task_id = id_match.group("id")
            task_title = id_match.group("title").strip()

        if state == "x":
            completed += 1
        elif state == "-":
            in_progress += 1
            if next_task_title is None:
                next_task_id = task_id
                next_task_title = task_title
        elif state == "!":
            blocked += 1
            blocked_items.append(f"{task_id}: {task_title}" if task_id else task_title)
        else:
            pending += 1
            if next_task_title is None:
                next_task_id = task_id
                next_task_title = task_title

    return TaskBacklogSummary(
        source_file=source_file,
        completed=completed,
        in_progress=in_progress,
        pending=pending,
        blocked=blocked,
        next_task_id=next_task_id,
        next_task_title=next_task_title,
        blocked_items=blocked_items[:10],
    )


def detect_repo_signals(
    top_level_files: list[str],
    readme_text: str = "",
    plan_text: str = "",
    days_since_last_push: int | None = None,
) -> list[str]:
    """Derive engineering & monetization readiness signals from repo files and docs."""
    lower_files = {f.lower() for f in top_level_files}
    combined_text = f"{readme_text}\n{plan_text}".lower()
    signals: list[str] = []

    if "agents.md" in lower_files or "plans.md" in lower_files:
        signals.append("agent_spec_ready")
    if "tasks.md" in lower_files:
        signals.append("structured_backlog")
    if "seo_strategy.md" in lower_files or "sitemap" in combined_text:
        signals.append("seo_monetization_ready")
    if "dockerfile" in lower_files or "docker-compose.yml" in lower_files:
        signals.append("containerized")
    if "tests" in lower_files or "pytest.ini" in lower_files or "vitest.config.mts" in lower_files:
        signals.append("has_automated_tests")
    if ".github" in lower_files:
        signals.append("has_github_workflows")
    if "playwright" in combined_text or "uploader" in lower_files:
        signals.append("automation_pipeline")
    if "analytics" in combined_text or "umami" in combined_text:
        signals.append("analytics_instrumented")
    if (
        "14 天" in combined_text
        or "14天" in combined_text
        or "付费验证" in combined_text
        or "paid" in combined_text
    ):
        signals.append("active_paid_validation")
    if "noindex" in combined_text or "示例数据" in combined_text or "尚未购买" in combined_text:
        signals.append("unlaunched_preview_bottleneck")
    if days_since_last_push is not None and days_since_last_push >= 21:
        signals.append("stalled_over_21d")
    elif days_since_last_push is not None and days_since_last_push <= 7:
        signals.append("high_recent_velocity")

    return signals
