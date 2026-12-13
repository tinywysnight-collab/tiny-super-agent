"""GF-03/05. Autonomous native inspection credits only delivered observations."""

import json

import pytest
from test_answer_verification import grader
from test_evidence_navigation import ANSWER, DOC, names
from test_large_answer_verification import GRADER_TOOLS, evaluate, file_calls, source
from test_workspace_delegation_graph import OWNER

pytestmark = pytest.mark.raw_requests

READ = {"file_path": "/evidence/R1/1.txt", "offset": 0, "limit": 3}


@pytest.mark.parametrize("pattern", ["PRIVATE absent", "West revised"])
async def test_hit_or_miss_leaves_the_next_action_to_the_grader(tmp_path, pattern):
    store, run = source(tmp_path, DOC)
    store.tool_call(run, "record", {}, {"text": "unrelated receipt"}, "completed", "turn", "noise")
    sent, result = await evaluate(
        store, run, file_calls(("q", "grep", {"pattern": pattern, "output_mode": "content"})),
        file_calls(("read", "read_file", READ)), grader(), answer=ANSWER,
    )
    assert len(sent) == result["attempts"] == len(set(result["request_ids"])) == 3
    assert all(names(req) == GRADER_TOOLS for req in sent)
    assert result["status"] == "passed"
    assert result["references"] == [1, 2] and result["checked_references"] == [1]
    outputs = [m for m in sent[-1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in outputs] == ["q", "read"]
    assert outputs[0] == sent[1]["messages"][-2]
    assert ("West revised to 6" in outputs[0]["content"]) == (pattern == "West revised")
    assert "East total 3" in outputs[1]["content"] and "West revised to 6" in outputs[1]["content"]
    assert result["evidence_tools"]["checked"] == 1 and "search_checks" not in result
    assert result["evidence_tools"]["calls"]["grep"] == result["evidence_tools"]["calls"]["read_file"] == 1
    detail = store.thread(OWNER, run["thread_id"])
    assert detail["usage"]["total"] == 142
    diagnostic = json.dumps(detail["execution_log"])
    assert "PRIVATE" not in diagnostic and READ["file_path"] not in diagnostic


@pytest.mark.parametrize("correct", [True, False])
async def test_independent_reads_preserve_each_receipt_and_tool_call(tmp_path, correct):
    store, run = source(tmp_path, "East total 3\n" + "x" * 160_000)
    store.tool_call(run, "record", {}, {"text": "West revised to 6"}, "completed", "turn", "revision")
    sent, result = await evaluate(
        store, run, file_calls(
            ("east", "read_file", READ | {"limit": 1}),
            ("west", "read_file", READ | {"file_path": "/evidence/R2/1.txt"}),
        ), grader(correct), answer=ANSWER if correct else "East total 3.\n\nWest total 5.",
    )
    assert result["status"] == ("passed" if correct else "contradicted")
    assert len(sent) == 2 and result["checked_references"] == [1, 2]
    assert result["evidence_tools"]["checked"] == result["evidence_tools"]["calls"]["read_file"] == 2
    tools = {m["tool_call_id"]: m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"}
    assert set(tools) == {"east", "west"}
    assert "East total 3" in tools["east"] and "West revised to 6" in tools["west"]
    assert not result["revision_attempted"]


@pytest.mark.parametrize("mode", ["files_with_matches", "count", "content"])
async def test_only_content_adds_receipts_to_the_same_batch(tmp_path, mode):
    store, run = source(tmp_path, DOC)
    store.tool_call(run, "record", {}, {"text": "West note"}, "completed", "turn", "note")
    sent, result = await evaluate(
        store, run, file_calls(
            ("q", "grep", {"pattern": "West", "output_mode": mode}),
            ("read", "read_file", READ),
        ),
        grader(), answer="The revised West total is 6.",
    )
    assert len(sent) == 2 and result["status"] == "passed"
    assert result["checked_references"] == ([1, 2] if mode == "content" else [1])


@pytest.mark.parametrize("reference", [
    "[R99:L2-L2]", "[R1:L4-L1]", "[R1:L0-L1]", "[R1:L3-L9000]",
    "[R99:1-2]", "[R99: L1-L2]", "[R99:l1-l2]", "[R-1:L1-L2]",
])
async def test_unavailable_citation_cannot_be_ignored_even_with_inline_evidence(tmp_path, reference):
    store, run = source(tmp_path, "East total 3")
    sent, result = await evaluate(store, run, grader(), answer=f"Three {reference}")
    assert result["status"] == "unverified" and not result["checked_references"]
    assert not sent
    assert result["grade_detail"] == "invalid_reference"


async def test_citation_supplies_original_text_and_grader_can_seek_later_correction(tmp_path):
    store, run = source(tmp_path, "Old limit 5.\n" + "x\n" * 80_000 + "\nNew limit 4.")
    sent, result = await evaluate(
        store, run, file_calls(("q", "grep", {"pattern": "New limit", "output_mode": "content"})),
        grader(False), answer="The current limit is five [R1:L1-L1].",
    )
    assert len(sent) == 2 and result["status"] == "contradicted"
    assert "Old limit 5." in str(sent[0]["messages"]) and "New limit 4." not in str(sent[0])
    assert "New limit 4." in sent[1]["messages"][-2]["content"]
    assert result["evidence_tools"]["citations"] == 1 and result["checked_references"] == [1]


async def test_direct_citation_grades_without_forcing_another_read(tmp_path):
    store, run = source(tmp_path, DOC)
    store.tool_call(run, "record", {}, {"text": "not cited"}, "completed", "turn", "noise")
    sent, result = await evaluate(store, run, grader(), answer="Updated to six [R1:L3-L3].")
    assert len(sent) == 1 and result["status"] == "passed"
    assert result["checked_references"] == [1] and result["evidence_tools"]["citations"] == 1
    assert "West revised to 6" in str(sent[0]["messages"]) and "East total 3" not in str(sent[0])
