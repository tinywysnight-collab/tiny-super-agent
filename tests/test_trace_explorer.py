"""Trace discovery and task comparison in a disposable PostgreSQL workspace."""

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store

LIST = "/api/observability/traces"
COMPARE = LIST + "/compare"


@pytest.fixture
def workspace(pg_dsn):
    store = Store(Settings(pg_dsn, password="fixture"))
    store.initialize()
    store.add_member("bob", "fixture")
    owner_token, owner = store.login("owner", "fixture", None)
    bob_token, bob = store.login("bob", "fixture", None)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        yield store, client, owner, bob, owner_token, bob_token


def new(store, user, title, thread=None):
    return store.enqueue(user, title, uuid4().hex, agent="general", thread=thread)


def finish(store, turns, ms, state="completed"):
    run = store.claim()
    assert run
    for _ in range(turns):
        store.record_trace_span(
            run,
            span_id=uuid4().hex[:16],
            parent_span_id=run["root_span_id"],
            operation="chat",
            stage="agent",
            name="chat",
            status="ok",
            started_at=time.time(),
            payload={"content": "sensitive-preview"},
        )
        store.model_call(run, uuid4().hex, "special-model", 100, 20, cached_input=25)
    store.finish(run, state, "Which city?" if state == "waiting" else "private-response")
    with store.connection(True) as db:
        db.execute(
            "UPDATE trace_spans SET duration_ms=%s WHERE run=%s AND stage='run'", (ms, run["id"])
        )
    return run


def reply(store, user, task):
    thread = task["thread_id"]
    question = store.thread(user, thread)["question_id"]
    assert question
    store.enqueue(user, "Shanghai", uuid4().hex, thread=thread, question=question)


def compare(client, *tasks):
    return client.post(COMPARE, json={"tasks": [t["id"] for t in tasks]})


def test_trace_search_and_access(workspace, tmp_path, monkeypatch):
    st, api, owner, bob, token, bob_token = workspace
    a = new(st, owner, "Calendar 100%_done")
    r = finish(st, 1, 500)
    b = new(st, bob, "Confidential task")
    finish(st, 2, 700)
    assert api.get(LIST).status_code == 401
    api.cookies.set("agentos_session", token)
    assert api.get(LIST + "?workspace_id=other").status_code == 403
    assert api.get(LIST, params={"q": "confidential"}).json()["items"] == []
    assert compare(api, a, b).status_code == 404
    st.invite(bob, b["thread_id"], "owner")
    for term in ("calendar", "%_", a["id"], r["id"], r["trace_id"].upper(), a["thread_id"]):
        response = api.get(LIST, params={"q": term, "state": "completed", "days": 1})
        assert response.status_code == 200
        (item,) = response.json()["items"]
        assert item["trace_id"] == r["trace_id"] and item["task_id"] == a["id"]
        assert r["id"] not in response.text
        assert item["turns"] == 1 and item["duration_ms"] == 500 and item["tokens"] == 120
        assert "private-response" not in response.text and "sensitive-preview" not in response.text
    assert len(api.get(LIST, params={"q": "special-model"}).json()["items"]) == 2
    assert len(api.get(LIST, params={"q": "general agent"}).json()["items"]) == 2
    assert api.get(LIST, params={"state": "failed"}).json()["items"] == []
    assert api.get(LIST, params={"q": "a\x00b"}).status_code == 422
    assert len(compare(api, a, b).json()["items"]) == 2
    cmap = tmp_path / "channels.yaml"
    users = "users:\n  bob: gh-bob\nrepositories:\n  demo/repo:\n"
    cmap.write_text(users + "    developers: [bob]\n")
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap))
    with st.connection(True) as db:
        db.execute(
            "INSERT INTO channel_threads VALUES ('workspace','github','demo/repo',1,'pr',%s,0)",
            (a["id"],),
        )
    api.cookies.set("agentos_session", bob_token)
    assert len(compare(api, a, b).json()["items"]) == 2
    cmap.write_text(users + "    developers: []\n")
    assert compare(api, a, b).status_code == 404
    assert [x["task_id"] for x in api.get(LIST).json()["items"]] == [b["id"]]


def test_clarification_keeps_run_history_and_shows_current_task_status(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    task = new(st, owner, "Forecast")
    older = finish(st, 2, 250, "waiting")
    (waiting,) = api.get(LIST, params={"state": "waiting"}).json()["items"]
    assert waiting["task_status"] == "waiting"
    reply(st, owner, task)
    final = finish(st, 1, 500)
    assert not st.thread(owner, task["thread_id"])["question_id"]
    assert api.get(LIST, params={"state": "waiting"}).json()["items"] == []
    other = new(st, owner, "Forecast")
    assert len(api.get(LIST, params={"q": "Forecast"}).json()["items"]) == 2
    (item,) = api.get(LIST, params={"state": "completed", "q": older["trace_id"]}).json()["items"]
    assert item["task_status"] == "completed" and item["runs"] == 2
    first, second = item["traces"]
    assert first["matched"] and first["trace_id"] == older["trace_id"]
    assert not second["matched"] and second["trace_id"] == final["trace_id"]
    assert [first["state"], second["state"]] == ["waiting", "completed"]
    assert item["turns"] == 3 and item["duration_ms"] == 750 and item["tokens"] == 360
    summary, _ = compare(api, task, other).json()["items"]
    for key in ("task_id", "task_status", "runs", "turns", "duration_ms", "tokens"):
        assert item[key] == summary[key]


def test_pagination_never_splits_one_task(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    first = new(st, owner, "Original")
    finish(st, 1, 10)
    for i in range(10):
        new(st, owner, f"Another {i}")
        finish(st, 1, 10)
    new(st, owner, "Continuation", first["thread_id"])
    finish(st, 1, 10)
    page = api.get(LIST).json()
    assert len(page["items"]) == 10 and page["next"]
    last = api.get(LIST, params={"before": page["next"]}).json()
    assert len(last["items"]) == 1 and last["next"] is None
    assert len({t["task_id"] for t in page["items"] + last["items"]}) == 11
    assert page["items"][0]["task_id"] == first["id"]
    assert len(page["items"][0]["traces"]) == 2


def test_page_boundaries_and_legacy_rows(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    tasks = [new(st, owner, f"Job {i}") for i in range(12)]
    with st.connection(True) as db:
        db.execute("UPDATE runs SET queued_at=0 WHERE task=%s", (tasks[0]["id"],))
        db.execute("UPDATE runs SET mode='channel_ingest' WHERE task=%s", (tasks[1]["id"],))
    first = api.get(LIST).json()
    assert len(first["items"]) == 10
    new(st, owner, "Another job")
    last = api.get(LIST, params={"before": first["next"]}).json()
    assert last["next"] is None and len(last["items"]) == 1
    assert last["items"][0]["task_id"] == tasks[0]["id"]
    assert last["items"][0]["tokens"] is None
    assert not api.get(LIST, params={"before": first["next"], "days": 7}).json()["items"]


def test_comparison_uses_task_not_run_and_excludes_superseded(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    a = new(st, owner, "Calendar")
    r = finish(st, 2, 500)
    new(st, owner, "Follow up", a["thread_id"])
    finish(st, 1, 1200)
    b = new(st, owner, "Budget")
    old = finish(st, 1, 250)
    c = new(st, owner, "Pending")
    with st.connection(True) as db:
        db.execute("DELETE FROM trace_spans WHERE run=%s", (old["id"],))
        db.execute(
            """INSERT INTO trace_spans
            (created, span_id, trace_id, task, run, ws, lease, operation, stage, name, status, started_at)
            SELECT created, 'superseded-turn', trace_id, task, run, ws, 'old', 'chat', 'agent',
                   'chat', 'superseded', started_at FROM trace_spans
            WHERE run=%s AND stage='run'""",
            (r["id"],),
        )
        db.execute(
            """INSERT INTO tool_calls (run,name,args,result,status)
                    VALUES (%s,'sample','{}','{}','failed')""",
            (r["id"],),
        )
    assert compare(api, a, a).status_code == 422
    res = compare(api, b, a, c)
    assert res.status_code == 200 and "private-response" not in res.text
    legacy, item, pending = res.json()["items"]
    assert item["task_id"] == a["id"] and item["runs"] == 2
    assert "run_id" not in item
    assert item["turns"] == 3 and item["duration_ms"] == 1700
    assert item["tokens"] == 360 and item["cached_input"] == 75
    assert item["input"] == 300 and item["output"] == 60
    assert item["tool_calls"] == 1 and item["tool_failures"] == 1
    assert item["estimated_usd"] is None and not item["estimated"]
    assert legacy["turns"] == 1 and legacy["estimated"]
    assert legacy["duration_ms"] is not None
    assert pending["turns"] is None and pending["duration_ms"] is None and pending["tokens"] is None


def test_comparison_and_list_exclude_ingest_and_flag_incomplete_usage(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    a = new(st, owner, "Review")
    run = finish(st, 1, 900)
    new(st, owner, "More", a["thread_id"])
    hidden = finish(st, 2, 400)
    b = new(st, owner, "Other")
    finish(st, 1, 250)
    with st.connection(True) as db:
        db.execute("UPDATE runs SET mode='channel_ingest' WHERE id=%s", (hidden["id"],))
        db.execute(
            "INSERT INTO run_model_requests (run,model,count) VALUES (%s,'special-model',2)",
            (run["id"],),
        )
    result = compare(api, a, b).json()["items"][0]
    assert result["tokens"] == 120 and result["partial"]
    assert result["turns"] == 1 and result["runs"] == 1
    (item,) = api.get(LIST, params={"q": "Review"}).json()["items"]
    assert item["tokens"] == 120 and item["incomplete"]
