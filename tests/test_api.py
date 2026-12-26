"""End-to-end tests for FastAPI backend endpoints, HITL resume, revenue ledger, and war-room chat."""

from pathlib import Path

from fastapi.testclient import TestClient

from venturegraph.core.config import RuntimeSettings
from venturegraph.server.app import create_app


def test_api_full_demo_workflow(tmp_path: Path) -> None:
    settings = RuntimeSettings(
        venture_mode="demo",
        venture_data_dir=str(tmp_path / ".local"),
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        # 1. Health check
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["demo_mode"] is True

        # 2. Trigger portfolio scan
        s = client.post("/api/scan")
        assert s.status_code == 200
        assert s.json()["scanned_count"] == 5

        # 3. Start LangGraph CEO plan -> pauses at HITL interrupt
        p = client.post("/api/runs/plan", json={"dry_run": True})
        assert p.status_code == 200
        p_body = p.json()
        assert p_body["status"] == "interrupted"
        thread_id = p_body["thread_id"]

        # 4. Overview reflects pending approval
        ov = client.get("/api/overview")
        assert ov.status_code == 200
        assert ov.json()["pending_approval"]["thread_id"] == thread_id

        # 5. Resume via approve_all
        r = client.post(
            f"/api/approvals/{thread_id}/resume",
            json={"mode": "approve_all"},
        )
        assert r.status_code == 200
        assert r.json()["status"] == "completed"
        assert len(r.json()["dispatch_results"]) >= 3

        # 6. Log revenue and verify overview North Star updates
        rev = client.post(
            "/api/revenue",
            json={
                "track_id": "content_matrix",
                "period_month": "2026-12",
                "amount": 6000,
                "category": "revenue",
                "note": "Commercial template deals",
            },
        )
        assert rev.status_code == 200
        ov2 = client.get("/api/overview").json()
        assert ov2["north_star"]["current_monthly_revenue"] >= 6000

        # 7. War Room Chat stores messages in AppStore
        chat_post = client.post(
            f"/api/chat/{thread_id}",
            json={"message": "What should I focus on first this week?"},
        )
        assert chat_post.status_code == 200
        chat_hist = client.get(f"/api/chat/{thread_id}").json()
        assert len(chat_hist["messages"]) == 2
