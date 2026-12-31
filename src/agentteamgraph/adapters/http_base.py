"""Shared HTTP enterprise integration base classes, retry client, and pluggable auth strategies."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time
from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

import httpx

from agentteamgraph.adapters.base import BaseWorkerAdapter
from agentteamgraph.adapters.context import (
    AdapterCategory,
    AdapterExecutionContext,
    HealthCheckResult,
)
from agentteamgraph.config.integrations import BaseIntegrationProfile
from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.core.schemas import RiskLevel, WorkOrder

ProfileT = TypeVar("ProfileT", bound=BaseIntegrationProfile)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class HttpAuthStrategy(ABC):
    """Strategy interface injecting authentication into outgoing HTTP requests."""

    @abstractmethod
    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        """Mutate `headers` and/or `body` in-place to authenticate the request."""


class NoAuthStrategy(HttpAuthStrategy):
    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        return None


class HeaderTokenAuthStrategy(HttpAuthStrategy):
    """Injects a resolved SecretRef into an arbitrary HTTP header (e.g. Authorization, PRIVATE-TOKEN)."""

    def __init__(
        self,
        header_name: str,
        token_ref: str | None,
        secrets: SecretResolver,
        *,
        prefix: str = "",
        required: bool = True,
    ) -> None:
        self.header_name = header_name
        self.token_ref = token_ref
        self.secrets = secrets
        self.prefix = prefix
        self.required = required

    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        token = self.secrets.resolve_ref(self.token_ref, required=self.required)
        if token:
            headers[self.header_name] = f"{self.prefix}{token}"


class BearerTokenAuthStrategy(HeaderTokenAuthStrategy):
    """Standard `Authorization: Bearer <token>` authentication strategy."""

    def __init__(
        self,
        token_ref: str | None,
        secrets: SecretResolver,
        *,
        required: bool = True,
    ) -> None:
        super().__init__(
            "Authorization",
            token_ref,
            secrets,
            prefix="Bearer ",
            required=required,
        )


class BasicAuthStrategy(HttpAuthStrategy):
    """HTTP Basic authentication (used by Jenkins REST API and legacy internal services)."""

    def __init__(
        self,
        user_ref: str | None,
        token_ref: str | None,
        secrets: SecretResolver,
        *,
        required: bool = True,
    ) -> None:
        self.user_ref = user_ref
        self.token_ref = token_ref
        self.secrets = secrets
        self.required = required

    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        user = self.secrets.resolve_ref(self.user_ref, required=self.required)
        token = self.secrets.resolve_ref(self.token_ref, required=self.required)
        if user and token:
            raw = f"{user}:{token}".encode()
            encoded = base64.b64encode(raw).decode("ascii")
            self.secrets.track_secret(encoded)
            headers["Authorization"] = f"Basic {encoded}"


class FeishuWebhookSignAuthStrategy(HttpAuthStrategy):
    """Injects Feishu custom bot webhook HMAC-SHA256 `timestamp` + `sign` fields into JSON body."""

    def __init__(
        self,
        secret_ref: str | None,
        secrets: SecretResolver,
    ) -> None:
        self.secret_ref = secret_ref
        self.secrets = secrets

    @staticmethod
    def compute_signature(timestamp: str, secret: str) -> str:
        string_to_sign = f"{timestamp}\n{secret}".encode()
        digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        if body is None or not self.secret_ref:
            return
        secret = self.secrets.resolve_ref(self.secret_ref, required=False)
        if not secret:
            return
        ts = str(int(time.time()))
        body["timestamp"] = ts
        body["sign"] = self.compute_signature(ts, secret)


class FeishuTenantTokenAuthStrategy(HttpAuthStrategy):
    """Acquires and caches Feishu OpenAPI `tenant_access_token` with automatic expiry refresh."""

    _token_cache: dict[tuple[str, str], tuple[str, float]] = {}

    def __init__(
        self,
        base_url: str,
        app_id_ref: str | None,
        app_secret_ref: str | None,
        secrets: SecretResolver,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.app_id_ref = app_id_ref
        self.app_secret_ref = app_secret_ref
        self.secrets = secrets

    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        app_id = self.secrets.resolve_ref(self.app_id_ref, required=True)
        app_secret = self.secrets.resolve_ref(self.app_secret_ref, required=True)
        assert app_id is not None and app_secret is not None

        cache_key = (self.base_url, app_id)
        cached = self._token_cache.get(cache_key)
        now = time.monotonic()
        if cached and cached[1] > now + 60.0:
            self.secrets.track_secret(cached[0])
            headers["Authorization"] = f"Bearer {cached[0]}"
            return

        resp = await client.post(
            f"{self.base_url}/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("code", -1) != 0 or not data.get("tenant_access_token"):
            raise RuntimeError(
                f"Feishu tenant_access_token request failed (code={data.get('code')}): "
                f"{data.get('msg', 'unknown error')}"
            )
        token = str(data["tenant_access_token"])
        expire_seconds = float(data.get("expire", 7200))
        self.secrets.track_secret(token)
        self._token_cache[cache_key] = (token, now + expire_seconds)
        headers["Authorization"] = f"Bearer {token}"


class JenkinsCrumbAuthStrategy(HttpAuthStrategy):
    """Applies Basic auth and fetches a Jenkins CSRF Crumb when enabled."""

    def __init__(
        self,
        base_url: str,
        basic_auth: BasicAuthStrategy,
        *,
        use_crumb: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.basic_auth = basic_auth
        self.use_crumb = use_crumb

    async def apply(
        self,
        *,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        await self.basic_auth.apply(client=client, headers=headers, body=body)
        if not self.use_crumb:
            return
        resp = await client.get(
            f"{self.base_url}/crumbIssuer/api/json",
            headers=dict(headers),
        )
        if resp.status_code == 200:
            data = resp.json()
            field_name = data.get("crumbRequestField")
            crumb_value = data.get("crumb")
            if field_name and crumb_value:
                headers[str(field_name)] = str(crumb_value)


class BaseHttpIntegrationAdapter(BaseWorkerAdapter, Generic[ProfileT]):
    """Shared base class for HTTP/REST enterprise integration adapters.

    Provides isolated Layer-2 profile resolution, allowlist enforcement, managed `httpx.AsyncClient`
    construction, transient retry with bounded backoff, and pluggable auth strategies.
    """

    profile_kind: str
    profile_cls: type[ProfileT]

    def _resolve_profile(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> ProfileT | None:
        profile_id = (work_order.integration_profile_id or "").strip() or str(
            work_order.payload.get("profile_id") or ""
        ).strip()
        if profile_id:
            return ctx.integrations.get_typed(profile_id, self.profile_cls)
        return ctx.integrations.first_of_kind(self.profile_cls)

    def _validate_profile_exists(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> tuple[ProfileT | None, list[str]]:
        profile = self._resolve_profile(work_order, ctx)
        if profile is None:
            requested = (
                work_order.integration_profile_id
                or str(work_order.payload.get("profile_id") or "")
                or f"<default:{self.profile_kind}>"
            )
            return None, [
                f"Integration profile `{requested}` (kind=`{self.profile_kind}`) is not configured "
                "in `.local/integrations.yaml`."
            ]
        if not profile.enabled:
            return profile, [f"Integration profile `{profile.id}` is disabled."]
        return profile, []

    @staticmethod
    def _check_allowlist(
        target: str,
        allowed: list[str],
        *,
        label: str,
        require_non_empty: bool = False,
    ) -> list[str]:
        cleaned = target.strip()
        if not cleaned:
            return [f"Missing required {label}."]
        if require_non_empty and not allowed:
            return [f"No allowlisted {label}s configured; fail-closed policy rejects `{cleaned}`."]
        if allowed and cleaned not in allowed:
            return [
                f"{label.capitalize()} `{cleaned}` is not in the configured allowlist ({allowed})."
            ]
        return []

    def _create_http_client(
        self,
        profile: ProfileT,
        ctx: AdapterExecutionContext,
    ) -> httpx.AsyncClient:
        timeout = float(
            profile.timeout_seconds or ctx.settings.execution.default_http_timeout_seconds
        )
        return httpx.AsyncClient(
            timeout=timeout,
            verify=profile.verify_ssl,
            headers={"User-Agent": "AgentTeamGraph/0.4"},
            follow_redirects=False,
        )

    async def _request_with_retry(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        ctx: AdapterExecutionContext,
        auth: HttpAuthStrategy | None = None,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        max_retries: int | None = None,
    ) -> httpx.Response:
        req_headers = dict(headers or {})
        req_json = dict(json_body) if json_body is not None else None
        if auth is not None:
            await auth.apply(client=client, headers=req_headers, body=req_json)

        retries = ctx.settings.execution.http_max_retries if max_retries is None else max_retries
        # Only retry idempotent GET/HEAD or explicit 429/503 responses
        can_retry = method.upper() in {"GET", "HEAD"}

        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                resp = await client.request(
                    method.upper(),
                    url,
                    headers=req_headers,
                    params=params,
                    json=req_json,
                    data=data,
                )
                if (
                    attempt < retries
                    and resp.status_code in _RETRYABLE_STATUS_CODES
                    and (can_retry or resp.status_code == 429)
                ):
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                    continue
                return resp
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < retries and can_retry:
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                    continue
                raise

        assert last_exc is not None
        raise last_exc

    async def health_check(
        self,
        ctx: AdapterExecutionContext,
        *,
        profile_id: str | None = None,
    ) -> HealthCheckResult:
        """Verify profile configuration and SecretRef resolvability without exposing raw secrets."""
        profile = (
            ctx.integrations.get_typed(profile_id, self.profile_cls)
            if profile_id
            else ctx.integrations.first_of_kind(self.profile_cls)
        )
        if profile is None:
            return HealthCheckResult(
                healthy=False,
                adapter_type=self.adapter_type,
                profile_id=profile_id,
                summary=(
                    f"Integration profile `{profile_id or self.profile_kind}` "
                    f"(kind=`{self.profile_kind}`) is not configured."
                ),
            )
        if not profile.enabled:
            return HealthCheckResult(
                healthy=False,
                adapter_type=self.adapter_type,
                profile_id=profile.id,
                summary=f"Integration profile `{profile.id}` is disabled.",
            )

        required_refs: list[str] = list(self._required_secret_ref_fields(profile))
        missing_refs: list[str] = []
        resolved_refs: list[str] = []
        for field_name in required_refs:
            ref_val = getattr(profile, field_name, None)
            if ref_val and ctx.secrets.resolve_ref(str(ref_val), required=False):
                resolved_refs.append(field_name)
            else:
                missing_refs.append(field_name)

        healthy = len(missing_refs) == 0
        summary = (
            f"Profile `{profile.id}` ({self.profile_kind}) ready."
            if healthy
            else f"Profile `{profile.id}` missing resolvable secret ref(s): {missing_refs}."
        )
        return HealthCheckResult(
            healthy=healthy,
            adapter_type=self.adapter_type,
            profile_id=profile.id,
            summary=summary,
            details={
                "resolved_ref_fields": resolved_refs,
                "missing_ref_fields": missing_refs,
            },
        )

    @staticmethod
    def _required_secret_ref_fields(profile: ProfileT) -> tuple[str, ...]:
        """Return profile attribute names that must resolve cleanly for live calls."""
        mode = getattr(profile, "mode", None)
        if profile.kind == "feishu":
            if mode == "cli":
                return ()
            return ("webhook_url_ref",) if mode == "webhook" else ("app_id_ref", "app_secret_ref")
        if profile.kind == "gitlab":
            return ("token_ref",)
        if profile.kind == "jenkins":
            return ("user_ref", "token_ref")
        return ()


class BaseNotificationAdapter(BaseHttpIntegrationAdapter[ProfileT], Generic[ProfileT]):
    """Intermediate base class for enterprise messaging & HITL approval card channels."""

    category = AdapterCategory.NOTIFICATION
    default_risk_level = RiskLevel.WRITE_LOW
    supported_actions: tuple[str, ...] = ("send_message", "send_approval_card")


class BaseScmAdapter(BaseHttpIntegrationAdapter[ProfileT], Generic[ProfileT]):
    """Intermediate base class for Source Control Management platforms (GitHub / GitLab)."""

    category = AdapterCategory.SCM
    default_risk_level = RiskLevel.WRITE_LOW


class BaseCiAdapter(BaseHttpIntegrationAdapter[ProfileT], Generic[ProfileT]):
    """Intermediate base class for CI/CD build and test pipeline systems (Jenkins / etc.)."""

    category = AdapterCategory.CI_CD
    default_risk_level = RiskLevel.WRITE_HIGH
    supported_actions: tuple[str, ...] = ("trigger_build", "get_build_status")


__all__ = [
    "BaseCiAdapter",
    "BaseHttpIntegrationAdapter",
    "BaseNotificationAdapter",
    "BaseScmAdapter",
    "BasicAuthStrategy",
    "BearerTokenAuthStrategy",
    "FeishuTenantTokenAuthStrategy",
    "FeishuWebhookSignAuthStrategy",
    "HeaderTokenAuthStrategy",
    "HttpAuthStrategy",
    "JenkinsCrumbAuthStrategy",
    "NoAuthStrategy",
]
