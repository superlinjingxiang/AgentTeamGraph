"""Internal / self-hosted GitLab REST v4 SCM adapter inheriting BaseScmAdapter."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.execplan_export import render_execplan_markdown
from agentteamgraph.adapters.http_base import BaseScmAdapter, HeaderTokenAuthStrategy
from agentteamgraph.config.integrations import GitLabIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    RiskLevel,
    WorkOrder,
    WorkOrderStatus,
)


class GitLabAdapter(BaseScmAdapter[GitLabIntegrationProfile]):
    """Self-hosted GitLab v4 adapter supporting Issues, MR review notes, and CI pipelines."""

    adapter_type = AdapterType.GITLAB
    profile_kind = "gitlab"
    profile_cls = GitLabIntegrationProfile
    supported_actions = (
        "create_issue",
        "comment_mr",
        "trigger_pipeline",
        "get_pipeline_status",
    )

    @staticmethod
    def _resolve_project(work_order: WorkOrder) -> str:
        return str(work_order.payload.get("project") or work_order.repo_name or "").strip()

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        profile, errors = self._validate_profile_exists(work_order, ctx)
        if profile is None or errors:
            return errors

        action = str(work_order.payload.get("action") or "create_issue").strip()
        if action not in self.supported_actions:
            errors.append(
                f"Unsupported GitLab action `{action}` (supported: {', '.join(self.supported_actions)})."
            )

        project = self._resolve_project(work_order)
        errors.extend(
            self._check_allowlist(
                project,
                profile.allowed_projects,
                label="GitLab project",
                require_non_empty=False,
            )
        )

        if action == "comment_mr" and not work_order.payload.get("mr_iid"):
            errors.append("GitLab `comment_mr` requires `mr_iid` in payload.")
        if action == "trigger_pipeline":
            if not str(work_order.payload.get("ref") or "").strip():
                errors.append(
                    "GitLab `trigger_pipeline` requires target branch/tag `ref` in payload."
                )
            if work_order.risk_level != RiskLevel.WRITE_HIGH:
                errors.append(
                    "GitLab `trigger_pipeline` requires `risk_level=write_high` (defense-in-depth)."
                )
        if action == "get_pipeline_status" and not work_order.payload.get("pipeline_id"):
            errors.append("GitLab `get_pipeline_status` requires `pipeline_id` in payload.")
        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        action = str(work_order.payload.get("action") or "create_issue").strip()
        project = self._resolve_project(work_order)
        base = profile.base_url.rstrip("/") if profile else "<unconfigured>"
        extra = ""
        if action == "comment_mr":
            extra = f" (MR !{work_order.payload.get('mr_iid')})"
        elif action == "trigger_pipeline":
            extra = f" (ref={work_order.payload.get('ref')})"
        elif action == "get_pipeline_status":
            extra = f" (pipeline #{work_order.payload.get('pipeline_id')})"
        return (
            f"[GitLab:{action}] `{base}` -> project `{project}`{extra} | Title: {work_order.title}"
        )

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        action = str(work_order.payload.get("action") or "create_issue").strip()
        body_md = str(work_order.payload.get("body") or render_execplan_markdown(work_order, ctx))
        audit_path = self._write_audit_artifact(
            ctx.artifacts_dir,
            "gitlab",
            f"{work_order.id}_{action}.md",
            body_md,
        )
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"[Dry-Run] {self._build_preview(work_order, ctx)}",
            artifact_path=str(audit_path),
            output_excerpt=body_md[:400],
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        action = str(work_order.payload.get("action") or "create_issue").strip()
        project = self._resolve_project(work_order)
        encoded_project = quote(project, safe="")
        api_base = f"{profile.base_url.rstrip('/')}/api/v4/projects/{encoded_project}"
        auth = HeaderTokenAuthStrategy(
            "PRIVATE-TOKEN", profile.token_ref, ctx.secrets, required=True
        )

        body_md = str(work_order.payload.get("body") or render_execplan_markdown(work_order, ctx))
        audit_path = self._write_audit_artifact(
            ctx.artifacts_dir,
            "gitlab",
            f"{work_order.id}_{action}.md",
            body_md,
        )

        async with self._create_http_client(profile, ctx) as client:
            if action == "create_issue":
                labels = work_order.payload.get("labels", profile.default_labels)
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    f"{api_base}/issues",
                    ctx=ctx,
                    auth=auth,
                    json_body={
                        "title": f"[AgentTeamGraph] {work_order.title}",
                        "description": body_md,
                        "labels": ",".join(str(x) for x in labels),
                    },
                )
            elif action == "comment_mr":
                mr_iid = int(work_order.payload["mr_iid"])
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    f"{api_base}/merge_requests/{mr_iid}/notes",
                    ctx=ctx,
                    auth=auth,
                    json_body={"body": body_md},
                )
            elif action == "trigger_pipeline":
                ref = str(work_order.payload["ref"]).strip()
                raw_vars: dict[str, Any] = dict(work_order.payload.get("variables") or {})
                variables = [{"key": str(k), "value": str(v)} for k, v in raw_vars.items()]
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    f"{api_base}/pipeline",
                    ctx=ctx,
                    auth=auth,
                    json_body={"ref": ref, "variables": variables},
                )
            else:  # get_pipeline_status
                pid = int(work_order.payload["pipeline_id"])
                resp = await self._request_with_retry(
                    client,
                    "GET",
                    f"{api_base}/pipelines/{pid}",
                    ctx=ctx,
                    auth=auth,
                )

        if resp.status_code not in (200, 201):
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"GitLab `{action}` on `{project}` failed with HTTP {resp.status_code}.",
                artifact_path=str(audit_path),
                output_excerpt=resp.text[:400],
            )

        data = resp.json()
        web_url = str(data.get("web_url") or "")
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=False,
            summary=f"GitLab `{action}` succeeded on `{project}` (id={data.get('iid', data.get('id', ''))}).",
            artifact_path=str(audit_path),
            external_url=web_url or None,
            output_excerpt=json.dumps(data, ensure_ascii=False)[:500],
        )


__all__ = ["GitLabAdapter"]
