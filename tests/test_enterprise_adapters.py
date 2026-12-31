"""Tests for Feishu, GitLab, Jenkins enterprise adapters and InboundApprovalGateway."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from agentteamgraph.adapters.context import AdapterExecutionContext
from agentteamgraph.adapters.feishu import FeishuAdapter
from agentteamgraph.adapters.gitlab import GitLabAdapter
from agentteamgraph.adapters.http_base import FeishuTenantTokenAuthStrategy
from agentteamgraph.adapters.jenkins import JenkinsAdapter
from agentteamgraph.adapters.registry import AdapterRegistry
from agentteamgraph.config.integrations import (
    FeishuIntegrationProfile,
    GitLabIntegrationProfile,
    IntegrationRegistry,
    JenkinsIntegrationProfile,
)
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.config.settings import RuntimeSettings
from agentteamgraph.core.schemas import AdapterType, RiskLevel, WorkOrder, WorkOrderStatus
from agentteamgraph.server.app import create_app


@pytest.mark.asyncio
@respx.mock
async def test_feishu_webhook_and_app_modes(tmp_path: Path) -> None:
    FeishuTenantTokenAuthStrategy._token_cache.clear()

    webhook_profile = FeishuIntegrationProfile(
        id="feishu_hook",
        mode="webhook",
        webhook_url_ref="env:TEST_FEISHU_WEBHOOK",
        webhook_secret_ref="env:TEST_FEISHU_SECRET",
    )
    app_profile = FeishuIntegrationProfile(
        id="feishu_app",
        mode="app",
        base_url="https://open.feishu.cn",
        app_id_ref="env:TEST_FEISHU_APP_ID",
        app_secret_ref="env:TEST_FEISHU_APP_SECRET",
        default_receive_id="oc_allowed_group",
        allowed_receive_ids=["oc_allowed_group"],
    )
    secrets = SecretResolver(
        environ={
            "TEST_FEISHU_WEBHOOK": "https://open.feishu.cn/open-apis/bot/v2/hook/mock-hook-123",
            "TEST_FEISHU_SECRET": "hook_secret_xyz",
            "TEST_FEISHU_APP_ID": "cli_test_app",
            "TEST_FEISHU_APP_SECRET": "app_secret_xyz",
        }
    )
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=False,
        integrations=IntegrationRegistry([webhook_profile, app_profile]),
        secrets=secrets,
    )
    adapter = FeishuAdapter()

    # 1. Webhook mode with HMAC signature
    hook_route = respx.post("https://open.feishu.cn/open-apis/bot/v2/hook/mock-hook-123").mock(
        return_value=httpx.Response(200, json={"code": 0, "msg": "success"})
    )
    wo_card = WorkOrder(
        track_id="qa",
        repo_name="demo-game-project",
        title="Approve QA Smoke Dispatch",
        objective="Notify QA lead to approve nightly stress run.",
        adapter_type=AdapterType.FEISHU,
        risk_level=RiskLevel.WRITE_LOW,
        integration_profile_id="feishu_hook",
        payload={"action": "send_approval_card", "thread_id": "thread_abc"},
    )
    res_hook = await adapter.execute(wo_card, ctx)
    assert res_hook.status == WorkOrderStatus.EXECUTED
    assert hook_route.called
    sent_json = json.loads(hook_route.calls[0].request.content.decode("utf-8"))
    assert sent_json["msg_type"] == "interactive"
    assert "timestamp" in sent_json and "sign" in sent_json
    assert "hook_secret_xyz" not in res_hook.summary

    # 2. App mode allowlist rejection
    wo_bad_chat = WorkOrder(
        track_id="qa",
        repo_name="demo-game-project",
        title="Wrong chat",
        objective="Send to unauthorized chat",
        adapter_type=AdapterType.FEISHU,
        integration_profile_id="feishu_app",
        payload={"action": "send_message", "receive_id": "oc_unauthorized"},
    )
    res_bad = await adapter.execute(wo_bad_chat, ctx)
    assert res_bad.status == WorkOrderStatus.FAILED
    assert "allowed_receive_ids" in res_bad.summary

    # 3. App mode acquires tenant_access_token & posts message
    respx.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "tenant_access_token": "t-live-token-999", "expire": 7200},
        )
    )
    msg_route = respx.post("https://open.feishu.cn/open-apis/im/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"message_id": "om_12345"}},
        )
    )
    wo_app = WorkOrder(
        track_id="qa",
        repo_name="demo-game-project",
        title="Nightly Summary",
        objective="All checks green.",
        adapter_type=AdapterType.FEISHU,
        integration_profile_id="feishu_app",
        payload={"action": "send_message", "message": "Smoke passed 100%."},
    )
    res_app = await adapter.execute(wo_app, ctx)
    assert res_app.status == WorkOrderStatus.EXECUTED
    assert "om_12345" in res_app.summary
    assert msg_route.calls[0].request.headers["authorization"] == "Bearer t-live-token-999"


@pytest.mark.asyncio
@respx.mock
async def test_gitlab_adapter_allowlist_and_actions(tmp_path: Path) -> None:
    profile = GitLabIntegrationProfile(
        id="gitlab_corp",
        base_url="https://gitlab.internal.example.com",
        token_ref="env:TEST_GITLAB_TOKEN",
        allowed_projects=["game/server"],
    )
    secrets = SecretResolver(environ={"TEST_GITLAB_TOKEN": "glpat_super_secret_token"})
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=False,
        integrations=IntegrationRegistry([profile]),
        secrets=secrets,
    )
    adapter = GitLabAdapter()

    # Unauthorized project blocked
    wo_denied = WorkOrder(
        track_id="eng",
        repo_name="finance/payroll",
        title="Open issue",
        objective="Test allowlist",
        adapter_type=AdapterType.GITLAB,
        integration_profile_id="gitlab_corp",
        payload={"action": "create_issue"},
    )
    res_denied = await adapter.execute(wo_denied, ctx)
    assert res_denied.status == WorkOrderStatus.FAILED
    assert "allowlist" in res_denied.summary.lower()

    # trigger_pipeline requires WRITE_HIGH
    wo_low_risk_pipe = WorkOrder(
        track_id="eng",
        repo_name="game/server",
        title="Trigger CI",
        objective="Run pipeline",
        adapter_type=AdapterType.GITLAB,
        risk_level=RiskLevel.WRITE_LOW,
        integration_profile_id="gitlab_corp",
        payload={"action": "trigger_pipeline", "ref": "main"},
    )
    assert any("write_high" in e for e in adapter.validate(wo_low_risk_pipe, ctx))

    # comment_mr live call
    mr_route = respx.post(
        "https://gitlab.internal.example.com/api/v4/projects/game%2Fserver/merge_requests/42/notes"
    ).mock(
        return_value=httpx.Response(
            201,
            json={
                "id": 888,
                "body": "LGTM",
                "web_url": "https://gitlab.internal.example.com/note/888",
            },
        )
    )
    wo_mr = WorkOrder(
        track_id="eng",
        repo_name="game/server",
        title="Post MR review",
        objective="Summarize architecture review",
        adapter_type=AdapterType.GITLAB,
        risk_level=RiskLevel.WRITE_LOW,
        integration_profile_id="gitlab_corp",
        payload={"action": "comment_mr", "mr_iid": 42, "body": "Audit passed."},
    )
    res_mr = await adapter.execute(wo_mr, ctx)
    assert res_mr.status == WorkOrderStatus.EXECUTED
    assert mr_route.calls[0].request.headers["private-token"] == "glpat_super_secret_token"
    assert "glpat_super_secret_token" not in res_mr.output_excerpt


@pytest.mark.asyncio
@respx.mock
async def test_jenkins_adapter_allowlist_crumb_and_status(tmp_path: Path) -> None:
    profile = JenkinsIntegrationProfile(
        id="jenkins_ci",
        base_url="https://jenkins.internal.example.com",
        user_ref="env:TEST_JENKINS_USER",
        token_ref="env:TEST_JENKINS_TOKEN",
        allowed_jobs=["game/client-perf-build"],
        use_crumb=True,
    )
    secrets = SecretResolver(
        environ={"TEST_JENKINS_USER": "ci_bot", "TEST_JENKINS_TOKEN": "jtk_secret_456"}
    )
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=False,
        integrations=IntegrationRegistry([profile]),
        secrets=secrets,
    )
    adapter = JenkinsAdapter()

    # Path traversal or unlisted job fails validation
    wo_traversal = WorkOrder(
        track_id="ci",
        repo_name="game",
        title="Traversal test",
        objective="Invalid job",
        adapter_type=AdapterType.JENKINS,
        risk_level=RiskLevel.WRITE_HIGH,
        integration_profile_id="jenkins_ci",
        payload={"action": "trigger_build", "job_name": "../admin/wipe"},
    )
    assert adapter.validate(wo_traversal, ctx)

    # Trigger build with Crumb
    respx.get("https://jenkins.internal.example.com/crumbIssuer/api/json").mock(
        return_value=httpx.Response(
            200,
            json={"crumbRequestField": "Jenkins-Crumb", "crumb": "crumb_val_123"},
        )
    )
    build_route = respx.post(
        "https://jenkins.internal.example.com/job/game/job/client-perf-build/buildWithParameters"
    ).mock(
        return_value=httpx.Response(
            201,
            headers={"Location": "https://jenkins.internal.example.com/queue/item/77/"},
        )
    )
    wo_build = WorkOrder(
        track_id="ci",
        repo_name="game",
        title="Build client perf package",
        objective="Trigger client perf build",
        adapter_type=AdapterType.JENKINS,
        risk_level=RiskLevel.WRITE_HIGH,
        integration_profile_id="jenkins_ci",
        payload={
            "action": "trigger_build",
            "job_name": "game/client-perf-build",
            "parameters": {"BRANCH": "main", "PROFILE": "perf"},
        },
    )
    res_build = await adapter.execute(wo_build, ctx)
    assert res_build.status == WorkOrderStatus.EXECUTED
    assert res_build.external_url == "https://jenkins.internal.example.com/queue/item/77/"
    assert build_route.calls[0].request.headers["jenkins-crumb"] == "crumb_val_123"
    assert build_route.calls[0].request.headers["authorization"].startswith("Basic ")

    # Status query
    respx.get(
        "https://jenkins.internal.example.com/job/game/job/client-perf-build/lastBuild/api/json"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "number": 105,
                "building": False,
                "result": "SUCCESS",
                "duration": 42000,
                "url": "https://jenkins.internal.example.com/job/game/job/client-perf-build/105/",
            },
        )
    )
    wo_status = WorkOrder(
        track_id="ci",
        repo_name="game",
        title="Check build status",
        objective="Read last build result",
        adapter_type=AdapterType.JENKINS,
        risk_level=RiskLevel.READ_ONLY,
        integration_profile_id="jenkins_ci",
        payload={"action": "get_build_status", "job_name": "game/client-perf-build"},
    )
    res_status = await adapter.execute(wo_status, ctx)
    assert res_status.status == WorkOrderStatus.EXECUTED
    assert "SUCCESS" in res_status.summary

    # All enterprise adapters registered in AdapterRegistry
    reg = AdapterRegistry()
    assert AdapterType.FEISHU in reg.list_adapter_types()
    assert AdapterType.GITLAB in reg.list_adapter_types()
    assert AdapterType.JENKINS in reg.list_adapter_types()


def test_feishu_inbound_approval_webhook_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_FEISHU_VERIFY_TOKEN", "verify_tok_abc")
    feishu_prof = FeishuIntegrationProfile(
        id="feishu_main",
        mode="webhook",
        webhook_url_ref="env:TEST_FEISHU_WEBHOOK",
        verification_token_ref="env:TEST_FEISHU_VERIFY_TOKEN",
    )
    settings = RuntimeSettings(atg_mode="demo", atg_data_dir=str(tmp_path / ".local"))
    app = create_app(
        demo=True,
        root_dir=tmp_path,
        settings=settings,
        integrations=IntegrationRegistry([feishu_prof]),
    )

    with TestClient(app) as client:
        # 1. URL challenge verification
        ch_ok = client.post(
            "/api/webhooks/feishu/card-action",
            json={
                "type": "url_verification",
                "token": "verify_tok_abc",
                "challenge": "challenge_xyz",
            },
        )
        assert ch_ok.status_code == 200
        assert ch_ok.json() == {"challenge": "challenge_xyz"}

        # 2. Bad token rejected with 401
        ch_bad = client.post(
            "/api/webhooks/feishu/card-action",
            json={"type": "url_verification", "token": "wrong", "challenge": "challenge_xyz"},
        )
        assert ch_bad.status_code == 401

        # 3. Start CEO demo plan (pauses at HITL interrupt)
        plan_res = client.post("/api/runs/plan", json={"dry_run": True})
        assert plan_res.status_code == 200
        thread_id = plan_res.json()["thread_id"]

        # 4. Approve via Feishu card callback
        callback_body = {
            "header": {"event_id": "evt_card_1001", "token": "verify_tok_abc"},
            "event": {
                "operator": {"open_id": "ou_reviewer_lin"},
                "action": {
                    "value": {
                        "thread_id": thread_id,
                        "mode": "approve_all",
                    }
                },
            },
        }
        res_resume = client.post("/api/webhooks/feishu/card-action", json=callback_body)
        assert res_resume.status_code == 200
        body = res_resume.json()
        assert body["status"] == "resumed"
        assert body["actor_id"] == "ou_reviewer_lin"
        assert body["result"]["status"] == "completed"

        # 5. Replay of same event_id is idempotently ignored
        res_dup = client.post("/api/webhooks/feishu/card-action", json=callback_body)
        assert res_dup.status_code == 200
        assert res_dup.json()["status"] == "duplicate_ignored"


@pytest.mark.asyncio
async def test_feishu_cli_mode_validation_health_check_and_ok_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agentteamgraph.adapters.feishu as feishu_mod
    from agentteamgraph.adapters.subprocess_base import BaseSubprocessAdapter, ProcessRunResult

    profile = FeishuIntegrationProfile(
        id="feishu_cli",
        mode="cli",
        cli_binary="lark-cli",
        cli_identity="bot",
        default_receive_id_type="open_id",
        default_receive_id="ou_allowed_user",
        allowed_receive_ids=["ou_allowed_user"],
    )
    ctx = AdapterExecutionContext(
        artifacts_dir=tmp_path,
        dry_run=False,
        integrations=IntegrationRegistry([profile]),
    )
    adapter = FeishuAdapter()

    monkeypatch.setattr(feishu_mod.shutil, "which", lambda _name: "/usr/local/bin/lark-cli")

    calls: list[tuple[list[str], bytes | None]] = []

    async def _fake_run(
        executable: str,
        args: list[str],
        *,
        cwd: str | Path | None = None,
        timeout_seconds: int = 120,
        input_data: bytes | None = None,
        artifacts_dir: Path | None = None,
        log_subdir: str = "tool_logs",
        log_filename: str | None = None,
    ) -> ProcessRunResult:
        calls.append((args, input_data))
        if args[:2] == ["auth", "status"]:
            return ProcessRunResult(
                returncode=0,
                stdout=json.dumps(
                    {
                        "brand": "feishu",
                        "identities": {
                            "bot": {"available": True},
                            "user": {"available": True, "scope": "secret_scope_should_not_leak"},
                        },
                    }
                ),
            )
        if "--dry-run" in args:
            return ProcessRunResult(
                returncode=0,
                stdout=json.dumps({"ok": True, "identity": "bot", "dry_run": True, "data": {}}),
            )
        # First live call returns legacy `code: 0` WITHOUT `ok: true` -> MUST fail!
        if input_data and b"bad-envelope" in input_data:
            return ProcessRunResult(
                returncode=0,
                stdout=json.dumps({"code": 0, "msg": "legacy-not-ok"}),
            )
        return ProcessRunResult(
            returncode=0,
            stdout=json.dumps(
                {"ok": True, "identity": "bot", "data": {"message_id": "om_cli_999"}}
            ),
        )

    monkeypatch.setattr(BaseSubprocessAdapter, "_run_subprocess", staticmethod(_fake_run))

    # 1. Health check succeeds without leaking scopes
    hc = await adapter.health_check(ctx, profile_id="feishu_cli")
    assert hc.healthy is True
    assert "secret_scope_should_not_leak" not in json.dumps(hc.model_dump())

    # 2. Allowlist blocks unauthorized receive_id
    wo_bad_user = WorkOrder(
        track_id="qa",
        repo_name="demo",
        title="Blocked DM",
        objective="Should fail allowlist",
        adapter_type=AdapterType.FEISHU,
        integration_profile_id="feishu_cli",
        payload={"action": "send_message", "receive_id": "ou_other"},
    )
    res_blocked = await adapter.execute(wo_bad_user, ctx)
    assert res_blocked.status == WorkOrderStatus.FAILED
    assert "allowed_receive_ids" in res_blocked.summary

    # 3. Dry-run passes `--dry-run` + stdin `--markdown -` + `--as bot`
    wo_ok = WorkOrder(
        track_id="qa",
        repo_name="demo",
        title="CLI Smoke",
        objective="Test CLI dry-run",
        adapter_type=AdapterType.FEISHU,
        integration_profile_id="feishu_cli",
        payload={"action": "send_message", "message": "Hello from ATG"},
    )
    res_dry = await adapter.execute(wo_ok, ctx.model_copy(update={"dry_run": True}))
    assert res_dry.status == WorkOrderStatus.EXECUTED
    assert res_dry.dry_run is True
    dry_args, dry_stdin = calls[-1]
    assert "--dry-run" in dry_args
    assert "--as" in dry_args and "bot" in dry_args
    assert "--markdown" in dry_args and "-" in dry_args
    assert dry_stdin == b"Hello from ATG"

    # 4. Exit 0 with `code: 0` (missing `ok: true`) MUST be treated as FAILED
    wo_legacy = WorkOrder(
        track_id="qa",
        repo_name="demo",
        title="Bad Envelope",
        objective="Verify strict ok==true check",
        adapter_type=AdapterType.FEISHU,
        integration_profile_id="feishu_cli",
        payload={"action": "send_message", "message": "bad-envelope"},
    )
    res_legacy = await adapter.execute(wo_legacy, ctx)
    assert res_legacy.status == WorkOrderStatus.FAILED

    # 5. Live call with `ok: true` succeeds and captures message_id
    res_live = await adapter.execute(wo_ok, ctx)
    assert res_live.status == WorkOrderStatus.EXECUTED
    assert "om_cli_999" in res_live.summary
