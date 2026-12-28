"""Scoped prompt-driven sub-agent runner with PolicyEngine sandboxing and timeout enforcement."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field

from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AgentAssignment,
    AgentFeedback,
    AgentSpec,
    ExecutionMode,
    MissionSpec,
    PortfolioConfig,
    RepoTelemetry,
    TrackConfig,
    WorkOrder,
    WorkspaceMount,
)
from agentteamgraph.packs.registry import PackRegistry


class _SubAgentLLMFeedback(BaseModel):
    status: Literal["completed", "blocked", "failed"] = "completed"
    summary: str
    key_findings: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    needs_human_input: bool = False
    human_question: str = ""


class PromptSubAgentRunner:
    """Executes one scoped AgentAssignment within PolicyEngine boundaries and hard timeout."""

    def __init__(
        self,
        router: ModelRouter | None = None,
        policy: PolicyEngine | None = None,
        deep_runner: Any | None = None,
    ) -> None:
        self.router = router
        self.policy = policy or PolicyEngine()
        self._pack_registry = PackRegistry()
        self._deep_runner = deep_runner

    def _get_deep_runner(self) -> Any:
        if self._deep_runner is None:
            from agentteamgraph.agents.deep_runner import DeepAgentTeamLeadRunner

            self._deep_runner = DeepAgentTeamLeadRunner(
                router=self.router,
                policy=self.policy,
                fallback_runner=self,
            )
        return self._deep_runner

    async def run_assignment(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry] | None = None,
        demo_mode: bool = False,
    ) -> AgentFeedback:
        """Validate assignment path scope, run scoped specialist work, and enforce timeout."""
        if agent.execution_mode == ExecutionMode.DEEP_AGENT:
            deep_runner = self._get_deep_runner()
            result: AgentFeedback = await deep_runner.run_assignment(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
                demo_mode=demo_mode,
            )
            return result

        return await self.run_prompt_assignment(
            mission=mission,
            agent=agent,
            assignment=assignment,
            telemetry=telemetry,
            demo_mode=demo_mode,
        )

    async def run_prompt_assignment(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry] | None = None,
        demo_mode: bool = False,
    ) -> AgentFeedback:
        """Run the built-in LangGraph prompt/pack specialist path with PolicyEngine and timeout."""
        # Always enforce assignment path containment before running anything.
        self.policy.validate_assignment(mission, agent, assignment)

        try:
            return await asyncio.wait_for(
                self._execute_assignment(
                    mission=mission,
                    agent=agent,
                    assignment=assignment,
                    telemetry=telemetry or [],
                    demo_mode=demo_mode,
                ),
                timeout=float(agent.timeout_seconds),
            )
        except TimeoutError:
            return AgentFeedback(
                assignment_id=assignment.assignment_id,
                agent_id=agent.agent_id,
                agent_name=agent.name,
                round_index=assignment.round_index,
                status="failed",
                summary=(
                    f"Agent `{agent.name}` timed out after {agent.timeout_seconds}s "
                    f"while working on `{assignment.title}`."
                ),
                blockers=[f"Execution exceeded timeout_seconds={agent.timeout_seconds}."],
            )

    async def _execute_assignment(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
        demo_mode: bool,
    ) -> AgentFeedback:
        # Optional bridge for migrated v0.1 PACK_SUBGRAPH agents when portfolio tracks are present.
        if (
            agent.execution_mode == ExecutionMode.PACK_SUBGRAPH
            and agent.pack_id
            and mission.metadata.get("tracks")
            and mission.metadata.get("north_star")
        ):
            pack_feedback = await self._try_run_pack_subgraph(
                mission=mission,
                agent=agent,
                assignment=assignment,
                telemetry=telemetry,
            )
            if pack_feedback is not None:
                return pack_feedback

        scoped_workspaces = self._agent_workspaces(mission, agent)
        scoped_telemetry = self._filter_telemetry(scoped_workspaces, telemetry)
        evidence_paths = self._collect_safe_evidence_paths(
            scoped_workspaces=scoped_workspaces,
            agent=agent,
            assignment=assignment,
            telemetry=scoped_telemetry,
        )

        fallback_out = self._heuristic_output(
            mission=mission,
            agent=agent,
            assignment=assignment,
            telemetry=scoped_telemetry,
            evidence_paths=evidence_paths,
        )

        if self.router is not None and not demo_mode and not self.router.is_demo:
            telemetry_blob = "\n".join(
                (
                    f"- {t.repo_name} (lang={t.primary_language or 'unknown'}, "
                    f"tests={t.has_tests}, ci={t.has_ci}, "
                    f"backlog={t.backlog.completed}/{t.backlog.total}, "
                    f"signals={','.join(t.detected_signals)})"
                )
                for t in scoped_telemetry
            )
            criteria_blob = "\n".join(f"- {c}" for c in assignment.acceptance_criteria) or "- None"
            evidence_blob = "\n".join(f"- {p}" for p in evidence_paths) or "- (none discovered)"
            user_prompt = (
                f"Mission: {mission.title}\n"
                f"Mission Objective: {mission.objective}\n"
                f"Assignment Title: {assignment.title}\n"
                f"Instruction: {assignment.instruction}\n"
                f"Round: {assignment.round_index}\n"
                f"Acceptance Criteria:\n{criteria_blob}\n"
                f"Workspace Telemetry:\n{telemetry_blob or '- (no telemetry scanned)'}\n"
                f"Verified Safe Evidence Paths:\n{evidence_blob}\n"
                f"Output Contract: {agent.output_contract}"
            )
            llm_out = await self.router.structured_invoke(
                tier=agent.model_tier,
                schema=_SubAgentLLMFeedback,
                system_prompt=agent.system_prompt,
                user_prompt=user_prompt,
                fallback_factory=lambda: fallback_out,
            )
        else:
            llm_out = fallback_out

        # Filter LLM-returned evidence paths defensively to keep them free of denied patterns.
        safe_evidence = self._sanitize_evidence_paths(
            llm_out.evidence_paths or evidence_paths,
            scoped_workspaces,
        )
        return AgentFeedback(
            assignment_id=assignment.assignment_id,
            agent_id=agent.agent_id,
            agent_name=agent.name,
            round_index=assignment.round_index,
            status=llm_out.status,
            summary=llm_out.summary.strip() or fallback_out.summary,
            key_findings=llm_out.key_findings or fallback_out.key_findings,
            evidence_paths=safe_evidence,
            blockers=llm_out.blockers,
            needs_human_input=llm_out.needs_human_input,
            human_question=llm_out.human_question,
        )

    async def _try_run_pack_subgraph(
        self,
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
    ) -> AgentFeedback | None:
        if not agent.pack_id:
            return None
        try:
            pack = self._pack_registry.get(agent.pack_id)
        except KeyError:
            return None

        raw_tracks = mission.metadata.get("tracks", [])
        matching_track: TrackConfig | None = None
        for item in raw_tracks:
            track = TrackConfig.model_validate(item)
            if track.pack == agent.pack_id:
                matching_track = track
                break
        if matching_track is None:
            return None

        portfolio = PortfolioConfig.model_validate(
            {
                "founder_name": mission.metadata.get("founder_name", "Solo Builder"),
                "timezone": mission.metadata.get("timezone", "UTC"),
                "weekly_hours_budget": mission.metadata.get("weekly_hours_budget", 20.0),
                "north_star": mission.metadata["north_star"],
                "github": mission.metadata.get("github", {}),
                "tracks": raw_tracks,
                "adapters": mission.adapters.model_dump(mode="json"),
            }
        )
        track_repos = [
            t
            for t in telemetry
            if t.track_id == matching_track.id
            or t.repo_name in {r.name for r in matching_track.repos}
        ]
        subgraph = pack.build_subgraph(router=self.router)
        result: dict[str, Any] = await subgraph.ainvoke(
            {
                "track": matching_track,
                "portfolio": portfolio,
                "repos": track_repos,
                "north_star": portfolio.north_star,
                "weekly_hours_budget": portfolio.weekly_hours_budget,
                "focus_instruction": assignment.instruction,
            }
        )
        diagnosis = result["diagnosis"]
        raw_orders: list[WorkOrder] = result.get("work_orders", [])
        tagged_orders = [
            wo.model_copy(
                update={
                    "agent_id": agent.agent_id,
                    "workspace_id": agent.workspace_ids[0] if agent.workspace_ids else "",
                }
            )
            for wo in raw_orders
        ]
        return AgentFeedback(
            assignment_id=assignment.assignment_id,
            agent_id=agent.agent_id,
            agent_name=agent.name,
            round_index=assignment.round_index,
            status="completed",
            summary=f"[{diagnosis.stage.value}] {diagnosis.bottleneck}",
            key_findings=list(diagnosis.key_findings),
            evidence_paths=[r.repo_name for r in track_repos],
            proposed_work_orders=tagged_orders,
        )

    @staticmethod
    def _agent_workspaces(mission: MissionSpec, agent: AgentSpec) -> list[WorkspaceMount]:
        if not agent.workspace_ids:
            return []
        allowed = set(agent.workspace_ids)
        return [ws for ws in mission.workspaces if ws.id in allowed]

    @staticmethod
    def _filter_telemetry(
        workspaces: list[WorkspaceMount],
        telemetry: list[RepoTelemetry],
    ) -> list[RepoTelemetry]:
        if not telemetry:
            return []
        ws_ids = {ws.id for ws in workspaces}
        ws_names = {ws.name for ws in workspaces}
        matched = [t for t in telemetry if t.track_id in ws_ids or t.repo_name in ws_names]
        return matched or list(telemetry)

    def _collect_safe_evidence_paths(
        self,
        *,
        scoped_workspaces: list[WorkspaceMount],
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
    ) -> list[str]:
        collected: list[str] = []
        seen: set[str] = set()

        def _add(rel: str) -> None:
            if rel not in seen and len(collected) < 15:
                seen.add(rel)
                collected.append(rel)

        # 1. Add validated focus_paths first.
        for fp in assignment.focus_paths:
            try:
                ws, resolved = self.policy.validate_path_in_workspaces(fp, scoped_workspaces)
                root = self.policy.canonicalize_root(ws)
                rel = resolved.relative_to(root).as_posix()
                _add(f"{ws.name}/{rel}" if rel != "." else ws.name)
            except PolicyViolation:
                continue

        # 2. Sample safe top-level files from telemetry or mounted roots via PolicyEngine.
        for ws in scoped_workspaces:
            root = self.policy.canonicalize_root(ws)
            if not root.is_dir():
                continue
            try:
                entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                continue
            for entry in entries:
                if len(collected) >= 15:
                    break
                try:
                    resolved = self.policy.resolve_workspace_path(entry, ws)
                except PolicyViolation:
                    continue
                if agent.allowed_paths:
                    allowed_roots = [
                        self.policy.validate_path_in_workspaces(p, scoped_workspaces)[1]
                        for p in agent.allowed_paths
                    ]
                    if not any(
                        resolved.is_relative_to(ar) or ar.is_relative_to(resolved)
                        for ar in allowed_roots
                    ):
                        continue
                rel = resolved.relative_to(root).as_posix()
                _add(f"{ws.name}/{rel}")

        for item in telemetry:
            for fname in item.top_level_files[:5]:
                _add(f"{item.repo_name}/{fname}")

        return collected

    def _sanitize_evidence_paths(
        self,
        paths: list[str],
        workspaces: list[WorkspaceMount],
    ) -> list[str]:
        if not workspaces:
            return list(paths)
        safe: list[str] = []
        for raw in paths:
            candidate = raw.strip()
            if not candidate:
                continue
            # Strip optional `<ws.name>/` prefix when checking against mounted workspaces.
            stripped = candidate
            for ws in workspaces:
                prefix = f"{ws.name}/"
                if candidate.startswith(prefix):
                    stripped = candidate[len(prefix) :]
                    break
            try:
                self.policy.validate_path_in_workspaces(stripped, workspaces)
                safe.append(candidate)
            except PolicyViolation:
                # Allow pure workspace name citations without paths.
                if candidate in {ws.name for ws in workspaces}:
                    safe.append(candidate)
        return safe

    @staticmethod
    def _heuristic_output(
        *,
        mission: MissionSpec,
        agent: AgentSpec,
        assignment: AgentAssignment,
        telemetry: list[RepoTelemetry],
        evidence_paths: list[str],
    ) -> _SubAgentLLMFeedback:
        findings: list[str] = []
        blockers: list[str] = []

        for item in telemetry:
            if item.scan_error:
                blockers.append(f"Workspace `{item.repo_name}` scan error: {item.scan_error}")
                continue
            lang = item.primary_language or "unspecified language"
            test_label = "tests detected" if item.has_tests else "no automated tests detected"
            ci_label = "CI detected" if item.has_ci else "no CI workflow detected"
            findings.append(
                f"`{item.repo_name}` ({lang}): {len(item.top_level_files)} visible top-level entries, "
                f"{test_label}, {ci_label}."
            )
            if item.backlog.total > 0:
                findings.append(
                    f"`{item.repo_name}` backlog ({item.backlog.source_file}): "
                    f"{item.backlog.completed}/{item.backlog.total} completed "
                    f"({item.backlog.completion_pct}%)."
                )
            if item.backlog.blocked > 0:
                blockers.append(
                    f"`{item.repo_name}` has {item.backlog.blocked} blocked backlog item(s): "
                    f"{', '.join(item.backlog.blocked_items[:3])}."
                )

        if not findings:
            findings.append(
                f"Completed scoped `{agent.role}` inspection for `{assignment.title}` "
                f"(round {assignment.round_index}, dry_run={assignment.dry_run})."
            )
        if assignment.acceptance_criteria:
            findings.append(
                f"Evaluated {len(assignment.acceptance_criteria)} acceptance criterion/criteria "
                f"against mission `{mission.title}`."
            )

        summary = (
            f"[{agent.role}] Round {assignment.round_index} analysis complete for "
            f"`{assignment.title}` across {len(telemetry)} workspace(s); "
            f"identified {len(findings)} finding(s) and {len(blockers)} blocker(s)."
        )
        return _SubAgentLLMFeedback(
            status="blocked" if blockers else "completed",
            summary=summary,
            key_findings=findings[:6],
            evidence_paths=evidence_paths[:10],
            blockers=blockers,
        )
