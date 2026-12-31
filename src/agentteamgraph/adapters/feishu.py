"""Feishu / Lark enterprise notification and HITL interactive approval card adapter."""

from __future__ import annotations

import json
from typing import Any

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.http_base import (
    BaseNotificationAdapter,
    FeishuTenantTokenAuthStrategy,
    FeishuWebhookSignAuthStrategy,
)
from agentteamgraph.config.integrations import FeishuIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    WorkOrder,
    WorkOrderStatus,
)


def build_feishu_approval_card(
    work_order: WorkOrder,
    *,
    thread_id: str,
    preview_text: str = "",
    profile_id: str = "",
) -> dict[str, Any]:
    """Build a structured Feishu Interactive Card supporting one-click HITL approve/reject callbacks."""
    summary_md = (
        f"**Work Order**: `{work_order.id}`\n"
        f"**Title**: {work_order.title}\n"
        f"**Repo / Scope**: `{work_order.repo_name}`\n"
        f"**Risk Level**: `{work_order.risk_level.value}`\n"
        f"**Objective**: {work_order.objective}"
    )
    if preview_text:
        summary_md += f"\n\n**Side-Effect Preview**:\n```\n{preview_text[:500]}\n```"

    approve_val = {
        "thread_id": thread_id,
        "work_order_id": work_order.id,
        "action": "approve",
        "profile_id": profile_id,
    }
    reject_val = {
        "thread_id": thread_id,
        "work_order_id": work_order.id,
        "action": "reject",
        "profile_id": profile_id,
    }

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"[AgentTeamGraph HITL] {work_order.title[:80]}",
            },
            "template": "orange" if work_order.risk_level.value == "write_high" else "blue",
        },
        "elements": [
            {"tag": "markdown", "content": summary_md},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "Approve & Execute"},
                        "type": "primary",
                        "value": approve_val,
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "Reject"},
                        "type": "danger",
                        "value": reject_val,
                    },
                ],
            },
        ],
    }


def build_feishu_summary_card(work_order: WorkOrder, message: str) -> dict[str, Any]:
    """Build a read-only Feishu executive notification card."""
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"[AgentTeamGraph] {work_order.title[:80]}",
            },
            "template": "wathet",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": message or f"**Objective**: {work_order.objective}",
            }
        ],
    }


class FeishuAdapter(BaseNotificationAdapter[FeishuIntegrationProfile]):
    """Feishu / Lark adapter supporting custom bot webhooks and OpenAPI interactive cards."""

    adapter_type = AdapterType.FEISHU
    profile_kind = "feishu"
    profile_cls = FeishuIntegrationProfile
    supported_actions = ("send_message", "send_approval_card")

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        profile, errors = self._validate_profile_exists(work_order, ctx)
        if profile is None or errors:
            return errors

        action = str(work_order.payload.get("action") or "send_message").strip()
        if action not in self.supported_actions:
            errors.append(
                f"Unsupported Feishu action `{action}` (supported: {', '.join(self.supported_actions)})."
            )

        if profile.mode == "webhook":
            if not profile.webhook_url_ref:
                errors.append(f"Feishu webhook profile `{profile.id}` requires `webhook_url_ref`.")
        else:
            if not profile.app_id_ref or not profile.app_secret_ref:
                errors.append(
                    f"Feishu app profile `{profile.id}` requires `app_id_ref` and `app_secret_ref`."
                )
            receive_id = str(
                work_order.payload.get("receive_id") or profile.default_receive_id or ""
            ).strip()
            if not receive_id:
                errors.append(
                    f"Feishu app mode requires `receive_id` in payload or `default_receive_id` on `{profile.id}`."
                )
            elif profile.allowed_receive_ids and receive_id not in profile.allowed_receive_ids:
                errors.append(
                    f"Feishu receive_id `{receive_id}` is not in allowed_receive_ids for `{profile.id}`."
                )

        if (
            action == "send_approval_card"
            and not str(work_order.payload.get("thread_id") or "").strip()
        ):
            errors.append("Feishu `send_approval_card` requires `thread_id` in payload.")
        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        action = str(work_order.payload.get("action") or "send_message").strip()
        if profile is None:
            return f"[Feishu:{action}] Unconfigured profile for `{work_order.title}`."
        target = (
            "custom webhook"
            if profile.mode == "webhook"
            else f"{work_order.payload.get('receive_id_type', profile.default_receive_id_type)}:"
            f"{work_order.payload.get('receive_id') or profile.default_receive_id}"
        )
        return (
            f"[Feishu:{profile.mode}/{action}] Profile `{profile.id}` -> {target} | "
            f"Title: {work_order.title}"
        )

    def _build_card_or_body(
        self,
        work_order: WorkOrder,
        profile: FeishuIntegrationProfile,
    ) -> tuple[str, dict[str, Any]]:
        action = str(work_order.payload.get("action") or "send_message").strip()
        if action == "send_approval_card":
            card = build_feishu_approval_card(
                work_order,
                thread_id=str(work_order.payload["thread_id"]),
                preview_text=str(work_order.payload.get("preview_text") or ""),
                profile_id=profile.id,
            )
            return "interactive", card

        custom_card = work_order.payload.get("card")
        if isinstance(custom_card, dict):
            return "interactive", custom_card

        message = str(work_order.payload.get("message") or work_order.objective)
        if work_order.payload.get("msg_type") == "text":
            return "text", {"text": message}
        return "interactive", build_feishu_summary_card(work_order, message)

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        msg_type, content_obj = self._build_card_or_body(work_order, profile)
        audit_path = self._write_audit_artifact(
            ctx.artifacts_dir,
            "feishu",
            f"{work_order.id}.json",
            json.dumps(
                {
                    "profile_id": profile.id,
                    "mode": profile.mode,
                    "msg_type": msg_type,
                    "body": content_obj,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"[Dry-Run] {self._build_preview(work_order, ctx)}",
            artifact_path=str(audit_path),
            output_excerpt=json.dumps(content_obj, ensure_ascii=False)[:400],
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        msg_type, content_obj = self._build_card_or_body(work_order, profile)
        audit_path = self._write_audit_artifact(
            ctx.artifacts_dir,
            "feishu",
            f"{work_order.id}.json",
            json.dumps(
                {
                    "profile_id": profile.id,
                    "mode": profile.mode,
                    "msg_type": msg_type,
                    "body": content_obj,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )

        async with self._create_http_client(profile, ctx) as client:
            if profile.mode == "webhook":
                webhook_url = ctx.secrets.resolve_ref(profile.webhook_url_ref, required=True)
                assert webhook_url is not None
                body: dict[str, Any] = (
                    {"msg_type": "interactive", "card": content_obj}
                    if msg_type == "interactive"
                    else {"msg_type": "text", "content": content_obj}
                )
                auth = FeishuWebhookSignAuthStrategy(profile.webhook_secret_ref, ctx.secrets)
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    webhook_url,
                    ctx=ctx,
                    auth=auth,
                    json_body=body,
                )
            else:
                receive_id_type = str(
                    work_order.payload.get("receive_id_type") or profile.default_receive_id_type
                )
                receive_id = str(
                    work_order.payload.get("receive_id") or profile.default_receive_id or ""
                )
                url = f"{profile.base_url.rstrip('/')}/open-apis/im/v1/messages"
                auth_app = FeishuTenantTokenAuthStrategy(
                    profile.base_url,
                    profile.app_id_ref,
                    profile.app_secret_ref,
                    ctx.secrets,
                )
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    url,
                    ctx=ctx,
                    auth=auth_app,
                    params={"receive_id_type": receive_id_type},
                    json_body={
                        "receive_id": receive_id,
                        "msg_type": msg_type,
                        "content": json.dumps(content_obj, ensure_ascii=False),
                    },
                )

        if resp.status_code != 200:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"Feishu request failed with HTTP {resp.status_code}.",
                artifact_path=str(audit_path),
                output_excerpt=resp.text[:400],
            )

        data = resp.json()
        code = data.get("code", data.get("StatusCode", 0))
        if code != 0:
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"Feishu API rejected message (code={code}): {data.get('msg', '')}",
                artifact_path=str(audit_path),
                output_excerpt=json.dumps(data, ensure_ascii=False)[:400],
            )

        msg_id = (data.get("data") or {}).get("message_id", "")
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=False,
            summary=(
                f"Dispatched Feishu {msg_type} message via `{profile.id}`"
                + (f" (message_id={msg_id})." if msg_id else ".")
            ),
            artifact_path=str(audit_path),
            output_excerpt=json.dumps(data, ensure_ascii=False)[:400],
        )


__all__ = [
    "FeishuAdapter",
    "build_feishu_approval_card",
    "build_feishu_summary_card",
]
