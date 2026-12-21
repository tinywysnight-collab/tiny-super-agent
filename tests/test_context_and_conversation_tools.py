"""Tests for Tasks 4.1–4.6: tool_search, context_info, read_todos, search_history, compact_conversation, send_update + FIFO prefix merging, sleep, and rename_thread."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from legacy_delegation import historical_task

from agentos.api import create_app
from agentos.context_tools import build_context_info_tool, build_tool_search_tool
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store, salted_password


def _add_user(store: Store, uid_val: str, username: str, password: str = "testing-secret") -> None:
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO users (id, ws, username, password, locale) VALUES (%s, 'workspace', %s, %s, 'en')",
            (uid_val, username, salted_password(password)),
        )


def _login_client(store: Store, username: str, password: str = "testing-secret") -> TestClient:
    client = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
    resp = client.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return client


async def test_tool_search_context_info_read_todos_and_search_history_isolation(
    pg_dsn: str,
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    # Create a specialist and bind it to main Agent
    spec = admin_c.post(
        "/api/agents",
        json={
            "name": "Audit Specialist",
            "instructions": "Inspect isolated context.",
            "system_tools": ["context_info", "tool_search"],
            "tools": [],
        },
    ).json()
    lead = admin_c.post(
        "/api/agents",
        json={
            "name": "Lead Context Agent",
            "instructions": "Manage todos, history, and context.",
            "system_tools": [
                "tool_search",
                "context_info",
                "write_todos",
                "read_todos",
                "search_history",
                "task",
            ],
            "tools": [],
        },
    ).json()

    # Put hidden-81 in ANOTHER thread so search_history must never leak it!
    other_task = admin_c.post(
        "/api/tasks",
        json={
            "text": "Other thread secret hidden-81",
            "request_id": "req-other-hist",
            "agent_id": lead["id"],
        },
    ).json()
    assert other_task["id"]

    t1 = admin_c.post(
        "/api/tasks",
        json={
            "text": "Record decision violet-92 and inspect context",
            "request_id": "req-ctx-hist-1",
            "agent_id": lead["id"],
        },
    ).json()
    historical_task(store, t1, lead, [spec])

    observed_tool_results: dict[str, Any] = {}
    turn_idx = 0

    def ctx_model(request: httpx.Request) -> httpx.Response:
        nonlocal turn_idx
        body = json.loads(request.content)
        if any("Other thread secret" in json.dumps(m) for m in body["messages"]):
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-other",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Ack other"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
                },
            )
        turn_idx += 1
        for m in body["messages"]:
            if m.get("role") == "tool":
                try:
                    raw_tool_str = str(m["content"]).split("\n\n[Remaining budget:")[0].strip()
                    parsed, _ = json.JSONDecoder().raw_decode(raw_tool_str)
                    if isinstance(parsed, dict):
                        if "budget" in parsed and "virtual_roots" in parsed:
                            observed_tool_results["context_info"] = parsed
                        elif "items" in parsed and "total" in parsed:
                            observed_tool_results["tool_search"] = parsed
                        elif "todos" in parsed:
                            observed_tool_results["read_todos"] = parsed
                        elif "matches" in parsed and "query" in parsed:
                            observed_tool_results[f"hist:{parsed['query']}"] = parsed
                except ValueError:
                    pass

        if turn_idx == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ctx-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-ts-1",
                                        "type": "function",
                                        "function": {
                                            "name": "tool_search",
                                            "arguments": json.dumps({"query": ""}),
                                        },
                                    },
                                    {
                                        "id": "c-ci-1",
                                        "type": "function",
                                        "function": {
                                            "name": "context_info",
                                            "arguments": "{}",
                                        },
                                    },
                                    {
                                        "id": "c-wt-1",
                                        "type": "function",
                                        "function": {
                                            "name": "write_todos",
                                            "arguments": json.dumps(
                                                {
                                                    "todos": [
                                                        {"content": "collect", "status": "completed"},
                                                        {"content": "review", "status": "pending"},
                                                    ]
                                                }
                                            ),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
                },
            )
        if turn_idx == 2:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ctx-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-rt-1",
                                        "type": "function",
                                        "function": {
                                            "name": "read_todos",
                                            "arguments": "{}",
                                        },
                                    },
                                    {
                                        "id": "c-sh-ok",
                                        "type": "function",
                                        "function": {
                                            "name": "search_history",
                                            "arguments": json.dumps({"query": "violet-92"}),
                                        },
                                    },
                                    {
                                        "id": "c-sh-neg",
                                        "type": "function",
                                        "function": {
                                            "name": "search_history",
                                            "arguments": json.dumps({"query": "hidden-81"}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-ctx-3",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Context verified."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 60, "completion_tokens": 8, "total_tokens": 68},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ctx_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()
        assert await worker.once()

    t1_detail = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert "context_info" in observed_tool_results, (t1_detail["status"], t1_detail["messages"], t1_detail["calls"])
    assert observed_tool_results["context_info"]["budget"]["is_estimate"] is True
    delegate_names = {d["name"] for d in observed_tool_results["context_info"]["delegates"]}
    assert "Audit Specialist" in delegate_names
    assert observed_tool_results["tool_search"]["total"] >= 7  # 6 system + delegates
    assert [t["status"] for t in observed_tool_results["read_todos"]["todos"]] == [
        "completed",
        "pending",
    ]
    assert len(observed_tool_results["hist:violet-92"]["matches"]) == 1
    assert observed_tool_results["hist:hidden-81"]["matches"] == []
    assert admin_c.get(f"/api/threads/{t1['thread_id']}").json()["status"] == "completed"
    assert build_context_info_tool is not None and build_tool_search_tool is not None


async def test_compact_conversation_premature_eligible_and_hard_limit_bubble_up(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    # context_window=20000 so 50% of auto-trigger (0.5 * 0.85 * 20000 = 8500 tokens) is deterministic and above base prompt!
    small_conn = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Compact Window Model",
            "base_url": "https://compact.model.local/v1",
            "model": "compact-m",
            "api_key": "sk-cmp123",
            "context_window": 20000,
            "default": True,
        },
    ).json()

    cmp_agent = admin_c.post(
        "/api/agents",
        json={
            "name": "Compaction Agent",
            "instructions": "Test compaction.",
            "system_tools": ["compact_conversation", "write_file", "read_file", "write_todos", "read_todos"],
            "tools": [],
            "model_connection": small_conn["id"],
            "harness_limits": {"max_model_calls": 6},
        },
    ).json()

    # 1. Premature + Eligible compaction in one run
    t_ok = admin_c.post(
        "/api/tasks",
        json={
            "text": "Save note, try premature compact, then compact after large turn and read note",
            "request_id": "req-cmp-1",
            "agent_id": cmp_agent["id"],
        },
    ).json()

    call_count = 0
    compact_tool_outputs: list[str] = []

    def compact_model(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content)
        is_summary_call = "tools" not in body
        for m in body["messages"]:
            if m.get("role") == "tool" and "compact" in str(m.get("content", "")).lower():
                compact_tool_outputs.append(str(m["content"]))

        if is_summary_call:
            return httpx.Response(
                200,
                json={
                    "id": f"cmpl-sum-{call_count}",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "Summary: saved /note.txt with KEEP-42 and todo plan.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330},
                },
            )
        if call_count == 1:
            # Low token usage (100 tokens < 50% trigger) -> write /note.txt and call compact_conversation prematurely!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-c1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-wf-note",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": "/note.txt",
                                                    "content": "KEEP-42\n" + ("alpha beta gamma delta\n" * 450),
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-cmp-early",
                                        "type": "function",
                                        "function": {
                                            "name": "compact_conversation",
                                            "arguments": "{}",
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100},
                },
            )
        if call_count == 2:
            # Now report 1100 tokens (>= 50% of 0.85 * 2000 = 850!) and add messages so cutoff > 0, then call read_file
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-c2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-rf-fill",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": "/note.txt"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 9500, "completion_tokens": 60, "total_tokens": 9560},
                },
            )
        if call_count == 3:
            # Eligible manual compact_conversation!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-c3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-cmp-ok",
                                        "type": "function",
                                        "function": {
                                            "name": "compact_conversation",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 9800, "completion_tokens": 40, "total_tokens": 9840},
                },
            )
        # call_count == 4 was the summary call; call_count == 5 verifies /note.txt is still intact!
        if call_count == 5:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-c5",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-rf-after",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": "/note.txt", "limit": 2}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 400, "completion_tokens": 20, "total_tokens": 420},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-c6",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Note still has KEEP-42!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 420, "completion_tokens": 10, "total_tokens": 430},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(compact_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()

    detail_ok = admin_c.get(f"/api/threads/{t_ok['thread_id']}").json()
    assert detail_ok["status"] == "completed", (detail_ok["status"], detail_ok["messages"], detail_ok["calls"])
    assert any("nothing to compact" in out.lower() for out in compact_tool_outputs)
    assert any("conversation compacted" in out.lower() for out in compact_tool_outputs)

    # 2. Hard limit (`max_model_calls: 2`) when compact_conversation tries to spend call #3 -> fails with `run_turn_limit`!
    tight_agent = admin_c.post(
        "/api/agents",
        json={
            "name": "Tight Limit Compact Agent",
            "instructions": "Test hard limit.",
            "system_tools": ["compact_conversation", "write_file", "read_file"],
            "tools": [],
            "model_connection": small_conn["id"],
            "harness_limits": {"max_model_calls": 2},
        },
    ).json()
    t_lim = admin_c.post(
        "/api/tasks",
        json={"text": "Hit turn limit during compact", "request_id": "req-cmp-lim", "agent_id": tight_agent["id"]},
    ).json()
    lim_turn = 0

    def limit_model(request: httpx.Request) -> httpx.Response:
        nonlocal lim_turn
        lim_turn += 1
        if lim_turn == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-l1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-wf-l1",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": "/a.txt",
                                                    "content": "alpha beta gamma delta\n" * 600,
                                                }
                                            ),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 9200, "completion_tokens": 30, "total_tokens": 9230},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-l2",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c-cmp-lim",
                                    "type": "function",
                                    "function": {"name": "compact_conversation", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 9600, "completion_tokens": 20, "total_tokens": 9620},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(limit_model)) as http_l:
        w_l = Worker(store, ChatModel(http_l), Adapter(http_l).call)
        assert await w_l.once()

    lim_detail = admin_c.get(f"/api/threads/{t_lim['thread_id']}").json()
    assert lim_detail["status"] == "failed"
    assert lim_detail["messages"][-1]["text"] == "run_turn_limit"


async def test_send_update_fifo_prefix_merging_sleep_wake_and_rename_thread_concurrent_proposals(
    pg_dsn: str,
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alex", "alex")
    _add_user(store, "u-bea", "bea")

    alex_c = _login_client(store, "alex")
    bea_c = _login_client(store, "bea")
    admin_c = _login_client(store, "owner")

    spec = admin_c.post(
        "/api/agents",
        json={
            "name": "Question Specialist",
            "instructions": "Ask specialist question and sleep.",
            "system_tools": ["ask_user", "sleep"],
            "tools": [],
        },
    ).json()
    collab = admin_c.post(
        "/api/agents",
        json={
            "name": "Collab Lead",
            "instructions": "Send updates, sleep, and rename thread.",
            "system_tools": ["send_update", "sleep", "rename_thread", "ask_user", "task"],
            "tools": [],
        },
    ).json()

    # 1. Start Alex's thread, invite Bea, post send_update + sleep(5); while sleeping, Alex sends same-author supplement (waking sleep early!),
    #    then Bea sends cross-author barrier message + Alex sends trailing note behind Bea!
    t = alex_c.post(
        "/api/tasks",
        json={
            "text": "Compare sources",
            "request_id": "req-collab-1",
            "agent_id": collab["id"],
        },
    ).json()
    historical_task(store, t, collab, [spec])
    tid = t["thread_id"]
    assert alex_c.post(f"/api/threads/{tid}/members", json={"username": "bea"}).status_code == 200

    sleep_entered = asyncio.Event()
    turn_authors_seen: list[str] = []
    main_step = 0

    def collab_model(request: httpx.Request) -> httpx.Response:
        nonlocal main_step
        body = json.loads(request.content)
        msgs_dump = json.dumps(body["messages"])
        main_step += 1

        if main_step == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-col-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-su-1",
                                        "type": "function",
                                        "function": {
                                            "name": "send_update",
                                            "arguments": json.dumps(
                                                {"text": "Found two sources. Prefer a table?"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-slp-1",
                                        "type": "function",
                                        "function": {
                                            "name": "sleep",
                                            "arguments": json.dumps({"seconds": 5}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
                },
            )
        if main_step == 2:
            # Verify Alex's same-author supplement ("Use a table") WAS absorbed in-flight!
            assert "Use a table" in msgs_dump
            # Now emit TWO concurrent rename_thread proposals + ONE ask_user question in the same batch!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-col-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-ren-1",
                                        "type": "function",
                                        "function": {
                                            "name": "rename_thread",
                                            "arguments": json.dumps({"title": "Source comparison"}),
                                        },
                                    },
                                    {
                                        "id": "c-ren-2",
                                        "type": "function",
                                        "function": {
                                            "name": "rename_thread",
                                            "arguments": json.dumps({"title": "Alternate title"}),
                                        },
                                    },
                                    {
                                        "id": "c-ask-auth",
                                        "type": "function",
                                        "function": {
                                            "name": "ask_user",
                                            "arguments": json.dumps(
                                                {"text": "Which source is authoritative?"}
                                            ),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75},
                },
            )
        if main_step == 3:
            # Resuming after Alex answers "The first source":
            # MUST NOT contain Bea's cross-author barrier message or Alex's trailing note behind Bea!
            assert "Bea private follow-up" not in msgs_dump
            assert "Alex trailing note behind Bea" not in msgs_dump
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-col-3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Table ready using first source."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 70, "completion_tokens": 12, "total_tokens": 82},
                },
            )
        if main_step == 4:
            # Bea's queued run now executes under Bea's own author! And if Bea asks to rename, rename_thread is denied without interrupting!
            assert "Bea private follow-up" in msgs_dump
            assert "Alex trailing note behind Bea" not in msgs_dump
            turn_authors_seen.append("bea_turn")
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-col-4",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-bea-ren",
                                        "type": "function",
                                        "function": {
                                            "name": "rename_thread",
                                            "arguments": json.dumps({"title": "Bea hijack"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 12, "total_tokens": 92},
                },
            )
        if main_step == 5:
            assert "rename_not_authorized" in msgs_dump
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-col-5",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Bea cannot rename."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 8, "total_tokens": 98},
                },
            )
        # Step 6: Alex's trailing note executes last in exact FIFO order!
        assert "Alex trailing note behind Bea" in msgs_dump
        turn_authors_seen.append("alex_trailing_turn")
        return httpx.Response(
            200,
            json={
                "id": "cmpl-col-6",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Trailing note handled."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 8, "total_tokens": 108},
            },
        )

    orig_check = getattr(Store, "check_sleep_wake_state", None)

    def _spy_wake(self_store: Store, run_row: dict[str, Any]) -> tuple[bool, bool]:
        sleep_entered.set()
        assert orig_check is not None
        return orig_check(self_store, run_row)

    # Patch after import once implemented
    async with httpx.AsyncClient(transport=httpx.MockTransport(collab_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)

        async def _post_during_sleep() -> None:
            await asyncio.sleep(0.25)
            # Alex posts same-author supplement while sleep(5) is active -> wakes sleep early!
            r_sup = alex_c.post(
                f"/api/threads/{tid}/messages",
                json={"text": "Use a table", "request_id": "req-sup-alex-1"},
            )
            assert r_sup.status_code == 200

        t_start = asyncio.get_running_loop().time()
        await asyncio.gather(worker.once(), _post_during_sleep())
        elapsed = asyncio.get_running_loop().time() - t_start
        # Woke early well under 5 seconds!
        assert elapsed < 3.5

        w_detail = alex_c.get(f"/api/threads/{tid}").json()
        assert w_detail["status"] == "waiting"
        # Progress message is present with kind='progress'
        prog_msgs = [m for m in w_detail["messages"] if m.get("kind") == "progress"]
        assert len(prog_msgs) == 1
        assert prog_msgs[0]["text"] == "Found two sources. Prefer a table?"

        pqs = w_detail["pending_questions"]
        ren_qs = [q for q in pqs if q.get("kind") == "rename_thread"]
        ask_qs = [q for q in pqs if q.get("kind") != "rename_thread"]
        assert len(ren_qs) == 2 and len(ask_qs) == 1

        q_ren1 = next(q for q in ren_qs if q["proposed_title"] == "Source comparison")
        q_ren2 = next(q for q in ren_qs if q["proposed_title"] == "Alternate title")
        q_ask = ask_qs[0]

        # Non-owner Bea gets 403 and free-text /messages against rename question_id gets 409!
        assert (
            bea_c.post(
                f"/api/threads/{tid}/rename-confirmation",
                json={
                    "question_id": q_ren1["question_id"],
                    "decision": "confirm",
                    "request_id": "req-bea-ren-try",
                },
            ).status_code
            == 403
        )
        assert (
            alex_c.post(
                f"/api/threads/{tid}/messages",
                json={
                    "text": "Source comparison",
                    "question_id": q_ren1["question_id"],
                    "request_id": "req-free-ren-try",
                },
            ).status_code
            == 409
        )

        # Alex confirms first rename proposal -> idempotent retry 200, new request_id replay 409, AND sibling q_ren2 superseded (409)!
        c1 = alex_c.post(
            f"/api/threads/{tid}/rename-confirmation",
            json={
                "question_id": q_ren1["question_id"],
                "decision": "confirm",
                "request_id": "req-alex-ren-ok",
            },
        )
        assert c1.status_code == 200
        assert c1.json()["title"] == "Source comparison"
        c1_retry = alex_c.post(
            f"/api/threads/{tid}/rename-confirmation",
            json={
                "question_id": q_ren1["question_id"],
                "decision": "confirm",
                "request_id": "req-alex-ren-ok",
            },
        )
        assert c1_retry.status_code == 200
        assert (
            alex_c.post(
                f"/api/threads/{tid}/rename-confirmation",
                json={
                    "question_id": q_ren1["question_id"],
                    "decision": "confirm",
                    "request_id": "req-alex-ren-replay",
                },
            ).status_code
            == 409
        )
        assert (
            alex_c.post(
                f"/api/threads/{tid}/rename-confirmation",
                json={
                    "question_id": q_ren2["question_id"],
                    "decision": "confirm",
                    "request_id": "req-alex-ren2-superseded",
                },
            ).status_code
            == 409
        )

        # Worker processes rename confirmation resume -> leaves ask_user question open!
        assert await worker.once()
        w_after_ren = alex_c.get(f"/api/threads/{tid}").json()
        assert w_after_ren["title"] == "Source comparison"
        assert w_after_ren["status"] == "waiting"
        assert w_after_ren["question_id"] == q_ask["question_id"]

        # Queue Bea barrier run + Alex trailing note before answering q_ask (simulating queued barrier runs while waiting)
        with store.connection(True) as db:
            # Temporarily simulate two already-queued non-question runs from before waiting
            db.execute("UPDATE tasks SET question_id = NULL, status = 'running' WHERE id = %s", (t["id"],))
        assert (
            bea_c.post(
                f"/api/threads/{tid}/messages",
                json={"text": "Bea private follow-up", "request_id": "req-bea-barrier"},
            ).status_code
            == 200
        )
        assert (
            alex_c.post(
                f"/api/threads/{tid}/messages",
                json={"text": "Alex trailing note behind Bea", "request_id": "req-alex-trail"},
            ).status_code
            == 200
        )
        with store.connection(True) as db:
            db.execute(
                "UPDATE tasks SET question_id = %s, status = 'waiting' WHERE id = %s",
                (q_ask["question_id"], t["id"]),
            )

        # Now Alex answers q_ask -> answer run executes ahead of Bea's barrier without merging Bea or Alex trailing!
        ans_ok = alex_c.post(
            f"/api/threads/{tid}/messages",
            json={
                "text": "The first source",
                "question_id": q_ask["question_id"],
                "request_id": "req-alex-ans-auth",
            },
        )
        assert ans_ok.status_code == 200
        assert await worker.once()  # Executes Alex's answer run ONLY
        assert await worker.once()  # Executes Bea's barrier run under Bea's author
        assert await worker.once()  # Executes Alex's trailing note in FIFO order

    final_d = alex_c.get(f"/api/threads/{tid}").json()
    assert final_d["status"] == "completed"
    assert final_d["title"] == "Source comparison"
    assert turn_authors_seen == ["bea_turn", "alex_trailing_turn"]
    assert _spy_wake is not None


@pytest.mark.asyncio
async def test_subagent_sleep_ordinal_takeover_reuses_reservation_and_wake_time(
    pg_dsn: str,
) -> None:
    """GT-C5: Two consecutive parent turns each delegating `task_1` with 5s sleep; takeover on the second rebuilt tool keeps total quota at 10s and sleeps only remaining time."""
    import time as time_mod
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from agentos.context_tools import bind_parent_task_call, build_sleep_tool
    from agentos.deep_model import RunBudget

    store = Store(Settings(pg_dsn, "owner", "testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Subagent sleep takeover test", "req-gtc5-1", agent="general")
    run = store.claim()
    assert run is not None
    budget = RunBudget.from_run(run, store)

    async def _fake_cp_ref() -> dict[str, Any]:
        return {"lease": str(run["lease"]), "checkpoint_id": "cp-gtc5"}

    # Worker A builds subagent sleep tool instance #1
    sleep_tool_a = build_sleep_tool(
        store=store,
        run=run,
        scope_name="sub-helper",
        budget=budget,
        get_active_checkpoint_ref=_fake_cp_ref,
    )

    # Parent Turn 1 (`parent-1`, `task_1`): requests 5s sleep (woken early by a same-author supplement so 5s is reserved fast)
    rt_p1 = SimpleNamespace(
        tool_call_id="sub-slp-1",
        state={
            "messages": [
                HumanMessage(content="step 1"),
                AIMessage(
                    content="",
                    id="sub-ai-1",
                    tool_calls=[{"id": "sub-slp-1", "name": "sleep", "args": {"seconds": 5}}],
                ),
            ]
        },
    )

    async def _queue_wake_p1() -> None:
        await asyncio.sleep(0.15)
        store.enqueue(owner, "wake p1", "req-gtc5-wake1", thread=task["thread_id"])

    with bind_parent_task_call("parent-1", "task_1"):
        assert sleep_tool_a.coroutine is not None
        res_p1_raw, _ = await asyncio.gather(
            sleep_tool_a.coroutine(rt_p1, seconds=5),  # type: ignore[arg-type]
            _queue_wake_p1(),
        )
    res_p1 = json.loads(str(res_p1_raw))
    assert res_p1["reserved_total_seconds"] == 5
    assert res_p1["interrupted_by_message"] is True
    # Mark wake1 supplement consumed as Turn 2 of active run would after absorbing it
    with store.connection(True) as db:
        db.execute("UPDATE runs SET state = 'included', included_in_run = %s WHERE request_id = 'req-gtc5-wake1'", (run["id"],))
        db.execute("UPDATE messages SET consumed_by_run = %s WHERE task = %s", (run["id"], run["task"]))

    # Parent Turn 2 (`parent-2`, reusing `task_1`!): requests 5s sleep on Worker A, interrupted mid-wait after ~3.6s!
    rt_p2 = SimpleNamespace(
        tool_call_id="sub-slp-1",
        state={
            "messages": [
                HumanMessage(content="step 2"),
                AIMessage(
                    content="",
                    id="sub-ai-2",
                    tool_calls=[{"id": "sub-slp-1", "name": "sleep", "args": {"seconds": 5}}],
                ),
            ]
        },
    )
    with bind_parent_task_call("parent-2", "task_1"):
        p2_task = asyncio.create_task(
            sleep_tool_a.coroutine(rt_p2, seconds=5)  # type: ignore[arg-type]
        )
        await asyncio.sleep(3.6)
        p2_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await p2_task

    assert store.get_sleep_seconds_reserved(str(run["id"])) == 10

    # Worker B takes over and rebuilds a brand-new `build_sleep_tool` instance from scratch!
    sleep_tool_b = build_sleep_tool(
        store=store,
        run=run,
        scope_name="sub-helper",
        budget=budget,
        get_active_checkpoint_ref=_fake_cp_ref,
    )
    t0 = time_mod.monotonic()
    with bind_parent_task_call("parent-2", "task_1"):
        assert sleep_tool_b.coroutine is not None
        res_p2_replay = json.loads(
            str(await sleep_tool_b.coroutine(rt_p2, seconds=5))  # type: ignore[arg-type]
        )
    replay_elapsed = time_mod.monotonic() - t0

    # Total reserved quota MUST remain 10s (not 15s!), and replay waited ONLY the remaining ~1.4s (not 5s)!
    assert store.get_sleep_seconds_reserved(str(run["id"])) == 10
    assert res_p2_replay["reserved_total_seconds"] == 10
    assert replay_elapsed < 2.6

    # Also verify multi-sleep within a SINGLE subagent delegation (`ordinal = 2`) survives tool rebuild!
    rt_multi_1 = SimpleNamespace(
        tool_call_id="m-slp-1",
        state={
            "messages": [
                HumanMessage(content="multi"),
                AIMessage(
                    content="",
                    id="m-ai-1",
                    tool_calls=[{"id": "m-slp-1", "name": "sleep", "args": {"seconds": 1}}],
                ),
            ]
        },
    )
    rt_multi_2 = SimpleNamespace(
        tool_call_id="m-slp-2",
        state={
            "messages": [
                HumanMessage(content="multi"),
                AIMessage(
                    content="",
                    id="m-ai-1",
                    tool_calls=[{"id": "m-slp-1", "name": "sleep", "args": {"seconds": 1}}],
                ),
                ToolMessage(content="{}", tool_call_id="m-slp-1", name="sleep"),
                AIMessage(
                    content="",
                    id="m-ai-2",
                    tool_calls=[{"id": "m-slp-2", "name": "sleep", "args": {"seconds": 1}}],
                ),
            ]
        },
    )
    with bind_parent_task_call("parent-3", "task_1"):
        await sleep_tool_a.coroutine(rt_multi_1, seconds=1)  # type: ignore[arg-type]
        await sleep_tool_a.coroutine(rt_multi_2, seconds=1)  # type: ignore[arg-type]
    assert store.get_sleep_seconds_reserved(str(run["id"])) == 12
    sleep_tool_c = build_sleep_tool(
        store=store,
        run=run,
        scope_name="sub-helper",
        budget=budget,
        get_active_checkpoint_ref=_fake_cp_ref,
    )
    with bind_parent_task_call("parent-3", "task_1"):
        assert sleep_tool_c.coroutine is not None
        await sleep_tool_c.coroutine(rt_multi_2, seconds=1)  # type: ignore[arg-type]
    assert store.get_sleep_seconds_reserved(str(run["id"])) == 12


@pytest.mark.asyncio
async def test_sleep_wakes_on_other_member_and_rebound_messages_without_stale_retrigger(
    pg_dsn: str,
) -> None:
    """GT-C6: Invited member and different-binding supplements wake active sleep early without merging, and old queued barrier runs do not re-trigger subsequent sleeps."""
    store = Store(Settings(pg_dsn, "owner", "testing-secret"))
    store.initialize()
    _add_user(store, "alex", "alex")
    _add_user(store, "bea", "bea")

    app = create_app(store)
    headers = {"X-Workspace-Request": "1"}
    admin_c = TestClient(app, headers=headers)
    alex_c = TestClient(app, headers=headers)
    bea_c = TestClient(app, headers=headers)
    admin_c.post("/api/login", json={"username": "owner", "password": "testing-secret"})
    alex_c.post("/api/login", json={"username": "alex", "password": "testing-secret"})
    bea_c.post("/api/login", json={"username": "bea", "password": "testing-secret"})

    ag = admin_c.post(
        "/api/agents",
        json={
            "name": "Sleep Wake Agent",
            "instructions": "Wait and respond.",
            "system_tools": ["sleep"],
            "tools": [],
            "reasoning_enabled": True,
            "reasoning_effort": "low",
        },
    ).json()

    t1 = alex_c.post(
        "/api/tasks",
        json={"text": "Alex start sleep", "request_id": "req-gtc6-1", "agent_id": ag["id"]},
    ).json()
    tid = t1["thread_id"]
    alex_c.post(f"/api/threads/{tid}/members", json={"username": "bea"})

    sleep_results: list[dict[str, Any]] = []
    seen_prompts: list[str] = []

    def wake_model(req: httpx.Request) -> httpx.Response:
        msgs = json.loads(req.content)["messages"]
        dumped = json.dumps(msgs)
        seen_prompts.append(dumped)
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        if not tool_msgs:
            # First turn of a run
            if "Bea cross-author msg" in dumped or "Alex high-effort msg" in dumped:
                return httpx.Response(
                    200,
                    json={
                        "id": "separate-done",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "Separate run handled."},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "slp-turn-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-s1",
                                        "type": "function",
                                        "function": {
                                            "name": "sleep",
                                            "arguments": json.dumps({"seconds": 2}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                },
            )
        last_tool_txt = str(tool_msgs[-1].get("content") or "").split("\n\n[Remaining budget:", 1)[0]
        sleep_results.append(json.loads(last_tool_txt))
        if len(tool_msgs) == 1 and "Alex start sleep" in dumped and "Alex second task" not in dumped:
            # Bea's message MUST NOT have been merged into Alex's active run!
            assert "Bea cross-author msg" not in dumped
            # Issue a SECOND sleep(1) while Bea's message is STILL sitting in the queue -> old queue item MUST NOT re-trigger!
            return httpx.Response(
                200,
                json={
                    "id": "slp-turn-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-s2",
                                        "type": "function",
                                        "function": {
                                            "name": "sleep",
                                            "arguments": json.dumps({"seconds": 1}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 8, "total_tokens": 38},
                },
            )
        assert "Alex high-effort msg" not in dumped
        return httpx.Response(
            200,
            json={
                "id": "slp-done",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Active run finished."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 40, "completion_tokens": 6, "total_tokens": 46},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(wake_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)

        async def _bea_posts() -> None:
            await asyncio.sleep(0.25)
            resp = bea_c.post(
                f"/api/threads/{tid}/messages",
                json={"text": "Bea cross-author msg", "request_id": "req-gtc6-bea"},
            )
            assert resp.status_code == 200

        await asyncio.gather(worker.once(), _bea_posts())
        # First sleep(2) woke early on Bea's cross-author message!
        assert sleep_results[0]["interrupted_by_message"] is True
        assert sleep_results[0]["slept_seconds"] < 1.3
        # Second sleep(1) did NOT re-trigger on Bea's already-queued message!
        assert sleep_results[1]["interrupted_by_message"] is False
        assert sleep_results[1]["slept_seconds"] >= 0.85

        # Bea's queued message now runs independently as its own run!
        assert await worker.once()
        assert any("Bea cross-author msg" in p for p in seen_prompts)

        # Part 2: Same author Alex with DIFFERENT binding (reasoning_effort='high') wakes sleep(2) early without merging!
        sleep_results.clear()
        t2 = alex_c.post(
            "/api/tasks",
            json={"text": "Alex second task", "request_id": "req-gtc6-2", "agent_id": ag["id"]},
        ).json()
        tid2 = t2["thread_id"]

        async def _alex_rebound_posts() -> None:
            await asyncio.sleep(0.25)
            resp = alex_c.post(
                f"/api/threads/{tid2}/messages",
                json={
                    "text": "Alex high-effort msg",
                    "request_id": "req-gtc6-high",
                    "reasoning_effort": "high",
                },
            )
            assert resp.status_code == 200

        await asyncio.gather(worker.once(), _alex_rebound_posts())
        assert sleep_results[0]["interrupted_by_message"] is True
        assert sleep_results[0]["slept_seconds"] < 1.3
        # And the high-effort message executes next as its own independent run!
        assert await worker.once()


@pytest.mark.asyncio
async def test_subagent_repeated_call_id_sleeps_and_receipt_attribution(
    pg_dsn: str,
) -> None:
    """GT-C11 & GT-C12: Subagent reuses `call_id='repeat'` across two subagent turns (`sleep(1)` then `sleep(2)`), actually waits ~3s, deducts 3s, records non-null `(model_turn, call_id)` matching child `model_calls`, and replay adds zero quota or records."""
    import time as time_mod
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from agentos.context_tools import bind_parent_task_call, build_sleep_tool
    from agentos.deep_model import RunBudget

    store = Store(Settings(pg_dsn, "owner", "testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    ag = store.save_agent(
        owner,
        {
            "name": "Delegated Sleeper",
            "instructions": "Delegate waits.",
            "system_tools": ["task", "sleep"],
            "tools": [],
        },
    )
    task = store.enqueue(owner, "Run two subagent waits", "req-gtc11-1", agent=ag["id"])

    sub_sleep_payloads: list[dict[str, Any]] = []

    def sub_sleep_model(req: httpx.Request) -> httpx.Response:
        msgs = json.loads(req.content)["messages"]
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        sys_prompt = " ".join(
            str(m.get("content") or "") for m in msgs if m.get("role") == "system"
        )
        # Main agent vs delegated general-purpose subagent: main offers `task`, subagent does not!
        offered_names = {
            f["function"]["name"] for f in (json.loads(req.content).get("tools") or [])
        }
        if "task" in offered_names:
            if not tool_msgs:
                return httpx.Response(
                    200,
                    json={
                        "id": "main-turn-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "parent_task_1",
                                            "type": "function",
                                            "function": {
                                                "name": "task",
                                                "arguments": json.dumps(
                                                    {
                                                        "subagent_type": "general-purpose",
                                                        "description": "Sleep 1s then 2s",
                                                    }
                                                ),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "main-turn-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Delegated sleeps complete."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 6, "total_tokens": 36},
                },
            )

        assert sys_prompt is not None
        if len(tool_msgs) == 0:
            return httpx.Response(
                200,
                json={
                    "id": "sub-turn-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "repeat",
                                        "type": "function",
                                        "function": {
                                            "name": "sleep",
                                            "arguments": json.dumps({"seconds": 1}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 6, "total_tokens": 21},
                },
            )
        if len(tool_msgs) == 1:
            raw_1 = str(tool_msgs[-1]["content"]).split("\n\n[Remaining budget:", 1)[0]
            sub_sleep_payloads.append(json.loads(raw_1))
            return httpx.Response(
                200,
                json={
                    "id": "sub-turn-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "repeat",
                                        "type": "function",
                                        "function": {
                                            "name": "sleep",
                                            "arguments": json.dumps({"seconds": 2}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 22, "completion_tokens": 6, "total_tokens": 28},
                },
            )
        raw_2 = str(tool_msgs[-1]["content"]).split("\n\n[Remaining budget:", 1)[0]
        sub_sleep_payloads.append(json.loads(raw_2))
        return httpx.Response(
            200,
            json={
                "id": "sub-turn-3",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Finished both subagent sleeps."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 28, "completion_tokens": 5, "total_tokens": 33},
            },
        )

    t0 = time_mod.monotonic()
    async with httpx.AsyncClient(transport=httpx.MockTransport(sub_sleep_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()
    elapsed = time_mod.monotonic() - t0

    assert elapsed >= 2.7, f"expected ~3s across sleep(1)+sleep(2), got {elapsed:.2f}s"
    assert len(sub_sleep_payloads) == 2
    assert sub_sleep_payloads[0]["requested_seconds"] == 1
    assert sub_sleep_payloads[0]["interrupted_by_message"] is False
    assert sub_sleep_payloads[0]["reserved_total_seconds"] == 1
    assert sub_sleep_payloads[1]["requested_seconds"] == 2
    assert sub_sleep_payloads[1]["interrupted_by_message"] is False
    assert sub_sleep_payloads[1]["slept_seconds"] >= 1.7
    assert sub_sleep_payloads[1]["reserved_total_seconds"] == 3

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "completed"
    sleep_receipts = [c for c in detail["calls"] if c["name"] == "sleep"]
    task_receipts = [c for c in detail["calls"] if c["name"] == "task"]
    assert len(task_receipts) == 1
    assert len(sleep_receipts) == 2

    with store.connection() as db:
        run_row = db.execute(
            "SELECT id, sleep_seconds_reserved, lease FROM runs WHERE task = %s",
            (task["id"],),
        ).fetchone()
        assert run_row is not None
        run_id = str(run_row["id"])
        assert int(run_row["sleep_seconds_reserved"]) == 3
        model_call_ids = [
            str(r["id"])
            for r in db.execute(
                "SELECT id FROM model_calls WHERE run = %s ORDER BY seq",
                (run_id,),
            ).fetchall()
        ]
        effect_rows = [
            dict(r)
            for r in db.execute(
                "SELECT effect_key, model_turn, call_id, result_json FROM tool_effects WHERE run = %s AND tool = 'sleep' ORDER BY created",
                (run_id,),
            ).fetchall()
        ]
        tc_rows = [
            dict(r)
            for r in db.execute(
                "SELECT seq, model_turn, call_id, args, result FROM tool_calls WHERE run = %s AND name = 'sleep' ORDER BY seq",
                (run_id,),
            ).fetchall()
        ]

    # model_calls order: [main_turn_1, sub_turn_1, sub_turn_2, sub_turn_3, main_turn_2]
    assert len(model_call_ids) == 5
    parent_turn_id, sub_turn_1_id, sub_turn_2_id = (
        model_call_ids[0],
        model_call_ids[1],
        model_call_ids[2],
    )
    assert task_receipts[0]["model_turn"] == parent_turn_id
    assert task_receipts[0]["call_id"] == "parent_task_1"

    assert len(effect_rows) == 2
    assert [e["effect_key"] for e in effect_rows] == [
        f"sleep:sub:{parent_turn_id}:parent_task_1:1",
        f"sleep:sub:{parent_turn_id}:parent_task_1:2",
    ]
    assert [(e["model_turn"], e["call_id"]) for e in effect_rows] == [
        (sub_turn_1_id, "repeat"),
        (sub_turn_2_id, "repeat"),
    ]
    assert [(r["model_turn"], r["call_id"]) for r in tc_rows] == [
        (sub_turn_1_id, "repeat"),
        (sub_turn_2_id, "repeat"),
    ]
    assert [(c["model_turn"], c["call_id"]) for c in sleep_receipts] == [
        (sub_turn_1_id, "repeat"),
        (sub_turn_2_id, "repeat"),
    ]

    # Now simulate crash-takeover replay of the 2nd subagent sleep (`call_id='repeat'` in sub_turn_2)
    # under an active lease on the same run: must NOT deduct again and must NOT add rows to tool_effects / tool_calls!
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET state = 'running', lease = 'replay-lease', lease_until = %s WHERE id = %s",
            (time_mod.time() + 120.0, run_id),
        )
        active_run = dict(
            db.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()  # type: ignore[arg-type]
        )

    async def _fake_cp() -> dict[str, Any]:
        return {"lease": "replay-lease", "checkpoint_id": "cp-gtc11"}

    rebuilt_sleep = build_sleep_tool(
        store=store,
        run=active_run,
        scope_name="sub:general-purpose",
        budget=RunBudget.from_run(active_run, store),
        get_active_checkpoint_ref=_fake_cp,
        is_child=True,
    )
    replay_rt = SimpleNamespace(
        tool_call_id="repeat",
        state={
            "messages": [
                HumanMessage(content="Sleep 1s then 2s"),
                AIMessage(
                    content="",
                    id=sub_turn_1_id,
                    tool_calls=[{"id": "repeat", "name": "sleep", "args": {"seconds": 1}}],
                ),
                ToolMessage(content='{"slept_seconds": 1.0}', tool_call_id="repeat", name="sleep"),
                AIMessage(
                    content="",
                    id=sub_turn_2_id,
                    tool_calls=[{"id": "repeat", "name": "sleep", "args": {"seconds": 2}}],
                ),
            ]
        },
    )
    t_rep = time_mod.monotonic()
    with bind_parent_task_call(parent_turn_id, "parent_task_1"):
        assert rebuilt_sleep.coroutine is not None
        rep_out = json.loads(
            str(await rebuilt_sleep.coroutine(replay_rt, seconds=2))  # type: ignore[arg-type]
        )
    rep_elapsed = time_mod.monotonic() - t_rep
    assert rep_elapsed < 0.4
    assert rep_out["reserved_total_seconds"] == 3
    assert store.get_sleep_seconds_reserved(run_id) == 3

    with store.connection() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) AS n FROM tool_effects WHERE run = %s AND tool = 'sleep'",
                (run_id,),
            ).fetchone()["n"]  # type: ignore[index]
            == 2
        )
        assert (
            db.execute(
                "SELECT COUNT(*) AS n FROM tool_calls WHERE run = %s AND name = 'sleep'",
                (run_id,),
            ).fetchone()["n"]  # type: ignore[index]
            == 2
        )

