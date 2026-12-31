"""Read-only Codex CLI / Desktop rollout JSONL session observer."""

from __future__ import annotations

import json
import re
import time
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
    SAFE_SESSION_ID_RE,
    clean_topic_title,
    compact_command_preview,
    derive_current_task,
    derive_mission_label,
    extract_file_targets_from_command,
    extract_patch_file_targets,
    extract_path_basename,
    filter_active_hierarchy,
    humanize_tool_action,
    infer_activity_phase,
    is_generic_work_action,
    is_trivial_reply,
    parse_iso_epoch,
    read_head_and_tail_lines,
    record_active_target,
    redact_preview,
    select_session_tree_ids,
    summarize_codex_js_exec,
)

_ROLLOUT_UUID_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$"
)
_BOILERPLATE_PREFIXES = (
    "# AGENTS.md instructions",
    "<INSTRUCTIONS>",
    "<environment_context>",
    "<app-context>",
    "<collaboration_mode>",
    "<permissions instructions>",
)


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("content") or ""
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
        return "\n".join(parts).strip()
    return ""


def _is_user_boilerplate(text: str) -> bool:
    stripped = text.strip()
    return not stripped or stripped.startswith(_BOILERPLATE_PREFIXES)


def _normalize_plan_status(raw: str) -> str:
    val = raw.strip().lower()
    if val in {"completed", "done"}:
        return "done"
    if val in {"in_progress", "running", "active"}:
        return "in_progress"
    if val in {"failed", "error"}:
        return "failed"
    if val in {"skipped", "cancelled"}:
        return "skipped"
    return "pending"


def _parse_plan_steps(
    raw_plan: Any, *, secrets: SecretResolver | None
) -> list[ObservedStep] | None:
    if not isinstance(raw_plan, list):
        return None
    steps: list[ObservedStep] = []
    for item in raw_plan:
        if not isinstance(item, dict):
            continue
        title = str(item.get("step") or item.get("title") or "").strip()
        if not title:
            continue
        steps.append(
            ObservedStep(
                title=redact_preview(title, secrets=secrets, max_len=100),
                status=_normalize_plan_status(str(item.get("status") or "pending")),
            )
        )
    return steps or None


def _summarize_codex_tool(
    name: str,
    raw_args: Any,
    *,
    secrets: SecretResolver | None,
) -> tuple[ObservedToolCall, list[ObservedStep] | None, list[str], str]:
    args: dict[str, Any] = {}
    if isinstance(raw_args, dict):
        args = raw_args
    elif isinstance(raw_args, str) and raw_args.strip().startswith("{"):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                args = parsed
        except json.JSONDecodeError:
            pass

    lower = name.strip().lower()
    plan_steps: list[ObservedStep] | None = None
    file_targets: list[str] = []
    phase_hint = ""
    summary = name
    target = ""

    if lower == "update_plan":
        plan_steps = _parse_plan_steps(args.get("plan"), secrets=secrets)
        if plan_steps:
            done = sum(1 for s in plan_steps if s.status == "done")
            summary = f"更新计划 ({done}/{len(plan_steps)})"
    elif lower in {"exec_command", "shell_command", "shell"}:
        cmd = str(args.get("cmd") or args.get("command") or "").strip()
        summary = compact_command_preview(cmd, secrets=secrets, max_len=80) or name
        if cmd:
            file_targets.extend(extract_file_targets_from_command(cmd, secrets=secrets))
            phase_hint = redact_preview(cmd, secrets=secrets, max_len=200)
    elif lower in {"exec", "js_repl"}:
        cmd = (
            raw_args
            if isinstance(raw_args, str) and not args
            else str(
                args.get("cmd")
                or args.get("command")
                or args.get("code")
                or args.get("input")
                or ""
            )
        ).strip()
        js_result = summarize_codex_js_exec(cmd, secrets=secrets) if cmd else None
        if js_result is not None:
            js_summary, js_targets, js_phase_hint, _ = js_result
            summary = js_summary
            file_targets.extend(js_targets)
            phase_hint = js_phase_hint
            if js_targets:
                target = js_targets[0]
        elif lower == "js_repl":
            summary = "执行工具脚本"
            if cmd:
                file_targets.extend(extract_file_targets_from_command(cmd, secrets=secrets))
                phase_hint = redact_preview(cmd, secrets=secrets, max_len=160)
        else:
            summary = compact_command_preview(cmd, secrets=secrets, max_len=80) or "exec"
            if cmd:
                file_targets.extend(extract_file_targets_from_command(cmd, secrets=secrets))
                phase_hint = redact_preview(cmd, secrets=secrets, max_len=200)
    elif lower in {"spawn_agent", "send_input", "wait_agent", "close_agent", "resume_agent"}:
        target_name = str(
            args.get("nickname")
            or args.get("agent_type")
            or args.get("task_name")
            or args.get("target")
            or args.get("id")
            or ""
        ).strip()
        target = redact_preview(target_name, secrets=secrets, max_len=64)
        summary = target or name
    elif lower == "apply_patch":
        patch_text = (
            raw_args
            if isinstance(raw_args, str) and not args
            else str(args.get("input") or args.get("patch") or "")
        )
        patched_files = extract_patch_file_targets(patch_text, secrets=secrets)
        file_targets.extend(patched_files)
        if len(patched_files) == 1:
            target = patched_files[0]
            summary = target
        elif len(patched_files) > 1:
            target = patched_files[0]
            summary = f"{patched_files[0]} 等 {len(patched_files)} 个文件"
        else:
            summary = "代码补丁"
    elif lower.startswith("mcp__"):
        parts = name[5:].split("__", 1)
        raw_target = f"{parts[0]}.{parts[1]}" if len(parts) == 2 else parts[0]
        target = redact_preview(raw_target, secrets=secrets, max_len=64)
        summary = target or name
        if target:
            file_targets.append(target)
    else:
        path_hint = str(
            args.get("path") or args.get("file_path") or args.get("target_file") or ""
        ).strip()
        query_hint = str(args.get("query") or args.get("pattern") or "").strip()
        if path_hint:
            target = extract_path_basename(path_hint, secrets=secrets)
            if target:
                file_targets.append(target)
                summary = target
        elif query_hint:
            summary = redact_preview(query_hint, secrets=secrets, max_len=80)

    return (
        ObservedToolCall(name=name, summary=summary, target=target),
        plan_steps,
        file_targets,
        phase_hint,
    )


class CodexSessionObserver(BaseSessionObserver):
    """Read-only observer over local Codex CLI / Desktop `sessions/**/rollout-*.jsonl` files."""

    source_id = "codex"
    label = "Codex"

    def __init__(
        self,
        sessions_dir: Path | None,
        *,
        active_window_seconds: int = 120,
        secrets: SecretResolver | None = None,
    ) -> None:
        self.sessions_dir = sessions_dir
        self.active_window_seconds = max(15, active_window_seconds)
        self.secrets = secrets
        self._index_mtime: float = 0.0
        self._index_titles: dict[str, str] = {}

    def _load_thread_titles(self) -> dict[str, str]:
        """Read official Codex `thread_name` entries from sibling `session_index.jsonl` when present."""
        if not self._is_available():
            return {}
        assert self.sessions_dir is not None
        index_path = self.sessions_dir.parent / "session_index.jsonl"
        if not index_path.is_file():
            return {}
        try:
            mtime = index_path.stat().st_mtime
        except OSError:
            return self._index_titles
        if mtime == self._index_mtime and self._index_titles:
            return self._index_titles
        titles: dict[str, str] = {}
        try:
            for line in index_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and obj.get("id") and obj.get("thread_name"):
                    cleaned = clean_topic_title(
                        str(obj["thread_name"]), secrets=self.secrets, max_len=64
                    )
                    if cleaned:
                        titles[str(obj["id"])] = cleaned
        except OSError:
            return self._index_titles
        self._index_mtime = mtime
        self._index_titles = titles
        return titles

    def _is_available(self) -> bool:
        return self.sessions_dir is not None and self.sessions_dir.is_dir()

    def _iter_rollout_paths(self, *, scan_limit: int = 60) -> list[tuple[str, Path, float]]:
        if not self._is_available():
            return []
        assert self.sessions_dir is not None

        candidates: list[tuple[str, Path, float]] = []
        try:
            for path in self.sessions_dir.rglob("rollout-*.jsonl"):
                if not path.is_file():
                    continue
                match = _ROLLOUT_UUID_RE.search(path.name)
                session_id = match.group(1) if match else path.stem
                if not SAFE_SESSION_ID_RE.match(session_id):
                    continue
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                candidates.append((session_id, path, mtime))
        except OSError:
            return []

        candidates.sort(key=lambda item: item[2], reverse=True)
        return candidates[:scan_limit]

    def _find_rollout_by_id(self, session_id: str) -> tuple[Path, float] | None:
        if not self._is_available() or not SAFE_SESSION_ID_RE.match(session_id):
            return None
        assert self.sessions_dir is not None
        try:
            for path in self.sessions_dir.rglob(f"*{session_id}.jsonl"):
                if path.is_file():
                    return path, path.stat().st_mtime
        except OSError:
            return None
        return None

    def _parse_session(
        self,
        file_session_id: str,
        path: Path,
        mtime: float,
        *,
        events_limit: int = 80,
    ) -> ObservedSessionDetail:
        head_lines, tail_lines = read_head_and_tail_lines(path, head_limit=40)

        session_id = file_session_id
        first_user_title = ""
        latest_user_title = ""
        workspace = ""
        is_subagent = False
        parent_session_id: str | None = None
        role = ""
        agent_type = ""
        model = ""
        originator = ""

        # Parse session_meta & initial user prompt from file head.
        for raw in head_lines:
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            rec_type = str(obj.get("type") or "")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue

            if rec_type == "session_meta":
                sid = str(payload.get("id") or payload.get("session_id") or "").strip()
                if sid and SAFE_SESSION_ID_RE.match(sid):
                    session_id = sid
                cwd = str(payload.get("cwd") or "").strip()
                if cwd:
                    workspace = extract_path_basename(cwd, secrets=self.secrets) or Path(cwd).name
                originator = str(payload.get("originator") or "").strip()

                source_val = payload.get("source")
                if isinstance(source_val, dict):
                    sub_obj = source_val.get("subagent")
                    if isinstance(sub_obj, dict):
                        is_subagent = True
                        spawn_info = sub_obj.get("thread_spawn")
                        if isinstance(spawn_info, dict):
                            parent_tid = str(spawn_info.get("parent_thread_id") or "").strip()
                            if parent_tid:
                                parent_session_id = parent_tid
                            nick = str(spawn_info.get("agent_nickname") or "").strip()
                            agent_path = str(spawn_info.get("agent_path") or "").strip()
                            agent_role = str(spawn_info.get("agent_role") or "").strip()
                            path_leaf = agent_path.rstrip("/").split("/")[-1] if agent_path else ""
                            role = redact_preview(
                                f"{nick} ({path_leaf})"
                                if nick and path_leaf and nick != path_leaf
                                else (nick or path_leaf or agent_role),
                                secrets=self.secrets,
                                max_len=80,
                            )
                            agent_type = redact_preview(
                                agent_role or path_leaf or "codex_subagent",
                                secrets=self.secrets,
                                max_len=40,
                            )
                elif str(payload.get("thread_source") or "") == "subagent":
                    is_subagent = True
                    agent_type = "codex_subagent"

            elif rec_type == "turn_context" and not model:
                m_val = str(payload.get("model") or "").strip()
                if m_val:
                    model = m_val

            elif rec_type == "event_msg" and not first_user_title:
                p_type = str(payload.get("type") or "")
                if p_type == "item_completed":
                    item = payload.get("item")
                    if isinstance(item, dict) and item.get("type") == "UserMessage":
                        txt = _extract_content_text(item.get("content"))
                        if not _is_user_boilerplate(txt):
                            first_user_title = clean_topic_title(
                                txt, secrets=self.secrets, max_len=64
                            )
                elif p_type == "user_message":
                    txt = str(payload.get("message") or payload.get("text") or "").strip()
                    if not _is_user_boilerplate(txt):
                        first_user_title = clean_topic_title(txt, secrets=self.secrets, max_len=64)

            elif (
                rec_type == "response_item"
                and not first_user_title
                and payload.get("type") == "message"
                and payload.get("role") == "user"
            ):
                txt = _extract_content_text(payload.get("content"))
                if not _is_user_boilerplate(txt):
                    first_user_title = clean_topic_title(txt, secrets=self.secrets, max_len=64)

        current_focus = ""
        current_thought = ""
        latest_commentary = ""
        steps: list[ObservedStep] = []
        recent_thoughts: list[ObservedEvent] = []
        active_files: list[str] = []
        recent_tools: list[tuple[ObservedToolCall, str]] = []
        latest_tool_action = ""
        latest_meaningful_tool_action = ""
        latest_tool_was_generic_script = False
        latest_action = ""
        latest_event_kind = ""
        last_activity_at = ""
        step_count = 0
        tool_call_count = 0
        error_count = 0
        tokens = ObservedTokenUsage()
        events: list[ObservedEvent] = []
        in_turn = False

        for line_idx, raw in enumerate(tail_lines):
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            ordinal = obj.get("ordinal")
            step_index = int(ordinal) if isinstance(ordinal, int) else line_idx
            step_count = max(step_count, step_index + 1)

            ts = str(obj.get("timestamp") or "")
            if ts:
                last_activity_at = ts

            rec_type = str(obj.get("type") or "")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue

            if rec_type == "turn_context":
                if payload.get("model"):
                    model = str(payload["model"])
                if not workspace and payload.get("cwd"):
                    cwd = str(payload["cwd"])
                    workspace = extract_path_basename(cwd, secrets=self.secrets) or Path(cwd).name

            elif rec_type == "token_usage_record":
                if payload.get("model"):
                    model = str(payload["model"])
                thread_usage = payload.get("thread_token_usage") or payload.get("usage")
                if isinstance(thread_usage, dict):
                    tokens = ObservedTokenUsage(
                        input_tokens=int(thread_usage.get("input_tokens") or 0),
                        cache_read_tokens=int(thread_usage.get("cached_input_tokens") or 0),
                        output_tokens=int(thread_usage.get("output_tokens") or 0),
                    )

            elif rec_type == "event_msg":
                p_type = str(payload.get("type") or "")
                if p_type == "task_started":
                    in_turn = True
                elif p_type == "task_complete":
                    in_turn = False
                    last_msg = redact_preview(
                        str(payload.get("last_agent_message") or ""),
                        secrets=self.secrets,
                        max_len=180,
                    )
                    if last_msg and latest_event_kind != "assistant":
                        latest_event_kind = "assistant"
                        latest_action = (
                            latest_meaningful_tool_action or latest_tool_action or "已完成阶段回复"
                        )
                elif p_type == "token_count":
                    info = payload.get("info")
                    if isinstance(info, dict):
                        total_usage = info.get("total_token_usage")
                        if isinstance(total_usage, dict):
                            tokens = ObservedTokenUsage(
                                input_tokens=int(total_usage.get("input_tokens") or 0),
                                cache_read_tokens=int(total_usage.get("cached_input_tokens") or 0),
                                output_tokens=int(total_usage.get("output_tokens") or 0),
                            )
                elif p_type == "plan_update":
                    parsed = _parse_plan_steps(payload.get("plan"), secrets=self.secrets)
                    if parsed:
                        steps = parsed
                        in_prog = next((s.title for s in parsed if s.status == "in_progress"), "")
                        if in_prog:
                            current_focus = in_prog
                elif p_type == "user_message":
                    txt = str(payload.get("message") or payload.get("text") or "").strip()
                    if not _is_user_boilerplate(txt):
                        preview = redact_preview(txt, secrets=self.secrets, max_len=180)
                        cleaned_topic = clean_topic_title(txt, secrets=self.secrets, max_len=64)
                        if not first_user_title and cleaned_topic:
                            first_user_title = cleaned_topic
                        if cleaned_topic and not is_trivial_reply(cleaned_topic):
                            latest_user_title = cleaned_topic
                        latest_event_kind = "user"
                        latest_action = "等待处理新指令"
                        events.append(
                            ObservedEvent(
                                step_index=step_index,
                                timestamp=ts,
                                kind="user",
                                title="用户消息",
                                detail=preview,
                            )
                        )
                elif p_type == "agent_reasoning":
                    thought_txt = redact_preview(
                        str(payload.get("text") or ""),
                        secrets=self.secrets,
                        max_len=280,
                    )
                    if thought_txt:
                        current_thought = thought_txt
                        latest_event_kind = "thought"
                        if not latest_tool_action:
                            latest_action = "分析任务思路"
                        ev = ObservedEvent(
                            step_index=step_index,
                            timestamp=ts,
                            kind="thought",
                            title="推理想法",
                            detail=thought_txt,
                        )
                        recent_thoughts.append(ev)
                        events.append(ev)
                elif p_type == "item_completed":
                    item = payload.get("item")
                    if not isinstance(item, dict):
                        continue
                    item_type = str(item.get("type") or "")
                    if item_type == "UserMessage":
                        txt = _extract_content_text(item.get("content"))
                        if not _is_user_boilerplate(txt):
                            preview = redact_preview(txt, secrets=self.secrets, max_len=180)
                            cleaned_topic = clean_topic_title(txt, secrets=self.secrets, max_len=64)
                            if not first_user_title and cleaned_topic:
                                first_user_title = cleaned_topic
                            if cleaned_topic and not is_trivial_reply(cleaned_topic):
                                latest_user_title = cleaned_topic
                            latest_event_kind = "user"
                            latest_action = "等待处理新指令"
                            events.append(
                                ObservedEvent(
                                    step_index=step_index,
                                    timestamp=ts,
                                    kind="user",
                                    title="用户消息",
                                    detail=preview,
                                )
                            )
                    elif item_type == "Reasoning":
                        summary_items = item.get("summary_text") or item.get("raw_content") or []
                        txt = _extract_content_text(summary_items)
                        thought_txt = redact_preview(txt, secrets=self.secrets, max_len=280)
                        if thought_txt:
                            current_thought = thought_txt
                            ev = ObservedEvent(
                                step_index=step_index,
                                timestamp=ts,
                                kind="thought",
                                title="推理想法",
                                detail=thought_txt,
                            )
                            recent_thoughts.append(ev)
                            events.append(ev)
                    elif item_type == "AgentMessage":
                        txt = _extract_content_text(item.get("content"))
                        phase = str(item.get("phase") or "")
                        if phase == "commentary":
                            thought_txt = redact_preview(txt, secrets=self.secrets, max_len=260)
                            if thought_txt:
                                current_thought = thought_txt
                                latest_commentary = clean_topic_title(
                                    txt, secrets=self.secrets, max_len=72
                                )
                                latest_event_kind = "thought"
                                if not latest_tool_action:
                                    latest_action = "分析任务思路"
                                ev = ObservedEvent(
                                    step_index=step_index,
                                    timestamp=ts,
                                    kind="thought",
                                    title="执行思路",
                                    detail=thought_txt,
                                )
                                recent_thoughts.append(ev)
                                events.append(ev)
                        else:
                            preview = redact_preview(txt, secrets=self.secrets, max_len=200)
                            if preview:
                                latest_event_kind = "assistant"
                                latest_action = (
                                    latest_meaningful_tool_action
                                    or latest_tool_action
                                    or "已完成阶段回复"
                                )
                                events.append(
                                    ObservedEvent(
                                        step_index=step_index,
                                        timestamp=ts,
                                        kind="assistant",
                                        title="模型回复",
                                        detail=preview,
                                    )
                                )
                elif p_type == "error":
                    error_count += 1
                    err_txt = redact_preview(
                        str(payload.get("message") or payload.get("error") or "Codex error"),
                        secrets=self.secrets,
                        max_len=180,
                    )
                    latest_event_kind = "error"
                    latest_action = (
                        f"执行异常: {redact_preview(err_txt, secrets=self.secrets, max_len=60)}"
                    )
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=ts,
                            kind="error",
                            title="执行异常",
                            detail=err_txt,
                            exit_code=1,
                        )
                    )

            elif rec_type == "response_item":
                p_type = str(payload.get("type") or "")
                if p_type in {"function_call", "custom_tool_call"}:
                    tool_name = str(payload.get("name") or "tool")
                    raw_args = payload.get("arguments")
                    if raw_args is None:
                        raw_args = payload.get("input")
                    tool_call_count += 1
                    tc, plan_steps, targets, phase_hint = _summarize_codex_tool(
                        tool_name,
                        raw_args,
                        secrets=self.secrets,
                    )
                    recent_tools.append((tc, phase_hint))
                    for t_val in targets:
                        record_active_target(active_files, t_val, secrets=self.secrets)
                    if plan_steps:
                        steps = plan_steps
                        in_prog = next(
                            (s.title for s in plan_steps if s.status == "in_progress"), ""
                        )
                        if in_prog:
                            current_focus = in_prog
                    humanized = humanize_tool_action(tc, secrets=self.secrets)
                    latest_tool_action = humanized
                    if tc.name.lower() != "update_plan":
                        latest_meaningful_tool_action = humanized
                        latest_tool_was_generic_script = is_generic_work_action(humanized)
                    latest_event_kind = "tool"
                    latest_action = humanized
                    events.append(
                        ObservedEvent(
                            step_index=step_index,
                            timestamp=ts,
                            kind="tool",
                            title=humanized,
                            detail="",
                            tool_calls=[tc],
                        )
                    )
                elif p_type == "reasoning":
                    txt = _extract_content_text(payload.get("summary"))
                    thought_txt = redact_preview(txt, secrets=self.secrets, max_len=280)
                    if thought_txt and thought_txt != current_thought:
                        current_thought = thought_txt
                        ev = ObservedEvent(
                            step_index=step_index,
                            timestamp=ts,
                            kind="thought",
                            title="推理想法",
                            detail=thought_txt,
                        )
                        recent_thoughts.append(ev)
                        events.append(ev)

        indexed_title = self._load_thread_titles().get(session_id, "")
        fallback_title = latest_user_title or first_user_title
        title = (
            indexed_title
            or latest_user_title
            or first_user_title
            or role
            or (f"[{workspace}] Codex" if workspace else f"Codex {session_id[:8]}")
        )

        if not last_activity_at:
            last_activity_at = datetime.fromtimestamp(mtime, tz=UTC).isoformat()

        last_epoch = parse_iso_epoch(last_activity_at)
        seconds_since = max(0.0, time.time() - max(mtime, last_epoch or mtime))

        if seconds_since <= self.active_window_seconds or (in_turn and seconds_since <= 600):
            status = ObservedSessionStatus.ACTIVE
        elif latest_event_kind == "error":
            status = ObservedSessionStatus.ERROR
        elif latest_event_kind == "user":
            status = ObservedSessionStatus.WAITING
        else:
            status = ObservedSessionStatus.IDLE

        if not agent_type and not is_subagent and originator:
            agent_type = originator.lower().replace(" ", "_")

        steps_done = sum(1 for s in steps if s.status == "done")
        bounded_events = events[-events_limit:] if events_limit > 0 else []

        activity_phase = infer_activity_phase(
            status=status,
            latest_event_kind=latest_event_kind,
            recent_tools=recent_tools[-12:],
            role=role,
            agent_type=agent_type,
            current_focus=current_focus,
            steps=steps,
        )
        preferred_tool_action = latest_meaningful_tool_action or latest_tool_action
        thought_fallback = ""
        if latest_tool_was_generic_script or not preferred_tool_action:
            thought_fallback = latest_commentary or (
                clean_topic_title(current_thought, secrets=self.secrets, max_len=72)
                if latest_tool_was_generic_script
                else ""
            )
        current_task = derive_current_task(
            steps=steps,
            current_focus=current_focus,
            latest_tool_action=preferred_tool_action,
            activity_phase=activity_phase,
            is_subagent=is_subagent,
            role=role,
            official_title=indexed_title,
            fallback_title=fallback_title,
            secrets=self.secrets,
            thought_fallback=thought_fallback,
        )
        mission_label = derive_mission_label(
            official_title=indexed_title,
            workspace=workspace,
            is_subagent=is_subagent,
            parent_mission_label="",
            fallback_title=fallback_title,
            secrets=self.secrets,
        )

        return ObservedSessionDetail(
            session_id=session_id,
            source=self.source_id,
            title=title,
            status=status,
            activity_phase=activity_phase,
            current_task=current_task,
            active_files=active_files,
            mission_label=mission_label,
            is_subagent=is_subagent,
            parent_session_id=parent_session_id,
            role=role,
            agent_type=agent_type,
            model=model,
            workspace=workspace,
            current_focus=current_focus,
            current_thought=current_thought,
            latest_action=latest_action,
            latest_event_kind=latest_event_kind,
            steps_total=len(steps),
            steps_done=steps_done,
            step_count=step_count,
            tool_call_count=tool_call_count,
            error_count=error_count,
            last_activity_at=last_activity_at,
            seconds_since_activity=round(seconds_since, 1),
            tokens=tokens,
            steps=steps,
            recent_thoughts=recent_thoughts[-12:],
            events=bounded_events,
        )

    def _build_all_details(
        self, *, scan_limit: int = 60, events_limit: int = 80
    ) -> list[ObservedSessionDetail]:
        items: list[ObservedSessionDetail] = []
        for sid, path, mtime in self._iter_rollout_paths(scan_limit=scan_limit):
            try:
                items.append(self._parse_session(sid, path, mtime, events_limit=events_limit))
            except OSError:
                continue

        by_id = {item.session_id: item for item in items}

        # Pull in creator parents that fell outside scan_limit so active subagents stay attached.
        pending_parents = [
            child.parent_session_id
            for child in items
            if child.parent_session_id
            and child.parent_session_id != child.session_id
            and child.parent_session_id not in by_id
        ]
        while pending_parents:
            parent_id = pending_parents.pop(0)
            if not parent_id or parent_id in by_id:
                continue
            found = self._find_rollout_by_id(parent_id)
            if found is None:
                continue
            parent_path, parent_mtime = found
            try:
                parent_detail = self._parse_session(
                    parent_id, parent_path, parent_mtime, events_limit=events_limit
                )
            except OSError:
                continue
            items.append(parent_detail)
            by_id[parent_detail.session_id] = parent_detail
            if (
                parent_detail.parent_session_id
                and parent_detail.parent_session_id not in by_id
                and parent_detail.parent_session_id != parent_detail.session_id
            ):
                pending_parents.append(parent_detail.parent_session_id)

        # Back-populate parent.subagents, parent.child_ids, and inherit mission_label across ancestry.
        for child in items:
            if not child.parent_session_id or child.parent_session_id == child.session_id:
                continue
            parent = by_id.get(child.parent_session_id)
            if parent is None:
                continue
            if child.session_id not in parent.child_ids:
                parent.child_ids.append(child.session_id)
                parent.subagents.append(
                    ObservedSubagentRef(
                        conversation_id=child.session_id,
                        role=child.role or child.title,
                        type_name=child.agent_type or "codex_subagent",
                        model=child.model,
                        spawned_at=child.last_activity_at,
                        prompt_preview=child.current_thought or child.latest_action,
                    )
                )

        for child in items:
            if not child.parent_session_id or (child.mission_label and child.workspace):
                continue
            visited: set[str] = {child.session_id}
            cur_pid: str | None = child.parent_session_id
            while cur_pid and cur_pid in by_id and cur_pid not in visited:
                visited.add(cur_pid)
                anc = by_id[cur_pid]
                if not child.mission_label and anc.mission_label:
                    child.mission_label = anc.mission_label
                if not child.workspace and anc.workspace:
                    child.workspace = anc.workspace
                if child.mission_label and child.workspace:
                    break
                cur_pid = anc.parent_session_id

        return items

    def source_status(self) -> ObserverSourceStatus:
        if not self._is_available():
            return ObserverSourceStatus(
                source_id=self.source_id,
                label=self.label,
                available=False,
                detail="Codex sessions directory not configured or unavailable.",
            )
        paths = self._iter_rollout_paths(scan_limit=100)
        now = time.time()
        active_cnt = sum(1 for _, _, mtime in paths if (now - mtime) <= self.active_window_seconds)
        return ObserverSourceStatus(
            source_id=self.source_id,
            label=self.label,
            available=True,
            session_count=len(paths),
            active_count=active_cnt,
            detail="Read-only Codex rollout session monitoring active.",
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

        details = self._build_all_details(scan_limit=80, events_limit=events_limit)
        for item in details:
            if item.session_id == session_id:
                return item
        found = self._find_rollout_by_id(session_id)
        if found is None:
            return None
        path, mtime = found
        return self._parse_session(session_id, path, mtime, events_limit=events_limit)


__all__ = ["CodexSessionObserver"]
