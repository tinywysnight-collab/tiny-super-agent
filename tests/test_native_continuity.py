"""Native execution under expiring authorization and rejected proposals."""

import json
import time
from contextlib import asynccontextmanager

import pytest
from cryptography.fernet import Fernet
from test_answer_verification import decisions, execute, setup
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_native_revision import FIXED, grader
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos import mcp_oauth
from agentos.store import Problem

pytestmark = pytest.mark.raw_requests


def renewable(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    with store.connection(True) as db:
        db.execute("UPDATE mcp_servers SET auth='oauth' WHERE id='test'")
    grant = {
        "access_token": "fixture-first",
        "refresh_token": "fixture-renew",
        "token_url": "https://issuer.test/token",
        "scope": "read",
        "expires_at": time.time() + 600,
    }
    mcp.set_credential(store, "test", "owner", grant)
    return store, tool, grant, mcp.stored_grant(store, "test", "owner")[1]


def expire(store, grant):
    from agentos.pr_tracking import _cipher

    with store.connection(True) as db:
        db.execute(
            "UPDATE mcp_credentials SET secret=? WHERE server='test' AND member='owner'",
            (_cipher().encrypt(json.dumps(grant | {"expires_at": 0}).encode()),),
        )


@pytest.mark.parametrize("when", ["agent", "grader", "revision", "recheck", "scope", "rejected"])
async def test_renew_during_native_execution(tmp_path, monkeypatch, when):
    store, tool, grant, revision = renewable(tmp_path, monkeypatch)
    agent = define(store, "Reader", tools=[tool])
    thread = store.enqueue(
        OWNER, "Read East.", "one", agent=agent["id"], verification_criteria="Check total."
    )["thread_id"]
    renewals, reads, calls = [], [], []

    async def exchange(srv, url, data):
        renewals.append(1)
        assert data["grant_type"] == "refresh_token"
        if when == "rejected":
            raise Problem(409, "mcp_connection_required")
        return grant | {
            "access_token": "fixture-next",
            "scope": "other" if when == "scope" else "read",
        }

    async def read(store, run, entry, args):
        reads.append(1)
        run["read_grant_revision"] = revision
        return {"total": 7}

    monkeypatch.setattr(mcp_oauth, "exchange", exchange)
    monkeypatch.setattr(mcp, "invoke", read)
    revise = when in {"revision", "recheck"}

    def model(request):
        step = ["lookup", "agent", "grader", "revision", "recheck"][len(calls)]
        calls.append(step)
        if step == when or (step == "grader" and when in {"scope", "rejected"}):
            expire(store, grant)
        if step == "lookup":
            return reply(instruction(tool, {}, "read"))
        if step in {"grader", "recheck"}:
            return grader(not revise or step == "recheck")
        return reply({"content": FIXED})

    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert renewals == [1] and reads == [1]
    assert "fixture-" not in str(detail)
    if when in {"scope", "rejected"}:
        assert (
            detail["status"] == "failed" and detail["messages"][-1]["text"] == "source_unavailable"
        )
    else:
        assert detail["status"] == "completed" and decisions(detail)[0]["status"] == "passed"
        assert len(calls) == (5 if revise else 3)
        assert mcp.stored_grant(store, "test", "owner")[1] == revision


async def test_rotation_reopens_transport_without_replacing_authority(tmp_path, monkeypatch):
    store, _tool, grant, revision = renewable(tmp_path, monkeypatch)
    srv = mcp.server(store, "workspace", "test")
    opened = []

    @asynccontextmanager
    async def session(url, token):
        opened.append(token)
        yield object(), None

    async def exchange(*args):
        return grant | {"access_token": "fixture-next"}

    monkeypatch.setattr(mcp, "session", session)
    monkeypatch.setattr(mcp_oauth, "exchange", exchange)
    async with mcp.run_sessions() as pool:
        for i in range(2):
            if i:
                expire(store, grant)
            token, current = await mcp.execution_grant(store, srv, "owner")
            assert current == revision
            handle, _, _ = await pool.acquire("test", srv["url"], "owner", current, token)
            await pool.release("test", handle)
    assert opened == ["fixture-first", "fixture-next"]


@pytest.mark.parametrize(
    "mode", ["unavailable", "invalid", "child", "repeated", "duplicate", "missing"]
)
async def test_correct_only_unexecuted_collection_decisions(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    thread = store.enqueue(OWNER, "List files", "one", agent="general")["thread_id"]
    bad = instruction("unknown_private_name", {}, "bad")["tool_calls"][0]
    if mode == "invalid":
        bad["function"].update(name="ls", arguments="PRIVATE malformed")
    if mode in ("duplicate", "missing"):
        bad["id"] = "valid" if mode == "duplicate" else ""
    batch = {"tool_calls": [*instruction("ls", {"path": "/"}, "valid")["tool_calls"], bad]}
    sent = []

    def model(req):
        sent.append(json.loads(req.content))
        if mode == "child" and len(sent) == 1:
            return reply(
                instruction(
                    "task", {"description": "List", "subagent_type": "general-purpose"}, "child"
                )
            )
        n = len(sent) - int(mode == "child")
        if n == 1 or mode == "repeated":
            return reply(batch)
        return reply(
            instruction("ls", {"path": "/"}, "alternate") if n == 2 else {"content": "Done."}
        )

    await execute(store, model)
    detail = store.thread(OWNER, thread)
    if mode in {"duplicate", "missing"}:
        assert len(sent) == 1 and detail["status"] == "failed"
        return
    assert len(sent) == {"child": 5, "repeated": 2}.get(mode, 3)
    retry = sent[1 + int(mode == "child")]
    assert "No calls ran" in retry["messages"][-1]["content"]
    assert "call 2" in retry["messages"][-1]["content"]
    assert "PRIVATE" not in str(retry) and "unknown_private_name" not in str(retry)
    if mode != "repeated":
        assert "No calls ran" not in str(sent[-1])
    events = detail["execution_log"][0]["events"]
    requests = [e["data"] for e in events if e["kind"] == "model_request"]
    assert len(requests) == len(sent)
    index = int(mode == "child")
    assert requests[index + 1]["tool_retry_for"] == requests[index]["request_id"]
    assert len([c for c in detail["calls"] if c["name"] == "ls"]) == int(mode != "repeated")
    assert detail["status"] == ("failed" if mode == "repeated" else "completed")


@pytest.mark.parametrize(
    "case",
    [
        "match",
        "criteria",
        "digest",
        "receipt",
        "missing",
        "other",
        "replaced",
        "evidence",
        "unrenewed",
        "draft",
    ],
)
async def test_checkpoint_recovery(tmp_path, monkeypatch, case):
    from agentos import batch_budget, verification_retry

    store, tool, grant, revision = renewable(tmp_path, monkeypatch)
    agent = define(store, "Reader", tools=[tool])
    thread = store.enqueue(
        OWNER, "Read East.", "first", agent=agent["id"], verification_criteria="Check total."
    )["thread_id"]
    calls = []

    async def read(store, run, entry, args):
        run["read_grant_revision"] = revision
        return {"total": 7}

    async def offline(*args):
        raise Problem(502, "mcp_request_failed")

    def model(req):
        calls.append(1)
        if len(calls) == 1:
            return reply(instruction(tool, {}, "read"))
        if len(calls) == 2:
            return reply({"content": FIXED})
        if len(calls) == 3:
            expire(store, grant)
        return grader()

    monkeypatch.setattr(mcp, "invoke", read)
    monkeypatch.setattr(mcp_oauth, "exchange", offline)
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "failed" and not detail.get("verification_retry")
    task, origin = detail["id"], detail["execution_log"][0]["run"]
    actor = OWNER
    with store.connection(True) as db:
        spent = batch_budget.used_for_run(db, {"id": origin})
        if case == "criteria":
            db.execute("UPDATE task_verification_criteria SET criteria='changed'")
        if case == "digest":
            db.execute("""UPDATE run_events SET data=json_set(data,'$.candidate','changed')
                          WHERE kind='answer_verification'""")
        if case == "receipt":
            db.execute("DELETE FROM run_events WHERE kind='answer_verification'")
        if case == "evidence":
            db.execute("""UPDATE tool_calls SET result='{"total": 8}' WHERE NOT framework""")
    if case == "draft":
        original = verification_retry._read_draft

        def altered(*args):
            draft, todos = original(*args)
            return draft | {"text": "Changed."}, todos

        monkeypatch.setattr(verification_retry, "_read_draft", altered)
    if case == "unrenewed":
        from agentos.pr_tracking import _cipher

        with store.connection(True) as db:
            db.execute(
                "UPDATE mcp_credentials SET secret=? WHERE server='test'",
                (_cipher().encrypt(json.dumps(grant).encode()),),
            )
    if case == "missing":
        next(tmp_path.rglob("*.sqlite3")).unlink()
    if case == "other":
        store.add_member("viewer", "test")
        store.invite(OWNER, thread, "viewer")
        with store.connection() as db:
            actor = dict(db.execute("SELECT id,ws FROM users WHERE username='viewer'").fetchone())
    if case == "replaced":
        mcp.set_credential(store, "test", "owner", grant)

    async def exchange(*args):
        assert case not in {"other", "replaced"}
        return grant | {"access_token": "fixture-next"}

    monkeypatch.setattr(mcp_oauth, "exchange", exchange)
    if case == "match":
        result = await verification_retry.recover_initial(store, actor, task, origin)
        assert result["stage"] == "grader"
        with store.connection() as db:
            assert (
                batch_budget.used_for_run(
                    db, {"id": result["run_id"], "task": task, "verification_origin": origin}
                )
                == spent
            )
    with pytest.raises(Problem):
        await verification_retry.recover_initial(store, actor, task, origin)
    if case == "match":
        await execute(store, model)
        detail = store.thread(OWNER, thread)
        assert len(calls) == 4 and len(detail["calls"]) == 1
        assert detail["status"] == "completed" and decisions(detail)[0]["status"] == "passed"
        assert detail["messages"][-1]["text"] == FIXED
    else:
        assert len(store.thread(OWNER, thread)["execution_log"]) == 1


@pytest.mark.parametrize("race", ["winning_refresh", "rejected_stale", "reconnect"])
async def test_stale_refresh_cannot_replace_a_newer_grant(tmp_path, monkeypatch, race):
    from agentos.pr_tracking import _cipher

    store, _, grant, revision = renewable(tmp_path, monkeypatch)
    srv = mcp.server(store, "workspace", "test")
    expire(store, grant)
    winner = grant | {"access_token": "fixture-winner"}

    async def exchange(*args):
        if race == "reconnect":
            mcp.set_credential(store, "test", "owner", winner)
        else:
            with store.connection(True) as db:
                db.execute(
                    "UPDATE mcp_credentials SET secret=? WHERE server='test'",
                    (_cipher().encrypt(json.dumps(winner).encode()),),
                )
        if race == "rejected_stale":
            raise Problem(409, "mcp_connection_required")
        return grant | {"access_token": "fixture-loser"}

    monkeypatch.setattr(mcp_oauth, "exchange", exchange)
    if race == "reconnect":
        with pytest.raises(Problem):
            await mcp.execution_grant(store, srv, "owner")
    else:
        assert await mcp.execution_grant(store, srv, "owner") == ("fixture-winner", revision)
    assert mcp.stored_grant(store, "test", "owner")[0] == winner


async def test_no_extra_decision_at_turn_limit(tmp_path):
    store = setup(tmp_path, designated=False)
    with store.connection(True) as db:
        db.execute(
            "INSERT OR REPLACE INTO agent_harness_limits VALUES ('general',1,?)",
            (json.dumps({"turn_limit": 1}),),
        )
    thread = store.enqueue(OWNER, "List files", "only", agent="general")["thread_id"]
    sent = []

    def model(req):
        sent.append(1)
        return reply(instruction("unknown_tool", {}, "bad"))

    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert len(sent) == 1 and not detail["calls"]
