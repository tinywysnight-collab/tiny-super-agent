"""A native correction has one private stream and at most one timeout replacement."""

import asyncio
import json
import time

import httpx
import pytest
from test_answer_verification import decisions, execute, setup
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_stalled_collection import Interrupted, stall
from test_streaming_verification import Frames, part, stream
from test_workspace_delegation_graph import OWNER

from agentos import answer_verification as verification
from agentos import model_stream
from agentos.runtime import ChatModel

pytestmark = pytest.mark.raw_requests


def corrected():
    return stream(
        part({"reasoning_content": "PRIVATE thought"}), part({"content": FIXED[:5]}),
        part({"content": FIXED[5:]}, "stop"),
        {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 3}}, b"data: [DONE]\n\n",
    )


@pytest.mark.parametrize("buffered", [False, True])
async def test_native_grading_and_correction_allow_long_provider_responses(tmp_path, buffered):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    usage = {"prompt_tokens": 40, "completion_tokens": 4096}
    complete = httpx.Response(200, json={
        "choices": [{"message": {"content": FIXED}, "finish_reason": "stop"}], "usage": usage,
    }) if buffered else stream(
        part({"reasoning_content": "PRIVATE thought"}), part({"content": FIXED}, "stop"),
        {"choices": [], "usage": usage}, b"data: [DONE]\n\n",
    )
    prefix = [httpx.Response(400, text="stream not supported")] if buffered else []
    provider, sent = scripted(*prefix, DRAFT, grader(False), complete, grader())
    await execute(store, provider)
    detail = store.thread(OWNER, thread)
    [result] = decisions(detail)
    assert result["status"] == "passed" and detail["messages"][-1]["text"] == FIXED
    receipts = [e["data"] for e in detail["execution_log"][-1]["events"]
                if e["kind"] == "model_response" and e["data"]["stage"] == "revision"]
    assert [r["output"] for r in receipts] == [4096]
    notices = "[Request timeout: 300s]" if buffered else "[Stream: first output 60s | idle 120s]"
    assert notices not in str(detail)
    for body, stage in zip(sent[-3:], ("initial grading", "revision", "recheck"), strict=True):
        assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"}.intersection(body)
        *prefix_messages, tail = body["messages"]
        assert f"[Stage: {stage}]" in tail["content"] and "[Context:" in tail["content"]
        assert notices in tail["content"] and notices not in str(prefix_messages)
        assert "2,048" not in tail["content"]


@pytest.mark.parametrize("stage", ["initial_grading", "revision", "recheck"])
@pytest.mark.parametrize("reported", [3000, None, -1, True])
async def test_provider_length_stop_has_no_invented_limit(tmp_path, stage, reported):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    usage = {"prompt_tokens": 75, "completion_tokens": reported}
    failed = stream(part({"content": "DISCARD"}, "length"), {"choices": [], "usage": usage}, b"data: [DONE]\n\n")
    prior = [DRAFT, grader(False), FIXED][:1 + ["initial_grading", "revision", "recheck"].index(stage)]
    provider, sent = scripted(*prior, failed, grader())
    await execute(store, provider)
    detail = store.thread(OWNER, thread)
    [result] = decisions(detail)
    assert len(sent) == len(prior) + 1 and result["status"] == "unverified"
    assert detail["messages"][-1]["text"] == DRAFT and "DISCARD" not in str(detail)
    expected = {"stage": stage, "kind": "output"}
    if reported == 3000:
        expected["used"] = reported
    assert result["limit_detail"] == expected
    assert any(e["kind"] == "model_attempt_failed" and e["data"]["error"] == "model_output_truncated"
               for e in detail["execution_log"][-1]["events"])


async def run_revision(tmp_path, *steps, json_only=False):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    prefix = [httpx.Response(400, text="stream not supported")] if json_only else []
    model, sent = scripted(*prefix, DRAFT, grader(False), *steps)
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    [result] = decisions(detail)
    records = detail["execution_log"][-1]["events"]
    revisions = [e["data"] for e in records if e["kind"] == "model_request"
                 and e["data"]["stage"] == "revision"]
    assert "PRIVATE" not in json.dumps(detail) and "DISCARD" not in json.dumps(sent)
    assert "DISCARD" not in json.dumps(detail) and not detail["calls"]
    assert detail["messages"][-1]["text"] == (FIXED if result["status"] == "passed" else DRAFT)
    return sent[len(prefix) + 2:], result, revisions, records


@pytest.mark.parametrize("passed", [True, False])
async def test_only_one_revision_and_one_recheck(tmp_path, passed):
    sent, result, revisions, records = await run_revision(tmp_path, corrected(), grader(passed))
    revision, recheck = sent
    assert revision["stream"] and revision["stream_options"] == {"include_usage": True}
    assert not revision.get("tools") and FIXED in recheck["messages"][-1]["content"]
    assert "PRIVATE thought" not in json.dumps(recheck)
    assert result["attempts"] == 2 and (result["status"] == "passed") == passed
    [request] = revisions
    assert request["attempt"] == 1 and request["stream"]
    assert request["first_output_seconds"] == 60 and request["stall_seconds"] == 120
    assert request["timeout_seconds"] > 300
    assert all(r["data"]["timeout_seconds"] > 300 for r in records
               if r["kind"] == "model_request" and r["data"]["stage"] == "verification")


async def test_json_only_negotiated_by_collection(tmp_path):
    sent, result, revisions, _ = await run_revision(tmp_path, FIXED, grader(), json_only=True)
    assert result["status"] == "passed" and len(sent) == 2
    assert all(not r.get("stream") and "stream_options" not in r for r in sent)
    assert revisions[0]["stream"] is False and "first_output_seconds" not in revisions[0]
    assert revisions[0]["timeout_seconds"] == 300


@pytest.mark.parametrize("socket", [True, False])
@pytest.mark.parametrize("field", [None, "reasoning_content", "content"])
async def test_replay_discards_private_fragments_and_reuses_input(tmp_path, monkeypatch, socket, field):
    monkeypatch.setattr(model_stream, "STREAM_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.05)
    delta = {field: "DISCARD"} if field else {"role": "assistant"}
    usage = {"prompt_tokens": 123, "completion_tokens": 7}
    failed = stall(delta, usage) if socket else stream(
        part(delta), b": ping\n\n", {"choices": [], "usage": usage}, 0.25,
    )
    sent, result, revisions, records = await run_revision(tmp_path, failed, corrected(), grader())
    first, retry, recheck = sent
    for request in sent:
        assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"}.intersection(request)
        assert "[Stream: first output 0.05s | idle 0.05s]" in request["messages"][-1]["content"]
    assert first["stream"] and not first.get("tools")
    assert first["messages"][:-1] == retry["messages"][:-1]
    original_text, retried_text = (b["messages"][-1]["content"] for b in (first, retry))
    assert original_text.partition("[Available:")[0] == retried_text.partition("[Available:")[0]
    assert all("[Context:" in t and "[Available:" in t for t in (original_text, retried_text))
    assert original_text != retried_text
    assert result["attempts"] == 2 and result["status"] == "passed"
    assert FIXED in recheck["messages"][-1]["content"]
    original, replacement = revisions
    assert [original["attempt"], replacement["attempt"]] == [1, 2]
    assert replacement["revision_retry_for"] == original["request_id"] != replacement["request_id"]
    [failure] = [e["data"] for e in records if e["kind"] == "model_attempt_failed"]
    assert failure["error"] == ("model_stream_stalled" if field else "model_first_data_timeout")
    assert failure["request_id"] == original["request_id"]
    receipts = [e["data"] for e in records if e["kind"] == "model_response"
                and e["data"]["stage"] == "revision"]
    assert [(e["call_id"], e["input"], e["output"]) for e in receipts] == [
        (original["request_id"], 123, 7), (replacement["request_id"], 40, 3),
    ]


async def test_replacement_timeout_cannot_restart_revision_or_grading(tmp_path):
    sent, result, revisions, _ = await run_revision(
        tmp_path, stall({"content": "DISCARD"}), stall({}), FIXED, grader(),
    )
    assert len(sent) == len(revisions) == 2 and result["attempts"] == 1
    assert result["status"] == "unverified" and result["reason"] == "verification_timeout"
    assert result["limit_detail"]["stage"] == "revision" and result["limit_detail"]["kind"] == "first_output"


@pytest.mark.parametrize("socket", [True, False])
@pytest.mark.parametrize("mode", ["stop", "length", "refusal", "tool", "legacy", "malformed", "json", "error"])
async def test_terminal_or_unsafe_response_cannot_replay(tmp_path, monkeypatch, socket, mode):
    monkeypatch.setattr(model_stream, "STREAM_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.05)
    if mode in ("json", "error"):
        body = b'{"model":"DISCARD"'
        failed = httpx.Response(200 if mode == "json" else 503,
                                stream=Interrupted(body) if socket else Frames([body, 0.25]))
    else:
        delta = {
            "refusal": {"refusal": "DISCARD"},
            "tool": {"tool_calls": [{"index": 0, "function": {"name": "DISCARD"}}]},
            "legacy": {"function_call": {}}, "malformed": {"tool_calls": "DISCARD"},
        }.get(mode, {"content": "DISCARD"})
        finish = mode if mode in ("stop", "length") else None
        failed = stall(delta, finish=finish) if socket else stream(part(delta, finish), 0.25)
    sent, result, revisions, _ = await run_revision(tmp_path, failed, FIXED, grader())
    assert len(sent) == len(revisions) == result["attempts"] == 1
    assert result["status"] == "unverified"


@pytest.mark.parametrize("mode", ["total", "incomplete", "truncated", "refused", "empty", "tool"])
async def test_no_recheck_for_unusable_text(tmp_path, monkeypatch, mode):
    if mode == "total":
        correct = verification.correct

        async def near_task_deadline(transport, answer):
            transport.deadline = time.time() + 0.08
            return await correct(transport, answer)

        monkeypatch.setattr(verification, "correct", near_task_deadline)
    failed = {
        "total": stream(part({"content": "DISCARD"}), 0.22, part({}, "stop")),
        "incomplete": stream(part({"content": "DISCARD"})),
        "truncated": stream(part({"content": "DISCARD"}, "length")),
        "refused": stream(part({"refusal": "DISCARD"}, "stop")),
        "empty": stream(part({"content": " "}, "stop")),
        "tool": stream(part({"tool_calls": [{"id": "x", "function": {"name": "DISCARD",
                                                                    "arguments": "{}"}}]}, "tool_calls")),
    }[mode]
    sent, result, revisions, _ = await run_revision(tmp_path, failed, FIXED, grader())
    assert len(sent) == len(revisions) == result["attempts"] == 1
    assert result["status"] != "passed"
    if mode == "total":
        assert result["reason"] == "verification_timeout"
        assert result["limit_detail"]["kind"] == "time"
    if mode == "truncated":
        assert result["limit_detail"]["kind"] == "output"


async def test_cancellation_is_not_a_revision_timeout(tmp_path):
    store = setup(tmp_path, designated=False)
    start(store)
    run = store.claim()
    assert verification.freeze(store, run, {"state": "completed", "text": DRAFT})
    model, sent = scripted(grader(False), stall({"content": "DISCARD"}, error=asyncio.CancelledError),
                           FIXED, grader())
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        with pytest.raises(asyncio.CancelledError):
            await verification.verify(store, run, ChatModel(client), DRAFT, time.time() + 10, 999_999)
    assert len(sent) == 2
