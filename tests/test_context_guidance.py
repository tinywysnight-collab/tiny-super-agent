"""Exercise the actual native rubric transport and its transient request view."""

import json
from pathlib import Path

import httpx
import pytest
from test_answer_verification import grader, setup
from test_deep_worker import reply
from test_evidence_navigation import ANSWER, CHOICES, DOC, READ, names
from test_grader_budget import main_turns
from test_large_answer_verification import evaluate, file_calls, source
from test_native_revision import grader as task_grade
from test_native_revision import start, tools_for
from test_streaming_verification import events

from agentos.answer_verification import freeze

pytestmark = pytest.mark.raw_requests
READ_WEST = ("west", "read_file", READ)
LIST = ("directory", "ls", {"path": "/evidence/"})


def inspection(size, *calls):
    data = file_calls(*calls).json()
    data["choices"][0]["message"]["reasoning_content"] = "r" * size
    return httpx.Response(200, json=data)


def test_context_bands_and_bounds():
    from agentos.context_budget import NOTICE_TOKENS, context_band, context_notice, remaining_notice

    for band in (60, 75, 85, 90):
        assert context_band(band * 10 - 1, 1000) < band
        assert context_band(band * 10, 1000) == band
        text = context_notice(band * 10, 1000)
        assert text.startswith(f"[Context: ~{1000 - band * 10}/1,000 tokens free")
        assert len(text.encode()) < 3 * NOTICE_TOKENS
    assert "~0/" in context_notice(1099, 1000)
    assert "shared 0" in remaining_notice(stage="collection", steps=1, input_tokens=1, seconds=-1, shared_tokens=-5)


async def test_grading_notices_only_change_the_tail_and_use_durable_budget(tmp_path):
    store, run = source(tmp_path, DOC)
    store.model_call(run, "prior", run["model"], 980_000, 999)
    store.trace(run, "model_request", {
        "stage": "compaction", "request_id": "pending", "model": run["model"],
        "estimated_input": 20_000,
    })
    sent, result = await evaluate(
        store, run, file_calls(LIST), file_calls(READ_WEST), grader(),
        budget=5_000_000, answer=ANSWER,
    )
    assert result["status"] == "passed"
    for index, request in enumerate(sent):
        msgs = request["messages"]
        assert msgs[0] == sent[0]["messages"][0]
        assert msgs[-1]["role"] == "user" and str(msgs).count("[Context: ~") == 1
        assert "[Available:" in msgs[-1]["content"]
        assert "[Stage: initial grading]" in msgs[-1]["content"] and "[Stage:" not in str(msgs[:-1])
        assert f"input {4_000_000 - 45 * index:,}" in msgs[-1]["content"]
        assert f"{4-index} steps" in msgs[-1]["content"]
        assert "model requests per round" not in str(msgs[:-1])
    assert sent[1]["messages"][:-1] == sent[2]["messages"][:-3]
    assert sent[0]["messages"][-1]["content"].startswith(sent[1]["messages"][1]["content"])


@pytest.mark.parametrize("violate", [True, False])
async def test_critical_context_closes_early_and_rejects_more_tools(tmp_path, violate):
    store, run = source(tmp_path, DOC)
    run["context_window"] = 32_000
    sent, result = await evaluate(
        store, run, inspection(82_000, READ_WEST),
        file_calls(LIST) if violate else grader(), grader(), answer=ANSWER,
    )
    assert len(sent) == 2 and names(sent[0]) == CHOICES
    assert names(sent[1]) == {"GraderResponse"}
    assert "Final step" in sent[1]["messages"][-1]["content"]
    assert "1 step incl. current" in sent[1]["messages"][-1]["content"]
    assert sent[0]["messages"][0] == sent[1]["messages"][0]
    assert result["status"] == ("unverified" if violate else "passed")
    assert result["evidence_tools"]["calls"]["ls"] == 0
    event = events(store, run, "model_request")[-1]
    assert event["verdict_only"] and event["context_window"] == 32_000
    assert "rrrrrrrr" not in json.dumps(event)


@pytest.mark.parametrize("latest_read", [True, False])
async def test_removed_batch_never_counts_as_current_support(tmp_path, latest_read):
    store, run = source(tmp_path, DOC)
    run["context_window"] = 32_000
    last = ("recent", "read_file", READ) if latest_read else LIST
    sent, result = await evaluate(
        store, run, inspection(44_000, READ_WEST, ("old", "ls", {"path": "/"})),
        inspection(46_000, last, ("paired", "ls", {"path": "/evidence/"})),
        grader(), answer=ANSWER,
    )
    assert len(sent) == 3 and names(sent[-1]) == {"GraderResponse"}
    prefix, retained = sent[-1]["messages"][:2], sent[-1]["messages"][2:-1]
    assert prefix == sent[1]["messages"][:2]
    assert [m["role"] for m in retained] == ["assistant", "tool", "tool"]
    assert retained[0]["reasoning_content"] == "r" * 46_000
    assert [m["tool_call_id"] for m in retained[1:]] == [last[0], "paired"]
    assert result["checked_references"] == ([1] if latest_read else [])
    assert result["status"] == ("passed" if latest_read else "unverified")
    event = events(store, run, "model_request")[-1]
    assert event["removed_batches"] == 1 and event["estimated_input"] < 24_000


async def test_one_affordable_send_reserves_a_verdict(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, inspection(15_000, READ_WEST), grader(), budget=11_000, answer=ANSWER,
    )
    assert len(sent) == 2 and result["status"] == "passed"
    assert names(sent[0]) == CHOICES and names(sent[1]) == {"GraderResponse"}


async def test_removed_batches_do_not_trigger_false_pressure_on_later_reads(tmp_path):
    store, run = source(tmp_path, DOC)
    run["context_window"] = 32_000
    main_turns(store, run, 12)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    sent, result = await evaluate(
        store, run, inspection(35_000, READ_WEST), inspection(35_000, LIST),
        inspection(10_000, ("latest", "read_file", READ)), grader(), answer=ANSWER,
    )
    assert len(sent) == 4 and result["status"] == "passed"
    assert names(sent[2]) == names(sent[3]) == CHOICES
    assert sent[2]["messages"][:-1] == sent[3]["messages"][:-3]
    for request in sent[2:]:
        assert "Earlier inspections omitted" in request["messages"][-1]["content"]
        assert all(m.get("tool_call_id") != "west" for m in request["messages"])
    events_sent = events(store, run, "model_request")
    assert events_sent[2]["removed_batches"] == events_sent[3]["removed_batches"] == 1
    assert events_sent[3]["projected_input"] < 23_000


@pytest.mark.parametrize("overflow", [True, False])
async def test_unaffordable_protected_input_is_never_sent(tmp_path, overflow):
    store, run = source(tmp_path, DOC)
    run["context_window"] = 32_000
    sent, result = await evaluate(
        store, run, inspection(100_000, READ_WEST), grader(),
        budget=999_999 if overflow else 10, answer=ANSWER,
    )
    assert len(sent) == int(overflow)
    assert result["status"] == "unverified" and result["reason"] == "verification_budget"
    assert result["grade_detail"] == ("context_limit" if overflow else "run_input_limit")
    detail = result["limit_detail"]
    assert detail["stage"] == "initial_grading" and detail["kind"] == ("context" if overflow else "input")
    if overflow:
        assert detail["reserved_output"] == 2048 and detail["limit"] == 32_000
    assert detail["estimated_input"] + detail.get("reserved_output", 0) > detail["limit"]


async def test_large_private_correction_reports_recheck_input_limits(tmp_path):
    store, run = source(tmp_path, DOC)
    run.update(verification_trigger=None, verification_criteria="Check totals.")
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    sent, result = await evaluate(
        store, run, file_calls(READ_WEST), task_grade(False),
        reply({"content": "private" * 10000}), answer=ANSWER,
    )
    assert len(sent) == 3 and result["status"] == "unverified"
    assert result["limit_detail"] == {"stage": "recheck", "kind": "evaluation"}
    assert not result["checked_references"]


def test_grading_admission_failures_have_distinct_translations():
    strings = Path("src/agentos/static/strings.js").read_text()
    for key in ("context_limit", "run_input_limit", "shared_input_limit"):
        assert strings.count(f"grade_{key}:") == 2


async def test_shared_balance_can_close_early_before_run_allowance(tmp_path):
    store, run = source(tmp_path, DOC)
    run.update(budget_batch=run["id"], budget_child=False, budget_limit=11_000)
    sent, result = await evaluate(
        store, run, inspection(15_000, READ_WEST), grader(), budget=5_000_000, answer=ANSWER,
    )
    assert result["status"] == "passed" and names(sent[1]) == {"GraderResponse"}
    assert "1 step incl. current | input 4,999,955 | shared 10,955" in sent[1]["messages"][-1]["content"]


async def test_trimmed_text_never_reaches_correction_and_recheck_gets_fresh_view(tmp_path):
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    start(store)
    run = store.claim()
    run["context_window"] = 32_000
    content = "Discarded observation.\nRevised limit 7.\n" + "x" * 160_000
    assert store.tool_call(run, tool, {}, {"data": content}, "completed", "first", "call")
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    old = ("old", "read_file", READ | {"offset": 0, "limit": 1})
    new = ("fresh", "read_file", READ | {"offset": 1, "limit": 1})
    sent, result = await evaluate(
        store, run, inspection(44_000, old), inspection(46_000, new), task_grade(False),
        reply({"content": "Limit 7."}), file_calls(new), task_grade(), answer=ANSWER,
    )
    assert result["status"] == "passed" and result["revision_attempted"]
    assert "Discarded observation" in str(sent[1])
    assert "Discarded observation" not in str(sent[2:])
    assert "Revised limit 7" in str(sent[3]) and not sent[3].get("tools")
    assert "Revised limit 7" not in str(sent[4]) and names(sent[4]) == CHOICES
    assert "4 steps incl. current" in sent[4]["messages"][-1]["content"]
