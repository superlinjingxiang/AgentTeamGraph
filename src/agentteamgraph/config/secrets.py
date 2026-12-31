"""Isolated secret reference and redaction layer (never serialize secrets into mission state)."""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_ENV_TEMPLATE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "authorization",
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "api-key",
    "private_key",
    "private-token",
    "cookie",
    "credential",
    "webhook_url",
)


class SecretResolutionError(ValueError):
    """Raised when a configured SecretRef cannot be resolved safely."""


class BaseSecretProvider(ABC):
    """Extensible strategy for resolving secrets from env, files, or external KMS/Vault."""

    scheme: str

    @abstractmethod
    def resolve(self, key: str) -> str | None:
        """Return secret string or None when not configured."""


class EnvSecretProvider(BaseSecretProvider):
    """Resolves `env:VAR_NAME` references from process environment variables."""

    scheme = "env"

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = environ if environ is not None else os.environ

    def resolve(self, key: str) -> str | None:
        cleaned = key.strip()
        if not cleaned:
            return None
        val = self._environ.get(cleaned)
        if val is None or not val.strip():
            return None
        return val.strip()


class FileSecretProvider(BaseSecretProvider):
    """Resolves `file:/path/to/secret` references (e.g. Docker / Kubernetes mounted secrets)."""

    scheme = "file"

    def resolve(self, key: str) -> str | None:
        cleaned = key.strip()
        if not cleaned:
            return None
        path = Path(cleaned).expanduser()
        if not path.is_file():
            return None
        val = path.read_text(encoding="utf-8").strip()
        return val or None


class SecretResolver:
    """Centralized secret resolution and output redaction boundary.

    Supports:
    - `env:VAR_NAME` (recommended)
    - `file:/path/to/secret`
    - `${VAR_NAME}` interpolation inside strings (e.g. HTTP headers)
    - Optional fallback to bare env var names for ergonomic env-only fields (e.g. `GITLAB_TOKEN`)
    """

    def __init__(
        self,
        *,
        providers: list[BaseSecretProvider] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        default_providers: list[BaseSecretProvider] = [
            EnvSecretProvider(environ=environ),
            FileSecretProvider(),
        ]
        self._providers: dict[str, BaseSecretProvider] = {
            p.scheme: p for p in (providers if providers is not None else default_providers)
        }
        self._environ = environ if environ is not None else os.environ
        self._tracked_secrets: set[str] = set()

    def register_provider(self, provider: BaseSecretProvider) -> None:
        """Register an additional secret provider (e.g. Vault / AWS Secrets Manager)."""
        self._providers[provider.scheme] = provider

    def track_secret(self, value: str | None) -> None:
        """Register a resolved secret value so `redact_text` masks it everywhere."""
        if value and len(value) >= 4:
            self._tracked_secrets.add(value)

    def resolve_ref(
        self,
        ref: str | None,
        *,
        required: bool = False,
        allow_bare_env_name: bool = True,
    ) -> str | None:
        """Resolve a SecretRef string without exposing raw values in error messages."""
        if ref is None or not ref.strip():
            if required:
                raise SecretResolutionError("Missing required secret reference.")
            return None

        raw = ref.strip()

        # Scheme-based reference: `env:FOO` or `file:/run/secrets/foo`
        if ":" in raw and not raw.startswith(("http://", "https://")):
            scheme, _, key = raw.partition(":")
            provider = self._providers.get(scheme.lower())
            if provider is not None:
                value = provider.resolve(key)
                if value is None:
                    if required:
                        raise SecretResolutionError(
                            f"Secret reference `{scheme}:{key}` could not be resolved."
                        )
                    return None
                self.track_secret(value)
                return value

        # `${VAR}` template expression
        if "${" in raw:
            expanded = self.expand_template(raw, required=required)
            self.track_secret(expanded)
            return expanded

        # Ergonomic bare environment variable name (e.g. `GITHUB_TOKEN`, `GITLAB_TOKEN`)
        if allow_bare_env_name and re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", raw):
            env_provider = self._providers.get("env")
            value = env_provider.resolve(raw) if env_provider else self._environ.get(raw)
            if value is None or not value.strip():
                if required:
                    raise SecretResolutionError(
                        f"Environment variable `{raw}` is not set for secret reference."
                    )
                return None
            cleaned = value.strip()
            self.track_secret(cleaned)
            return cleaned

        # Literal fallback (e.g. explicitly provided URL or test fixture)
        self.track_secret(raw)
        return raw

    def expand_template(self, template: str, *, required: bool = False) -> str:
        """Expand `${ENV_VAR}` placeholders using the env provider."""
        env_provider = self._providers.get("env")

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            val = env_provider.resolve(var_name) if env_provider else self._environ.get(var_name)
            if val is None or not val.strip():
                if required:
                    raise SecretResolutionError(
                        f"Required environment variable `${{{var_name}}}` is not set."
                    )
                return ""
            cleaned = val.strip()
            self.track_secret(cleaned)
            return cleaned

        return _ENV_TEMPLATE_RE.sub(_replace, template)

    def resolve_headers(
        self,
        headers: Mapping[str, str],
        *,
        bearer_token_ref: str | None = None,
        required: bool = False,
    ) -> dict[str, str]:
        """Resolve header templates and optional Bearer token into concrete HTTP headers."""
        resolved: dict[str, str] = {}
        for key, value in headers.items():
            expanded = self.expand_template(str(value), required=required)
            if _is_sensitive_key(key):
                self.track_secret(expanded)
            resolved[str(key)] = expanded

        if bearer_token_ref:
            token = self.resolve_ref(bearer_token_ref, required=required)
            if token and not any(k.lower() == "authorization" for k in resolved):
                resolved["Authorization"] = f"Bearer {token}"
        return resolved

    def redact_text(self, text: str) -> str:
        """Scrub all tracked secret values from text (previews, logs, dispatch excerpts)."""
        if not text or not self._tracked_secrets:
            return text
        redacted = text
        # Replace longest secrets first to avoid partial leakage
        for secret in sorted(self._tracked_secrets, key=len, reverse=True):
            if secret in redacted:
                redacted = redacted.replace(secret, "***REDACTED***")
        return redacted

    def redact_mapping(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """Return a deep-copied dict with sensitive keys and tracked secret values masked."""
        out: dict[str, Any] = {}
        for key, val in data.items():
            key_str = str(key)
            if _is_sensitive_key(key_str):
                out[key_str] = "***REDACTED***" if val else ""
            elif isinstance(val, Mapping):
                out[key_str] = self.redact_mapping(val)
            elif isinstance(val, list):
                out[key_str] = [
                    self.redact_mapping(item)
                    if isinstance(item, Mapping)
                    else self.redact_text(item)
                    if isinstance(item, str)
                    else item
                    for item in val
                ]
            elif isinstance(val, str):
                out[key_str] = self.redact_text(val)
            else:
                out[key_str] = val
        return out


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().strip()
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


__all__ = [
    "BaseSecretProvider",
    "EnvSecretProvider",
    "FileSecretProvider",
    "SecretResolutionError",
    "SecretResolver",
]
