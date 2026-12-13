"""GF-04/06. Preserve admission, physical reservations and isolated correction."""

import time

import httpx
import pytest
from test_answer_verification import decisions, execute, grader
from test_evidence_navigation import ANSWER, DOC, names
from test_evidence_repair import READ
from test_large_answer_verification import GRADER_TOOLS, evaluate, file_calls, source
from test_native_revision import grader as task_grader
from test_native_revision import scripted
from test_streaming_verification import events
from test_workspace_delegation_graph import OWNER

from agentos import model_recovery
from agentos.answer_verification import freeze, verify
from agentos.runtime import ChatModel

pytestmark = pytest.mark.raw_requests

LIST = ("index", "ls", {"path": "/evidence/"})


@pytest.mark.parametrize(("case", "reason"), [
    ("revoked", "source_unavailable"),
    ("budget", "verification_budget"),
    ("shared", "verification_budget"),
    ("deadline", "verification_timeout"),
    ("cooldown", "verification_failed"),
])
async def test_each_new_evidence_request_requires_fresh_admission(tmp_path, monkeypatch, case, reason):
    store, run = source(tmp_path, DOC)
    if case == "shared":
        run.update(budget_batch=run["id"], budget_child=False, budget_limit=100_000)
    tokens = {"shared": 100_000, "budget": 999_999}.get(case, 45)

    def before_delivery():
        if case == "revoked":
            with store.connection(True) as db:
                db.execute("UPDATE mcp_tools SET active=0")
        elif case == "deadline":
            now = time.time()
            monkeypatch.setattr(time, "time", lambda: now + 11)
        elif case == "cooldown":
            monkeypatch.setattr(model_recovery, "blocked", lambda *args: True)
        data = file_calls(("read", "read_file", READ)).json()
        data["usage"].update(prompt_tokens=tokens, total_tokens=tokens + 5)
        return httpx.Response(200, json=data)

    sent, result = await evaluate(
        store, run, file_calls(LIST), before_delivery, grader(), answer=ANSWER,
    )
    assert len(sent) == result["attempts"] == 2
    assert result["status"] == "unverified" and result["reason"] == reason
    assert not result["checked_references"] and not result["revision_attempted"]
    assert store.thread(OWNER, run["thread_id"])["usage"]["total"] == 50 + tokens + 5


@pytest.mark.parametrize("reserved", [2, 3, 4])
async def test_replacement_respects_remaining_sends_and_final_verdict_slot(tmp_path, reserved):
    store, run = source(tmp_path, DOC)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    for n in range(reserved):
        store.trace(run, "model_request", {
            "model": run["model"], "stage": "verification", "request_id": f"reserved-{n}",
            "estimated_input": 10, "round": 1,
        })
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    remaining = [file_calls(("read", "read_file", READ)), grader()][reserved - 2:]
    provider, sent = scripted(*remaining)
    await execute(store, provider)
    [result] = decisions(store.thread(OWNER, run["thread_id"]))
    assert len(sent) == 4 - reserved
    assert result["attempts"] == len(set(result["request_ids"])) == 4
    if sent:
        assert names(sent[-1]) == {"GraderResponse"}
    if reserved == 2:
        assert names(sent[0]) == GRADER_TOOLS and result["status"] == "passed"
        assert result["checked_references"] == [1]
    else:
        assert result["status"] == "unverified" and not result["checked_references"]


async def test_lost_final_request_cannot_be_repeated_by_replacement_worker(tmp_path):
    store, run = source(tmp_path, DOC)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    provider, sent = scripted(
        file_calls(LIST), file_calls(("where", "glob", {"pattern": "**/*.txt"})),
        file_calls(("read", "read_file", READ)), grader(),
    )

    def lose_lease(req):
        response = provider(req)
        if len(sent) == 4:
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until=0")
            raise httpx.ReadTimeout("Worker stopped after verdict reservation")
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(lose_lease)) as client:
        await verify(store, run, ChatModel(client), ANSWER, time.time() + 20, 999_999)
    assert len(sent) == 4 and names(sent[-1]) == {"GraderResponse"}
    await execute(store, provider)
    detail = store.thread(OWNER, run["thread_id"])
    [result] = decisions(detail)
    assert len(sent) == result["attempts"] == 4
    assert result["status"] == "unverified" and not result["checked_references"]
    assert detail["messages"][-1]["text"] == ANSWER


@pytest.mark.parametrize("read_again", [True, False])
async def test_corrected_draft_gets_a_fresh_budget_and_no_old_observations(tmp_path, read_again):
    store, run = source(tmp_path, DOC)
    store.tool_call(run, "record", {}, {"text": "PRIVATE uninspected"}, "completed", "turn", "other")
    with store.connection(True) as db:
        db.execute("UPDATE run_harness_policy SET trigger=NULL")
    run.update(verification_trigger=None, verification_criteria="Check the corrected totals.")
    draft = "East total 8.\n\nWest total 6."
    assert freeze(store, run, {"state": "completed", "text": draft})
    fixed = "East total 3. West total 6."
    recheck = [file_calls(("fresh", "read_file", READ))] if read_again else []
    provider, sent = scripted(
        file_calls(LIST), file_calls(("query", "grep", {"pattern": "PRIVATE absent"})),
        file_calls(("read", "read_file", READ)), task_grader(False), fixed, *recheck, task_grader(),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        final = await verify(store, run, ChatModel(client), draft, time.time() + 20, 999_999)
    [result] = decisions(store.thread(OWNER, run["thread_id"]))
    assert len(sent) == result["attempts"] + 1 == 6 + read_again
    assert result["revision_attempted"] and not sent[4].get("tools")
    assert "East total 3" in str(sent[4]) and "West revised to 6" in str(sent[4])
    assert "PRIVATE absent" not in str(sent[4:]) and "PRIVATE uninspected" not in str(sent)
    assert names(sent[3]) == {"GraderResponse"} and names(sent[5]) == GRADER_TOOLS
    assert not any(m["role"] == "tool" for m in sent[5]["messages"])
    rounds = [r["round"] for r in events(store, run, "model_request") if r["stage"] == "verification"]
    assert rounds == [1] * 4 + [2] * (1 + read_again)
    assert result["checked_references"] == ([1] if read_again else [])
    assert sum(result["evidence_tools"]["calls"].values()) == int(read_again)
    assert result["status"] == ("passed" if read_again else "unverified")
    assert final == (fixed if read_again else None)
