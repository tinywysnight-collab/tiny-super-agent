"""Pass 2 TDD verification for native AgentOSChatOpenAI, FatalRunError sibling cancellation, composable model middlewares, ScopeConfig, and zero-leak rubric verification."""

import asyncio
import json
import threading
import time
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphBubbleUp

from agentos.deep_graph import build_graph
from agentos.deep_model import BusinessToolError, FatalRunError
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def _sse(*chunks: dict[str, Any], done: bool = True) -> httpx.Response:
    lines = [f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks]
    if done:
        lines.append("data: [DONE]\n\n")
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream; charset=utf-8"},
        content="".join(lines).encode(),
    )


async def test_fatal_run_error_is_not_graph_bubble_up_and_cancels_parallel_siblings_immediately() -> None:
    assert not issubclass(FatalRunError, GraphBubbleUp)
    assert issubclass(FatalRunError, Exception)
    assert BusinessToolError is FatalRunError

    from test_deep_graph import ScriptModel

    sibling_started = asyncio.Event()
    sibling_cancelled = asyncio.Event()
    sibling_finished_uninterrupted = False

    plugin_defs: dict[str, dict[str, Any]] = {
        "fast_expire": {
            "description": "Fast tool hitting fatal run deadline",
            "read_only": True,
            "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
        },
        "long_sibling": {
            "description": "Slow parallel sibling that must cancel immediately",
            "read_only": True,
            "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
        },
    }

    async def execute(name: str, _args: dict[str, Any], _call_id: str, _model_id: str) -> object:
        nonlocal sibling_finished_uninterrupted
        if name == "fast_expire":
            await sibling_started.wait()
            await asyncio.sleep(0.05)
            raise FatalRunError("run_deadline")
        sibling_started.set()
        try:
            await asyncio.sleep(10.0)
            sibling_finished_uninterrupted = True
            return {"status": "late"}
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise

    async def noop_fw(*_args: Any) -> None:
        return None

    from langchain_core.tools import StructuredTool

    async def fast_tool() -> str:
        await sibling_started.wait()
        await asyncio.sleep(0.05)
        raise FatalRunError("superseded")

    async def slow_tool() -> str:
        nonlocal sibling_finished_uninterrupted
        sibling_started.set()
        try:
            await asyncio.sleep(10.0)
            sibling_finished_uninterrupted = True
            return "late"
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise

    extra_tools = [
        StructuredTool.from_function(
            coroutine=fast_tool,
            name="fast_sys_op",
            description="Fast op",
            args_schema={"type": "object", "properties": {}},
            infer_schema=False,
            metadata={"read_only": True, "framework": True, "self_receipted": True},
        ),
        StructuredTool.from_function(
            coroutine=slow_tool,
            name="slow_sys_op",
            description="Slow op",
            args_schema={"type": "object", "properties": {}},
            infer_schema=False,
            metadata={"read_only": True, "framework": True, "self_receipted": True},
        ),
    ]
    model_parallel = ScriptModel(
        responses=[
            AIMessage(
                id="turn-par-sys",
                content="",
                tool_calls=[
                    {"id": "c_fast", "name": "fast_sys_op", "args": {}},
                    {"id": "c_slow", "name": "slow_sys_op", "args": {}},
                ],
            ),
            AIMessage(content="Unreachable"),
        ]
    )
    graph = build_graph(
        model_parallel,
        "",
        [],
        plugin_defs,
        execute,
        InMemorySaver(),
        noop_fw,
        extra_system_tools=extra_tools,
    )
    started = time.monotonic()
    with pytest.raises(FatalRunError, match="superseded"):
        await graph.ainvoke(
            {"messages": [("user", "Run both in parallel")]},
            {"configurable": {"thread_id": "par-cancel"}},
        )
    elapsed = time.monotonic() - started
    assert elapsed < 1.5, f"Sibling was not cancelled promptly (took {elapsed:.2f}s)"
    assert sibling_cancelled.is_set()
    assert not sibling_finished_uninterrupted


async def test_agentos_chat_openai_wire_contract_keyless_mock_json_reasoning_and_cache_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos.deep_model import AgentOSChatOpenAI
    from agentos.model_stream import StreamFailure

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert issubclass(AgentOSChatOpenAI, ChatOpenAI)

    seen_headers: list[dict[str, str]] = []
    seen_bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.append({k.lower(): v for k, v in req.headers.items()})
        body = json.loads(req.content)
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            # Non-SSE application/json MockTransport response even though stream=True!
            return httpx.Response(
                200,
                json={
                    "id": "mock-json-1",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "reasoning_content": "think-turn-1",
                                "tool_calls": [
                                    {
                                        "id": "tc-1",
                                        "function": {
                                            "name": "lookup",
                                            "arguments": '{"q":"shanghai"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 25,
                        "completion_tokens": 8,
                        "prompt_cache_hit_tokens": 15,
                    },
                },
            )
        # Turn 2: real text/event-stream SSE with split reasoning & top-level cached_tokens
        return _sse(
            {
                "id": "sse-2",
                "model": "glm-5.4",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "reasoning_content": "part-A "},
                    }
                ],
            },
            {
                "id": "sse-2",
                "model": "glm-5.4",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"reasoning_content": "part-B", "content": "Shanghai is 22C."},
                    }
                ],
            },
            {
                "id": "sse-2",
                "model": "glm-5.4",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 40,
                    "completion_tokens": 10,
                    "cached_tokens": 20,
                },
            },
        )

    tool_schema = {
        "name": "lookup",
        "description": "Lookup city",
        "parameters": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"],
        },
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        llm = AgentOSChatOpenAI.create(
            http=http,
            base_url="http://keyless.local/v1",
            api_key=None,
            model_name="glm-5.4",
            context_window=65_536,
        )
        assert llm.use_responses_api is False
        assert llm.max_retries == 0
        assert llm.stream_usage is True
        assert llm.profile is not None and llm.profile["max_input_tokens"] == 65_536

        # Empty bind_tools([]) must omit tools and tool_choice
        empty_bound = llm.bind_tools([], tool_choice="any")
        assert "tools" not in getattr(empty_bound, "kwargs", {})
        assert "tool_choice" not in getattr(empty_bound, "kwargs", {})

        bound = llm.bind_tools([tool_schema])
        u1 = HumanMessage(content="Check Shanghai")
        ai1 = await bound.ainvoke([u1])
        assert "authorization" not in seen_headers[0]
        assert seen_bodies[0]["stream"] is True
        assert seen_bodies[0]["stream_options"] == {"include_usage": True}
        assert ai1.additional_kwargs.get("reasoning_content") == "think-turn-1"
        assert ai1.tool_calls[0]["name"] == "lookup"
        assert ai1.usage_metadata is not None
        assert ai1.usage_metadata["input_token_details"]["cache_read"] == 15

        ai2 = await bound.ainvoke(
            [u1, ai1, ToolMessage(content='{"temp":22}', tool_call_id="tc-1")]
        )
        assert seen_bodies[1]["messages"][1]["reasoning_content"] == "think-turn-1"
        assert ai2.additional_kwargs.get("reasoning_content") == "part-A part-B"
        assert ai2.content == "Shanghai is 22C."
        assert ai2.usage_metadata is not None
        assert ai2.usage_metadata["input_token_details"]["cache_read"] == 20

    # Premature EOF without finish_reason must raise StreamFailure("model_stream_incomplete")
    def incomplete_handler(_req: httpx.Request) -> httpx.Response:
        return _sse(
            {
                "id": "inc-1",
                "model": "glm-5.4",
                "choices": [{"index": 0, "delta": {"content": "cut off"}}],
            },
            done=False,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(incomplete_handler)) as http_inc:
        llm_inc = AgentOSChatOpenAI.create(
            http=http_inc,
            base_url="http://keyless.local/v1",
            api_key="",
            model_name="glm-5.4",
        )
        with pytest.raises(StreamFailure, match="model_stream_incomplete"):
            await llm_inc.ainvoke([HumanMessage(content="hi")])


@pytest.mark.parametrize(
    ("streaming", "compressed", "native_sse"),
    [
        (False, False, False),
        (False, True, False),
        (True, False, False),
        (True, True, False),
        (True, True, True),
    ],
)
async def test_agentos_chat_openai_gzip_and_plain_json_and_sse_matrix(
    monkeypatch: pytest.MonkeyPatch,
    streaming: bool,
    compressed: bool,
    native_sse: bool,
) -> None:
    import gzip

    from agentos.deep_model import AgentOSChatOpenAI

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    request_count = 0

    class _RawBytesStream(httpx.AsyncByteStream):
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        async def __aiter__(self):
            yield self._payload

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if native_sse:
            frames = [
                {
                    "id": "sse-gz-1",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": "READY",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "tc-gz-1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup",
                                            "arguments": '{"q":"shanghai"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                },
                {
                    "id": "sse-gz-1",
                    "model": "glm-5.4",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 3,
                        "cached_tokens": 5,
                    },
                },
            ]
            raw_bytes = (
                "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"
            ).encode("utf-8")
            ctype = "text/event-stream; charset=utf-8"
        else:
            raw_bytes = json.dumps(
                {
                    "id": "json-gz-1",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "READY",
                                "tool_calls": [
                                    {
                                        "id": "tc-gz-1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup",
                                            "arguments": '{"q":"shanghai"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 3,
                        "cached_tokens": 5,
                    },
                }
            ).encode("utf-8")
            ctype = "application/json"

        wire = gzip.compress(raw_bytes) if compressed else raw_bytes
        headers = {"Content-Type": ctype}
        if compressed:
            headers["Content-Encoding"] = "gzip"
        return httpx.Response(200, headers=headers, stream=_RawBytesStream(wire))

    tool_schema = {
        "name": "lookup",
        "description": "Lookup city",
        "parameters": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"],
        },
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        llm = AgentOSChatOpenAI.create(
            http=http,
            base_url="http://keyless.local/v1",
            api_key=None,
            model_name="glm-5.4",
            streaming=streaming,
        )
        ai = await llm.bind_tools([tool_schema]).ainvoke([HumanMessage(content="ping")])

    assert request_count == 1
    assert ai.content == "READY"
    assert len(ai.tool_calls) == 1
    assert ai.tool_calls[0]["id"] == "tc-gz-1"
    assert ai.tool_calls[0]["name"] == "lookup"
    assert ai.tool_calls[0]["args"] == {"q": "shanghai"}
    assert ai.usage_metadata is not None
    assert ai.usage_metadata["input_tokens"] == 12
    assert ai.usage_metadata["output_tokens"] == 3
    assert ai.usage_metadata["input_token_details"]["cache_read"] == 5


async def test_distinct_subagent_and_grader_model_scopes(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="test", default_model="glm-5.4"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(
        owner,
        "Run two parallel helpers.\n/verify Confirm both helper outputs appear.",
        "scope-attr-1",
        agent="general",
    )

    def transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        sys_msg = payload["messages"][0]["content"]
        if sys_msg.startswith("You are a grader."):
            return _sse(
                {
                    "id": "g-1",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "gv-1",
                                        "type": "function",
                                        "function": {
                                            "name": "GraderResponse",
                                            "arguments": json.dumps(
                                                {
                                                    "result": "satisfied",
                                                    "explanation": "Both outputs verified.",
                                                    "criteria": [
                                                        {"name": "Both helpers present", "passed": True}
                                                    ],
                                                }
                                            ),
                                        },
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "id": "g-1",
                    "model": "glm-5.4",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 12},
                },
            )
        offered = {t["function"]["name"] for t in payload.get("tools", [])}
        if "task" in offered:
            has_tool_results = any(m["role"] == "tool" for m in payload["messages"])
            if not has_tool_results:
                return httpx.Response(
                    200,
                    json={
                        "id": "parent-1",
                        "model": "glm-5.4",
                        "choices": [
                            {
                                "message": {
                                    "tool_calls": [
                                        {
                                            "id": "sub_a",
                                            "function": {
                                                "name": "task",
                                                "arguments": json.dumps(
                                                    {
                                                        "description": "Helper A",
                                                        "subagent_type": "general-purpose",
                                                    }
                                                ),
                                            },
                                        },
                                        {
                                            "id": "sub_b",
                                            "function": {
                                                "name": "task",
                                                "arguments": json.dumps(
                                                    {
                                                        "description": "Helper B",
                                                        "subagent_type": "general-purpose",
                                                    }
                                                ),
                                            },
                                        },
                                    ]
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "parent-2",
                    "model": "glm-5.4",
                    "choices": [{"message": {"content": "Synthesized A and B."}}],
                    "usage": {"prompt_tokens": 35, "completion_tokens": 6},
                },
            )
        # Child general-purpose scope (no `task` offered!)
        return httpx.Response(
            200,
            json={
                "id": "child-turn",
                "model": "glm-5.4",
                "choices": [{"message": {"content": "Helper finished."}}],
                "usage": {"prompt_tokens": 15, "completion_tokens": 5},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), lambda *_a: {}).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "completed"
    traces = store.thread_traces(owner, task["thread_id"])
    spans = traces["runs"][0]["current_attempt"]["spans"]
    chat_stages = [s["stage"] for s in spans if s["operation"] == "chat"]
    assert chat_stages.count("agent") == 2
    assert chat_stages.count("sub:general-purpose") == 2
    assert chat_stages.count("grader") == 1


async def test_scope_config_supplement_separation_eviction_guard_and_zero_verify_thread_leak(
    pg_dsn: str,
) -> None:
    from agentos.deep_graph import (
        MeteredFilesystemMiddleware,
        ScopeConfig,
        SupplementDeliveryMiddleware,
        build_scope_middleware,
    )

    assert ScopeConfig is not None and callable(build_scope_middleware)
    supp_mw = SupplementDeliveryMiddleware(())
    assert supp_mw.name != "PatchToolCallsMiddleware"

    # human_message_token_limit_before_evict must be None when read_file is disabled
    from deepagents.backends import StateBackend

    async def noop_receipt(*_a: Any) -> None:
        return None

    fs_no_read = MeteredFilesystemMiddleware(
        StateBackend(),
        noop_receipt,
        None,
        allowed_system_tools=frozenset({"ls"}),
    )
    assert fs_no_read._human_message_token_limit_before_evict is None

    fs_with_read = MeteredFilesystemMiddleware(
        StateBackend(),
        noop_receipt,
        None,
        allowed_system_tools=frozenset({"ls", "read_file"}),
    )
    assert fs_with_read._human_message_token_limit_before_evict == 50000

    # Five consecutive /verify tasks calling glob/read_file must leak zero deepagents-glob threads
    store = Store(Settings(pg_dsn, password="test", default_model="glm-5.4"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    grader_step = 0

    def verify_transport(req: httpx.Request) -> httpx.Response:
        nonlocal grader_step
        payload = json.loads(req.content)
        if payload["messages"][0]["content"].startswith("You are a grader."):
            has_tool_msg = any(m["role"] == "tool" for m in payload["messages"])
            if not has_tool_msg:
                grader_step += 1
                return httpx.Response(
                    200,
                    json={
                        "id": f"gg-{grader_step}",
                        "model": "glm-5.4",
                        "choices": [
                            {
                                "message": {
                                    "tool_calls": [
                                        {
                                            "id": f"glob_{grader_step}",
                                            "function": {
                                                "name": "glob",
                                                "arguments": json.dumps({"pattern": "**/*.json"}),
                                            },
                                        }
                                    ]
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 6},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": f"gv-{grader_step}",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": f"verdict_{grader_step}",
                                        "function": {
                                            "name": "GraderResponse",
                                            "arguments": json.dumps(
                                                {
                                                    "result": "satisfied",
                                                    "explanation": "Checked receipts.",
                                                    "criteria": [
                                                        {"name": "Receipts match", "passed": True}
                                                    ],
                                                }
                                            ),
                                        },
                                    }
                                ]
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 8},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "ans",
                "model": "glm-5.4",
                "choices": [{"message": {"content": "Verified answer 42."}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
        )

    def count_glob_threads() -> int:
        return sum(1 for t in threading.enumerate() if "deepagents-glob" in t.name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(verify_transport)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        # Warm up 1 graded run so the single cached read-only pool initializes if needed
        t0 = store.enqueue(owner, "Task 0\n/verify Confirm numbers.", "vf-0", agent="general")
        assert await worker.once()
        assert store.thread(owner, t0["thread_id"])["status"] == "completed"
        baseline_threads = count_glob_threads()

        for i in range(1, 6):
            ti = store.enqueue(
                owner, f"Task {i}\n/verify Confirm numbers.", f"vf-{i}", agent="general"
            )
            assert await worker.once()
            assert store.thread(owner, ti["thread_id"])["status"] == "completed"

        after_threads = count_glob_threads()
        assert after_threads <= baseline_threads


async def test_agentos_chat_openai_stall_timers_redaction_and_zero_alist_rerun(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import AsyncIterator

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from agentos.deep_model import AgentOSChatOpenAI
    from agentos.model_stream import StreamFailure

    # 1) TTFT timeout -> model_first_data_timeout
    class SlowFirstStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            await asyncio.sleep(0.3)
            yield b"data: [DONE]\n\n"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=SlowFirstStream(),
            )
        )
    ) as http:
        llm_ttft = AgentOSChatOpenAI.create(
            http=http,
            base_url="https://api.example.com/v1",
            api_key="k",
            model_name="glm-5.4",
            first_seconds=0.05,
            stall_seconds=0.5,
        )
        with pytest.raises(StreamFailure, match="model_first_data_timeout"):
            await llm_ttft.ainvoke([HumanMessage(content="Hi")])

    # 2) Inter-token stall ignoring whitespace-only deltas -> model_stream_stalled
    class WhitespaceStallStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            first = {
                "id": "st-1",
                "model": "glm-5.4",
                "choices": [{"index": 0, "delta": {"content": "Hello"}}],
            }
            ws = {
                "id": "st-1",
                "model": "glm-5.4",
                "choices": [{"index": 0, "delta": {"content": "   "}}],
            }
            yield f"data: {json.dumps(first)}\n\n".encode()
            await asyncio.sleep(0.05)
            yield f"data: {json.dumps(ws)}\n\n".encode()
            await asyncio.sleep(0.12)
            yield b"data: [DONE]\n\n"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=WhitespaceStallStream(),
            )
        )
    ) as http:
        llm_stall = AgentOSChatOpenAI.create(
            http=http,
            base_url="https://api.example.com/v1",
            api_key="k",
            model_name="glm-5.4",
            first_seconds=0.5,
            stall_seconds=0.09,
        )
        with pytest.raises(StreamFailure, match="model_stream_stalled"):
            await llm_stall.ainvoke([HumanMessage(content="Hi")])

    # 3) Split-secret redaction across SSE chunks + checkpoint rerun invokes zero `saver.alist()` calls
    store = Store(Settings(pg_dsn, password="test", default_model="glm-5.4"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    alist_called = 0
    orig_alist = AsyncPostgresSaver.alist

    def spy_alist(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal alist_called
        alist_called += 1
        return orig_alist(self, *args, **kwargs)

    monkeypatch.setattr(AsyncPostgresSaver, "alist", spy_alist)

    task = store.enqueue(owner, "Stream secret then fail then rerun", "rerun-no-alist", agent="general")
    attempt_no = 0

    def rerun_transport(_req: httpx.Request) -> httpx.Response:
        nonlocal attempt_no
        attempt_no += 1
        if attempt_no <= 3:
            return httpx.Response(503, json={"error": "upstream unavailable"})
        # Rerun streams a split bearer token across two SSE chunks
        return _sse(
            {
                "id": "sec-1",
                "model": "glm-5.4",
                "choices": [{"index": 0, "delta": {"content": "Header Authorization: Bea"}}],
            },
            {
                "id": "sec-1",
                "model": "glm-5.4",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": "rer supersecretvalue123456 end"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            },
        )

    emitted_frames: list[dict[str, Any]] = []
    orig_notify = store.notify_live_trace

    def spy_notify(frame: dict[str, Any]) -> None:
        emitted_frames.append(dict(frame))
        orig_notify(frame)

    monkeypatch.setattr(store, "notify_live_trace", spy_notify)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rerun_transport)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker.once()
        d_failed = store.thread(owner, task["thread_id"])
        assert d_failed["status"] == "failed"
        store.rerun(owner, task["id"], "rerun-req-1")
        assert await worker.once()

    assert alist_called == 0
    content_deltas = [
        str(f.get("delta") or "") for f in emitted_frames if f.get("kind") == "content_delta"
    ]
    assert content_deltas
    joined_deltas = "".join(content_deltas)
    assert "supersecretvalue123456" not in joined_deltas
    assert "[REDACTED]" in joined_deltas
