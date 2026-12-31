"""Layer-1 Infrastructure Runtime Settings composed by domain (Storage / LLM / Auth / Execution)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentteamgraph.core.schemas import PortfolioConfig


def find_project_root() -> Path:
    """Locate the AgentTeamGraph repository root."""
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").exists() and (cwd / "src" / "agentteamgraph").exists():
        return cwd
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return cwd


def normalize_postgres_dsn(dsn: str) -> str:
    """Normalize SQLAlchemy-style `postgresql+psycopg://` URLs into native `postgresql://` DSNs."""
    cleaned = dsn.strip()
    if cleaned.startswith("postgresql+psycopg://"):
        return "postgresql://" + cleaned[len("postgresql+psycopg://") :]
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://") :]
    return cleaned


class StorageSettings(BaseModel):
    """Database and checkpointer persistence settings (SQLite local vs PostgreSQL production)."""

    database_url: str | None = None
    checkpoint_database_url: str | None = None
    pool_min_size: int = Field(default=1, ge=1, le=50)
    pool_max_size: int = Field(default=10, ge=1, le=100)

    @property
    def use_postgres(self) -> bool:
        return bool(
            self.database_url
            and self.database_url.strip().startswith(("postgres://", "postgresql"))
        )

    @property
    def use_postgres_checkpointer(self) -> bool:
        target = self.checkpoint_database_url or self.database_url
        return bool(target and target.strip().startswith(("postgres://", "postgresql")))

    def normalized_database_url(self) -> str | None:
        if not self.database_url or not self.database_url.strip():
            return None
        return normalize_postgres_dsn(self.database_url)

    def normalized_checkpoint_database_url(self) -> str | None:
        target = self.checkpoint_database_url or self.database_url
        if not target or not target.strip():
            return None
        return normalize_postgres_dsn(target)


class LlmSettings(BaseModel):
    """LLM model tier routing and API credentials."""

    fast_model: str = "openai:gpt-4o-mini"
    reasoning_model: str = "openai:gpt-4o"
    worker_model: str = "openai:gpt-4o-mini"
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None

    def has_live_key(self) -> bool:
        return bool(
            (self.openai_api_key and self.openai_api_key.strip())
            or (self.anthropic_api_key and self.anthropic_api_key.strip())
            or (self.google_api_key and self.google_api_key.strip())
        )


class AuthSettings(BaseModel):
    """Optional API authentication and RBAC settings (disabled by default for local dev)."""

    mode: Literal["none", "bearer_token", "trusted_header"] = "none"
    api_token: str | None = None
    trusted_user_header: str = "X-ATG-User"
    trusted_roles_header: str = "X-ATG-Roles"
    trusted_shared_secret: str | None = None
    trusted_secret_header: str = "X-ATG-Proxy-Secret"
    default_roles: list[str] = Field(default_factory=lambda: ["viewer"])


class ExecutionSettings(BaseModel):
    """Global execution budgets, subprocess timeouts, and HTTP adapter defaults."""

    default_cli_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    max_cli_timeout_seconds: int = Field(default=3600, ge=60, le=7200)
    default_http_timeout_seconds: int = Field(default=30, ge=5, le=300)
    http_max_retries: int = Field(default=2, ge=0, le=5)


class ObserverSettings(BaseModel):
    """Read-only live session observation settings for external IDE/CLI agent transcripts."""

    antigravity_brain_dir: str | None = None
    codex_sessions_dir: str | None = None
    active_window_seconds: int = Field(default=120, ge=15, le=3600)
    max_sessions: int = Field(default=30, ge=1, le=200)

    def resolve_antigravity_brain_dir(self, *, demo: bool = False) -> Path | None:
        if self.antigravity_brain_dir and self.antigravity_brain_dir.strip():
            return Path(self.antigravity_brain_dir.strip()).expanduser()
        if demo:
            return None
        candidate = Path.home() / ".gemini" / "antigravity" / "brain"
        return candidate if candidate.is_dir() else None

    def resolve_codex_sessions_dir(self, *, demo: bool = False) -> Path | None:
        if self.codex_sessions_dir and self.codex_sessions_dir.strip():
            return Path(self.codex_sessions_dir.strip()).expanduser()
        if demo:
            return None
        candidate = Path.home() / ".codex" / "sessions"
        return candidate if candidate.is_dir() else None


class RuntimeSettings(BaseSettings):
    """Top-level L1 infrastructure settings loaded from environment / `.env`.

    Preserves all flat `ATG_*` environment variables for full backward compatibility while
    exposing cleanly isolated domain views via `.storage`, `.llm`, `.auth`, and `.execution`.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core runtime & paths
    atg_mode: Literal["auto", "live", "demo"] = Field(default="auto")
    atg_portfolio_path: str = Field(default=".local/portfolio.yaml")
    atg_integrations_path: str = Field(default=".local/integrations.yaml")
    atg_data_dir: str = Field(default=".local")

    # Storage (SQLite default; PostgreSQL when ATG_DATABASE_URL is configured)
    atg_database_url: str | None = Field(default=None)
    atg_checkpoint_database_url: str | None = Field(default=None)
    atg_db_pool_min_size: int = Field(default=1, ge=1, le=50)
    atg_db_pool_max_size: int = Field(default=10, ge=1, le=100)

    # Auth / RBAC boundary
    atg_auth_mode: Literal["none", "bearer_token", "trusted_header"] = Field(default="none")
    atg_api_token: str | None = Field(default=None)
    atg_trusted_user_header: str = Field(default="X-ATG-User")
    atg_trusted_roles_header: str = Field(default="X-ATG-Roles")
    atg_trusted_shared_secret: str | None = Field(default=None)

    # Execution defaults
    atg_default_cli_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    atg_max_cli_timeout_seconds: int = Field(default=3600, ge=60, le=7200)
    atg_default_http_timeout_seconds: int = Field(default=30, ge=5, le=300)
    atg_http_max_retries: int = Field(default=2, ge=0, le=5)

    # Read-only external session observers
    atg_antigravity_brain_dir: str | None = Field(default=None)
    atg_codex_sessions_dir: str | None = Field(default=None)
    atg_observer_active_window_seconds: int = Field(default=120, ge=15, le=3600)
    atg_observer_max_sessions: int = Field(default=30, ge=1, le=200)

    # LLM routing & credentials
    atg_fast_model: str = Field(default="openai:gpt-4o-mini")
    atg_reasoning_model: str = Field(default="openai:gpt-4o")
    atg_worker_model: str = Field(default="openai:gpt-4o-mini")

    openai_api_key: str | None = Field(default=None)
    openai_base_url: str | None = Field(default=None)
    anthropic_api_key: str | None = Field(default=None)
    google_api_key: str | None = Field(default=None)
    github_token: str | None = Field(default=None)

    @property
    def storage(self) -> StorageSettings:
        return StorageSettings(
            database_url=self.atg_database_url,
            checkpoint_database_url=self.atg_checkpoint_database_url,
            pool_min_size=self.atg_db_pool_min_size,
            pool_max_size=self.atg_db_pool_max_size,
        )

    @property
    def llm(self) -> LlmSettings:
        return LlmSettings(
            fast_model=self.atg_fast_model,
            reasoning_model=self.atg_reasoning_model,
            worker_model=self.atg_worker_model,
            openai_api_key=self.openai_api_key,
            openai_base_url=self.openai_base_url,
            anthropic_api_key=self.anthropic_api_key,
            google_api_key=self.google_api_key,
        )

    @property
    def auth(self) -> AuthSettings:
        effective_mode = self.atg_auth_mode
        if effective_mode == "none" and self.atg_api_token and self.atg_api_token.strip():
            effective_mode = "bearer_token"
        return AuthSettings(
            mode=effective_mode,
            api_token=self.atg_api_token,
            trusted_user_header=self.atg_trusted_user_header,
            trusted_roles_header=self.atg_trusted_roles_header,
            trusted_shared_secret=self.atg_trusted_shared_secret,
        )

    @property
    def execution(self) -> ExecutionSettings:
        return ExecutionSettings(
            default_cli_timeout_seconds=self.atg_default_cli_timeout_seconds,
            max_cli_timeout_seconds=self.atg_max_cli_timeout_seconds,
            default_http_timeout_seconds=self.atg_default_http_timeout_seconds,
            http_max_retries=self.atg_http_max_retries,
        )

    @property
    def observer(self) -> ObserverSettings:
        return ObserverSettings(
            antigravity_brain_dir=self.atg_antigravity_brain_dir,
            codex_sessions_dir=self.atg_codex_sessions_dir,
            active_window_seconds=self.atg_observer_active_window_seconds,
            max_sessions=self.atg_observer_max_sessions,
        )

    def has_live_llm_key(self) -> bool:
        return self.llm.has_live_key()

    @property
    def is_demo_llm(self) -> bool:
        if self.atg_mode == "demo":
            return True
        if self.atg_mode == "live":
            return False
        return not self.has_live_llm_key()

    def data_dir(self, root: Path | None = None) -> Path:
        base = root or find_project_root()
        target = Path(self.atg_data_dir)
        resolved = target if target.is_absolute() else base / target
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved

    def integrations_path(self, root: Path | None = None) -> Path:
        base = root or find_project_root()
        configured = Path(self.atg_integrations_path)
        return configured if configured.is_absolute() else base / configured

    def app_db_path(self, root: Path | None = None, demo: bool = False) -> Path:
        name = "demo_app.db" if demo else "agentteamgraph.db"
        return self.data_dir(root) / name

    def checkpoint_db_path(self, root: Path | None = None, demo: bool = False) -> Path:
        name = "demo_checkpoints.db" if demo else "checkpoints.db"
        return self.data_dir(root) / name

    def artifacts_dir(self, root: Path | None = None) -> Path:
        path = self.data_dir(root) / "artifacts"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def resolve_portfolio_path(
        self,
        explicit_path: str | Path | None = None,
        demo: bool = False,
        root: Path | None = None,
    ) -> Path:
        base = root or find_project_root()
        repo_example = find_project_root() / "examples" / "solo_founder_portfolio.yaml"
        if demo:
            local_example = base / "examples" / "solo_founder_portfolio.yaml"
            return local_example if local_example.exists() else repo_example
        if explicit_path:
            p = Path(explicit_path)
            return p if p.is_absolute() else base / p
        configured = Path(self.atg_portfolio_path)
        candidate = configured if configured.is_absolute() else base / configured
        if candidate.exists():
            return candidate
        local_example = base / "examples" / "solo_founder_portfolio.yaml"
        return local_example if local_example.exists() else repo_example


def load_portfolio_config(
    path: str | Path | None = None,
    settings: RuntimeSettings | None = None,
    demo: bool = False,
    root: Path | None = None,
) -> tuple[PortfolioConfig, Path]:
    cfg_settings = settings or RuntimeSettings()
    resolved = cfg_settings.resolve_portfolio_path(explicit_path=path, demo=demo, root=root)
    raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    return PortfolioConfig.model_validate(raw), resolved


def save_portfolio_config(config: PortfolioConfig, target_path: Path) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json")
    target_path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return target_path


__all__ = [
    "AuthSettings",
    "ExecutionSettings",
    "LlmSettings",
    "ObserverSettings",
    "RuntimeSettings",
    "StorageSettings",
    "find_project_root",
    "load_portfolio_config",
    "normalize_postgres_dsn",
    "save_portfolio_config",
]
