"""Isolated Git Worktree lifecycle manager with anti-cheat & disjoint-ownership guards."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path


class WorktreeError(RuntimeError):
    """Raised when an isolated Git worktree operation fails."""


@dataclass(frozen=True)
class WorktreeHandle:
    """Active isolated worktree created for a single candidate agent."""

    repo_root: Path
    worktree_path: Path
    branch_name: str
    base_commit: str


@dataclass(frozen=True)
class WorktreeDiffSnapshot:
    """Captured diff state inside an isolated candidate worktree."""

    changed_files: list[str]
    diff_stat: str
    patch_text: str


async def _run_git(
    args: Sequence[str],
    *,
    cwd: Path,
    timeout_seconds: float = 60.0,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise WorktreeError(f"git {' '.join(args)} timed out after {timeout_seconds}s") from exc

    return (
        int(proc.returncode or 0),
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


def _normalize_rel_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def path_matches_pattern(rel_path: str, pattern: str) -> bool:
    """Case-insensitive POSIX glob/prefix match for immutable & owned-path guardrails."""
    norm_path = _normalize_rel_path(rel_path).lower()
    norm_pat = _normalize_rel_path(pattern).lower()
    if not norm_path or not norm_pat:
        return False

    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3].rstrip("/")
        if norm_path == prefix or norm_path.startswith(f"{prefix}/"):
            return True
    if norm_pat.endswith("/"):
        prefix = norm_pat.rstrip("/")
        if norm_path == prefix or norm_path.startswith(f"{prefix}/"):
            return True
    if fnmatchcase(norm_path, norm_pat):
        return True
    return "/" not in norm_pat and any(
        fnmatchcase(seg, norm_pat) for seg in norm_path.split("/")
    )


def find_immutable_violations(
    changed_files: Sequence[str],
    immutable_paths: Sequence[str],
) -> list[str]:
    """Return any changed file matching an immutable evaluator/guardrail pattern."""
    if not immutable_paths:
        return []
    violations: list[str] = []
    for rel in changed_files:
        if any(path_matches_pattern(rel, pat) for pat in immutable_paths):
            violations.append(rel)
    return sorted(set(violations))


def find_ownership_violations(
    changed_files: Sequence[str],
    owned_paths: Sequence[str],
) -> list[str]:
    """Return any changed file outside a Split-mode candidate's declared `owned_paths`."""
    if not owned_paths:
        return []
    violations: list[str] = []
    for rel in changed_files:
        if not any(path_matches_pattern(rel, pat) for pat in owned_paths):
            violations.append(rel)
    return sorted(set(violations))


class GitWorktreeManager:
    """Creates, inspects, exports patches from, and tears down isolated Git worktrees."""

    async def resolve_repo_head(self, repo_path: str | Path) -> tuple[Path, str]:
        """Validate `repo_path` is inside a Git repository and return `(repo_root, head_sha)`."""
        target = Path(repo_path).expanduser().resolve()
        if not target.is_dir():
            raise WorktreeError(f"Repository path does not exist: {target}")

        rc_root, out_root, err_root = await _run_git(
            ["rev-parse", "--show-toplevel"],
            cwd=target,
        )
        if rc_root != 0 or not out_root.strip():
            raise WorktreeError(
                f"Path `{target}` is not a Git repository: {err_root.strip() or 'unknown error'}"
            )
        repo_root = Path(out_root.strip()).resolve()

        rc_head, out_head, err_head = await _run_git(["rev-parse", "HEAD"], cwd=repo_root)
        if rc_head != 0 or not out_head.strip():
            raise WorktreeError(
                f"Repository `{repo_root}` has no HEAD commit yet: {err_head.strip()}"
            )
        return repo_root, out_head.strip()

    async def create_worktree(
        self,
        *,
        repo_root: Path,
        base_commit: str,
        worktree_path: Path,
        branch_name: str,
    ) -> WorktreeHandle:
        """Create a fresh isolated worktree + ephemeral branch rooted at `base_commit`."""
        worktree_path.parent.mkdir(parents=True, exist_ok=True)
        if worktree_path.exists():
            await self.remove_worktree_path(repo_root, worktree_path, branch_name)

        rc, _out, err = await _run_git(
            ["worktree", "add", "-B", branch_name, str(worktree_path), base_commit],
            cwd=repo_root,
        )
        if rc != 0:
            raise WorktreeError(
                f"Failed to create isolated worktree `{worktree_path}`: {err.strip()}"
            )
        return WorktreeHandle(
            repo_root=repo_root,
            worktree_path=worktree_path,
            branch_name=branch_name,
            base_commit=base_commit,
        )

    async def inspect_changes(self, handle: WorktreeHandle) -> WorktreeDiffSnapshot:
        """Capture tracked and untracked changes in the isolated worktree vs `base_commit`."""
        # Stage all non-ignored files inside this isolated worktree so untracked new files
        # are included cleanly in `git diff --cached`. Never touches the parent repository.
        await _run_git(["add", "-A"], cwd=handle.worktree_path)

        rc_names, out_names, _ = await _run_git(
            ["diff", "--cached", "--name-only", handle.base_commit],
            cwd=handle.worktree_path,
        )
        changed = (
            sorted({_normalize_rel_path(line) for line in out_names.splitlines() if line.strip()})
            if rc_names == 0
            else []
        )

        _, out_stat, _ = await _run_git(
            ["diff", "--cached", "--stat", handle.base_commit],
            cwd=handle.worktree_path,
        )
        _, out_patch, _ = await _run_git(
            ["diff", "--cached", "--binary", handle.base_commit],
            cwd=handle.worktree_path,
        )
        return WorktreeDiffSnapshot(
            changed_files=changed,
            diff_stat=out_stat.strip(),
            patch_text=out_patch,
        )

    async def apply_patch_in_worktree(
        self,
        handle: WorktreeHandle,
        patch_path: Path,
    ) -> tuple[bool, str]:
        """Validate and apply a unified `.patch` file inside an isolated integration worktree."""
        if not patch_path.is_file():
            return False, f"Patch file not found: {patch_path}"
        content = patch_path.read_text(encoding="utf-8", errors="replace")
        if not content.strip():
            return True, ""

        rc_check, _out_c, err_c = await _run_git(
            ["apply", "--check", "--3way", str(patch_path)],
            cwd=handle.worktree_path,
        )
        if rc_check != 0:
            rc_plain, _out_p, err_p = await _run_git(
                ["apply", "--check", str(patch_path)],
                cwd=handle.worktree_path,
            )
            if rc_plain != 0:
                return False, (err_c or err_p).strip()
            rc_apply, _out_a, err_a = await _run_git(
                ["apply", str(patch_path)],
                cwd=handle.worktree_path,
            )
            return rc_apply == 0, err_a.strip()

        rc_apply, _out_a, err_a = await _run_git(
            ["apply", "--3way", str(patch_path)],
            cwd=handle.worktree_path,
        )
        return rc_apply == 0, err_a.strip()

    async def remove_worktree(self, handle: WorktreeHandle) -> None:
        """Remove an isolated worktree and delete its temporary branch safely."""
        await self.remove_worktree_path(handle.repo_root, handle.worktree_path, handle.branch_name)

    async def remove_worktree_path(
        self,
        repo_root: Path,
        worktree_path: Path,
        branch_name: str = "",
    ) -> None:
        """Best-effort teardown of a worktree directory and ephemeral branch."""
        await _run_git(
            ["worktree", "remove", "--force", str(worktree_path)],
            cwd=repo_root,
        )
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        await _run_git(["worktree", "prune"], cwd=repo_root)
        if branch_name:
            await _run_git(["branch", "-D", branch_name], cwd=repo_root)


__all__ = [
    "GitWorktreeManager",
    "WorktreeDiffSnapshot",
    "WorktreeError",
    "WorktreeHandle",
    "find_immutable_violations",
    "find_ownership_violations",
    "path_matches_pattern",
]
