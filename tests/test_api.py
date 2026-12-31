"""End-to-end tests for FastAPI backend endpoints, HITL resume, revenue ledger, and war-room chat."""

from pathlib import Path

from fastapi.testclient import TestClient

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.server.app import create_app


def test_api_full_demo_workflow(tmp_path: Path) -> None:
    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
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


def test_api_mission_summaries_and_deep_agent_spawn(tmp_path: Path) -> None:
    ws = tmp_path / "sample_repo"
    (ws / "src").mkdir(parents=True)
    (ws / "README.md").write_text("# Sample Repo\n", encoding="utf-8")

    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        created = client.post(
            "/api/missions",
            json={
                "prompt": "Audit sample_repo with a 3-tier team.",
                "workspace_paths": [str(ws)],
                "preset": "deep_engineering_team",
                "max_rounds": 2,
            },
        )
        assert created.status_code == 200, created.text
        mission_id = created.json()["mission_id"]
        thread_id = created.json()["thread_id"]
        root_id = created.json()["root_agent"]["agent_id"]

        listed = client.get("/api/missions")
        assert listed.status_code == 200
        body = listed.json()
        assert any(m["mission_id"] == mission_id for m in body["missions"])
        summary = next(s for s in body["summaries"] if s["mission_id"] == mission_id)
        assert summary["thread_id"] == thread_id
        assert summary["status"] == "active"
        assert summary["preset"] == "deep_engineering_team"
        assert summary["workspace_count"] == 1
        assert summary["max_rounds"] == 2

        spawn = client.post(
            "/api/agents",
            json={
                "mission_id": mission_id,
                "parent_id": root_id,
                "name": "platform_lead",
                "role": "Platform Lead",
                "system_prompt": "Coordinate reliability checks.",
                "execution_mode": "deep_agent",
                "use_code_interpreter": True,
                "subagent_profiles": [
                    {
                        "name": "perf_analyst",
                        "description": "Profiles hot paths",
                        "system_prompt": "Find latency regressions.",
                        "mode": "isolated",
                        "model_tier": "fast",
                    }
                ],
                "risk_ceiling": "read_only",
            },
        )
        assert spawn.status_code == 200, spawn.text
        agent = spawn.json()["agent"]
        assert agent["execution_mode"] == "deep_agent"
        assert agent["use_code_interpreter"] is True
        assert [p["name"] for p in agent["subagent_profiles"]] == ["perf_analyst"]

        cli_spawn = client.post(
            "/api/agents",
            json={
                "mission_id": mission_id,
                "parent_id": root_id,
                "name": "codex_auditor",
                "role": "Codex Read-Only Auditor",
                "system_prompt": "Inspect sample_repo via local Codex CLI.",
                "execution_mode": "cli_agent",
                "risk_ceiling": "read_only",
            },
        )
        assert cli_spawn.status_code == 200, cli_spawn.text
        assert cli_spawn.json()["agent"]["execution_mode"] == "cli_agent"
        assert cli_spawn.json()["requires_hitl"] is False

        # /api/agents without mission_id must still build the nested org tree.
        all_agents = client.get("/api/agents")
        assert all_agents.status_code == 200
        all_body = all_agents.json()
        assert all_body["count"] >= 4
        assert len(all_body["tree"]) == 1
        assert all_body["tree"][0]["agent_id"] == root_id
        child_names = {c["name"] for c in all_body["tree"][0]["children"]}
        assert {"platform_lead", "codex_auditor"}.issubset(child_names)
