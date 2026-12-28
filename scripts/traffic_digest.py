"""Daily GitHub traffic & star/fork digest with permanent history merge and SMTP email alerts.

Uses only the Python standard library so it runs cleanly in GitHub Actions with zero extra deps.
"""

from __future__ import annotations

import json
import os
import smtplib
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

GITHUB_API_BASE = "https://api.github.com"


def _github_get(path: str, token: str) -> Any:
    url = f"{GITHUB_API_BASE}{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "AgentTeamGraph-TrafficDigest/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {
            "last_checked_at": None,
            "totals": {"stars": 0, "forks": 0, "open_issues": 0, "watchers": 0},
            "daily_clones": {},
            "daily_views": {},
        }
    data = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {
            "last_checked_at": None,
            "totals": {"stars": 0, "forks": 0, "open_issues": 0, "watchers": 0},
            "daily_clones": {},
            "daily_views": {},
        }
    data.setdefault("totals", {"stars": 0, "forks": 0, "open_issues": 0, "watchers": 0})
    data.setdefault("daily_clones", {})
    data.setdefault("daily_views", {})
    return data


def _merge_daily_series(
    existing: dict[str, dict[str, int]],
    incoming_items: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, int]], int, int]:
    """Merge GitHub 14-day daily traffic series into permanent history and return (merged, new_count, new_uniques)."""
    merged: dict[str, dict[str, int]] = {
        day: {"count": int(vals.get("count", 0)), "uniques": int(vals.get("uniques", 0))}
        for day, vals in existing.items()
    }
    delta_count = 0
    delta_uniques = 0
    for item in incoming_items:
        ts = str(item.get("timestamp", ""))[:10]
        if not ts:
            continue
        count = int(item.get("count", 0))
        uniques = int(item.get("uniques", 0))
        prev = merged.get(ts, {"count": 0, "uniques": 0})
        if count > prev["count"]:
            delta_count += count - prev["count"]
        if uniques > prev["uniques"]:
            delta_uniques += uniques - prev["uniques"]
        merged[ts] = {
            "count": max(prev["count"], count),
            "uniques": max(prev["uniques"], uniques),
        }
    return merged, delta_count, delta_uniques


def compute_digest(
    *,
    repo: str,
    prev_state: dict[str, Any],
    repo_info: dict[str, Any],
    clones_payload: dict[str, Any] | None,
    views_payload: dict[str, Any] | None,
    referrers_payload: list[dict[str, Any]] | None,
    traffic_warning: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute updated persistent state and human-readable digest metrics."""
    is_first_run = prev_state.get("last_checked_at") is None
    prev_totals = prev_state.get("totals", {})

    stars = int(repo_info.get("stargazers_count", 0))
    forks = int(repo_info.get("forks_count", 0))
    open_issues = int(repo_info.get("open_issues_count", 0))
    watchers = int(repo_info.get("subscribers_count", 0))

    stars_delta = stars if is_first_run else stars - int(prev_totals.get("stars", 0))
    forks_delta = forks if is_first_run else forks - int(prev_totals.get("forks", 0))
    issues_delta = (
        open_issues if is_first_run else open_issues - int(prev_totals.get("open_issues", 0))
    )

    clones_list = list((clones_payload or {}).get("clones", []))
    views_list = list((views_payload or {}).get("views", []))

    merged_clones, new_clones, new_unique_cloners = _merge_daily_series(
        prev_state.get("daily_clones", {}), clones_list
    )
    merged_views, new_views, new_unique_visitors = _merge_daily_series(
        prev_state.get("daily_views", {}), views_list
    )

    total_clones_all_time = sum(v["count"] for v in merged_clones.values())
    total_views_all_time = sum(v["count"] for v in merged_views.values())

    has_new_activity = any(
        val > 0
        for val in (
            stars_delta,
            forks_delta,
            issues_delta,
            new_clones,
            new_views,
        )
    )

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    next_state: dict[str, Any] = {
        "repo": repo,
        "last_checked_at": now_iso,
        "totals": {
            "stars": stars,
            "forks": forks,
            "open_issues": open_issues,
            "watchers": watchers,
        },
        "daily_clones": dict(sorted(merged_clones.items())),
        "daily_views": dict(sorted(merged_views.items())),
    }

    referrers = [
        {
            "referrer": str(item.get("referrer", "")),
            "count": int(item.get("count", 0)),
            "uniques": int(item.get("uniques", 0)),
        }
        for item in (referrers_payload or [])[:5]
    ]

    summary: dict[str, Any] = {
        "repo": repo,
        "checked_at": now_iso,
        "is_first_run": is_first_run,
        "has_new_activity": has_new_activity,
        "stars": stars,
        "stars_delta": stars_delta,
        "forks": forks,
        "forks_delta": forks_delta,
        "open_issues": open_issues,
        "issues_delta": issues_delta,
        "new_clones": new_clones,
        "new_unique_cloners": new_unique_cloners,
        "total_clones_all_time": total_clones_all_time,
        "new_views": new_views,
        "new_unique_visitors": new_unique_visitors,
        "total_views_all_time": total_views_all_time,
        "tracked_days": len(set(merged_clones) | set(merged_views)),
        "top_referrers": referrers,
        "traffic_warning": traffic_warning,
    }
    return next_state, summary


def format_digest_text(summary: dict[str, Any]) -> tuple[str, str]:
    repo = summary["repo"]
    subject_parts: list[str] = []
    if summary["stars_delta"] > 0:
        subject_parts.append(f"+{summary['stars_delta']} Star")
    if summary["forks_delta"] > 0:
        subject_parts.append(f"+{summary['forks_delta']} Fork")
    if summary["new_clones"] > 0:
        subject_parts.append(f"+{summary['new_clones']} Clone")
    if summary["new_views"] > 0:
        subject_parts.append(f"+{summary['new_views']} View")
    tag = ", ".join(subject_parts) if subject_parts else "Status Check"
    subject = f"[{repo}] GitHub Traffic Digest: {tag}"

    lines = [
        f"Repository: https://github.com/{repo}",
        f"Checked at (UTC): {summary['checked_at']}",
        "",
        "=== Delta Since Last Check ===",
        f"- Stars:       {summary['stars']} ({summary['stars_delta']:+d})",
        f"- Forks:       {summary['forks']} ({summary['forks_delta']:+d})",
        f"- Open Issues: {summary['open_issues']} ({summary['issues_delta']:+d})",
        f"- New Clones:  +{summary['new_clones']} (unique +{summary['new_unique_cloners']}) | Archived All-Time: {summary['total_clones_all_time']}",
        f"- New Views:   +{summary['new_views']} (unique +{summary['new_unique_visitors']}) | Archived All-Time: {summary['total_views_all_time']}",
        f"- Archived Days: {summary['tracked_days']}",
    ]

    if summary["top_referrers"]:
        lines.append("")
        lines.append("=== Top Referrers (Last 14 Days) ===")
        for ref in summary["top_referrers"]:
            lines.append(f"- {ref['referrer']}: {ref['count']} views ({ref['uniques']} unique)")

    if summary["traffic_warning"]:
        lines.append("")
        lines.append(f"[Note] {summary['traffic_warning']}")

    return subject, "\n".join(lines) + "\n"


def send_email(
    *,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_pass: str,
    to_email: str,
    subject: str,
    body: str,
) -> None:
    msg = EmailMessage()
    msg["From"] = smtp_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)


def run() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "superlinjingxiang/AgentTeamGraph").strip()
    traffic_pat = os.environ.get("TRAFFIC_PAT", "").strip()
    fallback_token = os.environ.get("GITHUB_TOKEN", "").strip()
    api_token = traffic_pat or fallback_token

    state_path = Path(os.environ.get("STATE_FILE", ".traffic_state/history.json"))
    force_send = os.environ.get("FORCE_SEND", "false").strip().lower() in {"1", "true", "yes"}

    prev_state = load_state(state_path)
    repo_info = _github_get(f"/repos/{repo}", api_token)

    clones_payload: dict[str, Any] | None = None
    views_payload: dict[str, Any] | None = None
    referrers_payload: list[dict[str, Any]] | None = None
    traffic_warning = ""

    if not traffic_pat:
        traffic_warning = (
            "TRAFFIC_PAT secret is not configured; GitHub's default GITHUB_TOKEN cannot read "
            "/traffic/clones or /traffic/views. Add a Fine-grained PAT with Administration: Read."
        )
    else:
        try:
            clones_payload = _github_get(f"/repos/{repo}/traffic/clones", traffic_pat)
            views_payload = _github_get(f"/repos/{repo}/traffic/views", traffic_pat)
            referrers_payload = _github_get(f"/repos/{repo}/traffic/popular/referrers", traffic_pat)
        except urllib.error.HTTPError as exc:
            traffic_warning = (
                f"Traffic API returned HTTP {exc.code}; check TRAFFIC_PAT permissions."
            )

    next_state, summary = compute_digest(
        repo=repo,
        prev_state=prev_state,
        repo_info=repo_info,
        clones_payload=clones_payload,
        views_payload=views_payload,
        referrers_payload=referrers_payload,
        traffic_warning=traffic_warning,
    )

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(next_state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    subject, body = format_digest_text(summary)
    print(subject)
    print(body)

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if step_summary:
        with Path(step_summary).open("a", encoding="utf-8") as fh:
            fh.write(f"### {subject}\n\n```\n{body}```\n")

    should_send = force_send or bool(summary["has_new_activity"])
    if not should_send:
        print("No new activity since last check; skipping email.")
        return 0

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "465").strip() or "465")
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    to_email = os.environ.get("NOTIFY_EMAIL", "").strip() or smtp_user

    if not (smtp_host and smtp_user and smtp_pass and to_email):
        print("SMTP secrets (SMTP_HOST/SMTP_USER/SMTP_PASS) not configured; skipping email send.")
        return 0

    send_email(
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_user=smtp_user,
        smtp_pass=smtp_pass,
        to_email=to_email,
        subject=subject,
        body=body,
    )
    print(f"Digest email sent to {to_email}.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
