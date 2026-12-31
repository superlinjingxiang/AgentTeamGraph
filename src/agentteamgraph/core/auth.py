"""Pluggable authentication and RBAC boundary for multi-user team deployments."""

from __future__ import annotations

import hmac
from abc import ABC, abstractmethod
from collections.abc import Mapping
from enum import StrEnum

from pydantic import BaseModel, Field

from agentteamgraph.config.settings import AuthSettings


class Role(StrEnum):
    """Coarse-grained control-plane roles."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    APPROVER = "approver"
    ADMIN = "admin"


class AuthError(PermissionError):
    """Raised when authentication or role authorization fails."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class ActorContext(BaseModel):
    """Authenticated caller identity propagated to approval logs and runtime guards."""

    actor_id: str
    display_name: str = ""
    roles: frozenset[Role] = Field(default_factory=lambda: frozenset({Role.VIEWER}))
    auth_source: str = "local"
    tenant_id: str = "default"

    def has_role(self, role: Role) -> bool:
        return Role.ADMIN in self.roles or role in self.roles

    def has_any_role(self, roles: set[Role] | frozenset[Role] | tuple[Role, ...]) -> bool:
        if Role.ADMIN in self.roles:
            return True
        return any(r in self.roles for r in roles)

    @classmethod
    def local_default(cls) -> ActorContext:
        return cls(
            actor_id="local_operator",
            display_name="Local Operator",
            roles=frozenset({Role.ADMIN}),
            auth_source="local_noop",
        )


class BaseAuthProvider(ABC):
    """Strategy interface for authenticating HTTP/webhook callers and checking roles."""

    @abstractmethod
    def authenticate(self, headers: Mapping[str, str]) -> ActorContext:
        """Authenticate an incoming request from headers or raise AuthError(401)."""

    def authorize(
        self,
        actor: ActorContext,
        *,
        required_roles: tuple[Role, ...] = (),
    ) -> None:
        if not required_roles:
            return
        if not actor.has_any_role(required_roles):
            allowed = ", ".join(r.value for r in required_roles)
            raise AuthError(
                f"Actor `{actor.actor_id}` lacks required role ({allowed}).",
                status_code=403,
            )


class NoOpLocalAuthProvider(BaseAuthProvider):
    """Default local single-user mode granting full local operator access."""

    def authenticate(self, headers: Mapping[str, str]) -> ActorContext:
        return ActorContext.local_default()


class BearerTokenAuthProvider(BaseAuthProvider):
    """Static Bearer token authentication using constant-time comparison."""

    def __init__(self, expected_token: str) -> None:
        if not expected_token.strip():
            raise ValueError("BearerTokenAuthProvider requires a non-empty token.")
        self._expected_token = expected_token.strip()

    def authenticate(self, headers: Mapping[str, str]) -> ActorContext:
        auth_header = _get_header_ci(headers, "authorization")
        if not auth_header:
            raise AuthError("Missing Authorization header.", status_code=401)
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AuthError("Authorization header must use Bearer scheme.", status_code=401)
        if not hmac.compare_digest(token.strip(), self._expected_token):
            raise AuthError("Invalid API bearer token.", status_code=401)

        actor_id = _get_header_ci(headers, "x-atg-actor") or "api_token_admin"
        return ActorContext(
            actor_id=actor_id,
            display_name=actor_id,
            roles=frozenset({Role.ADMIN}),
            auth_source="bearer_token",
        )


class TrustedHeaderAuthProvider(BaseAuthProvider):
    """Enterprise reverse-proxy SSO provider (e.g. Feishu OAuth / corporate gateway).

    Optionally validates a shared proxy secret header so untrusted clients cannot spoof headers.
    """

    def __init__(
        self,
        *,
        user_header: str = "X-ATG-User",
        roles_header: str = "X-ATG-Roles",
        shared_secret: str | None = None,
        secret_header: str = "X-ATG-Proxy-Secret",
        default_roles: list[str] | None = None,
    ) -> None:
        self.user_header = user_header
        self.roles_header = roles_header
        self.shared_secret = shared_secret.strip() if shared_secret else None
        self.secret_header = secret_header
        self.default_roles = _parse_roles(",".join(default_roles or ["viewer"]))

    def authenticate(self, headers: Mapping[str, str]) -> ActorContext:
        if self.shared_secret:
            provided = _get_header_ci(headers, self.secret_header)
            if not provided or not hmac.compare_digest(provided.strip(), self.shared_secret):
                raise AuthError("Invalid or missing trusted proxy secret.", status_code=401)

        user_id = _get_header_ci(headers, self.user_header)
        if not user_id:
            raise AuthError(f"Missing identity header `{self.user_header}`.", status_code=401)

        raw_roles = _get_header_ci(headers, self.roles_header)
        roles = _parse_roles(raw_roles) if raw_roles else self.default_roles
        if not roles:
            roles = frozenset({Role.VIEWER})

        return ActorContext(
            actor_id=user_id.strip(),
            display_name=user_id.strip(),
            roles=roles,
            auth_source="trusted_header",
        )


def build_auth_provider(settings: AuthSettings) -> BaseAuthProvider:
    """Factory creating the active BaseAuthProvider from Layer-1 AuthSettings."""
    if settings.mode == "bearer_token":
        if not settings.api_token or not settings.api_token.strip():
            raise ValueError("ATG_AUTH_MODE=bearer_token requires ATG_API_TOKEN to be configured.")
        return BearerTokenAuthProvider(settings.api_token)
    if settings.mode == "trusted_header":
        return TrustedHeaderAuthProvider(
            user_header=settings.trusted_user_header,
            roles_header=settings.trusted_roles_header,
            shared_secret=settings.trusted_shared_secret,
            secret_header=settings.trusted_secret_header,
            default_roles=settings.default_roles,
        )
    return NoOpLocalAuthProvider()


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target and val.strip():
            return val.strip()
    return None


def _parse_roles(raw: str) -> frozenset[Role]:
    parsed: set[Role] = set()
    for chunk in raw.split(","):
        item = chunk.strip().lower()
        if not item:
            continue
        try:
            parsed.add(Role(item))
        except ValueError:
            continue
    return frozenset(parsed)


__all__ = [
    "ActorContext",
    "AuthError",
    "BaseAuthProvider",
    "BearerTokenAuthProvider",
    "NoOpLocalAuthProvider",
    "Role",
    "TrustedHeaderAuthProvider",
    "build_auth_provider",
]
