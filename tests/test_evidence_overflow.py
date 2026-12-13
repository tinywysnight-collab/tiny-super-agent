"""Keep file output and call budgets separate from a grader's semantic decision."""

import json

import pytest
from test_answer_verification import grader
from test_evidence_navigation import DOC, READ
from test_large_answer_verification import evaluate, file_calls, source

pytestmark = pytest.mark.raw_requests


@pytest.mark.parametrize("cited", [True, False])
async def test_credit_requires_delivery_of_the_original_transcript(tmp_path, monkeypatch, cited):
    from agentos.verification_search import EvidenceFiles

    original = EvidenceFiles.matches_history

    def tamper(self, body):
        next(m for m in body["messages"] if m["role"] == "user")["content"] = "missing evidence"
        return original(self, body)

    monkeypatch.setattr(EvidenceFiles, "matches_history", tamper)
    store, run = source(tmp_path, "Daily check remains mandatory.")
    answer = "Mandatory" + (" [R1:L1-L1]" if cited else "")
    sent, result = await evaluate(store, run, grader(), answer=answer)
    assert not sent and result["status"] == "unverified" and not result["checked_references"]


async def test_overlarge_file_set_stays_unverified_without_silently_sampling(tmp_path, monkeypatch):
    from agentos import verification_search

    monkeypatch.setattr(verification_search, "MAX_FILES", 1)
    store, run = source(tmp_path, DOC)
    store.tool_call(run, "record", {}, {"text": "another source"}, "completed", "t", "extra")
    sent, result = await evaluate(store, run, grader())
    assert not sent and result["status"] == "unverified"
    assert result["grade_detail"] == "input_limit" and not result["checked_references"]
    assert result["limit_detail"] == {"stage": "initial_grading", "kind": "files", "limit": 1}


async def test_revocation_during_verdict_removes_checked_count_too(tmp_path):
    store, run = source(tmp_path, DOC)

    def revoke():
        with store.connection(True) as db:
            db.execute("UPDATE mcp_tools SET active=0")
        return grader()

    sent, result = await evaluate(store, run, file_calls(("a", "read_file", READ)), revoke)
    assert len(sent) == 2 and result["status"] == "unverified" and result["reason"] == "source_unavailable"
    assert not result["checked_references"] and result["evidence_tools"]["checked"] == 0


@pytest.mark.parametrize("read_again", [True, False])
async def test_native_coverage_retry_keeps_count_but_needs_its_own_evidence(tmp_path, read_again):
    store, run = source(tmp_path, DOC)
    retry = [file_calls(("retry", "read_file", READ))] if read_again else []
    sent, result = await evaluate(
        store, run, file_calls(("first", "read_file", READ)), grader(missing=True), *retry, grader()
    )
    assert len(sent) == 3 + int(read_again)
    assert "West revised" not in str(sent[2]) and "previous attempt" in str(sent[2]).lower()
    assert result["status"] == ("passed" if read_again else "unverified")
    assert result["checked_references"] == ([1] if read_again else [])
    assert result["evidence_tools"]["calls"]["read_file"] == 1 + int(read_again)


async def test_native_paging_and_narrowing_are_available_after_broad_grep(tmp_path):
    store, run = source(tmp_path, "rate 1\n" * 26000 + "rate revised to 5\n")
    sent, result = await evaluate(
        store, run,
        file_calls(("a", "grep", {"pattern": "rate", "output_mode": "content"})),
        file_calls(("b", "grep", {"pattern": "rate revised", "output_mode": "content"})),
        grader(), answer="The rate was revised to 5.",
    )
    assert result["status"] == "passed" and len(sent) == 3
    first, second = [message["content"] for message in sent[2]["messages"] if message["role"] == "tool"]
    assert first.count("rate 1") <= 48 and "rate revised" not in first
    assert "rate revised to 5" in second and result["checked_references"] == [1]


@pytest.mark.parametrize("action", ["override", "duplicate"])
async def test_invalid_batch_cannot_run_or_bypass_a_limit(tmp_path, action):
    store, run = source(tmp_path, DOC)
    calls = {
        "override": [("a", "grep", {"pattern": "x", "output_mode": "content", "max_count": 999999})],
        "duplicate": [("a", "read_file", READ), ("a", "read_file", READ)],
    }[action]
    sent, result = await evaluate(store, run, file_calls(*calls), grader())
    assert len(sent) == (2 if action == "override" else 1)
    if action == "override":
        assert "max_count" in sent[1]["messages"][-1]["content"]
    assert result["status"] == "unverified" and not result["checked_references"]
    assert not any(result["evidence_tools"]["calls"].values())


@pytest.mark.parametrize("changed", ["id", "arguments", "result", "unrelated", "dropped"])
async def test_delivery_is_bound_to_exact_native_call_and_content(tmp_path, monkeypatch, changed):
    from agentos.verification_search import EvidenceFiles

    original = EvidenceFiles.matches_history

    def tamper(self, body):
        if len(body["messages"]) > 2:
            call, output = body["messages"][-2:]
            if changed == "arguments":
                call["tool_calls"][0]["function"]["arguments"] = json.dumps(READ | {"offset": 2})
            elif changed == "id":
                call["tool_calls"][0]["id"] = output["tool_call_id"] = "new"
            elif changed == "result":
                output["content"] = "changed"
            elif changed == "unrelated":
                output["tool_call_id"] = "other"
            else:
                del body["messages"][-2:]
        return original(self, body)

    monkeypatch.setattr(EvidenceFiles, "matches_history", tamper)
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, file_calls(("a", "read_file", READ)), grader())
    assert len(sent) == 1 and result["status"] == "unverified" and not result["checked_references"]
