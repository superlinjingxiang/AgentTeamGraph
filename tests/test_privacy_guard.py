"""Privacy guard test ensuring no secrets or private local files leak into public source files."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SCAN_DIRS = ("src", "examples", "web/src")
FORBIDDEN_PATTERNS = (
    "gho_",
    "ghp_",
    "sk-proj-",
    "BEGIN PRIVATE KEY",
)


def test_no_secrets_or_private_tokens_in_public_files() -> None:
    offenders: list[str] = []
    for rel_dir in SCAN_DIRS:
        base = ROOT / rel_dir
        if not base.exists():
            continue
        for file_path in base.rglob("*"):
            if not file_path.is_file():
                continue
            if file_path.suffix not in {".py", ".ts", ".tsx", ".yaml", ".yml", ".json", ".md"}:
                continue
            content = file_path.read_text(encoding="utf-8", errors="ignore")
            for pattern in FORBIDDEN_PATTERNS:
                if pattern in content:
                    offenders.append(f"{file_path.relative_to(ROOT)} matched `{pattern}`")

    assert offenders == [], f"Potential secret/privacy leak detected: {offenders}"


def test_gitignore_protects_local_directory() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".local/" in gitignore
    assert ".env" in gitignore
    assert "*.db" in gitignore
