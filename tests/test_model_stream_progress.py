"""Shared progress, response assembly and partial billing for Chat Completions."""

import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest

from agentos import model_stream


def frame(delta, finish=None):
    choice = {"index": 0, "delta": delta, "finish_reason": finish}
    return b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n\n"


SSE = {"content-type": "text/event-stream"}


async def test_interleaved_function_deltas_progress_and_assemble_complete_calls():
    frames = [
        b": heartbeat\n\n",
        frame({"role": "assistant"}),
        frame({"reasoning_content": "private"}),
        frame({"tool_calls": [{"index": 1, "id": "b", "type": "function"}]}),
        frame({"tool_calls": [{"index": 1, "function": {"name": "de"}}]}),
        frame({"tool_calls": [{"index": 0, "id": "a", "function": {"name": "list"}}]}),
        frame({"tool_calls": [{"index": 1, "function": {"name": "tails"}}]}),
        frame({"tool_calls": [{"index": 1, "function": {"arguments": '{"n":'}}]}),
        frame({"tool_calls": [{"index": 1, "function": {"arguments": " "}}]}),
        frame({"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}),
        frame({"tool_calls": [{"index": 1, "function": {"arguments": "1}"}}]}),
        frame({}, "tool_calls"),
        b'data: {"choices":[],"usage":{"completion_tokens":7}}\n\ndata: [DONE]\n\n',
    ]
    response = httpx.Response(200, headers=SSE, content=b"".join(frames))
    progress = Mock()
    timing = {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as http:
        data = await model_stream.completion(
            http, "https://fixture", {}, {"stream": True}, timing, on_progress=progress
        )
    assert progress.call_count == 7
    [choice] = data["choices"]
    assert choice["index"] == 0 and choice["finish_reason"] == "tool_calls"
    message = choice["message"]
    assert message["role"] == "assistant"
    assert message["reasoning_content"] == "private" and "private" not in str(timing)
    assert message["tool_calls"] == [
        {"type": "function", "id": "a", "function": {"name": "list", "arguments": "{}"}},
        {"type": "function", "id": "b", "function": {"name": "details", "arguments": '{"n": 1}'}},
    ]


@pytest.mark.parametrize(
    "fragment,expected",
    [
        ({"id": "a", "type": "function"}, "model_first_data_timeout"),
        ({"function": {"name": "", "arguments": "  "}}, "model_first_data_timeout"),
        ({"function": {"name": "list"}}, "model_stream_stalled"),
        ({"function": {"arguments": "{"}}, "model_stream_stalled"),
    ],
)
async def test_deadline_and_partial_usage_do_not_publish_incomplete_calls(fragment, expected):
    class PausedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield frame({"tool_calls": [fragment]})
            yield b'data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":3}}\n\n'
            while True:
                await asyncio.sleep(0.005)
                yield b": heartbeat\n\ndata:   \n\n"

    response = httpx.Response(200, headers=SSE, stream=PausedStream())
    timing, receipt = {}, {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as http:
        with pytest.raises(model_stream.StreamFailure, match=expected) as failed:
            await asyncio.wait_for(
                model_stream.timed_completion(
                    http, "https://fixture", {}, {"stream": True}, timing,
                    stream_receipt=receipt, first_seconds=0.05, stall_seconds=0.05,
                ),
                1,
            )
    assert receipt == {"usage": {"prompt_tokens": 42, "completion_tokens": 3}}
    assert failed.value.retryable is True
    assert ("first_output_ms" in timing) == (expected == "model_stream_stalled")
    assert "first_reasoning_ms" not in timing and "first_content_ms" not in timing
    store = Mock()
    actual = {"model": "test"}
    await model_stream.record_usage(store, actual, "req", receipt, timing, stage="verification")
    store.model_call.assert_called_once_with(
        actual, "req", "test", 42, 3, None, {"stage": "verification", **timing}
    )


async def test_usage_in_an_interrupted_frame_survives_without_provider_details():
    error = {"error": {"message": "private"}, "usage": {"completion_tokens": 2}}
    body = frame({"content": "unpublished"}) + f"data: {json.dumps(error)}\n\n".encode()
    response = httpx.Response(200, headers=SSE, content=body)
    timing, receipt = {}, {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as http:
        with pytest.raises(model_stream.StreamFailure, match="model_stream_interrupted"):
            await model_stream.completion(
                http, "https://fixture", {}, {"stream": True}, timing, stream_receipt=receipt
            )
    assert receipt == {"usage": {"completion_tokens": 2}}
    assert "private" not in str(timing) and "unpublished" not in str(timing)


async def test_transport_never_follows_redirects_even_if_client_allows_them():
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(307, headers={"Location": "https://elsewhere/"})
        return httpx.Response(200, json={"choices": []})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as http:
        with pytest.raises(httpx.HTTPStatusError):
            await model_stream.completion(http, "https://fixture/", {}, {"stream": True}, {})
    assert calls == ["https://fixture/"]
