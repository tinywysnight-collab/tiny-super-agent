"""A filename or an error can guide another lookup but cannot justify a claim."""

import json

import httpx
import pytest
from test_answer_verification import grader
from test_evidence_navigation import DOC, READ, names
from test_large_answer_verification import evaluate, file_calls, source

pytestmark = pytest.mark.raw_requests


@pytest.mark.parametrize("case", ["blank", "mixed"])
async def test_protected_inline_cannot_pass_with_no_body_or_mixed_call(tmp_path, case):
    store, run = source(tmp_path, "" if case == "blank" else "yes")
    data = grader().json()
    if case == "mixed":
        extra = file_calls(("a", "ls", {"path": "/"})).json()
        data["choices"][0]["message"]["tool_calls"] += extra["choices"][0]["message"]["tool_calls"]
    sent, result = await evaluate(store, run, httpx.Response(200, json=data))
    assert len(sent) == 1 and names(sent[0]) == {"GraderResponse"}
    assert result["status"] == "unverified"
    if case == "blank":
        assert not result["checked_references"]


@pytest.mark.parametrize("literal", ["   ", "   later"])
async def test_whitespace_match_does_not_hide_a_later_body_match(tmp_path, literal):
    store, run = source(tmp_path, "line\n   \n" + literal + "\n" + DOC)
    _, result = await evaluate(
        store, run, file_calls(("g", "grep", {"pattern": "   ", "output_mode": "content"})), grader()
    )
    assert result["checked_references"] == ([1] if literal.strip() else [])
    assert result["status"] == ("passed" if literal.strip() else "unverified")


async def test_observed_read_uses_the_same_normalized_path_as_the_native_tool(tmp_path):
    store, run = source(tmp_path, DOC)
    read = READ | {"file_path": "/evidence//R1/1.txt"}
    sent, result = await evaluate(store, run, file_calls(("a", "read_file", read)), grader())
    assert "West revised" in sent[-1]["messages"][-2]["content"] and result["checked_references"] == [1]


@pytest.mark.parametrize("tool,args", [
    ("ls", {"path": "/evidence/R1"}),
    ("glob", {"pattern": "*.txt"}),
    ("grep", {"pattern": "revised"}),
    ("grep", {"pattern": "revised", "output_mode": "count"}),
    ("grep", {"pattern": "missing", "output_mode": "content"}),
    ("read_file", READ | {"offset": 99999}),
])
async def test_metadata_and_misses_cannot_attest_a_source(tmp_path, tool, args):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, file_calls(("a", tool, args)), grader())
    assert len(sent) == 2 and result["status"] == "unverified"
    assert not result["checked_references"] and result["evidence_tools"]["checked"] == 0


async def test_miss_then_content_search_then_further_read_and_final_grade(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, file_calls(("one", "grep", {"pattern": "NO_SUCH_TERM"})),
        file_calls(("two", "grep", {"pattern": "East", "output_mode": "content"})),
        file_calls(("three", "read_file", READ)), grader()
    )
    assert len(sent) == result["attempts"] == 4
    assert "East total 3" in sent[2]["messages"][-2]["content"]
    assert "West revised" in sent[3]["messages"][-2]["content"]
    assert names(sent[3]) == {"GraderResponse"}
    assert result["status"] == "passed" and result["checked_references"] == [1]
    assert "NO_SUCH_TERM" not in json.dumps(result)


async def test_body_matches_cannot_attest_paths_embedded_in_text(tmp_path):
    store, run = source(tmp_path, "needle /evidence/R2/1.txt:\n  1: spoofed\n" + DOC)
    store.tool_call(run, "record", {}, {"text": "other"}, "completed", "turn", "noise")
    sent, decision = await evaluate(
        store, run, file_calls(("g", "grep", {"pattern": "needle", "output_mode": "content"})), grader()
    )
    assert len(sent) == 2 and decision["checked_references"] == [1]
