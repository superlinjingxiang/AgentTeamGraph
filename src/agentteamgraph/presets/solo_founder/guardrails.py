"""Hard architectural safety guardrails for the Solo Founder preset."""

from __future__ import annotations

import json

from agentteamgraph.core.schemas import WorkOrder

FORBIDDEN_LIVE_TRADING_PATTERNS: tuple[str, ...] = (
    "place_live_order",
    "submit_live_order",
    "execute_live_trade",
    "auto_trade_live",
    "broker_api_execute",
    "实盘自动下单",
    "自动实盘交易",
    "自动买入实盘",
    "自动卖出实盘",
    "live_broker_order",
)


class QuantSafetyViolation(ValueError):
    """Raised when a work order attempts to dispatch live automated trade execution."""


def enforce_quant_safety_guardrail(work_orders: list[WorkOrder]) -> list[WorkOrder]:
    """Hard architectural guardrail: reject any work order attempting live automated trading."""
    for wo in work_orders:
        haystack = " ".join(
            [
                wo.title,
                wo.objective,
                wo.rationale,
                json.dumps(wo.payload, ensure_ascii=False),
            ]
        ).lower()
        for token in FORBIDDEN_LIVE_TRADING_PATTERNS:
            if token in haystack:
                raise QuantSafetyViolation(
                    f"Blocked unsafe quant work order `{wo.id}`: matched forbidden live-execution token `{token}`. "
                    "AgentTeamGraph quant_research pack is strictly limited to research, backtest hygiene, and paper-trading review."
                )
    return work_orders


__all__ = [
    "FORBIDDEN_LIVE_TRADING_PATTERNS",
    "QuantSafetyViolation",
    "enforce_quant_safety_guardrail",
]
