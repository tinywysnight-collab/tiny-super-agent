"""In-place checkpoint rerun (`POST /api/tasks/{task}/rerun`) and write-ambiguity protection tests."""

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


async def test_rerun_resumes_at_rubric_after_agent_without_rerunning_main_agent_or_tools(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # Allow 2 model calls per run: Run 1 uses call 1 (weather tool) + call 2 (full PR report),
    # then hits run_turn_limit when RubricMiddleware.after_agent tries call 3!
    reviewer = store.save_agent(
        owner,
        {
            "name": "Reviewer",
            "instructions": "Fetch data and write report.",
            "model": "",
            "tools": ["weather"],
            "harness_limits": {"max_model_calls": 2},
        },
    )
    task = store.enqueue(
        owner,
        "Write Shanghai report.\n/verify Confirm 18C temperature.",
        "rr-1",
        agent=reviewer["id"],
    )

    tool_invocations = 0

    async def weather_tool(name, args):
        nonlocal tool_invocations
        tool_invocations += 1
        return {"city": args["city"], "temp_c": 18}

    main_calls = 0
    grader_calls = 0

    def transport(req: httpx.Request) -> httpx.Response:
        nonlocal main_calls, grader_calls
        payload = json.loads(req.content)
        sys_text = payload["messages"][0]["content"]
        if sys_text.startswith("You are a grader."):
            grader_calls += 1
            return reply(
                instruction(
                    "GraderResponse",
                    {
                        "result": "satisfied",
                        "explanation": "18C confirmed.",
                        "criteria": [{"name": "Confirm 18C", "passed": True}],
                    },
                    "gv-ok",
                )
            )
        main_calls += 1
        if main_calls == 1:
            return reply(instruction("weather", {"city": "Shanghai"}, "wx-once"))
        return reply({"content": "# Shanghai Weather Report\n\nObserved temperature: 18C."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), weather_tool).once()

    failed = store.thread(owner, task["thread_id"])
    assert failed["status"] == "failed"
    assert failed["messages"][-1]["text"] == "run_turn_limit"
    assert "# Shanghai Weather Report" in failed["messages"][-2]["text"]
    assert failed["messages"][-2]["unverified"] is True
    assert failed["can_rerun"] is True
    assert tool_invocations == 1
    assert main_calls == 2
    assert grader_calls == 0

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        r1 = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "rerun-req-1"})
        assert r1.status_code == 200
        # Idempotent duplicate request_id returns same queued task without creating another run.
        r2 = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "rerun-req-1"})
        assert r2.status_code == 200 and r2.json()["id"] == task["id"]

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), weather_tool).once()
        assert not await Worker(store, ChatModel(http), weather_tool).once()

    recovered = store.thread(owner, task["thread_id"])
    assert recovered["status"] == "completed"
    assert "# Shanghai Weather Report" in recovered["messages"][-1]["text"]
    assert not recovered["messages"][-1].get("unverified")
    # Zero duplicate user messages, zero re-execution of weather tool or main agent!
    assert [m["role"] for m in recovered["messages"]].count("user") == 1
    assert tool_invocations == 1
    assert main_calls == 2
    assert grader_calls == 1


async def test_rerun_resumes_failed_parallel_subagent_without_rerunning_completed_sibling_or_tools(
    pg_dsn,
):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    parent = store.save_agent(
        owner,
        {
            "name": "Coordinator",
            "instructions": "Coordinate alpha and beta.",
            "model": "",
            "tools": ["weather", "github_readme"],
        },
    )
    task = store.enqueue(owner, "Run alpha and beta", "sub-rr", agent=parent["id"])

    tool_counts = {"weather": 0, "github_readme": 0}

    async def business_tool(name, args):
        tool_counts[name] += 1
        return {"tool": name, "ok": True}

    fail_beta = True

    def transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        msgs = payload["messages"]
        user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
        prompt0 = user_texts[0] if user_texts else ""
        last = msgs[-1]
        if prompt0.startswith("Alpha work"):
            if last["role"] == "user":
                return reply(instruction("weather", {"city": "Shanghai"}, "ca-1"))
            return reply({"content": "Alpha result ready."})
        if prompt0.startswith("Beta work"):
            if last["role"] == "user":
                return reply(instruction("github_readme", {"repo": "octo/app"}, "cb-1"))
            if fail_beta:
                return httpx.Response(503, headers={"Retry-After": "0"})
            return reply({"content": "Beta result ready."})
        if last["role"] == "user":
            return reply(
                {
                    "tool_calls": [
                        *instruction(
                            "task",
                            {"description": "Alpha work", "subagent_type": "general-purpose"},
                            "t-a",
                        )["tool_calls"],
                        *instruction(
                            "task",
                            {"description": "Beta work", "subagent_type": "general-purpose"},
                            "t-b",
                        )["tool_calls"],
                    ]
                }
            )
        return reply({"content": "Both alpha and beta succeeded after rerun."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), business_tool).once()

    d_failed = store.thread(owner, task["thread_id"])
    assert d_failed["status"] == "failed"
    assert d_failed["messages"][-1]["text"] == "model_http_503"
    assert tool_counts == {"weather": 1, "github_readme": 1}

    fail_beta = False
    store.rerun(owner, task["id"], "rerun-sub-1")
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), business_tool).once()

    d_done = store.thread(owner, task["thread_id"])
    assert d_done["status"] == "completed"
    assert d_done["messages"][-1]["text"] == "Both alpha and beta succeeded after rerun."
    # Neither Sub Alpha's weather tool NOR Sub Beta's already-completed github_readme tool re-ran!
    assert tool_counts == {"weather": 1, "github_readme": 1}


async def test_rerun_blocks_uncertain_writes_and_enforces_membership(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.add_member("outsider", "secret-pass")

    # Non-read-only tool timeout -> tool_outcome_unknown -> rerun blocked with HTTP 409!
    task = store.enqueue(owner, "Mutate remote state", "mut-1", agent="general")

    async def timeout_write(name, args):
        raise httpx.ReadTimeout("write timed out in flight")

    seq = iter([instruction("weather", {"city": "Shanghai"}, "w-1")])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(next(seq)))) as http:
        assert await Worker(store, ChatModel(http), timeout_write).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "failed"
    assert detail["messages"][-1]["text"] == "tool_outcome_unknown"
    assert detail["can_rerun"] is False
    assert detail["rerun_blocked_reason"] == "rerun_write_outcome_unknown"

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        blocked = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "try-blocked"})
        assert blocked.status_code == 409
        assert blocked.json() == {"error": "rerun_write_outcome_unknown"}

        # Completed task cannot be rerun (409 task_not_failed).
        ok_task = store.enqueue(owner, "Simple", "ok-1", agent="general")
        store.finish(store.claim(), "completed", "Done.")
        not_failed = api.post(
            f"/api/tasks/{ok_task['id']}/rerun", json={"request_id": "try-completed"}
        )
        assert not_failed.status_code == 409
        assert not_failed.json() == {"error": "task_not_failed"}

        # Non-member of a failed task receives 404.
        other_task = store.enqueue(owner, "Private failure", "priv-1", agent="general")
        store.finish(store.claim(), "failed", "model_http_503")
        api.post(
            "/api/login", json={"username": "outsider", "password": "secret-pass"}
        ).raise_for_status()
        denied = api.post(
            f"/api/tasks/{other_task['id']}/rerun", json={"request_id": "outsider-try"}
        )
        assert denied.status_code == 404

        # Pre-upgrade legacy pr_approval_runs reject rerun with 409 retired_pr_approval,
        # while a normal follow-up message on the same thread succeeds cleanly.
        store.add_member("teammate", "team-pass")
        pr_task = store.enqueue(owner, "Track PR #7", "pr-init", agent="general")
        init_run = store.claim()
        store.finish(init_run, "completed", "Tracking active.")
        store.invite(owner, pr_task["thread_id"], "teammate")
        pr_run_task = store.enqueue(
            owner, "Approved PR review", "pr-approved-run", thread=pr_task["thread_id"]
        )
        approved_run = store.claim()
        with store.connection(True) as db:
            msg_seq = db.execute(
                "SELECT seq FROM messages WHERE task=%s ORDER BY seq DESC LIMIT 1",
                (pr_task["id"],),
            ).fetchone()["seq"]
            db.execute(
                """CREATE TABLE IF NOT EXISTS pr_approval_runs(
                       run TEXT PRIMARY KEY REFERENCES runs(id), action BIGINT NOT NULL
                   )"""
            )
            db.execute("INSERT INTO pr_approval_runs VALUES (%s,%s)", (approved_run["id"], msg_seq))
        store.finish(approved_run, "failed", "model_http_503")

        login(api)
        detail = api.get(f"/api/threads/{pr_task['thread_id']}").json()
        assert detail["can_rerun"] is False
        assert detail["rerun_blocked_reason"] == "retired_pr_approval"
        blocked = api.post(
            f"/api/tasks/{pr_run_task['id']}/rerun", json={"request_id": "owner-pr-rerun"}
        )
        assert blocked.status_code == 409
        assert blocked.json() == {"error": "retired_pr_approval"}

        follow_up = api.post(
            f"/api/threads/{pr_task['thread_id']}/messages",
            json={"text": "Continue normal chat", "request_id": "normal-after-retired"},
        )
        assert follow_up.status_code == 200


@pytest.mark.parametrize(("seconds", "calls"), [(7, 6), (4, 2)])
def test_peer_budget_survives_takeover_without_debiting_idle_time(pg_dsn, seconds, calls):
    from agentos.deep_model import RunBudget

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.enqueue(owner, "Consult", "budget", agent="general")
    first = store.claim()
    with store.connection(True) as db:
        db.execute(
            """UPDATE runs SET state='continued', lease=NULL, lease_until=NULL, active_seconds=%s,
               sleep_seconds_reserved=10, active_since=NULL WHERE id=%s""",
            (seconds, first["id"]),
        )
        db.execute(
            """INSERT INTO runs(id,task,ws,author,request_id,input,state,resumed_from_run,
               peer_resume,agent_id,version,first_started_at,active_seconds,human_turn_epoch,resume_payload)
               SELECT 'automatic',task,ws,author,'next','','queued',id,TRUE,agent_id,version,1,3,human_turn_epoch,'{}'
               FROM runs WHERE id=%s""",
            (first["id"],),
        )
        db.execute(
            "INSERT INTO run_model_requests VALUES (%s,'a',%s),('automatic','a',%s)",
            (first["id"], calls * 2 // 3, calls - calls * 2 // 3),
        )
        db.execute(
            """INSERT INTO model_calls(id, run, model, input, output)
                      VALUES ('a',%s,'fixture',100,5), ('b','automatic','fixture',50,3)""",
            (first["id"],),
        )
    resumed = store.claim()
    assert resumed["budget_owner"] == first["id"]
    for _ in range(2):
        budget = RunBudget.from_run(resumed, store)
        assert budget.calls_reserved == calls
        assert budget.input_tokens_settled == budget.input_tokens_reserved == 150
        assert seconds + 2.95 <= time.monotonic() - budget.started_at <= seconds + 4
        assert store.get_sleep_seconds_reserved(resumed["id"]) == 10
        assert store.renew(resumed)
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=1, active_since=1 WHERE id='automatic'")
        expired = resumed
        resumed = store.claim()
        assert not store.renew(expired)


def test_peer_park_transaction_and_takeover(pg_dsn, monkeypatch):
    from agentos import peer_waits

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace", "username": "owner"}
    parent = store.enqueue(user, "Review", "pw-07", agent="general")
    reviewer = store.save_agent(user, {"name": "Reviewer", "instructions": "Review", "tools": []})
    store.invite_thread_agent(user, parent["thread_id"], reviewer["id"])
    first = store.claim()

    def suspend(run):
        store.finish(
            run,
            "awaiting_children",
            "",
            checkpoint_ref={"lease": run["lease"], "checkpoint_id": "checkpoint"},
            cancel_checkpoint={"lease": "cancel", "checkpoint_id": "clean"},
            peer_calls=[
                {
                    "call_id": "consult",
                    "interrupt_id": "wait",
                    "model_turn": "turn",
                    "mode": "parallel",
                    "prompt": "Review",
                    "agent_ids": [reviewer["id"]],
                }
            ],
        )

    park = peer_waits.park

    def crash(*args):
        park(*args)
        raise RuntimeError("before park commit")

    with monkeypatch.context() as m:
        m.setattr(peer_waits, "park", crash)
        with pytest.raises(RuntimeError, match="before park commit"):
            suspend(first)
    with store.connection(True) as db:
        for table in ("peer_barriers", "peer_batches", "tool_calls", "task_work_items"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
        db.execute("UPDATE runs SET lease_until=1 WHERE id=%s", (first["id"],))
    retry = store.claim()
    assert retry["lease"] != first["lease"]
    suspend(retry)
    store.close()
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    suspend(first)
    peer = store.claim()
    assert peer["agent_id"] == reviewer["id"] and not store.claim()
    store.finish(peer, "completed", "SEC-41")
    original = store.claim()
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=1 WHERE id=%s", (original["id"],))
    replacement = store.claim()
    assert replacement["id"] == original["id"] and replacement["lease"] != original["lease"]
    assert replacement["resume_payload"]["wait"]["results"][0]["answer"] == "SEC-41"
    store.finish(original, "completed", "STALE")
    store.finish(replacement, "completed", "Summary")
    assert not store.claim()
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM peer_batches").fetchone()["n"] == 1
        assert db.execute("SELECT count(*) AS n FROM runs WHERE peer_resume").fetchone()["n"] == 1
        assert not db.execute("SELECT 1 FROM messages WHERE text='STALE'").fetchone()


def test_peer_panel_only_accepts_known_faults_and_blocks_target_claims():
    from peer_scenarios import PeerScenarios, block_claim

    scenario = PeerScenarios.__new__(PeerScenarios)
    scenario.task = None
    assert scenario._control({"peer_case": "PW-07", "fault": "typo"}) == {
        "error": "unsupported_fault"
    }
    first = {"peer_resume": False, "trigger_kind": "agent_handoff", "mode": "agent"}
    resumed = {**first, "peer_resume": True}
    assert block_claim("only_target", first)
    assert not block_claim("only_target", resumed)
    assert block_claim("before_continuation", resumed)
    assert not block_claim("before_continuation", first)
    assert not block_claim("before_continuation", {**resumed, "mode": "rerun"})
    assert not block_claim("released", resumed)


async def test_zombie_worker_late_completion_keeps_rerun_blocked_and_rerun_chain_uses_single_query(
    pg_dsn, monkeypatch
):
    from agentos.deep_model import BusinessToolError
    from agentos.pending_writes import (
        check_existing_write_across_rerun_chain,
        complete_write,
        release_write,
        reserve_write,
        write_keys,
    )

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1. Worker 1 reserves pending write and stalls past lease expiry; Worker 2 reclaims and settles uncertain;
    #    Zombie Worker 1 late complete_write / release_write fails and rerun stays blocked (409).
    task = store.enqueue(owner, "Create cutover ticket", "nd04-1", agent="general")
    w1_run = store.claim()
    assert w1_run is not None
    ck, ik = write_keys(w1_run, "weather", "c-cutover", "m-1", {"city": "Shanghai"})
    reserve_write(store, w1_run, ck, "weather", ik, "h-cutover")
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (w1_run["id"],))

    async def unused_tool(name, args):
        pytest.fail("Worker 2 must not re-dispatch orphaned external write")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("Worker 2 must not call model"))
    ) as http:
        assert await Worker(store, ChatModel(http), unused_tool).once()

    # Late zombie Worker 1 receives HTTP 200 or 400 and attempts complete_write / release_write
    with pytest.raises(BusinessToolError, match="superseded"):
        complete_write(store, w1_run, ck, {"city": "Shanghai", "temp_c": 20})
    with pytest.raises(BusinessToolError, match="superseded"):
        release_write(store, w1_run, ck)

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        detail = api.get(f"/api/threads/{task['thread_id']}").json()
        assert detail["status"] == "failed"
        assert detail["messages"][-1]["text"] == "tool_outcome_unknown"
        assert detail["can_rerun"] is False
        assert detail["rerun_blocked_reason"] == "rerun_write_outcome_unknown"

        rerun_res = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "nd04-rerun"})
        assert rerun_res.status_code == 409
        assert rerun_res.json() == {"error": "rerun_write_outcome_unknown"}

        follow_res = api.post(
            f"/api/threads/{task['thread_id']}/messages",
            json={"text": "Check ticket status manually", "request_id": "nd04-followup"},
        )
        assert follow_res.status_code == 200
        follow_run = store.claim()
        assert follow_run is not None and follow_run["task"] == task["id"]
        store.finish(follow_run, "completed", "Checked status manually.")

    # 2. check_existing_write_across_rerun_chain resolves ancestor completed write in ONE single transaction.
    t_chain = store.enqueue(owner, "Chain write", "nd04-chain", agent="general")
    r_orig = store.claim()
    assert r_orig is not None
    orig_ck, orig_ik = write_keys(r_orig, "weather", "c-anc", "m-anc", {"city": "Tokyo"})
    reserve_write(store, r_orig, orig_ck, "weather", orig_ik, "h-tokyo")
    complete_write(store, r_orig, orig_ck, {"city": "Tokyo", "temp_c": 15})
    store.finish(
        r_orig,
        "failed",
        "model_http_503",
        failed_checkpoint_ref={"lease": r_orig["lease"], "checkpoint_id": "cp-1"},
    )
    store.rerun(owner, t_chain["id"], "nd04-chain-rerun")
    r_rerun = store.claim()
    assert r_rerun is not None and r_rerun.get("resumed_from_run") == r_orig["id"]

    conn_opens = 0
    real_conn = store.connection

    def counting_connection(write: bool = False):
        nonlocal conn_opens
        conn_opens += 1
        return real_conn(write)

    monkeypatch.setattr(store, "connection", counting_connection)
    found, cached = check_existing_write_across_rerun_chain(
        store, r_rerun, "weather", "c-anc", "m-anc", {"city": "Tokyo"}
    )
    assert found is True
    assert cached == {"city": "Tokyo", "temp_c": 15}
    assert conn_opens == 1



@pytest.mark.parametrize("probe", ["check", "chain", "reserve"])
def test_pending_write_promoted_to_uncertain_survives_outcome_unknown(pg_dsn, probe):
    from agentos.deep_model import BusinessToolError
    from agentos.pending_writes import (
        check_existing_write,
        check_existing_write_across_rerun_chain,
        reserve_write,
        write_keys,
    )

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.enqueue(owner, "Create ticket", f"i22-{probe}", agent="general")
    run = store.claim()
    assert run is not None
    args = {"city": "Shanghai"}
    ck, ik = write_keys(run, "weather", "c-i22", "m-i22", args)
    assert reserve_write(store, run, ck, "weather", ik, "h-i22") == (True, None)

    with pytest.raises(BusinessToolError, match="tool_outcome_unknown"):
        if probe == "check":
            check_existing_write(store, run, ck)
        elif probe == "chain":
            check_existing_write_across_rerun_chain(store, run, "weather", "c-i22", "m-i22", args)
        else:
            reserve_write(store, run, ck, "weather", ik, "h-i22")

    with store.connection() as db:
        row = db.execute(
            "SELECT state FROM pending_tool_writes WHERE task = %s AND call_key = %s",
            (run["task"], ck),
        ).fetchone()
    assert row is not None and row["state"] == "uncertain"
