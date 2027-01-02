"""FastAPI routes for the Open-Source Growth & Multi-Forum Channel Distribution Hub."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.core.auth import ActorContext, Role
from agentteamgraph.growth.channels import GrowthChannelAdapterRegistry
from agentteamgraph.growth.generator import GitHubGrowthService, generate_channel_draft
from agentteamgraph.growth.schemas import (
    ChannelAccountProfile,
    ChannelDeliveryMode,
    ChannelDraftPost,
    ChannelPlatform,
    DraftStatus,
    GrowthProject,
)
from agentteamgraph.growth.store import GrowthHubStore


class GrowthProjectUpsertRequest(BaseModel):
    project_id: str = ""
    repo_full_name: str = Field(min_length=3)
    display_name: str = Field(min_length=1)
    repo_url: str = ""
    tagline_zh: str = ""
    tagline_en: str = ""
    highlights: list[str] = Field(default_factory=list)
    demo_url: str = ""
    topics: list[str] = Field(default_factory=list)
    target_audience: str = ""
    enabled: bool = True


class ImportGitHubReposRequest(BaseModel):
    owner: str | None = None
    limit: int = Field(default=15, ge=1, le=50)


class ChannelAccountUpsertRequest(BaseModel):
    channel_id: str = ""
    platform: ChannelPlatform
    display_name: str = Field(min_length=1)
    delivery_mode: ChannelDeliveryMode = ChannelDeliveryMode.COPILOT_ASSIST
    enabled: bool = True
    account_handle: str = ""
    profile_url: str = ""
    submit_url: str = ""
    base_url: str = ""
    target_section: str = ""
    credential_ref: str | None = None
    secret_value: str | None = Field(
        default=None,
        description="Optional raw API key/token saved immediately to gitignored `.local/secrets/`.",
    )
    clear_secret: bool = False
    default_tags: list[str] = Field(default_factory=list)
    tone_notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class GenerateDraftsRequest(BaseModel):
    project_id: str = Field(min_length=1)
    channel_ids: list[str] = Field(default_factory=list)
    overwrite_existing: bool = False


class DraftUpsertRequest(BaseModel):
    draft_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    platform: ChannelPlatform
    locale: str = "zh"
    title: str = Field(min_length=1)
    body_markdown: str = ""
    tags: list[str] = Field(default_factory=list)
    submit_url: str = ""
    status: DraftStatus = DraftStatus.DRAFT
    published_url: str = ""
    notes: str = ""


class DraftPublishRequest(BaseModel):
    dry_run: bool = True


def build_growth_router(
    *,
    data_dir: Path,
    secret_resolver: SecretResolver,
    require_roles: Any,
) -> APIRouter:
    router = APIRouter(prefix="/api/growth", tags=["growth"])
    store = GrowthHubStore(data_dir=data_dir, secret_resolver=secret_resolver)
    adapters = GrowthChannelAdapterRegistry()
    gh_service = GitHubGrowthService()

    @router.get("/state")
    async def get_growth_state(
        _actor: ActorContext = require_roles(Role.VIEWER, Role.OPERATOR, Role.APPROVER),
    ) -> dict[str, Any]:
        return store.safe_view()

    @router.post("/projects")
    async def upsert_growth_project(
        req: GrowthProjectUpsertRequest,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        slug = req.project_id.strip() or req.repo_full_name.split("/")[-1].strip().lower()
        project = GrowthProject(
            project_id=slug,
            repo_full_name=req.repo_full_name.strip(),
            display_name=req.display_name.strip(),
            repo_url=req.repo_url.strip(),
            tagline_zh=req.tagline_zh.strip(),
            tagline_en=req.tagline_en.strip(),
            highlights=[h.strip() for h in req.highlights if h.strip()],
            demo_url=req.demo_url.strip(),
            topics=[t.strip() for t in req.topics if t.strip()],
            target_audience=req.target_audience.strip(),
            enabled=req.enabled,
        )
        saved = store.upsert_project(project)
        return {"project": saved.model_dump(mode="json")}

    @router.delete("/projects/{project_id}")
    async def delete_growth_project(
        project_id: str,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        if not store.delete_project(project_id):
            raise HTTPException(status_code=404, detail=f"Project `{project_id}` not found.")
        return {"deleted": True, "project_id": project_id}

    @router.post("/projects/import-github")
    async def import_github_projects(
        req: ImportGitHubReposRequest,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        try:
            discovered = await gh_service.discover_public_repos(owner=req.owner, limit=req.limit)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"GitHub discovery failed: {exc}") from exc
        state = store.load()
        existing_by_repo = {p.repo_full_name.lower(): p for p in state.projects}
        imported: list[dict[str, Any]] = []
        for proj in discovered:
            if proj.repo_full_name.lower() in existing_by_repo:
                continue
            saved = store.upsert_project(proj)
            imported.append(saved.model_dump(mode="json"))
        return {"imported_count": len(imported), "imported": imported}

    @router.post("/projects/{project_id}/sync-traffic")
    async def sync_project_traffic(
        project_id: str,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        state = store.load()
        proj = next((p for p in state.projects if p.project_id == project_id), None)
        if proj is None:
            raise HTTPException(status_code=404, detail=f"Project `{project_id}` not found.")
        snap = await gh_service.fetch_traffic(proj)
        saved = store.save_traffic_snapshot(snap)
        return {"traffic": saved.model_dump(mode="json")}

    @router.post("/channels")
    async def upsert_channel_account(
        req: ChannelAccountUpsertRequest,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        profile = ChannelAccountProfile(
            channel_id=req.channel_id.strip() or req.platform.value,
            platform=req.platform,
            display_name=req.display_name.strip(),
            delivery_mode=req.delivery_mode,
            enabled=req.enabled,
            account_handle=req.account_handle.strip(),
            profile_url=req.profile_url.strip(),
            submit_url=req.submit_url.strip(),
            base_url=req.base_url.strip(),
            target_section=req.target_section.strip(),
            credential_ref=req.credential_ref.strip() if req.credential_ref else None,
            default_tags=[t.strip() for t in req.default_tags if t.strip()],
            tone_notes=req.tone_notes.strip(),
            metadata=dict(req.metadata),
        )
        saved = store.upsert_channel(
            profile,
            secret_value=req.secret_value,
            clear_secret=req.clear_secret,
        )
        return {
            "channel": saved.safe_summary(
                has_resolved_credential=store.has_resolved_credential(saved)
            )
        }

    @router.delete("/channels/{channel_id}")
    async def delete_channel_account(
        channel_id: str,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        if not store.delete_channel(channel_id):
            raise HTTPException(status_code=404, detail=f"Channel `{channel_id}` not found.")
        return {"deleted": True, "channel_id": channel_id}

    @router.post("/drafts/generate")
    async def generate_growth_drafts(
        req: GenerateDraftsRequest,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        state = store.load()
        project = next((p for p in state.projects if p.project_id == req.project_id), None)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Project `{req.project_id}` not found.")
        selected_channels = (
            [c for c in state.channels if c.channel_id in set(req.channel_ids)]
            if req.channel_ids
            else [c for c in state.channels if c.enabled]
        )
        existing_pairs = {(d.project_id, d.channel_id): d for d in state.drafts}
        created: list[dict[str, Any]] = []
        for ch in selected_channels:
            pair = (project.project_id, ch.channel_id)
            if pair in existing_pairs and not req.overwrite_existing:
                continue
            draft = generate_channel_draft(project, ch)
            if pair in existing_pairs:
                draft.draft_id = existing_pairs[pair].draft_id
            saved = store.upsert_draft(draft)
            created.append(saved.model_dump(mode="json"))
        return {"generated_count": len(created), "drafts": created}

    @router.post("/drafts")
    async def upsert_growth_draft(
        req: DraftUpsertRequest,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        published_at = (
            datetime.now(UTC).isoformat()
            if req.status == DraftStatus.PUBLISHED and req.published_url.strip()
            else None
        )
        draft = ChannelDraftPost(
            draft_id=req.draft_id.strip(),
            project_id=req.project_id.strip(),
            channel_id=req.channel_id.strip(),
            platform=req.platform,
            locale=req.locale,
            title=req.title.strip(),
            body_markdown=req.body_markdown,
            tags=[t.strip() for t in req.tags if t.strip()],
            submit_url=req.submit_url.strip(),
            status=req.status,
            published_url=req.published_url.strip(),
            published_at=published_at,
            notes=req.notes.strip(),
        )
        saved = store.upsert_draft(draft)
        return {"draft": saved.model_dump(mode="json")}

    @router.delete("/drafts/{draft_id}")
    async def delete_growth_draft(
        draft_id: str,
        _actor: ActorContext = require_roles(Role.OPERATOR),
    ) -> dict[str, Any]:
        if not store.delete_draft(draft_id):
            raise HTTPException(status_code=404, detail=f"Draft `{draft_id}` not found.")
        return {"deleted": True, "draft_id": draft_id}

    @router.post("/drafts/{draft_id}/publish")
    async def publish_growth_draft(
        draft_id: str,
        req: DraftPublishRequest,
        _actor: ActorContext = require_roles(Role.APPROVER),
    ) -> dict[str, Any]:
        state = store.load()
        draft = next((d for d in state.drafts if d.draft_id == draft_id), None)
        if draft is None:
            raise HTTPException(status_code=404, detail=f"Draft `{draft_id}` not found.")
        channel = next((c for c in state.channels if c.channel_id == draft.channel_id), None)
        if channel is None:
            raise HTTPException(status_code=404, detail=f"Channel `{draft.channel_id}` not found.")
        adapter = adapters.resolve(channel)
        result = await adapter.publish(
            channel,
            draft,
            dry_run=req.dry_run,
            secret_resolver=secret_resolver,
        )
        if not req.dry_run and result.ok:
            draft.status = result.status
            if result.published_url:
                draft.published_url = result.published_url
                draft.published_at = datetime.now(UTC).isoformat()
            store.upsert_draft(draft)
        return {"result": result.model_dump(mode="json"), "draft": draft.model_dump(mode="json")}

    return router
