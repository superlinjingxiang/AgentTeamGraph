"""Asynchronous multi-source portfolio scanner (GitHub REST API, gh CLI, local git, and demo fixtures)."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.core.schemas import (
    CommitSummary,
    PortfolioConfig,
    RepoRef,
    RepoTelemetry,
    TaskBacklogSummary,
)
from agentteamgraph.scanners.demo_fixtures import DEMO_REPO_TELEMETRY
from agentteamgraph.scanners.spec_parser import detect_repo_signals, parse_tasks_markdown

logger = logging.getLogger(__name__)

PLAN_CANDIDATE_FILES = (
    "PLANS.md",
    "SEO_STRATEGY.md",
    "项目执行顺序.md",
    "PRE_DEPLOY_CHECKLIST.md",
    "AGENTS.md",
)

TASK_CANDIDATE_FILES = (
    "TASKS.md",
    "TODO.md",
    "PRE_DEPLOY_CHECKLIST.md",
    "项目执行顺序.md",
)


def _days_since(iso_timestamp: str | None) -> int | None:
    if not iso_timestamp:
        return None
    try:
        cleaned = iso_timestamp.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = datetime.now(UTC) - dt
        return max(0, delta.days)
    except ValueError:
        return None


def _decode_github_base64(content: str | None) -> str:
    if not content:
        return ""
    try:
        raw = base64.b64decode(content.replace("\n", ""))
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


class PortfolioScanner:
    """Scans all repositories configured in a PortfolioConfig concurrently."""

    def __init__(self, settings: RuntimeSettings | None = None, demo: bool = False) -> None:
        self.settings = settings or RuntimeSettings()
        self.demo = demo
        self._gh_available = shutil.which("gh") is not None

    async def scan_portfolio(self, config: PortfolioConfig) -> list[RepoTelemetry]:
        jobs: list[tuple[str, RepoRef, str]] = []
        default_owner = config.github.owner
        for track in config.tracks:
            for repo in track.repos:
                jobs.append((track.id, repo, repo.owner or default_owner))

        semaphore = asyncio.Semaphore(5)

        async def _run_one(track_id: str, repo: RepoRef, owner: str) -> RepoTelemetry:
            async with semaphore:
                return await self.scan_repo(
                    repo=repo,
                    owner=owner,
                    track_id=track_id,
                    use_gh_cli=config.github.use_gh_cli,
                )

        return list(await asyncio.gather(*(_run_one(t, r, o) for t, r, o in jobs)))

    async def scan_repo(
        self,
        *,
        repo: RepoRef,
        owner: str,
        track_id: str = "",
        use_gh_cli: bool = True,
    ) -> RepoTelemetry:
        if self.demo or repo.source == "demo":
            return self._scan_demo_repo(repo=repo, owner=owner, track_id=track_id)
        if repo.source == "local" or (repo.local_path and Path(repo.local_path).exists()):
            return await self._scan_local_repo(repo=repo, owner=owner, track_id=track_id)
        return await self._scan_github_repo(
            repo=repo,
            owner=owner,
            track_id=track_id,
            use_gh_cli=use_gh_cli,
        )

    def _scan_demo_repo(self, repo: RepoRef, owner: str, track_id: str) -> RepoTelemetry:
        fixture = DEMO_REPO_TELEMETRY.get(repo.name)
        if fixture:
            return fixture.model_copy(
                update={"track_id": track_id or fixture.track_id, "role": repo.role or fixture.role}
            )
        return RepoTelemetry(
            repo_name=repo.name,
            owner=owner or "demo-builder",
            track_id=track_id,
            role=repo.role,
            source="demo",
            primary_language="Python",
            description=repo.role or f"Demo repository {repo.name}",
            days_since_last_push=5,
            top_level_files=["README.md", "src", "tests"],
            has_tests=True,
            readme_excerpt=repo.role or "Demo project repository.",
            detected_signals=["has_automated_tests", "high_recent_velocity"],
        )

    async def _scan_local_repo(self, repo: RepoRef, owner: str, track_id: str) -> RepoTelemetry:
        root = Path(repo.local_path or repo.name)
        if not root.exists():
            return RepoTelemetry(
                repo_name=repo.name,
                owner=owner,
                track_id=track_id,
                role=repo.role,
                source="local",
                scan_error=f"Local path not found: {root}",
            )

        top_files = sorted(p.name for p in root.iterdir() if not p.name.startswith(".git"))
        readme_text = self._read_local_text(root, ["README.md", "readme.md"])
        plan_text = ""
        for fname in PLAN_CANDIDATE_FILES:
            txt = self._read_local_text(root, [fname])
            if txt:
                plan_text = txt
                break

        backlog = TaskBacklogSummary()
        for fname in TASK_CANDIDATE_FILES:
            txt = self._read_local_text(root, [fname])
            if txt:
                parsed = parse_tasks_markdown(txt, source_file=fname)
                if parsed.total > 0:
                    backlog = parsed
                    break

        commits = await self._git_recent_commits(root)
        last_date = commits[0].date if commits else None
        days = _days_since(last_date)
        lower_files = {f.lower() for f in top_files}

        return RepoTelemetry(
            repo_name=repo.name,
            owner=owner,
            track_id=track_id,
            role=repo.role,
            source="local",
            top_level_files=top_files,
            has_agents_md="agents.md" in lower_files,
            has_plans_md="plans.md" in lower_files,
            has_tasks_md="tasks.md" in lower_files,
            has_tests="tests" in lower_files,
            has_ci=".github" in lower_files,
            readme_excerpt=readme_text[:1000],
            plan_excerpt=plan_text[:1000],
            recent_commits=commits,
            last_pushed_at=last_date,
            days_since_last_push=days,
            backlog=backlog,
            detected_signals=detect_repo_signals(top_files, readme_text, plan_text, days),
        )

    @staticmethod
    def _read_local_text(root: Path, candidates: list[str]) -> str:
        for name in candidates:
            target = root / name
            if target.is_file():
                try:
                    return target.read_text(encoding="utf-8", errors="replace")[:8000]
                except OSError:
                    continue
        return ""

    @staticmethod
    async def _git_recent_commits(root: Path) -> list[CommitSummary]:
        if not shutil.which("git") or not (root / ".git").exists():
            return []
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                str(root),
                "log",
                "-n",
                "5",
                "--pretty=format:%h|%cI|%s",
                # Git must not inherit the MCP server's active stdin pipe on Windows.
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
            if proc.returncode != 0:
                return []
            commits: list[CommitSummary] = []
            for line in stdout.decode("utf-8", errors="replace").splitlines():
                parts = line.split("|", 2)
                if len(parts) == 3:
                    commits.append(CommitSummary(sha=parts[0], date=parts[1], message=parts[2]))
            return commits
        except Exception:
            return []

    async def _github_api_json(self, endpoint: str, use_gh_cli: bool = True) -> Any | None:
        token = self.settings.github_token
        if token:
            url = f"https://api.github.com/{endpoint.lstrip('/')}"
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
                return None

        if use_gh_cli and self._gh_available:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "gh",
                    "api",
                    endpoint.lstrip("/"),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
                if proc.returncode == 0 and stdout:
                    return json.loads(stdout.decode("utf-8", errors="replace"))
            except Exception as exc:
                logger.debug("gh api failed for %s: %s", endpoint, exc)
                return None

        return None

    async def _scan_github_repo(
        self,
        *,
        repo: RepoRef,
        owner: str,
        track_id: str,
        use_gh_cli: bool = True,
    ) -> RepoTelemetry:
        if not owner:
            return RepoTelemetry(
                repo_name=repo.name,
                track_id=track_id,
                role=repo.role,
                source="github",
                scan_error="Missing GitHub owner.",
            )

        meta = await self._github_api_json(f"repos/{owner}/{repo.name}", use_gh_cli=use_gh_cli)
        if not isinstance(meta, dict):
            return RepoTelemetry(
                repo_name=repo.name,
                owner=owner,
                track_id=track_id,
                role=repo.role,
                source="github",
                scan_error="Unable to access GitHub repository (configure GITHUB_TOKEN or login with gh CLI).",
            )

        contents_task = self._github_api_json(
            f"repos/{owner}/{repo.name}/contents", use_gh_cli=use_gh_cli
        )
        commits_task = self._github_api_json(
            f"repos/{owner}/{repo.name}/commits?per_page=5", use_gh_cli=use_gh_cli
        )
        readme_task = self._github_api_json(
            f"repos/{owner}/{repo.name}/readme", use_gh_cli=use_gh_cli
        )
        contents_raw, commits_raw, readme_raw = await asyncio.gather(
            contents_task, commits_task, readme_task
        )

        top_files: list[str] = []
        if isinstance(contents_raw, list):
            top_files = [
                str(item.get("name", "")) for item in contents_raw if isinstance(item, dict)
            ]

        commits: list[CommitSummary] = []
        if isinstance(commits_raw, list):
            for entry in commits_raw[:5]:
                if not isinstance(entry, dict):
                    continue
                commit_obj = entry.get("commit", {}) or {}
                author_obj = commit_obj.get("author", {}) or {}
                msg = (
                    str(commit_obj.get("message", "")).splitlines()[0]
                    if commit_obj.get("message")
                    else ""
                )
                commits.append(
                    CommitSummary(
                        sha=str(entry.get("sha", ""))[:7],
                        date=str(author_obj.get("date", "")),
                        message=msg,
                    )
                )

        readme_text = (
            _decode_github_base64(readme_raw.get("content")) if isinstance(readme_raw, dict) else ""
        )

        # Fetch key planning/backlog files if present at root
        file_lookup = {f.lower(): f for f in top_files}
        plan_text = ""
        backlog = TaskBacklogSummary()

        for candidate in TASK_CANDIDATE_FILES:
            actual = file_lookup.get(candidate.lower())
            if not actual:
                continue
            raw_doc = await self._github_api_json(
                f"repos/{owner}/{repo.name}/contents/{quote(actual)}", use_gh_cli=use_gh_cli
            )
            if isinstance(raw_doc, dict) and raw_doc.get("content"):
                decoded = _decode_github_base64(raw_doc.get("content"))
                parsed = parse_tasks_markdown(decoded, source_file=actual)
                if parsed.total > 0:
                    backlog = parsed
                if not plan_text:
                    plan_text = decoded
                if parsed.total > 0:
                    break

        if not plan_text:
            for candidate in PLAN_CANDIDATE_FILES:
                actual = file_lookup.get(candidate.lower())
                if not actual:
                    continue
                raw_doc = await self._github_api_json(
                    f"repos/{owner}/{repo.name}/contents/{quote(actual)}", use_gh_cli=use_gh_cli
                )
                if isinstance(raw_doc, dict) and raw_doc.get("content"):
                    plan_text = _decode_github_base64(raw_doc.get("content"))
                    break

        pushed_at = str(meta.get("pushed_at", "") or "")
        days = _days_since(pushed_at)
        lower_files = set(file_lookup.keys())

        return RepoTelemetry(
            repo_name=repo.name,
            owner=owner,
            track_id=track_id,
            role=repo.role,
            source="github",
            is_private=bool(meta.get("private", False)),
            primary_language=str(meta.get("language") or ""),
            description=str(meta.get("description") or ""),
            last_pushed_at=pushed_at or None,
            days_since_last_push=days,
            top_level_files=top_files,
            has_agents_md="agents.md" in lower_files,
            has_plans_md="plans.md" in lower_files,
            has_tasks_md="tasks.md" in lower_files,
            has_tests="tests" in lower_files,
            has_ci=".github" in lower_files,
            readme_excerpt=readme_text[:1200],
            plan_excerpt=plan_text[:1200],
            recent_commits=commits,
            backlog=backlog,
            open_issues_count=int(meta.get("open_issues_count") or 0),
            detected_signals=detect_repo_signals(top_files, readme_text, plan_text, days),
        )

    async def discover_github_repos(
        self,
        owner: str,
        limit: int = 50,
        include_private: bool = True,
    ) -> list[dict[str, Any]]:
        """Discover repositories for an owner to power `atg init --from-github`."""
        if self.settings.github_token:
            endpoint = (
                "user/repos?sort=pushed&per_page=100"
                if include_private
                else f"users/{owner}/repos?sort=pushed&per_page=100"
            )
            data = await self._github_api_json(endpoint, use_gh_cli=False)
            if isinstance(data, list):
                repos = [
                    {
                        "name": r.get("name", ""),
                        "description": r.get("description") or "",
                        "is_private": bool(r.get("private", False)),
                        "language": r.get("language") or "",
                        "pushed_at": r.get("pushed_at") or "",
                    }
                    for r in data
                    if isinstance(r, dict)
                    and (
                        not owner
                        or (r.get("owner") or {}).get("login", "").lower() == owner.lower()
                    )
                ]
                return repos[:limit]

        if self._gh_available:
            proc = await asyncio.create_subprocess_exec(
                "gh",
                "repo",
                "list",
                owner,
                "--limit",
                str(limit),
                "--json",
                "name,description,isPrivate,primaryLanguage,pushedAt",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode == 0 and stdout:
                raw = json.loads(stdout.decode("utf-8", errors="replace"))
                repos = []
                for item in raw:
                    if not include_private and item.get("isPrivate"):
                        continue
                    lang_obj = item.get("primaryLanguage") or {}
                    repos.append(
                        {
                            "name": item.get("name", ""),
                            "description": item.get("description") or "",
                            "is_private": bool(item.get("isPrivate", False)),
                            "language": lang_obj.get("name", "")
                            if isinstance(lang_obj, dict)
                            else "",
                            "pushed_at": item.get("pushedAt") or "",
                        }
                    )
                repos.sort(key=lambda x: x["pushed_at"], reverse=True)
                return repos
        return []
