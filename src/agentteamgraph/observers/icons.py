"""Local-only read-only discovery for installed Agent brand icons (never committed to repo)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ALLOWED_SOURCES = frozenset({"antigravity", "codex"})
_EXT_MEDIA_TYPES: tuple[tuple[str, str], ...] = (
    (".svg", "image/svg+xml"),
    (".png", "image/png"),
    (".ico", "image/x-icon"),
)


def _media_type_for(path: Path) -> str:
    suffix = path.suffix.lower()
    for ext, mime in _EXT_MEDIA_TYPES:
        if suffix == ext:
            return mime
    return "application/octet-stream"


def _local_override_icon(data_dir: Path, source: str, theme: str) -> Path | None:
    icons_dir = data_dir / "icons"
    if not icons_dir.is_dir():
        return None
    for stem in (f"{source}_{theme}", source):
        for ext, _ in _EXT_MEDIA_TYPES:
            candidate = icons_dir / f"{stem}{ext}"
            if candidate.is_file():
                return candidate
    return None


def _discover_antigravity_icon() -> Path | None:
    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            Path(local_app_data)
            / "Programs"
            / "antigravity"
            / "resources"
            / "app.asar.unpacked"
            / "icon.ico"
        )
    candidates.extend(
        [
            Path("/Applications/Antigravity.app/Contents/Resources/icon.png"),
            Path("/Applications/Antigravity.app/Contents/Resources/app.asar.unpacked/icon.ico"),
        ]
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def _windows_msix_package_dirs(prefix: str) -> list[Path]:
    """Read current-user installed MSIX PackageRootFolders via winreg (avoids WindowsApps ACL)."""
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []

    found: list[tuple[str, Path]] = []
    subkey = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows"
        r"\CurrentVersion\AppModel\Repository\Packages"
    )
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as repo_key:
            idx = 0
            while True:
                try:
                    name = winreg.EnumKey(repo_key, idx)
                except OSError:
                    break
                idx += 1
                if not name.startswith(prefix):
                    continue
                try:
                    with winreg.OpenKey(repo_key, name) as pkg_key:
                        root_folder, _ = winreg.QueryValueEx(pkg_key, "PackageRootFolder")
                    if isinstance(root_folder, str) and root_folder.strip():
                        found.append((name, Path(root_folder.strip())))
                except OSError:
                    continue
    except OSError:
        return []

    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _, path in found]


def _discover_codex_icon(theme: str) -> Path | None:
    pkgs: list[Path] = _windows_msix_package_dirs("OpenAI.Codex_")
    program_files = os.environ.get("PROGRAMFILES")
    if not pkgs and program_files:
        winapps = Path(program_files) / "WindowsApps"
        if winapps.is_dir():
            try:
                pkgs = sorted(winapps.glob("OpenAI.Codex_*"), reverse=True)
            except OSError:
                pkgs = []

    preferred_names = (
        (
            "Square44x44Logo.targetsize-256_altform-lightunplated.png",
            "Square44x44Logo.targetsize-96_altform-lightunplated.png",
            "Square150x150Logo.png",
        )
        if theme == "light"
        else (
            "Square44x44Logo.targetsize-256_altform-unplated.png",
            "Square44x44Logo.targetsize-96_altform-unplated.png",
            "Square150x150Logo.png",
        )
    )
    for pkg in pkgs:
        assets = pkg / "Assets"
        for name in preferred_names:
            candidate = assets / name
            if candidate.is_file():
                return candidate

    mac_candidates = [
        Path("/Applications/Codex.app/Contents/Resources/icon.png"),
    ]
    for path in mac_candidates:
        if path.is_file():
            return path
    return None


def resolve_local_brand_icon(
    source: str,
    *,
    data_dir: Path,
    theme: str = "dark",
    demo: bool = False,
) -> tuple[Path, str] | None:
    """Resolve a local brand icon for `antigravity` or `codex` without bundling third-party assets."""
    normalized = source.strip().lower()
    if normalized not in _ALLOWED_SOURCES:
        return None
    normalized_theme = "light" if theme.strip().lower() == "light" else "dark"

    override = _local_override_icon(data_dir, normalized, normalized_theme)
    if override is not None:
        return override, _media_type_for(override)

    if demo:
        return None

    discovered = (
        _discover_antigravity_icon()
        if normalized == "antigravity"
        else _discover_codex_icon(normalized_theme)
    )
    if discovered is not None:
        return discovered, _media_type_for(discovered)
    return None


__all__ = ["resolve_local_brand_icon"]
