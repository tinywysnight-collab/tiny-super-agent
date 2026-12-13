"""In-place checkpoint rerun (`POST /api/tasks/{task}/rerun`) and write-ambiguity protection tests."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


async def test_rerun_resumes_at_rubric_after_agent_without_rerunning_main_agent_or_tools(tmp_path):
    store = Store(Settings(tmp_path / "rerun_rubric.sqlite", password="testing-secret"))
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
    tmp_path,
):
    store = Store(Settings(tmp_path / "rerun_sub.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    sub_a = store.save_agent(
        owner,
        {"name": "Sub Alpha", "instructions": "Run alpha.", "model": "", "tools": ["weather"]},
    )
    sub_b = store.save_agent(
        owner,
        {
            "name": "Sub Beta",
            "instructions": "Run beta.",
            "model": "",
            "tools": ["github_readme"],
        },
    )
    parent = store.save_agent(
        owner,
        {
            "name": "Coordinator",
            "instructions": "Coordinate alpha and beta.",
            "model": "",
            "tools": [],
            "delegate_ids": [sub_a["id"], sub_b["id"]],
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
        sys_text = payload["messages"][0]["content"]
        last = payload["messages"][-1]
        if "Coordinate alpha and beta." in sys_text:
            if last["role"] == "user":
                return reply(
                    {
                        "tool_calls": [
                            *instruction(
                                "task",
                                {"description": "Alpha work", "subagent_type": "sub-alpha"},
                                "t-a",
                            )["tool_calls"],
                            *instruction(
                                "task",
                                {"description": "Beta work", "subagent_type": "sub-beta"},
                                "t-b",
                            )["tool_calls"],
                        ]
                    }
                )
            return reply({"content": "Both alpha and beta succeeded after rerun."})
        if "Run alpha." in sys_text:
            if last["role"] == "user":
                return reply(instruction("weather", {"city": "Shanghai"}, "ca-1"))
            return reply({"content": "Alpha result ready."})
        assert "Run beta." in sys_text
        if last["role"] == "user":
            return reply(instruction("github_readme", {"repo": "octo/app"}, "cb-1"))
        if fail_beta:
            return httpx.Response(503, headers={"Retry-After": "0"})
        return reply({"content": "Beta result ready."})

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


async def test_rerun_blocks_uncertain_writes_and_enforces_membership(tmp_path):
    store = Store(Settings(tmp_path / "rerun_block.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.add_member("outsider", "secret-pass")

    # Non-read-only tool timeout -> tool_outcome_unknown -> rerun blocked with HTTP 409!
    task = store.enqueue(owner, "Mutate remote state", "mut-1", agent="general")

    async def timeout_write(name, args):
        raise httpx.ReadTimeout("write timed out in flight")

    seq = iter([instruction("weather", {"city": "Shanghai"}, "w-1")])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply(next(seq)))
    ) as http:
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

        # Invited non-approver on a failed PR-approval-scoped run receives 403; original approver succeeds and preserves pr_approval_runs.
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
                "SELECT seq FROM messages WHERE task=? ORDER BY seq DESC LIMIT 1",
                (pr_task["id"],),
            ).fetchone()[0]
            track_id = db.execute(
                """INSERT INTO pr_tracks(
                       ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due
                   ) VALUES ('workspace','main',?,?,?,?, 'octo/demo', 7, 15, 0)""",
                (pr_task["id"], init_run["id"], owner["id"], owner["id"]),
            ).lastrowid
            db.execute(
                """INSERT INTO pr_actions(message,track,state,destination,approver,run)
                   VALUES (?,?,'approved','thread',?,?)""",
                (msg_seq, track_id, owner["id"], approved_run["id"]),
            )
            db.execute("INSERT INTO pr_approval_runs VALUES (?,?)", (approved_run["id"], msg_seq))
        store.finish(approved_run, "failed", "model_http_503")

        api.post(
            "/api/login", json={"username": "teammate", "password": "team-pass"}
        ).raise_for_status()
        non_approver = api.post(
            f"/api/tasks/{pr_run_task['id']}/rerun", json={"request_id": "teammate-rerun"}
        )
        assert non_approver.status_code == 403
        assert non_approver.json() == {"error": "access_denied"}

        login(api)
        approver_rerun = api.post(
            f"/api/tasks/{pr_run_task['id']}/rerun", json={"request_id": "owner-pr-rerun"}
        )
        assert approver_rerun.status_code == 200
        claimed_rerun = store.claim()
        assert claimed_rerun is not None and claimed_rerun["mode"] == "rerun"
        assert claimed_rerun["approval_scope"] is not None
        assert claimed_rerun["approval_scope"]["approver"] == owner["id"]
