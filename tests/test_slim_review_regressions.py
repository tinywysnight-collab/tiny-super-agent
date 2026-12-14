"""Regression suite covering write safety, provider routing, budgets, truncation, and recovery."""

import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_model_connections import connection, login
from test_rubric_verification import _grader_verdict

from agentos import deep_execution as execution
from agentos import mcp_connections as mcp
from agentos import runtime, store
from agentos.api import create_app
from agentos.deep_model import wire_tokens
from agentos.runtime import ChatModel, Worker
from agentos.store import Problem, Settings, Store

OWNER = {"id": "owner", "ws": "workspace"}
pytestmark = pytest.mark.asyncio


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_MODEL_URL", "https://environment.example/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "test-only")
    monkeypatch.setattr(store, "TOOL_NAMES", ("publish",))
    monkeypatch.setitem(runtime.TOOL_PARAMS, "publish", ("body", "Publish a note"))
    workspace = Store(Settings(tmp_path / "test.db", password="testing-secret"))
    workspace.initialize()
    return workspace


def _agent(db: Store, name: str, **kwargs) -> str:
    config = {"name": name, "instructions": f"Instructions for {name}", "model": "", "tools": []}
    return str(db.save_agent(OWNER, config | kwargs)["id"])


def _new_task(db: Store, aid: str = "general", text: str = "hello") -> dict:
    return db.enqueue(OWNER, text, "first", agent=aid)


def _view(db: Store, task: dict) -> dict:
    return db.thread(OWNER, task["thread_id"])


async def _step(db: Store, transport, tool=None) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        assert await Worker(db, ChatModel(client), tool).once()


def _assign(*names: str) -> httpx.Response:
    return reply(
        {
            "tool_calls": [
                instruction("task", {"subagent_type": name, "description": "Do the job"}, name)[
                    "tool_calls"
                ][0]
                for name in names
            ]
        }
    )


def _providers(db: Store) -> tuple[str, str]:
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        return connection(api, "parent")["id"], connection(api, "other")["id"]


async def test_completed_write_survives_lease_loss_and_allows_explicit_second_submission(db):
    task = _new_task(db)
    await _step(db, lambda _: reply({"content": "Hello"}))
    db.enqueue(OWNER, "Publish once", "second", thread=task["thread_id"])
    effects = []
    lost = False

    async def publish(name, args):
        effects.append(args)
        return {"ok": True}

    def respond(req):
        nonlocal lost
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return reply(instruction("publish", {"body": "note"}, "samecall"))
        if not lost:
            lost = True
            with db.connection(True) as conn:
                conn.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
            raise RuntimeError("worker interrupted after confirmed write")
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    await _step(db, respond, publish)
    assert effects == [{"body": "note"}]

    # An explicit new user submission with identical content creates a new run and writes again.
    db.enqueue(OWNER, "Publish once", "third", thread=task["thread_id"])
    await _step(db, respond, publish)
    assert effects == [{"body": "note"}, {"body": "note"}]

    # Normal healthy lease allows two independent writes with distinct call_ids and identical args.
    db.enqueue(OWNER, "Publish twice intentionally", "healthy-double", thread=task["thread_id"])
    double_turn = 0

    def double_respond(req):
        nonlocal double_turn
        double_turn += 1
        if double_turn == 1:
            return reply(
                {
                    "tool_calls": [
                        instruction("publish", {"body": "dup"}, "dup-1")["tool_calls"][0],
                        instruction("publish", {"body": "dup"}, "dup-2")["tool_calls"][0],
                    ]
                }
            )
        return reply({"content": "Published twice."})

    await _step(db, double_respond, publish)
    assert effects.count({"body": "dup"}) == 2

    # If a taken-over lease sees a fresh, uncorrelatable call_id for an already-written (tool, args),
    # stop without dispatching, preserve the original completed receipt, block rerun, and report write_replay_ambiguous.
    db.enqueue(OWNER, "Publish once more", "fourth", thread=task["thread_id"])
    takeover_lost = False
    call_seq = 0

    def changed_id_respond(req):
        nonlocal takeover_lost, call_seq
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            call_seq += 1
            return reply(instruction("publish", {"body": "unique-note"}, f"fresh-{call_seq}"))
        if not takeover_lost:
            takeover_lost = True
            with db.connection(True) as conn:
                conn.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
            raise RuntimeError("worker lost lease after confirmed write")
        return reply({"content": "Should not reach"})

    await _step(db, changed_id_respond, publish)
    await _step(db, changed_id_respond, publish)
    assert effects.count({"body": "unique-note"}) == 1
    final_view = _view(db, task)
    assert final_view["status"] == "failed"
    assert final_view["messages"][-1]["text"] == "write_replay_ambiguous"
    assert final_view["can_rerun"] is False
    assert any(
        c["name"] == "publish"
        and c["args"] == {"body": "unique-note"}
        and c["status"] == "completed"
        for c in final_view["calls"]
    )
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        blocked = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "ambig-rerun"})
        assert blocked.status_code == 409
        assert blocked.json() == {"error": "rerun_write_outcome_unknown"}


async def test_plugin_exit_after_effect_blocks_rerun(db):
    task = _new_task(db, text="Publish once")
    effects = []

    async def publish(name, args):
        effects.append(args)
        raise ValueError("Plugin interpreter exited before returning a result")

    await _step(db, lambda _: reply(instruction("publish", {"body": "note"}, "p")), publish)
    result = _view(db, task)
    assert len(effects) == 1
    assert result["can_rerun"] is False
    assert result["messages"][-1]["text"] == "tool_outcome_unknown"


async def test_specialist_uses_environment_provider(db):
    parent, _ = _providers(db)
    child = _agent(db, "Writer", model="env-model")
    _new_task(db, _agent(db, "Boss", model_connection=parent, delegate_ids=[child]))
    sent = []

    def respond(req):
        sent.append((json.loads(req.content)["model"], req.url.host))
        return _assign("writer") if len(sent) == 1 else reply({"content": "Done"})

    await _step(db, respond)
    assert sent[1] == ("env-model", "environment.example")


async def test_retry_obeys_physical_call_limit(db):
    task = _new_task(db, _agent(db, "Limited", harness_limits={"max_model_calls": 1}))
    sent = []

    def respond(req):
        sent.append(req.url.host)
        return httpx.Response(503) if len(sent) == 1 else reply({"content": "Done"})

    await _step(db, respond)
    assert len(sent) == 1
    assert _view(db, task)["status"] == "failed"


async def test_400_downgrade_and_lease_takeover_obey_physical_call_limit(db):
    # Limit=1: HTTP 400 stream rejection consumes the single allowed request -> cannot downgrade-retry.
    a1 = _agent(db, "LimitOne", harness_limits={"max_model_calls": 1})
    t1 = db.enqueue(OWNER, "No downgrade on limit 1", "lim-400-1", agent=a1)
    sent_1 = []

    def reject_stream(req):
        body = json.loads(req.content)
        sent_1.append(body.get("stream"))
        if body.get("stream"):
            return httpx.Response(400, json={"error": {"message": "stream parameter not supported"}})
        return reply({"content": "Downgraded ok"})

    await _step(db, reject_stream)
    assert sent_1 == [True]
    assert _view(db, t1)["status"] == "failed"
    assert _view(db, t1)["messages"][-1]["text"] == "run_turn_limit"

    # Limit=2: initial 400 + downgraded stream=False retry both fit within 2 physical calls -> completes.
    a2 = _agent(db, "LimitTwo", harness_limits={"max_model_calls": 2})
    t2 = db.enqueue(OWNER, "Downgrade fits in limit 2", "lim-400-2", agent=a2)
    sent_2 = []

    def reject_stream_2(req):
        body = json.loads(req.content)
        sent_2.append(body.get("stream"))
        if body.get("stream"):
            return httpx.Response(400, json={"error": {"message": "stream parameter not supported"}})
        return reply({"content": "Downgraded ok"})

    await _step(db, reject_stream_2)
    assert sent_2 == [True, False]
    assert _view(db, t2)["status"] == "completed"

    # Lease takeover carries forward prior physical requests (even failed ones without model_calls usage).
    a3 = _agent(db, "LimitTakeover", harness_limits={"max_model_calls": 1})
    t3 = db.enqueue(OWNER, "Lease takeover budget", "lim-takeover", agent=a3)
    sent_3 = []

    def crash_after_one(req):
        sent_3.append(req.url.host)
        with db.connection(True) as conn:
            conn.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
        return httpx.Response(400, json={"error": {"message": "stream parameter not supported"}})

    await _step(db, crash_after_one)
    # Reclaimed lease sees 1 prior model_request event -> fails with run_turn_limit before any 2nd HTTP call!
    await _step(db, lambda _: reply({"content": "Should not dispatch"}))
    assert len(sent_3) == 1
    assert _view(db, t3)["status"] == "failed"
    assert _view(db, t3)["messages"][-1]["text"] == "run_turn_limit"


async def test_length_truncation_fails_sse_and_blocks_json_write_dispatch(db):
    sse_task = _new_task(db)
    sse_body = 'data: {"choices":[{"delta":{"content":"Half a sen"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n'
    await _step(
        db,
        lambda _: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse_body),
    )
    sse_result = _view(db, sse_task)
    assert sse_result["status"] == "failed"
    assert sse_result["messages"][-1]["text"] == "model_output_truncated"
    assert sse_result["messages"][-2]["text"] == "Half a sen"
    assert sse_result["messages"][-2]["unverified"] is True

    db.enqueue(OWNER, "Publish a complete note", "json-cut", agent="general")
    effects = []

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "tool":
            return reply({"content": "Done"})
        message = instruction("publish", {"body": "partial note"}, "cut")
        return httpx.Response(
            200, json={"choices": [{"message": message, "finish_reason": "length"}]}
        )

    async def publish(name, args):
        effects.append(args)
        return {"ok": True}

    await _step(db, respond, publish)
    assert effects == []


async def test_grading_deadline_preserves_draft(db):
    aid = _agent(db, "Limited", harness_limits={"max_run_seconds": 1})
    task = _new_task(db, aid, "Write a report\n/verify Report includes red")

    async def respond(req):
        if json.loads(req.content)["messages"][0]["content"].startswith("You are a grader."):
            await asyncio.sleep(1.2)
            return reply(
                instruction(
                    "GraderResponse",
                    {
                        "result": "satisfied",
                        "explanation": "OK",
                        "criteria": [{"name": "red", "passed": True}],
                    },
                    "grade",
                )
            )
        return reply({"content": "Report includes red"})

    await _step(db, respond)
    result = _view(db, task)
    assert result["status"] == "failed"
    assert result["messages"][-1]["text"] == "run_deadline"
    assert result["messages"][-2]["unverified"] is True


async def test_rename_during_question_resumes_same_specialist(db):
    child = _agent(db, "Writer")
    task = _new_task(db, _agent(db, "Boss", delegate_ids=[child]))
    seen = []

    def respond(req):
        messages = json.loads(req.content)["messages"]
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            return _assign("writer")
        if len(seen) == 2:
            return reply(instruction("ask_user", {"text": "City?"}, "q"))
        return reply({"content": "Done"})

    await _step(db, respond)
    q = _view(db, task)["question_id"]
    db.rename_agent(OWNER, child, "Author")
    db.enqueue(OWNER, "Paris", "answer", thread=task["thread_id"], question=q)
    await _step(db, respond)
    assert "Paris" in seen[2]


async def test_rerun_uses_current_model_with_original_instructions(db):
    parent, other = _providers(db)
    aid = _agent(db, "Boss", model_connection=parent)
    task = _new_task(db, aid)
    db.finish(db.claim(), "failed", "model_http_503")
    db.save_agent(
        OWNER,
        {
            "name": "Boss",
            "instructions": "New",
            "tools": [],
            "model": "",
            "model_connection": other,
        },
        aid,
    )
    db.rerun(OWNER, task["id"], "rerun")
    run = db.claim()
    assert (run["instructions"], run["model"]) == ("Instructions for Boss", "other")


async def test_independent_subagents_can_overlap(db):
    children = [_agent(db, name) for name in ["alpha", "beta"]]
    _new_task(db, _agent(db, "Boss", delegate_ids=children))
    sent = []
    active = peak = 0

    async def respond(req):
        nonlocal active, peak
        sent.append(req.url.host)
        if len(sent) == 1:
            return _assign("alpha", "beta")
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.12)
        active -= 1
        return reply({"content": "Done"})

    await _step(db, respond)
    assert peak == 2


async def test_grader_excludes_superseded_evidence(db):
    task = _new_task(db)
    run = db.claim()
    with db.connection(True) as conn:
        conn.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
    assert not db.tool_call(run, "publish", {}, {"stale": True}, "completed")
    assert db.task_business_receipts(task["id"]) == []


async def test_rerun_id_collision_with_normal_submission(db):
    task = _new_task(db)
    db.finish(db.claim(), "failed", "model_http_503")
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        response = api.post(f"/api/tasks/{task['id']}/rerun", json={"request_id": "first"})
    with db.connection() as conn:
        queued = conn.execute("SELECT count(*) FROM runs WHERE mode='rerun'").fetchone()[0]
    assert (response.status_code, queued) == (409, 0)


@pytest.mark.parametrize("status", [400, 422, 403, 503])
async def test_write_rejection_at_mcp_client_boundary(db, monkeypatch, status):
    class Client:
        async def call_tool(self, name, args, **kwargs):
            request = httpx.Request("POST", "http://localhost/mcp")
            httpx.Response(status, request=request).raise_for_status()

    @asynccontextmanager
    async def stub_session(url, token):
        yield Client(), None

    monkeypatch.setattr(mcp, "session", stub_session)
    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO mcp_servers(id,ws,name,url,auth,github)
               VALUES('fixture','workspace','Fixture','http://localhost/mcp','anonymous',0)"""
        )
    mcp.replace_catalog(
        db, "fixture", [{"name": "publish", "inputSchema": {"type": "object", "properties": {}}}]
    )
    wire = mcp.catalog(db, "workspace")[0]["id"]
    task = _new_task(db, _agent(db, "Publisher", tools=[wire]))
    await _step(db, lambda _: reply(instruction(wire, {}, "write-1")))
    result = _view(db, task)
    with db.connection() as conn:
        ledger = [row[0] for row in conn.execute("SELECT state FROM pending_tool_writes")]
    assert result["status"] == "failed"
    if status == 503:
        assert result["messages"][-1]["text"] == "tool_outcome_unknown"
        assert ledger == ["uncertain"] and not result["can_rerun"]
    else:
        assert ledger == [] and result["can_rerun"]
        assert result["messages"][-1]["text"] != "tool_outcome_unknown"


def _expire_running(db: Store) -> None:
    with db.connection(True) as conn:
        conn.execute("UPDATE runs SET lease_until=0 WHERE state='running'")


@pytest.mark.parametrize("window", ["after_effect", "after_uncertain"])
async def test_takeover_before_terminal_commit(db, monkeypatch, window):
    task = _new_task(db)
    await _step(db, lambda _: reply({"content": "Hello"}))
    db.enqueue(OWNER, "Publish once", "second", thread=task["thread_id"])
    effects = []
    original_finish = db.finish
    expired_once = False

    def lose_before_finish(*args, **kwargs):
        nonlocal expired_once
        if not expired_once and args[2] == "tool_outcome_unknown":
            expired_once = True
            _expire_running(db)
        return original_finish(*args, **kwargs)

    if window == "after_uncertain":
        monkeypatch.setattr(db, "finish", lose_before_finish)

    async def publish(name, args):
        effects.append(args)
        if len(effects) == 1:
            if window == "after_effect":
                _expire_running(db)
            else:
                raise httpx.ReadTimeout("response lost")
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return reply(instruction("publish", {"body": "note"}, f"call-{len(effects)}"))
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    await _step(db, respond, publish)
    assert effects == [{"body": "note"}]
    final = _view(db, task)
    expected = "write_replay_ambiguous" if window == "after_effect" else "tool_outcome_unknown"
    assert final["status"] == "failed" and not final["can_rerun"]
    assert final["messages"][-1]["text"] == expected


async def test_resume_second_call_in_same_batch_without_deadlock_or_replay(db):
    task = _new_task(db)
    calls = []

    async def publish(name, args):
        calls.append(args["body"])
        if len(calls) == 2:
            httpx.Response(
                422, request=httpx.Request("POST", "https://stub.example")
            ).raise_for_status()
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return reply(
                {
                    "tool_calls": [
                        instruction("publish", {"body": k}, k)["tool_calls"][0] for k in ["a", "b"]
                    ]
                }
            )
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    assert _view(db, task)["can_rerun"]
    db.rerun(OWNER, task["id"], "again")
    await asyncio.wait_for(_step(db, respond, publish), timeout=3)
    assert calls == ["a", "b", "b"]
    assert _view(db, task)["status"] == "completed"


async def test_mcp_application_error_after_effect_blocks_rerun(db, monkeypatch):
    effects = []

    class Client:
        async def call_tool(self, name, args, **kwargs):
            effects.append(name)
            return SimpleNamespace(
                isError=True,
                content=[
                    SimpleNamespace(type="text", text="Saved note but confirmation timed out")
                ],
            )

    @asynccontextmanager
    async def stub_session(url, token):
        yield Client(), None

    monkeypatch.setattr(mcp, "session", stub_session)
    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO mcp_servers(id,ws,name,url,auth,github)
               VALUES('fixture','workspace','Fixture','http://localhost/mcp','anonymous',0)"""
        )
    mcp.replace_catalog(
        db, "fixture", [{"name": "publish", "inputSchema": {"type": "object", "properties": {}}}]
    )
    wire = mcp.catalog(db, "workspace")[0]["id"]
    task = _new_task(db, _agent(db, "Publisher", tools=[wire]))

    await _step(db, lambda _: reply(instruction(wire, {}, "write-1")))
    result = _view(db, task)
    assert effects == ["publish"]
    assert result["status"] == "failed"
    assert result["messages"][-1]["text"] == "tool_outcome_unknown"
    assert not result["can_rerun"]


async def test_rerun_respects_removed_and_replaced_fallback_on_parent_and_subagent(db):
    primary, backup = _providers(db)
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        third = connection(api, "third")["id"]

    # Parent removes fallback -> primary 402 must NOT contact removed backup.
    sub = _agent(db, "Sub", model_connection=primary, fallback_model_connection=backup)
    boss = _agent(
        db,
        "Boss",
        model_connection=primary,
        fallback_model_connection=backup,
        delegate_ids=[sub],
    )
    task = _new_task(db, boss)
    db.finish(db.claim(), "failed", "model_http_503")
    db.save_agent(
        OWNER,
        {
            "name": "Boss",
            "instructions": "Edited",
            "model": "",
            "tools": [],
            "model_connection": primary,
            "fallback_model_connection": None,
            "delegate_ids": [sub],
        },
        boss,
    )
    db.save_agent(
        OWNER,
        {
            "name": "Sub",
            "instructions": "Sub edited",
            "model": "",
            "tools": [],
            "model_connection": primary,
            "fallback_model_connection": third,
        },
        sub,
    )
    db.rerun(OWNER, task["id"], "rerun-parent-fb")
    sent = []

    def respond(req):
        sent.append(req.url.host)
        return httpx.Response(402) if req.url.host == "parent.example" else reply({"content": "Done"})

    await _step(db, respond)
    assert sent == ["parent.example"]

    # Subagent fallback binding on rerun uses the replacement connection ("third"), not old "other".
    with db.connection() as conn:
        sub_fb = conn.execute(
            """SELECT model FROM run_model_bindings
               WHERE stage=? ORDER BY rowid DESC LIMIT 1""",
            (f"sub_fallback:{sub}",),
        ).fetchone()
    assert sub_fb is not None and sub_fb["model"] == "third"


async def test_verify_survives_pr_auto_routing(db):
    task = _new_task(db)
    run = db.claim()
    db.finish(run, "completed", "Tracking active.")
    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO pr_tracks(
               ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due
            ) VALUES ('workspace','main',?,?,?,?, 'octo/demo', 7, 15, 0)""",
            (task["id"], run["id"], OWNER["id"], OWNER["id"]),
        )
    routed = db.enqueue(
        OWNER,
        "Review https://github.com/octo/demo/pull/7\n/verify Cite evidence",
        "review",
        agent="general",
    )
    claimed = db.claim()
    assert routed["id"] == task["id"]
    assert claimed["rubric"] == "Cite evidence"
    db.finish(claimed, "completed", "Reviewed.")
    # Subsequent ordinary follow-up on the PR thread does not inherit the one-turn rubric.
    db.enqueue(OWNER, "Any update?", "followup-no-verify", thread=task["thread_id"])
    followup = db.claim()
    assert followup["rubric"] is None


async def test_no_new_write_after_deadline(db):
    aid = _agent(db, "Timed", tools=["publish"], harness_limits={"max_run_seconds": 1})
    task = _new_task(db, aid)
    calls = []

    async def publish(name, args):
        calls.append(args["body"])
        if len(calls) == 1:
            await asyncio.sleep(1.2)
        return {"ok": True}

    def respond(req):
        return reply(
            {
                "tool_calls": [
                    instruction("publish", {"body": k}, k)["tool_calls"][0]
                    for k in ["first", "late"]
                ]
            }
        )

    await _step(db, respond, publish)
    result = _view(db, task)
    assert (calls, result["messages"][-1]["text"]) == (["first"], "run_deadline")


@pytest.mark.parametrize("limit", [1, 2])
async def test_reasoning_422_counts_once_per_attempt(db, limit):
    aid = _agent(db, "Limit", reasoning_enabled=True, harness_limits={"max_model_calls": limit})
    task = _new_task(db, aid)
    sent = []

    def respond(req):
        sent.append("reasoning_effort" in json.loads(req.content))
        if sent[-1]:
            return httpx.Response(422, json={"error": "reasoning_effort unsupported"})
        return reply({"content": "done"})

    await _step(db, respond)
    assert sent == [True, False][:limit]
    assert _view(db, task)["status"] == ("failed" if limit == 1 else "completed")


async def test_preserve_primary_on_instruction_edit(db):
    primary, _ = _providers(db)
    aid = _agent(db, "Writer", model_connection=primary)
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        result = (
            api.put(
                f"/api/agents/{aid}",
                json={"name": "Writer", "instructions": "updated", "tools": []},
            )
            .raise_for_status()
            .json()
        )
    assert result["model_connection"] == primary
    assert result["model"] == "parent"


async def test_deadline_survives_reclaim(db):
    aid = _agent(db, "Timed", harness_limits={"max_run_seconds": 1})
    task = _new_task(db, aid)
    sent = []

    def respond(req):
        sent.append(req.url.host)
        if len(sent) == 1:
            _expire_running(db)
            raise RuntimeError("Lost first Worker")
        return reply({"content": "Done"})

    await _step(db, respond)
    await asyncio.sleep(1.2)
    await _step(db, respond)
    with db.connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM run_events WHERE kind='started' GROUP BY run"
            ).fetchone()[0]
            == 2
        )
    assert (len(sent), _view(db, task)["messages"][-1]["text"]) == (1, "run_deadline")


def _batch(*calls):
    return reply(
        {"tool_calls": [instruction("publish", args, cid)["tool_calls"][0] for cid, args in calls]}
    )


def _tracked_pr(db: Store, text: str = "Track") -> dict:
    task = _new_task(db, text=text)
    run = db.claim()
    db.finish(run, "completed", "OK")
    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO pr_tracks(
               ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due
            ) VALUES ('workspace','main',?,?,?,?, 'octo/demo', 7, 15, 0)""",
            (task["id"], run["id"], OWNER["id"], OWNER["id"]),
        )
    return task


def _setup_github_mcp(db: Store, monkeypatch, client) -> tuple[str, str]:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())

    @asynccontextmanager
    async def stub_session(url, token):
        yield client, None

    monkeypatch.setattr(mcp, "session", stub_session)
    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO mcp_servers(id,ws,name,url,auth,github)
               VALUES('fixture','workspace','Fixture','http://localhost/mcp','bearer',1)"""
        )
    mcp.set_credential(db, "fixture", OWNER["id"], {"access_token": "stub-owner-token"})
    mcp.replace_catalog(
        db,
        "fixture",
        [
            {
                "name": "post_comment",
                "inputSchema": {
                    "type": "object",
                    "properties": {"repo": {"type": "string"}, "number": {"type": "integer"}},
                },
            }
        ],
    )
    wire = mcp.catalog(db, "workspace")[0]["id"]
    return _agent(db, "Publisher", tools=[wire]), wire


async def test_concurrent_reservation_cache_hit_skips_second_write(db, monkeypatch):
    children = [_agent(db, n, tools=["publish"]) for n in ["alpha", "beta"]]
    task = _new_task(db, _agent(db, "Boss", delegate_ids=children))
    barrier = threading.Barrier(2, timeout=5)
    completed = threading.Event()
    check = execution.check_existing_write
    complete = execution.complete_write

    def concurrent_check(*args):
        result = check(*args)
        if barrier.wait() == 1:
            assert completed.wait(5)
        return result

    def alert(*args):
        complete(*args)
        completed.set()

    monkeypatch.setattr(execution, "check_existing_write", concurrent_check)
    monkeypatch.setattr(execution, "complete_write", alert)
    sent = []

    async def publish(name, args):
        sent.append(args["body"])
        return {"ok": True}

    def respond(req):
        p = json.loads(req.content)
        if p["messages"][-1]["role"] == "user":
            if any(item["function"]["name"] == "task" for item in p["tools"]):
                return _assign("alpha", "beta")
            return _batch(("call-1", {"body": "note"}))
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    with db.connection() as conn:
        ledger = conn.execute("SELECT count(*) FROM pending_tool_writes").fetchone()[0]
    assert completed.is_set()
    assert (_view(db, task)["status"], ledger, sent) == ("completed", 1, ["note"])


async def test_mcp_error_text_with_permission_words_still_blocks_write_rerun(db, monkeypatch):
    effects = []

    class Client:
        async def call_tool(self, name, args, **kwargs):
            effects.append(name)
            return SimpleNamespace(
                isError=True,
                content=[
                    SimpleNamespace(
                        type="text", text="Comment saved. Permission denied reading the receipt."
                    )
                ],
            )

    aid, wire = _setup_github_mcp(db, monkeypatch, Client())
    task = _new_task(db, aid)
    await _step(db, lambda _: reply(instruction(wire, {"repo": "octo/demo", "number": 7}, "w")))
    result = _view(db, task)
    assert (effects, result["messages"][-1]["text"], result["can_rerun"]) == (
        ["post_comment"],
        "tool_outcome_unknown",
        False,
    )


async def test_legacy_completed_write_takeover_backfills_args_hash(db):
    task = _new_task(db)
    await _step(db, lambda _: reply({"content": "Ready"}))
    db.enqueue(OWNER, "Publish once", "second", thread=task["thread_id"])
    effects = []

    async def publish(name, args):
        effects.append(args["body"])
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return _batch((f"id-{len(effects)}", {"body": "note"}))
        if len(effects) == 1:
            _expire_running(db)
            raise RuntimeError("Worker exited")
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    with db.connection(True) as conn:
        assert conn.execute("SELECT status FROM tool_calls").fetchone()[0] == "completed"
        conn.execute("ALTER TABLE pending_tool_writes DROP COLUMN args_hash")
    db.initialize()
    await _step(db, respond, publish)
    assert effects == ["note"]
    assert _view(db, task)["messages"][-1]["text"] == "write_replay_ambiguous"


async def test_rerun_after_recoverable_first_tool_does_not_deadlock_second(db):
    aid = _agent(db, "Writer", tools=["publish"], harness_limits={"max_run_seconds": 2})
    task = _new_task(db, aid)
    calls = []

    async def publish(name, args):
        calls.append(args["body"])
        if len(calls) == 1:
            httpx.Response(
                422, request=httpx.Request("POST", "https://stub.example")
            ).raise_for_status()
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return _batch(("a", {}), ("b", {"body": "b"}))
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    assert _view(db, task)["calls"][0]["result"]["error"] == "missing_required_arguments"
    assert _view(db, task)["can_rerun"]
    db.rerun(OWNER, task["id"], "again")
    await _step(db, respond, publish)
    assert (calls, _view(db, task)["messages"][-1]["text"]) == (["b", "b"], "Done")


async def test_reused_call_id_across_turns_preserves_batch_order(db):
    task = _new_task(db)
    events = []

    async def publish(name, args):
        body = args["body"]
        events.append(body)
        if body == "a":
            await asyncio.sleep(0.15)
        events.append(body + " done")
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] != "user":
            return reply({"content": "Done"})
        if not events:
            return _batch(("id1", {"body": "old"}))
        return _batch(("id1", {"body": "a"}), ("id2", {"body": "b"}))

    await _step(db, respond, publish)
    db.enqueue(OWNER, "Next", "second", thread=task["thread_id"])
    await _step(db, respond, publish)
    assert events == ["old", "old done", "a", "a done", "b", "b done"]


async def test_retry_approved_pr_after_definite_rejection_releases_pub_lock(db, monkeypatch):
    sent = []

    class Client:
        async def call_tool(self, name, args, **kwargs):
            sent.append(name)
            if len(sent) == 1:
                httpx.Response(
                    422, request=httpx.Request("POST", "https://stub.example")
                ).raise_for_status()
            return SimpleNamespace(isError=False, structuredContent={"ok": True})

    aid, wire = _setup_github_mcp(db, monkeypatch, Client())
    task = _new_task(db, aid)
    first = db.claim()
    db.finish(first, "completed", "Tracking")
    db.enqueue(OWNER, "Review", "approved", thread=task["thread_id"])
    with db.connection(True) as conn:
        track = conn.execute(
            """INSERT INTO pr_tracks(
               ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due
            ) VALUES ('workspace','main',?,?,?,?, 'octo/demo', 7, 15, 0)""",
            (task["id"], first["id"], OWNER["id"], OWNER["id"]),
        ).lastrowid
        seq, run = conn.execute("SELECT seq,run FROM messages ORDER BY seq DESC LIMIT 1").fetchone()
        conn.execute(
            "INSERT INTO pr_actions(message,track,state,destination,approver,run) VALUES (?,?,'approved','pr',?,?)",
            (seq, track, OWNER["id"], run),
        )
        conn.execute("INSERT INTO pr_approval_runs VALUES (?,?)", (run, seq))

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return reply(instruction(wire, {"repo": "octo/demo", "number": 7}, "w"))
        return reply({"content": "Done"})

    await _step(db, respond)
    result = _view(db, task)
    assert result["can_rerun"] and len(sent) == 1
    db.rerun(OWNER, task["id"], "again")
    await _step(db, respond)
    assert (len(sent), _view(db, task)["messages"][-1]["text"]) == (2, "Done")


async def test_verify_survives_ask_user_on_routed_pr_thread(db):
    task = _tracked_pr(db)
    db.enqueue(
        OWNER,
        "Review https://github.com/octo/demo/pull/7\n/verify Cite evidence",
        "new",
        agent="general",
    )
    await _step(db, lambda _: reply(instruction("ask_user", {"text": "Where?"}, "q")))
    db.enqueue(
        OWNER,
        "Shanghai",
        "answer",
        thread=task["thread_id"],
        question=_view(db, task)["question_id"],
    )
    grades = []

    def respond(req):
        data = json.loads(req.content)
        if data["messages"][0]["content"].startswith("You are a grader."):
            grades.append(1)
            return reply(_grader_verdict("satisfied", "OK", [{"name": "evidence", "passed": True}]))
        return reply({"content": "Done"})

    await _step(db, respond)
    assert (_view(db, task)["status"], grades) == ("completed", [1])


async def test_missing_usage_retains_estimated_input_budget(db):
    cap = 9000
    aid = _agent(db, "Writer", tools=["publish"], harness_limits={"max_input_tokens": cap})
    task = _new_task(db, aid, "long prompt " + ("test " * 1600))
    estimates = []

    async def publish(name, args):
        return {"ok": True}

    def respond(req):
        p = json.loads(req.content)
        estimates.append(wire_tokens({"messages": p["messages"], "tools": p.get("tools")}))
        if len(estimates) == 1:
            return _batch(("write", {"body": "note"}))
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    assert estimates and estimates[0] < cap
    assert len(estimates) == 1 and estimates[0] > cap / 2
    assert _view(db, task)["messages"][-1]["text"] == "run_input_budget"


async def test_no_verify_pr_retry_is_idempotent_when_pr_thread_has_old_rubric(db):
    task = _tracked_pr(db, "Track\n/verify Old")
    prompt = "Review https://github.com/octo/demo/pull/7"
    first = db.enqueue(OWNER, prompt, "new", agent="general")
    assert first["id"] == task["id"]
    second = db.enqueue(OWNER, prompt, "new", agent="general")
    assert second["id"] == first["id"]


async def test_normal_enqueue_reusing_rerun_request_id_returns_conflict(db):
    task = _new_task(db)
    db.finish(db.claim(), "failed", "model_http_503")
    db.rerun(OWNER, task["id"], "again")
    with pytest.raises(Problem, match="request_conflict"):
        db.enqueue(OWNER, "hello", "again", agent="general")


async def test_child_recoverable_then_rerun_does_not_deadlock(db):
    child = _agent(db, "Writer", tools=["publish"])
    task = _new_task(
        db, _agent(db, "Boss", delegate_ids=[child], harness_limits={"max_run_seconds": 2})
    )
    sent = []

    async def publish(name, args):
        sent.append(args["body"])
        if len(sent) == 1:
            httpx.Response(
                422, request=httpx.Request("POST", "https://stub.example")
            ).raise_for_status()
        return {"ok": True}

    def respond(req):
        p = json.loads(req.content)
        if p["messages"][-1]["role"] != "user":
            return reply({"content": "Done"})
        if "Instructions for Boss" in p["messages"][0]["content"]:
            return _assign("writer")
        return _batch(("a", {}), ("b", {"body": "note"}))

    await _step(db, respond, publish)
    first = _view(db, task)
    assert first["can_rerun"] and first["messages"][-1]["text"] == "tool_http_422"
    db.rerun(OWNER, task["id"], "again")
    await _step(db, respond, publish)
    assert (sent, _view(db, task)["messages"][-1]["text"]) == (["note", "note"], "Done")


async def test_exhausted_after_completed_write_blocks_rerun(db):
    task = _new_task(db)
    await _step(db, lambda _: reply({"content": "Ready"}))
    db.enqueue(OWNER, "Publish once", "second", thread=task["thread_id"])
    sent = []

    async def publish(name, args):
        sent.append(args["body"])
        return {"ok": True}

    def respond(req):
        if json.loads(req.content)["messages"][-1]["role"] == "user":
            return _batch(("write", {"body": "note"}))
        if len(sent) == 1:
            _expire_running(db)
            raise RuntimeError("Worker stopped")
        return reply({"content": "Done"})

    for _ in range(3):
        await _step(db, respond, publish)
    assert sent == ["note"]
    assert db.claim() is None
    result = _view(db, task)
    assert result["messages"][-1]["text"] == "run_attempts_exhausted"
    assert not result["can_rerun"]
    assert result["rerun_blocked_reason"] == "rerun_write_outcome_unknown"
    with pytest.raises(Problem, match="rerun_write_outcome_unknown"):
        db.rerun(OWNER, task["id"], "again")
    assert sent == ["note"]


@pytest.mark.parametrize("stream", [False, True])
async def test_refusal_records_usage_for_json_and_stream(db, stream):
    task = _new_task(db)
    usage = {"prompt_tokens": 30, "completion_tokens": 4}

    def respond(req):
        if not stream:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"refusal": "Unavailable"}, "finish_reason": "stop"}],
                    "usage": usage,
                },
            )
        event = {
            "choices": [{"delta": {"refusal": "Unavailable"}, "finish_reason": "stop"}],
            "usage": usage,
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n",
        )

    await _step(db, respond)
    detail = _view(db, task)
    assert detail["messages"][-1]["text"] == "model_content_rejected"
    assert detail["usage"]["total"] == 34


async def test_reclaim_counts_unaccounted_estimate_before_receipt(db, monkeypatch):
    aid = _agent(db, "Writer", tools=["publish"], harness_limits={"max_input_tokens": 9000})
    task = _new_task(db, aid, "long prompt " + ("test " * 1600))
    sent = []
    original = db.model_call

    def lose_before_receipt(*args, **kwargs):
        if len(sent) == 1:
            _expire_running(db)
            raise RuntimeError("Worker stopped before persisting the response")
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "model_call", lose_before_receipt)

    def respond(req):
        sent.append(req.url.host)
        return reply({"content": "Done"})

    await _step(db, respond)
    await _step(db, respond)
    with db.connection() as conn:
        estimates = [
            row[0]
            for row in conn.execute(
                """SELECT json_extract(data,'$.estimated_input')
                   FROM run_events WHERE kind='model_request'"""
            )
        ]
    assert estimates and 4500 < estimates[0] < 9000
    assert (len(sent), _view(db, task)["messages"][-1]["text"]) == (1, "run_input_budget")


@pytest.mark.parametrize("router_first", [False, True])
async def test_auto_router_shares_model_cooldowns(db, router_first):
    with TestClient(create_app(db), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        connection(api, "shared", default=True)
    _agent(db, "Writer")
    db.enqueue(OWNER, "First", "first", agent=None if router_first else "general")
    sent = []

    def respond(req):
        sent.append(req.url.host)
        return httpx.Response(402)

    await _step(db, respond)
    with db.connection() as c:
        cooldowns = c.execute("SELECT COUNT(*) FROM model_cooldowns").fetchone()[0]
    task = db.enqueue(OWNER, "Pick a specialist", "auto", agent="general" if router_first else None)
    await _step(db, respond)
    assert (cooldowns, sent, _view(db, task)["messages"][-1]["text"]) == (
        1,
        ["shared.example"],
        "model_quota_credit",
    )


async def test_mcp_deadline_after_initialization_preserves_run_deadline(db, monkeypatch):
    sent = []

    class Client:
        async def call_tool(self, *args, **kwargs):
            sent.append(True)

    _, wire = _setup_github_mcp(db, monkeypatch, Client())

    @asynccontextmanager
    async def delayed(url, token):
        await asyncio.sleep(1.2)
        yield Client(), None

    monkeypatch.setattr(mcp, "session", delayed)
    aid = _agent(db, "Timed", tools=[wire], harness_limits={"max_run_seconds": 1})
    task = _new_task(db, aid)
    await _step(db, lambda _: reply(instruction(wire, {"repo": "octo/demo", "number": 7}, "w")))
    assert sent == []
    assert _view(db, task)["messages"][-1]["text"] == "run_deadline"


async def test_same_request_id_for_different_questions_conflicts(db):
    task = _new_task(db)

    def ask(req):
        return reply(
            {
                "tool_calls": [
                    instruction("ask_user", {"text": q}, q)["tool_calls"][0]
                    for q in ["City", "Destination"]
                ]
            }
        )

    await _step(db, ask)
    q1 = _view(db, task)["question_id"]
    db.enqueue(OWNER, "Shanghai", "answer", thread=task["thread_id"], question=q1)
    await _step(db, ask)
    q2 = _view(db, task)["question_id"]
    assert q2 and q1 != q2
    with pytest.raises(Problem, match="request_conflict"):
        db.enqueue(OWNER, "Shanghai", "answer", thread=task["thread_id"], question=q2)


async def test_cached_write_success_promotes_superseded_receipt_for_evidence(db):
    task = _new_task(db)
    await _step(db, lambda _: reply({"content": "Ready"}))
    db.enqueue(OWNER, "Publish once", "second", thread=task["thread_id"])
    writes = []
    readbacks = []

    async def publish(name, args):
        writes.append(args["body"])
        _expire_running(db)
        return {"ticket": "saved-754"}

    def respond(req):
        msg = json.loads(req.content)["messages"][-1]
        if msg["role"] == "user":
            return _batch(("same-id", {"body": "note"}))
        readbacks.append(msg["content"])
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    await _step(db, respond, publish)
    detail = _view(db, task)
    evidence = db.task_business_receipts(task["id"])
    assert len(detail["calls"]) == 1
    assert writes == ["note"] and detail["usage"]["tool_calls"] == 1
    assert detail["status"] == "completed"
    assert evidence and evidence[0]["result"] == {"ticket": "saved-754"}


async def test_deadline_during_write_reservation_releases_row_and_skips_dispatch(db, monkeypatch):
    aid = _agent(db, "Writer", tools=["publish"], harness_limits={"max_run_seconds": 1})
    task = _new_task(db, aid)
    writes = []
    reserve = execution.reserve_write

    def slow_reserve(*args, **kwargs):
        locked = threading.Event()

        def hold_writer():
            with db.connection(True):
                locked.set()
                time.sleep(1.2)

        writer = threading.Thread(target=hold_writer)
        writer.start()
        assert locked.wait(3)
        try:
            return reserve(*args, **kwargs)
        finally:
            writer.join()

    monkeypatch.setattr(execution, "reserve_write", slow_reserve)

    async def publish(name, args):
        writes.append(args["body"])
        return {"ok": True}

    await _step(db, lambda _: _batch(("w", {"body": "late"})), publish)
    result = _view(db, task)
    with db.connection() as conn:
        ledger = conn.execute("SELECT state FROM pending_tool_writes").fetchall()
    assert (writes, len(ledger), result["messages"][-1]["text"]) == ([], 0, "run_deadline")


async def test_eviction_threshold_offloads_20kb_tool_result(db):
    aid = _agent(db, "Reader", tools=["publish"])
    task = _new_task(db, aid)
    big_text = "\n".join(f"line {i:04d}: {'x' * 40}" for i in range(420))
    assert 18_000 < len(big_text) < 30_000
    seen_tool_msgs = []

    async def publish(name, args):
        return big_text

    def respond(req):
        msgs = json.loads(req.content)["messages"]
        if msgs[-1]["role"] == "user":
            return _batch(("big", {"body": "read"}))
        seen_tool_msgs.append(msgs[-1]["content"])
        return reply({"content": "Done"})

    await _step(db, respond, publish)
    detail = _view(db, task)
    assert detail["status"] == "completed"
    assert seen_tool_msgs and "/large_tool_results/big" in seen_tool_msgs[0]
    assert "line 0350:" not in seen_tool_msgs[0]


async def test_deferred_mcp_tool_called_before_unlock_recovers_while_unauthorized_fails(
    db, monkeypatch
):
    from agentos.skill_backend import operation_slug

    with db.connection(True) as conn:
        conn.execute(
            """INSERT INTO mcp_servers(id,ws,name,url,auth,github)
               VALUES('srv-lazy','workspace','Lazy','https://lazy.example/mcp','anonymous',0)"""
        )
    mcp.replace_catalog(
        db,
        "srv-lazy",
        [
            {
                "name": f"op_{i}",
                "description": f"Operation {i}",
                "annotations": {"readOnlyHint": True},
                "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            }
            for i in range(9)
        ],
    )
    tools = [t["id"] for t in mcp.catalog(db, "workspace") if t["server"] == "srv-lazy"]
    target = tools[0]
    slug = operation_slug(target)
    invoked = []

    async def fake_invoke(store_arg, run_arg, entry, args, **kwargs):
        invoked.append((entry["id"], args))
        return {"ok": True}

    monkeypatch.setattr(mcp, "invoke", fake_invoke)
    aid = _agent(db, "LazyAgent", tools=tools)
    task = _new_task(db, aid)
    turns = 0
    tool_feedback = []

    def respond(req):
        nonlocal turns
        turns += 1
        msgs = json.loads(req.content)["messages"]
        if turns == 1:
            return reply(
                {
                    "tool_calls": [
                        instruction(target, {"q": "early"}, "early-call")["tool_calls"][0],
                        instruction(
                            "read_file",
                            {"file_path": f"/mcp-tools/main/{slug}/SKILL.md"},
                            "unlock-call",
                        )["tool_calls"][0],
                    ]
                }
            )
        if turns == 2:
            tool_feedback.extend(m["content"] for m in msgs if m["role"] == "tool")
            return reply(instruction(target, {"q": "after"}, "ok-call"))
        return reply({"content": "Recovered"})

    await _step(db, respond)
    detail = _view(db, task)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Recovered"
    assert invoked == [(target, {"q": "after"})]
    assert any("tool_not_enabled" in msg and f"/mcp-tools/main/{slug}/SKILL.md" in msg for msg in tool_feedback)

    task_bad = db.enqueue(OWNER, "Unauthorized", "second-req", agent=aid)
    await _step(db, lambda _: reply(instruction("totally_unauthorized_tool", {}, "bad")))
    bad_detail = _view(db, task_bad)
    assert bad_detail["status"] == "failed"
    assert bad_detail["messages"][-1]["text"] == "invalid_tool"
