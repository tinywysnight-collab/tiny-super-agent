"""BH-11. Test decisions through the real native rubric with a controlled transport."""

import json
import time

import httpx
import pytest
from test_answer_verification import ANSWER, decisions, execute, grader, setup
from test_workspace_delegation_graph import OWNER, define

from agentos import answer_verification as checks
from agentos.harness_policy import tool_started
from agentos.runtime import ChatModel
from agentos.store import Problem, Store

pytestmark = pytest.mark.raw_requests


async def evaluate(store, run, *, budget=999_999):
    requests = []

    def favorable(request):
        requests.append(json.loads(request.content))
        return grader()

    async with httpx.AsyncClient(transport=httpx.MockTransport(favorable)) as http:
        await checks.verify(store, run, ChatModel(http), ANSWER, time.time() + 50, budget)
    [decision] = decisions(store.thread(OWNER, run["thread_id"]))
    return requests, decision


async def test_unmatched_effect_cannot_pass_even_when_another_turn_reused_the_id(tmp_path):
    store = setup(tmp_path, designated=False)
    store.enqueue(OWNER, "Apply the setting.", "change", agent="general")
    run = store.claim()
    assert tool_started(store, run, "update", "first", "id", True)
    assert store.tool_call(run, "update", {}, {"limit": 7}, "completed", "first", "id")
    assert tool_started(store, run, "update", "second", "id", True)
    requests, decision = await evaluate(store, run)
    assert not requests
    assert decision["status"] == "unverified" and decision["required"]


async def test_unreported_attempt_reserves_budget_after_recovery_without_fabricating_usage(
    tmp_path,
):
    store = setup(tmp_path)
    thread = store.enqueue(OWNER, "Check the limit.", "check", agent="general")["thread_id"]
    run = store.claim()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: grader())) as client:
        transport = checks.JudgeTransport(
            store, run, ChatModel(client), checks.snapshot(store, run), time.time() + 50, 99_999
        )
        transport.reserve(15_000)
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [attempt] = [e["data"] for e in events if e["kind"] == "model_request"]
    # The first Worker lost its lease without a usage receipt. Only a handful
    # of tokens beyond that reservation remain for a possible second request.
    remaining = attempt["estimated_input"] + 5
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    replacement = Store(store.cfg)
    reclaimed = replacement.claim()
    requests, decision = await evaluate(replacement, reclaimed, budget=remaining)
    assert not requests and decision["status"] == "unverified"
    assert decision["attempts"] == 1
    assert replacement.thread(OWNER, thread)["usage"]["model_calls"] == 0


async def test_serialized_bytes_are_not_token_counts(tmp_path):
    store = setup(tmp_path)
    store.enqueue(OWNER, "Check section 8.", "check", agent="general")
    run = store.claim() | {"context_window": 32_000}
    assert store.tool_call(
        run, "lookup", {}, {"section": "A" * 35_000 + "final passage"}, "completed", "read", "id"
    )
    requests, decision = await evaluate(store, run)
    [request] = requests
    assert "final passage" in request["messages"][-1]["content"]
    assert decision["status"] == "passed"


async def test_synthesis_preserves_real_followups_and_includes_dispatch_input_once(tmp_path):
    store = setup(tmp_path, designated=False)
    specialist = define(store, "Reader")
    parent = define(store, "Coordinator", delegates=[specialist["id"]])
    thread = store.enqueue(OWNER, "Find the limit.", "first", agent=parent["id"])["thread_id"]
    initial = store.claim()
    answers = ["Paris", "Paris", "Use the complete policy " + "A" * 2050]
    for n, text in enumerate(answers):
        store.finish(initial, "waiting", f"Question {n}?")
        question = store.thread(OWNER, thread)["question_id"]
        store.enqueue(OWNER, text, f"answer-{n}", thread=thread, question=question)
        initial = store.claim()
    assert store.delegate(
        initial,
        [{"agent_id": specialist["id"], "brief": "Read", "required_tools": []}],
        checkpoint_ref={},
        interrupt_id="child",
    )
    child = store.claim()
    assert tool_started(store, child, "update", "turn", "call", True)
    assert store.tool_call(child, "update", {}, {"limit": 7}, "completed", "turn", "call")
    store.finish(child, "completed", "Limit is seven.")
    synthesis = store.claim()
    view = checks.snapshot(store, synthesis)
    assert view.request.count(answers[-1]) == 1
    assert view.request.count("Paris") == 2
    assert (
        view.request.index("Find the limit.")
        < view.request.index("Paris")
        < view.request.index(answers[-1])
    )
    requests, decision = await evaluate(store, synthesis)
    assert len(requests) == 1 and decision["status"] == "passed"


async def test_unavailable_fallback_key_leaves_a_safe_draft_with_a_verdict(tmp_path, monkeypatch):
    store = setup(tmp_path)
    thread = store.enqueue(OWNER, "Check the limit.", "check", agent="general")["thread_id"]
    run = store.claim()
    assert checks.freeze(store, run, {"state": "completed", "text": ANSWER})
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")

    def missing_key(*args):
        raise Problem(503, "credential_key_invalid")

    monkeypatch.setattr(checks, "model_binding", lambda _, row: row | {"revision": 313})
    monkeypatch.setattr(checks, "provider", missing_key)
    await execute(Store(store.cfg), lambda _: pytest.fail("no provider request is authorized"))
    detail = store.thread(OWNER, thread)
    [decision] = decisions(detail)
    assert decision["status"] == "unverified" and decision["attempts"] == 0
    assert detail["messages"][-1]["text"] == ANSWER
