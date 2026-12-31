"""Managed sub-agent lifecycle service with fail-closed PolicyEngine enforcement."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from agentteamgraph.agents.preset_loader import build_preset_agents, load_preset_definition
from agentteamgraph.core.llm import ModelRouter
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.prompt_compiler import compile_mission_manifest
from agentteamgraph.core.schemas import (
    AdapterType,
    AgentSpec,
    AgentStatus,
    ExecutionMode,
    MissionSpec,
    RiskLevel,
    SubAgentProfile,
    new_id,
    utc_now_iso,
)
from agentteamgraph.storage.app_store import AppStore


class AgentManagerService:
    """Shared control-plane service for mission initialization and managed agent lifecycle CRUD."""

    def __init__(self, store: AppStore, policy: PolicyEngine | None = None) -> None:
        self.store = store
        self.policy = policy or PolicyEngine()

    async def init_mission(
        self,
        *,
        prompt: str,
        workspace_paths: list[str],
        executive_role: str = "",
        preset: str | None = None,
        max_rounds: int = 3,
        router: ModelRouter | None = None,
        demo: bool = False,
        thread_id: str | None = None,
    ) -> tuple[MissionSpec, AgentSpec]:
        """Compile a mission manifest, persist mission & root executive agent, and spawn preset agents."""
        await self.store.initialize()
        normalized_preset = preset.strip() if preset and preset.strip() else None

        preset_def = load_preset_definition(normalized_preset) if normalized_preset else None
        effective_role = executive_role.strip() or (
            preset_def.executive_role if preset_def is not None else ""
        )

        mission, root_agent = await compile_mission_manifest(
            prompt,
            workspace_paths,
            executive_role=effective_role,
            preset=normalized_preset,
            max_rounds=max_rounds,
            router=router,
            demo=demo,
        )

        if preset_def is not None:
            merged_rules = list(dict.fromkeys([*mission.policy_rules, *preset_def.policy_rules]))
            merged_meta = {
                **mission.metadata,
                "preset_display_name": preset_def.display_name,
                "preset_guardrails": list(preset_def.guardrails),
                "preset_acceptance_templates": dict(preset_def.acceptance_templates),
            }
            mission = mission.model_copy(
                update={
                    "policy_rules": merged_rules,
                    "metadata": merged_meta,
                }
            )
            if preset_def.executive_system_prompt.strip():
                root_agent = root_agent.model_copy(
                    update={
                        "system_prompt": (
                            f"{preset_def.executive_system_prompt.strip()}\n\n"
                            f"Mission Objective: {mission.objective}"
                        )
                    }
                )

        effective_thread_id = thread_id or new_id("thread")
        await self.store.save_mission(mission, thread_id=effective_thread_id, status="active")
        await self.store.save_agent(root_agent)

        if normalized_preset is not None:
            preset_agents = build_preset_agents(normalized_preset, mission, root_agent)
            for candidate in preset_agents:
                active = await self.store.list_agents(mission_id=mission.mission_id)
                self.policy.validate_spawn(mission, root_agent, candidate, active)
                needs_hitl = self.policy.requires_hitl_for_spawn(candidate, mission)
                final_status = AgentStatus.PROPOSED if needs_hitl else AgentStatus.IDLE
                await self.store.save_agent(candidate.model_copy(update={"status": final_status}))

        return mission, root_agent

    async def spawn_agent(
        self,
        *,
        mission_id: str,
        parent_id: str,
        name: str,
        role: str,
        system_prompt: str,
        workspace_ids: list[str] | None = None,
        allowed_paths: list[str] | None = None,
        allowed_adapters: list[AdapterType] | None = None,
        allowed_local_tools: list[str] | None = None,
        allowed_mcp_servers: list[str] | None = None,
        allowed_integration_profiles: list[str] | None = None,
        risk_ceiling: RiskLevel = RiskLevel.READ_ONLY,
        mission: str = "",
        execution_mode: ExecutionMode = ExecutionMode.LANGGRAPH_PROMPT,
        pack_id: str | None = None,
        subagent_profiles: list[SubAgentProfile] | None = None,
        use_code_interpreter: bool = True,
        timeout_seconds: int = 180,
    ) -> tuple[AgentSpec, bool]:
        """Validate monotonic permission attenuation, persist child AgentSpec, and return (spec, requires_hitl)."""
        mission_spec = await self.store.get_mission(mission_id)
        if mission_spec is None:
            raise ValueError(f"Mission `{mission_id}` not found.")

        parent = await self.store.get_agent(parent_id)
        if parent is None:
            raise ValueError(f"Parent agent `{parent_id}` not found.")

        if parent.mission_id != mission_id:
            raise PolicyViolation(
                f"Parent agent `{parent_id}` belongs to mission `{parent.mission_id}`, "
                f"not `{mission_id}`."
            )

        effective_ws_ids = (
            list(parent.workspace_ids) if workspace_ids is None else list(workspace_ids)
        )
        effective_paths = self._resolve_default_child_paths(
            mission_spec=mission_spec,
            parent=parent,
            child_workspace_ids=effective_ws_ids,
            explicit_allowed_paths=allowed_paths,
        )
        effective_adapters = (
            [AdapterType.EXECPLAN_EXPORT] if allowed_adapters is None else list(allowed_adapters)
        )

        child = AgentSpec(
            mission_id=mission_id,
            parent_id=parent.agent_id,
            depth=parent.depth + 1,
            name=name.strip(),
            role=role.strip(),
            mission=mission.strip() or f"{role.strip()}: {name.strip()}",
            system_prompt=system_prompt.strip(),
            workspace_ids=effective_ws_ids,
            allowed_paths=effective_paths,
            allowed_adapters=effective_adapters,
            allowed_local_tools=list(allowed_local_tools or ()),
            allowed_mcp_servers=list(allowed_mcp_servers or ()),
            allowed_integration_profiles=list(allowed_integration_profiles or ()),
            risk_ceiling=risk_ceiling,
            execution_mode=execution_mode,
            pack_id=pack_id,
            subagent_profiles=list(subagent_profiles or ()),
            use_code_interpreter=use_code_interpreter,
            timeout_seconds=timeout_seconds,
            status=AgentStatus.PROPOSED,
            created_by=parent.agent_id,
        )

        active_agents = await self.store.list_agents(mission_id=mission_id)
        self.policy.validate_spawn(mission_spec, parent, child, active_agents)

        requires_hitl = self.policy.requires_hitl_for_spawn(child, mission_spec)
        final_status = AgentStatus.PROPOSED if requires_hitl else AgentStatus.IDLE
        final_child = child.model_copy(update={"status": final_status})
        await self.store.save_agent(final_child)
        return final_child, requires_hitl

    async def list_agents(
        self,
        *,
        mission_id: str | None = None,
        status: AgentStatus | None = None,
        parent_id: str | None = None,
    ) -> list[AgentSpec]:
        return await self.store.list_agents(
            mission_id=mission_id,
            status=status,
            parent_id=parent_id,
        )

    async def update_agent(
        self,
        agent_id: str,
        *,
        system_prompt: str | None = None,
        status: AgentStatus | None = None,
        allowed_paths: list[str] | None = None,
        timeout_seconds: int | None = None,
    ) -> AgentSpec:
        """Update a managed agent's prompt, status, path scope, or timeout without escalating privileges."""
        existing = await self.store.get_agent(agent_id)
        if existing is None:
            raise ValueError(f"Agent `{agent_id}` not found.")

        mission_spec = await self.store.get_mission(existing.mission_id)
        if mission_spec is None:
            raise ValueError(f"Mission `{existing.mission_id}` not found.")

        parent = (
            await self.store.get_agent(existing.parent_id)
            if existing.parent_id is not None
            else None
        )

        payload = existing.model_dump()
        payload["updated_at"] = utc_now_iso()
        if system_prompt is not None:
            payload["system_prompt"] = system_prompt
        if status is not None:
            payload["status"] = status
        if allowed_paths is not None:
            payload["allowed_paths"] = list(allowed_paths)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = timeout_seconds

        updated = AgentSpec.model_validate(payload)
        self.policy.validate_update(mission_spec, parent, existing, updated)
        await self.store.save_agent(updated)
        return updated

    async def terminate_agent(
        self,
        agent_id: str,
        *,
        reason: str = "terminated by executive",
        cascade: bool = True,
    ) -> list[AgentSpec]:
        """Terminate an agent and optionally cascade termination across all descendant sub-agents."""
        target = await self.store.get_agent(agent_id)
        if target is None:
            raise ValueError(f"Agent `{agent_id}` not found.")

        to_terminate: list[AgentSpec] = [target]
        if cascade:
            mission_agents = await self.store.list_agents(mission_id=target.mission_id)
            children_by_parent: dict[str, list[AgentSpec]] = {}
            for agent in mission_agents:
                if agent.parent_id is not None:
                    children_by_parent.setdefault(agent.parent_id, []).append(agent)

            queue: deque[AgentSpec] = deque([target])
            visited: set[str] = {target.agent_id}
            while queue:
                current = queue.popleft()
                for child in children_by_parent.get(current.agent_id, []):
                    if child.agent_id not in visited:
                        visited.add(child.agent_id)
                        to_terminate.append(child)
                        queue.append(child)

        terminated: list[AgentSpec] = []
        for spec in to_terminate:
            updated = await self.store.update_agent_status(
                spec.agent_id,
                AgentStatus.TERMINATED,
                termination_reason=reason,
            )
            if updated is not None:
                terminated.append(updated)
        return terminated

    async def get_agent_tree(self, mission_id: str | None = None) -> list[dict[str, Any]]:
        """Return a nested organizational tree of managed agents (for one mission or all missions)."""
        agents = await self.store.list_agents(mission_id=mission_id)
        nodes: dict[str, dict[str, Any]] = {
            agent.agent_id: {
                **agent.model_dump(mode="json"),
                "children": [],
            }
            for agent in agents
        }

        roots: list[dict[str, Any]] = []
        for agent in agents:
            node = nodes[agent.agent_id]
            if agent.parent_id and agent.parent_id in nodes:
                nodes[agent.parent_id]["children"].append(node)
            else:
                roots.append(node)
        return roots

    def _resolve_default_child_paths(
        self,
        *,
        mission_spec: MissionSpec,
        parent: AgentSpec,
        child_workspace_ids: list[str],
        explicit_allowed_paths: list[str] | None,
    ) -> list[str]:
        if explicit_allowed_paths is not None:
            return list(explicit_allowed_paths)
        if not child_workspace_ids:
            return []
        if not parent.allowed_paths:
            return []

        ws_by_id = {ws.id: ws for ws in mission_spec.workspaces}
        child_roots = [
            self.policy.canonicalize_root(ws_by_id[wid])
            for wid in child_workspace_ids
            if wid in ws_by_id
        ]
        if not child_roots:
            return []

        filtered: list[str] = []
        for raw_path in parent.allowed_paths:
            p = Path(raw_path).expanduser()
            resolved = p.resolve(strict=False)
            if any(resolved.is_relative_to(root) for root in child_roots):
                filtered.append(raw_path)
            elif not p.is_absolute():
                for root in child_roots:
                    if (root / p).resolve(strict=False).is_relative_to(root):
                        filtered.append(raw_path)
                        break
        return filtered
