"""Integration tests for LangGraph CEO StateGraph, parallel Send() packs, and native interrupt() HITL."""

from pathlib import Path

import pytest

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import ApprovalAction, ApprovalDecision, WorkOrderStatus
from agentteamgraph.graph.runtime import AgentTeamRuntime


@pytest.mark.asyncio
async def test_ceo_graph_interrupt_and_resume_lifecycle(tmp_path: Path) -> None:
    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
    )
    runtime = AgentTeamRuntime(settings=settings, demo=True, root_dir=tmp_path)

    # Phase 1: Run graph -> must fan out across 3 packs and pause cleanly at HITL interrupt()
    start_res = await runtime.start_plan_run(dry_run=False)
    assert start_res["status"] == "interrupted"
    thread_id = start_res["thread_id"]
    pending = start_res["pending_approval"]
    assert len(start_res["diagnoses"]) == 3
    assert len(pending["work_orders"]) >= 3
    assert any("track_pack[content_media]" in step for step in start_res["node_trace"])
    assert any("track_pack[quant_research]" in step for step in start_res["node_trace"])
    assert any("track_pack[opportunity_discovery]" in step for step in start_res["node_trace"])

    # Verify checkpointer state is inspectable before resuming
    inspected = await runtime.get_pending_approval(thread_id)
    assert inspected is not None
    assert inspected.thread_id == thread_id

    # Phase 2: Approve first order, reject the rest, and resume via Command(resume=...)
    decisions = [
        ApprovalDecision(
            work_order_id=wo["id"],
            action=ApprovalAction.APPROVE if idx == 0 else ApprovalAction.REJECT,
            reviewer_note="Selective approval test",
        )
        for idx, wo in enumerate(pending["work_orders"])
    ]
    resumed = await runtime.resume_plan_run(thread_id=thread_id, decisions=decisions)
    assert resumed["status"] == "completed"
    assert resumed["plan"] is not None
    assert "# AgentTeamGraph Executive Brief" in resumed["plan"]["markdown_brief"]

    # Exactly 1 order dispatched, others rejected
    assert len(resumed["dispatch_results"]) == 1
    assert resumed["dispatch_results"][0]["status"] == WorkOrderStatus.EXECUTED.value
    artifact = resumed["dispatch_results"][0]["artifact_path"]
    assert artifact is not None and Path(artifact).exists()

    # Checkpointer has no more pending interrupt for this thread
    assert await runtime.get_pending_approval(thread_id) is None

    # AppStore persisted the final plan separately from checkpoints.db
    stored_plan = await runtime.app_store.get_latest_plan()
    assert stored_plan is not None
    assert stored_plan.thread_id == thread_id
