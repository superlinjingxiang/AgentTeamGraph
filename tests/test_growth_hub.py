"""Tests for the Open-Source Growth & Multi-Forum Channel Distribution Hub."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.growth import (
    ChannelAccountProfile,
    ChannelDeliveryMode,
    ChannelPlatform,
    DevtoChannelAdapter,
    DraftStatus,
    GrowthHubStore,
    GrowthProject,
    generate_channel_draft,
)
from agentteamgraph.server.app import create_app


def test_growth_store_secret_isolation_and_safe_view(tmp_path: Path) -> None:
    resolver = SecretResolver()
    store = GrowthHubStore(data_dir=tmp_path, secret_resolver=resolver)
    raw_secret = "devto_test_secret_value_987654"

    saved = store.upsert_channel(
        ChannelAccountProfile(
            channel_id="devto",
            platform=ChannelPlatform.DEVTO,
            display_name="Dev.to",
            delivery_mode=ChannelDeliveryMode.OFFICIAL_API,
            enabled=True,
            account_handle="builder_demo",
            submit_url="https://dev.to/new",
            base_url="https://dev.to/api",
        ),
        secret_value=raw_secret,
    )

    assert saved.credential_ref is not None
    assert saved.credential_ref.startswith("file:")
    # Raw secret must NEVER appear in growth_hub.yaml or safe_view()
    yaml_text = store.state_path.read_text(encoding="utf-8")
    assert raw_secret not in yaml_text

    view = store.safe_view()
    assert raw_secret not in str(view)
    devto_item = next(c for c in view["channels"] if c["channel_id"] == "devto")
    assert devto_item["has_credential"] is True
    assert devto_item["credential_ref_hint"] == "local-vault"

    # SecretResolver can still resolve it at publish time
    assert resolver.resolve_ref(saved.credential_ref, required=True) == raw_secret


@pytest.mark.asyncio
async def test_devto_adapter_dry_run_and_live_publish(tmp_path: Path) -> None:
    resolver = SecretResolver()
    store = GrowthHubStore(data_dir=tmp_path, secret_resolver=resolver)
    profile = store.upsert_channel(
        ChannelAccountProfile(
            channel_id="devto",
            platform=ChannelPlatform.DEVTO,
            display_name="Dev.to",
            delivery_mode=ChannelDeliveryMode.OFFICIAL_API,
            enabled=True,
            account_handle="demo_user",
            base_url="https://dev.to/api",
            metadata={"publish_immediately": False},
        ),
        secret_value="super_secret_devto_key_1234",
    )
    project = GrowthProject(
        project_id="sample-tool",
        repo_full_name="demo-org/sample-tool",
        display_name="SampleTool",
        tagline_en="Fast local developer knowledge tool",
        highlights=["1ms retrieval", "MIT licensed"],
        topics=["python", "mcp"],
    )
    draft = generate_channel_draft(project, profile)
    adapter = DevtoChannelAdapter()

    dry = await adapter.publish(profile, draft, dry_run=True, secret_resolver=resolver)
    assert dry.ok is True
    assert dry.dry_run is True
    assert dry.status == DraftStatus.READY

    with respx.mock:
        route = respx.post("https://dev.to/api/articles").mock(
            return_value=httpx.Response(
                201,
                json={"id": 42, "url": "https://dev.to/demo_user/sample-tool-draft"},
            )
        )
        live = await adapter.publish(profile, draft, dry_run=False, secret_resolver=resolver)

    assert route.called
    assert live.ok is True
    assert live.dry_run is False
    assert live.published_url == "https://dev.to/demo_user/sample-tool-draft"


def test_growth_api_end_to_end_crud_and_copilot_publish(tmp_path: Path) -> None:
    app = create_app(demo=True, root_dir=tmp_path)
    with TestClient(app) as client:
        st = client.get("/api/growth/state")
        assert st.status_code == 200
        body = st.json()
        assert len(body["catalog"]) >= 10
        assert len(body["channels"]) >= 10

        # Add a project
        p_res = client.post(
            "/api/growth/projects",
            json={
                "project_id": "demo-kb",
                "repo_full_name": "demo/demo-kb",
                "display_name": "DemoKB",
                "tagline_zh": "零向量库毫秒级游戏研发知识库",
                "tagline_en": "Zero-vector-DB millisecond game dev KB",
                "highlights": ["1ms retrieval", "Unity & Unreal adapters"],
                "topics": ["unity", "mcp"],
            },
        )
        assert p_res.status_code == 200

        # Configure V2EX account & Dev.to secret via UI endpoint
        ch_res = client.post(
            "/api/growth/channels",
            json={
                "channel_id": "v2ex",
                "platform": "v2ex",
                "display_name": "V2EX（分享创造）",
                "delivery_mode": "copilot_assist",
                "enabled": True,
                "account_handle": "demo_v2",
                "submit_url": "https://www.v2ex.com/new/create",
                "target_section": "create",
            },
        )
        assert ch_res.status_code == 200
        assert ch_res.json()["channel"]["account_handle"] == "demo_v2"

        # Generate draft for V2EX
        gen_res = client.post(
            "/api/growth/drafts/generate",
            json={"project_id": "demo-kb", "channel_ids": ["v2ex"]},
        )
        assert gen_res.status_code == 200
        drafts = gen_res.json()["drafts"]
        assert len(drafts) == 1
        draft_id = drafts[0]["draft_id"]

        # Dry-run & copilot ready check
        pub_dry = client.post(f"/api/growth/drafts/{draft_id}/publish", json={"dry_run": True})
        assert pub_dry.status_code == 200
        assert pub_dry.json()["result"]["ok"] is True

        pub_ready = client.post(f"/api/growth/drafts/{draft_id}/publish", json={"dry_run": False})
        assert pub_ready.status_code == 200
        assert pub_ready.json()["result"]["status"] == "ready"
