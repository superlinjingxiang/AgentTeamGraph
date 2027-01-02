"""Gitignored Layer-2 store for Growth Hub projects, channel accounts, drafts, and traffic."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.growth.channels import PLATFORM_CATALOG
from agentteamgraph.growth.schemas import (
    ChannelAccountProfile,
    ChannelDeliveryMode,
    ChannelDraftPost,
    ChannelPlatform,
    GrowthHubState,
    GrowthProject,
    RepoTrafficSnapshot,
)

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _slugify(value: str) -> str:
    cleaned = _SAFE_ID_RE.sub("-", value.strip().lower()).strip("-")
    return cleaned or "item"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class GrowthHubStore:
    """Persists Growth Hub state strictly inside gitignored `data_dir` (`.local/`)."""

    def __init__(self, data_dir: Path, *, secret_resolver: SecretResolver | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.state_path = self.data_dir / "growth_hub.yaml"
        self.secrets_dir = self.data_dir / "secrets"
        self.secret_resolver = secret_resolver or SecretResolver()

    def load(self) -> GrowthHubState:
        if not self.state_path.exists():
            state = self._default_initial_state()
            self.save(state)
            return state
        raw = yaml.safe_load(self.state_path.read_text(encoding="utf-8")) or {}
        return GrowthHubState.model_validate(raw)

    def save(self, state: GrowthHubState) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = state.model_dump(mode="json")
        self.state_path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return self.state_path

    def _default_initial_state(self) -> GrowthHubState:
        """Seed generic platform channel templates with zero private credentials."""
        starter_platforms = (
            ChannelPlatform.RUANYF_WEEKLY,
            ChannelPlatform.V2EX,
            ChannelPlatform.LINUX_DO,
            ChannelPlatform.SHOW_HN,
            ChannelPlatform.REDDIT,
            ChannelPlatform.JUEJIN,
            ChannelPlatform.ZHIHU,
            ChannelPlatform.DEVTO,
            ChannelPlatform.HASHNODE,
            ChannelPlatform.X_TWITTER,
            ChannelPlatform.XIAOHONGSHU,
            ChannelPlatform.AWESOME_PR,
        )
        catalog_map = {c.platform: c for c in PLATFORM_CATALOG}
        channels: list[ChannelAccountProfile] = []
        for plat in starter_platforms:
            item = catalog_map[plat]
            channels.append(
                ChannelAccountProfile(
                    channel_id=plat.value,
                    platform=plat,
                    display_name=item.display_name,
                    delivery_mode=item.default_mode,
                    enabled=plat
                    in {
                        ChannelPlatform.RUANYF_WEEKLY,
                        ChannelPlatform.V2EX,
                        ChannelPlatform.LINUX_DO,
                        ChannelPlatform.SHOW_HN,
                        ChannelPlatform.REDDIT,
                        ChannelPlatform.JUEJIN,
                        ChannelPlatform.DEVTO,
                    },
                    submit_url=item.submit_url,
                    base_url=item.default_base_url,
                    target_section=item.default_target_section,
                    tone_notes=item.anti_ban_note,
                )
            )
        return GrowthHubState(projects=[], channels=channels, drafts=[], traffic={})

    # ------------------------------------------------------------------
    # Isolated local secret vault (never exposed via API or committed)
    # ------------------------------------------------------------------

    def store_channel_secret(self, channel_id: str, raw_secret: str) -> str:
        cleaned = raw_secret.strip()
        if not cleaned:
            raise ValueError("Secret value cannot be empty.")
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        safe_name = _slugify(channel_id)
        secret_path = (self.secrets_dir / f"growth_{safe_name}.secret").resolve()
        secret_path.write_text(cleaned, encoding="utf-8")
        return f"file:{secret_path.as_posix()}"

    def delete_channel_secret(self, channel_id: str) -> None:
        safe_name = _slugify(channel_id)
        secret_path = self.secrets_dir / f"growth_{safe_name}.secret"
        if secret_path.exists():
            secret_path.unlink()

    def has_resolved_credential(self, profile: ChannelAccountProfile) -> bool:
        if not profile.credential_ref:
            return False
        try:
            val = self.secret_resolver.resolve_ref(profile.credential_ref, required=False)
            return bool(val)
        except Exception:
            return False

    # ------------------------------------------------------------------
    # CRUD helpers
    # ------------------------------------------------------------------

    def upsert_project(self, project: GrowthProject) -> GrowthProject:
        state = self.load()
        project.project_id = _slugify(project.project_id or project.repo_full_name)
        if not project.repo_url and "/" in project.repo_full_name:
            project.repo_url = f"https://github.com/{project.repo_full_name.strip()}"
        project.updated_at = _utc_now_iso()
        state.projects = [p for p in state.projects if p.project_id != project.project_id]
        state.projects.insert(0, project)
        self.save(state)
        return project

    def delete_project(self, project_id: str) -> bool:
        state = self.load()
        before = len(state.projects)
        state.projects = [p for p in state.projects if p.project_id != project_id]
        state.drafts = [d for d in state.drafts if d.project_id != project_id]
        state.traffic.pop(project_id, None)
        if len(state.projects) == before:
            return False
        self.save(state)
        return True

    def upsert_channel(
        self,
        profile: ChannelAccountProfile,
        *,
        secret_value: str | None = None,
        clear_secret: bool = False,
    ) -> ChannelAccountProfile:
        state = self.load()
        profile.channel_id = _slugify(profile.channel_id or profile.platform.value)
        existing = next((c for c in state.channels if c.channel_id == profile.channel_id), None)

        if clear_secret:
            self.delete_channel_secret(profile.channel_id)
            profile.credential_ref = None
        elif secret_value and secret_value.strip():
            profile.credential_ref = self.store_channel_secret(profile.channel_id, secret_value)
        elif not profile.credential_ref and existing and existing.credential_ref:
            # Preserve existing SecretRef when UI leaves secret box blank during profile edits.
            profile.credential_ref = existing.credential_ref

        if profile.delivery_mode == ChannelDeliveryMode.OFFICIAL_API and not profile.submit_url:
            catalog_map = {c.platform: c for c in PLATFORM_CATALOG}
            if profile.platform in catalog_map:
                profile.submit_url = catalog_map[profile.platform].submit_url

        profile.updated_at = _utc_now_iso()
        state.channels = [c for c in state.channels if c.channel_id != profile.channel_id]
        state.channels.append(profile)
        self.save(state)
        return profile

    def delete_channel(self, channel_id: str) -> bool:
        state = self.load()
        before = len(state.channels)
        state.channels = [c for c in state.channels if c.channel_id != channel_id]
        self.delete_channel_secret(channel_id)
        if len(state.channels) == before:
            return False
        self.save(state)
        return True

    def upsert_draft(self, draft: ChannelDraftPost) -> ChannelDraftPost:
        state = self.load()
        draft.updated_at = _utc_now_iso()
        state.drafts = [d for d in state.drafts if d.draft_id != draft.draft_id]
        state.drafts.insert(0, draft)
        self.save(state)
        return draft

    def delete_draft(self, draft_id: str) -> bool:
        state = self.load()
        before = len(state.drafts)
        state.drafts = [d for d in state.drafts if d.draft_id != draft_id]
        if len(state.drafts) == before:
            return False
        self.save(state)
        return True

    def save_traffic_snapshot(self, snapshot: RepoTrafficSnapshot) -> RepoTrafficSnapshot:
        state = self.load()
        state.traffic[snapshot.project_id] = snapshot
        self.save(state)
        return snapshot

    def safe_view(self) -> dict[str, Any]:
        """Return complete UI-safe state with all credentials masked."""
        state = self.load()
        return {
            "state_file": self.state_path.name,
            "projects": [p.model_dump(mode="json") for p in state.projects],
            "channels": [
                c.safe_summary(has_resolved_credential=self.has_resolved_credential(c))
                for c in state.channels
            ],
            "drafts": [d.model_dump(mode="json") for d in state.drafts],
            "traffic": {k: v.model_dump(mode="json") for k, v in state.traffic.items()},
            "catalog": [item.model_dump(mode="json") for item in PLATFORM_CATALOG],
        }
