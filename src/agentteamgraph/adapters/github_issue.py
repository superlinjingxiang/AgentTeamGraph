"""GitHub Issue dispatcher adapter for delegating structured work orders to coding agents."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import httpx

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.execplan_export import render_execplan_markdown
from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    PortfolioConfig,
    WorkOrder,
    WorkOrderStatus,
)


class GitHubIssueAdapter(BaseWorkerAdapter):
    adapter_type = AdapterType.GITHUB_ISSUE

    def __init__(self, settings: RuntimeSettings | None = None) -> None:
        self.settings = settings or RuntimeSettings()

    def validate(self, work_order: WorkOrder, config: PortfolioConfig) -> list[str]:
        errors = super().validate(work_order, config)
        if not config.adapters.github_issues_enabled:
            errors.append("GitHub Issue adapter is disabled in portfolio config.")
        owner = work_order.payload.get("owner") or config.github.owner
        if not owner:
            errors.append("Missing GitHub owner for issue dispatch.")
        return errors

    def preview(self, work_order: WorkOrder, config: PortfolioConfig) -> str:
        owner = work_order.payload.get("owner") or config.github.owner
        labels = work_order.payload.get("labels", ["agentteamgraph-dispatched"])
        return (
            f"[GitHub Issue] Will create issue on `{owner}/{work_order.repo_name}`:\n"
            f"  Title: [AgentTeamGraph] {work_order.title}\n"
            f"  Labels: {', '.join(labels)}"
        )

    async def execute(
        self,
        work_order: WorkOrder,
        config: PortfolioConfig,
        artifacts_dir: Path,
        dry_run: bool = False,
    ) -> DispatchResult:
        owner = str(work_order.payload.get("owner") or config.github.owner)
        issue_title = f"[AgentTeamGraph] {work_order.title}"
        issue_body = render_execplan_markdown(work_order, config)
        labels = [str(x) for x in work_order.payload.get("labels", ["agentteamgraph-dispatched"])]

        # Always keep a local audit copy of the dispatched issue body
        out_dir = artifacts_dir / "github_issues"
        out_dir.mkdir(parents=True, exist_ok=True)
        audit_path = out_dir / f"{work_order.id}.md"
        audit_path.write_text(f"# {issue_title}\n\n{issue_body}", encoding="utf-8")

        if dry_run or owner == "demo-builder":
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.EXECUTED,
                dry_run=True,
                summary=f"[Dry-Run] Prepared GitHub Issue for `{owner}/{work_order.repo_name}`.",
                artifact_path=str(audit_path),
                output_excerpt=issue_body[:400],
            )

        token = self.settings.github_token
        if token:
            url = f"https://api.github.com/repos/{owner}/{work_order.repo_name}/issues"
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    headers=headers,
                    json={"title": issue_title, "body": issue_body, "labels": labels},
                )
            if resp.status_code in (200, 201):
                data = resp.json()
                return DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.EXECUTED,
                    dry_run=False,
                    summary=f"Created GitHub Issue #{data.get('number')} on `{owner}/{work_order.repo_name}`.",
                    artifact_path=str(audit_path),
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
                artifact_path=str(audit_path),
                output_excerpt=resp.text[:400],
            )

        if config.github.use_gh_cli and shutil.which("gh"):
            cmd = [
                "gh",
                "issue",
                "create",
                "--repo",
                f"{owner}/{work_order.repo_name}",
                "--title",
                issue_title,
                "--body-file",
                str(audit_path),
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
                    artifact_path=str(audit_path),
                    external_url=out_str if out_str.startswith("http") else None,
                    output_excerpt=out_str[:400],
                )
            return DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=False,
                summary="Failed to create GitHub Issue via `gh` CLI.",
                artifact_path=str(audit_path),
                output_excerpt=err_str[:400],
            )

        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.FAILED,
            dry_run=False,
            summary="No GITHUB_TOKEN or logged-in `gh` CLI available; saved issue draft locally.",
            artifact_path=str(audit_path),
        )
