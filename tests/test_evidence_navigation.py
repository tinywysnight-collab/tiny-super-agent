"""The nested rubric uses only the installed Deep Agents virtual filesystem."""

import json

import pytest
from test_answer_verification import grader
from test_large_answer_verification import evaluate, file_calls, source

pytestmark = pytest.mark.raw_requests
DOC = 'East total 3\nregion["West"] total 5\nWest revised to 6\n' + "x" * 160_000
ANSWER = "East total 3.\n\nWest total 6."
READ = {"file_path": "/evidence/R1/1.txt", "offset": 1, "limit": 2}
CHOICES = {"read_file", "grep", "glob", "ls", "GraderResponse"}


def names(req):
    return {tool["function"]["name"] for tool in req["tools"]}


async def test_choose_native_navigation_and_read_before_an_early_grade(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, file_calls(("a", "ls", {"path": "/evidence/"}),
                               ("b", "glob", {"pattern": "*.txt"})),
        file_calls(("c", "read_file", READ)), grader(), answer=ANSWER,
    )
    assert len(sent) == 3 and all(names(req) == CHOICES for req in sent)
    assert "West revised" not in str(sent[0]) and "/evidence/R1/1.txt" in str(sent[0])
    assert "1.txt" in sent[1]["messages"][-2]["content"]
    assert sent[2]["messages"][-2]["content"].endswith('region["West"] total 5\nWest revised to 6')
    assert result["status"] == "passed" and result["checked_references"] == [1]
    assert result["evidence_tools"]["calls"] == {"ls": 1, "glob": 1, "read_file": 1, "grep": 0}
    assert "search_checks" not in result and "1.txt" not in json.dumps(result)


@pytest.mark.parametrize("path", ["/README.md", "/working_notes.md", "/skills/a", "/evidence/R99/1.txt"])
async def test_other_data_never_available_to_nested_grader(tmp_path, path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, file_calls(("q", "read_file", READ | {"file_path": path})), grader()
    )
    assert len(sent) == 2 and "not found" in sent[1]["messages"][-2]["content"]
    assert result["status"] == "unverified" and not result["checked_references"]


@pytest.mark.parametrize("name", ["delete", "write_file", "edit_file", "execute", "search_evidence"])
async def test_unavailable_tool_does_not_run(tmp_path, name):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, file_calls(("a", name, {})), grader())
    assert len(sent) == 1 and result["status"] == "unverified"
    assert not result["checked_references"]


async def test_inline_citation_delivered_before_first_verdict_without_listing(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, grader(), answer="West total 6 [R1:L2-L3].")
    assert len(sent) == 1 and names(sent[0]) == CHOICES
    assert "West revised to 6" in sent[0]["messages"][-1]["content"]
    assert result["checked_references"] == [1] and result["status"] == "passed"
    assert result["evidence_tools"]["citations"] == 1
