"""Shared read-only transcript parsing, timestamp, work-activity inference, and redaction helpers."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from agentteamgraph.config.secrets import SecretResolver
from agentteamgraph.observers.base import (
    ActivityPhase,
    ObservedSessionStatus,
    ObservedSessionSummary,
    ObservedStep,
    ObservedToolCall,
)

SAFE_SESSION_ID_RE = re.compile(r"^[0-9a-zA-Z_\-]{6,128}$")

# Generic secret-like value scrubbers (never embed literal vendor token prefixes).
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|private[_-]?token|cookie)"
    r"(\s*[:=]\s*['\"]?)([^\s'\",;}\]]{8,})"
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_QUOTE_PREFIX_RE = re.compile(r"@\[Quote\]\s*", re.IGNORECASE)
_MD_HEADING_OR_BULLET_RE = re.compile(r"^(?:#{1,6}\s+|[-*•]\s+)+")
_TRIVIAL_REPLIES = frozenset(
    {
        "好",
        "好的",
        "行",
        "嗯",
        "继续",
        "可以",
        "看看",
        "我看看",
        "试试",
        "弄一下",
        "你弄一下",
        "ok",
        "okay",
        "yes",
        "go",
        "continue",
        "你好",
        "您好",
        "哈喽",
        "在吗",
        "在么",
        "早",
        "早上好",
        "下午好",
        "晚上好",
        "hi",
        "hello",
        "hey",
        "yo",
        "ping",
        "test",
    }
)
_GREETING_PREFIX_RE = re.compile(
    r"^(?:你好|您好|哈喽|在吗|在么|早上好|下午好|晚上好|hi|hello|hey|good\s+(?:morning|afternoon|evening))"
    r"(?:[\s,!！，。.~?？:：]|$)",
    re.IGNORECASE,
)
_BOILERPLATE_TITLE_RE = re.compile(
    r"^(?:subagent\s+task\s+started|you\s+have\s+just\s+started|<system_message>|"
    r"the\s+following\s+is\s+a\s+<system_message>|session\s+[0-9a-f]{6,})",
    re.IGNORECASE,
)

_SYSTEM_WRAPPER_LINE_RE = re.compile(
    r"^(?:the\s+following\s+is\s+a\s+<system_message>.*|</?system_message>)$",
    re.IGNORECASE,
)
_SYSTEM_MSG_HEADER_RE = re.compile(
    r"^\[Message\]\s+(?:[a-zA-Z_]+=\S+\s+)*content=",
    re.IGNORECASE,
)
_SWARM_ASSIGNMENT_PREFIX_RE = re.compile(
    r"^You\s+have\s+just\s+started\.?\s*(?:Your\s+assignment\s*\([^)]*\)\s*:?\s*)?",
    re.IGNORECASE,
)
_LEADING_MENTION_RE = re.compile(r"^@[a-zA-Z0-9_\-]+\s+")
_ABS_WIN_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s`'\"<>|;,)]+)")
_ABS_POSIX_HOME_RE = re.compile(r"(?:/(?:Users|home)/[^\s`'\"<>|;,)]+)")

_JS_WRAPPER_START_RE = re.compile(
    r"^(?:store\s*\(|text\s*\(|await\b|eval\s*\(|load\s*\(|const\s+|let\s+|var\s+|function\b"
    r"|async\b|return\b|for\s*\(|if\s*\(|try\s*\{|Promise\.|tools\.|JSON\.)",
    re.IGNORECASE,
)
_JS_EXEC_CMD_PATTERNS = (
    re.compile(r"\b(?:cmd|command)\s*:\s*`((?:\\.|[^`])*)`", re.DOTALL),
    re.compile(r'\b(?:cmd|command)\s*:\s*"((?:\\.|[^"])*)"', re.DOTALL),
    re.compile(r"\b(?:cmd|command)\s*:\s*'((?:\\.|[^'])*)'", re.DOTALL),
)
_JS_TOOLS_CALL_RE = re.compile(r"\btools\.([A-Za-z0-9_]+)\s*\(")
_JS_PATH_ARG_RE = re.compile(
    r"""\b(?:path|file_path|target_file)\s*:\s*(?:`([^`]+)`|"([^"]+)"|'([^']+)')"""
)
_JS_WEB_LOAD_RE = re.compile(r"""load\s*\(\s*['"]web['"]\s*\)""", re.IGNORECASE)
_NOISY_CMD_RE = re.compile(
    r"(?:^\s*\$[A-Za-z_]|\$HOME\b|\$env:|[A-Za-z]:\\|String\.raw\b|Get-ChildItem|Select-Object|Get-PSDrive|Get-Location\s*;)",
    re.IGNORECASE,
)
_DIRECT_HUMANIZED_ACTIONS = frozenset(
    {
        "执行命令",
        "执行工具脚本",
        "检索在线文档",
        "检索代码与目录",
        "运行测试与检查",
        "查看代码变更",
        "应用代码补丁",
        "读取文件",
        "检索代码",
    }
)
_GENERIC_WORK_ACTIONS = frozenset(
    {
        "等待协同结果",
        "查看协作看板",
        "发送协作消息",
        "等待处理新指令",
        "已完成阶段回复",
        "分析任务思路",
        "执行工具脚本",
        "执行命令",
    }
)

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_COMMAND_CD_PREFIX_RE = re.compile(
    r"^(?:(?:Set-Location|cd|pushd)\s+(?:'[^']*'|\"[^\"]*\"|\S+)\s*(?:;|&&)\s*)+",
    re.IGNORECASE,
)
_FILE_EXT_RE = re.compile(
    r"""(?<![A-Za-z0-9_])(?:[A-Za-z]:[\\/]|[./\\~])?[A-Za-z0-9_.\-\\/]*[A-Za-z0-9_\-]+\."""
    r"""(?:py|ts|tsx|js|jsx|mjs|cjs|css|scss|html|json|yaml|yml|toml|md|sql|cs|go|rs|sh|ps1|txt|ini|cfg|xml|vue|svelte|java|kt|cpp|hpp|c|h)\b""",
    re.IGNORECASE,
)
_PATCH_FILE_RE = re.compile(
    r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s*(.+?)\s*$|^\*\*\*\s+Move\s+to:\s*(.+?)\s*$|^\+\+\+\s+b/(.+?)\s*$",
    re.MULTILINE,
)
_SAFE_TARGET_RE = re.compile(r"^[A-Za-z0-9._:@/\-]{1,64}$")

_TEST_CMD_RE = re.compile(
    r"(?i)(?:\bpytest\b|\bunittest\b|\bvitest\b|\bjest\b|\bmocha\b|\bruff\b|\bmypy\b"
    r"|\beslint\b|\btsc\b|\bflake8\b|\bblack\b|\bvite\s+build\b|\bnpm\b"
    r"|\bpnpm\s+(?:test|build|lint|check)\b|\byarn\s+(?:test|build|lint)\b"
    r"|\bcargo\s+(?:test|check|build|clippy)\b|\bgo\s+(?:test|vet|build)\b"
    r"|\bdotnet\s+(?:test|build)\b|\buv\s+run\s+(?:pytest|ruff|mypy)\b"
    r"|\btests?\b|\bbuild\b|\blint\b|\btypecheck\b|\bchecks?\b|\bverif(?:y|ication)\b"
    r"|测试|构建|验证|编译|单测)"
)
_REVIEW_CMD_RE = re.compile(
    r"(?i)(?:\bgit\s+(?:diff|show)\b|\bcode[\s_-]?review\b|\breview(?:er|ing)?\b|\baudit(?:or|ing)?\b|\bocr\b|评审|审查)"
)
_RESEARCH_CMD_RE = re.compile(
    r"(?i)(?:\brg\b|\bripgrep\b|\bgrep\b|\bfindstr\b|\bselect-string\b|\bget-content\b"
    r"|\bget-childitem\b|\bgit\s+(?:log|status)\b|\bwiki\b|\bquery\b"
    r"|\bsearch\b|\binspect\b|\blookup\b|检索|查询|查看|搜索)"
)
_BROWSER_HINT_RE = re.compile(r"(?i)(?:\bbrowser\b|\bplaywright\b|浏览器|巡检|截图)")
_REVIEW_ROLE_RE = re.compile(
    r"(?i)(?:\breview(?:er)?\b|\baudit(?:or)?\b|\bocr\b|\bverif(?:ier|y)\b|\bqa\b|评审|审查|验收)"
)
_RESEARCH_ROLE_RE = re.compile(
    r"(?i)(?:\bresearch(?:er)?\b|\bmapper\b|\bexplor(?:er|e)\b|\binvestigat(?:or|e)\b|调研|探索|排查)"
)
_PLAN_ROLE_RE = re.compile(
    r"(?i)(?:\bplan(?:ner)?\b|\barchitect\b|\bdesign(?:er)?\b|\bcoord(?:inator)?\b|\blead\b|规划|设计|协调)"
)
_CODING_ROLE_RE = re.compile(
    r"(?i)(?:\bcod(?:er|ing)\b|\bdev(?:eloper)?\b|\bbuild(?:er)?\b|\bimpl(?:ement)?\b|\bbackend\b|\bfrontend\b|\bui\b|开发|实现|编码)"
)
_TESTING_ROLE_RE = re.compile(r"(?i)(?:\btest(?:er|ing)?\b|测试)")

_CODING_TOOLS = frozenset(
    {
        "edit_file",
        "write_file",
        "apply_patch",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "create_file",
        "patch_file",
    }
)
_RESEARCH_TOOLS = frozenset(
    {
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "open_file",
        "search_web",
        "web_search",
        "read_url_content",
        "fetch_url",
        "grep_search",
        "grep_files",
        "find_by_name",
        "search_files",
        "list_dir",
        "list_resources",
        "read_resource",
    }
)
_COMMAND_TOOLS = frozenset(
    {
        "run_command",
        "exec_command",
        "shell_command",
        "shell",
        "exec",
        "js_repl",
        "command_status",
    }
)
_PLANNING_TOOLS = frozenset(
    {
        "update_steps",
        "update_plan",
        "write_plan",
    }
)
_WAITING_TOOLS = frozenset({"swarm_wait", "wait_agent"})
_DELEGATION_TOOLS = frozenset(
    {"invoke_subagent", "spawn_agent", "define_subagent", "swarm", "run_workflow"}
)
_BROWSER_TOOL_PREFIXES = (
    "browser",
    "playwright",
    "open_browser",
    "click_browser",
    "capture_browser",
    "scroll_browser",
    "type_browser",
)

_PHASE_FALLBACK_TASKS: dict[ActivityPhase, str] = {
    "coding": "编写与修改代码",
    "testing": "运行测试与构建",
    "researching": "检索与分析资料",
    "browsing": "浏览器页面巡检",
    "reviewing": "代码与方案评审",
    "planning": "规划执行步骤",
    "waiting": "等待响应指令",
    "error": "执行异常待排查",
    "idle": "会话待命",
}

DEFAULT_TAIL_READ_BYTES = 512 * 1024  # 512 KiB keeps live SSE polling fast on large logs.

_TSummary = TypeVar("_TSummary", bound=ObservedSessionSummary)


def clean_topic_title(
    text: str,
    *,
    secrets: SecretResolver | None,
    max_len: int = 64,
) -> str:
    """Turn raw user/system text into a crisp card title without markdown URLs or quote tags."""
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _QUOTE_PREFIX_RE.sub("", cleaned)
    cleaned = cleaned.replace("`", "")
    # Take only the first meaningful line so multi-paragraph prompts stay punchy.
    first_line = next((ln.strip() for ln in cleaned.splitlines() if ln.strip()), "")
    first_line = _MD_HEADING_OR_BULLET_RE.sub("", first_line).strip()
    return redact_preview(first_line, secrets=secrets, max_len=max_len)


def is_trivial_reply(text: str) -> bool:
    """Return True for short acknowledgments that should not overwrite a session's topic title."""
    stripped = re.sub(r"[！!。.?？,，\s]+", "", text).lower()
    return len(stripped) <= 4 or stripped in _TRIVIAL_REPLIES


def is_greeting_or_boilerplate(text: str) -> bool:
    """Return True for raw greetings, short acks, or system boilerplate unsuitable for work headlines."""
    stripped = text.strip()
    if not stripped:
        return True
    if _BOILERPLATE_TITLE_RE.match(stripped):
        return True
    if _GREETING_PREFIX_RE.match(stripped):
        return True
    normalized = re.sub(r"[！!。.?？,，\s]+", "", stripped).lower()
    return normalized in _TRIVIAL_REPLIES


def _scrub_abs_paths(text: str) -> str:
    """Replace full local home/drive paths inside free text with their leaf folder/file name."""

    def _to_leaf(match: re.Match[str]) -> str:
        raw = match.group(0).rstrip(":.,;)")
        leaf = re.split(r"[/\\]", raw.rstrip("/\\"))[-1].strip()
        return leaf or raw

    scrubbed = _ABS_WIN_PATH_RE.sub(_to_leaf, text)
    return _ABS_POSIX_HOME_RE.sub(_to_leaf, scrubbed)


def extract_system_brief_excerpt(
    content: str,
    *,
    secrets: SecretResolver | None,
    max_len: int = 72,
) -> str:
    """Strip `<SYSTEM_MESSAGE>` and swarm envelope headers to extract a clean, redacted brief excerpt."""
    if not content.strip():
        return ""
    lines: list[str] = []
    for raw_line in content.splitlines():
        ln = raw_line.strip()
        if not ln or _SYSTEM_WRAPPER_LINE_RE.match(ln):
            continue
        ln = _SYSTEM_MSG_HEADER_RE.sub("", ln).strip()
        ln = _SWARM_ASSIGNMENT_PREFIX_RE.sub("", ln).strip()
        ln = _LEADING_MENTION_RE.sub("", ln).strip()
        if not ln or _SYSTEM_WRAPPER_LINE_RE.match(ln):
            continue
        if ln.startswith("<") and ln.endswith(">"):
            continue
        if is_greeting_or_boilerplate(ln):
            continue
        lines.append(ln)

    if not lines:
        return ""
    candidate = _scrub_abs_paths(lines[0])
    cleaned = clean_topic_title(candidate, secrets=secrets, max_len=max_len)
    if not cleaned or is_greeting_or_boilerplate(cleaned):
        return ""
    return cleaned


def is_generic_work_action(action: str) -> bool:
    """Return True for low-signal wait/sync/script labels that should yield to plan or thought context."""
    stripped = action.strip()
    if not stripped:
        return True
    if stripped in _GENERIC_WORK_ACTIONS:
        return True
    return stripped.startswith(("等待协同结果:", "协同通信:"))


def summarize_codex_js_exec(
    raw_code: str,
    *,
    secrets: SecretResolver | None,
) -> tuple[str, list[str], str, bool] | None:
    """Summarize JS-wrapped Codex `exec`/`js_repl` calls without leaking raw JS syntax.

    Returns `(summary, file_targets, phase_hint, is_generic_script)` when JS wrapper code is detected,
    or `None` when the input is a plain shell command.
    """
    stripped = raw_code.strip()
    if not stripped:
        return None
    first_line = next((ln.strip() for ln in stripped.splitlines() if ln.strip()), "")
    if not (_JS_WRAPPER_START_RE.match(first_line) or "tools." in first_line):
        return None

    file_targets: list[str] = []
    if _JS_WEB_LOAD_RE.search(stripped):
        return ("检索在线文档", [], "search_web read_url_content", True)

    inner_cmd = ""
    for pat in _JS_EXEC_CMD_PATTERNS:
        m = pat.search(stripped)
        if m and m.group(1).strip():
            inner_cmd = m.group(1).strip()
            break

    if inner_cmd:
        file_targets.extend(extract_file_targets_from_command(inner_cmd, secrets=secrets))
        phase_hint = redact_preview(inner_cmd, secrets=secrets, max_len=200)
        is_multiline = "\n" in inner_cmd
        if not is_multiline and not _NOISY_CMD_RE.search(inner_cmd) and len(inner_cmd) <= 88:
            clean_cmd = compact_command_preview(inner_cmd, secrets=secrets, max_len=80)
            if clean_cmd and not _JS_WRAPPER_START_RE.match(clean_cmd):
                return (clean_cmd, file_targets, phase_hint, False)
        if _TEST_CMD_RE.search(phase_hint):
            return ("运行测试与检查", file_targets, phase_hint, True)
        if _REVIEW_CMD_RE.search(phase_hint):
            return ("查看代码变更", file_targets, phase_hint, True)
        if _RESEARCH_CMD_RE.search(phase_hint):
            return ("检索代码与目录", file_targets, phase_hint, True)
        return ("执行工具脚本", file_targets, phase_hint, True)

    tool_match = _JS_TOOLS_CALL_RE.search(stripped)
    if tool_match:
        inner_tool = tool_match.group(1).strip().lower()
        path_match = _JS_PATH_ARG_RE.search(stripped)
        path_leaf = ""
        if path_match:
            raw_p = next((g for g in path_match.groups() if g), "")
            path_leaf = extract_path_basename(raw_p, secrets=secrets)
            if path_leaf:
                file_targets.append(path_leaf)
        if inner_tool in _CODING_TOOLS:
            label = f"编辑 {path_leaf}" if path_leaf else "应用代码补丁"
            return (label, file_targets, f"{inner_tool} {path_leaf}".strip(), not path_leaf)
        if inner_tool in _RESEARCH_TOOLS:
            label = f"读取 {path_leaf}" if path_leaf else "检索代码"
            return (label, file_targets, f"{inner_tool} {path_leaf}".strip(), not path_leaf)
        if inner_tool in _PLANNING_TOOLS:
            return ("更新执行计划", file_targets, inner_tool, True)

    file_targets.extend(extract_file_targets_from_command(stripped, secrets=secrets))
    phase_hint = redact_preview(first_line, secrets=secrets, max_len=160)
    return ("执行工具脚本", file_targets, phase_hint, True)


def redact_preview(
    text: str,
    *,
    secrets: SecretResolver | None,
    max_len: int = 220,
) -> str:
    """Collapse whitespace, redact known secrets and credential patterns, and bound length."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    if secrets is not None:
        cleaned = secrets.redact_text(cleaned)
    cleaned = _BEARER_RE.sub("Bearer ***REDACTED***", cleaned)
    cleaned = _KV_SECRET_RE.sub(r"\1\2***REDACTED***", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def extract_path_basename(
    raw_path: str,
    *,
    secrets: SecretResolver | None,
) -> str:
    """Extract a safe file or directory basename without leaking local absolute parent paths."""
    cleaned = raw_path.strip().strip("'\"")
    if not cleaned:
        return ""
    cleaned = cleaned.rstrip("/\\")
    if not cleaned:
        return ""
    leaf = re.split(r"[/\\]", cleaned)[-1].strip()
    if not leaf:
        return ""
    redacted = redact_preview(leaf, secrets=secrets, max_len=64)
    if not redacted or "REDACTED" in redacted:
        return ""
    return redacted


def compact_command_preview(
    cmd: str,
    *,
    secrets: SecretResolver | None,
    max_len: int = 80,
) -> str:
    """Convert a shell command string into a redacted, path-light work preview."""
    first_line = next((ln.strip() for ln in cmd.splitlines() if ln.strip()), "")
    if not first_line:
        return ""
    redacted = redact_preview(first_line, secrets=secrets, max_len=240)
    stripped = _COMMAND_CD_PREFIX_RE.sub("", redacted).strip()
    target = stripped or redacted
    if len(target) > max_len:
        return target[: max_len - 1] + "…"
    return target


def extract_file_targets_from_command(
    cmd: str,
    *,
    secrets: SecretResolver | None,
) -> list[str]:
    """Extract safe file basenames referenced inside a command invocation."""
    if not cmd.strip():
        return []
    redacted = redact_preview(cmd, secrets=secrets, max_len=400)
    without_urls = _URL_RE.sub(" ", redacted)
    found: list[str] = []
    seen: set[str] = set()
    for match in _FILE_EXT_RE.finditer(without_urls):
        token = match.group(0).strip("'\"()[]{},;:")
        if not token or "REDACTED" in token or "=" in token:
            continue
        base = extract_path_basename(token, secrets=secrets)
        if not base or not _SAFE_TARGET_RE.match(base) or base.startswith("."):
            continue
        if base not in seen:
            seen.add(base)
            found.append(base)
    return found


def extract_patch_file_targets(
    patch_text: str,
    *,
    secrets: SecretResolver | None,
) -> list[str]:
    """Extract deduplicated file basenames touched by a Codex apply_patch payload."""
    if not patch_text.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _PATCH_FILE_RE.finditer(patch_text):
        raw = next((grp for grp in match.groups() if grp), "")
        base = extract_path_basename(raw, secrets=secrets)
        if base and base not in seen:
            seen.add(base)
            found.append(base)
    return found


def record_active_target(
    targets: list[str],
    value: str,
    *,
    secrets: SecretResolver | None,
    max_items: int = 5,
) -> None:
    """Insert a file basename or MCP tool target at the front (deduplicated, bounded)."""
    cleaned = redact_preview(value, secrets=secrets, max_len=64)
    if not cleaned or "REDACTED" in cleaned or len(cleaned) > 64:
        return
    if any(ch.isspace() for ch in cleaned):
        return
    if cleaned in targets:
        targets.remove(cleaned)
    targets.insert(0, cleaned)
    if len(targets) > max_items:
        del targets[max_items:]


def humanize_tool_action(
    tc: ObservedToolCall,
    *,
    secrets: SecretResolver | None,
) -> str:
    """Turn a structured tool call into a clean, work-centric action description."""
    name = tc.name.strip()
    lower = name.lower()
    summary = tc.summary.strip()
    target = tc.target.strip()
    clean_summary = summary if summary and summary != name else ""

    if lower in {"edit_file", "replace_file_content", "multi_replace_file_content", "patch_file"}:
        label = f"编辑 {target}" if target else "编辑代码"
    elif lower == "apply_patch":
        if clean_summary and clean_summary != "代码补丁":
            label = f"编辑 {clean_summary}"
        elif target:
            label = f"编辑 {target}"
        else:
            label = "应用代码补丁"
    elif lower in {"write_file", "write_to_file", "create_file"}:
        label = f"编写 {target}" if target else "写入文件"
    elif lower in {"read_file", "view_file", "view_file_outline", "view_code_item", "open_file"}:
        label = f"读取 {target}" if target else "读取文件"
    elif lower in {"grep_search", "grep_files", "search_files"}:
        detail = clean_summary or target
        label = f"检索代码: {detail}" if detail else "检索代码"
    elif lower in {"find_by_name", "list_dir"}:
        detail = target or clean_summary
        label = f"浏览目录: {detail}" if detail else "浏览目录"
    elif lower in {"search_web", "web_search", "read_url_content", "fetch_url"}:
        label = f"检索资料: {clean_summary}" if clean_summary else "检索资料"
    elif lower in {"run_command", "exec_command", "shell_command", "shell", "exec", "js_repl"}:
        if clean_summary in _DIRECT_HUMANIZED_ACTIONS or clean_summary.startswith(
            ("编辑 ", "读取 ", "编写 ", "检索", "运行", "查看")
        ):
            label = clean_summary
        elif clean_summary:
            label = f"执行命令: {clean_summary}"
        elif lower == "js_repl":
            label = "执行工具脚本"
        else:
            label = "执行命令"
    elif lower == "call_mcp_tool" or lower.startswith("mcp__"):
        mcp_target = target or clean_summary
        label = f"调用 {mcp_target}" if mcp_target else "调用 MCP 工具"
    elif lower in {"invoke_subagent", "spawn_agent"}:
        sub_label = clean_summary or target
        label = f"委派子代理: {sub_label}" if sub_label else "委派子代理"
    elif lower == "define_subagent":
        sub_label = clean_summary or target
        label = f"定义子代理: {sub_label}" if sub_label else "定义子代理"
    elif lower == "swarm":
        detail = clean_summary or target
        label = f"调度协作: {detail}" if detail else "调度协作"
    elif lower in {"post_message", "send_message", "send_input"}:
        detail = target or (clean_summary if clean_summary != "发送消息" else "")
        label = f"协同通信: {detail}" if detail else "发送协作消息"
    elif lower == "read_board":
        label = "查看协作看板"
    elif lower in {"swarm_wait", "wait_agent"}:
        label = f"等待协同结果: {target}" if target else "等待协同结果"
    elif lower == "close_agent":
        label = f"结束子代理: {target}" if target else "结束子代理"
    elif lower in {"update_steps", "update_plan", "write_plan"}:
        label = clean_summary or "更新执行计划"
    elif lower == "update_focus":
        label = clean_summary or "更新当前聚焦"
    elif lower == "manage_task":
        label = f"管理任务: {clean_summary}" if clean_summary else "管理后台任务"
    elif lower == "command_status":
        label = "检查命令输出"
    elif lower in {"send_command_input", "write_stdin"}:
        label = "发送命令输入"
    elif lower.startswith(_BROWSER_TOOL_PREFIXES) or "browser_subagent" in lower:
        label = f"浏览器巡检: {clean_summary}" if clean_summary else "浏览器巡检"
    else:
        detail = target or clean_summary
        label = f"调用 {name}: {detail}" if detail else f"调用 {name}"

    return redact_preview(label, secrets=secrets, max_len=96)


def _classify_tool_phase(tc: ObservedToolCall, hint_text: str) -> ActivityPhase | None:
    name = tc.name.strip().lower()
    combined = f"{name} {tc.summary} {tc.target} {hint_text}".strip()

    if name.startswith(_BROWSER_TOOL_PREFIXES) or "browser_subagent" in name:
        return "browsing"
    if "playwright" in combined.lower():
        return "browsing"
    if name in _CODING_TOOLS:
        return "coding"
    if name in _PLANNING_TOOLS:
        return "planning"
    if name in _WAITING_TOOLS:
        return "waiting"
    if name in _COMMAND_TOOLS:
        if _TEST_CMD_RE.search(combined):
            return "testing"
        if _REVIEW_CMD_RE.search(combined):
            return "reviewing"
        if _BROWSER_HINT_RE.search(combined):
            return "browsing"
        if _RESEARCH_CMD_RE.search(combined):
            return "researching"
        return None
    if _REVIEW_ROLE_RE.search(name) or "open-code-review" in combined.lower():
        return "reviewing"
    if name in _RESEARCH_TOOLS:
        return "researching"
    if any(kw in name for kw in ("wiki", "search", "docs", "query")):
        return "researching"
    if name == "call_mcp_tool" or name.startswith("mcp__"):
        low = combined.lower()
        if _BROWSER_HINT_RE.search(low):
            return "browsing"
        if _REVIEW_ROLE_RE.search(low):
            return "reviewing"
        if any(
            kw in low
            for kw in ("wiki", "search", "docs", "reference", "read", "list", "get", "query")
        ):
            return "researching"
        return None
    if name in _DELEGATION_TOOLS:
        return "planning"
    return None


def _classify_role_phase(role: str, agent_type: str) -> ActivityPhase | None:
    role_text = f"{role} {agent_type}".strip()
    if not role_text:
        return None
    if _BROWSER_HINT_RE.search(role_text):
        return "browsing"
    if _REVIEW_ROLE_RE.search(role_text):
        return "reviewing"
    if _TESTING_ROLE_RE.search(role_text):
        return "testing"
    if _RESEARCH_ROLE_RE.search(role_text):
        return "researching"
    if _PLAN_ROLE_RE.search(role_text):
        return "planning"
    if _CODING_ROLE_RE.search(role_text):
        return "coding"
    return None


def _classify_focus_phase(text: str) -> ActivityPhase | None:
    if not text.strip():
        return None
    if _TEST_CMD_RE.search(text):
        return "testing"
    if _REVIEW_ROLE_RE.search(text):
        return "reviewing"
    if _BROWSER_HINT_RE.search(text):
        return "browsing"
    if _CODING_ROLE_RE.search(text) or any(
        kw in text.lower() for kw in ("edit", "write", "fix", "refactor", "修改", "修复", "编辑")
    ):
        return "coding"
    if _RESEARCH_ROLE_RE.search(text) or any(
        kw in text.lower()
        for kw in ("read", "search", "inspect", "analyze", "读取", "检索", "分析")
    ):
        return "researching"
    if _PLAN_ROLE_RE.search(text) or any(kw in text.lower() for kw in ("spec", "方案", "计划")):
        return "planning"
    return None


def infer_activity_phase(
    *,
    status: ObservedSessionStatus,
    latest_event_kind: str,
    recent_tools: Sequence[tuple[ObservedToolCall, str]],
    role: str = "",
    agent_type: str = "",
    current_focus: str = "",
    steps: Sequence[ObservedStep] = (),
) -> ActivityPhase:
    """Infer a semantic work phase from live status, recent tools, role/type, and active focus."""
    if status == ObservedSessionStatus.ERROR:
        return "error"
    if status == ObservedSessionStatus.WAITING:
        return "waiting"
    if status == ObservedSessionStatus.IDLE:
        return "idle"
    if latest_event_kind == "error":
        return "error"

    role_phase = _classify_role_phase(role, agent_type)

    meaningful_tools = [
        (tc, hint) for tc, hint in recent_tools if tc.name.strip().lower() != "update_focus"
    ]
    if meaningful_tools:
        latest_tc, latest_hint = meaningful_tools[-1]
        latest_tool_phase = _classify_tool_phase(latest_tc, latest_hint)
        if role_phase in {"browsing", "reviewing"} and latest_tool_phase in {None, "researching"}:
            return role_phase
        if latest_tool_phase is not None:
            return latest_tool_phase

        for prev_tc, prev_hint in reversed(meaningful_tools[:-1][-4:]):
            prev_phase = _classify_tool_phase(prev_tc, prev_hint)
            if prev_phase is not None:
                if role_phase in {"browsing", "reviewing"} and prev_phase == "researching":
                    return role_phase
                return prev_phase

    if role_phase is not None:
        return role_phase

    active_step = next((s.title for s in steps if s.status == "in_progress" and s.title), "")
    focus_phase = _classify_focus_phase(f"{active_step} {current_focus}")
    if focus_phase is not None:
        return focus_phase

    if latest_event_kind == "user":
        return "waiting"
    if latest_event_kind == "thought":
        return "planning"
    if meaningful_tools:
        return "coding"
    return "idle"


def derive_current_task(
    *,
    steps: Sequence[ObservedStep],
    current_focus: str,
    latest_tool_action: str,
    activity_phase: ActivityPhase,
    is_subagent: bool,
    role: str,
    official_title: str,
    fallback_title: str,
    secrets: SecretResolver | None,
    plan_task: str = "",
    brief_excerpt: str = "",
    thought_fallback: str = "",
) -> str:
    """Derive a concise, work-centric headline describing what the agent is doing right now."""
    in_progress = next(
        (s.title.strip() for s in steps if s.status == "in_progress" and s.title.strip()),
        "",
    )
    if in_progress:
        return redact_preview(in_progress, secrets=secrets, max_len=72)

    if current_focus.strip() and not is_greeting_or_boilerplate(current_focus):
        return redact_preview(current_focus, secrets=secrets, max_len=72)

    tool_action = latest_tool_action.strip()
    if tool_action and not is_generic_work_action(tool_action):
        return redact_preview(tool_action, secrets=secrets, max_len=72)

    if plan_task.strip() and not is_greeting_or_boilerplate(plan_task):
        cleaned_plan = clean_topic_title(plan_task, secrets=secrets, max_len=72)
        if cleaned_plan:
            return cleaned_plan

    if thought_fallback.strip() and not is_greeting_or_boilerplate(thought_fallback):
        cleaned_thought = clean_topic_title(thought_fallback, secrets=secrets, max_len=72)
        if cleaned_thought:
            return cleaned_thought

    if is_subagent and brief_excerpt.strip() and not is_greeting_or_boilerplate(brief_excerpt):
        cleaned_brief = clean_topic_title(brief_excerpt, secrets=secrets, max_len=72)
        if cleaned_brief:
            return cleaned_brief

    if tool_action:
        return redact_preview(tool_action, secrets=secrets, max_len=72)

    if is_subagent and role.strip():
        return redact_preview(role, secrets=secrets, max_len=72)

    if official_title.strip() and not is_greeting_or_boilerplate(official_title):
        cleaned_official = clean_topic_title(official_title, secrets=secrets, max_len=64)
        if cleaned_official:
            return cleaned_official

    if fallback_title.strip() and not is_greeting_or_boilerplate(fallback_title):
        cleaned_fallback = clean_topic_title(fallback_title, secrets=secrets, max_len=48)
        if cleaned_fallback and not is_greeting_or_boilerplate(cleaned_fallback):
            return cleaned_fallback

    return _PHASE_FALLBACK_TASKS.get(activity_phase, "会话待命")


def derive_mission_label(
    *,
    official_title: str,
    workspace: str,
    is_subagent: bool,
    parent_mission_label: str,
    fallback_title: str,
    secrets: SecretResolver | None,
    plan_task: str = "",
) -> str:
    """Derive a concise (<= 48 char) project/workspace or official topic label."""
    if is_subagent and plan_task.strip() and not _BOILERPLATE_TITLE_RE.match(plan_task.strip()):
        cleaned = clean_topic_title(plan_task, secrets=secrets, max_len=48)
        if cleaned:
            return cleaned

    if official_title.strip() and not _BOILERPLATE_TITLE_RE.match(official_title.strip()):
        cleaned = clean_topic_title(official_title, secrets=secrets, max_len=48)
        if cleaned:
            return cleaned

    if workspace.strip():
        cleaned = clean_topic_title(workspace, secrets=secrets, max_len=48)
        if cleaned:
            return cleaned

    if is_subagent and parent_mission_label.strip():
        return clean_topic_title(parent_mission_label, secrets=secrets, max_len=48)

    if fallback_title.strip() and not is_greeting_or_boilerplate(fallback_title):
        cleaned = clean_topic_title(fallback_title, secrets=secrets, max_len=48)
        if cleaned and not is_greeting_or_boilerplate(cleaned):
            return cleaned

    return ""


def filter_active_hierarchy(items: Sequence[_TSummary]) -> list[_TSummary]:
    """Keep active sessions, all their ancestor parents, and attached subagents of active sessions."""
    by_id: dict[str, _TSummary] = {item.session_id: item for item in items}
    children_by_parent: dict[str, list[str]] = {}
    for item in items:
        pid = item.parent_session_id
        if pid and pid in by_id and pid != item.session_id:
            children_by_parent.setdefault(pid, []).append(item.session_id)

    active_ids = {item.session_id for item in items if item.status == ObservedSessionStatus.ACTIVE}
    if not active_ids:
        return []

    keep_ids: set[str] = set(active_ids)

    # Upward closure: always pull in creator parent chain so active subagents never detach.
    for sid in list(active_ids):
        visited: set[str] = {sid}
        cur_parent = by_id[sid].parent_session_id
        while cur_parent and cur_parent in by_id and cur_parent not in visited:
            visited.add(cur_parent)
            keep_ids.add(cur_parent)
            cur_parent = by_id[cur_parent].parent_session_id

    # Downward attachment: keep attached subagent trees under active sessions.
    queue: deque[str] = deque(active_ids)
    visited_down: set[str] = set(active_ids)
    while queue:
        cur = queue.popleft()
        for child_id in children_by_parent.get(cur, ()):
            keep_ids.add(child_id)
            if child_id not in visited_down:
                visited_down.add(child_id)
                queue.append(child_id)

    return [item for item in items if item.session_id in keep_ids]


def select_session_tree_ids(
    items: Sequence[ObservedSessionSummary],
    *,
    limit: int,
) -> list[str]:
    """Select top root sessions and all of their descendants (preserving multi-tier hierarchies)."""
    by_id: dict[str, ObservedSessionSummary] = {item.session_id: item for item in items}
    children_by_parent: dict[str, list[str]] = {}
    for item in items:
        pid = item.parent_session_id
        if pid and pid in by_id and pid != item.session_id:
            children_by_parent.setdefault(pid, []).append(item.session_id)

    for child_list in children_by_parent.values():
        child_list.sort(key=lambda cid: by_id[cid].seconds_since_activity)

    roots = [
        item for item in items if not item.parent_session_id or item.parent_session_id not in by_id
    ]

    def _subtree_sort_key(root: ObservedSessionSummary) -> tuple[bool, float]:
        has_active = root.status == ObservedSessionStatus.ACTIVE
        min_sec = root.seconds_since_activity
        queue: deque[str] = deque([root.session_id])
        seen: set[str] = {root.session_id}
        while queue:
            cur = queue.popleft()
            for cid in children_by_parent.get(cur, ()):
                if cid in seen:
                    continue
                seen.add(cid)
                child = by_id[cid]
                if child.status == ObservedSessionStatus.ACTIVE:
                    has_active = True
                if child.seconds_since_activity < min_sec:
                    min_sec = child.seconds_since_activity
                queue.append(cid)
        return (not has_active, min_sec)

    roots.sort(key=_subtree_sort_key)

    selected_ids: list[str] = []
    selected_set: set[str] = set()
    max_total = max(1, limit)

    for root in roots:
        if len(selected_ids) >= max_total:
            break
        queue = deque([root.session_id])
        while queue:
            cur = queue.popleft()
            if cur in selected_set:
                continue
            selected_set.add(cur)
            selected_ids.append(cur)
            for cid in children_by_parent.get(cur, ()):
                if cid not in selected_set:
                    queue.append(cid)

    return selected_ids


def parse_iso_epoch(raw: str) -> float | None:
    """Parse an ISO-8601 timestamp string into POSIX epoch seconds."""
    if not raw:
        return None
    try:
        normalized = raw.replace("Z", "+00:00")
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None


def read_head_and_tail_lines(
    path: Path,
    *,
    head_limit: int = 24,
    max_tail_bytes: int = DEFAULT_TAIL_READ_BYTES,
) -> tuple[list[str], list[str]]:
    """Read the first `head_limit` non-empty lines and up to `max_tail_bytes` from file tail."""
    file_size = path.stat().st_size
    head_lines: list[str] = []
    tail_lines: list[str] = []

    with path.open("rb") as fh:
        for _ in range(head_limit):
            raw = fh.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="ignore").strip()
            if line:
                head_lines.append(line)

        if file_size <= max_tail_bytes:
            fh.seek(0)
            tail_lines = [
                ln.strip()
                for ln in fh.read().decode("utf-8", errors="ignore").splitlines()
                if ln.strip()
            ]
        else:
            fh.seek(file_size - max_tail_bytes)
            chunk = fh.read().decode("utf-8", errors="ignore")
            raw_tail = chunk.splitlines()
            if raw_tail:
                raw_tail = raw_tail[1:]  # Drop partial first line from seek offset.
            tail_lines = [ln.strip() for ln in raw_tail if ln.strip()]

    return head_lines, tail_lines


__all__ = [
    "DEFAULT_TAIL_READ_BYTES",
    "SAFE_SESSION_ID_RE",
    "clean_topic_title",
    "compact_command_preview",
    "derive_current_task",
    "derive_mission_label",
    "extract_file_targets_from_command",
    "extract_patch_file_targets",
    "extract_path_basename",
    "extract_system_brief_excerpt",
    "filter_active_hierarchy",
    "humanize_tool_action",
    "infer_activity_phase",
    "is_generic_work_action",
    "is_greeting_or_boilerplate",
    "is_trivial_reply",
    "parse_iso_epoch",
    "read_head_and_tail_lines",
    "record_active_target",
    "redact_preview",
    "select_session_tree_ids",
    "summarize_codex_js_exec",
]
