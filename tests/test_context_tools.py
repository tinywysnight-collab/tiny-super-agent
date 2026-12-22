"""Pass 2 TDD verification for AgentOSCompactMiddleware upstream delegation, FatalRunError propagation during compaction, and centralized ToolLifecycleMiddleware + ToolErrorMiddleware."""

from typing import Any

import httpx
import pytest
from test_deep_worker import instruction, reply

from agentos.context_tools import AgentOSCompactMiddleware
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def test_compact_middleware_delegates_to_upstream_without_private_copy() -> None:
    # Task 2.1: delete the 11-private-method _arun_compact copy in AgentOSCompactMiddleware
    assert "_arun_compact" not in AgentOSCompactMiddleware.__dict__


async def test_fatal_run_error_during_compact_conversation_aborts_run_instead_of_returning_tool_message(
    pg_dsn: str,
) -> None:
    store = Store(Settings(pg_dsn, password="test", default_model="glm-5.4"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    agent = store.save_agent(
        owner,
        {
            "name": "Tight Compactor",
            "instructions": "Compact when requested.",
            "model": "",
            "tools": [],
            "harness_limits": {"max_model_calls": 2, "max_input_tokens": 50_000},
        },
    )
    # Turn 1 writes large note; Turn 2 calls compact_conversation -> summarization model call is call #3 -> exceeds max_model_calls=2!
    task = store.enqueue(
        owner,
        "Analyze long context " + ("word " * 600),
        "compact-fatal-1",
        agent=agent["id"],
    )

    turn = 0

    def transport(_req: httpx.Request) -> httpx.Response:
        nonlocal turn
        turn += 1
        if turn == 1:
            return httpx.Response(
                200,
                json={
                    "id": "t-1",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "message": instruction(
                                "write_file",
                                {"file_path": "/big.txt", "content": "x" * 24_000},
                                "w-big",
                            )
                        }
                    ],
                    "usage": {"prompt_tokens": 35_000, "completion_tokens": 50},
                },
            )
        if turn == 2:
            return httpx.Response(
                200,
                json={
                    "id": "t-2",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "message": instruction("compact_conversation", {}, "cmp-1")
                        }
                    ],
                    "usage": {"prompt_tokens": 36_000, "completion_tokens": 10},
                },
            )
        return reply({"content": "Should never reach post-error turn"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), lambda *_a: {}).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "failed"
    assert detail["messages"][-1]["text"] == "run_turn_limit"


async def test_tool_lifecycle_middleware_records_validation_receipts_and_aborts_on_superseded_error_path(
    pg_dsn: str,
) -> None:
    from agentos.deep_graph import ToolLifecycleMiddleware

    assert ToolLifecycleMiddleware is not None

    store = Store(Settings(pg_dsn, password="test", default_model="glm-5.4"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1) ToolNode Pydantic/JSON schema validation failure records a standardized `failed` receipt
    #    and self_receipted send_update records exactly ONE `completed` receipt!
    t1 = store.enqueue(owner, "Test validation and self-receipted", "tl-1", agent="general")
    turns_1 = iter(
        [
            instruction("web_fetch", {}, "bad-fetch-args"),
            instruction("send_update", {"text": "Progress check"}, "upd-1"),
            {"content": "Finished cleanly."},
        ]
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: reply(next(turns_1)))
    ) as http:
        assert await Worker(store, ChatModel(http), lambda *_a: {}).once()

    d1 = store.thread(owner, t1["thread_id"])
    assert d1["status"] == "completed"
    by_cid = [(c["call_id"], c["name"], c["status"]) for c in d1["calls"]]
    assert by_cid == [
        ("bad-fetch-args", "web_fetch", "failed"),
        ("upd-1", "send_update", "completed"),
    ]

    # 2) Superseded lease during a tool error path (e.g. invalid query on tool_search) MUST abort
    #    immediately with FatalRunError("superseded") instead of continuing to another model turn!
    store.enqueue(owner, "Superseded on tool error", "tl-2", agent="general")
    run2 = store.claim()
    assert run2 is not None

    model_calls_seen = 0

    def sup_transport(_req: httpx.Request) -> httpx.Response:
        nonlocal model_calls_seen
        model_calls_seen += 1
        if model_calls_seen == 1:
            # Expire and reclaim run2 right after the model responds so the tool executes under a superseded lease
            return reply(instruction("tool_search", {"kind": "invalid_category"}, "bad-ts"))
        return reply({"content": "Zombie Worker must NOT reach Turn 2!"})

    orig_renew = store.renew
    renew_calls = 0

    def expire_after_tool_renew(r: dict[str, Any]) -> bool:
        nonlocal renew_calls
        if r["id"] == run2["id"]:
            renew_calls += 1
            # Let initial model turn renew succeed, and let tool entry renew succeed, then reclaim before store.tool_call!
            ok = orig_renew(r)
            if renew_calls == 2:
                with store.connection(True) as db:
                    db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (run2["id"],))
                reclaimed = store.claim()
                assert reclaimed is not None and reclaimed["lease"] != run2["lease"]
            return ok
        return orig_renew(r)

    store.renew = expire_after_tool_renew  # type: ignore[method-assign]
    try:
        from agentos.deep_execution import execute_graph

        async with httpx.AsyncClient(transport=httpx.MockTransport(sup_transport)) as http:
            await execute_graph(store, run2, ChatModel(http), None)
    finally:
        store.renew = orig_renew  # type: ignore[method-assign]

    assert model_calls_seen == 1
    assert renew_calls >= 2
    with store.connection() as db:
        rows = db.execute("SELECT status FROM tool_calls WHERE run = %s", (run2["id"],)).fetchall()
        assert [r["status"] for r in rows] == ["superseded"]
        current = db.execute("SELECT state, lease FROM runs WHERE id = %s", (run2["id"],)).fetchone()
        assert current["lease"] != run2["lease"] and current["state"] == "running"


async def test_unexpected_store_problem_propagates_and_deferred_validation_uses_metadata():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from langchain_core.messages import ToolMessage
    from langchain_core.tools import StructuredTool

    from agentos.deep_graph import ToolLifecycleMiddleware, _handle_tool_error_async
    from agentos.store import Problem

    store = Mock()
    tool = StructuredTool.from_function(
        coroutine=AsyncMock(), name="wire", description="Deferred",
        args_schema={"type": "object"},
        metadata={"logical_name": "mcp:1:lookup", "server_name": "Catalog", "remote_name": "lookup", "framework": False},
    )
    request = SimpleNamespace(tool=None, tool_call={"name": "wire", "args": {}, "id": "bad"}, state={})
    assert await _handle_tool_error_async(Problem(500, "storage_error"), request) is None
    middleware = ToolLifecycleMiddleware(store=store, run={}, deferred_mcp=[tool])
    result = ToolMessage(content="Validation failed", status="error", tool_call_id="bad")
    await middleware.awrap_tool_call(request, AsyncMock(return_value=result))
    store.tool_call.assert_called_once_with(
        {}, "mcp:1:lookup", {}, {"error": "invalid_arguments"}, "failed", None, "bad",
        framework=False, server_name="Catalog", remote_name="lookup",
    )
