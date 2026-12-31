"""GitHub SCM adapter inheriting BaseScmAdapter (backward-compatible with GitHubIssueAdapter)."""

from __future__ import annotations

import asyncio
import json
import shutil

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.execplan_export import render_execplan_markdown
from agentteamgraph.adapters.http_base import BaseScmAdapter, BearerTokenAuthStrategy
from agentteamgraph.config.integrations import GitHubIntegrationProfile
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    WorkOrder,
    WorkOrderStatus,
)


class GitHubAdapter(BaseScmAdapter[GitHubIntegrationProfile]):
    """GitHub Issue & SCM dispatcher built on BaseScmAdapter with local audit trail."""

    adapter_type = AdapterType.GITHUB_ISSUE
    profile_kind = "github"
    profile_cls = GitHubIntegrationProfile
    supported_actions = ("create_issue",)

    def __init__(self, settings: RuntimeSettings | None = None) -> None:
        self.settings = settings or RuntimeSettings()

    def _resolve_profile(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> GitHubIntegrationProfile | None:
        profile = super()._resolve_profile(work_order, ctx)
        if profile is not None:
            return profile
        if ctx.legacy_portfolio is not None:
            return GitHubIntegrationProfile(
                id="default_github",
                enabled=ctx.legacy_portfolio.adapters.github_issues_enabled,
                owner=ctx.legacy_portfolio.github.owner,
                use_gh_cli=ctx.legacy_portfolio.github.use_gh_cli,
            )
        return GitHubIntegrationProfile(id="default_github", enabled=True)

    def _resolve_owner(
        self,
        work_order: WorkOrder,
        profile: GitHubIntegrationProfile | None,
    ) -> str:
        return str(work_order.payload.get("owner") or (profile.owner if profile else "")).strip()

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        profile, errors = self._validate_profile_exists(work_order, ctx)
        if profile is None or errors:
            return errors
        owner = self._resolve_owner(work_order, profile)
        if not owner:
            errors.append("Missing GitHub owner for issue dispatch.")
        repo_slug = f"{owner}/{work_order.repo_name}" if owner else work_order.repo_name
        if profile.allowed_repos and repo_slug not in profile.allowed_repos:
            errors.append(
                f"GitHub repo `{repo_slug}` is not in allowed_repos ({profile.allowed_repos})."
            )
        return errors

    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        profile = self._resolve_profile(work_order, ctx)
        owner = self._resolve_owner(work_order, profile)
        default_labels = profile.default_labels if profile else ["agentteamgraph-dispatched"]
        labels = work_order.payload.get("labels", default_labels)
        return (
            f"[GitHub Issue] Will create issue on `{owner}/{work_order.repo_name}`:\n"
            f"  Title: [AgentTeamGraph] {work_order.title}\n"
            f"  Labels: {', '.join(str(x) for x in labels)}"
        )

    def _save_audit_draft(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> tuple[str, str, str]:
        issue_title = f"[AgentTeamGraph] {work_order.title}"
        issue_body = render_execplan_markdown(work_order, ctx)
        audit_path = self._write_audit_artifact(
            ctx.artifacts_dir,
            "github_issues",
            f"{work_order.id}.md",
            f"# {issue_title}\n\n{issue_body}",
        )
        return issue_title, issue_body, str(audit_path)

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        owner = self._resolve_owner(work_order, profile)
        _, issue_body, audit_path = self._save_audit_draft(work_order, ctx)
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"[Dry-Run] Prepared GitHub Issue for `{owner}/{work_order.repo_name}`.",
            artifact_path=audit_path,
            output_excerpt=issue_body[:400],
        )

    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        profile = self._resolve_profile(work_order, ctx)
        assert profile is not None
        owner = self._resolve_owner(work_order, profile)
        issue_title, issue_body, audit_path = self._save_audit_draft(work_order, ctx)
        labels = [str(x) for x in work_order.payload.get("labels", profile.default_labels)]

        if owner == "demo-builder":
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=f"[Dry-Run] Prepared GitHub Issue for `{owner}/{work_order.repo_name}`.",
                artifact_path=audit_path,
                output_excerpt=issue_body[:400],
            )

        token = ctx.secrets.resolve_ref(profile.token_ref, required=False) or (
            self.settings.github_token or ctx.settings.github_token
        )
        if token:
            ctx.secrets.track_secret(token)
            url = f"{profile.base_url.rstrip('/')}/repos/{owner}/{work_order.repo_name}/issues"
            auth = BearerTokenAuthStrategy(profile.token_ref, ctx.secrets, required=False)
            headers = {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Authorization": f"Bearer {token}",
            }
            async with self._create_http_client(profile, ctx) as client:
                resp = await self._request_with_retry(
                    client,
                    "POST",
                    url,
                    ctx=ctx,
                    auth=auth
                    if ctx.secrets.resolve_ref(profile.token_ref, required=False)
                    else None,
                    headers=headers,
                    json_body={"title": issue_title, "body": issue_body, "labels": labels},
                )
            if resp.status_code in (200, 201):
                data = resp.json()
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.EXECUTED,
                    dry_run=False,
                    summary=f"Created GitHub Issue #{data.get('number')} on `{owner}/{work_order.repo_name}`.",
                    artifact_path=audit_path,
                    external_url=str(data.get("html_url", "")),
                    output_excerpt=json.dumps(
                        {"number": data.get("number"), "url": data.get("html_url")}
                    ),
                )
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary=f"GitHub API issue creation failed with HTTP {resp.status_code}.",
                artifact_path=audit_path,
                output_excerpt=resp.text[:400],
            )

        if profile.use_gh_cli and shutil.which("gh"):
            cmd = [
                "gh",
                "issue",
                "create",
                "--repo",
                f"{owner}/{work_order.repo_name}",
                "--title",
                issue_title,
                "--body-file",
                audit_path,
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25)
            out_str = stdout.decode("utf-8", errors="replace").strip()
            err_str = stderr.decode("utf-8", errors="replace").strip()
            if proc.returncode == 0:
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.EXECUTED,
                    dry_run=False,
                    summary=f"Created GitHub Issue via `gh` CLI on `{owner}/{work_order.repo_name}`.",
                    artifact_path=audit_path,
                    external_url=out_str if out_str.startswith("http") else None,
                    output_excerpt=out_str[:400],
                )
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary="Failed to create GitHub Issue via `gh` CLI.",
                artifact_path=audit_path,
                output_excerpt=err_str[:400],
            )

        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.FAILED,
            dry_run=False,
            summary="No GITHUB_TOKEN or logged-in `gh` CLI available; saved issue draft locally.",
            artifact_path=audit_path,
        )


# Backward-compatible class alias
GitHubIssueAdapter = GitHubAdapter

__all__ = ["GitHubAdapter", "GitHubIssueAdapter"]
