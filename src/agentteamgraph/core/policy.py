"""Fail-closed policy engine for path sandboxing, monotonic permission attenuation, and guardrails."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Protocol, runtime_checkable

from agentteamgraph.core.schemas import (
    AdapterType,
    AgentAssignment,
    AgentSpec,
    AgentStatus,
    MissionSpec,
    RiskLevel,
    WorkOrder,
    WorkspaceAccessMode,
    WorkspaceMount,
)

RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.READ_ONLY: 0,
    RiskLevel.WRITE_LOW: 1,
    RiskLevel.WRITE_HIGH: 2,
}

# Sensitive patterns that remain unconditionally denied even if omitted from WorkspaceMount.denied_globs.
DEFAULT_DENIED_GLOBS: tuple[str, ...] = (
    ".env*",
    ".local/**",
    ".git/**",
    "**/*.pem",
    "**/*.key",
)

_TERMINAL_AGENT_STATUSES: frozenset[AgentStatus] = frozenset(
    {
        AgentStatus.TERMINATED,
        AgentStatus.COMPLETED,
        AgentStatus.FAILED,
    }
)

_DISALLOWED_SPAWN_PARENT_STATUSES: frozenset[AgentStatus] = frozenset(
    {
        AgentStatus.TERMINATED,
        AgentStatus.FAILED,
    }
)


class PolicyViolation(ValueError):
    """Raised when an agent spawn, update, path access, or work order violates control-plane policy."""


@runtime_checkable
class GuardrailHook(Protocol):
    """Pluggable guardrail protocol for validating WorkOrders before execution or after HITL edits."""

    @property
    def name(self) -> str: ...

    def validate_work_orders(
        self,
        work_orders: list[WorkOrder],
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> list[WorkOrder]: ...


def _normalize_glob(pattern: str) -> str:
    cleaned = pattern.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _glob_to_regex(pattern: str, *, case_insensitive: bool = False) -> re.Pattern[str]:
    """Compile a POSIX-style glob pattern with full recursive `**` support into a regex."""
    norm = _normalize_glob(pattern)
    if not norm:
        return re.compile(r"^$")

    i = 0
    n = len(norm)
    out: list[str] = ["^"]
    while i < n:
        if norm.startswith("/**/", i):
            out.append(r"(?:/|/.+/)")
            i += 4
        elif i == 0 and norm.startswith("**/"):
            out.append(r"(?:.+/)?")
            i += 3
        elif norm.startswith("/**", i) and i + 3 == n:
            out.append(r"(?:/.*)?")
            i += 3
        elif norm.startswith("**", i):
            out.append(r".*")
            i += 2
        elif norm[i] == "*":
            out.append(r"[^/]*")
            i += 1
        elif norm[i] == "?":
            out.append(r"[^/]")
            i += 1
        elif norm[i] == "[":
            end = norm.find("]", i + 1)
            if end == -1:
                out.append(re.escape("["))
                i += 1
            else:
                char_class = norm[i + 1 : end]
                if char_class.startswith("!"):
                    char_class = "^" + char_class[1:]
                out.append(f"[{char_class}]")
                i = end + 1
        else:
            out.append(re.escape(norm[i]))
            i += 1
    out.append("$")
    flags = re.IGNORECASE if case_insensitive else 0
    return re.compile("".join(out), flags)


def _matches_denied_glob(rel_posix: str, pattern: str) -> bool:
    """Return True if a workspace-relative POSIX path matches a denied glob pattern.

    Matching is case-insensitive so `.ENV` / `.Git` cannot bypass protections on case-insensitive
    filesystems, and directory patterns like `.local/**` also deny `.local` itself as well as
    nested `.local` subdirectories.
    """
    norm_path = rel_posix.strip().replace("\\", "/").lstrip("/")
    if not norm_path or norm_path == ".":
        return False

    norm_pat = _normalize_glob(pattern)
    if not norm_pat:
        return False

    path_lower = norm_path.lower()
    pat_lower = norm_pat.lower()
    parts = path_lower.split("/")

    # Bare filename patterns such as `.env*` match any path segment (including nested directories).
    if "/" not in pat_lower:
        return any(fnmatchcase(part, pat_lower) for part in parts)

    # Direct full-path regex match (supports leading `**/`, trailing `/**`, internal `/**/`).
    if _glob_to_regex(pat_lower, case_insensitive=True).match(path_lower):
        return True

    # Also match relative directory globs (e.g. `.git/**`, `.local/**`) at nested depths.
    return bool(
        not pat_lower.startswith("**/")
        and _glob_to_regex(f"**/{pat_lower}", case_insensitive=True).match(path_lower)
    )


def _matches_allowed_glob(rel_posix: str, pattern: str, *, is_dir: bool = False) -> bool:
    """Return True if a workspace-relative POSIX path is allowed by `pattern`."""
    norm_path = rel_posix.strip().replace("\\", "/").lstrip("/")
    norm_pat = _normalize_glob(pattern)
    if not norm_pat:
        return False
    if norm_path in ("", "."):
        return True

    if _glob_to_regex(norm_pat, case_insensitive=(os.name == "nt")).match(norm_path):
        return True

    # If the target is a directory (e.g. `src`) and the allowed glob is `src/**/*.py`, allow
    # directory scoping when the directory is a strict prefix of the glob's static directory prefix.
    if is_dir:
        pat_parts = norm_pat.split("/")
        path_parts = norm_path.split("/")
        if len(path_parts) < len(pat_parts):
            static_prefix = pat_parts[: len(path_parts)]
            if all("*" not in p and "?" not in p and "[" not in p for p in static_prefix):
                if os.name == "nt":
                    if [p.lower() for p in path_parts] == [p.lower() for p in static_prefix]:
                        return True
                elif path_parts == static_prefix:
                    return True
    return False


def _effective_denied_globs(workspace: WorkspaceMount) -> tuple[str, ...]:
    merged: list[str] = list(DEFAULT_DENIED_GLOBS)
    for pat in workspace.denied_globs:
        if pat not in merged:
            merged.append(pat)
    return tuple(merged)


class PolicyEngine:
    """Enforces workspace path containment, monotonic permission attenuation, and HITL rules."""

    def __init__(self, guardrails: Sequence[GuardrailHook] | None = None) -> None:
        self._guardrails: list[GuardrailHook] = list(guardrails or ())

    @property
    def guardrails(self) -> tuple[GuardrailHook, ...]:
        return tuple(self._guardrails)

    def register_guardrail(self, hook: GuardrailHook) -> None:
        self._guardrails.append(hook)

    @staticmethod
    def canonicalize_root(workspace: WorkspaceMount) -> Path:
        if not workspace.root_path or not workspace.root_path.strip():
            raise PolicyViolation(f"Workspace `{workspace.id}` has an empty root_path.")
        if "\x00" in workspace.root_path:
            raise PolicyViolation(f"Workspace `{workspace.id}` root_path contains null byte.")
        return Path(workspace.root_path).expanduser().resolve(strict=False)

    def resolve_workspace_path(
        self,
        target_path: str | Path,
        workspace: WorkspaceMount,
        *,
        require_existing: bool = False,
    ) -> Path:
        """Canonicalize `target_path` and verify strict containment & glob rules inside `workspace`."""
        raw_str = str(target_path)
        if not raw_str or not raw_str.strip():
            raise PolicyViolation("Target path must not be empty.")
        if "\x00" in raw_str:
            raise PolicyViolation("Target path must not contain null bytes.")

        root = self.canonicalize_root(workspace)
        raw_path = Path(raw_str).expanduser()

        # Reject explicit parent-directory traversal segments before resolution as defense-in-depth
        # alongside canonical `is_relative_to` verification.
        if ".." in raw_path.parts:
            candidate_check = raw_path if raw_path.is_absolute() else root / raw_path
            resolved_check = candidate_check.resolve(strict=False)
            if not resolved_check.is_relative_to(root):
                raise PolicyViolation(
                    f"Path traversal (`..`) rejected for `{raw_str}`: resolves outside workspace "
                    f"`{workspace.name}` ({root})."
                )
            raise PolicyViolation(
                f"Explicit parent traversal (`..`) is not permitted in path `{raw_str}`."
            )

        candidate = raw_path if raw_path.is_absolute() else root / raw_path

        # Inspect every path component under `root` for symlinks (including dangling symlinks)
        # so broken symlinks pointing outside `root` are always caught even on Windows.
        self._check_symlink_components(candidate, root, workspace)

        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root):
            raise PolicyViolation(
                f"Path `{raw_str}` resolves to `{resolved}`, outside workspace `{workspace.name}` ({root})."
            )

        denied_globs = _effective_denied_globs(workspace)

        # Check denied globs on the unresolved workspace-relative path (if structurally under root)
        # AND on the resolved path so symlinks cannot mask sensitive files like `.env`.
        if candidate.is_relative_to(root):
            unresolved_rel = candidate.relative_to(root).as_posix()
            for pat in denied_globs:
                if _matches_denied_glob(unresolved_rel, pat):
                    raise PolicyViolation(
                        f"Path `{raw_str}` is blocked by denied glob `{pat}` in workspace `{workspace.name}`."
                    )

        rel_posix = resolved.relative_to(root).as_posix()
        for pat in denied_globs:
            if _matches_denied_glob(rel_posix, pat):
                raise PolicyViolation(
                    f"Resolved path `{rel_posix}` is blocked by denied glob `{pat}` in workspace `{workspace.name}`."
                )

        if not workspace.allowed_globs:
            raise PolicyViolation(
                f"Workspace `{workspace.name}` defines no allowed_globs (fail-closed)."
            )

        if rel_posix != ".":
            is_dir = resolved.is_dir() or (not resolved.exists() and "." not in resolved.name)
            if not any(
                _matches_allowed_glob(rel_posix, pat, is_dir=is_dir)
                for pat in workspace.allowed_globs
            ):
                raise PolicyViolation(
                    f"Path `{rel_posix}` does not match any allowed_globs in workspace `{workspace.name}`."
                )

        if require_existing and not resolved.exists():
            raise PolicyViolation(
                f"Path `{resolved}` does not exist in workspace `{workspace.name}`."
            )

        return resolved

    def _check_symlink_components(
        self,
        candidate: Path,
        root: Path,
        workspace: WorkspaceMount,
    ) -> None:
        """Verify that no symlink component along `candidate` escapes `root`."""
        try:
            rel_parts = candidate.relative_to(root).parts
        except ValueError:
            # Candidate is not syntactically under `root`; check candidate itself if it's a symlink.
            if candidate.is_symlink():
                self._verify_symlink_target(candidate, root, workspace)
            return

        current = root
        for part in rel_parts:
            current = current / part
            if current.is_symlink():
                self._verify_symlink_target(current, root, workspace)

    @staticmethod
    def _verify_symlink_target(
        symlink_path: Path,
        root: Path,
        workspace: WorkspaceMount,
    ) -> None:
        try:
            raw_target = Path(os.readlink(symlink_path))
        except OSError as exc:
            raise PolicyViolation(
                f"Unable to inspect symlink `{symlink_path}` in workspace `{workspace.name}`: {exc}"
            ) from exc

        target = raw_target if raw_target.is_absolute() else symlink_path.parent / raw_target
        resolved_target = target.resolve(strict=False)
        if not resolved_target.is_relative_to(root):
            raise PolicyViolation(
                f"Symlink escape detected: `{symlink_path}` points to `{resolved_target}`, "
                f"outside workspace `{workspace.name}` ({root})."
            )

    def validate_path_in_workspaces(
        self,
        target_path: str | Path,
        workspaces: Sequence[WorkspaceMount],
        *,
        workspace_ids: Sequence[str] | None = None,
    ) -> tuple[WorkspaceMount, Path]:
        """Validate `target_path` against a collection of mounted workspaces."""
        if workspace_ids is not None:
            allowed_ids = set(workspace_ids)
            scoped = [ws for ws in workspaces if ws.id in allowed_ids]
        else:
            scoped = list(workspaces)

        if not scoped:
            raise PolicyViolation(
                f"No mounted workspace available to authorize path `{target_path}`."
            )

        raw = Path(str(target_path)).expanduser()
        errors: list[str] = []

        if raw.is_absolute():
            # Prefer matching workspace(s) whose root contains the raw or resolved path.
            resolved_raw = raw.resolve(strict=False)
            matching_ws = [
                ws
                for ws in scoped
                if raw.is_relative_to(self.canonicalize_root(ws))
                or resolved_raw.is_relative_to(self.canonicalize_root(ws))
            ]
            candidates = matching_ws or scoped
            for ws in candidates:
                try:
                    return ws, self.resolve_workspace_path(target_path, ws)
                except PolicyViolation as exc:
                    errors.append(str(exc))
            raise PolicyViolation("; ".join(errors))

        for ws in scoped:
            try:
                return ws, self.resolve_workspace_path(target_path, ws)
            except PolicyViolation as exc:
                errors.append(str(exc))
        raise PolicyViolation("; ".join(errors))

    def _effective_allowed_paths(
        self,
        agent: AgentSpec,
        ws_by_id: dict[str, WorkspaceMount],
    ) -> list[Path]:
        """Return canonicalized allowed path boundaries for `agent`."""
        agent_workspaces = [ws_by_id[wid] for wid in agent.workspace_ids if wid in ws_by_id]
        if agent.allowed_paths:
            resolved_paths: list[Path] = []
            for p in agent.allowed_paths:
                _, resolved = self.validate_path_in_workspaces(p, agent_workspaces)
                resolved_paths.append(resolved)
            return resolved_paths
        return [self.canonicalize_root(ws) for ws in agent_workspaces]

    def _validate_path_attenuation(
        self,
        *,
        owner_label: str,
        upper: AgentSpec,
        lower: AgentSpec,
        ws_by_id: dict[str, WorkspaceMount],
    ) -> None:
        """Ensure `lower.allowed_paths` are strictly contained in both mounted roots and `upper`."""
        upper_workspaces = [ws_by_id[wid] for wid in upper.workspace_ids if wid in ws_by_id]
        lower_workspaces = [ws_by_id[wid] for wid in lower.workspace_ids if wid in ws_by_id]

        if lower.allowed_paths and not lower_workspaces:
            raise PolicyViolation(
                f"Agent `{lower.name}` specifies allowed_paths without any mounted workspace_ids."
            )

        upper_canonical = self._effective_allowed_paths(upper, ws_by_id)

        if lower.allowed_paths:
            for cp in lower.allowed_paths:
                _, resolved_child = self.validate_path_in_workspaces(cp, lower_workspaces)
                if not any(resolved_child.is_relative_to(u_path) for u_path in upper_canonical):
                    raise PolicyViolation(
                        f"Path `{cp}` (`{resolved_child}`) exceeds {owner_label} allowed_paths "
                        f"for agent `{lower.name}`."
                    )
        elif lower_workspaces and upper.allowed_paths:
            # If upper narrowed access to sub-paths, lower cannot omit `allowed_paths` to widen
            # back to full workspace roots unless upper already covers every lower workspace root.
            for ws in lower_workspaces:
                ws_root = self.canonicalize_root(ws)
                if not any(ws_root.is_relative_to(u_path) for u_path in upper_canonical):
                    raise PolicyViolation(
                        f"Agent `{lower.name}` omitted allowed_paths for workspace `{ws.name}`, "
                        f"which would widen access beyond {owner_label} allowed_paths."
                    )

        # Ensure upper itself doesn't reference invalid paths when upper_workspaces exist.
        _ = upper_workspaces

    def validate_spawn(
        self,
        mission: MissionSpec,
        parent: AgentSpec,
        child: AgentSpec,
        active_agents: Sequence[AgentSpec],
    ) -> None:
        """Enforce tree/budget bounds and monotonic permission attenuation for a proposed spawn."""
        if parent.status in _DISALLOWED_SPAWN_PARENT_STATUSES:
            raise PolicyViolation(
                f"Parent agent `{parent.agent_id}` has terminal status `{parent.status.value}` "
                "and cannot spawn sub-agents."
            )

        if child.mission_id and child.mission_id != mission.mission_id:
            raise PolicyViolation(
                f"Child mission_id `{child.mission_id}` does not match mission `{mission.mission_id}`."
            )

        if child.parent_id is not None and child.parent_id != parent.agent_id:
            raise PolicyViolation(
                f"Child parent_id `{child.parent_id}` does not match parent `{parent.agent_id}`."
            )

        # 1. Tree depth & active agent budget bounds
        expected_depth = parent.depth + 1
        if child.depth != expected_depth:
            raise PolicyViolation(
                f"Invalid child depth {child.depth} for `{child.name}`: expected {expected_depth} "
                f"(parent depth {parent.depth} + 1)."
            )
        if child.depth > mission.budget.max_tree_depth:
            raise PolicyViolation(
                f"Spawn depth {child.depth} exceeds mission max_tree_depth "
                f"({mission.budget.max_tree_depth})."
            )

        live_count = sum(
            1 for agent in active_agents if agent.status not in _TERMINAL_AGENT_STATUSES
        )
        if live_count >= mission.budget.max_spawned_agents:
            raise PolicyViolation(
                f"Active agent count ({live_count}) reached mission max_spawned_agents "
                f"({mission.budget.max_spawned_agents})."
            )

        # 2. Risk ceiling monotonicity
        if RISK_ORDER[child.risk_ceiling] > RISK_ORDER[parent.risk_ceiling]:
            raise PolicyViolation(
                f"Risk escalation rejected for `{child.name}`: child risk_ceiling "
                f"`{child.risk_ceiling.value}` exceeds parent `{parent.risk_ceiling.value}`."
            )

        # 3. Workspace subset & canonical path containment
        ws_by_id = {ws.id: ws for ws in mission.workspaces}
        unknown_ws = [wid for wid in child.workspace_ids if wid not in ws_by_id]
        if unknown_ws:
            raise PolicyViolation(
                f"Child `{child.name}` references unknown workspace_ids: {unknown_ws}."
            )

        if not set(child.workspace_ids).issubset(set(parent.workspace_ids)):
            extra_ws = sorted(set(child.workspace_ids) - set(parent.workspace_ids))
            raise PolicyViolation(
                f"Workspace escalation rejected for `{child.name}`: {extra_ws} not granted to parent."
            )

        self._validate_path_attenuation(
            owner_label="parent",
            upper=parent,
            lower=child,
            ws_by_id=ws_by_id,
        )

        # 4. Adapter, local tool, and MCP server subsetting
        if not set(child.allowed_adapters).issubset(set(parent.allowed_adapters)):
            extra_adapters = sorted(
                a.value for a in (set(child.allowed_adapters) - set(parent.allowed_adapters))
            )
            raise PolicyViolation(
                f"Adapter escalation rejected for `{child.name}`: {extra_adapters} not granted to parent."
            )

        if not set(child.allowed_local_tools).issubset(set(parent.allowed_local_tools)):
            extra_tools = sorted(set(child.allowed_local_tools) - set(parent.allowed_local_tools))
            raise PolicyViolation(
                f"Local tool escalation rejected for `{child.name}`: {extra_tools} not granted to parent."
            )

        if not set(child.allowed_mcp_servers).issubset(set(parent.allowed_mcp_servers)):
            extra_mcp = sorted(set(child.allowed_mcp_servers) - set(parent.allowed_mcp_servers))
            raise PolicyViolation(
                f"MCP server escalation rejected for `{child.name}`: {extra_mcp} not granted to parent."
            )

        if not set(child.allowed_integration_profiles).issubset(
            set(parent.allowed_integration_profiles)
        ):
            extra_profiles = sorted(
                set(child.allowed_integration_profiles) - set(parent.allowed_integration_profiles)
            )
            raise PolicyViolation(
                f"Integration profile escalation rejected for `{child.name}`: "
                f"{extra_profiles} not granted to parent."
            )

    def validate_update(
        self,
        mission: MissionSpec,
        parent: AgentSpec | None,
        existing: AgentSpec,
        updated: AgentSpec,
    ) -> None:
        """Validate an in-place agent spec update while strictly forbidding privilege escalation."""
        if updated.agent_id != existing.agent_id:
            raise PolicyViolation("Cannot change agent_id during agent update.")
        if updated.mission_id != existing.mission_id:
            raise PolicyViolation("Cannot change mission_id during agent update.")
        if updated.parent_id != existing.parent_id:
            raise PolicyViolation("Cannot change parent_id during agent update.")
        if updated.depth != existing.depth:
            raise PolicyViolation("Cannot change depth during agent update.")

        if existing.status == AgentStatus.TERMINATED and updated.status != AgentStatus.TERMINATED:
            raise PolicyViolation(f"Cannot reactivate terminated agent `{existing.agent_id}`.")
        if existing.status == AgentStatus.PROPOSED and updated.status not in {
            AgentStatus.PROPOSED,
            AgentStatus.TERMINATED,
        }:
            raise PolicyViolation(
                f"Cannot transition PROPOSED agent `{existing.agent_id}` to `{updated.status.value}` "
                "via update; explicit HITL approval is required."
            )
        if existing.status == AgentStatus.WAITING_HITL and updated.status in {
            AgentStatus.IDLE,
            AgentStatus.RUNNING,
        }:
            raise PolicyViolation(
                f"Cannot bypass HITL for WAITING_HITL agent `{existing.agent_id}` via update."
            )

        # Forbid privilege escalation relative to existing entitlements.
        if RISK_ORDER[updated.risk_ceiling] > RISK_ORDER[existing.risk_ceiling]:
            raise PolicyViolation(
                f"Privilege escalation rejected on update for `{existing.agent_id}`: "
                f"`{updated.risk_ceiling.value}` exceeds existing `{existing.risk_ceiling.value}`."
            )

        if not set(updated.workspace_ids).issubset(set(existing.workspace_ids)):
            extra_ws = sorted(set(updated.workspace_ids) - set(existing.workspace_ids))
            raise PolicyViolation(
                f"Workspace escalation rejected on update for `{existing.agent_id}`: {extra_ws}."
            )

        if not set(updated.allowed_adapters).issubset(set(existing.allowed_adapters)):
            extra_adapters = sorted(
                a.value for a in (set(updated.allowed_adapters) - set(existing.allowed_adapters))
            )
            raise PolicyViolation(
                f"Adapter escalation rejected on update for `{existing.agent_id}`: {extra_adapters}."
            )

        if not set(updated.allowed_local_tools).issubset(set(existing.allowed_local_tools)):
            extra_tools = sorted(
                set(updated.allowed_local_tools) - set(existing.allowed_local_tools)
            )
            raise PolicyViolation(
                f"Local tool escalation rejected on update for `{existing.agent_id}`: {extra_tools}."
            )

        if not set(updated.allowed_mcp_servers).issubset(set(existing.allowed_mcp_servers)):
            extra_mcp = sorted(set(updated.allowed_mcp_servers) - set(existing.allowed_mcp_servers))
            raise PolicyViolation(
                f"MCP server escalation rejected on update for `{existing.agent_id}`: {extra_mcp}."
            )

        if not set(updated.allowed_integration_profiles).issubset(
            set(existing.allowed_integration_profiles)
        ):
            extra_profiles = sorted(
                set(updated.allowed_integration_profiles)
                - set(existing.allowed_integration_profiles)
            )
            raise PolicyViolation(
                f"Integration profile escalation rejected on update for `{existing.agent_id}`: "
                f"{extra_profiles}."
            )

        ws_by_id = {ws.id: ws for ws in mission.workspaces}
        unknown_ws = [wid for wid in updated.workspace_ids if wid not in ws_by_id]
        if unknown_ws:
            raise PolicyViolation(
                f"Updated agent `{existing.agent_id}` references unknown workspaces: {unknown_ws}."
            )

        self._validate_path_attenuation(
            owner_label="existing",
            upper=existing,
            lower=updated,
            ws_by_id=ws_by_id,
        )

        # Also enforce containment under parent if provided.
        if parent is not None:
            if RISK_ORDER[updated.risk_ceiling] > RISK_ORDER[parent.risk_ceiling]:
                raise PolicyViolation(
                    f"Updated risk_ceiling `{updated.risk_ceiling.value}` exceeds parent "
                    f"`{parent.risk_ceiling.value}`."
                )
            if not set(updated.workspace_ids).issubset(set(parent.workspace_ids)):
                raise PolicyViolation("Updated workspace_ids exceed parent workspace_ids.")
            if not set(updated.allowed_adapters).issubset(set(parent.allowed_adapters)):
                raise PolicyViolation("Updated allowed_adapters exceed parent allowed_adapters.")
            if not set(updated.allowed_local_tools).issubset(set(parent.allowed_local_tools)):
                raise PolicyViolation(
                    "Updated allowed_local_tools exceed parent allowed_local_tools."
                )
            if not set(updated.allowed_mcp_servers).issubset(set(parent.allowed_mcp_servers)):
                raise PolicyViolation(
                    "Updated allowed_mcp_servers exceed parent allowed_mcp_servers."
                )
            if not set(updated.allowed_integration_profiles).issubset(
                set(parent.allowed_integration_profiles)
            ):
                raise PolicyViolation(
                    "Updated allowed_integration_profiles exceed parent allowed_integration_profiles."
                )
            self._validate_path_attenuation(
                owner_label="parent",
                upper=parent,
                lower=updated,
                ws_by_id=ws_by_id,
            )

    def validate_assignment(
        self,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
    ) -> None:
        """Verify agent lifecycle eligibility and that focus paths stay inside the agent's sandbox."""
        if agent.status in {
            AgentStatus.PROPOSED,
            AgentStatus.TERMINATED,
            AgentStatus.WAITING_HITL,
        }:
            raise PolicyViolation(
                f"Cannot assign task to agent `{agent.agent_id}` with status `{agent.status.value}`; "
                "explicit HITL approval or active status is required."
            )
        if not assignment.focus_paths:
            return
        ws_by_id = {ws.id: ws for ws in mission.workspaces}
        agent_workspaces = [ws_by_id[wid] for wid in agent.workspace_ids if wid in ws_by_id]
        allowed_roots = self._effective_allowed_paths(agent, ws_by_id)
        for fp in assignment.focus_paths:
            _, resolved = self.validate_path_in_workspaces(fp, agent_workspaces)
            if not any(resolved.is_relative_to(root) for root in allowed_roots):
                raise PolicyViolation(
                    f"Assignment focus_path `{fp}` (`{resolved}`) is outside allowed_paths for "
                    f"agent `{agent.agent_id}`."
                )

    def requires_hitl_for_spawn(self, agent: AgentSpec, mission: MissionSpec) -> bool:
        """Return True if spawning `agent` requires explicit human-in-the-loop approval.

        Read-only sub-agents scoped to READ_ONLY workspaces with at most EXECPLAN_EXPORT are
        auto-approved; any write risk ceiling, READ_WRITE workspace, or external write adapter
        triggers mandatory HITL approval.
        """
        if agent.risk_ceiling != RiskLevel.READ_ONLY:
            return True

        ws_by_id = {ws.id: ws for ws in mission.workspaces}
        for ws_id in agent.workspace_ids:
            ws = ws_by_id.get(ws_id)
            if ws is not None and ws.access_mode == WorkspaceAccessMode.READ_WRITE:
                return True

        return any(adapter != AdapterType.EXECPLAN_EXPORT for adapter in agent.allowed_adapters)

    def validate_work_orders(
        self,
        work_orders: list[WorkOrder],
        *,
        mission: MissionSpec | None = None,
        agent: AgentSpec | None = None,
    ) -> list[WorkOrder]:
        """Validate WorkOrders against agent entitlements and all registered GuardrailHooks."""
        if agent is not None:
            for wo in work_orders:
                if wo.adapter_type not in agent.allowed_adapters:
                    raise PolicyViolation(
                        f"WorkOrder `{wo.id}` requests adapter `{wo.adapter_type.value}`, "
                        f"which is not allowed for agent `{agent.agent_id}`."
                    )
                if RISK_ORDER[wo.risk_level] > RISK_ORDER[agent.risk_ceiling]:
                    raise PolicyViolation(
                        f"WorkOrder `{wo.id}` risk_level `{wo.risk_level.value}` exceeds agent "
                        f"`{agent.agent_id}` risk_ceiling `{agent.risk_ceiling.value}`."
                    )
                profile_id = (
                    wo.integration_profile_id or str(wo.payload.get("profile_id") or "").strip()
                )
                if (
                    profile_id
                    and agent.allowed_integration_profiles
                    and profile_id not in agent.allowed_integration_profiles
                ):
                    raise PolicyViolation(
                        f"WorkOrder `{wo.id}` requests integration profile `{profile_id}`, "
                        f"which is not allowed for agent `{agent.agent_id}`."
                    )
                if wo.adapter_type == AdapterType.MCP_TOOL and agent.allowed_mcp_servers:
                    srv_id = str(
                        wo.payload.get("server_id") or wo.integration_profile_id or ""
                    ).strip()
                    if srv_id and srv_id not in agent.allowed_mcp_servers:
                        raise PolicyViolation(
                            f"WorkOrder `{wo.id}` requests MCP server `{srv_id}`, "
                            f"which is not allowed for agent `{agent.agent_id}`."
                        )

        validated = list(work_orders)
        for hook in self._guardrails:
            validated = hook.validate_work_orders(validated, mission=mission, agent=agent)
        return validated
