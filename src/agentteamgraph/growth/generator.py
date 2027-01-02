"""GitHub repo discovery, Traffic API telemetry, and platform-native launch draft generation."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from agentteamgraph.growth.channels import CATALOG_BY_PLATFORM
from agentteamgraph.growth.schemas import (
    ChannelAccountProfile,
    ChannelDraftPost,
    ChannelPlatform,
    DraftStatus,
    GrowthProject,
    RepoReferrer,
    RepoTrafficSnapshot,
)


class GitHubGrowthService:
    """Read-only GitHub discovery and Traffic API sync via locally authenticated `gh` CLI."""

    async def _run_gh_json(self, args: list[str], *, timeout: float = 25.0) -> Any:
        proc = await asyncio.create_subprocess_exec(
            "gh",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode != 0:
            msg = stderr.decode("utf-8", errors="replace").strip() or "gh command failed"
            raise RuntimeError(msg)
        raw = stdout.decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}

    async def discover_public_repos(
        self,
        owner: str | None = None,
        *,
        limit: int = 20,
    ) -> list[GrowthProject]:
        cmd = [
            "repo",
            "list",
            *([] if not owner else [owner.strip()]),
            "--visibility",
            "public",
            "--source",
            "--limit",
            str(max(1, min(50, limit))),
            "--json",
            "name,nameWithOwner,description,url,repositoryTopics,stargazerCount,pushedAt",
        ]
        items = await self._run_gh_json(cmd)
        projects: list[GrowthProject] = []
        if not isinstance(items, list):
            return projects
        for item in items:
            full_name = str(item.get("nameWithOwner") or "").strip()
            name = str(item.get("name") or full_name.split("/")[-1]).strip()
            if not full_name or name.lower() == full_name.split("/")[0].lower():
                # Skip GitHub profile README repo (`owner/owner`) by default
                continue
            desc = str(item.get("description") or "").strip()
            topics_raw = item.get("repositoryTopics") or []
            topics = [
                str(t.get("name")).strip()
                for t in topics_raw
                if isinstance(t, dict) and t.get("name")
            ]
            projects.append(
                GrowthProject(
                    project_id=name.lower().replace("_", "-"),
                    repo_full_name=full_name,
                    display_name=name,
                    repo_url=str(item.get("url") or f"https://github.com/{full_name}"),
                    tagline_en=desc,
                    tagline_zh=desc,
                    topics=topics,
                )
            )
        return projects

    async def fetch_traffic(self, project: GrowthProject) -> RepoTrafficSnapshot:
        repo = project.repo_full_name.strip()
        try:
            meta = await self._run_gh_json(
                [
                    "repo",
                    "view",
                    repo,
                    "--json",
                    "stargazerCount,forkCount,issues,description,repositoryTopics",
                ]
            )
        except Exception as exc:
            return RepoTrafficSnapshot(
                project_id=project.project_id,
                repo_full_name=repo,
                error=str(exc),
            )

        views_14d = 0
        unique_visitors_14d = 0
        clones_14d = 0
        unique_cloners_14d = 0
        referrers: list[RepoReferrer] = []

        try:
            v = await self._run_gh_json(["api", f"repos/{repo}/traffic/views"])
            views_14d = int(v.get("count") or 0)
            unique_visitors_14d = int(v.get("uniques") or 0)
        except Exception:
            pass

        try:
            c = await self._run_gh_json(["api", f"repos/{repo}/traffic/clones"])
            clones_14d = int(c.get("count") or 0)
            unique_cloners_14d = int(c.get("uniques") or 0)
        except Exception:
            pass

        try:
            refs = await self._run_gh_json(["api", f"repos/{repo}/traffic/popular/referrers"])
            if isinstance(refs, list):
                referrers = [
                    RepoReferrer(
                        referrer=str(r.get("referrer") or ""),
                        count=int(r.get("count") or 0),
                        uniques=int(r.get("uniques") or 0),
                    )
                    for r in refs[:10]
                    if isinstance(r, dict)
                ]
        except Exception:
            pass

        topics_raw = meta.get("repositoryTopics") or []
        topics = [
            str(t.get("name")).strip() for t in topics_raw if isinstance(t, dict) and t.get("name")
        ]
        issues_obj = meta.get("issues") or {}
        open_issues = int(issues_obj.get("totalCount") or 0) if isinstance(issues_obj, dict) else 0

        return RepoTrafficSnapshot(
            project_id=project.project_id,
            repo_full_name=repo,
            stars=int(meta.get("stargazerCount") or 0),
            forks=int(meta.get("forkCount") or 0),
            open_issues=open_issues,
            views_14d=views_14d,
            unique_visitors_14d=unique_visitors_14d,
            clones_14d=clones_14d,
            unique_cloners_14d=unique_cloners_14d,
            referrers=referrers,
            topics=topics,
            has_description=bool(str(meta.get("description") or "").strip()),
        )


def generate_channel_draft(
    project: GrowthProject,
    channel: ChannelAccountProfile,
) -> ChannelDraftPost:
    """Generate an authentic, platform-native draft tailored to the target community's tone."""
    repo_url = project.repo_url or f"https://github.com/{project.repo_full_name}"
    name = project.display_name
    tagline_zh = project.tagline_zh or project.tagline_en or f"{name} 开源项目"
    tagline_en = project.tagline_en or project.tagline_zh or f"{name} open-source tool"
    highlights = project.highlights or [
        "Open-source, MIT-licensed, and designed for real developer workflows",
        "Zero-bloat local setup with clear guardrails and verifiable output",
    ]
    hl_bullets_zh = "\n".join(f"- {h}" for h in highlights)
    hl_bullets_en = "\n".join(f"- {h}" for h in highlights)
    tags = list(dict.fromkeys([*(channel.default_tags or []), *(project.topics or [])]))[:5]
    catalog = CATALOG_BY_PLATFORM.get(channel.platform)
    submit_url = channel.submit_url or (catalog.submit_url if catalog else "")
    locale = catalog.locale if catalog else "zh"

    p = channel.platform
    if p == ChannelPlatform.SHOW_HN:
        short_pitch = tagline_en[:58].rstrip(". ")
        title = f"Show HN: {name} – {short_pitch}"[:80]
        body = (
            f"Hi HN,\n\n"
            f"I built **{name}** ({repo_url}) — {tagline_en}\n\n"
            f"### Why I built it\n"
            f"{project.target_audience or 'Existing workflows struggled with visibility, speed, or safe guardrails in real projects.'}\n\n"
            f"### Key technical details\n"
            f"{hl_bullets_en}\n\n"
            f"Repo (MIT): {repo_url}\n"
            f"Would love candid engineering feedback on the architecture and edge cases!"
        )
    elif p == ChannelPlatform.REDDIT:
        title = f"I open-sourced {name}: {tagline_en}"[:145]
        body = (
            f"*(Tip: Upload a 12–15s native GIF/MP4 demo as the main post and drop this write-up as your first comment.)*\n\n"
            f"**{name}** — {tagline_en}\n\n"
            f"**What problem it solves:**\n"
            f"{hl_bullets_en}\n\n"
            f"**GitHub (MIT):** {repo_url}\n\n"
            f"Happy to answer questions about how it works or take feature requests!"
        )
    elif p == ChannelPlatform.RUANYF_WEEKLY:
        title = f"自荐开源项目：{name} —— {tagline_zh[:36]}"[:78]
        body = (
            f"### 项目名称\n"
            f"[{name}]({repo_url})\n\n"
            f"### 一句话介绍\n"
            f"{tagline_zh}\n\n"
            f"### 核心亮点\n"
            f"{hl_bullets_zh}\n\n"
            f"### 开源协议\n"
            f"MIT License，欢迎试用和提建议！（建议附上 1 张核心界面/终端输出截图）"
        )
    elif p in (ChannelPlatform.V2EX, ChannelPlatform.LINUX_DO):
        title = f"开源了 {name}：{tagline_zh[:48]}"[:110]
        body = (
            f"最近在真实开发里一直被同一个痛点折磨，干脆自己手搓并开源了 **{name}**。\n\n"
            f"**它解决什么问题？**\n"
            f"{tagline_zh}\n\n"
            f"**目前做出来的几个核心特性：**\n"
            f"{hl_bullets_zh}\n\n"
            f"**GitHub 地址：** {repo_url}\n\n"
            f"（发帖前记得插 1–2 张实机截图或动图！）欢迎大家试用拍砖，有任何体验问题或想要的新功能我都在楼里回复～"
        )
    elif p in (ChannelPlatform.JUEJIN, ChannelPlatform.ZHIHU):
        title = f"开源复盘｜我做了一个 {name}：{tagline_zh[:38]}"[:78]
        body = (
            f"> {tagline_zh}\n\n"
            f"## 背景与痛点\n\n"
            f"{project.target_audience or '日常写代码和协同 AI Agent 时，最头疼的是上下文割裂与不可控。'}\n\n"
            f"## 核心设计与亮点\n\n"
            f"{hl_bullets_zh}\n\n"
            f"## 快速上手\n\n"
            f"项目已完全开源（MIT 协议），欢迎点个 Star 收藏或提 Issue 交流：\n\n"
            f"- GitHub 仓库：`{project.repo_full_name}`（{repo_url}）\n"
        )
    elif p == ChannelPlatform.X_TWITTER:
        title = f"Launch Thread: {name}"
        body = (
            f"**Post 1 (attach 15s demo video/GIF):**\n"
            f"I just open-sourced {name} — {tagline_en}\n\n"
            f"{highlights[0] if highlights else ''}\n\n"
            f"Built it for real daily workflows. Thread below with architecture & repo 👇\n\n"
            f"---\n"
            f"**Post 2 (reply with link):**\n"
            f"Key highlights:\n{hl_bullets_en}\n\n"
            f"100% open-source (MIT): {repo_url}\n\n"
            f"---\n"
            f"**Post 3 (engagement):**\n"
            f"What's the biggest bottleneck in your current workflow? Reply and I'll prioritize it on the roadmap."
        )
    elif p == ChannelPlatform.XIAOHONGSHU:
        title = f"开源！{name[:12]}"[:20]
        body = (
            f"花了不少时间打磨的开源工具终于发出来了：{tagline_zh}\n\n"
            f"核心亮点：\n{hl_bullets_zh}\n\n"
            f"完全免费开源，GitHub 搜索 `{project.repo_full_name}` 就能找到～\n"
            f"（配图建议：放 3 张最直观的效果/终端实测截图）\n\n"
            f"#开源项目 #程序员 #效率工具 #AI开发"
        )
    elif p == ChannelPlatform.AWESOME_PR:
        title = f"Add {name} — {tagline_en[:55]}"[:96]
        body = (
            f"### Markdown entry to add\n\n"
            f"```markdown\n"
            f"- [{name}]({repo_url}) - {tagline_en}\n"
            f"```\n\n"
            f"### Why it fits this Awesome list\n"
            f"{hl_bullets_en}\n"
        )
    else:
        # Dev.to / Hashnode / Discourse / Custom
        title = f"{name}: {tagline_en}"[:120]
        body = (
            f"## Why I Built {name}\n\n"
            f"{tagline_en}\n\n"
            f"## What Makes It Different\n\n"
            f"{hl_bullets_en}\n\n"
            f"## Try It Yourself\n\n"
            f"The project is MIT-licensed and open source on GitHub: [{project.repo_full_name}]({repo_url}).\n\n"
            f"Feedback, issues, and PRs are very welcome!"
        )

    return ChannelDraftPost(
        draft_id=f"draft_{project.project_id}_{channel.channel_id}_{uuid.uuid4().hex[:6]}",
        project_id=project.project_id,
        channel_id=channel.channel_id,
        platform=channel.platform,
        locale=locale,
        title=title,
        body_markdown=body,
        tags=tags,
        submit_url=submit_url,
        status=DraftStatus.DRAFT,
    )
