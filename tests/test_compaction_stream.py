"""Native compaction transport and admission, exercised through the metered model."""

import asyncio
import json
import time

import httpx
import pytest
import test_model_connections
from langchain_core.messages import ToolMessage
from test_native_history import OWNER, exchanges, graph_turn, make_model, setup_run

from agentos import deep_model

workspace = test_model_connections.workspace


def frame(delta, finish=None):
    choice = {"delta": delta, "finish_reason": finish}
    return b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n\n"


class SummaryStream(httpx.AsyncByteStream):
    def __init__(self, mode):
        self.mode = mode

    async def __aiter__(self):
        yield b": heartbeat\n\n"
        yield frame({"role": "assistant"})
        if self.mode in ("first", "blank"):
            while True:
                await asyncio.sleep(0.005)
                yield frame({"content": "" if self.mode == "first" else "  "})
        yield frame({"reasoning_content": "private thoughts"})
        if self.mode == "reasoning":
            for _ in range(6):
                await asyncio.sleep(0.015)
                yield frame({"reasoning_content": "continued"})
        yield frame({"content": "Private "})
        if self.mode == "cut":
            return
        if self.mode == "usage":
            yield frame({}, "stop")
            yield b'data: {"choices":[],"usage":{"prompt_tokens":77,"completion_tokens":8}}\n\n'
        if self.mode in ("stall", "usage"):
            while True:
                await asyncio.sleep(0.005)
                yield b': heartbeat\n\ndata: {"choices":[],"usage":{}}\n\n'
        if self.mode == "total":
            while True:
                await asyncio.sleep(0.005)
                yield frame({"content": "x"})
        yield frame({"content": "summary."}, "stop")
        yield b'data: {"choices":[],"usage":{"prompt_tokens":89,"completion_tokens":8}}\n\n'
        yield b"data: [DONE]\n\n"


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("reasoning", None),
        ("first", "model_first_data_timeout"),
        ("blank", "model_first_data_timeout"),
        ("usage", "model_stream_stalled"),
        ("stall", "model_stream_stalled"),
        ("total", "compaction_timeout"),
        ("cut", "model_stream_incomplete"),
        ("deadline", "compaction_timeout"),
    ],
)
async def test_summary_stream_deadlines_and_receipts(workspace, monkeypatch, mode, expected):
    store, thread, run = setup_run(workspace)
    monkeypatch.setattr(deep_model, "COMPACTION_FIRST_SECONDS", 0.06)
    monkeypatch.setattr(deep_model, "COMPACTION_STALL_SECONDS", 0.06)
    monkeypatch.setattr(deep_model, "COMPACTION_TOTAL_SECONDS", 0.15 if mode == "total" else 1.0)
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=SummaryStream("total" if mode == "deadline" else mode),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        if mode == "deadline":
            model.collection_deadline = time.time() + 0.12
        result = await asyncio.wait_for(
            model.summarize([ToolMessage("restricted", tool_call_id="a")]), 2
        )
    [request] = requests
    assert request["stream"] and request["stream_options"] == {"include_usage": True}
    assert "tools" not in request
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert "Private" not in str(events) and "private thoughts" not in str(events)
    if not expected:
        assert result == "Private summary."
        [receipt] = [e["data"] for e in events if e["kind"] == "model_response"]
        assert receipt["input"] == 89 and receipt["output"] == 8
        assert 0 <= receipt["first_output_ms"] < receipt["last_output_ms"]
        assert sum(e["kind"] == "compaction_semantic" for e in events) == 1
    else:
        assert not result and model._semantic_summary is None
        [failure] = [e["data"] for e in events if e["kind"] == "model_attempt_failed"]
        [fallback] = [e["data"] for e in events if e["kind"] == "compaction_degraded"]
        assert failure["error"] == fallback["error"] == expected
        assert failure["request_id"] == fallback["request_id"]
        assert ("first_output_ms" in failure) == (mode not in ("first", "blank"))
        assert not failure.get("input_rejected")
        if mode == "usage":
            [receipt] = [e["data"] for e in events if e["kind"] == "model_response"]
            assert receipt["input"] == 77 and receipt["output"] == 8
        else:
            assert not any(e["kind"] == "model_response" for e in events)
        if mode == "deadline":
            assert failure["duration_ms"] < 500


async def test_expired_collection_never_reserves_or_sends_summary(workspace):
    store, thread, run = setup_run(workspace)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail())) as http:
        model = make_model(http, store, run, 32_000)
        model.collection_deadline = time.time() - 1
        assert not await model.summarize([ToolMessage("restricted", tool_call_id="a")])
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert not any(e["kind"] == "model_request" for e in events)
    assert any(
        e["kind"] == "compaction_degraded" and e["data"]["error"] == "collection_deadline"
        for e in events
    )


async def test_graph_skips_summary_if_retained_tail_would_exhaust_budget(workspace):
    store, thread, run = setup_run(workspace)
    run["harness_limits"] = {"input_limit": 100_000}
    store.model_call(run, "prior", "primary", 65_000, 8)
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Done"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await graph_turn(make_model(http, store, run, 32_000), exchanges())
    [turn] = requests
    assert "max_tokens" not in turn and "/run_history/turn0" in str(turn)
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [skip] = [e["data"] for e in events if e["kind"] == "review_input_budget"]
    assert 0 < skip["estimated_input"] < 35_000 < skip["estimated_input"] + skip["followup_tokens"]
    assert all(
        e["data"].get("stage") != "compaction" for e in events if e["kind"] == "model_request"
    )


@pytest.mark.parametrize(
    "mode", ["malformed", "refusal", "filtered", "function", "known_json", "429"]
)
async def test_native_summary_transport_boundaries(workspace, mode):
    store, thread, run = setup_run(workspace)
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if mode == "429":
            return httpx.Response(429, request=request)
        if mode == "known_json":
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        event = {
            "malformed": b'data: {"choices":[null]}\n\n',
            "refusal": frame({"refusal": "rejected"}, "stop"),
            "filtered": frame({}, "content_filter"),
            "function": frame({"function_call": {"name": "hidden"}}, "stop"),
        }[mode]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=frame({"content": "Discard me"}) + event + b"data: [DONE]\n\n",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        model._streaming = mode != "known_json"
        result = await model.summarize([ToolMessage("restricted", tool_call_id="a")])
    [payload] = requests
    if mode == "known_json":
        assert result == "OK" and not payload["stream"] and "stream_options" not in payload
        return
    assert not result
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [failure] = [e["data"] for e in events if e["kind"] == "model_attempt_failed"]
    assert failure["input_rejected"] == (mode == "429")
    assert "Discard me" not in str(events)


async def test_known_nonstream_provider_uses_whole_deadline(workspace, monkeypatch):
    store, _, run = setup_run(workspace)
    monkeypatch.setattr(deep_model, "COMPACTION_FIRST_SECONDS", 0.005)

    async def respond(request):
        await asyncio.sleep(0.03)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        model._streaming = False
        assert await model.summarize([ToolMessage("input", tool_call_id="test")]) == "OK"


@pytest.mark.parametrize("wait_before", [True, False])
async def test_collection_expires_during_admission(workspace, monkeypatch, wait_before):
    store, thread, run = setup_run(workspace)
    request = deep_model.batch_budget.request

    def delayed(*args, **kwargs):
        if wait_before:
            model.collection_deadline = time.time() - 1
            kwargs["deadline"] = model.collection_deadline
        accepted = request(*args, **kwargs)
        if not wait_before:
            model.collection_deadline = time.time() - 1
        return accepted

    monkeypatch.setattr(deep_model.batch_budget, "request", delayed)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail())) as http:
        model = make_model(http, store, run, 32_000)
        assert not await model.summarize([ToolMessage("input", tool_call_id="test")])
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert any(
        e["kind"] == "compaction_degraded" and e["data"]["error"] == "collection_deadline"
        for e in events
    )
    assert sum(e["kind"] == "model_request" for e in events) == int(not wait_before)
    with store.connection() as db:
        assert deep_model.batch_budget.used_for_run(db, run) == 0


@pytest.mark.parametrize("expired", [True, False])
async def test_outer_cancellation_does_not_retry_or_hide_collection_timeout(workspace, expired):
    store, thread, run = setup_run(workspace)

    async def respond(request):
        if expired:
            model.collection_deadline = time.time() - 1
        raise asyncio.CancelledError

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        with pytest.raises(asyncio.CancelledError):
            await model.summarize([ToolMessage("input", tool_call_id="test")])
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [failure] = [e["data"] for e in events if e["kind"] == "model_attempt_failed"]
    assert failure["error"] == ("compaction_timeout" if expired else "compaction_interrupted")
    assert sum(e["kind"] == "compaction_degraded" for e in events) == int(expired)
