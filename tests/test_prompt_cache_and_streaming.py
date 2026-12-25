"""TDD verification for optimize-prompt-cache-and-live-streaming (PCS-01..PCS-04)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agentos.deep_graph import _business_tool
from agentos.deep_model import AgentOSChatAnthropic
from agentos.sandbox_provider import Output
from agentos.store import Settings, Store


@pytest.mark.models
@pytest.mark.unit
@pytest.mark.asyncio
async def test_anthropic_prompt_cache_breakpoints_and_parallel_readonly_tools() -> None:
    # 1. Anthropic payload carries ephemeral cache_control on tools[-1], system[-1], and messages[-2]
    async with httpx.AsyncClient() as http_client:
        ant = AgentOSChatAnthropic.create(
            http=http_client,
            base_url="http://127.0.0.1:18980/anthropic",
            api_key="ant-cache-key",
            model_name="claude-sonnet-4-5",
            streaming=False,
        )
        bound = ant.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "description": "Check health",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "status",
                        "description": "Read status",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
            ]
        )
        msgs = [
            SystemMessage(content="You are a careful systems engineer."),
            HumanMessage(content="Inspect system"),
            AIMessage(
                content="Checking status",
                id="ai_1",
                tool_calls=[{"id": "toolu_1", "name": "ping", "args": {}}],
            ),
            ToolMessage(content='{"ok": true}\n\n[Remaining budget: 9 calls]', tool_call_id="toolu_1", name="ping"),
        ]
        # Retrieve underlying payload from bound kwargs
        kwargs = dict(getattr(bound, "kwargs", {}))
        payload = ant._get_request_payload(msgs, **kwargs)

    assert payload["tools"][-1].get("cache_control") == {"type": "ephemeral"}
    assert "cache_control" not in payload["tools"][0]
    assert isinstance(payload["system"], list)
    assert payload["system"][-1].get("cache_control") == {"type": "ephemeral"}
    msg_prefix_content = payload["messages"][-2]["content"]
    assert isinstance(msg_prefix_content, list)
    assert any(
        isinstance(b, dict) and b.get("cache_control") == {"type": "ephemeral"}
        for b in msg_prefix_content
    )

    # 2. Intra-turn read_only=True business tools overlap concurrently instead of waiting serially
    active = 0
    max_active = 0

    async def slow_read_call(name: str, args: dict[str, Any], call_id: str, turn_id: str) -> str:
        nonlocal active, max_active
        del name, args, call_id, turn_id
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.06)
        active -= 1
        return '{"ok": true}'

    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    ro_def = {"read_only": True, "parameters": {"type": "object", "properties": {}}}
    t_ro_a = _business_tool("lookup_a", ro_def, slow_read_call, batch_events=batch_events, business_wires=set())
    t_ro_b = _business_tool("lookup_b", ro_def, slow_read_call, batch_events=batch_events, business_wires=set())
    turn_ai = AIMessage(
        content="",
        id="turn_ro",
        tool_calls=[
            {"id": "c1", "name": t_ro_a.name, "args": {}},
            {"id": "c2", "name": t_ro_b.name, "args": {}},
        ],
    )
    rt1 = MagicMock(tool_call_id="c1", state={"messages": [turn_ai]})
    rt2 = MagicMock(tool_call_id="c2", state={"messages": [turn_ai]})
    await asyncio.gather(t_ro_a.coroutine(runtime=rt1), t_ro_b.coroutine(runtime=rt2))  # type: ignore[misc]
    assert max_active == 2


@pytest.mark.sandbox
@pytest.mark.unit
@pytest.mark.asyncio
async def test_head_and_tail_sandbox_output_truncation_and_live_chat_dom_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_SANDBOX_API_KEY", "osb-secret-head-token-999")
    out = Output()
    await out.push(SimpleNamespace(text="HEADER key=osb-secret-head-token-999\n"))
    await out.push(SimpleNamespace(text=("middle log line 1234567890\n" * 2500)))
    await out.push(SimpleNamespace(text="\nTraceback (most recent call last):\nAssertionError: TAIL_SENTINEL_42\n"))
    rendered = out.value()
    assert out.truncated is True
    assert len(rendered.encode("utf-8")) <= 32768
    assert "osb-secret-head-token-999" not in rendered
    assert "HEADER key=" in rendered
    assert "TAIL_SENTINEL_42" in rendered

    ws_js = Path("src/agentos/static/workspace.js").read_text(encoding="utf-8")
    assert "live-chat-stream" in ws_js


@pytest.mark.observability
@pytest.mark.asyncio
async def test_async_checkpointer_pool_reuse_and_commit_notify_trigger(pg_dsn: str) -> None:
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        async with store.db.async_checkpointer_pool() as pool_1:
            p1_id = id(pool_1)
        async with store.db.async_checkpointer_pool() as pool_2:
            p2_id = id(pool_2)
        assert p1_id == p2_id

        with store.connection() as db:
            trig = db.execute(
                """SELECT 1 FROM pg_trigger t
                   JOIN pg_class c ON c.oid = t.tgrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = current_schema()
                     AND t.tgname = 'trg_agentos_rev_run_events'"""
            ).fetchone()
            assert trig is not None

        # Verify reactive push delivery across independent Store instances via LISTEN/NOTIFY
        import time

        from fastapi.testclient import TestClient

        from agentos.api import create_app

        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
            assert client.post("/api/login", json={"username": "owner", "password": "pw"}).is_success
            with client.websocket_connect("/api/events", headers={"Origin": "http://testserver"}) as ws:
                t_init = time.monotonic()
                init_msg = ws.receive_json()
                assert init_msg == {"revision": 0}
                assert (time.monotonic() - t_init) < 0.25

                _, owner = store.login("owner", "pw", None)
                worker_store = Store(store.cfg)
                try:
                    t_push = time.monotonic()
                    worker_store.enqueue(owner, "Reactive push test", "req-push-1", agent="general")
                    pushed = ws.receive_json()
                    assert pushed["revision"] > 0
                    # Trigger-driven LISTEN/NOTIFY wakes well ahead of the 5.0s fallback sweep
                    assert (time.monotonic() - t_push) < 1.5
                finally:
                    worker_store.close()
    finally:
        store.close()
