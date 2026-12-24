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


async def test_fenced_saver_blocks_expired_or_replaced_leases_without_branch_cloning(pg_dsn):
    from langgraph.checkpoint.base import empty_checkpoint

    from agentos import deep_execution
    from agentos.deep_execution import FencedAsyncPostgresSaver
    from agentos.deep_model import BusinessToolError

    assert not hasattr(deep_execution, "clone_checkpoint_branch")

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    responses = iter(
        [
            instruction("write_file", {"file_path": "/notes.md", "content": "v1"}, "w-1"),
            {"content": "Saved v1."},
            instruction(
                "edit_file",
                {"file_path": "/notes.md", "old_string": "v1", "new_string": "v2"},
                "e-2",
            ),
            {"content": "Updated to v2."},
            instruction("read_file", {"file_path": "/notes.md"}, "r-3"),
            {"content": "Confirmed v2."},
        ]
    )

    def transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        last = payload["messages"][-1]
        if last["role"] == "tool" and last.get("tool_call_id") == "r-3":
            assert "v2" in str(last.get("content") or "")
        return reply(next(responses))

    async def noop_tool(name, args):
        return {}

    t1 = store.enqueue(owner, "Turn 1", "fs-t1", agent="general")
    tid = t1["thread_id"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        worker = Worker(store, ChatModel(http), noop_tool)
        assert await worker.once()
        store.enqueue(owner, "Turn 2", "fs-t2", thread=tid)
        assert await worker.once()
        store.enqueue(owner, "Turn 3", "fs-t3", thread=tid)
        assert await worker.once()

    with store.connection() as db:
        distinct_tids = [
            str(r["thread_id"])
            for r in db.execute("SELECT DISTINCT thread_id FROM checkpoints").fetchall()
        ]
    assert distinct_tids == [f"{tid}:general"]

    # Now test atomic lease fencing in FencedAsyncPostgresSaver.aput and aput_writes
    store.enqueue(owner, "Fenced turn", "fs-fence", agent="general")
    claimed = store.claim()
    assert claimed is not None
    stale_expired = dict(claimed)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1 WHERE id = %s", (claimed["id"],))

    async with store.db.async_checkpointer_pool() as pg_pool:
        expired_saver = FencedAsyncPostgresSaver(pg_pool, run=stale_expired)
        cp = empty_checkpoint()
        cp["channel_values"] = {"messages": ["zombie"]}
        cp["channel_versions"] = {"messages": expired_saver.get_next_version(None, None)}
        cfg = {"configurable": {"thread_id": "zombie:general", "checkpoint_ns": ""}}
        with pytest.raises(BusinessToolError, match="superseded"):
            await expired_saver.aput(
                cfg,
                cp,
                {"source": "loop", "step": 1, "parents": {}},
                cp["channel_versions"],
            )
        with pytest.raises(BusinessToolError, match="superseded"):
            await expired_saver.aput_writes(
                {"configurable": {"thread_id": "zombie:general", "checkpoint_ns": "", "checkpoint_id": cp["id"]}},
                [("messages", "zombie-write")],
                task_id="task-z1",
            )

        reclaimed = store.claim()
        assert reclaimed is not None and reclaimed["lease"] != stale_expired["lease"]
        replaced_saver = FencedAsyncPostgresSaver(pg_pool, run=stale_expired)
        with pytest.raises(BusinessToolError, match="superseded"):
            await replaced_saver.aput(
                cfg,
                cp,
                {"source": "loop", "step": 1, "parents": {}},
                cp["channel_versions"],
            )
        with pytest.raises(BusinessToolError, match="superseded"):
            await replaced_saver.aput_writes(
                {"configurable": {"thread_id": "zombie:general", "checkpoint_ns": "", "checkpoint_id": cp["id"]}},
                [("messages", "zombie-write-2")],
                task_id="task-z2",
            )

    with store.connection() as db:
        assert (
            db.execute(
                "SELECT 1 FROM checkpoints WHERE thread_id = 'zombie:general'"
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM checkpoint_blobs WHERE thread_id = 'zombie:general'"
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM checkpoint_writes WHERE thread_id = 'zombie:general'"
            ).fetchone()
            is None
        )


async def test_fenced_saver_rolls_back_aborted_resume_writes_and_resumes_legacy_branch_stream(
    pg_dsn,
):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # Part A: In-place Command(resume=...) __resume__/__error__ writes on a prior-lease
    # checkpoint roll back cleanly via checkpoint_write_journal when an attempt aborts!
    import operator
    from typing import Annotated, TypedDict

    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    from agentos.deep_execution import FencedAsyncPostgresSaver, prepare_checkpoint_stream

    class _AskState(TypedDict):
        log: Annotated[list[str], operator.add]

    should_crash = True

    def _ask_node(state: _AskState) -> dict[str, list[str]]:
        ans = interrupt("Pick city")
        if should_crash:
            raise RuntimeError("crash after in-place __resume__ write")
        return {"log": [f"city:{ans}"]}

    builder = StateGraph(_AskState)
    builder.add_node("ask", _ask_node)
    builder.add_edge(START, "ask")
    builder.add_edge("ask", END)

    t_ask = store.enqueue(owner, "Book flight", "rb-ask-1", agent="general")
    tid_ask = t_ask["thread_id"]
    run_l1 = store.claim()
    assert run_l1 is not None
    stream_tid = prepare_checkpoint_stream(store, run_l1)
    cfg_ask = {"configurable": {"thread_id": stream_tid}}

    async with store.db.async_checkpointer_pool() as pg_pool:
        saver_l1 = FencedAsyncPostgresSaver(pg_pool, run=run_l1)
        g_l1 = builder.compile(checkpointer=saver_l1)
        res_l1 = await g_l1.ainvoke({"log": ["start"]}, cfg_ask, durability="sync")
        iid = res_l1["__interrupt__"][0].id
        snap_l1 = await saver_l1.aget_tuple(cfg_ask)
        assert snap_l1 is not None
        ref_l1 = {
            "lease": run_l1["lease"],
            "checkpoint_id": snap_l1.checkpoint["id"],
            "branch_thread_id": stream_tid,
        }
        store.finish(
            run_l1,
            "waiting",
            "Pick city",
            checkpoint_ref=ref_l1,
            interrupt_id=iid,
            pending_questions=[
                {"question_id": "q-city", "interrupt_id": iid, "text": "Pick city", "options": []}
            ],
        )

        # Claim Attempt 1 (L2) of answering q-city; it writes __resume__='WrongCity' in-place and crashes!
        store.enqueue(owner, "WrongCity", "rb-ans-1", thread=tid_ask, question="q-city")
        run_l2 = store.claim()
        assert run_l2 is not None
        prepare_checkpoint_stream(store, run_l2)
        saver_l2 = FencedAsyncPostgresSaver(pg_pool, run=run_l2)
        g_l2 = builder.compile(checkpointer=saver_l2)
        with pytest.raises(RuntimeError, match="crash after in-place"):
            await g_l2.ainvoke(Command(resume={iid: "WrongCity"}), cfg_ask, durability="sync")

        # Expire L2 so Attempt 2 (L3) reclaims from ref_l1 and supplies 'RightCity'!
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until = 1 WHERE id = %s", (run_l2["id"],))
        run_l3 = store.claim()
        assert run_l3 is not None and run_l3["lease"] != run_l2["lease"]
        prepare_checkpoint_stream(store, run_l3)
        should_crash = False
        saver_l3 = FencedAsyncPostgresSaver(pg_pool, run=run_l3)
        g_l3 = builder.compile(checkpointer=saver_l3)
        res_l3 = await g_l3.ainvoke(Command(resume={iid: "RightCity"}), cfg_ask, durability="sync")
        assert res_l3["log"] == ["start", "city:RightCity"]
        snap_l3 = await saver_l3.aget_tuple(cfg_ask)
        assert snap_l3 is not None
        store.finish(
            run_l3,
            "completed",
            "Booked RightCity.",
            checkpoint_ref={
                "lease": run_l3["lease"],
                "checkpoint_id": snap_l3.checkpoint["id"],
                "branch_thread_id": stream_tid,
            },
        )

    with store.connection() as db:
        j_cnt = db.execute(
            "SELECT COUNT(*) AS n FROM checkpoint_write_journal WHERE thread_id = %s",
            (stream_tid,),
        ).fetchone()
        assert j_cnt is not None and j_cnt["n"] == 0

    async def noop_tool(name, args):
        return {}

    # Part B: Aborted mid-turn virtual file write followed by a NEW follow-up message (not rerun)
    # must resume from Turn 1's committed checkpoint without seeing Turn 2's aborted file!
    turn_step = 0
    read_results: list[str] = []

    def abort_turn_transport(req: httpx.Request) -> httpx.Response:
        nonlocal turn_step
        turn_step += 1
        payload = json.loads(req.content)
        last = payload["messages"][-1]
        if turn_step == 1:
            return reply(instruction("write_file", {"file_path": "/good.txt", "content": "good"}, "w-good"))
        if turn_step == 2:
            return reply({"content": "Turn 1 committed."})
        if turn_step == 3:
            return reply(instruction("write_file", {"file_path": "/aborted.txt", "content": "bad"}, "w-bad"))
        if turn_step in (4, 5, 6):
            return httpx.Response(503, headers={"Retry-After": "0"})
        if turn_step == 7:
            return reply(instruction("ls", {"path": "/"}, "ls-after-abort"))
        assert last["role"] == "tool" and last.get("tool_call_id") == "ls-after-abort"
        read_results.append(str(last.get("content") or ""))
        return reply({"content": "Turn 3 clean."})

    t_ab = store.enqueue(owner, "Start clean", "rb-ab-1", agent="general")
    tid_ab = t_ab["thread_id"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(abort_turn_transport)) as http:
        worker = Worker(store, ChatModel(http), noop_tool)
        assert await worker.once()
        store.enqueue(owner, "Aborted turn", "rb-ab-2", thread=tid_ab)
        assert await worker.once()
        assert store.thread(owner, tid_ab)["status"] == "failed"
        store.enqueue(owner, "Fresh follow-up", "rb-ab-3", thread=tid_ab)
        assert await worker.once()

    assert store.thread(owner, tid_ab)["status"] == "completed"
    assert read_results and "good.txt" in read_results[0] and "aborted.txt" not in read_results[0]

    # Part C: Legacy pre-upgrade `{thread_id}:{old_lease}` branch_thread_id resumes seamlessly!
    leg_step = 0

    def legacy_transport(req: httpx.Request) -> httpx.Response:
        nonlocal leg_step
        leg_step += 1
        if leg_step == 1:
            return reply(instruction("ask_user", {"text": "Confirm legacy?"}, "ask-leg"))
        return reply({"content": "Legacy resumed!"})

    t_leg = store.enqueue(owner, "Legacy thread", "rb-leg-1", agent="general")
    tid_leg = t_leg["thread_id"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(legacy_transport)) as http:
        worker = Worker(store, ChatModel(http), noop_tool)
        assert await worker.once()
        w_leg = store.thread(owner, tid_leg)
        assert w_leg["status"] == "waiting"
        legacy_btid = f"{tid_leg}:legacy_preupgrade_lease"
        with store.connection(True) as db:
            for tbl in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                db.execute(
                    f"UPDATE {tbl} SET thread_id = %s WHERE thread_id = %s",
                    (legacy_btid, f"{tid_leg}:general"),
                )
            db.execute(
                """UPDATE thread_checkpoints
                   SET checkpoint_ref = jsonb_set(checkpoint_ref, '{branch_thread_id}', to_jsonb(%s::text))
                   WHERE task = %s""",
                (legacy_btid, t_leg["id"]),
            )
        store.enqueue(owner, "Yes", "rb-leg-2", thread=tid_leg, question=w_leg["question_id"])
        assert await worker.once()

    done_leg = store.thread(owner, tid_leg)
    assert done_leg["status"] == "completed"
    assert done_leg["messages"][-1]["text"] == "Legacy resumed!"


async def test_interleaved_parent_and_child_writes_rollback_independently(pg_dsn, monkeypatch):
    """A child resume may still be serializing when its parent stores an error."""
    import asyncio

    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from agentos.deep_execution import FencedAsyncPostgresSaver, prepare_checkpoint_stream

    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Start", "start", agent="general")["thread_id"]
    first = store.claim()
    stream = prepare_checkpoint_stream(store, first)
    async with store.db.async_checkpointer_pool() as pool:
        initial = FencedAsyncPostgresSaver(pool, run=first)
        root = await initial.aput(
            {"configurable": {"thread_id": stream, "checkpoint_ns": ""}},
            empty_checkpoint(),
            {"source": "loop", "step": 1, "parents": {}},
            {},
        )
        root_id = root["configurable"]["checkpoint_id"]
        child = await initial.aput(
            {"configurable": {"thread_id": stream, "checkpoint_ns": "tools:child"}},
            empty_checkpoint(),
            {"source": "loop", "step": 1, "parents": {"": root_id}},
            {},
        )
        await initial.aput_writes(child, [("__interrupt__", "city")], "ask")
        store.finish(
            first,
            "completed",
            "Saved",
            checkpoint_ref={
                "lease": first["lease"],
                "checkpoint_id": root_id,
                "branch_thread_id": stream,
            },
        )
        store.enqueue(owner, "Resume", "resume", thread=thread)
        attempt = store.claim()
        saver = FencedAsyncPostgresSaver(pool, run=attempt)
        serializing = asyncio.Event()
        release = asyncio.Event()
        save = AsyncPostgresSaver.aput_writes

        async def interleave(self, config, writes, task_id, task_path=""):
            if task_id == "ask":
                serializing.set()
                await release.wait()
            await save(self, config, writes, task_id, task_path)

        monkeypatch.setattr(AsyncPostgresSaver, "aput_writes", interleave)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            tasks.create_task(
                saver.aput_writes(child, [("__resume__", "old answer"), ("messages", "old")], "ask")
            )
            await serializing.wait()
            await saver.aput_writes(root, [("__error__", "failed")], "parent")
            release.set()

        # A replacement Worker must see exactly the pre-attempt interrupt.
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=1 WHERE id=%s", (attempt["id"],))
        replacement = store.claim()
        assert replacement["lease"] != attempt["lease"]
        prepare_checkpoint_stream(store, replacement)
        restored = FencedAsyncPostgresSaver(pool, run=replacement)
        assert (await restored.aget_tuple(root)).pending_writes == []
        assert (await restored.aget_tuple(child)).pending_writes == [("ask", "__interrupt__", "city")]
