"""GF-03/04. Each physical send counts, including provider mistakes and retries."""

import json

import httpx
import pytest
from test_answer_verification import grader
from test_evidence_navigation import ANSWER, DOC, names
from test_evidence_repair import READ
from test_large_answer_verification import GRADER_TOOLS, evaluate, file_calls, source
from test_streaming_verification import events, part, stream, streamed
from test_workspace_delegation_graph import OWNER

pytestmark = pytest.mark.raw_requests


def omission(finish="stop", **extra):
    message = {"role": "assistant", "content": "PRIVATE discarded text", **extra}
    return httpx.Response(200, json={
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 4},
    })


@pytest.mark.parametrize("last", ["grade", "another_read", "invalid_grade"])
async def test_fourth_request_is_verdict_only_and_no_fifth_attempt_is_possible(tmp_path, last):
    store, run = source(tmp_path, DOC)
    final = {
        "grade": grader(), "another_read": file_calls(("excess", "read_file", READ)),
        "invalid_grade": grader(missing=True),
    }[last]
    sent, result = await evaluate(
        store, run, file_calls(("index", "ls", {"path": "/evidence/"})),
        streamed(file_calls(("east", "grep", {"pattern": "East", "output_mode": "content"})),
                 reasoning_content="PRIVATE first"),
        streamed(file_calls(("west", "read_file", READ | {"offset": 1, "limit": 2})),
                 reasoning_content="PRIVATE second"),
        final, grader(), answer=ANSWER,
    )
    assert len(sent) == result["attempts"] == len(set(result["request_ids"])) == 4
    assert all(names(req) == GRADER_TOOLS for req in sent[:3])
    assert names(sent[-1]) == {"GraderResponse"}
    assert result["status"] == ("passed" if last == "grade" else "unverified")
    assert not result["revision_attempted"]
    history = sent[-1]["messages"]
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ["index", "east", "west"]
    assert [m["reasoning_content"] for m in history if m.get("reasoning_content")] == [
        "PRIVATE first", "PRIVATE second",
    ]
    requests = events(store, run, "model_request")
    receipts = events(store, run, "model_response")
    assert len(requests) == len(receipts) == 4
    assert [m["request_id"] for m in requests] == [m["call_id"] for m in receipts]
    detail = store.thread(OWNER, run["thread_id"])
    assert detail["usage"]["total"] == 150 + (50 if last == "another_read" else 42)
    assert "PRIVATE" not in json.dumps(detail["execution_log"])


@pytest.mark.parametrize("kind", ["unknown", "refused", "truncated", "missing_finish"])
async def test_no_special_retry_for_terminal_errors(tmp_path, kind):
    store, run = source(tmp_path, DOC)
    reply = {
        "unknown": file_calls(("bad", "PRIVATE unknown", {})),
        "refused": omission(refusal="PRIVATE refusal"), "truncated": omission("length"),
        "missing_finish": omission(None),
    }[kind]
    sent, result = await evaluate(store, run, reply, file_calls(("read", "read_file", READ)), grader())
    assert len(sent) == 1 and result["status"] == "unverified"
    assert not result["checked_references"]
    detail = store.thread(OWNER, run["thread_id"])
    assert "PRIVATE" not in json.dumps(detail["execution_log"])
    assert detail["usage"]["total"] == (50 if kind == "unknown" else 16)


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("invalid", [{"tool_calls": {}}, {"tool_calls": False}, {"function_call": {}}])
async def test_malformed_empty_call_never_buys_an_extra_send(tmp_path, streaming, invalid):
    store, run = source(tmp_path, DOC)
    reply = omission(**invalid)
    if streaming:
        data = reply.json()
        reply = stream(part(data["choices"][0]["message"], "stop"), {"usage": data["usage"]})
    sent, result = await evaluate(store, run, reply, grader(), answer=ANSWER)
    assert len(sent) == 1 and result["status"] == "unverified"
    assert not result["checked_references"]
    [response] = events(store, run, "model_response")
    assert response["input"] == 12 and response["output"] == 4


async def test_duplicate_id_cannot_rebind_a_prior_file_result(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, file_calls(("same", "ls", {"path": "/evidence/"})),
        file_calls(("same", "read_file", READ)), grader(), answer=ANSWER,
    )
    assert len(sent) == 2 and result["status"] == "unverified"
    assert not result["checked_references"] and not result["revision_attempted"]
