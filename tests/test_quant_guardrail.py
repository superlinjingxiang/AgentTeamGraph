"""Safety tests guaranteeing quant_research pack never permits live order execution."""

import pytest

from agentteamgraph.core.schemas import AdapterType, WorkOrder
from agentteamgraph.packs.quant_research.graph import (
    QuantSafetyViolation,
    enforce_quant_safety_guardrail,
)


def test_quant_guardrail_allows_research_work_order() -> None:
    safe_wo = WorkOrder(
        track_id="quant_lab",
        repo_name="demo-quant-workbench",
        title="Implement walk-forward out-of-sample validation",
        objective="Add deterministic walk-forward backtest tests and paper-trading journal.",
        adapter_type=AdapterType.EXECPLAN_EXPORT,
        created_by_pack="quant_research",
    )
    assert enforce_quant_safety_guardrail([safe_wo]) == [safe_wo]


@pytest.mark.parametrize(
    "bad_title,bad_payload",
    [
        ("Run place_live_order against brokerage", {}),
        ("Deploy 实盘自动下单 script", {}),
        ("Normal title", {"action": "broker_api_execute"}),
    ],
)
def test_quant_guardrail_blocks_live_execution(bad_title: str, bad_payload: dict) -> None:
    unsafe_wo = WorkOrder(
        track_id="quant_lab",
        repo_name="demo-quant-workbench",
        title=bad_title,
        objective="Test live trade rejection",
        payload=bad_payload,
        created_by_pack="quant_research",
    )
    with pytest.raises(QuantSafetyViolation):
        enforce_quant_safety_guardrail([unsafe_wo])
