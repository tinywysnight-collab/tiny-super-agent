"""Manual recovery is an authorized, separately metered continuation of the same answer."""

import asyncio
import json

import httpx
import pytest
from test_answer_verification import decisions, execute, setup
from test_evidence_handoff import REF, check, frozen
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_workspace_delegation_graph import OWNER

from agentos import batch_budget
from agentos.api import create_app
from agentos.review_workflow import Node, Plan
from agentos.store import Store

pytestmark = pytest.mark.raw_requests


async def submit(store, detail, *, member="owner", **changes):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(store)), base_url="http://test",
        headers={"X-Workspace-Request": "1"},
    ) as client:
        login = await client.post("/api/login", json={"username": member, "password": "test"})
        login.raise_for_status()
        body = {"run_id": detail["execution_log"][-1]["run"], **changes}
        return await client.post(f"/api/tasks/{detail['id']}/retry-verification", json=body)


def stage(detail, expected):
    assert detail["verification_retry"] == {"run_id": detail["execution_log"][-1]["run"],
                                            "stage": expected}
    assert "PRIVATE" not in json.dumps(detail)


async def fail(store, point="grader"):
    thread = start(store)
    prefix = {"grader": [], "revision": [grader(False)], "recheck": [grader(False), FIXED]}[point]
    handler, _ = scripted(DRAFT, *prefix, httpx.Response(503))
    await execute(store, handler)
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "completed" and detail["messages"][-1]["text"] == DRAFT
    assert decisions(detail)[0]["status"] == "unverified"
    return detail


@pytest.mark.parametrize("point", ["grader", "revision", "recheck"])
async def test_resume_through_api_and_next_langgraph_turn(tmp_path, point):
    store = setup(tmp_path, designated=False)
    original = await fail(store, point)
    stage(original, point)
    assert FIXED not in str(original)
    queued = await submit(store, original)
    assert queued.status_code == 200
    result = queued.json()
    assert result == {"thread_id": original["thread_id"], "run_id": result["run_id"],
                      "stage": point, "status": "queued"}
    assert not store.thread(OWNER, result["thread_id"]).get("verification_retry")
    steps = {"grader": [grader(False), FIXED, grader()], "revision": [FIXED, grader()], "recheck": [grader()]}
    model, sent = scripted(*steps[point])
    await execute(Store(store.cfg), model)
    assert len(sent) == len(steps[point])
    detail = store.thread(OWNER, result["thread_id"])
    assert decisions(detail)[0]["status"] == "passed" and not detail.get("verification_retry")
    assert [m["text"] for m in detail["messages"] if m["role"] == "assistant"] == [DRAFT, FIXED]
    assert "PRIVATE" not in json.dumps(detail) and detail["calls"] == []
    history = detail["execution_log"]
    assert len(history) == 2 and history[1]["run"] == result["run_id"]
    link = history[1]["events"][0]["data"]
    assert link["retry_of"] == history[0]["run"] and link["stage"] == point
    assert link["mode"] == "verification_retry"
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM run_harness_policy WHERE candidate IS NOT NULL").fetchone()
    store.enqueue(OWNER, "What did you return?", "next", thread=result["thread_id"])
    model, sent = scripted("Seven", grader())
    await execute(Store(store.cfg), model)
    context = [m.get("content") for m in sent[0]["messages"]]
    assert FIXED in context and DRAFT not in context


async def test_only_initiator_and_one_winner(tmp_path):
    store = setup(tmp_path, designated=False)
    detail = await fail(store)
    for member in ("viewer", "outsider"):
        store.add_member(member, "test")
    store.invite(OWNER, detail["thread_id"], "viewer")
    with store.connection() as db:
        viewer = dict(db.execute("SELECT id,ws FROM users WHERE username='viewer'").fetchone())
    assert not store.thread(viewer, detail["thread_id"]).get("verification_retry")
    assert (await submit(store, detail, member="viewer")).status_code == 403
    assert (await submit(store, detail, member="outsider")).status_code == 404
    assert (await submit(store, detail, stage="recheck")).status_code == 422
    attempts = await asyncio.gather(submit(store, detail), submit(store, detail))
    assert sorted(r.status_code for r in attempts) == [200, 409]
    assert len(store.thread(OWNER, detail["thread_id"])["execution_log"]) == 2


@pytest.mark.parametrize("condition", ["superseded", "pending", "legacy", "negative"])
async def test_ineligible_trials_have_no_action(tmp_path, condition):
    store = setup(tmp_path, designated=False)
    if condition == "negative":
        thread = start(store)
        await execute(store, scripted(DRAFT, grader(False), FIXED, grader(False))[0])
        detail = store.thread(OWNER, thread)
    else:
        detail = await fail(store)
        if condition == "superseded":
            store.enqueue(OWNER, "Follow up", "next", thread=detail["thread_id"])
        else:
            with store.connection(True) as db:
                if condition == "pending":
                    db.execute("INSERT INTO pending_tool_writes VALUES ('w',?,'t','d',NULL)", (detail["id"],))
                else:
                    db.execute("UPDATE run_harness_policy SET candidate=NULL")
    assert not store.thread(OWNER, detail["thread_id"]).get("verification_retry")
    assert (await submit(store, detail)).status_code == 409
    if condition == "superseded":
        with store.connection() as db:
            assert not db.execute("SELECT 1 FROM run_harness_policy WHERE candidate IS NOT NULL").fetchone()


async def test_spending_across_repeated_manual_attempts(tmp_path):
    store = setup(tmp_path, designated=False)
    detail = await fail(store)
    first = detail
    for _ in range(2):
        assert (await submit(store, detail)).status_code == 200
        await execute(store, scripted(httpx.Response(503))[0])
        detail = store.thread(OWNER, detail["thread_id"])
        stage(detail, "grader")
    assert (await submit(store, first)).status_code == 409
    assert (await submit(store, detail)).status_code == 200
    run = store.claim()
    with store.connection() as db:
        assert batch_budget.used_for_run(db, run) == sum(
            batch_budget.used_for_run(db, {"id": h["run"]}) for h in detail["execution_log"]
        ) > 0
        assert db.execute("SELECT count(*) FROM run_harness_policy WHERE candidate IS NOT NULL").fetchone()[0] == 1


@pytest.mark.parametrize("when", ["before", "after", "changed", "lost_member", "during"])
async def test_recheck_validates_evidence_and_membership_again(tmp_path, when):
    store, origin = frozen(tmp_path, [REF], answer=DRAFT)
    await check(store, origin, grader(False), FIXED, httpx.Response(503), answer=DRAFT)
    store.finish(origin, "completed", DRAFT)
    detail = store.thread(OWNER, origin["thread_id"])
    stage(detail, "recheck")
    if when == "before":
        with store.connection(True) as db:
            db.execute("UPDATE mcp_tools SET active=0")
        assert not store.thread(OWNER, origin["thread_id"]).get("verification_retry")
        assert (await submit(store, detail)).status_code == 409
        return
    assert (await submit(store, detail)).status_code == 200
    sql = {
        "after": "UPDATE mcp_tools SET active=0",
        "changed": "UPDATE tool_calls SET result='{}'",
        "lost_member": "DELETE FROM task_members",
    }
    if when in sql:
        with store.connection(True) as db:
            db.execute(sql[when])
    model, sent = scripted(grader())

    def provider(req):
        if when == "during":
            with store.connection(True) as db:
                db.execute("DELETE FROM task_members")
        return model(req)

    await execute(store, provider)
    assert len(sent) == int(when == "during")
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM messages WHERE text=?", (FIXED,)).fetchone()
        assert not db.execute("SELECT 1 FROM run_harness_policy WHERE candidate IS NOT NULL").fetchone()


async def test_worker_cannot_reopen_reserved_manual_correction(tmp_path):
    store = setup(tmp_path, designated=False)
    detail = await fail(store, "revision")
    assert (await submit(store, detail)).status_code == 200
    model, sent = scripted(FIXED, grader())

    def interrupt(request):
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
        return model(request)

    await execute(store, interrupt)
    await execute(Store(store.cfg), model)
    assert len(sent) == 1 and not sent[0].get("tools")
    current = store.thread(OWNER, detail["thread_id"])
    assert current["messages"][-1]["text"] == DRAFT and decisions(current)[0]["status"] == "unverified"


@pytest.mark.parametrize("shared", [True, False])
async def test_original_ceiling_survives_an_explicit_attempt(tmp_path, shared):
    store = setup(tmp_path, designated=False)
    if shared:
        plan = Plan([Node("general", "")], Node("general", "Use the numeric value."))
        origin = store.enqueue(OWNER, "Return seven.", "workflow", agent="general",
                               review_plan=plan, verification_criteria="Use the reported value.")
        child = store.claim()
        assert child["review_stage"] == "review"
        store.model_call(child, "cost", child["model"], 2500, 3)
        store.finish(child, "completed", "It is seven.")
        await execute(store, scripted(DRAFT, httpx.Response(503))[0])
        detail = store.thread(OWNER, origin["thread_id"])
    else:
        detail = await fail(store)
    stage(detail, "grader")
    assert (await submit(store, detail)).status_code == 200
    run = store.claim()
    assert run["verification_origin"] == detail["execution_log"][-1]["run"]
    with store.connection(True) as db:
        spent = batch_budget.used_for_run(db, run)
        assert spent > 0
        if shared:
            assert run["review_stage"] == "verify" and run["verification_criteria"] == "Use the reported value."
            assert run["delegation_results"][0]["answer"] == "It is seven."
            assert batch_budget.used(db, run) == spent + 2500
            spent += 2500
        db.execute("INSERT OR REPLACE INTO agent_harness_limits VALUES ('general',1,?)",
                   (json.dumps({"input_limit": spent + 2}),))
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    model, sent = scripted(grader())
    await execute(store, model)
    result = store.thread(OWNER, detail["thread_id"])
    assert not sent and not result.get("verification_retry")
    [decision] = decisions(result)
    assert decision["reason"] == "verification_budget"
    assert decision["grade_detail"] == ("shared_input_limit" if shared else "run_input_limit")


async def test_consumed_child_has_no_recovery_action(tmp_path):
    store = setup(tmp_path, designated=False)
    plan = Plan([Node("general", "")], Node("general", ""))
    store.enqueue(OWNER, "Return seven.", "workflow", agent="general", review_plan=plan)
    await execute(store, scripted(DRAFT, httpx.Response(503))[0])
    with store.connection() as db:
        thread = db.execute("SELECT thread_id FROM tasks t JOIN delegated_tasks d ON d.child_task=t.id").fetchone()[0]
    child = store.thread(OWNER, thread)
    assert child["assignment_closed"] and not child.get("verification_retry")
    assert (await submit(store, child)).status_code in (404, 409)


async def test_revocation_between_verdict_and_delivery_does_not_commit_correction(tmp_path, monkeypatch):
    store = setup(tmp_path, designated=False)
    detail = await fail(store, "recheck")
    assert (await submit(store, detail)).status_code == 200
    finish = store.finish

    def revoke_before_finish(run, *args, **kwargs):
        with store.connection(True) as db:
            db.execute("DELETE FROM task_members")
        finish(run, *args, **kwargs)

    monkeypatch.setattr(store, "finish", revoke_before_finish)
    await execute(store, scripted(grader())[0])
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM messages WHERE text=?", (FIXED,)).fetchone()
        ref = json.loads(db.execute("SELECT checkpoint_ref FROM thread_checkpoints").fetchone()[0])
        assert "revision" not in ref


async def test_changed_binding_before_send_stops_manual_grade(tmp_path, monkeypatch):
    store = setup(tmp_path, designated=False)
    detail = await fail(store)
    target = (await submit(store, detail)).json()["run_id"]
    claim = store.claim

    def change_model(*args, **kwargs):
        run = claim(*args, **kwargs)
        with store.connection(True) as db:
            db.execute("UPDATE run_model_bindings SET model='new' WHERE run=?", (target,))
        return run

    monkeypatch.setattr(store, "claim", change_model)
    model, sent = scripted(grader())
    await execute(store, model)
    assert not sent
