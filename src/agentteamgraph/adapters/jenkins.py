"""Jenkins CI/CD enterprise adapter inheriting BaseCiAdapter with strict job allowlisting & CSRF Crumb."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.http_base import (
    BaseCiAdapter,
    BasicAuthStrategy,
    JenkinsCrumbAuthStrategy,
)
from agentteamgraph.config.integrations import JenkinsIntegrationProfile
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    RiskLevel,
    WorkOrder,
    WorkOrderStatus,
)

_SAFE_JOB_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_UNSAFE_PARAM_RE = re.compile(r"[\r\n\x00]")


def _format_jenkins_job_path(job_name: str) -> str:
    """Convert `folder/sub-job` into `/job/folder/job/sub-job`."""
    segments = [seg for seg in job_name.strip("/").split("/") if seg]
    return "".join(f"/job/{quote(seg, safe='')}" for seg in segments)


class JenkinsAdapter(BaseCiAdapter[JenkinsIntegrationProfile]):
    """Jenkins CI/CD adapter supporting allowlisted parameterized builds and status queries."""

    adapter_type = AdapterType.JENKINS
    profile_kind = "jenkins"
    profile_cls = JenkinsIntegrationProfile
    supported_actions = ("trigger_build", "get_build_status")

    @staticmethod
    def _resolve_job(work_order: WorkOrder) -> str:
        return str(work_order.payload.get("job_name") or "").strip()

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        profile, errors = self._validate_profile_exists(work_order, ctx)
        if profile is None or errors:
            return errors

        action = str(work_order.payload.get("action") or "trigger_build").strip()
        if action not in self.supported_actions:
            errors.append(
                f"Unsupported Jenkins action `{action}` (supported: {', '.join(self.supported_actions)})."
            )

        job_name = self._resolve_job(work_order)
        if not job_name:
            errors.append("Missing required `job_name` in Jenkins payload.")
            return errors

        segments = [seg for seg in job_name.strip("/").split("/") if seg]
        if not segments or any(
            seg in {".", ".."} or not _SAFE_JOB_SEGMENT_RE.match(seg) for seg in segments
        ):
            errors.append(f"Invalid Jenkins job_name `{job_name}`.")

        # Fail-closed: triggering builds ALWAYS requires an explicit job allowlist
        errors.extend(
            self._check_allowlist(
                job_name,
                profile.allowed_jobs,
                label="Jenkins job",
                require_non_empty=(action == "trigger_build"),
            )
        )

        if action == "trigger_build":
            if work_order.risk_level != RiskLevel.WRITE_HIGH:
                errors.append(
                    "Jenkins `trigger_build` requires `risk_level=write_high` (defense-in-depth)."
                )
            params = dict(work_order.payload.get("parameters") or {})
            for key, value in params.items():
                if not _SAFE_JOB_SEGMENT_RE.match(str(key)):
                    errors.append(f"Unsafe Jenkins parameter name `{key}`.")
                if _UNSAFE_PARAM_RE.search(str(value)):
                    errors.append(f"Control characters forbidden in Jenkins parameter `{key}`.")

        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        action = str(work_order.payload.get("action") or "trigger_build").strip()
        job_name = self._resolve_job(work_order)
        base = profile.base_url.rstrip("/") if profile else "<unconfigured>"
        params = dict(work_order.payload.get("parameters") or {})
        param_keys = ", ".join(sorted(params.keys())) if params else "none"
        return (
            f"[Jenkins:{action}] `{base}` -> job `{job_name}` "
            f"(params={param_keys}) | Title: {work_order.title}"
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        action = str(work_order.payload.get("action") or "trigger_build").strip()
        job_name = self._resolve_job(work_order)
        job_url = f"{profile.base_url.rstrip('/')}{_format_jenkins_job_path(job_name)}"
        basic_auth = BasicAuthStrategy(
            profile.user_ref, profile.token_ref, ctx.secrets, required=True
        )
        auth = JenkinsCrumbAuthStrategy(
            profile.base_url,
            basic_auth,
            use_crumb=(profile.use_crumb and action == "trigger_build"),
        )

        async with self._create_http_client(profile, ctx) as client:
            if action == "trigger_build":
                params: dict[str, Any] = dict(work_order.payload.get("parameters") or {})
                endpoint = f"{job_url}/buildWithParameters" if params else f"{job_url}/build"
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    endpoint,
                    ctx=ctx,
                    auth=auth,
                    data={str(k): str(v) for k, v in params.items()} if params else None,
                )
                if resp.status_code not in (200, 201, 202):
                    return DispatchResult(
                        work_order_id=work_order.id,
                        adapter_type=self.adapter_type,
                        status=WorkOrderStatus.FAILED,
                        dry_run=False,
                        summary=f"Jenkins trigger_build `{job_name}` failed with HTTP {resp.status_code}.",
                        output_excerpt=resp.text[:400],
                    )
                queue_url = resp.headers.get("Location") or resp.headers.get("location")
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.EXECUTED,
                    dry_run=False,
                    summary=f"Triggered Jenkins build for `{job_name}` (HTTP {resp.status_code}).",
                    external_url=queue_url or job_url,
                    output_excerpt=json.dumps(
                        {"job": job_name, "queue_url": queue_url, "status_code": resp.status_code},
                        ensure_ascii=False,
                    ),
                )

            # get_build_status
            build_ref = str(work_order.payload.get("build_number") or "lastBuild").strip()
            if build_ref != "lastBuild" and not build_ref.isdigit():
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    dry_run=False,
                    summary=f"Invalid Jenkins build_number `{build_ref}`.",
                )
            resp = await self._request_with_retry(
                client,
                "GET",
                f"{job_url}/{build_ref}/api/json",
                ctx=ctx,
                auth=basic_auth,
            )
            if resp.status_code != 200:
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    dry_run=False,
                    summary=f"Jenkins status query for `{job_name}` failed with HTTP {resp.status_code}.",
                    output_excerpt=resp.text[:400],
                )
            data = resp.json()
            summary_obj = {
                "job": job_name,
                "number": data.get("number"),
                "building": data.get("building"),
                "result": data.get("result"),
                "duration_ms": data.get("duration"),
                "url": data.get("url"),
            }
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=False,
                summary=(
                    f"Jenkins `{job_name}` #{summary_obj['number']}: "
                    f"result={summary_obj['result']} (building={summary_obj['building']})."
                ),
                external_url=str(data.get("url") or job_url),
                output_excerpt=json.dumps(summary_obj, ensure_ascii=False),
            )


__all__ = ["JenkinsAdapter"]
