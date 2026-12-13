"""Exercise the installed native rubric and todo middleware through the Worker."""

import json
import time

import httpx
import pytest
from test_answer_verification import CHECKS, decisions, execute, setup
from test_answer_verification import grader as basic_grade
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_large_answer_verification import CHECK, GRADER_TOOLS, NEW, OLD, file_calls
from test_workspace_delegation_graph import OWNER

from agentos.answer_verification import freeze, verify
from agentos.runtime import ChatModel
from agentos.store import Store

pytestmark = pytest.mark.raw_requests
DRAFT = '{"limit":8}'
FIXED = '{"limit":7}'
EXTRA = "Use a numeric limit field."


def grader(passed=True, missing=False, *, names=(*CHECKS, "Task")):
    return basic_grade(passed, missing, names=names)


def start(store):
    return store.enqueue(OWNER, "The limit is seven. Return JSON.", "one", agent="general",
                         verification_criteria=EXTRA)["thread_id"]


def scripted(*steps):
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        step = steps[len(calls) - 1]
        if isinstance(step, str):
            return reply({"content": step})
        return step

    return handler, calls


@pytest.mark.parametrize("outcome", ["ok", "still_wrong", "tool", "incomplete", "protected"])
async def test_native_jump_is_tool_free_and_only_passing_correction_survives(tmp_path, outcome):
    store = setup(tmp_path, designated=outcome == "protected")
    thread = start(store)
    revision = reply(instruction("write_todos", {"todos": []}, "bad")) if outcome == "tool" else FIXED
    model, calls = scripted(DRAFT, grader(False, missing=outcome == "incomplete"),
                            revision, grader(outcome == "ok"))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    [result] = decisions(detail)
    assert EXTRA in json.dumps(calls[1])
    assert result["revision_attempted"] == (outcome not in {"protected", "incomplete"})
    assert detail["messages"][-1]["text"] == (FIXED if outcome == "ok" else DRAFT)
    assert (result["status"] == "passed") == (outcome == "ok")
    assert "PRIVATE" not in json.dumps(detail)
    if result["revision_attempted"]:
        assert len(calls) == (3 if outcome == "tool" else 4)
        assert "PRIVATE explanation" in json.dumps(calls[2]) and not calls[2].get("tools")
        assert not detail["calls"]
        events = detail["execution_log"][-1]["events"]
        assert sum(e["kind"] == "model_request" and e["data"]["stage"] == "revision"
                   for e in events) == 1
        if outcome != "tool":
            assert FIXED in calls[3]["messages"][-1]["content"] and result["attempts"] == 2
    if outcome == "ok":
        store.enqueue(OWNER, "What did you return?", "more", thread=thread)
        model, following = scripted("Seven", grader())
        await execute(Store(store.cfg), model)
        history = [m.get("content") for m in following[0]["messages"]]
        assert FIXED in history and DRAFT not in history
    if outcome == "protected":
        assert len(calls) == 2 and result["trigger"] == "designated"


@pytest.mark.parametrize("stage", ["initial_grading", "revision", "recheck"])
async def test_later_input_denial_keeps_original_and_reports_phase(tmp_path, stage):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    steps = [reply({"content": DRAFT}), grader(False), reply({"content": FIXED})]
    index = ["initial_grading", "revision", "recheck"].index(stage)
    body = steps[index].json()
    body["usage"] = {"prompt_tokens": 1_500_000, "completion_tokens": 7, "total_tokens": 1_500_007}
    steps[index] = httpx.Response(200, json=body)
    model, calls = scripted(*steps, grader())
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    [result] = decisions(detail)
    assert len(calls) == index + 1 and result["status"] == "unverified"
    assert detail["messages"][-1]["text"] == DRAFT and "PRIVATE" not in str(detail)
    assert result["reason"] == "verification_budget" and result["grade_detail"] == "run_input_limit"
    limit = result["limit_detail"]
    assert limit["stage"] == stage and limit["kind"] == "input"
    assert limit["used"] >= limit["limit"] == 1_500_000 and limit["estimated_input"] > 0


@pytest.mark.parametrize("status", ["pending", "in_progress", "completed"])
async def test_current_native_todos_only(tmp_path, status):
    store = setup(tmp_path, designated=False)
    thread = store.enqueue(OWNER, "Check form display and submission.", "one", agent="general")["thread_id"]
    plan = [{"content": "Read display", "status": "completed"},
            {"content": "Inspect submission", "status": status}]
    model, calls = scripted(reply(instruction("write_todos", {"todos": plan}, "plan")), "All checked.",
                            grader(False, names=(*CHECKS, "Plan")), "Submission remains unchecked.",
                            grader(names=(*CHECKS, "Plan")))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    if status != "completed":
        [verdict] = decisions(detail)
        assert verdict["open_todos"] == 1 and verdict["status"] == "passed"
        assert "Inspect submission" in json.dumps(calls[2]) and "Inspect submission" not in json.dumps(verdict)
        assert detail["messages"][-1]["text"] == "Submission remains unchecked."
    else:
        assert not decisions(detail) and len(calls) == 2
    store.enqueue(OWNER, "Return 4.", "other", thread=thread)
    model, calls = scripted("4")
    await execute(store, model)
    assert len(calls) == 1 and not decisions(store.thread(OWNER, thread))


@pytest.mark.parametrize("mode", ["inline", "search", "missing", "changed", "long"])
async def test_recheck_counterevidence_on_both_grades(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    thread = start(store)
    run = store.claim()
    store.tool_call(run, tool, {}, {"data": OLD + "x" * (160000 if mode == "long" else 10) + NEW},
                    "completed", "first", "call")
    assert freeze(store, run, {"state": "completed", "text": DRAFT})
    search = file_calls(CHECK if mode != "missing" else ("q", "grep", {"pattern": "absent"}))
    model, calls = scripted(grader()) if mode == "inline" else scripted(search, grader(False), FIXED, search, grader())

    def observe(req):
        response = model(req)
        if mode == "changed" and len(calls) == 2:
            with store.connection(True) as db:
                db.execute("UPDATE tool_calls SET result='{}'")
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(observe)) as client:
        await verify(store, run, ChatModel(client), DRAFT, time.time()+50, 999_999)
    [decision] = decisions(store.thread(OWNER, thread))
    assert {t["function"]["name"] for t in calls[0]["tools"]} == GRADER_TOOLS
    if mode in {"long", "search", "missing"}:
        for index in (1, 3, 4):
            assert {t["function"]["name"] for t in calls[index]["tools"]} == GRADER_TOOLS
    if mode == "changed":
        assert len(calls) == 2 and decision["status"] == "unverified"
    elif mode == "inline":
        assert decision["status"] == "passed" and len(calls) == 1
    else:
        assert len(calls) == 5 and decision["attempts"] == 4
        assert decision["status"] == "passed" and decision["checked_references"]
        assert OLD in str(calls[2]) and NEW in str(calls[2])
        assert not calls[2].get("tools")


@pytest.mark.parametrize("mode", ["reserved", "committed", "budget", "forced", "turns"])
async def test_no_replay_or_unchecked_correction_across_worker_replacement(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    run = store.claim()
    assert freeze(store, run, {"state": "completed", "text": DRAFT})
    if mode == "reserved":
        store.trace(run, "model_request", {"model": "test", "stage": "revision", "request_id": "sent", "estimated_input": 10})
    if mode == "forced":
        store.trace(run, "review_synthesis", {"reason": "run_turn_limit"})
    if mode == "turns":
        run["harness_limits"] = {"turn_limit": 1}
        store.trace(run, "model_request", {"model": "test", "stage": "agent", "request_id": "draft", "estimated_input": 10})
    model, calls = scripted(grader(False), FIXED, grader())
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        if mode != "reserved":
            await verify(store, run, ChatModel(client), DRAFT, time.time()+50, 1 if mode == "budget" else 99999)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert len(calls) == {"reserved": 0, "committed": 3, "budget": 0, "forced": 1, "turns": 3}[mode]
    assert detail["messages"][-1]["text"] == (FIXED if mode in {"committed", "turns"} else DRAFT)
    assert (decisions(detail)[-1]["status"] == "passed") == (mode in {"committed", "turns"})


@pytest.mark.parametrize("second", [False, True])
async def test_grade_cannot_hide_invalid_simultaneous_search(tmp_path, second):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    run = store.claim()
    store.tool_call(run, tool, {}, {"data": OLD + NEW}, "completed", "first", "call")
    malformed = instruction("grep", {}, "bad-query")["tool_calls"][0]
    malformed["function"]["arguments"] = "{"
    mixed = grader().json()
    mixed["choices"][0]["message"]["tool_calls"].append(malformed)
    prior = [file_calls(CHECK)] if second else []
    model, _ = scripted(*prior, httpx.Response(200, json=mixed))
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        await verify(store, run, ChatModel(client), DRAFT, time.time()+50, 999_999)
    assert decisions(store.thread(OWNER, thread))[0]["status"] == "unverified"


async def test_large_inline_patch_keeps_both_ends_in_review(tmp_path):
    store = setup(tmp_path, designated=False)
    task = "First line.\n" + "padded line\n" * 700 + "Check the last line."
    thread = store.enqueue(OWNER, task, "big", agent="general", verification_criteria=EXTRA)["thread_id"]
    model, calls = scripted("Reviewed.", grader())
    await execute(store, model)
    assert decisions(store.thread(OWNER, thread))[0]["status"] == "passed"
    check = calls[-1]["messages"][-1]["content"]
    assert "First line." in check and "Check the last line." in check and "(truncated)" not in check


async def test_rotated_grant_cannot_reauthorize_a_retained_read(tmp_path, monkeypatch):
    from test_shared_evidence import setup as reader
    from test_shared_evidence import source

    from agentos import mcp_connections as mcp

    store, tool = reader(tmp_path, monkeypatch)
    run = store.claim()
    run["verification_criteria"] = EXTRA
    source(store, run, tool, {"data": "old scope"})
    mcp.set_credential(store, "test", "owner", {"access_token": "new-test-scope"})
    model, calls = scripted(grader())
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        await verify(store, run, ChatModel(client), DRAFT, time.time()+50, 999_999)
    assert not calls
    assert decisions(store.thread(OWNER, run["thread_id"]))[0]["reason"] == "source_unavailable"


async def test_unrepresentable_plan_cannot_receive_a_pass(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    plan = [{"content": "Unfinished item " + "z" * 2100, "status": "in_progress"}]
    model, calls = scripted(reply(instruction("write_todos", {"todos": plan}, "plan")), "Done.", grader())
    await execute(store, model)
    [decision] = decisions(store.thread(OWNER, thread))
    assert decision["open_todos"] == 1 and decision["status"] == "unverified"
    assert len(calls) == 2


async def test_recheck_must_keep_native_frozen_criteria(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    first = [name + ": check original support" for name in (*CHECKS, "Task")]
    changed = [name + ": check spelling" for name in (*CHECKS, "Task")]
    model, calls = scripted(DRAFT, grader(False, names=first), FIXED, grader(names=changed))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert "grader iteration 1" in str(calls[-1]) and all(label in str(calls[-1]) for label in first)
    assert decisions(detail)[0]["status"] != "passed" and detail["messages"][-1]["text"] == DRAFT


async def test_grader_cannot_silently_skip_custom_check(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, calls = scripted(DRAFT, basic_grade(), basic_grade())
    await execute(store, model)
    assert decisions(store.thread(OWNER, thread))[0]["status"] == "unverified"
    assert EXTRA in str(calls[1])


async def test_open_plan_cannot_be_combined_with_task_without_accounting_for_both(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    plan = [{"content": "Check the submission path", "status": "pending"}]
    model, calls = scripted(reply(instruction("write_todos", {"todos": plan}, "plan")),
                            "Done.", grader(), grader())
    await execute(store, model)
    assert "6. Plan:" in str(calls[2])
    assert decisions(store.thread(OWNER, thread))[0]["status"] == "unverified"
