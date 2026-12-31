"""Generic local workspace scanner requiring no GitHub token, with strict denied-glob filtering."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import shutil
import subprocess
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

from agentteamgraph.core.schemas import CommitSummary, RepoTelemetry, TaskBacklogSummary
from agentteamgraph.scanners.profiles import (
    DEFAULT_SCAN_PROFILE,
    WorkspaceScanProfileRegistry,
)
from agentteamgraph.scanners.spec_parser import detect_repo_signals, parse_tasks_markdown

DEFAULT_DENIED_GLOBS: tuple[str, ...] = DEFAULT_SCAN_PROFILE.denied_globs

DEFAULT_DENIED_DIR_NAMES: frozenset[str] = DEFAULT_SCAN_PROFILE.denied_dir_names

README_CANDIDATE_FILES: tuple[str, ...] = (
    "README.md",
    "readme.md",
    "Readme.md",
    "README.MD",
)

PLAN_CANDIDATE_FILES: tuple[str, ...] = (
    "PLANS.md",
    "AGENTS.md",
    "SEO_STRATEGY.md",
    "PRE_DEPLOY_CHECKLIST.md",
)

TASK_CANDIDATE_FILES: tuple[str, ...] = (
    "TASKS.md",
    "TODO.md",
    "PRE_DEPLOY_CHECKLIST.md",
)

_EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".cs": "C#",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".c": "C",
    ".h": "C",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".sh": "Shell",
    ".bash": "Shell",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
}

_TEST_TOP_LEVEL_ENTRIES: frozenset[str] = frozenset(
    {
        "tests",
        "test",
        "__tests__",
        "spec",
        "pytest.ini",
        "conftest.py",
        "vitest.config.ts",
        "vitest.config.mts",
        "vitest.config.js",
        "jest.config.js",
        "jest.config.ts",
        "jest.config.mjs",
    }
)

_TEST_FILE_PATTERNS: tuple[str, ...] = (
    "test_*.py",
    "*_test.py",
    "*.test.ts",
    "*.test.tsx",
    "*.spec.ts",
    "*.spec.tsx",
    "*.test.js",
    "*.spec.js",
    "*_test.go",
    "*_spec.rb",
    "*test.java",
)

_CI_TOP_LEVEL_ENTRIES: frozenset[str] = frozenset(
    {
        ".gitlab-ci.yml",
        ".circleci",
        "jenkinsfile",
        ".travis.yml",
        "azure-pipelines.yml",
        ".buildkite",
        "bitbucket-pipelines.yml",
    }
)


@runtime_checkable
class WorkspaceMountLike(Protocol):
    """Structural protocol compatible with v0.2 WorkspaceMount without hard coupling."""

    id: str
    name: str
    root_path: str
    description: str
    allowed_globs: list[str]
    denied_globs: list[str]


@dataclass(frozen=True)
class GitMetadata:
    """Git metadata collected from a local repository via safe subprocess calls."""

    branch: str | None = None
    recent_commits: list[CommitSummary] = field(default_factory=list)


def _strip_leading_rel_prefix(value: str) -> str:
    """Normalize slashes and strip leading `./` and `/` without stripping dots on dotfiles."""
    norm = value.replace("\\", "/").strip()
    while True:
        if norm.startswith("./"):
            norm = norm[2:]
        elif norm.startswith("/"):
            norm = norm[1:]
        else:
            break
    return norm


def _normalize_glob(pattern: str) -> str:
    return _strip_leading_rel_prefix(pattern)


def _matches_glob(rel_posix: str, pattern: str, *, case_sensitive: bool = False) -> bool:
    """Match a POSIX relative path against a glob pattern, handling `**/` and `/**` cleanly."""
    norm_path = _strip_leading_rel_prefix(rel_posix)
    norm_pat = _normalize_glob(pattern)
    if not norm_path or not norm_pat:
        return False

    path_cmp = norm_path if case_sensitive else norm_path.lower()
    pat_cmp = norm_pat if case_sensitive else norm_pat.lower()
    parts = path_cmp.split("/")
    basename = PurePosixPath(path_cmp).name

    if fnmatch.fnmatchcase(path_cmp, pat_cmp):
        return True

    # Pattern without slash applies to any path segment/basename (e.g. `.env*`, `*.pem`, `.git`)
    if "/" not in pat_cmp and any(fnmatch.fnmatchcase(seg, pat_cmp) for seg in parts):
        return True

    # Directory subtree pattern like `.local/**` or `**/node_modules/**`
    if pat_cmp.endswith("/**"):
        prefix = pat_cmp[:-3]
        if prefix.startswith("**/"):
            inner = prefix[3:]
            if "/" not in inner:
                return any(fnmatch.fnmatchcase(seg, inner) for seg in parts)
            return inner in path_cmp or path_cmp.startswith(f"{inner}/")
        if path_cmp == prefix or path_cmp.startswith(f"{prefix}/"):
            return True
        if "/" not in prefix and any(fnmatch.fnmatchcase(seg, prefix) for seg in parts):
            return True

    # Recursive prefix pattern like `**/*.pem` or `**/.env*`
    if pat_cmp.startswith("**/"):
        sub_pat = pat_cmp[3:]
        if fnmatch.fnmatchcase(path_cmp, sub_pat) or fnmatch.fnmatchcase(basename, sub_pat):
            return True
        if "/" not in sub_pat and any(fnmatch.fnmatchcase(seg, sub_pat) for seg in parts):
            return True

    return False


def _days_since(iso_timestamp: str | None) -> int | None:
    if not iso_timestamp:
        return None
    try:
        cleaned = iso_timestamp.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = datetime.now(UTC) - dt
        return max(0, delta.days)
    except ValueError:
        return None


def _extract_readme_summary(readme_text: str) -> str:
    """Return the first non-heading summary line from a README, capped at 240 chars."""
    for raw_line in readme_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("![") or line.startswith("[!["):
            continue
        if line.startswith(">"):
            line = line.lstrip("> ").strip()
        if line:
            return line[:240]
    return ""


class LocalWorkspaceScanner:
    """Scans arbitrary local project directories into RepoTelemetry without needing GitHub tokens."""

    def __init__(
        self,
        *,
        denied_globs: Sequence[str] | None = None,
        max_walk_files: int = 500,
        max_walk_depth: int = 5,
        git_timeout_seconds: float = 10.0,
        profile_registry: WorkspaceScanProfileRegistry | None = None,
    ) -> None:
        self._denied_globs: tuple[str, ...] = tuple(
            dict.fromkeys((*DEFAULT_DENIED_GLOBS, *(denied_globs or ())))
        )
        self.max_walk_files = max(1, max_walk_files)
        self.max_walk_depth = max(1, max_walk_depth)
        self.git_timeout_seconds = max(1.0, git_timeout_seconds)
        self.profile_registry = profile_registry or WorkspaceScanProfileRegistry()

    @property
    def denied_globs(self) -> tuple[str, ...]:
        return self._denied_globs

    def is_path_denied(
        self,
        rel_path: str | Path,
        extra_denied_globs: Sequence[str] | None = None,
        extra_denied_dir_names: frozenset[str] | None = None,
    ) -> bool:
        """Return True if a workspace-relative path matches any denied directory or glob."""
        rel_posix = _strip_leading_rel_prefix(Path(rel_path).as_posix())
        if not rel_posix or rel_posix == ".":
            return False

        denied_dirs = (
            DEFAULT_DENIED_DIR_NAMES | {d.lower() for d in extra_denied_dir_names}
            if extra_denied_dir_names
            else DEFAULT_DENIED_DIR_NAMES
        )
        parts_lower = [part.lower() for part in rel_posix.split("/") if part]
        if any(part in denied_dirs for part in parts_lower):
            return True

        patterns = (
            (*self._denied_globs, *extra_denied_globs) if extra_denied_globs else self._denied_globs
        )
        return any(_matches_glob(rel_posix, pat, case_sensitive=False) for pat in patterns)

    @staticmethod
    def _is_allowed_entry(
        rel_posix: str,
        *,
        is_dir: bool,
        allowed_globs: Sequence[str] | None,
    ) -> bool:
        if not allowed_globs:
            return True
        normalized = [_normalize_glob(p) for p in allowed_globs if _normalize_glob(p)]
        if not normalized or any(p in {"*", "**", "**/*"} for p in normalized):
            return True
        if any(_matches_glob(rel_posix, pat, case_sensitive=False) for pat in normalized):
            return True
        if is_dir:
            rel_lower = rel_posix.lower().rstrip("/")
            for pat in normalized:
                pat_lower = pat.lower()
                if pat_lower.startswith(f"{rel_lower}/") or pat_lower.startswith("**/"):
                    return True
        return False

    def get_git_metadata(self, root: Path) -> GitMetadata:
        """Collect branch name and up to 5 recent commits via safe subprocess (`shell=False`)."""
        git_bin = shutil.which("git")
        if not git_bin or not (root / ".git").exists():
            return GitMetadata()

        branch = self._run_git_branch(git_bin, root)
        commits = self._run_git_log(git_bin, root)
        return GitMetadata(branch=branch, recent_commits=commits)

    def _run_git_branch(self, git_bin: str, root: Path) -> str | None:
        commands = (
            [git_bin, "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            [git_bin, "-C", str(root), "symbolic-ref", "--short", "HEAD"],
        )
        for cmd in commands:
            try:
                proc = subprocess.run(
                    cmd,
                    shell=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.git_timeout_seconds,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                return None
            if proc.returncode == 0:
                branch = proc.stdout.strip()
                if branch and branch != "HEAD":
                    return branch
                if branch == "HEAD":
                    return "HEAD"
        return None

    def _run_git_log(self, git_bin: str, root: Path) -> list[CommitSummary]:
        try:
            proc = subprocess.run(
                [
                    git_bin,
                    "-C",
                    str(root),
                    "log",
                    "-n",
                    "5",
                    "--pretty=format:%h|%cI|%s",
                ],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.git_timeout_seconds,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return []

        if proc.returncode != 0 or not proc.stdout:
            return []

        commits: list[CommitSummary] = []
        for line in proc.stdout.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                commits.append(CommitSummary(sha=parts[0], date=parts[1], message=parts[2]))
        return commits

    def _resolve_safe_entry(
        self,
        root_resolved: Path,
        rel_path: Path,
        *,
        extra_denied_globs: Sequence[str] | None = None,
        extra_denied_dir_names: frozenset[str] | None = None,
    ) -> Path | None:
        """Resolve a relative entry safely, rejecting traversal, outside symlinks, and denied targets."""
        if rel_path.is_absolute() or ".." in rel_path.parts:
            return None
        if self.is_path_denied(
            rel_path,
            extra_denied_globs=extra_denied_globs,
            extra_denied_dir_names=extra_denied_dir_names,
        ):
            return None

        candidate = root_resolved / rel_path
        try:
            # Inspect each path component for symlinks/junctions (catches dangling outside links & denied targets)
            curr = root_resolved
            for part in rel_path.parts:
                curr = curr / part
                is_link = curr.is_symlink()
                is_junction = hasattr(curr, "is_junction") and curr.is_junction()
                if is_link or is_junction:
                    raw_target = os.readlink(curr)
                    if raw_target.startswith(("\\\\?\\", "\\??\\")):
                        raw_target = raw_target[4:]
                    target_path = Path(raw_target)
                    link_resolved = (
                        target_path.resolve(strict=False)
                        if target_path.is_absolute()
                        else (curr.parent / target_path).resolve(strict=False)
                    )
                    if not link_resolved.is_relative_to(root_resolved):
                        return None
                    link_rel = link_resolved.relative_to(root_resolved)
                    if self.is_path_denied(
                        link_rel,
                        extra_denied_globs=extra_denied_globs,
                        extra_denied_dir_names=extra_denied_dir_names,
                    ):
                        return None

            resolved = candidate.resolve(strict=False)
            if not resolved.is_relative_to(root_resolved):
                return None
            resolved_rel = resolved.relative_to(root_resolved)
            if self.is_path_denied(
                resolved_rel,
                extra_denied_globs=extra_denied_globs,
                extra_denied_dir_names=extra_denied_dir_names,
            ):
                return None
            return resolved
        except (OSError, RuntimeError):
            return None

    def _safe_read_text(
        self,
        root_resolved: Path,
        filename: str,
        *,
        extra_denied_globs: Sequence[str] | None = None,
        extra_denied_dir_names: frozenset[str] | None = None,
        max_chars: int = 8000,
    ) -> str:
        rel_path = Path(filename)
        resolved = self._resolve_safe_entry(
            root_resolved,
            rel_path,
            extra_denied_globs=extra_denied_globs,
            extra_denied_dir_names=extra_denied_dir_names,
        )
        if resolved is None:
            return ""
        try:
            if not resolved.is_file():
                return ""
            return resolved.read_text(encoding="utf-8", errors="replace")[:max_chars]
        except OSError:
            return ""

    def _walk_workspace(
        self,
        root_resolved: Path,
        *,
        allowed_globs: Sequence[str] | None = None,
        extra_denied_globs: Sequence[str] | None = None,
        extra_denied_dir_names: frozenset[str] | None = None,
    ) -> tuple[Counter[str], bool, bool]:
        """Bounded walk counting source extensions and detecting nested tests/markdown."""
        lang_counts: Counter[str] = Counter()
        has_test_files = False
        has_markdown = False
        files_seen = 0

        for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
            current = Path(dirpath)
            rel_dir = current.relative_to(root_resolved)
            depth = 0 if rel_dir == Path(".") else len(rel_dir.parts)

            # Prune denied, symlink-escaping, or overly deep directories in-place
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                child_rel = rel_dir / dname if rel_dir != Path(".") else Path(dname)
                child_posix = child_rel.as_posix()
                if not self._is_allowed_entry(
                    child_posix, is_dir=True, allowed_globs=allowed_globs
                ):
                    continue
                if (
                    self._resolve_safe_entry(
                        root_resolved,
                        child_rel,
                        extra_denied_globs=extra_denied_globs,
                        extra_denied_dir_names=extra_denied_dir_names,
                    )
                    is None
                ):
                    continue
                if depth + 1 <= self.max_walk_depth:
                    kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if files_seen >= self.max_walk_files:
                    return lang_counts, has_test_files, has_markdown
                file_rel = rel_dir / fname if rel_dir != Path(".") else Path(fname)
                file_posix = file_rel.as_posix()
                if not self._is_allowed_entry(
                    file_posix, is_dir=False, allowed_globs=allowed_globs
                ):
                    continue
                if (
                    self._resolve_safe_entry(
                        root_resolved,
                        file_rel,
                        extra_denied_globs=extra_denied_globs,
                        extra_denied_dir_names=extra_denied_dir_names,
                    )
                    is None
                ):
                    continue

                files_seen += 1
                fname_lower = fname.lower()
                suffix = Path(fname_lower).suffix
                if suffix == ".md":
                    has_markdown = True
                lang = _EXTENSION_TO_LANGUAGE.get(suffix)
                if lang:
                    lang_counts[lang] += 1
                if not has_test_files and any(
                    fnmatch.fnmatchcase(fname_lower, pat) for pat in _TEST_FILE_PATTERNS
                ):
                    has_test_files = True

        return lang_counts, has_test_files, has_markdown

    @staticmethod
    def _guess_primary_language(
        lang_counts: Counter[str],
        top_level_lower: set[str],
        has_markdown: bool,
    ) -> str:
        if lang_counts:
            # Deterministic ordering: highest count, then alphabetical
            return sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        if {"pyproject.toml", "setup.py", "requirements.txt"} & top_level_lower:
            return "Python"
        if "tsconfig.json" in top_level_lower:
            return "TypeScript"
        if "package.json" in top_level_lower:
            return "JavaScript"
        if "cargo.toml" in top_level_lower:
            return "Rust"
        if "go.mod" in top_level_lower:
            return "Go"
        if {"pom.xml", "build.gradle", "build.gradle.kts"} & top_level_lower:
            return "Java"
        if has_markdown:
            return "Markdown"
        return ""

    def _detect_ci(
        self,
        root_resolved: Path,
        top_level_lower: set[str],
        extra_denied_globs: Sequence[str] | None = None,
    ) -> tuple[bool, bool]:
        """Return (has_ci, has_github_workflows)."""
        workflows_resolved = self._resolve_safe_entry(
            root_resolved, Path(".github/workflows"), extra_denied_globs=extra_denied_globs
        )
        has_github_workflows = False
        if workflows_resolved is not None and workflows_resolved.is_dir():
            try:
                has_github_workflows = any(workflows_resolved.iterdir())
            except OSError:
                has_github_workflows = False

        has_other_ci = bool(_CI_TOP_LEVEL_ENTRIES & top_level_lower)
        return (has_github_workflows or has_other_ci), has_github_workflows

    def scan_path(
        self,
        path: str | Path,
        *,
        name: str | None = None,
        track_id: str = "",
        role: str = "",
        owner: str = "local",
        allowed_globs: Sequence[str] | None = None,
        denied_globs: Sequence[str] | None = None,
    ) -> RepoTelemetry:
        """Scan a local project directory and return structured RepoTelemetry."""
        raw_path = Path(path)
        repo_name = name or raw_path.name or str(raw_path)

        if not raw_path.exists():
            return RepoTelemetry(
                repo_name=repo_name,
                owner=owner,
                track_id=track_id,
                role=role,
                source="local",
                scan_error=f"Local workspace path not found: {raw_path}",
            )
        if not raw_path.is_dir():
            return RepoTelemetry(
                repo_name=repo_name,
                owner=owner,
                track_id=track_id,
                role=role,
                source="local",
                scan_error=f"Local workspace path is not a directory: {raw_path}",
            )

        root_resolved = raw_path.resolve(strict=False)
        detected_profiles = self.profile_registry.detect_for_root(root_resolved)
        profile_denied_dirs = frozenset(
            d for prof in detected_profiles for d in prof.denied_dir_names
        )
        profile_denied_globs = tuple(
            dict.fromkeys(
                [
                    *(g for prof in detected_profiles for g in prof.denied_globs),
                    *(denied_globs or ()),
                ]
            )
        )
        extra_plan_files = tuple(
            dict.fromkeys(
                (
                    *PLAN_CANDIDATE_FILES,
                    *(f for prof in detected_profiles for f in prof.extra_plan_files),
                )
            )
        )
        extra_task_files = tuple(
            dict.fromkeys(
                (
                    *TASK_CANDIDATE_FILES,
                    *(f for prof in detected_profiles for f in prof.extra_task_files),
                )
            )
        )
        extra_test_entries = _TEST_TOP_LEVEL_ENTRIES | frozenset(
            e for prof in detected_profiles for e in prof.extra_test_entries
        )

        top_level_files: list[str] = []
        top_lookup: dict[str, str] = {}

        try:
            entries = sorted(root_resolved.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            return RepoTelemetry(
                repo_name=repo_name,
                owner=owner,
                track_id=track_id,
                role=role,
                source="local",
                scan_error=f"Unable to list workspace directory `{raw_path}`: {exc}",
            )

        for entry in entries:
            rel_name = entry.name
            resolved_entry = self._resolve_safe_entry(
                root_resolved,
                Path(rel_name),
                extra_denied_globs=profile_denied_globs,
                extra_denied_dir_names=profile_denied_dirs,
            )
            if resolved_entry is None:
                continue
            if not self._is_allowed_entry(
                rel_name, is_dir=resolved_entry.is_dir(), allowed_globs=allowed_globs
            ):
                continue
            top_level_files.append(rel_name)
            top_lookup[rel_name.lower()] = rel_name

        top_level_files.sort()
        top_lower = set(top_lookup.keys())

        # Read README.md
        readme_text = ""
        for candidate in README_CANDIDATE_FILES:
            actual = top_lookup.get(candidate.lower())
            if actual:
                readme_text = self._safe_read_text(
                    root_resolved,
                    actual,
                    extra_denied_globs=profile_denied_globs,
                    extra_denied_dir_names=profile_denied_dirs,
                )
                if readme_text:
                    break

        # Read planning/spec document (PLANS.md, AGENTS.md, etc.)
        plan_text = ""
        for candidate in extra_plan_files:
            actual = top_lookup.get(candidate.lower())
            if actual:
                plan_text = self._safe_read_text(
                    root_resolved,
                    actual,
                    extra_denied_globs=profile_denied_globs,
                    extra_denied_dir_names=profile_denied_dirs,
                )
                if plan_text:
                    break

        # Parse task backlog via spec_parser.py
        backlog = TaskBacklogSummary()
        for candidate in extra_task_files:
            actual = top_lookup.get(candidate.lower())
            if actual:
                content = self._safe_read_text(
                    root_resolved,
                    actual,
                    extra_denied_globs=profile_denied_globs,
                    extra_denied_dir_names=profile_denied_dirs,
                )
                if content:
                    parsed = parse_tasks_markdown(content, source_file=actual)
                    if parsed.total > 0:
                        backlog = parsed
                        break

        # Bounded walk for primary language & nested test detection
        lang_counts, has_nested_tests, has_markdown = self._walk_workspace(
            root_resolved,
            allowed_globs=allowed_globs,
            extra_denied_globs=profile_denied_globs,
            extra_denied_dir_names=profile_denied_dirs,
        )
        primary_language = self._guess_primary_language(lang_counts, top_lower, has_markdown)

        has_tests = bool(extra_test_entries & top_lower) or has_nested_tests
        has_ci, has_github_workflows = self._detect_ci(
            root_resolved, top_lower, extra_denied_globs=profile_denied_globs
        )

        # Safe local git metadata (log -n 5 & current branch)
        git_meta = self.get_git_metadata(root_resolved)
        last_pushed_at = git_meta.recent_commits[0].date if git_meta.recent_commits else None
        days_since_push = _days_since(last_pushed_at)

        signals = detect_repo_signals(
            top_level_files,
            readme_text=readme_text,
            plan_text=plan_text,
            days_since_last_push=days_since_push,
        )
        for prof in detected_profiles:
            if prof.profile_id != "default":
                signals.append(f"scan_profile:{prof.profile_id}")
        if has_tests and "has_automated_tests" not in signals:
            signals.append("has_automated_tests")
        if has_github_workflows and "has_github_workflows" not in signals:
            signals.append("has_github_workflows")
        elif has_ci and "has_ci_pipeline" not in signals and "has_github_workflows" not in signals:
            signals.append("has_ci_pipeline")
        if git_meta.branch:
            signals.append(f"git_branch:{git_meta.branch}")
        deduped_signals = list(dict.fromkeys(signals))

        description = _extract_readme_summary(readme_text) or role

        return RepoTelemetry(
            repo_name=repo_name,
            owner=owner,
            track_id=track_id,
            role=role,
            source="local",
            is_private=True,
            primary_language=primary_language,
            description=description,
            last_pushed_at=last_pushed_at,
            days_since_last_push=days_since_push,
            top_level_files=top_level_files,
            has_agents_md="agents.md" in top_lower,
            has_plans_md="plans.md" in top_lower,
            has_tasks_md="tasks.md" in top_lower,
            has_tests=has_tests,
            has_ci=has_ci,
            readme_excerpt=readme_text[:1200],
            plan_excerpt=plan_text[:1200],
            recent_commits=git_meta.recent_commits,
            backlog=backlog,
            detected_signals=deduped_signals,
        )

    async def ascan_path(
        self,
        path: str | Path,
        *,
        name: str | None = None,
        track_id: str = "",
        role: str = "",
        owner: str = "local",
        allowed_globs: Sequence[str] | None = None,
        denied_globs: Sequence[str] | None = None,
    ) -> RepoTelemetry:
        """Async wrapper around `scan_path` that offloads filesystem and git I/O to a worker thread."""
        return await asyncio.to_thread(
            self.scan_path,
            path,
            name=name,
            track_id=track_id,
            role=role,
            owner=owner,
            allowed_globs=allowed_globs,
            denied_globs=denied_globs,
        )

    def scan_paths(self, paths: Sequence[str | Path]) -> list[RepoTelemetry]:
        """Synchronously scan multiple local project directories."""
        return [self.scan_path(p) for p in paths]

    async def scan_workspaces(
        self,
        workspaces: Sequence[WorkspaceMountLike | str | Path],
    ) -> list[RepoTelemetry]:
        """Concurrently scan WorkspaceMount-like objects or local directory paths."""
        semaphore = asyncio.Semaphore(5)

        async def _scan_one(item: WorkspaceMountLike | str | Path) -> RepoTelemetry:
            async with semaphore:
                if isinstance(item, (str, Path)):
                    return await self.ascan_path(item)
                return await self.ascan_path(
                    item.root_path,
                    name=item.name,
                    track_id=item.id,
                    role=item.description,
                    allowed_globs=item.allowed_globs,
                    denied_globs=item.denied_globs,
                )

        return list(await asyncio.gather(*(_scan_one(w) for w in workspaces)))


__all__ = [
    "DEFAULT_DENIED_DIR_NAMES",
    "DEFAULT_DENIED_GLOBS",
    "GitMetadata",
    "LocalWorkspaceScanner",
    "WorkspaceMountLike",
]
