"""Pluggable Growth Channel Adapter hierarchy (Template Method + Strategy)."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any

import httpx

from agentteamgraph.config.secrets import SecretResolutionError, SecretResolver
from agentteamgraph.growth.schemas import (
    ChannelAccountProfile,
    ChannelDeliveryMode,
    ChannelDraftPost,
    ChannelPlatform,
    ChannelPublishResult,
    DraftStatus,
    PlatformCatalogItem,
)

PLATFORM_CATALOG: tuple[PlatformCatalogItem, ...] = (
    PlatformCatalogItem(
        platform=ChannelPlatform.DEVTO,
        display_name="Dev.to",
        locale="en",
        default_mode=ChannelDeliveryMode.OFFICIAL_API,
        submit_url="https://dev.to/new",
        default_base_url="https://dev.to/api",
        credential_hint="Dev.to Settings -> Extensions -> DEV Community API Keys",
        anti_ban_note="Supports official REST API (`published: false` draft or direct publish).",
        max_title_len=128,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.HASHNODE,
        display_name="Hashnode",
        locale="en",
        default_mode=ChannelDeliveryMode.OFFICIAL_API,
        submit_url="https://hashnode.com/draft",
        default_base_url="https://gql.hashnode.com",
        credential_hint="Hashnode Account Settings -> Developer -> Personal Access Token (+ publicationId)",
        anti_ban_note="Supports official GraphQL API (`createDraft` / `publishPost`).",
        max_title_len=140,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.DISCOURSE,
        display_name="Discourse Forum (API)",
        locale="zh",
        default_mode=ChannelDeliveryMode.OFFICIAL_API,
        submit_url="",
        default_base_url="https://forum.example.com",
        credential_hint="Discourse User/Admin API Key + Account Handle as Api-Username",
        anti_ban_note="Works on any Discourse forum where your account holds an official API key.",
        max_title_len=140,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.RUANYF_WEEKLY,
        display_name="阮一峰《科技爱好者周刊》",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://github.com/ruanyf/weekly/issues/new",
        default_target_section="ruanyf/weekly",
        credential_hint="GitHub 账号（也可复用本机 `gh` CLI）",
        anti_ban_note="高转化中文开源推荐渠道；建议用一句话亮点 + 截图精炼自荐，切忌堆砌广告词。",
        max_title_len=80,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.V2EX,
        display_name="V2EX（分享创造）",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://www.v2ex.com/new/create",
        default_target_section="create",
        credential_hint="无需托管密码；人机协同模式一键复制直达发帖页",
        anti_ban_note="V2EX 强防自动化；用个人真实痛点+开源演示图发在「分享创造」节点效果最好。",
        max_title_len=120,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.LINUX_DO,
        display_name="Linux.do（开发调优 / 搞七捻三）",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://linux.do/",
        default_target_section="开发调优",
        credential_hint="无需托管密码；人机协同模式一键复制发帖",
        anti_ban_note="中文 AI 开发者密度极高；建议展示真实录屏/截图并积极回复楼层提问。",
        max_title_len=120,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.SHOW_HN,
        display_name="Hacker News (Show HN)",
        locale="en",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://news.ycombinator.com/submit",
        default_target_section="Show HN",
        credential_hint="No password needed; use Copilot Assist & post first comment manually",
        anti_ban_note="Title MUST start with `Show HN:`, <= 80 chars, neutral engineering tone.",
        max_title_len=80,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.REDDIT,
        display_name="Reddit (r/LocalLLaMA / r/LangChain / r/gamedev)",
        locale="en",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://www.reddit.com/submit",
        default_target_section="r/LocalLLaMA",
        credential_hint="No password needed; upload native 15s GIF/video and link GitHub in comment",
        anti_ban_note="Native demo video outperforms bare links by 5x; respect each subreddit's self-promo rules.",
        max_title_len=150,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.JUEJIN,
        display_name="稀土掘金",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://juejin.cn/editor/drafts/new",
        default_target_section="人工智能 / 后端",
        credential_hint="无需托管密码；直接复制 Markdown 到掘金编辑器发布",
        anti_ban_note="适合深度架构复盘长文，文末自然附 GitHub 地址和运行截图。",
        max_title_len=80,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.ZHIHU,
        display_name="知乎专栏",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://zhuanlan.zhihu.com/write",
        default_target_section="技术专栏",
        credential_hint="支持人机协同复制 Markdown 或桥接本地文章渲染器",
        anti_ban_note="知乎外链易折叠，建议用清晰架构图 + 代码示例 + 仓库名指引。",
        max_title_len=100,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.X_TWITTER,
        display_name="X (Twitter)",
        locale="en",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://x.com/compose/post",
        default_target_section="Launch Thread",
        credential_hint="No password needed; copy 3-part thread + attach 15s screen recording",
        anti_ban_note="Put demo GIF/video in post #1 and GitHub link in reply #2 to preserve reach.",
        max_title_len=240,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.XIAOHONGSHU,
        display_name="小红书",
        locale="zh",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://creator.xiaohongshu.com/publish/publish",
        default_target_section="科技 / 编程",
        credential_hint="遵循手动发布防限流原则，使用人机协同复制标题与正文",
        anti_ban_note="配 3-4 张高颜值 UI 截图或 30 秒动图，不要在正文放不可点长链接。",
        max_title_len=20,
    ),
    PlatformCatalogItem(
        platform=ChannelPlatform.AWESOME_PR,
        display_name="GitHub Awesome Lists PR",
        locale="en",
        default_mode=ChannelDeliveryMode.COPILOT_ASSIST,
        submit_url="https://github.com/search?q=awesome+mcp+OR+awesome+langgraph&type=repositories",
        default_target_section="Awesome Lists",
        credential_hint="Uses your own GitHub account (`gh` CLI)",
        anti_ban_note="Keep PR entry strictly 1 concise sentence matching the list's exact Markdown format.",
        max_title_len=100,
    ),
)

CATALOG_BY_PLATFORM: dict[ChannelPlatform, PlatformCatalogItem] = {
    item.platform: item for item in PLATFORM_CATALOG
}


class BaseGrowthChannelAdapter(ABC):
    """Template-Method base class for all growth distribution channels."""

    platform: ChannelPlatform
    delivery_mode: ChannelDeliveryMode

    def validate(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
    ) -> list[str]:
        errors: list[str] = []
        if not profile.enabled:
            errors.append(f"Channel `{profile.channel_id}` is currently disabled.")
        if not draft.title.strip():
            errors.append("Draft title cannot be empty.")
        if not draft.body_markdown.strip():
            errors.append("Draft body cannot be empty.")
        catalog = CATALOG_BY_PLATFORM.get(profile.platform)
        if catalog and len(draft.title.strip()) > catalog.max_title_len:
            errors.append(
                f"Title length ({len(draft.title.strip())}) exceeds recommended limit "
                f"({catalog.max_title_len}) for {catalog.display_name}."
            )
        return errors

    def preview(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
    ) -> dict[str, Any]:
        return {
            "channel_id": profile.channel_id,
            "platform": profile.platform.value,
            "delivery_mode": profile.delivery_mode.value,
            "account_handle": profile.account_handle,
            "target_section": profile.target_section,
            "submit_url": draft.submit_url or profile.submit_url,
            "title": draft.title,
            "tags": list(draft.tags),
            "body_preview": draft.body_markdown[:360],
            "body_length": len(draft.body_markdown),
        }

    async def publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        *,
        dry_run: bool = True,
        secret_resolver: SecretResolver | None = None,
    ) -> ChannelPublishResult:
        resolver = secret_resolver or SecretResolver()
        errors = self.validate(profile, draft)
        prev = self.preview(profile, draft)
        submit_url = draft.submit_url or profile.submit_url
        if errors:
            return ChannelPublishResult(
                ok=False,
                dry_run=dry_run,
                channel_id=profile.channel_id,
                platform=profile.platform,
                delivery_mode=profile.delivery_mode,
                status=DraftStatus.FAILED,
                summary=f"Validation failed: {'; '.join(errors)}",
                submit_url=submit_url,
                preview=prev,
                errors=errors,
            )

        if dry_run:
            return ChannelPublishResult(
                ok=True,
                dry_run=True,
                channel_id=profile.channel_id,
                platform=profile.platform,
                delivery_mode=profile.delivery_mode,
                status=DraftStatus.READY,
                summary=(
                    f"[Dry-Run] Verified payload for `{profile.display_name}` "
                    f"({profile.delivery_mode.value})."
                ),
                submit_url=submit_url,
                preview=prev,
            )

        try:
            result = await self._execute_publish(profile, draft, resolver)
            result.summary = resolver.redact_text(result.summary)
            result.errors = [resolver.redact_text(e) for e in result.errors]
            return result
        except SecretResolutionError as exc:
            return ChannelPublishResult(
                ok=False,
                dry_run=False,
                channel_id=profile.channel_id,
                platform=profile.platform,
                delivery_mode=profile.delivery_mode,
                status=DraftStatus.FAILED,
                summary=f"Credential resolution error: {resolver.redact_text(str(exc))}",
                submit_url=submit_url,
                preview=prev,
                errors=[resolver.redact_text(str(exc))],
            )
        except Exception as exc:
            redacted = resolver.redact_text(str(exc))
            return ChannelPublishResult(
                ok=False,
                dry_run=False,
                channel_id=profile.channel_id,
                platform=profile.platform,
                delivery_mode=profile.delivery_mode,
                status=DraftStatus.FAILED,
                summary=f"Publish error: {redacted}",
                submit_url=submit_url,
                preview=prev,
                errors=[redacted],
            )

    @abstractmethod
    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        """Execute channel-specific publication after validation & dry-run gating."""


class DevtoChannelAdapter(BaseGrowthChannelAdapter):
    """Official Dev.to Forem REST API adapter (`POST /api/articles`)."""

    platform = ChannelPlatform.DEVTO
    delivery_mode = ChannelDeliveryMode.OFFICIAL_API

    def validate(self, profile: ChannelAccountProfile, draft: ChannelDraftPost) -> list[str]:
        errors = super().validate(profile, draft)
        if not profile.credential_ref:
            errors.append("Dev.to requires an API key configured in Account Settings.")
        return errors

    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        api_key = resolver.resolve_ref(profile.credential_ref, required=True)
        assert api_key is not None
        base = (profile.base_url or "https://dev.to/api").rstrip("/")
        clean_tags = [
            "".join(ch for ch in t.lower() if ch.isalnum())[:20]
            for t in (draft.tags or profile.default_tags)
        ]
        clean_tags = [t for t in clean_tags if t][:4]
        publish_immediately = bool(profile.metadata.get("publish_immediately", False))
        payload = {
            "article": {
                "title": draft.title.strip(),
                "body_markdown": draft.body_markdown,
                "published": publish_immediately,
                "tags": clean_tags,
            }
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{base}/articles",
                headers={
                    "api-key": api_key,
                    "Accept": "application/vnd.forem.api-v1+json",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Dev.to API HTTP {resp.status_code}: {resp.text[:240]}")
            data = resp.json()
        url = str(data.get("url") or "")
        mode_word = "Published" if publish_immediately else "Created draft"
        return ChannelPublishResult(
            ok=True,
            dry_run=False,
            channel_id=profile.channel_id,
            platform=profile.platform,
            delivery_mode=profile.delivery_mode,
            status=DraftStatus.PUBLISHED if publish_immediately else DraftStatus.READY,
            summary=f"{mode_word} on Dev.to successfully.",
            published_url=url,
            submit_url=url or profile.submit_url,
            preview=self.preview(profile, draft),
        )


class HashnodeChannelAdapter(BaseGrowthChannelAdapter):
    """Official Hashnode GraphQL API adapter (`publishPost`)."""

    platform = ChannelPlatform.HASHNODE
    delivery_mode = ChannelDeliveryMode.OFFICIAL_API

    def validate(self, profile: ChannelAccountProfile, draft: ChannelDraftPost) -> list[str]:
        errors = super().validate(profile, draft)
        if not profile.credential_ref:
            errors.append(
                "Hashnode requires a Personal Access Token configured in Account Settings."
            )
        if not (profile.metadata.get("publication_id") or profile.target_section):
            errors.append("Hashnode requires `target_section` set to your Hashnode publicationId.")
        return errors

    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        token = resolver.resolve_ref(profile.credential_ref, required=True)
        assert token is not None
        pub_id = str(profile.metadata.get("publication_id") or profile.target_section).strip()
        endpoint = (profile.base_url or "https://gql.hashnode.com").strip()
        mutation = """
        mutation PublishPost($input: PublishPostInput!) {
          publishPost(input: $input) {
            post { id url title }
          }
        }
        """
        tags = [
            {"slug": "".join(ch for ch in t.lower() if ch.isalnum() or ch == "-"), "name": t}
            for t in (draft.tags or profile.default_tags)[:5]
            if t.strip()
        ]
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                endpoint,
                headers={"Authorization": token, "Content-Type": "application/json"},
                json={
                    "query": mutation,
                    "variables": {
                        "input": {
                            "publicationId": pub_id,
                            "title": draft.title.strip(),
                            "contentMarkdown": draft.body_markdown,
                            "tags": tags,
                        }
                    },
                },
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Hashnode API HTTP {resp.status_code}: {resp.text[:240]}")
            body = resp.json()
        if body.get("errors"):
            raise RuntimeError(f"Hashnode GraphQL error: {body['errors'][0]}")
        post = (body.get("data") or {}).get("publishPost", {}).get("post") or {}
        url = str(post.get("url") or "")
        return ChannelPublishResult(
            ok=True,
            dry_run=False,
            channel_id=profile.channel_id,
            platform=profile.platform,
            delivery_mode=profile.delivery_mode,
            status=DraftStatus.PUBLISHED,
            summary="Published article to Hashnode via official GraphQL API.",
            published_url=url,
            submit_url=url or profile.submit_url,
            preview=self.preview(profile, draft),
        )


class DiscourseChannelAdapter(BaseGrowthChannelAdapter):
    """Official Discourse REST API adapter (`POST /posts.json`)."""

    platform = ChannelPlatform.DISCOURSE
    delivery_mode = ChannelDeliveryMode.OFFICIAL_API

    def validate(self, profile: ChannelAccountProfile, draft: ChannelDraftPost) -> list[str]:
        errors = super().validate(profile, draft)
        if not profile.base_url.strip():
            errors.append(
                "Discourse channel requires a valid `base_url` (e.g. https://forum.example.com)."
            )
        if not profile.credential_ref:
            errors.append("Discourse requires an official API Key.")
        if not profile.account_handle.strip():
            errors.append("Discourse requires `account_handle` set to your forum Api-Username.")
        return errors

    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        api_key = resolver.resolve_ref(profile.credential_ref, required=True)
        assert api_key is not None
        base = profile.base_url.rstrip("/")
        payload: dict[str, Any] = {
            "title": draft.title.strip(),
            "raw": draft.body_markdown,
        }
        if profile.target_section.strip().isdigit():
            payload["category"] = int(profile.target_section.strip())
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{base}/posts.json",
                headers={
                    "Api-Key": api_key,
                    "Api-Username": profile.account_handle.strip(),
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Discourse API HTTP {resp.status_code}: {resp.text[:240]}")
            data = resp.json()
        topic_id = data.get("topic_id")
        topic_slug = data.get("topic_slug") or "t"
        url = f"{base}/t/{topic_slug}/{topic_id}" if topic_id else base
        return ChannelPublishResult(
            ok=True,
            dry_run=False,
            channel_id=profile.channel_id,
            platform=profile.platform,
            delivery_mode=profile.delivery_mode,
            status=DraftStatus.PUBLISHED,
            summary="Created Discourse topic via official API.",
            published_url=url,
            submit_url=url,
            preview=self.preview(profile, draft),
        )


class GitHubIssueChannelAdapter(BaseGrowthChannelAdapter):
    """Submits a GitHub Issue via locally authenticated `gh` CLI (e.g. `ruanyf/weekly`)."""

    platform = ChannelPlatform.GITHUB_ISSUE
    delivery_mode = ChannelDeliveryMode.OFFICIAL_API

    def validate(self, profile: ChannelAccountProfile, draft: ChannelDraftPost) -> list[str]:
        errors = super().validate(profile, draft)
        target = profile.target_section.strip()
        if "/" not in target:
            errors.append("GitHub Issue channel requires `target_section` as `owner/repo`.")
        return errors

    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        del resolver
        repo = profile.target_section.strip()
        proc = await asyncio.create_subprocess_exec(
            "gh",
            "issue",
            "create",
            "--repo",
            repo,
            "--title",
            draft.title.strip(),
            "--body",
            draft.body_markdown,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=45.0)
        if proc.returncode != 0:
            raise RuntimeError(
                stderr.decode("utf-8", errors="replace").strip() or "gh issue create failed"
            )
        url = stdout.decode("utf-8", errors="replace").strip().splitlines()[-1]
        return ChannelPublishResult(
            ok=True,
            dry_run=False,
            channel_id=profile.channel_id,
            platform=profile.platform,
            delivery_mode=profile.delivery_mode,
            status=DraftStatus.PUBLISHED,
            summary=f"Created GitHub issue in `{repo}`.",
            published_url=url,
            submit_url=url,
            preview=self.preview(profile, draft),
        )


class CopilotAssistChannelAdapter(BaseGrowthChannelAdapter):
    """Safe HITL copilot adapter for high-anti-bot forums (HN/Reddit/V2EX/Linux.do/Juejin/Zhihu/X)."""

    platform = ChannelPlatform.CUSTOM
    delivery_mode = ChannelDeliveryMode.COPILOT_ASSIST

    async def _execute_publish(
        self,
        profile: ChannelAccountProfile,
        draft: ChannelDraftPost,
        resolver: SecretResolver,
    ) -> ChannelPublishResult:
        del resolver
        submit_url = draft.submit_url or profile.submit_url
        return ChannelPublishResult(
            ok=True,
            dry_run=False,
            channel_id=profile.channel_id,
            platform=profile.platform,
            delivery_mode=ChannelDeliveryMode.COPILOT_ASSIST,
            status=DraftStatus.READY,
            summary=(
                f"Prepared ready-to-post bundle for `{profile.display_name}`. "
                "Copy the formatted content, submit manually in browser to respect platform anti-bot rules, "
                "then record the live post URL to track referral traffic."
            ),
            submit_url=submit_url,
            preview=self.preview(profile, draft),
        )


class GrowthChannelAdapterRegistry:
    """Extensible registry resolving the right adapter for any configured channel profile."""

    def __init__(self) -> None:
        self._api_adapters: dict[ChannelPlatform, BaseGrowthChannelAdapter] = {
            ChannelPlatform.DEVTO: DevtoChannelAdapter(),
            ChannelPlatform.HASHNODE: HashnodeChannelAdapter(),
            ChannelPlatform.DISCOURSE: DiscourseChannelAdapter(),
            ChannelPlatform.GITHUB_ISSUE: GitHubIssueChannelAdapter(),
        }
        self._copilot = CopilotAssistChannelAdapter()

    def register(self, platform: ChannelPlatform, adapter: BaseGrowthChannelAdapter) -> None:
        self._api_adapters[platform] = adapter

    def resolve(self, profile: ChannelAccountProfile) -> BaseGrowthChannelAdapter:
        if profile.delivery_mode == ChannelDeliveryMode.OFFICIAL_API:
            adapter = self._api_adapters.get(profile.platform)
            if adapter is not None:
                return adapter
            if profile.platform == ChannelPlatform.RUANYF_WEEKLY:
                return self._api_adapters[ChannelPlatform.GITHUB_ISSUE]
        return self._copilot
