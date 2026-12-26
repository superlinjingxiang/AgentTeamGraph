"""Tests for the VentureGraph MCP server tools (zero-API-key host-agent workflow)."""

import json
from pathlib import Path

import pytest

from venturegraph.core.config import RuntimeSettings
from venturegraph.mcp_server.server import create_mcp_server
from venturegraph.packs.quant_research.graph import QuantSafetyViolation


async def _call_tool_json(server, name: str, arguments: dict) -> dict:
    raw = await server.call_tool(name, arguments)
    # FastMCP call_tool returns a list of TextContent (or tuple[list[Content], dict])
    content_list = raw[0] if isinstance(raw, tuple) else raw
    text = content_list[0].text
    return json.loads(text)


@pytest.mark.asyncio
async def test_mcp_server_end_to_end_zero_api_key_workflow(tmp_path: Path) -> None:
    settings = RuntimeSettings(
        venture_mode="demo",
        venture_data_dir=str(tmp_path / ".local"),
    )
    server = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)
    # Copy examples portfolio into tmp_path so demo=True resolves cleanly against tmp_path
    examples_dir = tmp_path / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    repo_example = Path(__file__).resolve().parents[1] / "examples" / "solo_founder_portfolio.yaml"
    (examples_dir / "solo_founder_portfolio.yaml").write_text(
        repo_example.read_text(encoding="utf-8"), encoding="utf-8"
    )

    # 1. Scan portfolio via MCP
    scan_res = await _call_tool_json(server, "venturegraph_scan_portfolio", {"use_demo": True})
    assert scan_res["scanned_count"] == 5

    # 2. Run LangGraph CEO graph via MCP -> pauses at HITL interrupt
    plan_res = await _call_tool_json(
        server,
        "venturegraph_run_ceo_graph",
        {"dry_run": True},
    )
    assert plan_res["status"] == "interrupted"
    thread_id = plan_res["thread_id"]

    # 3. Resume HITL via MCP
    resumed = await _call_tool_json(
        server,
        "venturegraph_resume_approval",
        {"thread_id": thread_id, "action": "approve_all"},
    )
    assert resumed["status"] == "completed"
    assert len(resumed["dispatch_results"]) >= 3

    # 4. Host-agent (Antigravity) saves its own deep LLM executive plan directly via MCP
    saved = await _call_tool_json(
        server,
        "venturegraph_save_executive_plan",
        {
            "strategic_verdict": "Focus 60% of hours on commercial template outreach.",
            "weekly_time_allocation_json": json.dumps({"content_matrix": 12, "quant_lab": 5}),
            "work_orders_json": json.dumps(
                [
                    {
                        "track_id": "content_matrix",
                        "repo_name": "demo-creator-studio",
                        "title": "Close first 2 template pilot orders",
                        "objective": "Ship 3 demo videos and send 15 outreach quotes.",
                    }
                ]
            ),
            "markdown_brief": "# Host-Agent CEO Brief\n\nClose first 2 paid pilots.",
        },
    )
    assert saved["status"] == "saved"
    assert Path(saved["brief_path"]).exists()

    # 5. Dispatch single ExecPlan work order via MCP
    disp = await _call_tool_json(
        server,
        "venturegraph_dispatch_work_order",
        {
            "track_id": "content_matrix",
            "repo_name": "demo-creator-studio",
            "title": "Outreach kit sprint",
            "objective": "Create 1-page commercial offer sheet.",
            "adapter_type": "execplan_export",
            "dry_run": False,
        },
    )
    assert disp["dispatch_result"]["status"] == "executed"
    assert Path(disp["dispatch_result"]["artifact_path"]).exists()

    # 6. Revenue logging + overview verification
    rev = await _call_tool_json(
        server,
        "venturegraph_log_revenue",
        {
            "track_id": "content_matrix",
            "amount": 5500,
            "period_month": "2026-12",
            "note": "Pilot template deal",
        },
    )
    assert rev["month_totals_by_track"]["content_matrix"] == 5500

    ov = await _call_tool_json(server, "venturegraph_overview", {})
    assert ov["north_star"]["current_monthly_revenue"] >= 5500


@pytest.mark.asyncio
async def test_mcp_server_enforces_quant_safety_guardrail(tmp_path: Path) -> None:
    settings = RuntimeSettings(
        venture_mode="demo",
        venture_data_dir=str(tmp_path / ".local"),
    )
    examples_dir = tmp_path / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    repo_example = Path(__file__).resolve().parents[1] / "examples" / "solo_founder_portfolio.yaml"
    (examples_dir / "solo_founder_portfolio.yaml").write_text(
        repo_example.read_text(encoding="utf-8"), encoding="utf-8"
    )
    server = create_mcp_server(root_dir=tmp_path, demo=True, settings=settings)

    with pytest.raises((QuantSafetyViolation, Exception)) as exc_info:
        await _call_tool_json(
            server,
            "venturegraph_dispatch_work_order",
            {
                "track_id": "quant_lab",
                "repo_name": "demo-quant-workbench",
                "title": "Run place_live_order automatically",
                "objective": "Auto execute real brokerage orders",
                "adapter_type": "execplan_export",
                "dry_run": True,
                "created_by_pack": "quant_research",
            },
        )
    assert "forbidden live-execution" in str(exc_info.value).lower() or isinstance(
        exc_info.value, QuantSafetyViolation
    )
