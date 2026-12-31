"""Extensible workspace scan profiles for large monorepos and game engines (Unity / Unreal / .NET)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class WorkspaceScanProfile:
    """Declarative ignore & detection profile for a repository ecosystem."""

    profile_id: str
    description: str = ""
    marker_files: tuple[str, ...] = ()
    marker_globs: tuple[str, ...] = ()
    denied_dir_names: frozenset[str] = field(default_factory=frozenset)
    denied_globs: tuple[str, ...] = ()
    extra_plan_files: tuple[str, ...] = ()
    extra_task_files: tuple[str, ...] = ()
    extra_test_entries: frozenset[str] = field(default_factory=frozenset)

    def matches(self, root: Path) -> bool:
        """Return True if `root` looks like a repository belonging to this profile."""
        for rel in self.marker_files:
            if (root / rel).exists():
                return True
        for pattern in self.marker_globs:
            try:
                if any(root.glob(pattern)):
                    return True
            except OSError:
                continue
        return False


_DEFAULT_DENIED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".local",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".pytest-tmp",
        ".ruff_cache",
        ".uv-cache",
        "dist",
        "build",
        "target",
    }
)


def _dir_names_to_globs(dir_names: frozenset[str]) -> tuple[str, ...]:
    globs: list[str] = []
    for name in sorted(dir_names):
        globs.extend((name, f"{name}/**", f"**/{name}/**"))
    return tuple(globs)


DEFAULT_SCAN_PROFILE = WorkspaceScanProfile(
    profile_id="default",
    description="Cross-ecosystem baseline ignoring VCS, virtualenvs, and common build caches.",
    denied_dir_names=_DEFAULT_DENIED_DIR_NAMES,
    denied_globs=(
        ".env",
        ".env*",
        "**/.env*",
        *_dir_names_to_globs(_DEFAULT_DENIED_DIR_NAMES),
        "*.pem",
        "**/*.pem",
        "*.key",
        "**/*.key",
    ),
)

UNITY_SCAN_PROFILE = WorkspaceScanProfile(
    profile_id="unity",
    description="Unity game client repositories (skips Library, Temp, Obj, Builds, Logs).",
    marker_files=("ProjectSettings/ProjectVersion.txt", "Packages/manifest.json"),
    denied_dir_names=frozenset(
        {
            "Library",
            "Temp",
            "Obj",
            "Builds",
            "Logs",
            "UserSettings",
            "MemoryCaptures",
            "Recordings",
            ".vs",
        }
    ),
    denied_globs=(
        "Library/**",
        "**/Library/**",
        "Temp/**",
        "**/Temp/**",
        "Obj/**",
        "**/Obj/**",
        "Builds/**",
        "**/Builds/**",
        "Logs/**",
        "**/Logs/**",
        "UserSettings/**",
        "MemoryCaptures/**",
        "Recordings/**",
        "**/*.meta",
    ),
    extra_test_entries=frozenset({"tests", "playmodetests", "editmodetests"}),
)

UNREAL_SCAN_PROFILE = WorkspaceScanProfile(
    profile_id="unreal",
    description="Unreal Engine repositories (skips Intermediate, Saved, DerivedDataCache, Binaries).",
    marker_globs=("*.uproject",),
    denied_dir_names=frozenset(
        {
            "Intermediate",
            "Saved",
            "DerivedDataCache",
            "Binaries",
            ".vs",
        }
    ),
    denied_globs=(
        "Intermediate/**",
        "**/Intermediate/**",
        "Saved/**",
        "**/Saved/**",
        "DerivedDataCache/**",
        "**/DerivedDataCache/**",
        "Binaries/**",
        "**/Binaries/**",
    ),
)

DOTNET_SCAN_PROFILE = WorkspaceScanProfile(
    profile_id="dotnet",
    description=".NET / C# backend repositories (skips bin, obj, .vs, TestResults).",
    marker_globs=("*.sln", "*.csproj"),
    denied_dir_names=frozenset({"bin", "obj", ".vs", "TestResults"}),
    denied_globs=(
        "bin/**",
        "**/bin/**",
        "obj/**",
        "**/obj/**",
        "TestResults/**",
        "**/TestResults/**",
    ),
)


class WorkspaceScanProfileRegistry:
    """Registry that auto-detects and merges applicable WorkspaceScanProfiles for a repo root."""

    def __init__(self, profiles: list[WorkspaceScanProfile] | None = None) -> None:
        self._profiles: dict[str, WorkspaceScanProfile] = {}
        for prof in profiles or [
            DEFAULT_SCAN_PROFILE,
            UNITY_SCAN_PROFILE,
            UNREAL_SCAN_PROFILE,
            DOTNET_SCAN_PROFILE,
        ]:
            self.register(prof)

    def register(self, profile: WorkspaceScanProfile) -> None:
        self._profiles[profile.profile_id] = profile

    def get(self, profile_id: str) -> WorkspaceScanProfile | None:
        return self._profiles.get(profile_id)

    def detect_for_root(self, root: Path) -> list[WorkspaceScanProfile]:
        """Always include `default` plus any ecosystem profiles whose markers match `root`."""
        matched: list[WorkspaceScanProfile] = []
        default = self._profiles.get("default")
        if default is not None:
            matched.append(default)
        for pid, profile in self._profiles.items():
            if pid == "default":
                continue
            if profile.matches(root):
                matched.append(profile)
        return matched


__all__ = [
    "DEFAULT_SCAN_PROFILE",
    "DOTNET_SCAN_PROFILE",
    "UNITY_SCAN_PROFILE",
    "UNREAL_SCAN_PROFILE",
    "WorkspaceScanProfile",
    "WorkspaceScanProfileRegistry",
]
