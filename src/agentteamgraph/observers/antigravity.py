"""Read-only Antigravity conversation transcript observer."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.observers.base import (
    BaseSessionObserver,
    ObservedEvent,
    ObservedSessionDetail,
    ObservedSessionStatus,
    ObservedSessionSummary,
    ObservedStep,
    ObservedSubagentRef,
    ObservedTokenUsage,
    ObservedToolCall,
    ObserverSourceStatus,
)
from agentteamgraph.observers.utils import (
    DEFAULT_TAIL_READ_BYTES,
    SAFE_SESSION_ID_RE,
    clean_topic_title,
    compact_command_preview,
    derive_current_task,
    derive_mission_label,
    extract_file_targets_from_command,
    extract_path_basename,
    extract_system_brief_excerpt,
    filter_active_hierarchy,
    humanize_tool_action,
    infer_activity_phase,
    is_trivial_reply,
    parse_iso_epoch,
    read_head_and_tail_lines,
    record_active_target,
    redact_preview,
    select_session_tree_ids,
)

_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_CONVERSATION_ID_RE = re.compile(r'"conversationId"\s*:\s*"([0-9a-fA-F\-]{8,})"')
_SYSTEM_SENDER_RE = re.compile(r"\bsender=([0-9a-fA-F\-]{8,})")
_SWARM_ROLE_RE = re.compile(r"\bfor\s+@([a-zA-Z0-9_\-]{1,40})\b")
_TRANSCRIPT_REL_PATH = Path(".system_generated") / "logs" / "transcript.jsonl"
_SWARM_PLAN_REL_PATH = Path(".system_generated") / "swarm" / "plan.json"
_FILE_ARG_TOOLS = frozenset(
    {
        "read_file",
        "edit_file",
        "write_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
    }
)
_SEARCH_ARG_TOOLS = frozenset({"grep_search", "find_by_name", "list_dir"})
_BROWSER_TOOL_PREFIXES = (
    "browser",
    "playwright",
    "open_browser",
    "click_browser",
    "capture_browser",
    "scroll_browser",
    "type_browser",
)


@dataclass
class _AntigravityWorkContext:
    """Transient work metadata used to recompute derived fields after cache/metadata refreshes."""

    recent_tools: list[tuple[ObservedToolCall, str]]
    latest_tool_action: str
    latest_meaningful_tool_action: str
    official_title: str
    fallback_title: str
    brief_excerpt: str = ""

    def clone(self) -> _AntigravityWorkContext:
        return _AntigravityWorkContext(
            recent_tools=[(tc.model_copy(deep=True), hint) for tc, hint in self.recent_tools],
            latest_tool_action=self.latest_tool_action,
            latest_meaningful_tool_action=self.latest_meaningful_tool_action,
            official_title=self.official_title,
            fallback_title=self.fallback_title,
            brief_excerpt=self.brief_excerpt,
        )


def _decode_arg(raw: Any) -> Any:
    """Antigravity compact transcript logs often JSON-encode individual tool arg strings."""
    if not isinstance(raw, str):
        return raw
    stripped = raw.strip()
    if not stripped:
        return ""
    if stripped[0] in {'"', "[", "{", "t", "f", "n"} or stripped[0].isdigit() or stripped[0] == "-":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            return raw
    return raw


def _extract_user_text(content: str) -> str:
    match = _USER_REQUEST_RE.search(content)
    if match:
        return match.group(1).strip()
    return content.strip()


def _extract_workspace_from_metadata(
    metadata: dict[str, Any], *, secrets: SecretResolver | None
) -> str:
    for key in ("workspacePath", "workspaceUri", "cwd"):
        raw = str(metadata.get(key) or "").strip()
        if raw:
            leaf = extract_path_basename(raw, secrets=secrets)
            if leaf:
                return leaf
    for list_key in ("workspaces", "workspaceUris"):
        raw_list = metadata.get(list_key)
        if not isinstance(raw_list, list):
            continue
        for entry in raw_list:
            if isinstance(entry, str) and entry.strip():
                leaf = extract_path_basename(entry, secrets=secrets)
                if leaf:
                    return leaf
            elif isinstance(entry, dict):
                cand = str(
                    entry.get("name")
                    or entry.get("path")
                    or entry.get("uri")
                    or entry.get("workspaceUri")
                    or ""
                ).strip()
                if cand:
                    leaf = extract_path_basename(cand, secrets=secrets)
                    if leaf:
                        return leaf
    return ""


def _summarize_tool_call(
    raw_call: dict[str, Any],
    *,
    secrets: SecretResolver | None,
) -> tuple[
    ObservedToolCall,
    str | None,
    list[ObservedStep] | None,
    ObservedSubagentRef | None,
    list[str],
    str,
]:
    name = str(raw_call.get("name") or "unknown")
    lower = name.lower()
    args_raw = raw_call.get("args")
    args: dict[str, Any] = args_raw if isinstance(args_raw, dict) else {}

    focus_update: str | None = None
    steps_update: list[ObservedStep] | None = None
    subagent_stub: ObservedSubagentRef | None = None
    file_targets: list[str] = []
    phase_hint = ""
    summary = ""
    target = ""

    if lower == "update_focus":
        focus_val = str(_decode_arg(args.get("focus", "")) or "").strip()
        if focus_val:
            focus_update = redact_preview(focus_val, secrets=secrets, max_len=140)
            summary = focus_update
    elif lower == "update_steps":
        raw_steps = _decode_arg(args.get("steps"))
        if isinstance(raw_steps, list):
            parsed_steps: list[ObservedStep] = []
            for item in raw_steps:
                if isinstance(item, dict) and item.get("title"):
                    parsed_steps.append(
                        ObservedStep(
                            title=redact_preview(str(item["title"]), secrets=secrets, max_len=100),
                            status=str(item.get("status") or "pending"),
                        )
                    )
            if parsed_steps:
                steps_update = parsed_steps
                done = sum(1 for s in parsed_steps if s.status == "done")
                summary = f"更新步骤进度 ({done}/{len(parsed_steps)})"
    elif lower == "run_command":
        tool_summary = str(_decode_arg(args.get("toolSummary", "")) or "").strip()
        command_line = str(
            _decode_arg(args.get("CommandLine", "")) or _decode_arg(args.get("command", "")) or ""
        ).strip()
        if tool_summary:
            summary = redact_preview(tool_summary, secrets=secrets, max_len=90)
        elif command_line:
            summary = compact_command_preview(command_line, secrets=secrets, max_len=90)
        else:
            summary = "执行命令"
        if command_line:
            file_targets.extend(extract_file_targets_from_command(command_line, secrets=secrets))
        phase_hint = redact_preview(f"{tool_summary} {command_line}", secrets=secrets, max_len=200)
    elif lower in _FILE_ARG_TOOLS:
        raw_path = (
            args.get("Path")
            or args.get("AbsolutePath")
            or args.get("TargetFile")
            or args.get("path")
            or args.get("file_path")
            or ""
        )
        path_val = str(_decode_arg(raw_path) or "").strip()
        if path_val:
            target = extract_path_basename(path_val, secrets=secrets)
            if target:
                file_targets.append(target)
                summary = target
            else:
                summary = name
        else:
            summary = name
    elif lower in _SEARCH_ARG_TOOLS:
        raw_path = (
            args.get("SearchPath")
            or args.get("SearchDirectory")
            or args.get("DirectoryPath")
            or args.get("Path")
            or ""
        )
        raw_query = args.get("Query") or args.get("Pattern") or ""
        path_val = str(_decode_arg(raw_path) or "").strip()
        query_val = str(_decode_arg(raw_query) or "").strip()
        if path_val:
            target = extract_path_basename(path_val, secrets=secrets)
        if query_val:
            summary = redact_preview(query_val, secrets=secrets, max_len=80)
        elif target:
            summary = target
        else:
            summary = name
    elif lower == "call_mcp_tool":
        server = str(_decode_arg(args.get("ServerName", "")) or "").strip()
        tool = str(_decode_arg(args.get("ToolName", "")) or "").strip()
        raw_target = f"{server}.{tool}" if server and tool else (tool or server)
        target = redact_preview(raw_target, secrets=secrets, max_len=64)
        summary = target or name
        if target:
            file_targets.append(target)
    elif lower == "read_resource":
        server = str(_decode_arg(args.get("ServerName", "")) or "").strip()
        uri = str(_decode_arg(args.get("Uri", "")) or "").strip()
        uri_leaf = extract_path_basename(uri, secrets=secrets) if uri else ""
        raw_target = f"{server}:{uri_leaf}" if server and uri_leaf else (server or uri_leaf)
        target = redact_preview(raw_target, secrets=secrets, max_len=64)
        summary = target or name
        if target:
            file_targets.append(target)
    elif lower == "invoke_subagent":
        role = str(_decode_arg(args.get("Role", "")) or "").strip()
        type_name = str(_decode_arg(args.get("TypeName", "")) or "").strip()
        model = str(_decode_arg(args.get("Model", "")) or "").strip()
        prompt_val = str(_decode_arg(args.get("Prompt", "")) or "").strip()
        label_val = role or type_name or "subagent"
        summary = redact_preview(label_val, secrets=secrets, max_len=80)
        target = redact_preview(label_val, secrets=secrets, max_len=64)
        subagent_stub = ObservedSubagentRef(
            conversation_id="",
            role=redact_preview(role, secrets=secrets, max_len=80),
            type_name=redact_preview(type_name, secrets=secrets, max_len=40),
            model=redact_preview(model, secrets=secrets, max_len=40),
            prompt_preview=redact_preview(prompt_val, secrets=secrets, max_len=180),
        )
    elif lower == "define_subagent":
        sub_name = str(_decode_arg(args.get("Name", "")) or "").strip()
        summary = redact_preview(sub_name or name, secrets=secrets, max_len=80)
        target = redact_preview(sub_name, secrets=secrets, max_len=64)
    elif lower == "swarm":
        action = str(_decode_arg(args.get("action", "")) or "").strip()
        member = str(_decode_arg(args.get("name", "")) or "").strip()
        target = redact_preview(member, secrets=secrets, max_len=48)
        summary = redact_preview(
            f"{action} {member}".strip() or "swarm", secrets=secrets, max_len=80
        )
    elif lower in {"send_message", "post_message"}:
        recipient = str(_decode_arg(args.get("Recipient", "")) or "").strip()
        target = recipient[:8] + "…" if len(recipient) > 10 else recipient
        summary = target or "发送消息"
    elif lower in {"search_web", "read_url_content"}:
        query = str(_decode_arg(args.get("query") or args.get("Url") or "") or "").strip()
        summary = redact_preview(query, secrets=secrets, max_len=80)
    elif lower == "manage_task":
        action = str(_decode_arg(args.get("Action", "")) or "").strip()
        summary = action or "manage_task"
    elif lower.startswith(_BROWSER_TOOL_PREFIXES) or "browser_subagent" in lower:
        hint = str(
            _decode_arg(
                args.get("TaskName") or args.get("Url") or args.get("url") or args.get("Task") or ""
            )
            or ""
        ).strip()
        summary = redact_preview(hint or name, secrets=secrets, max_len=80)
    else:
        summary = name

    return (
        ObservedToolCall(name=name, summary=summary, target=target),
        focus_update,
        steps_update,
        subagent_stub,
        file_targets,
        phase_hint,
    )


def _scan_full_subagent_refs(
    path: Path, *, secrets: SecretResolver | None
) -> list[ObservedSubagentRef]:
    """Fast line-filtered pass preserving parent->child links even when transcripts exceed tail window."""
    pending: list[ObservedSubagentRef] = []
    found: list[ObservedSubagentRef] = []
    seen: set[str] = set()
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "invoke_subagent" not in line and "Created the following subagent:" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                rec_type = str(obj.get("type") or "")
                created_at = str(obj.get("created_at") or "")
                if rec_type == "PLANNER_RESPONSE":
                    raw_tools = obj.get("tool_calls")
                    if isinstance(raw_tools, list):
                        for tc in raw_tools:
                            if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                                _, _, _, stub, _, _ = _summarize_tool_call(tc, secrets=secrets)
                                if stub is not None:
                                    stub.spawned_at = created_at
                                    pending.append(stub)
                elif rec_type == "GENERIC":
                    content_str = str(obj.get("content") or "")
                    if "Created the following subagent:" in content_str:
                        cid_match = _CONVERSATION_ID_RE.search(content_str)
                        if cid_match:
                            cid = cid_match.group(1)
                            stub = (
                                pending.pop(0)
                                if pending
                                else ObservedSubagentRef(conversation_id=cid, spawned_at=created_at)
                            )
                            stub.conversation_id = cid
                            if cid not in seen:
                                seen.add(cid)
                                found.append(stub)
    except OSError:
        return []
    return found


class AntigravityTranscriptObserver(BaseSessionObserver):
    """Read-only observer over documented Antigravity `brain/<id>/.system_generated/logs/transcript.jsonl`."""

    source_id = "antigravity"
    label = "Antigravity"

    def __init__(
        self,
        brain_dir: Path | None,
        *,
        active_window_seconds: int = 120,
        secrets: SecretResolver | None = None,
        enable_live_service: bool = True,
    ) -> None:
        self.brain_dir = brain_dir
        self.active_window_seconds = max(15, active_window_seconds)
        self.secrets = secrets
        self.enable_live_service = enable_live_service
        self._meta_cache: dict[str, dict[str, Any]] = {}
        self._meta_fetched_at: float = 0.0
        self._single_meta_cache: dict[str, dict[str, Any] | None] = {}
        self._parsed_cache: dict[
            tuple[str, float, int], tuple[ObservedSessionDetail, _AntigravityWorkContext]
        ] = {}
        self._swarm_plan_cache: dict[str, tuple[float, str, dict[str, str]]] = {}

    def _call_conversation_service(
        self, method: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not self.enable_live_service:
            return None
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if not addr or not csrf:
            return None
        url = f"http://{addr}/product.v1.ConversationService/{method}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
        except (OSError, urllib.error.URLError, ValueError):
            return None

    def _get_service_metadata(self) -> dict[str, dict[str, Any]]:
        now = time.time()
        if now - self._meta_fetched_at < 4.0 and self._meta_cache:
            return self._meta_cache
        data = self._call_conversation_service(
            "ListConversations",
            {"pageSize": 100, "includeArchived": False},
        )
        self._meta_fetched_at = now
        if data is None:
            return self._meta_cache
        convs = data.get("conversations")
        if isinstance(convs, list):
            fresh: dict[str, dict[str, Any]] = {}
            for item in convs:
                if isinstance(item, dict) and item.get("id"):
                    fresh[str(item["id"])] = item
            self._meta_cache = fresh
        return self._meta_cache

    def _get_single_conversation_meta(self, session_id: str) -> dict[str, Any] | None:
        if session_id in self._single_meta_cache:
            return self._single_meta_cache[session_id]
        data = self._call_conversation_service("GetConversation", {"conversationId": session_id})
        if isinstance(data, dict) and data.get("id"):
            self._single_meta_cache[session_id] = data
            return data
        self._single_meta_cache[session_id] = None
        return None

    @staticmethod
    def _read_artifact_heading(brain_session_dir: Path) -> str:
        for name in ("implementation_plan.md", "task.md"):
            cand = brain_session_dir / name
            if not cand.is_file():
                continue
            try:
                for line in cand.read_text(encoding="utf-8", errors="ignore").splitlines()[:8]:
                    stripped = line.strip()
                    if stripped.startswith("# "):
                        return stripped[2:].strip()
            except OSError:
                continue
        return ""

    def _read_swarm_plan(self, session_id: str) -> tuple[str, dict[str, str]]:
        """Read optional `<brain_dir>/<session_id>/.system_generated/swarm/plan.json` (read-only)."""
        if not self._is_available() or not SAFE_SESSION_ID_RE.match(session_id):
            return "", {}
        assert self.brain_dir is not None
        plan_path = (self.brain_dir / session_id / _SWARM_PLAN_REL_PATH).resolve()
        brain_root = self.brain_dir.resolve()
        if not plan_path.is_relative_to(brain_root) or not plan_path.is_file():
            return "", {}
        try:
            mtime = plan_path.stat().st_mtime
        except OSError:
            return "", {}

        cached = self._swarm_plan_cache.get(session_id)
        if cached is not None and cached[0] == mtime:
            return cached[1], cached[2]

        try:
            raw = json.loads(plan_path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            return "", {}
        if not isinstance(raw, dict):
            return "", {}

        goal_title = ""
        goal_obj = raw.get("goal")
        if isinstance(goal_obj, dict):
            raw_title = str(goal_obj.get("title") or "").strip()
            if raw_title:
                goal_title = clean_topic_title(raw_title, secrets=self.secrets, max_len=64)

        tasks: dict[str, str] = {}
        tasks_obj = raw.get("tasks")
        if isinstance(tasks_obj, dict):
            for key, val in tasks_obj.items():
                if not isinstance(key, str) or not isinstance(val, str):
                    continue
                norm_key = key.strip().lstrip("@")
                cleaned_val = clean_topic_title(val, secrets=self.secrets, max_len=80)
                if norm_key and cleaned_val:
                    tasks[norm_key] = cleaned_val

        if len(self._swarm_plan_cache) > 128:
            self._swarm_plan_cache.clear()
        self._swarm_plan_cache[session_id] = (mtime, goal_title, tasks)
        return goal_title, tasks

    @staticmethod
    def _lookup_swarm_plan_task(tasks: dict[str, str], role: str) -> str:
        if not tasks or not role.strip():
            return ""
        norm = role.strip().lstrip("@")
        if norm in tasks:
            return tasks[norm]
        lower_map = {k.lower(): v for k, v in tasks.items()}
        if norm.lower() in lower_map:
            return lower_map[norm.lower()]
        # Support numbered worker copies (`worker-1` -> `worker`).
        base_match = re.match(r"^(.+)-\d+$", norm)
        if base_match:
            base = base_match.group(1).lower()
            if base in lower_map:
                return lower_map[base]
        return ""

    def _is_available(self) -> bool:
        return self.brain_dir is not None and self.brain_dir.is_dir()

    def _iter_transcript_paths(self, *, scan_limit: int = 60) -> list[tuple[str, Path, float]]:
        if not self._is_available():
            return []
        assert self.brain_dir is not None

        candidates: list[tuple[str, Path, float]] = []
        try:
            for entry in self.brain_dir.iterdir():
                if not entry.is_dir():
                    continue
                if not SAFE_SESSION_ID_RE.match(entry.name):
                    continue
                transcript_path = entry / _TRANSCRIPT_REL_PATH
                if not transcript_path.is_file():
                    continue
                try:
                    mtime = transcript_path.stat().st_mtime
                except OSError:
                    continue
                candidates.append((entry.name, transcript_path, mtime))
        except OSError:
            return []

        candidates.sort(key=lambda item: item[2], reverse=True)
        return candidates[:scan_limit]

    def _apply_work_fields(
        self,
        item: ObservedSessionDetail,
        ctx: _AntigravityWorkContext,
        *,
        parent_mission_label: str = "",
        plan_task: str = "",
    ) -> None:
        item.activity_phase = infer_activity_phase(
            status=item.status,
            latest_event_kind=item.latest_event_kind,
            recent_tools=ctx.recent_tools,
            role=item.role,
            agent_type=item.agent_type,
            current_focus=item.current_focus,
            steps=item.steps,
        )
        preferred_tool_action = ctx.latest_meaningful_tool_action or ctx.latest_tool_action
        item.current_task = derive_current_task(
            steps=item.steps,
            current_focus=item.current_focus,
            latest_tool_action=preferred_tool_action,
            activity_phase=item.activity_phase,
            is_subagent=item.is_subagent,
            role=item.role,
            official_title=ctx.official_title,
            fallback_title=ctx.fallback_title,
            secrets=self.secrets,
            plan_task=plan_task,
            brief_excerpt=ctx.brief_excerpt,
        )
        item.mission_label = derive_mission_label(
            official_title=ctx.official_title,
            workspace=item.workspace,
            is_subagent=item.is_subagent,
            parent_mission_label=parent_mission_label,
            fallback_title=ctx.fallback_title,
            secrets=self.secrets,
            plan_task=plan_task,
        )

    def _parse_session(
        self,
        session_id: str,
        path: Path,
        mtime: float,
        *,
        events_limit: int = 80,
    ) -> tuple[ObservedSessionDetail, _AntigravityWorkContext]:
        head_lines, tail_lines = read_head_and_tail_lines(path, head_limit=8)

        first_user_title = ""
        latest_user_title = ""
        is_subagent_hint = False
        parent_session_hint: str | None = None
        role_hint = ""
        agent_type_hint = ""
        brief_excerpt = ""
        first_system_preview = ""
        for raw in head_lines:
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            rec_type = str(obj.get("type") or "")
            if rec_type == "USER_INPUT" and not first_user_title:
                extracted = _extract_user_text(str(obj.get("content") or ""))
                first_user_title = clean_topic_title(extracted, secrets=self.secrets, max_len=64)
                break
            if rec_type == "SYSTEM_MESSAGE" and not first_system_preview:
                is_subagent_hint = True
                sys_content = str(obj.get("content") or "")
                sender_match = _SYSTEM_SENDER_RE.search(sys_content)
                if sender_match:
                    cand_parent = sender_match.group(1)
                    if cand_parent != session_id and SAFE_SESSION_ID_RE.match(cand_parent):
                        parent_session_hint = cand_parent
                role_match = _SWARM_ROLE_RE.search(sys_content)
                if role_match:
                    role_hint = redact_preview(
                        role_match.group(1), secrets=self.secrets, max_len=64
                    )
                    agent_type_hint = "swarm_worker"
                brief_excerpt = extract_system_brief_excerpt(
                    sys_content,
                    secrets=self.secrets,
                    max_len=72,
                )
                first_system_preview = role_hint or brief_excerpt

        title = (
            first_user_title
            or role_hint
            or first_system_preview
            or (f"Subagent {session_id[:8]}" if is_subagent_hint else f"Session {session_id[:8]}")
        )

        current_focus = ""
        current_thought = ""
        steps: list[ObservedStep] = []
        recent_thoughts: list[ObservedEvent] = []
        active_files: list[str] = []
        recent_tools: list[tuple[ObservedToolCall, str]] = []
        latest_tool_action = ""
        latest_meaningful_tool_action = ""
        model = ""
        latest_action = ""
        latest_event_kind = ""
        last_activity_at = ""
        last_epoch = mtime
        step_count = 0
        tool_call_count = 0
        error_count = 0
        tokens = ObservedTokenUsage()
        pending_subagent_stubs: list[ObservedSubagentRef] = []
        subagents: list[ObservedSubagentRef] = []
        seen_subagent_ids: set[str] = set()
        events: list[ObservedEvent] = []

        for raw in tail_lines:
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            step_index = int(obj.get("step_index", step_count))
            step_count = max(step_count, step_index + 1)
            created_at = str(obj.get("created_at") or "")
            if created_at:
                last_activity_at = created_at
                parsed_ts = parse_iso_epoch(created_at)
                if parsed_ts is not None:
                    last_epoch = max(last_epoch, parsed_ts)

            rec_type = str(obj.get("type") or "")
            rec_status = str(obj.get("status") or "DONE")
            exit_code_raw = obj.get("exit_code")
            exit_code = int(exit_code_raw) if isinstance(exit_code_raw, int) else None

            if obj.get("model"):
                model = str(obj["model"])

            if isinstance(obj.get("input_tokens"), int):
                tokens.input_tokens += obj["input_tokens"]
            if isinstance(obj.get("cache_read_tokens"), int):
                tokens.cache_read_tokens += obj["cache_read_tokens"]
            if isinstance(obj.get("output_tokens"), int):
                tokens.output_tokens += obj["output_tokens"]

            if rec_type == "USER_INPUT":
                user_text = _extract_user_text(str(obj.get("content") or ""))
                preview = redact_preview(user_text, secrets=self.secrets, max_len=180)
                cleaned_topic = clean_topic_title(user_text, secrets=self.secrets, max_len=64)
                if not first_user_title and cleaned_topic:
                    first_user_title = cleaned_topic
                if cleaned_topic and not is_trivial_reply(cleaned_topic):
                    latest_user_title = cleaned_topic
                latest_event_kind = "user"
                latest_action = "等待处理新指令"
                events.append(
                    ObservedEvent(
                        step_index=step_index,
                        timestamp=created_at,
                        kind="user",
                        title="用户消息",
                        detail=preview,
                        status=rec_status,
                    )
                )
            elif rec_type == "PLANNER_RESPONSE":
                thinking_raw = str(obj.get("thinking") or "").strip()
                if thinking_raw:
                    thought_text = redact_preview(thinking_raw, secrets=self.secrets, max_len=280)
                    if thought_text:
                        current_thought = thought_text
                        thought_ev = ObservedEvent(
                            step_index=step_index,
                            timestamp=created_at,
                            kind="thought",
                            title="推理想法",
                            detail=thought_text,
                            status=rec_status,
                        )
                        recent_thoughts.append(thought_ev)
                        events.append(thought_ev)

                raw_tools = obj.get("tool_calls")
                parsed_tools: list[ObservedToolCall] = []
                turn_tool_hints: list[tuple[ObservedToolCall, str]] = []
                if isinstance(raw_tools, list):
                    for tc in raw_tools:
                        if not isinstance(tc, dict):
                            continue
                        tool_call_count += 1
                        (
                            summary_tc,
                            focus_upd,
                            steps_upd,
                            sub_stub,
                            targets,
                            phase_hint,
                        ) = _summarize_tool_call(
                            tc,
                            secrets=self.secrets,
                        )
                        parsed_tools.append(summary_tc)
                        turn_tool_hints.append((summary_tc, phase_hint))
                        for t_val in targets:
                            record_active_target(active_files, t_val, secrets=self.secrets)
                        if focus_upd:
                            current_focus = focus_upd
                        if steps_upd is not None:
                            steps = steps_upd
                        if sub_stub is not None:
                            sub_stub.spawned_at = created_at
                            pending_subagent_stubs.append(sub_stub)
                # Place bookkeeping tools before work tools in the same turn so active work wins phase inference.
                bookkeeping = [
                    pair
                    for pair in turn_tool_hints
                    if pair[0].name.lower() in {"update_focus", "update_steps"}
                ]
                work_pairs = [
                    pair
                    for pair in turn_tool_hints
                    if pair[0].name.lower() not in {"update_focus", "update_steps"}
                ]
                recent_tools.extend(bookkeeping)
                recent_tools.extend(work_pairs)

                content_preview = redact_preview(
                    str(obj.get("content") or ""),
                    secrets=self.secrets,
                    max_len=200,
                )
                if parsed_tools:
                    meaningful = [
                        tc
                        for tc in parsed_tools
                        if tc.name.lower() not in {"update_focus", "update_steps"}
                    ]
                    display_tc = meaningful[-1] if meaningful else parsed_tools[-1]
                    humanized = humanize_tool_action(display_tc, secrets=self.secrets)
                    latest_tool_action = humanized
                    if meaningful:
                        latest_meaningful_tool_action = humanized
                    latest_action = humanized
                    latest_event_kind = "tool"
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=created_at,
                            kind="tool",
                            title=humanized,
                            detail=content_preview,
                            status=rec_status,
                            tool_calls=parsed_tools,
                        )
                    )
                elif content_preview:
                    latest_event_kind = "assistant"
                    latest_action = (
                        latest_meaningful_tool_action or latest_tool_action or "已完成阶段回复"
                    )
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=created_at,
                            kind="assistant",
                            title="模型回复",
                            detail=content_preview,
                            status=rec_status,
                        )
                    )
                elif thinking_raw:
                    latest_event_kind = "thought"
                    if not latest_tool_action:
                        latest_action = "分析任务思路"
            elif rec_type == "GENERIC":
                content_str = str(obj.get("content") or "")
                if "Created the following subagent:" in content_str:
                    cid_match = _CONVERSATION_ID_RE.search(content_str)
                    if cid_match:
                        cid = cid_match.group(1)
                        stub = (
                            pending_subagent_stubs.pop(0)
                            if pending_subagent_stubs
                            else ObservedSubagentRef(conversation_id=cid, spawned_at=created_at)
                        )
                        stub.conversation_id = cid
                        if cid not in seen_subagent_ids:
                            seen_subagent_ids.add(cid)
                            subagents.append(stub)
                if exit_code is not None and exit_code != 0:
                    error_count += 1
                    latest_event_kind = "error"
                    err_detail = redact_preview(
                        content_str.splitlines()[-1] if content_str.splitlines() else content_str,
                        secrets=self.secrets,
                        max_len=160,
                    )
                    latest_action = f"命令失败 (退出码 {exit_code})"
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=created_at,
                            kind="error",
                            title=f"命令退出码 {exit_code}",
                            detail=err_detail,
                            status=rec_status,
                            exit_code=exit_code,
                        )
                    )
            elif rec_type == "SYSTEM_MESSAGE":
                content_str = str(obj.get("content") or "")
                cleaned_sys = extract_system_brief_excerpt(
                    content_str,
                    secrets=self.secrets,
                    max_len=160,
                )
                preview = cleaned_sys or redact_preview(
                    content_str, secrets=self.secrets, max_len=160
                )
                if "COMPLETED" in content_str or "sender=" in content_str:
                    latest_event_kind = "system"
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=created_at,
                            kind="system",
                            title="子代理/系统消息",
                            detail=preview,
                            status=rec_status,
                        )
                    )

        if not last_activity_at:
            last_activity_at = datetime.fromtimestamp(mtime, tz=UTC).isoformat()

        # When transcript exceeds the tail read window, scan earlier lines so subagent nesting never detaches.
        try:
            if path.stat().st_size > DEFAULT_TAIL_READ_BYTES:
                for ref in _scan_full_subagent_refs(path, secrets=self.secrets):
                    if ref.conversation_id not in seen_subagent_ids:
                        seen_subagent_ids.add(ref.conversation_id)
                        subagents.append(ref)
        except OSError:
            pass

        seconds_since = max(0.0, time.time() - mtime)
        if seconds_since <= self.active_window_seconds:
            status = ObservedSessionStatus.ACTIVE
        elif latest_event_kind == "error":
            status = ObservedSessionStatus.ERROR
        elif latest_event_kind == "user":
            status = ObservedSessionStatus.WAITING
        else:
            status = ObservedSessionStatus.IDLE

        steps_done = sum(1 for s in steps if s.status == "done")
        bounded_events = events[-events_limit:] if events_limit > 0 else []

        # Prefer artifact heading or latest meaningful user intent over stale first-message greeting.
        session_dir = path.parents[2] if len(path.parents) >= 3 else path.parent
        artifact_title = self._read_artifact_heading(session_dir)
        official_title = (
            clean_topic_title(artifact_title, secrets=self.secrets, max_len=64)
            if artifact_title and not is_subagent_hint
            else ""
        )
        fallback_title = latest_user_title or first_user_title
        if not is_subagent_hint:
            if official_title:
                title = official_title
            elif latest_user_title:
                title = latest_user_title
            elif first_user_title:
                title = first_user_title

        detail = ObservedSessionDetail(
            session_id=session_id,
            source=self.source_id,
            title=title,
            status=status,
            is_subagent=is_subagent_hint,
            parent_session_id=parent_session_hint,
            role=role_hint,
            agent_type=agent_type_hint,
            model=model,
            current_focus=current_focus,
            current_thought=current_thought,
            latest_action=latest_action,
            latest_event_kind=latest_event_kind,
            active_files=active_files,
            steps_total=len(steps),
            steps_done=steps_done,
            step_count=step_count,
            tool_call_count=tool_call_count,
            error_count=error_count,
            last_activity_at=last_activity_at,
            seconds_since_activity=round(seconds_since, 1),
            child_ids=[sub.conversation_id for sub in subagents],
            tokens=tokens,
            steps=steps,
            recent_thoughts=recent_thoughts[-12:],
            subagents=subagents,
            events=bounded_events,
        )
        ctx = _AntigravityWorkContext(
            recent_tools=recent_tools[-12:],
            latest_tool_action=latest_tool_action,
            latest_meaningful_tool_action=latest_meaningful_tool_action,
            official_title=official_title,
            fallback_title=fallback_title,
            brief_excerpt=brief_excerpt,
        )
        self._apply_work_fields(detail, ctx)
        return detail, ctx

    def _load_cached_or_parse(
        self,
        session_id: str,
        path: Path,
        mtime: float,
        *,
        now: float,
        events_limit: int,
    ) -> tuple[ObservedSessionDetail, _AntigravityWorkContext]:
        cache_key = (session_id, mtime, events_limit)
        cached = self._parsed_cache.get(cache_key)
        if cached is not None:
            cached_detail, cached_ctx = cached
            sec_since = round(max(0.0, now - mtime), 1)
            next_status = (
                ObservedSessionStatus.ACTIVE
                if sec_since <= self.active_window_seconds
                else (
                    ObservedSessionStatus.ERROR
                    if cached_detail.latest_event_kind == "error"
                    else (
                        ObservedSessionStatus.WAITING
                        if cached_detail.latest_event_kind == "user"
                        else ObservedSessionStatus.IDLE
                    )
                )
            )
            detail_copy = cached_detail.model_copy(
                deep=True,
                update={"seconds_since_activity": sec_since, "status": next_status},
            )
            return detail_copy, cached_ctx.clone()

        parsed, ctx = self._parse_session(session_id, path, mtime, events_limit=events_limit)
        if len(self._parsed_cache) > 256:
            self._parsed_cache.clear()
        self._parsed_cache[cache_key] = (parsed.model_copy(deep=True), ctx.clone())
        return parsed, ctx

    def _build_all_details(
        self, *, scan_limit: int = 60, events_limit: int = 80
    ) -> list[ObservedSessionDetail]:
        items: list[ObservedSessionDetail] = []
        ctx_by_id: dict[str, _AntigravityWorkContext] = {}
        now = time.time()
        for session_id, path, mtime in self._iter_transcript_paths(scan_limit=scan_limit):
            try:
                parsed, ctx = self._load_cached_or_parse(
                    session_id,
                    path,
                    mtime,
                    now=now,
                    events_limit=events_limit,
                )
                items.append(parsed)
                ctx_by_id[parsed.session_id] = ctx
            except OSError:
                continue

        by_id = {item.session_id: item for item in items}

        # Enrich with official ConversationService titles, real runState, and parentConversationId.
        service_meta = self._get_service_metadata()
        single_rpc_budget = 6
        missing_parent_ids: list[str] = [
            item.parent_session_id
            for item in items
            if item.parent_session_id
            and item.parent_session_id != item.session_id
            and item.parent_session_id not in by_id
            and SAFE_SESSION_ID_RE.match(item.parent_session_id)
        ]
        for item in items:
            conv = service_meta.get(item.session_id)
            if (
                conv is None
                and item.is_subagent
                and not item.parent_session_id
                and (item.session_id in self._single_meta_cache or single_rpc_budget > 0)
            ):
                if item.session_id not in self._single_meta_cache:
                    single_rpc_budget -= 1
                conv = self._get_single_conversation_meta(item.session_id)
            if conv is None:
                continue
            annotations = conv.get("annotations")
            state = conv.get("state")
            metadata = conv.get("metadata")

            if isinstance(annotations, dict):
                official_title = str(annotations.get("title") or "").strip()
                if official_title and not item.is_subagent:
                    cleaned_official = clean_topic_title(
                        official_title, secrets=self.secrets, max_len=64
                    )
                    if cleaned_official:
                        item.title = cleaned_official
                        ctx_by_id[item.session_id].official_title = cleaned_official
            if isinstance(metadata, dict):
                if not item.workspace:
                    ws = _extract_workspace_from_metadata(metadata, secrets=self.secrets)
                    if ws:
                        item.workspace = ws
                parent_cid = str(metadata.get("parentConversationId") or "").strip()
                if parent_cid and parent_cid != item.session_id:
                    item.is_subagent = True
                    item.parent_session_id = parent_cid
                    if parent_cid not in by_id and SAFE_SESSION_ID_RE.match(parent_cid):
                        missing_parent_ids.append(parent_cid)
            if isinstance(state, dict):
                run_state = str(state.get("runState") or "")
                if run_state == "RUN_STATE_RUNNING":
                    item.status = ObservedSessionStatus.ACTIVE

        # Pull in creator parents that fell outside scan_limit so active subagents stay attached.
        if missing_parent_ids and self.brain_dir is not None:
            brain_root = self.brain_dir.resolve()
            for parent_cid in dict.fromkeys(missing_parent_ids):
                if parent_cid in by_id:
                    continue
                parent_path = (self.brain_dir / parent_cid / _TRANSCRIPT_REL_PATH).resolve()
                if not parent_path.is_relative_to(brain_root) or not parent_path.is_file():
                    continue
                try:
                    parent_mtime = parent_path.stat().st_mtime
                    parent_detail, parent_ctx = self._load_cached_or_parse(
                        parent_cid,
                        parent_path,
                        parent_mtime,
                        now=now,
                        events_limit=events_limit,
                    )
                except OSError:
                    continue
                conv = service_meta.get(parent_cid)
                if isinstance(conv, dict):
                    annotations = conv.get("annotations")
                    if isinstance(annotations, dict):
                        official_title = str(annotations.get("title") or "").strip()
                        if official_title:
                            cleaned_official = clean_topic_title(
                                official_title, secrets=self.secrets, max_len=64
                            )
                            if cleaned_official:
                                parent_detail.title = cleaned_official
                                parent_ctx.official_title = cleaned_official
                    metadata = conv.get("metadata")
                    if isinstance(metadata, dict) and not parent_detail.workspace:
                        ws = _extract_workspace_from_metadata(metadata, secrets=self.secrets)
                        if ws:
                            parent_detail.workspace = ws
                items.append(parent_detail)
                by_id[parent_cid] = parent_detail
                ctx_by_id[parent_cid] = parent_ctx

        # Sync parent -> child links discovered via ConversationService parentConversationId.
        for item in items:
            linked_parent_id = item.parent_session_id
            if not linked_parent_id or linked_parent_id == item.session_id:
                continue
            parent_obj = by_id.get(linked_parent_id)
            if parent_obj is not None and item.session_id not in parent_obj.child_ids:
                parent_obj.child_ids.append(item.session_id)
                parent_obj.subagents.append(
                    ObservedSubagentRef(
                        conversation_id=item.session_id,
                        role=item.role or item.title,
                        type_name=item.agent_type or "subagent",
                        model=item.model,
                        spawned_at=item.last_activity_at,
                        prompt_preview=item.current_thought or item.latest_action,
                    )
                )

        # Back-populate child role/type/model from parent invoke_subagent stubs.
        for parent in items:
            for ref in parent.subagents:
                if ref.conversation_id == parent.session_id:
                    continue
                child = by_id.get(ref.conversation_id)
                if child is None:
                    continue
                child.is_subagent = True
                child.parent_session_id = parent.session_id
                if ref.role:
                    child.role = ref.role
                    if (
                        child.title.startswith(("Session ", "Subagent "))
                        or "<SYSTEM_MESSAGE>" in child.title
                        or len(child.title) > 50
                    ):
                        child.title = ref.role
                if ref.type_name:
                    child.agent_type = ref.type_name
                if ref.model and not child.model:
                    child.model = ref.model

        # Hydrate optional read-only `.system_generated/swarm/plan.json` for parent/root sessions.
        swarm_plans: dict[str, tuple[str, dict[str, str]]] = {}
        parent_ids_to_check = {
            item.session_id for item in items if not item.is_subagent or bool(item.child_ids)
        }
        parent_ids_to_check.update(
            item.parent_session_id
            for item in items
            if item.parent_session_id and SAFE_SESSION_ID_RE.match(item.parent_session_id)
        )
        for pid in parent_ids_to_check:
            goal_title, plan_tasks = self._read_swarm_plan(pid)
            if goal_title or plan_tasks:
                swarm_plans[pid] = (goal_title, plan_tasks)
                parent_item = by_id.get(pid)
                if parent_item is not None and goal_title and not ctx_by_id[pid].official_title:
                    ctx_by_id[pid].official_title = goal_title
                    if parent_item.title.startswith("Session "):
                        parent_item.title = goal_title

        # Recompute derived work fields on roots first, then subagents (supporting multi-tier ancestry).
        for item in items:
            if not item.is_subagent or not item.parent_session_id:
                self._apply_work_fields(item, ctx_by_id[item.session_id])

        def _ancestor_context(start: ObservedSessionDetail) -> tuple[str, str, str]:
            visited: set[str] = {start.session_id}
            cur_pid = start.parent_session_id
            found_mission = ""
            found_ws = ""
            found_plan_task = ""
            while cur_pid and cur_pid not in visited:
                visited.add(cur_pid)
                if not found_plan_task and cur_pid in swarm_plans:
                    _, plan_tasks = swarm_plans[cur_pid]
                    found_plan_task = self._lookup_swarm_plan_task(
                        plan_tasks, start.role or start.title
                    )
                anc = by_id.get(cur_pid)
                if anc is None:
                    break
                if not found_mission and anc.mission_label:
                    found_mission = anc.mission_label
                if not found_ws and anc.workspace:
                    found_ws = anc.workspace
                if found_mission and found_ws and found_plan_task:
                    break
                cur_pid = anc.parent_session_id
            return found_mission, found_ws, found_plan_task

        for item in items:
            if item.is_subagent and item.parent_session_id:
                parent_mission, parent_ws, plan_task = _ancestor_context(item)
                if not item.workspace and parent_ws:
                    item.workspace = parent_ws
                self._apply_work_fields(
                    item,
                    ctx_by_id[item.session_id],
                    parent_mission_label=parent_mission,
                    plan_task=plan_task,
                )

        return items

    def source_status(self) -> ObserverSourceStatus:
        if not self._is_available():
            return ObserverSourceStatus(
                source_id=self.source_id,
                label=self.label,
                available=False,
                detail="Antigravity transcript directory not configured or unavailable.",
            )
        paths = self._iter_transcript_paths(scan_limit=100)
        now = time.time()
        active_cnt = sum(1 for _, _, mtime in paths if (now - mtime) <= self.active_window_seconds)
        return ObserverSourceStatus(
            source_id=self.source_id,
            label=self.label,
            available=True,
            session_count=len(paths),
            active_count=active_cnt,
            detail="Read-only local transcript monitoring active.",
        )

    def list_sessions(
        self,
        *,
        limit: int = 30,
        active_only: bool = False,
    ) -> list[ObservedSessionSummary]:
        scan_limit = max(limit * 2, 70)
        details = self._build_all_details(scan_limit=scan_limit, events_limit=0)
        if active_only:
            details = filter_active_hierarchy(details)

        by_id = {d.session_id: d for d in details}
        selected_ids = select_session_tree_ids(details, limit=limit)

        summaries = [
            ObservedSessionSummary.model_validate(
                by_id[sid].model_dump(exclude={"steps", "recent_thoughts", "subagents", "events"})
            )
            for sid in selected_ids
        ]
        summaries.sort(key=lambda s: s.seconds_since_activity)
        return summaries

    def get_session(
        self,
        session_id: str,
        *,
        events_limit: int = 80,
    ) -> ObservedSessionDetail | None:
        if not SAFE_SESSION_ID_RE.match(session_id):
            return None
        if not self._is_available():
            return None
        assert self.brain_dir is not None

        target_path = (self.brain_dir / session_id / _TRANSCRIPT_REL_PATH).resolve()
        brain_root = self.brain_dir.resolve()
        if not target_path.is_relative_to(brain_root) or not target_path.is_file():
            return None

        details = self._build_all_details(scan_limit=80, events_limit=events_limit)
        for item in details:
            if item.session_id == session_id:
                return item
        parsed, _ = self._parse_session(
            session_id,
            target_path,
            target_path.stat().st_mtime,
            events_limit=events_limit,
        )
        return parsed


__all__ = ["AntigravityTranscriptObserver"]
