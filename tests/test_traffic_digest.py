"""Unit tests for scripts/traffic_digest.py (permanent traffic merge, delta detection, SMTP send)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "traffic_digest.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("traffic_digest", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["traffic_digest"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_compute_digest_merges_history_and_tracks_deltas() -> None:
    mod = _load_module()

    prev_state = {
        "last_checked_at": "2026-12-27T01:00:00Z",
        "totals": {"stars": 5, "forks": 1, "open_issues": 0, "watchers": 1},
        "daily_clones": {
            "2026-12-10": {"count": 4, "uniques": 2},
            "2026-12-27": {"count": 3, "uniques": 2},
        },
        "daily_views": {
            "2026-12-27": {"count": 20, "uniques": 10},
        },
    }
    repo_info = {
        "stargazers_count": 7,
        "forks_count": 2,
        "open_issues_count": 1,
        "subscribers_count": 1,
    }
    clones_payload = {
        "clones": [
            {"timestamp": "2026-12-27T00:00:00Z", "count": 5, "uniques": 3},
            {"timestamp": "2026-12-28T00:00:00Z", "count": 2, "uniques": 2},
        ]
    }
    views_payload = {
        "views": [
            {"timestamp": "2026-12-27T00:00:00Z", "count": 20, "uniques": 10},
            {"timestamp": "2026-12-28T00:00:00Z", "count": 12, "uniques": 8},
        ]
    }
    referrers = [{"referrer": "v2ex.com", "count": 15, "uniques": 9}]

    next_state, summary = mod.compute_digest(
        repo="superlinjingxiang/AgentTeamGraph",
        prev_state=prev_state,
        repo_info=repo_info,
        clones_payload=clones_payload,
        views_payload=views_payload,
        referrers_payload=referrers,
    )

    assert summary["has_new_activity"] is True
    assert summary["stars_delta"] == 2
    assert summary["forks_delta"] == 1
    assert summary["issues_delta"] == 1
    assert summary["new_clones"] == 4  # (5 - 3) + 2
    assert summary["new_unique_cloners"] == 3  # (3 - 2) + 2
    assert summary["new_views"] == 12
    # Older archived day (2026-12-10) outside GitHub's 14-day window is preserved
    assert "2026-12-10" in next_state["daily_clones"]
    assert summary["total_clones_all_time"] == 4 + 5 + 2

    subject, body = mod.format_digest_text(summary)
    assert "+2 Star" in subject
    assert "+4 Clone" in subject
    assert "v2ex.com" in body


def test_run_skips_email_when_no_activity_and_sends_when_forced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_module()
    state_file = tmp_path / "history.json"
    state_file.write_text(
        '{"last_checked_at":"2026-12-27T01:00:00Z","totals":{"stars":3,"forks":0,"open_issues":0,"watchers":1},"daily_clones":{},"daily_views":{}}',
        encoding="utf-8",
    )

    monkeypatch.setenv("GITHUB_REPOSITORY", "superlinjingxiang/AgentTeamGraph")
    monkeypatch.setenv("STATE_FILE", str(state_file))
    monkeypatch.setenv("TRAFFIC_PAT", "dummy-token")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASS", "app-pass")
    monkeypatch.setenv("NOTIFY_EMAIL", "owner@example.com")
    monkeypatch.setenv("FORCE_SEND", "false")

    def _fake_get(path: str, _token: str) -> Any:
        if path.endswith("/traffic/clones"):
            return {"clones": []}
        if path.endswith("/traffic/views"):
            return {"views": []}
        if path.endswith("/traffic/popular/referrers"):
            return []
        return {
            "stargazers_count": 3,
            "forks_count": 0,
            "open_issues_count": 0,
            "subscribers_count": 1,
        }

    mock_send = MagicMock()
    monkeypatch.setattr(mod, "_github_get", _fake_get)
    monkeypatch.setattr(mod, "send_email", mock_send)

    assert mod.run() == 0
    mock_send.assert_not_called()

    monkeypatch.setenv("FORCE_SEND", "true")
    assert mod.run() == 0
    mock_send.assert_called_once()
    kwargs = mock_send.call_args.kwargs
    assert kwargs["to_email"] == "owner@example.com"
    assert kwargs["smtp_port"] == 465


def test_send_email_supports_ssl_465_and_starttls_587(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()

    ssl_server = MagicMock()
    ssl_cm = MagicMock()
    ssl_cm.__enter__.return_value = ssl_server
    ssl_ctor = MagicMock(return_value=ssl_cm)
    monkeypatch.setattr(mod.smtplib, "SMTP_SSL", ssl_ctor)

    mod.send_email(
        smtp_host="smtp.qq.com",
        smtp_port=465,
        smtp_user="u@qq.com",
        smtp_pass="secret",
        to_email="u@qq.com",
        subject="Test SSL",
        body="Hello",
    )
    ssl_ctor.assert_called_once_with("smtp.qq.com", 465, timeout=20)
    ssl_server.login.assert_called_once_with("u@qq.com", "secret")
    ssl_server.send_message.assert_called_once()

    tls_server = MagicMock()
    tls_cm = MagicMock()
    tls_cm.__enter__.return_value = tls_server
    tls_ctor = MagicMock(return_value=tls_cm)
    monkeypatch.setattr(mod.smtplib, "SMTP", tls_ctor)

    mod.send_email(
        smtp_host="smtp.office365.com",
        smtp_port=587,
        smtp_user="u@outlook.com",
        smtp_pass="secret",
        to_email="u@outlook.com",
        subject="Test TLS",
        body="Hello",
    )
    tls_ctor.assert_called_once_with("smtp.office365.com", 587, timeout=20)
    tls_server.starttls.assert_called_once()
    tls_server.login.assert_called_once_with("u@outlook.com", "secret")
    tls_server.send_message.assert_called_once()
