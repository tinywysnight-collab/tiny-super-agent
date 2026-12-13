"""Collection retries must only replay a private, unfinished model decision."""

import asyncio
import json
import time
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import HumanMessage
from test_deep_worker import instruction
from test_harness_model_policy import OWNER, reply
from test_model_stream_progress import SSE, frame
from test_streaming_verification import part, stream

from agentos import batch_budget, model_recovery, model_stream
from agentos.deep_model import BusinessToolError, MeteredChatModel, reserved_summary
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.raw_requests


class Interrupted(httpx.AsyncByteStream):
    def __init__(self, data, error=httpx.ReadTimeout):
        self.data, self.error = data, error

    async def __aiter__(self):
        yield self.data
        if self.error:
            raise self.error("synthetic interruption")


def stall(delta, usage=None, finish=None, error=httpx.ReadTimeout):
    data = frame(delta, finish)
    if usage:
        data += b"data: " + json.dumps({"choices": [], "usage": usage}).encode() + b"\n\n"
    return httpx.Response(200, headers=SSE, stream=Interrupted(data, error))


@pytest.fixture
def task(tmp_path, monkeypatch):
    store = Store(Settings(tmp_path / "task.sqlite", password="test", native_harness=True))
    store.initialize()
    thread = store.enqueue(OWNER, "Find East", "request", agent="general")["thread_id"]
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0)
    return store, thread


async def execute(task, *responses):
    store, thread = task
    sent = []

    def respond(req):
        sent.append(json.loads(req.content))
        return responses[len(sent) - 1]

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, thread)
    return sent, detail, detail["execution_log"][0]["events"]


def entries(events, kind):
    return [e["data"] for e in events if e["kind"] == kind]


@pytest.mark.parametrize("field", [None, "content", "reasoning_content"])
async def test_native_stream_idle_timer_retries_without_publishing_buffers(task, monkeypatch, field):
    monkeypatch.setattr(model_stream, "STREAM_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.05)
    sent, detail, events = await execute(
        task,
        stream(
            part({field: "PRIVATE"} if field else {"role": "assistant"}),
            b": ping\n\n", {"choices": [], "usage": {"prompt_tokens": 21, "completion_tokens": 3}},
            part({"content": " "}), 0.2, part({"content": "Too late"}, "stop"),
        ),
        reply({"content": "Done"}, 40, 3),
    )
    assert len(sent) == 2 and detail["status"] == "completed"
    assert "PRIVATE" not in json.dumps([detail, sent])
    [failed] = entries(events, "model_attempt_failed")
    assert failed["error"] == ("model_stream_stalled" if field else "model_first_data_timeout")
    assert ("first_reasoning_ms" in failed) is (field == "reasoning_content")
    assert ("first_content_ms" in failed) is (field == "content")
    receipt, buffered = entries(events, "model_response")
    assert receipt["input"] == 21 and receipt["output"] == 3
    assert receipt["call_id"] == failed["request_id"]
    assert "first_content_ms" not in buffered and "first_reasoning_ms" not in buffered


async def test_native_stream_records_interleaved_channel_timings(task, monkeypatch):
    clock = Mock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr(model_stream, "time", clock)

    class Interleaved(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield frame({"reasoning_content": "PRIVATE"})
            clock.monotonic.return_value = 100
            yield frame({"content": "Hi"})
            clock.monotonic.return_value = 200
            yield frame({"reasoning_content": "PRIVATE"})
            clock.monotonic.return_value = 301
            yield frame({"content": "!"}, "stop")

    _, detail, events = await execute(task, httpx.Response(200, headers=SSE, stream=Interleaved()))
    [request] = entries(events, "model_request")
    assert request["first_output_seconds"] == 60 and request["stall_seconds"] == 120
    [receipt] = entries(events, "model_response")
    assert receipt["first_output_ms"] == receipt["first_reasoning_ms"] == 0
    assert receipt["first_content_ms"] == 100_000 and receipt["last_reasoning_ms"] == 200_000
    assert receipt["last_content_ms"] == receipt["last_output_ms"] == receipt["duration_ms"] == 301_000
    assert "PRIVATE" not in json.dumps(detail)


async def test_native_stream_refreshes_the_idle_deadline(task, monkeypatch):
    monkeypatch.setattr(model_stream, "STREAM_FIRST_SECONDS", 0.08)
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.08)
    sent, detail, events = await execute(
        task, stream(*[part({"reasoning_content": "PRIVATE"}), 0.02] * 7,
                     part({"content": "Done"}, "stop")),
    )
    assert len(sent) == 1 and detail["status"] == "completed"
    assert not entries(events, "model_attempt_failed")


@pytest.mark.parametrize("expired", [False, True])
async def test_native_stream_cancellation_records_usage_and_propagates(task, expired):
    store, thread = task

    def respond(req):
        if expired:
            model.collection_deadline = time.time() + 0.04
            outer.reschedule(asyncio.get_running_loop().time() + 0.04)
            return stream(part({"reasoning_content": "PRIVATE"}),
                          {"choices": [], "usage": {"prompt_tokens": 21}}, 0.2)
        return stall({"reasoning_content": "PRIVATE"}, {"prompt_tokens": 21},
                     error=asyncio.CancelledError)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = MeteredChatModel(http=http, model_name="test", api_key=None,
                                 base_url="https://test", store=store, run=store.claim())
        with pytest.raises(TimeoutError if expired else asyncio.CancelledError):
            async with asyncio.timeout(None) as outer:
                await model._complete_turn([HumanMessage("Find East")], {}, [])
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [failed] = entries(events, "model_attempt_failed")
    [receipt] = entries(events, "model_response")
    assert failed["error"] == ("collection_deadline" if expired else "model_stream_interrupted")
    assert receipt["input"] == 21 and receipt["call_id"] == failed["request_id"]
    assert 0 <= failed["first_reasoning_ms"] <= failed["duration_ms"]
    assert "PRIVATE" not in json.dumps(events)


@pytest.mark.parametrize("field", ["content", "reasoning_content"])
@pytest.mark.parametrize("usage", [
    None, {"completion_tokens": 7},
    {"prompt_tokens": 123, "completion_tokens": 7, "prompt_tokens_details": {"cached_tokens": 30}},
])
async def test_replace_buffered_output_and_charge_each_attempt_once(task, field, usage):
    sent, detail, events = await execute(
        task, stall({field: "DISCARD-ME"}, usage), reply({"content": "East total 6."}, 40, 3)
    )
    assert len(sent) == 2 and detail["status"] == "completed"
    assert "DISCARD-ME" not in json.dumps([sent, detail])
    assert sent[0]["messages"][:-1] == sent[1]["messages"][:-1]
    assert sent[0]["tools"] == sent[1]["tools"]
    first, retry = entries(events, "model_request")
    [failure] = entries(events, "model_attempt_failed")
    assert failure["error"] == "model_stream_stalled" and failure["received_output"]
    assert failure["request_id"] == first["request_id"] != retry["request_id"]
    assert retry["retry_for"] == first["request_id"]
    assert [first["attempt"], retry["attempt"]] == [1, 2]
    receipts = entries(events, "model_response")
    assert [r["call_id"] for r in receipts] == [
        e["request_id"] for e in ([first, retry] if usage else [retry])
    ]
    if usage:
        assert receipts[0]["output"] == 7 and receipts[0]["input"] == usage.get("prompt_tokens")
        assert "action" not in receipts[0] and receipts[0]["stage"] == "agent"
    assert receipts[-1]["action"] == "finish"
    spent = (usage or {}).get("prompt_tokens", first["estimated_input"])
    assert f"input {1_500_000 - spent:,}" in sent[1]["messages"][-1]["content"]
    with task[0].connection() as db:
        run = detail["execution_log"][0]["run"]
        assert batch_budget.used_for_run(db, {"id": run}) == spent + 40
        cached = db.execute("SELECT cached_input FROM model_calls WHERE id=?",
                            (first["request_id"],)).fetchone()
        if usage and "prompt_tokens" in usage:
            assert cached[0] == 30


@pytest.mark.parametrize("complete_args", [True, False])
async def test_only_finished_tools_are_dispatched_and_previous_results_stay_paired(task, complete_args):
    write = instruction("write_file", {"file_path": "/east", "content": "6"}, "write")
    discarded = instruction("write_file", {"file_path": "/bad", "content": "DISCARD-ME"}, "stale")
    if not complete_args:
        discarded["tool_calls"][0]["function"]["arguments"] = '{"file_path":'
    read = instruction("read_file", {"file_path": "/east"}, "read")
    sent, detail, events = await execute(
        task, reply(write, 15, 1), stall(discarded), reply(read, 20, 2),
        reply({"content": "East total 6."}, 40, 3)
    )
    assert len(sent) == 4 and detail["status"] == "completed"
    assert "DISCARD-ME" not in json.dumps([sent, detail])
    assert [d["name"] for d in entries(events, "tool_result")] == ["write_file", "read_file"]
    assert sent[1]["messages"][:-1] == sent[2]["messages"][:-1]
    assert [m.get("tool_call_id") for m in sent[2]["messages"] if m["role"] == "tool"] == ["write"]
    assert [m["attempt"] for m in entries(events, "model_request")] == [1, 1, 2, 1]


@pytest.mark.parametrize("expired", [False, True])
async def test_compatibility_downgrade_cannot_extend_stall_recovery(task, monkeypatch, expired):
    store, thread = task
    calls = []

    def respond(request):
        calls.append(request)
        if len(calls) < (2 if expired else 3):
            return stall({"content": "buffered"})
        if expired:
            monkeypatch.setattr(model_recovery, "RETRY_SECONDS", 0)
        return httpx.Response(400, json={"error": "stream unsupported"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    assert len(calls) == (2 if expired else 3)
    assert store.thread(OWNER, thread)["status"] == "failed"


async def test_retry_window_is_rechecked_after_logging_the_failure(task, monkeypatch):
    store, _ = task
    trace = store.trace

    def delayed(run, kind, data):
        trace(run, kind, data)
        if kind == "model_attempt_failed":
            monkeypatch.setattr(model_recovery, "RETRY_SECONDS", 0)

    monkeypatch.setattr(store, "trace", delayed)
    sent, detail, events = await execute(
        task, stall({"content": "unfinished"}), reply({"content": "Too late"}, 40, 3)
    )
    assert len(sent) == len(entries(events, "model_request")) == 1
    assert detail["status"] == "failed"


async def test_prompt_only_json_downgrade_keeps_the_structured_request_boundary(task):
    store, _ = task
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return httpx.Response(400, json={"error": "response_format unsupported"})
        if len(calls) in (2, 3):
            return stall({"content": "unfinished"})
        return reply({"content": "Ready"}, 40, 3)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = MeteredChatModel(http=http, model_name="test", api_key=None,
                                 base_url="https://test", store=store, run=store.claim())
        with pytest.raises(BusinessToolError, match="model_stream_stalled"):
            await model.json_reply([HumanMessage("Give JSON")])
        assert len(calls) == 2 and "response_format" not in calls[1]
        assert (await model.ainvoke([HumanMessage("Find East")])).text == "Ready"
        assert len(calls) == 4


@pytest.mark.parametrize("case", [
    "refusal", "filtered", "stop", "length", "malformed", "legacy_call",
    "negative_index", "wrong_type",
    "eof", "disconnect", "json", "cancelled", "reserved", "structured",
])
async def test_partial_stream_retry_exclusions(task, case):
    store, _ = task
    run = store.claim()
    delta = {"content": "DISCARD-ME"}
    if case in ("refusal", "malformed", "legacy_call"):
        delta[{"refusal": "refusal", "malformed": "tool_calls",
               "legacy_call": "function_call"}[case]] = "unsupported"
    if case in ("negative_index", "wrong_type"):
        delta["tool_calls"] = [{"index": -1} if case == "negative_index" else {"type": "unknown"}]
    finish = {"filtered": "content_filter", "stop": "stop", "length": "length"}.get(case)
    error = {"eof": None, "disconnect": httpx.RemoteProtocolError,
             "cancelled": asyncio.CancelledError}.get(case, httpx.ReadTimeout)
    result = stall(delta, finish=finish, error=error)
    if case == "json":
        result = httpx.Response(200, stream=Interrupted(b'{"choices":'))
    calls = []

    def respond(req):
        calls.append(req)
        return result if len(calls) == 1 else reply({"content": "unexpected"}, 4, 1)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = MeteredChatModel(http=http, model_name=run["model"], api_key=None,
                                 base_url="https://test", store=store, run=run)
        with pytest.raises(asyncio.CancelledError if case == "cancelled" else BusinessToolError):
            if case == "cancelled":
                await model._complete_turn([HumanMessage("Find East")], {}, [])
            elif case == "reserved":
                with reserved_summary():
                    await model.ainvoke([HumanMessage("Finish")])
            else:
                options = {"response_format": {"type": "json_object"}} if case == "structured" else {}
                await model.ainvoke([HumanMessage("Find East")], **options)
    assert len(calls) == 1
