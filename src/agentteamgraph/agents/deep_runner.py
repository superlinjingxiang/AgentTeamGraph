"""Deep Agents L1 Team Lead -> L2 Dynamic Subagent Team Members runner.

Integrates LangChain's optional `deepagents` harness and `langchain_quickjs`
`CodeInterpreterMiddleware` under AgentTeamGraph's fail-closed PolicyEngine,
strict workspace scoping, and graceful offline/demo fallback.
"""

from __future__ import annotations

import asyncio
import importlib.util
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from langgraph.errors import GraphInterrupt
from pydantic import BaseModel, Field

from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import DEFAULT_DENIED_GLOBS, PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    MissionSpec,
    RepoTelemetry,
    RiskLevel,
    WorkspaceMount,
)

if TYPE_CHECKING:
    from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner

SENSITIVE_DENY_PATHS: tuple[str, ...] = (
    "/.env*",
    "/**/.env*",
    "/.local",
    "/.local/**",
    "/**/.local",
    "/**/.local/**",
    "/.git",
    "/.git/**",
    "/**/.git",
    "/**/.git/**",
    "/*.pem",
    "/**/*.pem",
    "/*.key",
    "/**/*.key",
)

_DEFAULT_DENIED_SET: frozenset[str] = frozenset(DEFAULT_DENIED_GLOBS)
_UNSAFE_ROUTE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_DOT_RE = re.compile(r"\.{2,}")


class _DeepTeamLeadOutput(BaseModel):
    """Structured response contract returned by an L1 Deep Agent Team Lead."""

    status: Literal["completed", "blocked", "failed"] = "completed"
    summary: str
    key_findings: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    needs_human_input: bool = False
    human_question: str = ""


def is_deepagents_available() -> bool:
    """Return True if the optional `deepagents` package is importable at runtime."""
    if "deepagents" in sys.modules:
        return sys.modules["deepagents"] is not None
    try:
        return importlib.util.find_spec("deepagents") is not None
    except (ImportError, ValueError):
        return False


def is_quickjs_available() -> bool:
    """Return True if the optional `langchain_quickjs` package is importable at runtime."""
    if "langchain_quickjs" in sys.modules:
        return sys.modules["langchain_quickjs"] is not None
    try:
        return importlib.util.find_spec("langchain_quickjs") is not None
    except (ImportError, ValueError):
        return False


def _scoped_workspaces(
    mission: MissionSpec,
    agent: AgentSpec,
    *,
    strict: bool = False,
) -> list[WorkspaceMount]:
    if not agent.workspace_ids:
        return []
    ws_by_id = {ws.id: ws for ws in mission.workspaces}
    if strict:
        unknown_ids = [wid for wid in agent.workspace_ids if wid not in ws_by_id]
        if unknown_ids:
            raise PolicyViolation(
                f"Agent `{agent.name}` references unknown workspace_ids: {unknown_ids}."
            )
    allowed = set(agent.workspace_ids)
    return [ws for ws in mission.workspaces if ws.id in allowed]


def _sanitize_route_segment(raw: str, fallback_id: str) -> str:
    """Sanitize a workspace name into a single glob-safe, traversal-free virtual route segment."""

    def _clean(value: str) -> str:
        cleaned = _UNSAFE_ROUTE_CHARS_RE.sub("_", value.strip())
        cleaned = _MULTI_DOT_RE.sub("_", cleaned)
        return cleaned.strip("._-")

    segment = _clean(raw)
    if not segment or segment in {".", ".."}:
        segment = _clean(fallback_id) or "ws"
    return segment


def _workspace_route_names(workspaces: list[WorkspaceMount]) -> list[tuple[str, WorkspaceMount]]:
    """Assign deterministic, safe, single-segment, collision-free virtual route names."""
    base_pairs = [(_sanitize_route_segment(ws.name, ws.id), ws) for ws in workspaces]
    counts: dict[str, int] = {}
    for base, _ in base_pairs:
        counts[base] = counts.get(base, 0) + 1

    used: set[str] = set()
    resolved: list[tuple[str, WorkspaceMount]] = []
    for base, ws in base_pairs:
        ws_suffix = _sanitize_route_segment(ws.id, "ws")
        candidate = f"{base}_{ws_suffix}" if counts[base] > 1 else base
        if candidate in used:
            candidate = f"{base}_{ws_suffix}"
        counter = 2
        while candidate in used:
            candidate = f"{base}_{ws_suffix}_{counter}"
            counter += 1
        used.add(candidate)
        resolved.append((candidate, ws))
    return resolved


def _expand_custom_denied_glob(raw_glob: str) -> list[str]:
    """Expand a custom workspace denied glob into root-level and nested virtual deny patterns."""
    cleaned = raw_glob.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    if not cleaned:
        return []

    patterns: list[str] = []

    def _add(pat: str) -> None:
        if pat not in patterns:
            patterns.append(pat)

    if cleaned.startswith("**/"):
        tail = cleaned[3:]
        if tail:
            _add(f"/{tail}")
            _add(f"/{cleaned}")
            if tail.endswith("/**") and len(tail) > 3:
                dir_part = tail[:-3]
                _add(f"/{dir_part}")
                _add(f"/**/{dir_part}")
    else:
        _add(f"/{cleaned}")
        _add(f"/**/{cleaned}")
        if cleaned.endswith("/**") and len(cleaned) > 3:
            dir_part = cleaned[:-3]
            _add(f"/{dir_part}")
            _add(f"/**/{dir_part}")
    return patterns


def _resolve_allowed_virtual_scope(
    *,
    routed: list[tuple[str, WorkspaceMount]],
    agent: AgentSpec,
    policy: PolicyEngine,
) -> tuple[list[str], bool]:
    """Resolve `agent.allowed_paths` via PolicyEngine into virtual permission paths.

    Returns `(virtual_paths, is_narrowed)`. Raises `PolicyViolation` if any configured
    `allowed_path` escapes mounted workspaces or matches a denied glob.
    """
    workspaces = [ws for _, ws in routed]
    multi_workspace = len(routed) > 1

    if not agent.allowed_paths:
        if multi_workspace:
            return [f"/{route_name}/**" for route_name, _ in routed], False
        return ["/**"], False

    if not workspaces:
        raise PolicyViolation(
            f"Agent `{agent.name}` specifies allowed_paths without any mounted workspace_ids."
        )

    route_by_ws_id = {ws.id: route_name for route_name, ws in routed}
    virtual_paths: list[str] = []

    def _add(pat: str) -> None:
        if pat not in virtual_paths:
            virtual_paths.append(pat)

    for raw_path in agent.allowed_paths:
        ws, resolved = policy.validate_path_in_workspaces(raw_path, workspaces)
        root = policy.canonicalize_root(ws)
        rel = resolved.relative_to(root).as_posix()
        route_name = route_by_ws_id[ws.id]

        if rel == ".":
            _add(f"/{route_name}/**" if multi_workspace else "/**")
            continue

        virtual_prefix = f"/{route_name}/{rel}" if multi_workspace else f"/{rel}"
        is_file = resolved.is_file() or (not resolved.exists() and bool(resolved.suffix))
        _add(virtual_prefix)
        if not is_file:
            _add(f"{virtual_prefix}/**")

    is_narrowed = multi_workspace or ("/**" not in virtual_paths)
    return virtual_paths, is_narrowed


def build_deep_agent_permission_specs(
    mission: MissionSpec,
    agent: AgentSpec,
    *,
    policy: PolicyEngine | None = None,
) -> list[dict[str, Any]]:
    """Build first-match-wins `FilesystemPermission` specs for a Deep Agent Team Lead.

    Ordering (first-match-wins):
    1. Deny sensitive file/directory patterns (`.env*`, `.local`, `.local/**`, `.git`, `.git/**`,
       `/*.pem`, `/**/*.pem`, `/*.key`, `/**/*.key`, plus any custom `ws.denied_globs`) for both
       `read` and `write`.
    2. Allow `read` on PolicyEngine-validated mounted workspace / narrowed `allowed_paths` prefixes.
    3. If `agent.risk_ceiling == RiskLevel.READ_ONLY`: deny `write` on `/**` (plus catch-all
       deny `["read", "write"]` on `/**` whenever scope is multi-workspace or narrowed).
       Else (write-approved Team Lead): `interrupt` `["write"]` anchored on the allowed prefixes,
       followed by catch-all deny `["read", "write"]` on `/**` whenever multi-workspace or narrowed.
    """
    active_policy = policy or PolicyEngine()
    workspaces = _scoped_workspaces(mission, agent, strict=True)
    routed = _workspace_route_names(workspaces)

    deny_paths: list[str] = list(SENSITIVE_DENY_PATHS)
    for ws in workspaces:
        for raw_glob in ws.denied_globs:
            if raw_glob in _DEFAULT_DENIED_SET:
                continue
            for candidate in _expand_custom_denied_glob(raw_glob):
                if candidate not in deny_paths:
                    deny_paths.append(candidate)

    specs: list[dict[str, Any]] = [
        {
            "operations": ["read", "write"],
            "paths": deny_paths,
            "mode": "deny",
        }
    ]

    if not routed:
        if agent.allowed_paths:
            raise PolicyViolation(
                f"Agent `{agent.name}` specifies allowed_paths without any mounted workspace_ids."
            )
        # Fail-closed when no workspaces are mounted for the agent.
        specs.append(
            {
                "operations": ["read", "write"],
                "paths": ["/**"],
                "mode": "deny",
            }
        )
        return specs

    allowed_virtual_paths, needs_catchall_deny = _resolve_allowed_virtual_scope(
        routed=routed,
        agent=agent,
        policy=active_policy,
    )

    specs.append(
        {
            "operations": ["read"],
            "paths": allowed_virtual_paths,
            "mode": "allow",
        }
    )

    if agent.risk_ceiling == RiskLevel.READ_ONLY:
        specs.append(
            {
                "operations": ["write"],
                "paths": ["/**"],
                "mode": "deny",
            }
        )
        if needs_catchall_deny:
            specs.append(
                {
                    "operations": ["read", "write"],
                    "paths": ["/**"],
                    "mode": "deny",
                }
            )
    else:
        specs.append(
            {
                "operations": ["write"],
                "paths": allowed_virtual_paths,
                "mode": "interrupt",
            }
        )
        if needs_catchall_deny:
            specs.append(
                {
                    "operations": ["read", "write"],
                    "paths": ["/**"],
                    "mode": "deny",
                }
            )

    return specs


def build_subagent_dicts(
    agent: AgentSpec,
    *,
    router: ModelRouter | None = None,
) -> list[dict[str, Any]]:
    """Map `agent.subagent_profiles` to official Deep Agents `SubAgent` dicts."""
    subagents: list[dict[str, Any]] = []
    for profile in agent.subagent_profiles:
        entry: dict[str, Any] = {
            "name": profile.name,
            "description": profile.description,
            "system_prompt": profile.system_prompt,
            "mode": profile.mode,
        }
        if router is not None and not router.is_demo and profile.model_tier is not None:
            tier_model = router.get_chat_model(profile.model_tier)
            if tier_model is not None:
                entry["model"] = tier_model
        subagents.append(entry)
    return subagents


def build_deep_agent_backend(
    mission: MissionSpec,
    agent: AgentSpec,
    *,
    policy: PolicyEngine | None = None,
) -> Any:
    """Build a virtual-mode Deep Agents backend strictly scoped to `agent.workspace_ids`."""
    active_policy = policy or PolicyEngine()
    workspaces = _scoped_workspaces(mission, agent, strict=True)
    routed = _workspace_route_names(workspaces)

    # Validate any narrowed `agent.allowed_paths` fail-closed before constructing backends.
    if agent.allowed_paths:
        _resolve_allowed_virtual_scope(routed=routed, agent=agent, policy=active_policy)

    from deepagents.backends.composite import CompositeBackend
    from deepagents.backends.filesystem import FilesystemBackend
    from deepagents.backends.state import StateBackend

    if not routed:
        return StateBackend()

    if len(routed) == 1:
        _, ws = routed[0]
        root = active_policy.canonicalize_root(ws)
        return FilesystemBackend(root_dir=str(root), virtual_mode=True)

    routes: dict[str, Any] = {}
    for route_name, ws in routed:
        root = active_policy.canonicalize_root(ws)
        routes[f"/{route_name}/"] = FilesystemBackend(root_dir=str(root), virtual_mode=True)
    return CompositeBackend(default=StateBackend(), routes=routes)


def _extract_message_text(message: Any) -> str:
    content = (
        message.get("content", "") if isinstance(message, dict) else getattr(message, "content", "")
    )
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts).strip()
    return str(content).strip()


class DeepAgentTeamLeadRunner:
    """Executes an L1 `ExecutionMode.DEEP_AGENT` Team Lead with optional L2 sub-agent team members."""

    def __init__(
        self,
        router: ModelRouter | None = None,
        policy: PolicyEngine | None = None,
        fallback_runner: PromptSubAgentRunner | None = None,
    ) -> None:
        self.router = router
        self.policy = policy or PolicyEngine()
        self.fallback_runner = fallback_runner

    def _get_fallback_runner(self) -> PromptSubAgentRunner:
        if self.fallback_runner is not None:
            return self.fallback_runner
        from agentteamgraph.agents.prompt_runner import PromptSubAgentRunner

        self.fallback_runner = PromptSubAgentRunner(router=self.router, policy=self.policy)
        return self.fallback_runner

    async def _run_fallback(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
        demo_mode: bool,
        reason: str,
    ) -> AgentFeedback:
        fallback = self._get_fallback_runner()
        if hasattr(fallback, "run_prompt_assignment"):
            base_feedback = await fallback.run_prompt_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=demo_mode,
            )
        else:
            base_feedback = await fallback.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=demo_mode,
            )

        member_names = [profile.name for profile in agent.subagent_profiles]
        member_summary = (
            f"configured L2 subagent_profiles: {', '.join(member_names)}"
            if member_names
            else "no L2 subagent_profiles configured"
        )
        lead_annotation = (
            f"L1 Deep Agent Team Lead `{agent.name}` ran in graceful fallback ({reason}); "
            f"{member_summary}."
        )
        merged_findings = [lead_annotation, *base_feedback.key_findings]
        return base_feedback.model_copy(update={"key_findings": merged_findings})

    async def run_assignment(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry] | None = None,
        demo_mode: bool = False,
    ) -> AgentFeedback:
        """Validate policy scope and run the L1 Deep Agent Team Lead (with graceful fallback)."""
        # Always enforce assignment path containment before touching Deep Agents or fallback.
        self.policy.validate_assignment(mission, agent, assignment)
        scoped_telemetry = list(telemetry or ())

        if demo_mode or self.router is None or self.router.is_demo:
            return await self._run_fallback(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=scoped_telemetry,
                demo_mode=True,
                reason="demo_mode/offline router",
            )

        if not is_deepagents_available():
            return await self._run_fallback(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=scoped_telemetry,
                demo_mode=demo_mode,
                reason="optional `deepagents` extra not installed",
            )

        explicit_model = self.router.get_chat_model(agent.model_tier)
        if explicit_model is None:
            return await self._run_fallback(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=scoped_telemetry,
                demo_mode=True,
                reason="chat model unavailable",
            )

        from deepagents import FilesystemPermission, create_deep_agent

        backend = build_deep_agent_backend(mission, agent, policy=self.policy)
        permission_specs = build_deep_agent_permission_specs(mission, agent, policy=self.policy)
        permissions = [FilesystemPermission(**spec) for spec in permission_specs]
        subagents = build_subagent_dicts(agent, router=self.router)

        middleware: list[Any] = []
        if agent.use_code_interpreter and is_quickjs_available():
            try:
                from langchain_quickjs import CodeInterpreterMiddleware
            except ImportError:
                CodeInterpreterMiddleware = None
            if CodeInterpreterMiddleware is not None:
                middleware.append(CodeInterpreterMiddleware(ptc=["glob", "grep", "read_file"]))

        system_prompt = self._build_system_prompt(mission=mission, agent=agent)
        user_prompt = self._build_user_prompt(
            mission=mission,
            agent=agent,
            assignment=assignment,
            telemetry=scoped_telemetry,
        )

        deep_agent = create_deep_agent(
            model=explicit_model,
            system_prompt=system_prompt,
            subagents=subagents,
            backend=backend,
            permissions=permissions,
            middleware=middleware,
            response_format=_DeepTeamLeadOutput,
            name=agent.name,
        )

        try:
            raw_result = await asyncio.wait_for(
                deep_agent.ainvoke({"messages": [{"role": "user", "content": user_prompt}]}),
                timeout=float(agent.timeout_seconds),
            )
        except GraphInterrupt:
            # Propagate write-permission HITL interrupts cleanly to the parent LangGraph runtime.
            raise
        except TimeoutError:
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="failed",
                summary=(
                    f"Deep Agent Team Lead `{agent.name}` timed out after "
                    f"{agent.timeout_seconds}s while working on `{assignment.title}`."
                ),
                blockers=[f"Execution exceeded timeout_seconds={agent.timeout_seconds}."],
            )

        return self._convert_result(
            raw_result=raw_result,
            mission=mission,
            agent=agent,
            assignment=assignment,
        )

    @staticmethod
    def _build_system_prompt(*, mission: MissionSpec, agent: AgentSpec) -> str:
        workspaces = _scoped_workspaces(mission, agent)
        routed = _workspace_route_names(workspaces)
        if len(routed) > 1:
            ws_lines = [f"- `/{route_name}/` -> workspace `{ws.name}`" for route_name, ws in routed]
        elif len(routed) == 1:
            ws_lines = [f"- `/` -> workspace `{routed[0][1].name}`"]
        else:
            ws_lines = ["- (no local workspace mounted)"]

        parts = [
            agent.system_prompt.strip(),
            f"Team Lead Role: {agent.role} (L1 Deep Agent Team Lead)",
            f"Risk Ceiling: {agent.risk_ceiling.value}",
            "Mounted Virtual Workspaces:\n" + "\n".join(ws_lines),
            f"Output Contract: {agent.output_contract}",
        ]
        if agent.subagent_profiles:
            members = ", ".join(f"`{p.name}` ({p.mode})" for p in agent.subagent_profiles)
            parts.append(
                f"Configured L2 Team Members: {members}. Delegate focused sub-tasks when helpful "
                "and synthesize verified evidence into the structured output."
            )
        return "\n\n".join(p for p in parts if p)

    @staticmethod
    def _build_user_prompt(
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
    ) -> str:
        criteria_blob = "\n".join(f"- {c}" for c in assignment.acceptance_criteria) or "- None"
        focus_blob = "\n".join(f"- {p}" for p in assignment.focus_paths) or "- (all allowed paths)"
        telemetry_blob = "\n".join(
            f"- {t.repo_name} (lang={t.primary_language or 'unknown'}, tests={t.has_tests}, ci={t.has_ci})"
            for t in telemetry
        )
        return (
            f"Mission: {mission.title}\n"
            f"Mission Objective: {mission.objective}\n"
            f"Assignment Title: {assignment.title}\n"
            f"Instruction: {assignment.instruction}\n"
            f"Round: {assignment.round_index}\n"
            f"Focus Paths:\n{focus_blob}\n"
            f"Acceptance Criteria:\n{criteria_blob}\n"
            f"Workspace Telemetry:\n{telemetry_blob or '- (none)'}\n"
            f"Output Contract: {agent.output_contract}"
        )

    def _convert_result(
        self,
        *,
        raw_result: Any,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
    ) -> AgentFeedback:
        structured: _DeepTeamLeadOutput | None = None
        if isinstance(raw_result, _DeepTeamLeadOutput):
            structured = raw_result
        elif isinstance(raw_result, dict):
            raw_structured = raw_result.get("structured_response")
            if isinstance(raw_structured, _DeepTeamLeadOutput):
                structured = raw_structured
            elif isinstance(raw_structured, dict):
                structured = _DeepTeamLeadOutput.model_validate(raw_structured)

        if structured is None:
            summary_text = ""
            if isinstance(raw_result, dict):
                messages = raw_result.get("messages") or []
                if messages:
                    summary_text = _extract_message_text(messages[-1])
            if not summary_text:
                summary_text = str(raw_result).strip() or (
                    f"[{agent.role}] Completed Deep Agent assignment `{assignment.title}`."
                )
            structured = _DeepTeamLeadOutput(
                status="completed",
                summary=summary_text,
            )

        scoped_workspaces = _scoped_workspaces(mission, agent)
        safe_evidence = self._sanitize_evidence_paths(
            structured.evidence_paths,
            scoped_workspaces,
            agent=agent,
        )
        return AgentFeedback(
            assignment_id=assignment.assignment_id,
            agent_id=agent.agent_id,
            agent_name=agent.name,
            round_index=assignment.round_index,
            status=structured.status,
            summary=structured.summary.strip()
            or f"[{agent.role}] Completed Deep Agent assignment `{assignment.title}`.",
            key_findings=list(structured.key_findings),
            evidence_paths=safe_evidence,
            blockers=list(structured.blockers),
            needs_human_input=structured.needs_human_input,
            human_question=structured.human_question,
        )

    def _sanitize_evidence_paths(
        self,
        paths: list[str],
        workspaces: list[WorkspaceMount],
        *,
        agent: AgentSpec | None = None,
    ) -> list[str]:
        if not workspaces:
            return list(paths)

        routed = _workspace_route_names(workspaces)
        allowed_roots: list[Path] = []
        if agent is not None and agent.allowed_paths:
            for ap in agent.allowed_paths:
                _, resolved_ap = self.policy.validate_path_in_workspaces(ap, workspaces)
                allowed_roots.append(resolved_ap)
        else:
            allowed_roots = [self.policy.canonicalize_root(ws) for ws in workspaces]

        ws_by_prefix: list[tuple[str, WorkspaceMount]] = []
        for route_name, ws in routed:
            ws_by_prefix.append((f"{route_name}/", ws))
            if ws.name != route_name:
                ws_by_prefix.append((f"{ws.name}/", ws))

        ws_by_name: dict[str, WorkspaceMount] = {}
        for route_name, ws in routed:
            ws_by_name[route_name] = ws
            ws_by_name[ws.name] = ws

        safe: list[str] = []
        for raw in paths:
            candidate = raw.strip()
            if not candidate:
                continue
            normalized = candidate.lstrip("/")
            stripped = normalized
            target_workspaces = workspaces
            for prefix, ws in ws_by_prefix:
                if normalized.startswith(prefix):
                    stripped = normalized[len(prefix) :]
                    target_workspaces = [ws]
                    break
            try:
                _, resolved = self.policy.validate_path_in_workspaces(stripped, target_workspaces)
                if any(resolved.is_relative_to(ar) for ar in allowed_roots):
                    safe.append(candidate)
            except PolicyViolation:
                bare_name = normalized.rstrip("/")
                matched_ws = ws_by_name.get(bare_name)
                if matched_ws is not None:
                    ws_root = self.policy.canonicalize_root(matched_ws)
                    if any(ws_root.is_relative_to(ar) for ar in allowed_roots):
                        safe.append(candidate)
        return safe
