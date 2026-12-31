"""Tests for 3-tier config isolation, SecretResolver, Auth/RBAC, GuardrailRegistry, and Scan Profiles."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentteamgraph.config.integrations import (
    FeishuIntegrationProfile,
    IntegrationRegistry,
    McpIntegrationProfile,
    load_integration_registry,
)
from agentteamgraph.config.secrets import SecretResolutionError, SecretResolver
from agentteamgraph.config.settings import RuntimeSettings, normalize_postgres_dsn
from agentteamgraph.core.auth import (
    AuthError,
    BearerTokenAuthProvider,
    Role,
    TrustedHeaderAuthProvider,
)
from agentteamgraph.core.guardrails import build_default_guardrail_registry
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdaptersConfig,
    AdapterType,
    AgentSpec,
    AgentStatus,
    McpServerConfig,
    MissionSpec,
    RiskLevel,
    WorkOrder,
    WorkspaceMount,
)
from agentteamgraph.presets.solo_founder.guardrails import QuantSafetyViolation
from agentteamgraph.scanners.local_scanner import LocalWorkspaceScanner
from agentteamgraph.server.app import create_app


def test_secret_resolver_env_file_template_and_redaction(tmp_path: Path) -> None:
    secret_file = tmp_path / "api_key.txt"
    secret_file.write_text("file_secret_value_999\n", encoding="utf-8")

    resolver = SecretResolver(environ={"MY_TOKEN": "super_secret_token_123"})
    assert resolver.resolve_ref("env:MY_TOKEN", required=True) == "super_secret_token_123"
    assert resolver.resolve_ref(f"file:{secret_file}", required=True) == "file_secret_value_999"

    headers = resolver.resolve_headers(
        {"X-Custom": "prefix-${MY_TOKEN}"},
        bearer_token_ref="env:MY_TOKEN",
    )
    assert headers["X-Custom"] == "prefix-super_secret_token_123"
    assert headers["Authorization"] == "Bearer super_secret_token_123"

    scrubbed = resolver.redact_text(
        "Leaked super_secret_token_123 and file_secret_value_999 in logs"
    )
    assert "super_secret_token_123" not in scrubbed
    assert "file_secret_value_999" not in scrubbed
    assert scrubbed.count("***REDACTED***") == 2

    redacted_map = resolver.redact_mapping(
        {"authorization": "Bearer abc", "nested": {"api_key": "xyz", "safe": "ok"}}
    )
    assert redacted_map["authorization"] == "***REDACTED***"
    assert redacted_map["nested"]["api_key"] == "***REDACTED***"
    assert redacted_map["nested"]["safe"] == "ok"

    with pytest.raises(SecretResolutionError):
        resolver.resolve_ref("env:DOES_NOT_EXIST_999", required=True)


def test_secret_resolver_dotenv_fallback_and_precedence(tmp_path: Path) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "# comment line\n"
        "FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/from-dotenv\n"
        "SHARED_KEY='from-dotenv'\n"
        'QUOTED_SECRET="quoted_val_123"\n',
        encoding="utf-8",
    )
    # Process env takes precedence over .env fallback
    resolver = SecretResolver(
        environ={"SHARED_KEY": "from-process-env"},
        dotenv_path=dotenv_file,
    )
    assert resolver.resolve_ref("env:SHARED_KEY") == "from-process-env"
    assert (
        resolver.resolve_ref("env:FEISHU_WEBHOOK_URL")
        == "https://open.feishu.cn/open-apis/bot/v2/hook/from-dotenv"
    )
    assert resolver.resolve_ref("dotenv:QUOTED_SECRET") == "quoted_val_123"
    assert resolver.resolve_ref("dotenv:SHARED_KEY") == "from-dotenv"

    # Resolved dotenv secret is tracked and scrubbed by redact_text
    assert "***REDACTED***" in resolver.redact_text("leak quoted_val_123")


def test_integration_registry_loads_example_and_overrides_legacy() -> None:
    example_path = Path(__file__).resolve().parents[1] / "examples" / "integrations.example.yaml"
    registry = IntegrationRegistry.from_yaml(example_path)

    kb = registry.get_typed("kb_remote_mcp", McpIntegrationProfile)
    assert kb is not None
    assert kb.normalized_transport == "streamable_http"
    assert kb.allowed_tools == ["kb_search", "kb_read"]

    feishu = registry.get_typed("feishu_qa_webhook", FeishuIntegrationProfile)
    assert feishu is not None
    assert feishu.mode == "webhook"

    summaries = registry.list_safe_summaries()
    assert len(summaries) >= 6
    # Safe summaries never expose raw token references
    assert all("token_ref" not in item and "webhook_url_ref" not in item for item in summaries)

    # Isolated YAML profile overrides legacy mission/portfolio entry with same ID
    legacy = AdaptersConfig(
        mcp_servers=[McpServerConfig(id="kb_remote_mcp", transport="stdio", command="old_cmd")]
    )
    merged = load_integration_registry(example_path, legacy_adapters=legacy)
    merged_kb = merged.get_typed("kb_remote_mcp", McpIntegrationProfile)
    assert merged_kb is not None
    assert merged_kb.normalized_transport == "streamable_http"


def test_storage_settings_dsn_normalization() -> None:
    assert (
        normalize_postgres_dsn("postgresql+psycopg://u:p@localhost:5432/atg")
        == "postgresql://u:p@localhost:5432/atg"
    )
    assert normalize_postgres_dsn("postgres://u:p@db/atg") == "postgresql://u:p@db/atg"

    settings = RuntimeSettings(
        atg_database_url="postgresql+psycopg://u:p@localhost:5432/atg",
        atg_db_pool_min_size=2,
        atg_db_pool_max_size=12,
    )
    assert settings.storage.use_postgres is True
    assert settings.storage.use_postgres_checkpointer is True
    assert settings.storage.normalized_database_url() == "postgresql://u:p@localhost:5432/atg"
    assert (
        settings.storage.normalized_checkpoint_database_url()
        == "postgresql://u:p@localhost:5432/atg"
    )


def test_policy_engine_integration_profile_attenuation(tmp_path: Path) -> None:
    policy = PolicyEngine()
    ws = WorkspaceMount(id="ws1", name="repo", root_path=str(tmp_path))
    mission = MissionSpec(
        mission_id="msn_test",
        title="Enterprise Audit",
        raw_prompt="Audit",
        objective="Audit",
        workspaces=[ws],
    )
    parent = AgentSpec(
        agent_id="agt_root",
        mission_id=mission.mission_id,
        depth=0,
        name="root",
        role="exec",
        mission="exec",
        system_prompt="exec",
        workspace_ids=["ws1"],
        allowed_paths=[str(tmp_path)],
        allowed_adapters=[AdapterType.EXECPLAN_EXPORT, AdapterType.MCP_TOOL, AdapterType.GITLAB],
        allowed_mcp_servers=["kb_remote_mcp"],
        allowed_integration_profiles=["kb_remote_mcp", "gitlab_internal"],
        risk_ceiling=RiskLevel.WRITE_LOW,
        status=AgentStatus.IDLE,
    )
    good_child = AgentSpec(
        mission_id=mission.mission_id,
        parent_id=parent.agent_id,
        depth=1,
        name="sub",
        role="reviewer",
        mission="review",
        system_prompt="review",
        workspace_ids=["ws1"],
        allowed_paths=[str(tmp_path)],
        allowed_adapters=[AdapterType.MCP_TOOL],
        allowed_mcp_servers=["kb_remote_mcp"],
        allowed_integration_profiles=["kb_remote_mcp"],
        risk_ceiling=RiskLevel.READ_ONLY,
    )
    policy.validate_spawn(mission, parent, good_child, [parent])

    escalated_child = good_child.model_copy(
        update={"allowed_integration_profiles": ["kb_remote_mcp", "jenkins_prod"]}
    )
    with pytest.raises(PolicyViolation, match="Integration profile escalation"):
        policy.validate_spawn(mission, parent, escalated_child, [parent])

    # WorkOrder referencing unauthorized profile is blocked
    bad_wo = WorkOrder(
        track_id="t1",
        repo_name="repo",
        title="Call unauthorized MCP",
        objective="Query",
        adapter_type=AdapterType.MCP_TOOL,
        risk_level=RiskLevel.READ_ONLY,
        integration_profile_id="other_profile",
    )
    with pytest.raises(PolicyViolation, match="integration profile"):
        policy.validate_work_orders([bad_wo], mission=mission, agent=good_child)


def test_guardrail_registry_resolves_quant_guardrail_dynamically() -> None:
    registry = build_default_guardrail_registry()
    mission = MissionSpec(
        title="Quant",
        raw_prompt="Quant",
        objective="Quant",
        preset="solo_founder",
        metadata={
            "preset_guardrails": [
                "agentteamgraph.presets.solo_founder.guardrails:enforce_quant_safety_guardrail"
            ]
        },
    )
    hooks = registry.resolve_for_mission(mission)
    assert len(hooks) == 1

    unsafe = WorkOrder(
        track_id="quant",
        repo_name="quant-repo",
        title="Auto execute",
        objective="Run place_live_order right now",
        created_by_pack="quant_research",
    )
    with pytest.raises(QuantSafetyViolation):
        hooks[0].validate_work_orders([unsafe], mission=mission)


def test_auth_providers_and_fastapi_rbac(tmp_path: Path) -> None:
    bearer = BearerTokenAuthProvider("secret-token-xyz")
    actor = bearer.authenticate({"Authorization": "Bearer secret-token-xyz"})
    assert actor.has_role(Role.ADMIN)
    with pytest.raises(AuthError) as exc_info:
        bearer.authenticate({"Authorization": "Bearer wrong"})
    assert exc_info.value.status_code == 401

    trusted = TrustedHeaderAuthProvider(shared_secret="proxy-key")
    viewer = trusted.authenticate(
        {"X-ATG-Proxy-Secret": "proxy-key", "X-ATG-User": "alice", "X-ATG-Roles": "viewer"}
    )
    assert viewer.actor_id == "alice"
    assert viewer.has_role(Role.VIEWER)
    with pytest.raises(AuthError) as role_err:
        trusted.authorize(viewer, required_roles=(Role.APPROVER,))
    assert role_err.value.status_code == 403

    # End-to-end FastAPI enforcement
    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
        atg_auth_mode="trusted_header",
        atg_trusted_shared_secret="proxy-key",
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)
    with TestClient(app) as client:
        # Health stays reachable
        assert client.get("/api/health").status_code == 200
        # Missing auth -> 401
        assert client.post("/api/missions", json={"prompt": "Audit repo"}).status_code == 401
        # Viewer cannot create mission -> 403
        res_forbidden = client.post(
            "/api/missions",
            json={"prompt": "Audit repo"},
            headers={
                "X-ATG-Proxy-Secret": "proxy-key",
                "X-ATG-User": "viewer_bob",
                "X-ATG-Roles": "viewer",
            },
        )
        assert res_forbidden.status_code == 403
        # Operator can create mission -> 200
        res_ok = client.post(
            "/api/missions",
            json={"prompt": "Audit repo"},
            headers={
                "X-ATG-Proxy-Secret": "proxy-key",
                "X-ATG-User": "ops_carol",
                "X-ATG-Roles": "operator",
            },
        )
        assert res_ok.status_code == 200


def test_local_scanner_unity_and_unreal_profiles_skip_heavy_dirs(tmp_path: Path) -> None:
    # Build synthetic Unity project
    unity_root = tmp_path / "unity_game"
    (unity_root / "ProjectSettings").mkdir(parents=True)
    (unity_root / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0")
    (unity_root / "Assets" / "Scripts").mkdir(parents=True)
    (unity_root / "Assets" / "Scripts" / "Player.cs").write_text("public class Player {}")
    (unity_root / "Assets" / "Scripts" / "Player.cs.meta").write_text("guid: 123")
    (unity_root / "Library" / "ScriptAssemblies").mkdir(parents=True)
    (unity_root / "Library" / "ScriptAssemblies" / "Huge.py").write_text("# noise")
    (unity_root / "Temp").mkdir(parents=True)
    (unity_root / "Temp" / "Scratch.py").write_text("# noise")
    (unity_root / "Builds").mkdir(parents=True)
    (unity_root / "Builds" / "Out.py").write_text("# noise")

    scanner = LocalWorkspaceScanner()
    tel = scanner.scan_path(unity_root)
    assert tel.primary_language == "C#"
    assert "scan_profile:unity" in tel.detected_signals
    assert "Library" not in tel.top_level_files
    assert "Temp" not in tel.top_level_files
    assert "Builds" not in tel.top_level_files

    # Build synthetic Unreal project
    ue_root = tmp_path / "unreal_game"
    ue_root.mkdir()
    (ue_root / "Starfall.uproject").write_text("{}")
    (ue_root / "Source").mkdir()
    (ue_root / "Source" / "Game.cpp").write_text("int main() { return 0; }")
    (ue_root / "Intermediate").mkdir()
    (ue_root / "Intermediate" / "Junk.py").write_text("# noise")
    (ue_root / "Saved").mkdir()
    (ue_root / "Saved" / "Log.py").write_text("# noise")

    ue_tel = scanner.scan_path(ue_root)
    assert ue_tel.primary_language == "C++"
    assert "scan_profile:unreal" in ue_tel.detected_signals
    assert "Intermediate" not in ue_tel.top_level_files
    assert "Saved" not in ue_tel.top_level_files
