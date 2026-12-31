"""Pluggable inbound HITL approval gateway (Feishu interactive cards, extensible to Slack/DingTalk)."""

from __future__ import annotations

import hmac
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from agentteamgraph.config.integrations import (
    BaseIntegrationProfile,
    FeishuIntegrationProfile,
    IntegrationRegistry,
)
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.core.schemas import ApprovalAction, ApprovalDecision


class InboundApprovalError(ValueError):
    """Raised when an inbound approval webhook fails verification or schema validation."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class InboundApprovalEvent(BaseModel):
    """Standardized channel-agnostic HITL approval event produced by channel parsers."""

    event_id: str
    channel: str
    thread_id: str = ""
    actor_id: str = ""
    mode: str | None = None
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    spawn_decisions: list[ApprovalDecision] = Field(default_factory=list)
    challenge: str | None = None


class BaseInboundApprovalChannel(ABC):
    """Strategy base class verifying & translating webhook callbacks into InboundApprovalEvents."""

    channel_name: str
    profile_kind: str

    @abstractmethod
    def verify_and_parse(
        self,
        payload: dict[str, Any],
        headers: Mapping[str, str],
        *,
        profile: BaseIntegrationProfile,
        secrets: SecretResolver,
    ) -> InboundApprovalEvent:
        """Verify authenticity and parse the channel payload into a standard InboundApprovalEvent."""


class FeishuCardApprovalChannel(BaseInboundApprovalChannel):
    """Feishu Interactive Card callback verifier & parser for HITL approval resume."""

    channel_name = "feishu"
    profile_kind = "feishu"

    def verify_and_parse(
        self,
        payload: dict[str, Any],
        headers: Mapping[str, str],
        *,
        profile: BaseIntegrationProfile,
        secrets: SecretResolver,
    ) -> InboundApprovalEvent:
        if not isinstance(profile, FeishuIntegrationProfile):
            raise InboundApprovalError("Expected FeishuIntegrationProfile.", status_code=500)

        # Verify token when configured (required for secure production webhooks)
        expected_token = secrets.resolve_ref(profile.verification_token_ref, required=False)
        provided_token = str(
            payload.get("token") or (payload.get("header") or {}).get("token") or ""
        ).strip()
        if expected_token and (
            not provided_token or not hmac.compare_digest(provided_token, expected_token)
        ):
            raise InboundApprovalError(
                "Invalid Feishu callback verification token.", status_code=401
            )

        # Handle Feishu URL challenge handshake
        if payload.get("type") == "url_verification" and payload.get("challenge"):
            return InboundApprovalEvent(
                event_id="feishu_challenge",
                channel=self.channel_name,
                challenge=str(payload["challenge"]),
            )

        # Support both Feishu v1 card callback (`action.value`) and v2 event envelope (`event.action.value`)
        raw_event = payload.get("event")
        event_body: dict[str, Any] = raw_event if isinstance(raw_event, dict) else payload
        action_obj = event_body.get("action")
        if not isinstance(action_obj, dict):
            raise InboundApprovalError(
                "Missing `action` object in Feishu card callback.", status_code=400
            )

        raw_value = action_obj.get("value")
        if isinstance(raw_value, str):
            try:
                value = json.loads(raw_value)
            except json.JSONDecodeError as exc:
                raise InboundApprovalError(
                    "Invalid JSON in Feishu action.value.", status_code=400
                ) from exc
        elif isinstance(raw_value, dict):
            value = raw_value
        else:
            raise InboundApprovalError(
                "Missing `action.value` in Feishu card callback.", status_code=400
            )

        thread_id = str(value.get("thread_id") or "").strip()
        if not thread_id:
            raise InboundApprovalError(
                "Missing `thread_id` in Feishu card action value.", status_code=400
            )

        operator = event_body.get("operator")
        actor_id = str(
            (operator.get("open_id") if isinstance(operator, dict) else None)
            or event_body.get("open_id")
            or event_body.get("user_id")
            or "feishu_user"
        ).strip()

        raw_header = payload.get("header")
        header_event_id = raw_header.get("event_id") if isinstance(raw_header, dict) else None
        event_id = str(
            header_event_id
            or event_body.get("open_message_id")
            or f"feishu:{thread_id}:{value.get('work_order_id', value.get('mode', 'all'))}:{value.get('action', '')}"
        ).strip()

        mode = str(value.get("mode") or "").strip() or None
        decisions: list[ApprovalDecision] = []
        if mode is None:
            wo_id = str(value.get("work_order_id") or "").strip()
            act_raw = str(value.get("action") or "").strip().lower()
            if not wo_id or act_raw not in {"approve", "reject", "edit"}:
                raise InboundApprovalError(
                    "Feishu card action requires either `mode` or (`work_order_id` + `action`).",
                    status_code=400,
                )
            decisions.append(
                ApprovalDecision(
                    work_order_id=wo_id,
                    action=ApprovalAction(act_raw),
                    reviewer_note=str(value.get("reviewer_note") or f"Feishu card by {actor_id}"),
                )
            )

        return InboundApprovalEvent(
            event_id=event_id,
            channel=self.channel_name,
            thread_id=thread_id,
            actor_id=actor_id,
            mode=mode,
            decisions=decisions,
        )


class InboundApprovalGateway:
    """Routes verified inbound approval webhooks to `AgentTeamRuntime` with idempotency protection."""

    def __init__(
        self,
        *,
        integrations: IntegrationRegistry,
        secrets: SecretResolver | None = None,
        channels: dict[str, BaseInboundApprovalChannel] | None = None,
    ) -> None:
        self.integrations = integrations
        self.secrets = secrets or SecretResolver()
        self._channels: dict[str, BaseInboundApprovalChannel] = channels or {
            "feishu": FeishuCardApprovalChannel(),
        }

    def register_channel(self, channel: BaseInboundApprovalChannel) -> None:
        self._channels[channel.channel_name] = channel

    def _resolve_profile(
        self,
        channel: BaseInboundApprovalChannel,
        profile_id: str | None,
    ) -> BaseIntegrationProfile:
        if profile_id:
            found = self.integrations.get(profile_id, expected_kind=channel.profile_kind)
            if found is not None:
                return found
            raise InboundApprovalError(
                f"Integration profile `{profile_id}` (kind=`{channel.profile_kind}`) not found.",
                status_code=404,
            )
        profiles = [
            p for p in self.integrations.list_profiles(kind=channel.profile_kind) if p.enabled
        ]
        if not profiles:
            raise InboundApprovalError(
                f"No enabled `{channel.profile_kind}` integration profile configured for inbound approval.",
                status_code=404,
            )
        return profiles[0]

    async def handle_webhook(
        self,
        *,
        channel_name: str,
        payload: dict[str, Any],
        headers: Mapping[str, str],
        runtime: Any,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        channel = self._channels.get(channel_name)
        if channel is None:
            raise InboundApprovalError(
                f"Unsupported inbound approval channel `{channel_name}`.",
                status_code=404,
            )

        profile = self._resolve_profile(channel, profile_id)
        event = channel.verify_and_parse(
            payload,
            headers,
            profile=profile,
            secrets=self.secrets,
        )

        if event.challenge is not None:
            return {"challenge": event.challenge}

        await runtime.initialize()
        is_new = await runtime.app_store.mark_inbound_event_if_new(
            event_id=event.event_id,
            channel=event.channel,
            thread_id=event.thread_id,
            actor_id=event.actor_id,
        )
        if not is_new:
            return {
                "status": "duplicate_ignored",
                "event_id": event.event_id,
                "thread_id": event.thread_id,
            }

        decisions_arg: Any = (
            event.mode if event.mode in ("approve_all", "reject_all") else event.decisions
        )
        pending_plan = await runtime.get_pending_approval(event.thread_id)
        if pending_plan is not None:
            result = await runtime.resume_plan_run(
                thread_id=event.thread_id,
                decisions=decisions_arg,
                actor_id=event.actor_id,
                approval_channel=event.channel,
            )
            return {
                "status": "resumed",
                "channel": event.channel,
                "event_id": event.event_id,
                "actor_id": event.actor_id,
                "result": result,
            }

        pending_mission = await runtime.get_pending_mission_approval(event.thread_id)
        if pending_mission is None:
            raise InboundApprovalError(
                f"No paused HITL thread `{event.thread_id}` found to resume.",
                status_code=404,
            )
        result = await runtime.resume_mission_run(
            thread_id=event.thread_id,
            decisions=decisions_arg,
            actor_id=event.actor_id,
            approval_channel=event.channel,
        )
        return {
            "status": "resumed",
            "channel": event.channel,
            "event_id": event.event_id,
            "actor_id": event.actor_id,
            "result": result,
        }


__all__ = [
    "BaseInboundApprovalChannel",
    "FeishuCardApprovalChannel",
    "InboundApprovalError",
    "InboundApprovalEvent",
    "InboundApprovalGateway",
]
