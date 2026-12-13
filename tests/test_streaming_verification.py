"""Native grading consumes complete responses while its upstream connection streams."""

import asyncio
import json
import time

import httpx
import pytest
from test_answer_verification import decisions, execute, grader, setup
from test_deep_worker import reply
from test_large_answer_verification import ANSWER, CHECK, GRADER_TOOLS, evaluate, file_calls, source
from test_native_revision import DRAFT, FIXED, scripted, start
from test_native_revision import grader as task_grader
from test_workspace_delegation_graph import OWNER

from agentos import answer_verification as verification
from agentos import model_stream
from agentos.runtime import ChatModel

pytestmark = pytest.mark.raw_requests


class Frames(httpx.AsyncByteStream):
    def __init__(self, frames):
        self.frames = frames

    async def __aiter__(self):
        for frame in self.frames:
            if isinstance(frame, float):
                await asyncio.sleep(frame)
            elif isinstance(frame, bytes):
                yield frame
            else:
                yield ("data: " + json.dumps(frame) + "\n\n").encode()


def stream(*frames):
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Frames(frames))


def part(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def streamed(response, finish="tool_calls", **extra):
    data = response.json()
    [call] = data["choices"][0]["message"]["tool_calls"]
    name, args = (call["function"][key] for key in ("name", "arguments"))
    return stream(
        part({"role": "assistant", "reasoning_content": "PRIVATE thought", **extra}),
        part({"tool_calls": [{"index": 0, "type": "function", "id": call["id"],
                              "function": {"name": name[:3], "arguments": args[:5]}}]}),
        part({"tool_calls": [{"index": 0, "function": {"name": name[3:], "arguments": args[5:]}}]}),
        part({}, finish), {"choices": [], "usage": data["usage"]}, b"data: [DONE]\n\n",
    )


def events(store, run, kind):
    return [e["data"] for e in store.thread(OWNER, run["thread_id"])["execution_log"][-1]["events"]
            if e["kind"] == kind]


async def test_streamed_search_and_verdict_use_native_grading_and_one_receipt_each(tmp_path):
    store, run = source(tmp_path)
    sent, result = await evaluate(store, run, streamed(file_calls(CHECK)), streamed(grader()))
    assert result["status"] == "passed" and result["checked_references"] == [1]
    assert len(sent) == result["attempts"] == 2
    assert all(req["stream"] and req["stream_options"] == {"include_usage": True} for req in sent)
    for req in sent:
        assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"}.intersection(req)
        assert "[Stream: first output 60s | idle 120s]" in req["messages"][-1]["content"]
    assert [m["role"] for m in sent[1]["messages"][-3:]] == ["assistant", "tool", "user"]
    assert sent[1]["messages"][-3]["reasoning_content"] == "PRIVATE thought"
    assert all({t["function"]["name"] for t in req["tools"]} == GRADER_TOOLS for req in sent)
    assert sent[1]["messages"][-2]["tool_call_id"] == "q"
    assert "[Context:" in sent[1]["messages"][-1]["content"]
    assert '["Fulfillment: ", "Evidence: ", "Contradiction: ", "Scope: "]' in str(sent[1]["messages"])
    assert all(e["stream"] and e["first_output_seconds"] == 60 and e["stall_seconds"] == 120
               and 0 < e["timeout_seconds"] <= 10 for e in events(store, run, "model_request"))
    receipts = events(store, run, "model_response")
    assert len(receipts) == 2 and all(
        0 <= e["first_output_ms"] <= e["last_output_ms"] <= e["duration_ms"] for e in receipts
    )
    detail = store.thread(OWNER, run["thread_id"])
    assert detail["usage"]["total"] == 92 and "PRIVATE" not in json.dumps(detail)


async def test_streamed_batch_keeps_one_reasoning_message_and_credits_only_body_reads(tmp_path):
    store, run = source(tmp_path)
    store.tool_call(run, "record", {}, {"text": "unrelated"}, "completed", "turn", "other")
    response = file_calls(("names", "ls", {"path": "/evidence/R2"}), CHECK).json()
    calls = response["choices"][0]["message"]["tool_calls"]
    batch = stream(
        part({"role": "assistant", "reasoning_content": "PRIVATE batch"}),
        part({"tool_calls": [dict(call, index=i) for i, call in enumerate(calls)]}),
        part({}, "tool_calls"), {"choices": [], "usage": response["usage"]}, b"data: [DONE]\n\n",
    )
    sent, result = await evaluate(store, run, batch, streamed(grader()))
    assert result["status"] == "passed" and result["checked_references"] == [1]
    assert len(sent) == result["attempts"] == 2
    assistant, listing, matches = sent[-1]["messages"][-4:-1]
    assert assistant["reasoning_content"] == "PRIVATE batch"
    assert [call["id"] for call in assistant["tool_calls"]] == ["names", "q"]
    assert listing["tool_call_id"] == "names" and "/evidence/R2/1.txt" in listing["content"]
    assert matches["tool_call_id"] == "q" and "Daily check retired." in matches["content"]
    assert len(events(store, run, "model_response")) == 2
    assert "PRIVATE" not in json.dumps(store.thread(OWNER, run["thread_id"]))


async def test_streamed_native_failure_revises_once_with_no_tools_and_rechecks(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, calls = scripted(DRAFT, streamed(task_grader(False)), FIXED, streamed(task_grader()))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    [decision] = decisions(detail)
    assert decision["status"] == "passed" and detail["messages"][-1]["text"] == FIXED
    assert decision["revision_attempted"] and decision["attempts"] == 2 and len(calls) == 4
    assert calls[1]["stream"] and calls[3]["stream"]
    assert '"Scope: ", "Task: "]' in str(calls[1]["messages"])
    assert not calls[2].get("tools") and calls[2]["stream"]
    assert calls[2]["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize("phase,code", [
    ("FIRST", "model_first_data_timeout"), ("STALL", "model_stream_stalled"),
    ("TOTAL", "verification_timeout"),
])
async def test_deadlines_only_move_with_meaningful_progress(tmp_path, monkeypatch, phase, code):
    store, run = source(tmp_path)
    if phase != "TOTAL":
        monkeypatch.setattr(model_stream, f"STREAM_{phase}_SECONDS", 0.05)
    frames = [part({"role": "assistant"}), b": ping\n\n"]
    if phase != "FIRST":
        frames += [part({"tool_calls": [{"index": 0, "function": {"arguments": "PRIVATE"}}]}),
                   {"choices": [], "usage": {"prompt_tokens": 14, "completion_tokens": 1}}]
    sent, result = await evaluate(store, run, stream(*frames, 0.25, part({}, "stop")),
                                  seconds=0.12 if phase == "TOTAL" else 10)
    assert result["status"] == "unverified" and result["reason"] == "verification_timeout"
    assert len(sent) == 1
    [failure] = events(store, run, "model_attempt_failed")
    assert failure["error"] == code and failure["duration_ms"] < 250
    assert ("first_output_ms" in failure) == (phase != "FIRST")
    receipts = events(store, run, "model_response")
    if phase == "FIRST":
        assert not receipts
    else:
        assert len(receipts) == 1 and receipts[0]["input"] == 14
    assert "PRIVATE" not in json.dumps(store.thread(OWNER, run["thread_id"]))


@pytest.mark.parametrize("mode", ["missing_finish", "length", "refused", "broken", "json_length"])
async def test_partial_or_refused_grade_cannot_pass_or_leak(tmp_path, mode, caplog):
    store, run = source(tmp_path, "Daily check required.")
    if mode == "broken":
        response = stream({"usage": grader().json()["usage"]}, b"data: PRIVATE bad JSON\n\n")
    elif mode == "json_length":
        data = grader().json()
        data["choices"][0]["finish_reason"] = "length"
        response = httpx.Response(200, json=data)
    elif mode == "refused":
        response = streamed(grader(), refusal="PRIVATE declined")
    else:
        response = streamed(grader(), None if mode == "missing_finish" else "length")
    sent, result = await evaluate(store, run, response)
    assert result["status"] == "unverified" and len(sent) == 1
    assert len(events(store, run, "model_attempt_failed")) == 1
    assert len(events(store, run, "model_response")) == 1
    detail = store.thread(OWNER, run["thread_id"])
    assert detail["usage"]["total"] == 42
    assert "PRIVATE" not in caplog.text + json.dumps(detail)


async def test_known_nonstreaming_model_preserves_json_mode_for_grading(tmp_path):
    store = setup(tmp_path)
    thread = store.enqueue(OWNER, "Is the check required?", "one", agent="general")["thread_id"]
    model, calls = scripted(httpx.Response(400, text="stream not supported"), reply({"content": ANSWER}), grader())
    await execute(store, model)
    [result] = decisions(store.thread(OWNER, thread))
    assert result["status"] == "passed" and len(calls) == 3
    assert [bool(req.get("stream")) for req in calls] == [True, False, False]
    assert "stream_options" not in calls[-1]
    assert result["attempts"] == 1


async def test_cancel_grading_propagates_and_bills_reported_usage(tmp_path):
    store, run = source(tmp_path)
    ready = asyncio.Event()

    class Waiting(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"usage":{"prompt_tokens":11}}\n\n'
            ready.set()
            await asyncio.Future()

    response = httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Waiting())
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        task = asyncio.create_task(verification.verify(
            store, run, ChatModel(client), ANSWER, time.time() + 10, 999_999,
        ))
        await asyncio.wait_for(ready.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    [receipt] = events(store, run, "model_response")
    assert receipt["input"] == 11 and len(events(store, run, "model_request")) == 1
    assert not decisions(store.thread(OWNER, run["thread_id"]))


async def test_reclaimed_candidate_keeps_the_negotiated_transport(tmp_path):
    store = setup(tmp_path)
    thread = store.enqueue(OWNER, "Is the check required?", "one", agent="general")["thread_id"]
    run = store.claim()
    assert verification.freeze(store, run, {"state": "completed", "text": ANSWER}, streaming=False)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    model, calls = scripted(grader())
    await execute(store, model)
    [result] = decisions(store.thread(OWNER, thread))
    assert result["status"] == "passed" and len(calls) == 1
    assert not calls[0].get("stream") and "stream_options" not in calls[0]
    assert store.thread(OWNER, thread)["messages"][-1]["text"] == ANSWER


async def test_grader_tool_reasoning_stays_with_its_own_call_and_round(tmp_path):
    store, run = source(tmp_path)
    # Reused provider call IDs must not replay reasoning into the recheck or correction.
    with store.connection(True) as db:
        db.execute("UPDATE run_harness_policy SET trigger=NULL")
    run.update(verification_trigger=None, verification_criteria="Check the replacement rule.")
    assert verification.freeze(store, run, {"state": "completed", "text": ANSWER})
    model, calls = scripted(
        streamed(file_calls(CHECK), reasoning_content="PRIVATE first"), streamed(task_grader(False)), ANSWER,
        streamed(file_calls(CHECK), reasoning_content="PRIVATE second"), streamed(task_grader()),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        await verification.verify(store, run, ChatModel(client), ANSWER, time.time() + 20, 999_999)
    [result] = decisions(store.thread(OWNER, run["thread_id"]))
    assert result["status"] == "passed" and len(calls) == 5
    assert [[m["reasoning_content"] for m in call["messages"] if "reasoning_content" in m]
            for call in calls] == [[], ["PRIVATE first"], [], [], ["PRIVATE second"]]
    with store.connection() as db:
        assert all("PRIVATE" not in data for (data,) in db.execute("SELECT data FROM run_events"))
