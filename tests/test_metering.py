"""Pass 2 TDD verification for composable model middlewares, cache-token normalization, Retry-After backoff, and sticky fallback."""

import asyncio
import json
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.deep_model import (
    AgentOSChatOpenAI,
    MediaHydrationMiddleware,
    ModelResilienceMiddleware,
    ModelRetryMiddleware,
    ModelTelemetryMiddleware,
)
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


async def test_prompt_cache_hit_tokens_and_sticky_fallback_across_turns(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        p_conn = (
            api.post(
                "/api/model-connections",
                json={
                    "name": "PrimaryGLM",
                    "base_url": "https://primary.local/v1",
                    "model": "glm-5.4",
                    "api_key": "sk-primary-secret-token-12345",
                    "default": True,
                },
            )
            .raise_for_status()
            .json()
        )
        fb_conn = (
            api.post(
                "/api/model-connections",
                json={
                    "name": "BackupDeepSeek",
                    "base_url": "https://backup.local/v1",
                    "model": "deepseek-chat",
                    "api_key": "sk-backup-secret-token-67890",
                },
            )
            .raise_for_status()
            .json()
        )
        agent = (
            api.post(
                "/api/agents",
                json={
                    "name": "Cache & Sticky Agent",
                    "instructions": "Use weather tool then answer.",
                    "tools": ["weather"],
                    "model_connection": p_conn["id"],
                    "fallback_model_connection": fb_conn["id"],
                },
            )
            .raise_for_status()
            .json()
        )
        dispatched = (
            api.post(
                "/api/tasks",
                json={
                    "text": "Check Shanghai weather",
                    "request_id": "cache-sticky-1",
                    "agent_id": agent["id"],
                },
            )
            .raise_for_status()
            .json()
        )

    # A transport failure never opens the quota cooldown. A second primary attempt
    # on turn two therefore exposes any loss of the per-scope sticky fallback.
    monkeypatch.setattr("agentos.model_recovery.MAX_ATTEMPTS", 1)
    hosts_called: list[str] = []

    def transport(req: httpx.Request) -> httpx.Response:
        hosts_called.append(req.url.host)
        if req.url.host == "primary.local":
            raise httpx.ConnectError("temporary transport error", request=req)
        body = json.loads(req.content)
        has_tool_result = any(m["role"] == "tool" for m in body["messages"])
        if not has_tool_result:
            return httpx.Response(
                200,
                json={
                    "id": "ds-1",
                    "model": "deepseek-chat",
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "wx-1",
                                        "function": {
                                            "name": "weather",
                                            "arguments": '{"city":"Shanghai"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "prompt_cache_hit_tokens": 60,
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "ds-2",
                "model": "deepseek-chat",
                "choices": [{"message": {"content": "Shanghai is 21C."}}],
                "usage": {
                    "prompt_tokens": 140,
                    "completion_tokens": 10,
                    "prompt_cache_hit_tokens": 100,
                },
            },
        )

    async def weather_tool(_name: str, args: dict[str, Any]) -> object:
        return {"city": args["city"], "temp_c": 21}

    owner = {"id": "owner", "ws": "workspace"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), weather_tool).once()

    # Sticky fallback: Turn 1 tried primary once -> switched to backup; Turn 2 stayed on backup directly!
    assert hosts_called == ["primary.local", "backup.local", "backup.local"]
    detail = store.thread(owner, dispatched["thread_id"])
    assert detail["status"] == "completed"
    assert detail["usage"]["cached_input"] == 160


@pytest.fixture
def claimed(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.enqueue(owner, "Hello", "meter-1", agent="general")
    run = store.claim()
    assert run
    return store, run


def _scope(claimed, http):
    from agentos.deep_model import MeteredChatModel
    from agentos.telemetry import RunTelemetry

    store, run = claimed
    return MeteredChatModel(
        http=http, base_url="https://test.invalid/v1", model_name=run["model"],
        store=store, run=run, telemetry=RunTelemetry.from_run(store, run),
    )


async def test_graph_uses_native_stream_and_single_metered_turn(claimed):
    from langchain_core.callbacks import AsyncCallbackHandler
    from langchain_core.messages import AIMessageChunk
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_runtime import _sse

    from agentos.deep_graph import build_graph

    tokens = []
    prompts = []

    class RecordTokens(AsyncCallbackHandler):
        async def on_llm_new_token(self, token, **kwargs):
            if token:
                tokens.append(token)

    async def noop(*args):
        return None

    def provider(req):
        prompts.append(json.loads(req.content)["messages"][-1]["content"])
        return _sse(
            {"id": "chat", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "One"}}]},
            {"id": "chat", "choices": [{"index": 0, "delta": {"content": " two"}, "finish_reason": "stop"}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = _scope(claimed, http)
        graph = build_graph(model, "Help", [], {}, noop, InMemorySaver(), noop)
        config = {"configurable": {"thread_id": "native"}, "callbacks": [RecordTokens()]}
        chunks = [
            msg async for msg, meta in graph.astream(
                {"messages": [("user", "Hello")]}, config, stream_mode="messages"
            ) if isinstance(msg, AIMessageChunk) and msg.content
        ]
        assert [msg.content for msg in chunks] == ["One", " two"]
        assert tokens == ["One", " two"]
        assert "[Remaining budget:" in prompts[0]
        assert model.budget.calls_reserved == 1
        assert [type(m) for m in model.scope_middleware] == [
            ModelTelemetryMiddleware, ModelResilienceMiddleware, ModelRetryMiddleware, MediaHydrationMiddleware
        ]
        state = await graph.aget_state(config)
        assert {msg.id for msg in chunks} == {state.values["messages"][-1].id}


async def test_disclosed_mcp_schema_and_skill_prompt_are_metered(claimed):
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_graph import ignore_framework_receipt
    from test_deep_worker import instruction, reply

    from agentos.deep_graph import build_graph, wire_name
    from agentos.deep_model import wire_tokens
    from agentos.skill_backend import operation_slug

    store, run = claimed
    plugins = {
        f"mcp:catalog:lookup_{i}": {
            "server": "catalog",
            "description": f"Look up item {i}",
            "read_only": True,
            "parameters": {
                "type": "object",
                "properties": {"item": {"type": "string"}, "data": {"type": "string"}},
                "required": ["item"],
            },
        }
        for i in range(8)
    }
    run["tools"] = list(plugins)
    name = run["tools"][0]
    wire = wire_name(name)
    path = f"/mcp-tools/main/{operation_slug(wire)}/SKILL.md"
    replies = iter([
        instruction("read_file", {"file_path": path}, "unlock"),
        instruction(wire, {"item": "book", "data": "x" * 300}, "lookup"),
        {"content": "Found it."},
    ])
    sent = []
    calls = []

    def provider(request):
        sent.append(json.loads(request.content))
        return reply(next(replies))

    async def execute(tool, args, call_id, model_id):
        calls.append((tool, call_id, model_id))
        return {"ok": True}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        graph = build_graph(
            _scope(claimed, http), "Use the catalog", run["tools"], plugins,
            execute, InMemorySaver(), ignore_framework_receipt, system_tools=["read_file"],
        )
        await graph.ainvoke(
            {"messages": [("user", "Find a book")]}, {"configurable": {"thread_id": "catalog"}}
        )

    assert wire not in {tool["function"]["name"] for tool in sent[0]["tools"]}
    assert wire in {tool["function"]["name"] for tool in sent[1]["tools"]}
    with store.connection() as db:
        events = db.execute(
            """SELECT req.data AS request, res.data AS response FROM model_calls m
               JOIN run_events req ON req.run = m.run AND req.kind = 'model_request'
                 AND req.data->>'request_id' = m.id
               JOIN run_events res ON res.run = m.run AND res.kind = 'model_response'
                 AND res.data->>'call_id' = m.id
               WHERE m.run = %s ORDER BY m.seq""", (run["id"],)
        ).fetchall()
        first = db.execute(
            """SELECT input_delta FROM trace_payloads JOIN trace_spans USING (created, span_id, run)
               WHERE run = %s AND operation = 'chat' ORDER BY created LIMIT 1""", (run["id"],)
        ).fetchone()
    request = events[1]["request"]
    assert calls == [(name, "lookup", request["request_id"])]
    assert events[1]["response"]["requests"] == [{
        "name": name, "id": "lookup", "arguments": {"item": "book", "data": "<omitted[300 chars]>"},
    }]
    assert events[0]["request"]["tools"] == []
    assert request["tools"] == [name]
    assert "## Skills System" in str(first["input_delta"])
    assert request["estimated_input"] >= wire_tokens({
        "messages": sent[1]["messages"], "tools": sent[1]["tools"],
    })


async def test_graph_stream_downgrade_emits_one_checkpoint_message(claimed):
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_graph import ignore_framework_receipt
    from test_deep_worker import reply

    from agentos.deep_graph import build_graph

    attempts = []

    def provider(request):
        body = json.loads(request.content)
        attempts.append(body.get("stream", False))
        if len(attempts) == 1:
            return httpx.Response(400, json={"error": {"message": "stream not supported"}})
        return reply({"content": "Non-stream reply"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        graph = build_graph(
            _scope(claimed, http), "Help", [], {}, ignore_framework_receipt,
            InMemorySaver(), ignore_framework_receipt,
        )
        config = {"configurable": {"thread_id": "downgrade"}}
        messages = [
            (msg.id, msg.content) async for msg, _ in graph.astream(
                {"messages": [("user", "Hello")]}, config, stream_mode="messages"
            ) if isinstance(msg, AIMessage) and msg.content
        ]
        state = await graph.aget_state(config)
    assert attempts == [True, False]
    assert messages == [(state.values["messages"][-1].id, "Non-stream reply")]


@pytest.mark.parametrize("streaming", [True, False])
async def test_native_timeout_settings(streaming):
    from test_deep_worker import reply

    observed = []

    def provider(request):
        observed.append(request.extensions["timeout"])
        return reply({"content": "OK"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider), timeout=httpx.Timeout(150, connect=12)) as http:
        llm = AgentOSChatOpenAI.create(
            http=http, base_url="https://test.invalid/v1", api_key=None, model_name="test", streaming=streaming
        )
        await llm.ainvoke("Hi")
        assert observed == [http.timeout.as_dict()]
        assert llm.stream_chunk_timeout is None


async def test_route_downgrades_tool_choice_once_and_restores_budget(claimed):
    from test_deep_worker import instruction

    from agentos.deep_model import RunBudget

    store, run = claimed
    bodies = []

    def provider(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "tool_choice" in body:
            return httpx.Response(400, json={"error": {"message": "tool_choice not supported"}})
        name = body["tools"][0]["function"]["name"]
        return httpx.Response(200, json={
            "choices": [{"message": instruction(name, {"agent_id": "a"}, "select")}],
            "usage": {"prompt_tokens": 19, "completion_tokens": 5},
        })

    target = {"name": "Alice", "id": "a", "instructions": "Help", "tools": [], "version": 1}
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await ChatModel(http).route(store, run, "Hello", [target]) == target
    assert len(bodies) == 2 and "tool_choice" not in bodies[1]
    assert bodies[0]["tools"] == bodies[1]["tools"]
    budget = RunBudget.from_run(run, store)
    assert budget.calls_reserved == 2
    with store.connection() as db:
        settled = db.execute("SELECT input FROM model_calls WHERE run = %s", (run["id"],)).fetchone()
    assert budget.input_tokens_reserved == settled["input"]


@pytest.mark.parametrize("error", ["stream not supported", "upstream rejected message"])
async def test_stream_downgrade_drains_and_matches_parameter_only(claimed, monkeypatch, error):
    from test_deep_worker import reply

    from agentos.deep_model import FatalRunError, RunBudget

    store, run = claimed
    frames = []
    monkeypatch.setattr(store, "notify_live_trace", frames.append)
    attempts = []

    def provider(req):
        attempts.append(json.loads(req.content).get("stream", False))
        if len(attempts) == 1:
            return httpx.Response(400, json={"error": {"message": error}})
        return reply({"content": "OK"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = _scope(claimed, http)
        if error.startswith("upstream"):
            with pytest.raises(FatalRunError):
                await model.ainvoke("Hello")
            assert attempts == [True]
        else:
            assert (await model.ainvoke("Hello")).content == "OK"
            assert attempts == [True, False]
            assert RunBudget.from_run(run, store).input_tokens_reserved == model.budget.input_tokens_settled
    assert [f["kind"] for f in frames] == ["turn_start", "turn_end"]


@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupted_turn_closes_live_buffer_and_failure_span(claimed, monkeypatch, cancel):
    store, run = claimed
    frames = []
    monkeypatch.setattr(store, "notify_live_trace", frames.append)
    started = asyncio.Event()

    async def handler(request):
        started.set()
        await asyncio.Event().wait()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        model = _scope(claimed, http).for_scope("sub:general-purpose")
        if not cancel:
            def fail(*args, **kwargs):
                raise ValueError("bad model response")

            monkeypatch.setattr(AgentOSChatOpenAI, "_get_request_payload", fail)
        task = asyncio.create_task(model.ainvoke("Help"))
        if cancel:
            await asyncio.wait_for(started.wait(), 3)
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else ValueError):
            await task
    assert [f["kind"] for f in frames] == ["turn_start", "turn_end"]
    assert frames[-1]["status"] == "error"
    with store.connection() as db:
        row = db.execute("SELECT status FROM trace_spans WHERE run = %s AND operation = 'chat'", (run["id"],)).fetchone()
    assert row["status"] == "error"


async def test_json_object_response_uses_non_streaming_transport(claimed):
    requests = []

    def provider(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "json-1", "model": "test",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        result = await _scope(claimed, http).ainvoke("Return JSON", response_format={"type": "json_object"})
    assert result.content == "{}"
    assert len(requests) == 1 and not requests[0].get("stream")
    assert requests[0]["response_format"] == {"type": "json_object"}
