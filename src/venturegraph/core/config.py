"""Runtime settings and portfolio YAML loader with strict privacy defaults."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from venturegraph.core.schemas import PortfolioConfig


def find_project_root() -> Path:
    """Locate the VentureGraph repository root."""
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").exists() and (cwd / "src" / "venturegraph").exists():
        return cwd
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return cwd


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    venture_mode: Literal["auto", "live", "demo"] = Field(default="auto")
    venture_portfolio_path: str = Field(default=".local/portfolio.yaml")
    venture_data_dir: str = Field(default=".local")

    venture_fast_model: str = Field(default="openai:gpt-4o-mini")
    venture_reasoning_model: str = Field(default="openai:gpt-4o")
    venture_worker_model: str = Field(default="openai:gpt-4o-mini")

    openai_api_key: str | None = Field(default=None)
    openai_base_url: str | None = Field(default=None)
    anthropic_api_key: str | None = Field(default=None)
    google_api_key: str | None = Field(default=None)
    github_token: str | None = Field(default=None)

    def has_live_llm_key(self) -> bool:
        return bool(
            (self.openai_api_key and self.openai_api_key.strip())
            or (self.anthropic_api_key and self.anthropic_api_key.strip())
            or (self.google_api_key and self.google_api_key.strip())
        )

    @property
    def is_demo_llm(self) -> bool:
        if self.venture_mode == "demo":
            return True
        if self.venture_mode == "live":
            return False
        return not self.has_live_llm_key()

    def data_dir(self, root: Path | None = None) -> Path:
        base = root or find_project_root()
        target = Path(self.venture_data_dir)
        resolved = target if target.is_absolute() else base / target
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved

    def app_db_path(self, root: Path | None = None, demo: bool = False) -> Path:
        name = "demo_app.db" if demo else "venturegraph.db"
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
        configured = Path(self.venture_portfolio_path)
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
