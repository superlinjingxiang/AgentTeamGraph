"""Tests for read-only session observers and live /api/sessions REST/SSE endpoints."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from agentteamgraph.core.config import RuntimeSettings
from agentteamgraph.observers import (
    AntigravityTranscriptObserver,
    CodexSessionObserver,
    ObserverRegistry,
)
from agentteamgraph.server.app import create_app


def _write_transcript(brain_dir: Path, session_id: str, records: list[dict[str, object]]) -> Path:
    log_file = brain_dir / session_id / ".system_generated" / "logs" / "transcript.jsonl"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return log_file


def _write_codex_rollout(
    sessions_dir: Path, session_id: str, records: list[dict[str, object]]
) -> Path:
    log_file = (
        sessions_dir / "2026" / "12" / "31" / f"rollout-2026-12-31T14-00-00-{session_id}.jsonl"
    )
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return log_file


def test_antigravity_observer_links_subagents_and_redacts_secrets(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    parent_id = "11111111-1111-1111-1111-111111111111"
    child_id = "22222222-2222-2222-2222-222222222222"

    _write_transcript(
        brain_dir,
        parent_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-31T07:00:00Z",
                "content": "<USER_REQUEST>\n检查一下 API 和 token=super_secret_value_123\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-31T07:00:05Z",
                "model": "test-model",
                "input_tokens": 100,
                "cache_read_tokens": 200,
                "output_tokens": 50,
                "thinking": "先排查本地路由，再核对子代理输出，不要暴露 secret=very_secret_987。",
                "tool_calls": [
                    {"name": "update_focus", "args": {"focus": json.dumps("检查子代理健康状态")}},
                    {
                        "name": "update_steps",
                        "args": {
                            "steps": json.dumps(
                                [
                                    {"title": "读取配置", "status": "done"},
                                    {"title": "打开浏览器", "status": "in_progress"},
                                ]
                            )
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": json.dumps("Browser Checker"),
                            "TypeName": json.dumps("browser"),
                            "Model": json.dumps("flash"),
                            "Prompt": json.dumps("Open app with Bearer abcdefghijklmnop"),
                        },
                    },
                ],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-31T07:00:06Z",
                "content": f'Created the following subagent:\n{{\n  "conversationId":  "{child_id}"\n}}',
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "exit_code": 1,
                "created_at": "2026-12-31T07:00:09Z",
                "content": "Command failed: api_key=my_hidden_key_999",
            },
        ],
    )

    _write_transcript(
        brain_dir,
        child_id,
        [
            {
                "step_index": 0,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "created_at": "2026-12-31T07:00:07Z",
                "content": "Subagent task started",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-31T07:00:08Z",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"toolSummary": json.dumps("Inspect page state")},
                    }
                ],
            },
        ],
    )

    observer = AntigravityTranscriptObserver(
        brain_dir, active_window_seconds=300, enable_live_service=False
    )
    registry = ObserverRegistry([observer])
    snap = registry.snapshot(limit=20)

    assert snap["total_sessions"] == 2
    assert snap["root_count"] == 1
    assert snap["subagent_count"] == 1
    assert snap["active_count"] == 2

    root = snap["sessions"][0]
    assert root["session_id"] == parent_id
    assert root["current_focus"] == "检查子代理健康状态"
    assert "先排查本地路由" in root["current_thought"]
    assert "very_secret_987" not in root["current_thought"]
    assert root["steps_done"] == 1
    assert root["steps_total"] == 2
    assert root["error_count"] == 1
    assert "super_secret_value_123" not in root["title"]
    assert "***REDACTED***" in root["title"]
    assert len(root["children"]) == 1
    assert root["children"][0]["session_id"] == child_id
    assert root["children"][0]["role"] == "Browser Checker"
    assert root["children"][0]["agent_type"] == "browser"

    detail = observer.get_session(parent_id)
    assert detail is not None
    serialized = detail.model_dump_json()
    assert "super_secret_value_123" not in serialized
    assert "abcdefghijklmnop" not in serialized
    assert "my_hidden_key_999" not in serialized
    assert "very_secret_987" not in serialized
    assert len(detail.recent_thoughts) == 1
    assert detail.recent_thoughts[0].kind == "thought"
    assert detail.tokens.input_tokens == 100
    assert detail.tokens.cache_read_tokens == 200
    assert detail.tokens.output_tokens == 50

    assert observer.get_session("../etc/passwd") is None


def test_api_sessions_endpoints_and_sse(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    _write_transcript(
        brain_dir,
        sid,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-31T07:20:00Z",
                "content": "<USER_REQUEST>\n实时查看对话任务状态\n</USER_REQUEST>",
            }
        ],
    )

    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
        atg_antigravity_brain_dir=str(brain_dir),
        atg_observer_active_window_seconds=300,
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        list_resp = client.get("/api/sessions")
        assert list_resp.status_code == 200
        body = list_resp.json()
        assert body["total_sessions"] == 1
        assert body["sessions"][0]["session_id"] == sid
        assert body["sessions"][0]["title"] == "实时查看对话任务状态"

        detail_resp = client.get(f"/api/sessions/{sid}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["events"][0]["kind"] == "user"

        missing = client.get("/api/sessions/nonexistent-id-000")
        assert missing.status_code == 404

        sse_resp = client.get("/api/sessions/stream?max_events=1&interval_seconds=1")
        assert sse_resp.status_code == 200
        assert "event: snapshot" in sse_resp.text
        assert sid in sse_resp.text


def test_codex_observer_links_subagents_thoughts_and_multi_source_api(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex_sessions"
    agy_id = "aaaaaaaa-1111-2222-3333-444444444444"
    codex_parent_id = "01a2c0c8-cb83-76e1-bbba-5ed5935176a8"
    codex_child_id = "01a2c0ca-0930-7233-84ab-d857643129dd"

    _write_transcript(
        brain_dir,
        agy_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-31T07:20:00Z",
                "content": "<USER_REQUEST>\nAntigravity 对话\n</USER_REQUEST>",
            }
        ],
    )

    _write_codex_rollout(
        codex_dir,
        codex_parent_id,
        [
            {
                "timestamp": "2026-12-31T07:21:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "id": codex_parent_id,
                    "cwd": str(tmp_path / "demo_repo"),
                    "originator": "Codex Desktop",
                    "source": "vscode",
                },
            },
            {
                "timestamp": "2026-12-31T07:21:01Z",
                "ordinal": 1,
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "UserMessage",
                        "content": [{"type": "text", "text": "优化压测报告图表"}],
                    },
                },
            },
            {
                "timestamp": "2026-12-31T07:21:02Z",
                "ordinal": 2,
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "AgentMessage",
                        "phase": "commentary",
                        "content": [
                            {
                                "type": "Text",
                                "text": "我先查报告接口结构，token=codex_secret_777 不应泄漏。",
                            }
                        ],
                    },
                },
            },
            {
                "timestamp": "2026-12-31T07:21:03Z",
                "ordinal": 3,
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "update_plan",
                    "arguments": json.dumps(
                        {
                            "plan": [
                                {"step": "检查图表 schema", "status": "completed"},
                                {"step": "更新前端组件", "status": "in_progress"},
                            ]
                        }
                    ),
                },
            },
            {
                "timestamp": "2026-12-31T07:21:04Z",
                "ordinal": 4,
                "type": "token_usage_record",
                "payload": {
                    "model": "gpt-6.3-astra",
                    "thread_token_usage": {
                        "input_tokens": 5000,
                        "cached_input_tokens": 3000,
                        "output_tokens": 420,
                    },
                },
            },
        ],
    )

    _write_codex_rollout(
        codex_dir,
        codex_child_id,
        [
            {
                "timestamp": "2026-12-31T07:21:05Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "id": codex_child_id,
                    "cwd": str(tmp_path / "demo_repo"),
                    "originator": "Codex Desktop",
                    "source": {
                        "subagent": {
                            "thread_spawn": {
                                "parent_thread_id": codex_parent_id,
                                "depth": 1,
                                "agent_path": "/root/requirements_researcher",
                                "agent_nickname": "Hooke",
                                "agent_role": "researcher",
                            }
                        }
                    },
                },
            },
            {
                "timestamp": "2026-12-31T07:21:06Z",
                "ordinal": 1,
                "type": "event_msg",
                "payload": {
                    "type": "agent_reasoning",
                    "text": "正在比对字段契约差异。",
                },
            },
        ],
    )

    codex_obs = CodexSessionObserver(codex_dir, active_window_seconds=300)
    detail = codex_obs.get_session(codex_parent_id)
    assert detail is not None
    assert detail.title == "优化压测报告图表"
    assert detail.workspace == "demo_repo"
    assert detail.model == "gpt-6.3-astra"
    assert detail.steps_done == 1
    assert detail.steps_total == 2
    assert detail.current_focus == "更新前端组件"
    assert "我先查报告接口结构" in detail.current_thought
    assert "codex_secret_777" not in detail.model_dump_json()
    assert detail.tokens.input_tokens == 5000
    assert detail.child_ids == [codex_child_id]

    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
        atg_antigravity_brain_dir=str(brain_dir),
        atg_codex_sessions_dir=str(codex_dir),
        atg_observer_active_window_seconds=300,
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        all_resp = client.get("/api/sessions")
        assert all_resp.status_code == 200
        all_body = all_resp.json()
        assert all_body["total_sessions"] == 3
        assert all_body["root_count"] == 2
        assert all_body["subagent_count"] == 1
        assert len(all_body["sources"]) == 2

        codex_only = client.get("/api/sessions?source=codex")
        assert codex_only.status_code == 200
        codex_body = codex_only.json()
        assert codex_body["total_sessions"] == 2
        assert codex_body["sessions"][0]["session_id"] == codex_parent_id
        assert codex_body["sessions"][0]["children"][0]["session_id"] == codex_child_id
        assert "Hooke" in codex_body["sessions"][0]["children"][0]["role"]


def test_observer_registry_breaks_cycles_and_deduplicates() -> None:
    from agentteamgraph.observers.base import (
        BaseSessionObserver,
        ObservedSessionDetail,
        ObservedSessionSummary,
        ObserverSourceStatus,
    )

    class _CyclicObserver(BaseSessionObserver):
        source_id = "cyclic"
        label = "Cyclic"

        def source_status(self) -> ObserverSourceStatus:
            return ObserverSourceStatus(source_id=self.source_id, label=self.label, available=True)

        def list_sessions(
            self, *, limit: int = 30, active_only: bool = False
        ) -> list[ObservedSessionSummary]:
            return [
                ObservedSessionSummary(
                    session_id="sess-a",
                    source="cyclic",
                    title="A",
                    parent_session_id="sess-b",
                    seconds_since_activity=1.0,
                ),
                ObservedSessionSummary(
                    session_id="sess-b",
                    source="cyclic",
                    title="B",
                    parent_session_id="sess-a",
                    seconds_since_activity=2.0,
                ),
                ObservedSessionSummary(
                    session_id="sess-self",
                    source="cyclic",
                    title="Self",
                    parent_session_id="sess-self",
                    seconds_since_activity=3.0,
                ),
                ObservedSessionSummary(
                    session_id="sess-a",
                    source="cyclic",
                    title="A-dup",
                    parent_session_id="sess-b",
                    seconds_since_activity=10.0,
                ),
            ]

        def get_session(
            self, session_id: str, *, events_limit: int = 80
        ) -> ObservedSessionDetail | None:
            return None

    snap = ObserverRegistry([_CyclicObserver()]).snapshot()
    assert snap["total_sessions"] == 3
    assert snap["root_count"] >= 2


def test_local_brand_icon_endpoint_and_allowlist(tmp_path: Path) -> None:
    icons_dir = tmp_path / ".local" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    (icons_dir / "codex_light.png").write_bytes(b"\x89PNG\r\n\x1a\nlight")
    (icons_dir / "codex_dark.png").write_bytes(b"\x89PNG\r\n\x1a\ndark")

    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        light_resp = client.get("/api/observers/icons/codex?theme=light")
        assert light_resp.status_code == 200
        assert light_resp.headers["content-type"].startswith("image/png")
        assert light_resp.content.endswith(b"light")

        dark_resp = client.get("/api/observers/icons/codex?theme=dark")
        assert dark_resp.status_code == 200
        assert dark_resp.content.endswith(b"dark")

        # Demo mode without local override returns 404 (never leaks host app icons in tests).
        assert client.get("/api/observers/icons/antigravity").status_code == 404
        # Disallowed source or traversal returns 404.
        assert client.get("/api/observers/icons/unknown_app").status_code == 404


def test_codex_session_index_title_and_markdown_cleanup(tmp_path: Path) -> None:
    codex_dir = tmp_path / "codex_root" / "sessions"
    sid = "01a2c0c8-1111-2222-3333-444444444444"
    _write_codex_rollout(
        codex_dir,
        sid,
        [
            {
                "timestamp": "2026-12-31T07:21:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": sid, "cwd": str(tmp_path / "repo")},
            },
            {
                "timestamp": "2026-12-31T07:21:01Z",
                "ordinal": 1,
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": "看一下[方案文档](D:/tmp/plan.md)有什么问题",
                },
            },
            {
                "timestamp": "2026-12-31T07:21:05Z",
                "ordinal": 2,
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "我看看"},
            },
        ],
    )

    obs = CodexSessionObserver(codex_dir, active_window_seconds=300)
    # Without session_index.jsonl, cleans markdown link and ignores trivial reply "我看看".
    d1 = obs.get_session(sid)
    assert d1 is not None
    assert d1.title == "看一下方案文档有什么问题"

    # With session_index.jsonl present, prefers official thread_name.
    index_file = codex_dir.parent / "session_index.jsonl"
    index_file.write_text(
        json.dumps({"id": sid, "thread_name": "测试平台定时压测"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    d2 = obs.get_session(sid)
    assert d2 is not None
    assert d2.title == "测试平台定时压测"
    assert d2.mission_label == "测试平台定时压测"
    assert d2.current_task == "测试平台定时压测"


def _set_file_age_seconds(path: Path, age_seconds: float) -> None:
    target_ts = time.time() - age_seconds
    os.utime(path, (target_ts, target_ts))


def test_antigravity_work_centric_phases_humanized_actions_files_and_mission(
    tmp_path: Path,
) -> None:
    brain_dir = tmp_path / "brain"

    # 1. Coding + active_files deduplication/cap (up to 5, most recent first) + official artifact mission_label.
    coding_id = "10000000-1111-1111-1111-111111111111"
    _write_transcript(
        brain_dir,
        coding_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-31T08:00:00Z",
                "content": "<USER_REQUEST>\n你好，帮我改一下 [设计文档](C:/tmp/secret.md)\n第二段不要进标题\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:02Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": json.dumps("/repo/src/first.py")}},
                    {"name": "read_file", "args": {"Path": json.dumps("/repo/src/app.py")}},
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": json.dumps("agentteamgraph"),
                            "ToolName": json.dumps("atg_list_agents"),
                        },
                    },
                    {"name": "write_file", "args": {"Path": json.dumps("/repo/web/types.ts")}},
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/web/App.tsx")}},
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/web/AgentIcon.tsx")}},
                    {"name": "read_file", "args": {"Path": json.dumps("/repo/src/app.py")}},
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/web/AgentIcon.tsx")}},
                ],
            },
        ],
    )
    (brain_dir / coding_id / "implementation_plan.md").write_text(
        "# Live Team Board Work-Centric Upgrade Plan With Extra Long Suffix Beyond Limit\n",
        encoding="utf-8",
    )

    # 2. Testing via run_command (pytest/ruff/mypy) + humanized command summary.
    testing_id = "20000000-1111-1111-1111-111111111111"
    _write_transcript(
        brain_dir,
        testing_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-31T08:00:00Z",
                "content": "<USER_REQUEST>\n跑一下后端测试\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:03Z",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "toolSummary": json.dumps("Run full ATG checks"),
                            "CommandLine": json.dumps(
                                "uv run pytest -q tests/test_session_observers.py"
                            ),
                        },
                    }
                ],
            },
        ],
    )

    # 3. Researching via MCP / search_web / read_file.
    research_id = "30000000-1111-1111-1111-111111111111"
    _write_transcript(
        brain_dir,
        research_id,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:04Z",
                "tool_calls": [
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": json.dumps("agentteamgraph"),
                            "ToolName": json.dumps("atg_list_agents"),
                        },
                    }
                ],
            }
        ],
    )

    # 4. Planning via update_steps + priority check (in_progress step > current_focus > latest tool).
    planning_id = "40000000-1111-1111-1111-111111111111"
    _write_transcript(
        brain_dir,
        planning_id,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:05Z",
                "tool_calls": [
                    {"name": "update_focus", "args": {"focus": json.dumps("规划前后端联调方案")}},
                    {
                        "name": "update_steps",
                        "args": {
                            "steps": json.dumps(
                                [
                                    {"title": "梳理接口字段", "status": "done"},
                                    {"title": "对齐前后端契约", "status": "in_progress"},
                                ]
                            )
                        },
                    },
                ],
            }
        ],
    )

    # 5. Greeting-only + assistant reply dump must NOT echo raw prompt or assistant prose into current_task/latest_action.
    greeting_id = "50000000-1111-1111-1111-111111111111"
    greeting_log = _write_transcript(
        brain_dir,
        greeting_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-01-01T00:00:00Z",
                "content": "<USER_REQUEST>\n你好，帮我看下这个\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:05Z",
                "content": "当然可以！这是一段非常长的助手回复正文，绝对不应该直接原样塞进卡片主标题或动作栏里。",
            },
        ],
    )
    _set_file_age_seconds(greeting_log, 900)

    # 6. Waiting (old user input with no response yet) & Error (old failed command).
    waiting_id = "60000000-1111-1111-1111-111111111111"
    waiting_log = _write_transcript(
        brain_dir,
        waiting_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-01-01T00:00:00Z",
                "content": "<USER_REQUEST>\n你好\n</USER_REQUEST>",
            }
        ],
    )
    _set_file_age_seconds(waiting_log, 900)

    error_id = "70000000-1111-1111-1111-111111111111"
    error_log = _write_transcript(
        brain_dir,
        error_id,
        [
            {
                "step_index": 0,
                "type": "GENERIC",
                "created_at": "2026-01-01T00:00:00Z",
                "exit_code": 2,
                "content": "Process failed with error",
            }
        ],
    )
    _set_file_age_seconds(error_log, 900)

    # 7. Reviewer subagent reading files should resolve to `reviewing` phase.
    reviewer_parent_id = "80000000-1111-1111-1111-111111111111"
    reviewer_child_id = "81000000-1111-1111-1111-111111111111"
    _write_transcript(
        brain_dir,
        reviewer_parent_id,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:06Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": json.dumps("Code Reviewer"),
                            "TypeName": json.dumps("reviewer"),
                            "Prompt": json.dumps("Audit observer diffs"),
                        },
                    }
                ],
            },
            {
                "step_index": 1,
                "type": "GENERIC",
                "created_at": "2026-12-31T08:00:07Z",
                "content": f'Created the following subagent:\n{{"conversationId": "{reviewer_child_id}"}}',
            },
        ],
    )
    _write_transcript(
        brain_dir,
        reviewer_child_id,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-31T08:00:07Z",
                "content": "Subagent task started",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:00:08Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": json.dumps("/repo/src/app.py")}}
                ],
            },
        ],
    )

    obs = AntigravityTranscriptObserver(
        brain_dir, active_window_seconds=300, enable_live_service=False
    )

    coding = obs.get_session(coding_id)
    assert coding is not None
    assert coding.activity_phase == "coding"
    assert coding.latest_action == "编辑 AgentIcon.tsx"
    assert coding.current_task == "编辑 AgentIcon.tsx"
    assert coding.active_files == [
        "AgentIcon.tsx",
        "app.py",
        "App.tsx",
        "types.ts",
        "agentteamgraph.atg_list_agents",
    ]
    assert len(coding.mission_label) <= 48
    assert coding.mission_label.startswith("Live Team Board Work-Centric Upgrade")
    assert "C:/tmp/secret.md" not in coding.mission_label

    testing = obs.get_session(testing_id)
    assert testing is not None
    assert testing.activity_phase == "testing"
    assert testing.latest_action == "执行命令: Run full ATG checks"
    assert testing.current_task == "执行命令: Run full ATG checks"
    assert testing.active_files == ["test_session_observers.py"]

    research = obs.get_session(research_id)
    assert research is not None
    assert research.activity_phase == "researching"
    assert research.latest_action == "调用 agentteamgraph.atg_list_agents"
    assert research.active_files == ["agentteamgraph.atg_list_agents"]

    planning = obs.get_session(planning_id)
    assert planning is not None
    assert planning.activity_phase == "planning"
    assert planning.current_task == "对齐前后端契约"

    greeting = obs.get_session(greeting_id)
    assert greeting is not None
    assert greeting.activity_phase == "idle"
    assert "你好" not in greeting.current_task
    assert "当然可以" not in greeting.current_task
    assert "当然可以" not in greeting.latest_action
    assert greeting.mission_label == ""

    waiting = obs.get_session(waiting_id)
    assert waiting is not None
    assert waiting.activity_phase == "waiting"
    assert "你好" not in waiting.current_task

    errored = obs.get_session(error_id)
    assert errored is not None
    assert errored.activity_phase == "error"
    assert "退出码 2" in errored.latest_action

    rev_parent = obs.get_session(reviewer_parent_id)
    rev_child = obs.get_session(reviewer_child_id)
    assert rev_parent is not None
    assert rev_parent.latest_action == "委派子代理: Code Reviewer"
    assert rev_child is not None
    assert rev_child.activity_phase == "reviewing"
    assert rev_child.latest_action == "读取 app.py"
    assert rev_child.active_files == ["app.py"]


def test_codex_work_centric_apply_patch_mcp_testing_and_phases(tmp_path: Path) -> None:
    codex_dir = tmp_path / "codex_root" / "sessions"
    coding_id = "01b2c0c8-1111-2222-3333-444444444401"
    testing_id = "01b2c0c8-1111-2222-3333-444444444402"
    browsing_id = "01b2c0c8-1111-2222-3333-444444444403"

    _write_codex_rollout(
        codex_dir,
        coding_id,
        [
            {
                "timestamp": "2026-12-31T08:10:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": coding_id, "cwd": str(tmp_path / "demo_project")},
            },
            {
                "timestamp": "2026-12-31T08:10:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "mcp__agentteamgraph__atg_list_agents",
                    "arguments": "{}",
                },
            },
            {
                "timestamp": "2026-12-31T08:10:02Z",
                "ordinal": 2,
                "type": "custom_tool_call",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "apply_patch",
                    "input": "*** Begin Patch\n*** Update File: web/src/components/StacklandsBoard.tsx\n@@\n*** End Patch",
                },
            },
            {
                "timestamp": "2026-12-31T08:10:03Z",
                "ordinal": 3,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "apply_patch",
                    "input": "*** Begin Patch\n*** Update File: web/src/components/StacklandsBoard.tsx\n@@\n*** End Patch",
                },
            },
        ],
    )

    _write_codex_rollout(
        codex_dir,
        testing_id,
        [
            {
                "timestamp": "2026-12-31T08:11:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": testing_id, "cwd": str(tmp_path / "demo_project")},
            },
            {
                "timestamp": "2026-12-31T08:11:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "exec_command",
                    "arguments": json.dumps(
                        {"cmd": "cd /tmp/demo_project && uv run ruff check src tests"}
                    ),
                },
            },
        ],
    )

    _write_codex_rollout(
        codex_dir,
        browsing_id,
        [
            {
                "timestamp": "2026-12-31T08:12:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "id": browsing_id,
                    "cwd": str(tmp_path / "demo_project"),
                    "source": {
                        "subagent": {
                            "thread_spawn": {
                                "parent_thread_id": coding_id,
                                "agent_nickname": "Browser Auditor",
                                "agent_role": "browser",
                            }
                        }
                    },
                },
            }
        ],
    )

    obs = CodexSessionObserver(codex_dir, active_window_seconds=300)
    coding = obs.get_session(coding_id)
    assert coding is not None
    assert coding.activity_phase == "coding"
    assert coding.latest_action == "编辑 StacklandsBoard.tsx"
    assert coding.current_task == "编辑 StacklandsBoard.tsx"
    assert coding.active_files == ["StacklandsBoard.tsx", "agentteamgraph.atg_list_agents"]
    assert coding.mission_label == "demo_project"

    testing = obs.get_session(testing_id)
    assert testing is not None
    assert testing.activity_phase == "testing"
    assert testing.latest_action == "执行命令: uv run ruff check src tests"
    assert "/tmp/demo_project" not in testing.latest_action

    browsing = obs.get_session(browsing_id)
    assert browsing is not None
    assert browsing.activity_phase == "browsing"
    assert browsing.current_task == "Browser Auditor"
    assert browsing.mission_label == "demo_project"


def test_active_only_preserves_parent_child_hierarchies_for_antigravity_codex_and_api(
    tmp_path: Path,
) -> None:
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex_sessions"

    # Antigravity Case 1: Idle parent pulled in by active subagent.
    ag_idle_parent = "a1111111-1111-1111-1111-111111111111"
    ag_active_child = "a2222222-2222-2222-2222-222222222222"
    ag_idle_sibling = "a3333333-3333-3333-3333-333333333333"
    # Antigravity Case 2: Active root with one idle attached subagent.
    ag_active_root = "a4444444-4444-4444-4444-444444444444"
    ag_attached_idle_child = "a5555555-5555-5555-5555-555555555555"
    # Antigravity Case 3: Unrelated idle root (must be excluded).
    ag_unrelated_idle = "a6666666-6666-6666-6666-666666666666"

    p_log = _write_transcript(
        brain_dir,
        ag_idle_parent,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:00Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": json.dumps("Active Helper"),
                            "TypeName": json.dumps("coder"),
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {"Role": json.dumps("Old Helper"), "TypeName": json.dumps("coder")},
                    },
                ],
            },
            {
                "step_index": 1,
                "type": "GENERIC",
                "created_at": "2026-01-01T00:00:01Z",
                "content": f'Created the following subagent:\n{{"conversationId": "{ag_active_child}"}}',
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-01-01T00:00:02Z",
                "content": f'Created the following subagent:\n{{"conversationId": "{ag_idle_sibling}"}}',
            },
        ],
    )
    _set_file_age_seconds(p_log, 900)

    _write_transcript(
        brain_dir,
        ag_active_child,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:20:00Z",
                "tool_calls": [
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/base.py")}}
                ],
            }
        ],
    )
    sib_log = _write_transcript(
        brain_dir,
        ag_idle_sibling,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:03Z",
                "content": "Old completed task",
            }
        ],
    )
    _set_file_age_seconds(sib_log, 900)

    _write_transcript(
        brain_dir,
        ag_active_root,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:20:05Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": json.dumps("Attached Worker"),
                            "TypeName": json.dumps("coder"),
                        },
                    }
                ],
            },
            {
                "step_index": 1,
                "type": "GENERIC",
                "created_at": "2026-12-31T08:20:06Z",
                "content": f'Created the following subagent:\n{{"conversationId": "{ag_attached_idle_child}"}}',
            },
        ],
    )
    attached_log = _write_transcript(
        brain_dir,
        ag_attached_idle_child,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:05Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": json.dumps("/repo/utils.py")}}
                ],
            }
        ],
    )
    _set_file_age_seconds(attached_log, 900)

    unrelated_log = _write_transcript(
        brain_dir,
        ag_unrelated_idle,
        [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:00Z",
                "content": "Archived conversation",
            }
        ],
    )
    _set_file_age_seconds(unrelated_log, 900)

    # Codex 3-tier hierarchy: idle grandparent -> idle mid-parent -> active grandchild + unrelated idle root.
    cx_grandparent = "01c2c0c8-1111-1111-1111-111111111111"
    cx_mid_parent = "01c2c0c8-2222-2222-2222-222222222222"
    cx_active_grandchild = "01c2c0c8-3333-3333-3333-333333333333"
    cx_unrelated_idle = "01c2c0c8-4444-4444-4444-444444444444"

    gp_log = _write_codex_rollout(
        codex_dir,
        cx_grandparent,
        [
            {
                "timestamp": "2026-01-01T00:00:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": cx_grandparent, "cwd": str(tmp_path / "team_repo")},
            }
        ],
    )
    _set_file_age_seconds(gp_log, 900)

    mid_log = _write_codex_rollout(
        codex_dir,
        cx_mid_parent,
        [
            {
                "timestamp": "2026-01-01T00:00:01Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "id": cx_mid_parent,
                    "cwd": str(tmp_path / "team_repo"),
                    "source": {
                        "subagent": {
                            "thread_spawn": {
                                "parent_thread_id": cx_grandparent,
                                "agent_nickname": "Mid Lead",
                                "agent_role": "planner",
                            }
                        }
                    },
                },
            }
        ],
    )
    _set_file_age_seconds(mid_log, 900)

    _write_codex_rollout(
        codex_dir,
        cx_active_grandchild,
        [
            {
                "timestamp": "2026-12-31T08:25:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {
                    "id": cx_active_grandchild,
                    "cwd": str(tmp_path / "team_repo"),
                    "source": {
                        "subagent": {
                            "thread_spawn": {
                                "parent_thread_id": cx_mid_parent,
                                "agent_nickname": "Leaf Coder",
                                "agent_role": "coder",
                            }
                        }
                    },
                },
            },
            {
                "timestamp": "2026-12-31T08:25:02Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "edit_file",
                    "arguments": json.dumps({"path": "src/service.py"}),
                },
            },
        ],
    )

    cx_idle_log = _write_codex_rollout(
        codex_dir,
        cx_unrelated_idle,
        [
            {
                "timestamp": "2026-01-01T00:00:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": cx_unrelated_idle, "cwd": str(tmp_path / "old_repo")},
            }
        ],
    )
    _set_file_age_seconds(cx_idle_log, 900)

    settings = RuntimeSettings(
        atg_mode="demo",
        atg_data_dir=str(tmp_path / ".local"),
        atg_antigravity_brain_dir=str(brain_dir),
        atg_codex_sessions_dir=str(codex_dir),
        atg_observer_active_window_seconds=120,
    )
    app = create_app(demo=True, root_dir=tmp_path, settings=settings)

    with TestClient(app) as client:
        resp = client.get("/api/sessions?active_only=true")
        assert resp.status_code == 200
        snap = resp.json()

        flat_ids = {item["session_id"] for item in snap["flat_sessions"]}
        assert ag_unrelated_idle not in flat_ids
        assert cx_unrelated_idle not in flat_ids
        assert ag_idle_sibling not in flat_ids

        # Idle parents pulled in for active descendants, and active root retains attached subagent.
        assert {
            ag_idle_parent,
            ag_active_child,
            ag_active_root,
            ag_attached_idle_child,
            cx_grandparent,
            cx_mid_parent,
            cx_active_grandchild,
        } == flat_ids

        roots_by_id = {root["session_id"]: root for root in snap["sessions"]}
        assert set(roots_by_id.keys()) == {ag_idle_parent, ag_active_root, cx_grandparent}
        assert [c["session_id"] for c in roots_by_id[ag_idle_parent]["children"]] == [
            ag_active_child
        ]
        assert [c["session_id"] for c in roots_by_id[ag_active_root]["children"]] == [
            ag_attached_idle_child
        ]
        # Full 3-tier Codex tree intact: grandparent -> mid_parent -> active_grandchild.
        assert [c["session_id"] for c in roots_by_id[cx_grandparent]["children"]] == [cx_mid_parent]
        assert [
            gc["session_id"] for gc in roots_by_id[cx_grandparent]["children"][0]["children"]
        ] == [cx_active_grandchild]

        # Verify new work-centric fields are exposed cleanly through the REST API.
        grandchild_payload = roots_by_id[cx_grandparent]["children"][0]["children"][0]
        assert grandchild_payload["activity_phase"] == "coding"
        assert grandchild_payload["current_task"] == "编辑 service.py"
        assert grandchild_payload["active_files"] == ["service.py"]
        assert grandchild_payload["mission_label"] == "team_repo"


def test_observer_registry_active_only_enforces_hierarchy_and_zero_active_state() -> None:
    from agentteamgraph.observers.base import (
        BaseSessionObserver,
        ObservedSessionDetail,
        ObservedSessionStatus,
        ObservedSessionSummary,
        ObserverSourceStatus,
    )

    class _StubObserver(BaseSessionObserver):
        source_id = "stub"
        label = "Stub"

        def __init__(self, sessions: list[ObservedSessionSummary]) -> None:
            self._sessions = sessions

        def source_status(self) -> ObserverSourceStatus:
            active_cnt = sum(1 for s in self._sessions if s.status == ObservedSessionStatus.ACTIVE)
            return ObserverSourceStatus(
                source_id=self.source_id,
                label=self.label,
                available=True,
                session_count=len(self._sessions),
                active_count=active_cnt,
            )

        def list_sessions(
            self, *, limit: int = 30, active_only: bool = False
        ) -> list[ObservedSessionSummary]:
            # Intentionally return unfiltered list to verify ObserverRegistry itself enforces active_only.
            return list(self._sessions)

        def get_session(
            self, session_id: str, *, events_limit: int = 80
        ) -> ObservedSessionDetail | None:
            return None

    mixed = [
        ObservedSessionSummary(
            session_id="root-idle-parent",
            source="stub",
            title="Parent",
            status=ObservedSessionStatus.IDLE,
            seconds_since_activity=500.0,
        ),
        ObservedSessionSummary(
            session_id="child-active",
            source="stub",
            title="Active Child",
            status=ObservedSessionStatus.ACTIVE,
            activity_phase="testing",
            current_task="运行单元测试",
            is_subagent=True,
            parent_session_id="root-idle-parent",
            seconds_since_activity=2.0,
        ),
        ObservedSessionSummary(
            session_id="root-unrelated-idle",
            source="stub",
            title="Old Session",
            status=ObservedSessionStatus.IDLE,
            seconds_since_activity=900.0,
        ),
    ]
    snap = ObserverRegistry([_StubObserver(mixed)]).snapshot(active_only=True)
    assert snap["total_sessions"] == 2
    assert snap["root_count"] == 1
    assert snap["active_count"] == 1
    assert snap["sessions"][0]["session_id"] == "root-idle-parent"
    assert snap["sessions"][0]["children"][0]["session_id"] == "child-active"

    all_idle = [
        ObservedSessionSummary(
            session_id="only-idle-root",
            source="stub",
            title="Idle",
            status=ObservedSessionStatus.IDLE,
            seconds_since_activity=600.0,
        )
    ]
    empty_snap = ObserverRegistry([_StubObserver(all_idle)]).snapshot(active_only=True)
    assert empty_snap["total_sessions"] == 0
    assert empty_snap["root_count"] == 0
    assert empty_snap["active_count"] == 0
    assert empty_snap["sessions"] == []
    assert empty_snap["sources"][0]["session_count"] == 1
    assert empty_snap["sources"][0]["active_count"] == 0


def test_antigravity_swarm_worker_system_message_links_parent_and_role(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    coordinator_id = "f1111111-1111-1111-1111-111111111111"
    worker_id = "f2222222-2222-2222-2222-222222222222"

    coord_log = _write_transcript(
        brain_dir,
        coordinator_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-01-01T00:00:00Z",
                "content": "<USER_REQUEST>\nUpgrade live team monitor\n</USER_REQUEST>",
            }
        ],
    )
    (brain_dir / coordinator_id / "task.md").write_text("# Live Team Board\n", encoding="utf-8")
    _set_file_age_seconds(coord_log, 900)

    _write_transcript(
        brain_dir,
        worker_id,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-31T08:30:00Z",
                "content": (
                    "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
                    "<SYSTEM_MESSAGE>\n"
                    f"[Message] sender={coordinator_id} content=You have just started. "
                    "Your assignment (recorded on the board as #2 for @activity-backend):\n"
                    "Own observer backend.\n</SYSTEM_MESSAGE>"
                ),
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:30:05Z",
                "tool_calls": [
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/observers/base.py")}}
                ],
            },
        ],
    )

    obs = AntigravityTranscriptObserver(
        brain_dir, active_window_seconds=120, enable_live_service=False
    )
    snap = ObserverRegistry([obs]).snapshot(active_only=True)
    assert snap["root_count"] == 1
    assert snap["total_sessions"] == 2
    root = snap["sessions"][0]
    assert root["session_id"] == coordinator_id
    assert root["mission_label"] == "Live Team Board"
    assert len(root["children"]) == 1
    child = root["children"][0]
    assert child["session_id"] == worker_id
    assert child["role"] == "activity-backend"
    assert child["agent_type"] == "swarm_worker"
    assert child["activity_phase"] == "coding"
    assert child["current_task"] == "编辑 base.py"
    assert child["active_files"] == ["base.py"]
    assert child["mission_label"] == "Live Team Board"


def test_antigravity_swarm_plan_json_hydration_and_system_message_stripping(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    parent_id = "d1111111-1111-1111-1111-111111111111"
    waiting_worker_id = "d2222222-2222-2222-2222-222222222222"
    coding_worker_id = "d3333333-3333-3333-3333-333333333333"
    unlisted_worker_id = "d4444444-4444-4444-4444-444444444444"
    bad_plan_parent_id = "d5555555-5555-5555-5555-555555555555"

    _write_transcript(
        brain_dir,
        parent_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-31T08:00:00Z",
                "content": "<USER_REQUEST>\n你好\n</USER_REQUEST>",
            }
        ],
    )
    plan_file = brain_dir / parent_id / ".system_generated" / "swarm" / "plan.json"
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    plan_file.write_text(
        json.dumps(
            {
                "goal": {"title": "Live Agent Work Board"},
                "tasks": {
                    "ux-designer": "Design work-centric cards and contrast tokens",
                    "activity-backend": "Add activity phase and active files API",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Worker 1: parked on swarm_wait with no update_focus -> falls back to plan.json task instead of `等待协同结果`.
    _write_transcript(
        brain_dir,
        waiting_worker_id,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-31T08:30:00Z",
                "content": (
                    "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
                    "<SYSTEM_MESSAGE>\n"
                    f"[Message] timestamp=2026-12-31T08:30:00Z sender={parent_id} priority=HIGH "
                    "content=You have just started. Your assignment (recorded on the board as #1 for @ux-designer):\n\n"
                    "Produce design spec with token=hidden_secret_999.\n"
                    "</SYSTEM_MESSAGE>"
                ),
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:30:10Z",
                "tool_calls": [{"name": "swarm_wait", "args": {"since": "1"}}],
            },
        ],
    )

    # Worker 2: actively editing -> live action beats plan.json for current_task, plan.json still hydrates mission_label.
    _write_transcript(
        brain_dir,
        coding_worker_id,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-31T08:30:01Z",
                "content": (
                    "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
                    "<SYSTEM_MESSAGE>\n"
                    f"[Message] sender={parent_id} content=You have just started. "
                    "Your assignment (recorded on the board as #2 for @activity-backend):\n\n"
                    "Own observer backend.\n</SYSTEM_MESSAGE>"
                ),
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:30:12Z",
                "tool_calls": [
                    {"name": "edit_file", "args": {"Path": json.dumps("/repo/observers/codex.py")}}
                ],
            },
        ],
    )

    # Worker 3: NOT in plan.json and no role mention -> redacted brief excerpt without `<SYSTEM_MESSAGE>` wrapper.
    _write_transcript(
        brain_dir,
        unlisted_worker_id,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-31T08:30:02Z",
                "content": (
                    "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
                    "<SYSTEM_MESSAGE>\n"
                    f"[Message] sender={parent_id} content=You have just started.\n\n"
                    "Monitor stalled workers using api_key=secret_monitor_key_123.\n"
                    "</SYSTEM_MESSAGE>"
                ),
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-31T08:30:15Z",
                "tool_calls": [{"name": "swarm_wait", "args": {"since": "2"}}],
            },
        ],
    )

    # Corrupted plan.json must be silently ignored.
    _write_transcript(
        brain_dir,
        bad_plan_parent_id,
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-31T08:30:00Z",
                "content": "<USER_REQUEST>\n检查容错行为\n</USER_REQUEST>",
            }
        ],
    )
    bad_plan_file = brain_dir / bad_plan_parent_id / ".system_generated" / "swarm" / "plan.json"
    bad_plan_file.parent.mkdir(parents=True, exist_ok=True)
    bad_plan_file.write_text("{not valid json", encoding="utf-8")

    obs = AntigravityTranscriptObserver(
        brain_dir, active_window_seconds=300, enable_live_service=False
    )

    w1 = obs.get_session(waiting_worker_id)
    assert w1 is not None
    assert w1.activity_phase == "waiting"
    assert w1.current_task == "Design work-centric cards and contrast tokens"
    assert w1.mission_label == "Design work-centric cards and contrast tokens"
    assert "<SYSTEM_MESSAGE>" not in w1.model_dump_json()
    assert "hidden_secret_999" not in w1.model_dump_json()

    w2 = obs.get_session(coding_worker_id)
    assert w2 is not None
    assert w2.activity_phase == "coding"
    assert w2.current_task == "编辑 codex.py"
    assert w2.mission_label == "Add activity phase and active files API"

    w3 = obs.get_session(unlisted_worker_id)
    assert w3 is not None
    assert w3.current_task.startswith("Monitor stalled workers")
    assert "<SYSTEM_MESSAGE>" not in w3.title
    assert "<SYSTEM_MESSAGE>" not in w3.current_task
    assert "secret_monitor_key_123" not in w3.model_dump_json()

    bad = obs.get_session(bad_plan_parent_id)
    assert bad is not None
    assert bad.title == "检查容错行为"


def test_codex_js_wrapper_exec_and_js_repl_cleaning(tmp_path: Path) -> None:
    codex_dir = tmp_path / "codex_root" / "sessions"
    store_id = "01e2c0c8-1111-2222-3333-444444444401"
    inner_cmd_id = "01e2c0c8-1111-2222-3333-444444444402"
    noisy_ps_id = "01e2c0c8-1111-2222-3333-444444444403"
    web_load_id = "01e2c0c8-1111-2222-3333-444444444404"
    js_repl_id = "01e2c0c8-1111-2222-3333-444444444405"

    # 1. `store(...)` JS code with commentary -> clean `执行工具脚本` action, commentary as current_task.
    _write_codex_rollout(
        codex_dir,
        store_id,
        [
            {
                "timestamp": "2026-12-31T08:40:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": store_id, "cwd": str(tmp_path / "demo_repo")},
            },
            {
                "timestamp": "2026-12-31T08:40:01Z",
                "ordinal": 1,
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "AgentMessage",
                        "phase": "commentary",
                        "content": [{"type": "Text", "text": "正在用脚本验证 3D 拓扑布局参数。"}],
                    },
                },
            },
            {
                "timestamp": "2026-12-31T08:40:02Z",
                "ordinal": 2,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "input": 'store("w", `const W=[[18,.32,.68]]; return W.length;`)',
                },
            },
        ],
    )

    # 2. `text((await tools.exec_command({cmd:`uv run pytest -q tests/test_api.py`})).output)` -> extracts clean inner cmd.
    _write_codex_rollout(
        codex_dir,
        inner_cmd_id,
        [
            {
                "timestamp": "2026-12-31T08:41:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": inner_cmd_id, "cwd": str(tmp_path / "demo_repo")},
            },
            {
                "timestamp": "2026-12-31T08:41:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "input": "text((await tools.exec_command({cmd:`uv run pytest -q tests/test_api.py`})).output)",
                },
            },
        ],
    )

    # 3. Noisy PowerShell wrapper inside `tools.exec_command` -> clean intent label, zero `$HOME` or JS syntax.
    _write_codex_rollout(
        codex_dir,
        noisy_ps_id,
        [
            {
                "timestamp": "2026-12-31T08:42:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": noisy_ps_id, "cwd": str(tmp_path / "demo_repo")},
            },
            {
                "timestamp": "2026-12-31T08:42:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "input": 'text(await tools.exec_command({cmd:`$project = "$HOME\\\\repo"; Get-ChildItem -LiteralPath D:\\\\tmp`}))',
                },
            },
        ],
    )

    # 4. `await Promise.all([eval(load('web'))(...)])` -> `检索在线文档` + `researching`.
    _write_codex_rollout(
        codex_dir,
        web_load_id,
        [
            {
                "timestamp": "2026-12-31T08:43:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": web_load_id, "cwd": str(tmp_path / "demo_repo")},
            },
            {
                "timestamp": "2026-12-31T08:43:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "input": "await Promise.all([eval(load('web'))({open:['https://example.com/docs']})])",
                },
            },
        ],
    )

    # 5. `js_repl` with `let` / `const` -> clean `执行工具脚本`.
    _write_codex_rollout(
        codex_dir,
        js_repl_id,
        [
            {
                "timestamp": "2026-12-31T08:44:00Z",
                "ordinal": 0,
                "type": "session_meta",
                "payload": {"id": js_repl_id, "cwd": str(tmp_path / "demo_repo")},
            },
            {
                "timestamp": "2026-12-31T08:44:01Z",
                "ordinal": 1,
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "js_repl",
                    "input": "let total = 0; const res = await tools.custom(); console.log(res);",
                },
            },
        ],
    )

    obs = CodexSessionObserver(codex_dir, active_window_seconds=300)

    s_store = obs.get_session(store_id)
    assert s_store is not None
    assert s_store.latest_action == "执行工具脚本"
    assert s_store.current_task == "正在用脚本验证 3D 拓扑布局参数。"
    assert "store(" not in s_store.latest_action
    assert "const W" not in s_store.current_task

    s_inner = obs.get_session(inner_cmd_id)
    assert s_inner is not None
    assert s_inner.activity_phase == "testing"
    assert s_inner.latest_action == "执行命令: uv run pytest -q tests/test_api.py"
    assert s_inner.current_task == "执行命令: uv run pytest -q tests/test_api.py"
    assert s_inner.active_files == ["test_api.py"]
    assert "text((await" not in s_inner.latest_action

    s_noisy = obs.get_session(noisy_ps_id)
    assert s_noisy is not None
    assert s_noisy.activity_phase == "researching"
    assert s_noisy.latest_action == "检索代码与目录"
    assert "$HOME" not in s_noisy.latest_action
    assert "text(await" not in s_noisy.latest_action

    s_web = obs.get_session(web_load_id)
    assert s_web is not None
    assert s_web.activity_phase == "researching"
    assert s_web.latest_action == "检索在线文档"
    assert "eval(load" not in s_web.latest_action

    s_repl = obs.get_session(js_repl_id)
    assert s_repl is not None
    assert s_repl.latest_action == "执行工具脚本"
    assert s_repl.current_task == "执行工具脚本"
    assert "let total" not in s_repl.latest_action
