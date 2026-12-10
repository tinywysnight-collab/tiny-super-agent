import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from agentos.api import create_app
from agentos.store import Settings, Store


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        yield store, client


def sign_in(client, username="owner"):
    login = client.post("/api/login", json={"username": username, "password": "test"})
    assert login.is_success


def subscribe(client, path="/api/events", origin="http://testserver"):
    return client.websocket_connect(path, headers={"Origin": origin})


def test_committed_updates_reach_both_windows_and_reconnect(workspace):
    store, client = workspace
    sign_in(client)
    with subscribe(client) as first, subscribe(client) as second:
        assert first.receive_json() == second.receive_json() == {"revision": 0}
        task = client.post(
            "/api/tasks", json={"agent_id": "general", "text": "Weather?", "request_id": "new"}
        ).json()
        notice = first.receive_json()
        assert list(notice) == ["revision"] and notice["revision"] > 0
        assert second.receive_json() == notice
        # The independent Worker writes the same database without calling the API.
        worker_store = Store(store.cfg)
        run = worker_store.claim()
        worker_store.finish(run, "waiting", "Which city?")
        with worker_store.connection() as db:
            revision = db.execute("SELECT MAX(seq) FROM run_events").fetchone()[0]
        for window in (first, second):
            update = window.receive_json()
            if update["revision"] < revision:  # the claim may arrive ahead of the question
                update = window.receive_json()
            assert update == {"revision": revision}
    with subscribe(client) as reconnected:
        assert reconnected.receive_json() == {"revision": revision}
        history = client.get("/api/threads/" + task["thread_id"]).json()["messages"]
        assert [m["text"] for m in history] == ["Weather?", "Which city?"]


def test_subscribe_requires_the_same_origin_and_active_workspace_session(workspace):
    _, client = workspace
    with pytest.raises(WebSocketDisconnect) as closed, subscribe(client):
        pass
    assert closed.value.code == 1008

    sign_in(client)
    for url, origin in (
        ("/api/events", "http://different.test"),
        ("/api/events?workspace_id=elsewhere", "http://testserver"),
    ):
        with pytest.raises(WebSocketDisconnect) as closed, subscribe(client, url, origin):
            pass
        assert closed.value.code == 1008
    with subscribe(client) as active:
        assert active.receive_json() == {"revision": 0}
        assert client.post("/api/logout").is_success
        with pytest.raises(WebSocketDisconnect) as closed:
            active.receive_json()
        assert closed.value.code == 1008


def test_private_thread_updates_appear_for_colleague_on_invitation(workspace):
    store, client = workspace
    store.add_member("colleague", "test")
    sign_in(client)
    owner = store.identity(client.cookies.get("agentos_session"))
    with subscribe(client) as owner_window:
        assert owner_window.receive_json() == {"revision": 0}
        sign_in(client, "colleague")
        with subscribe(client) as colleague:
            assert colleague.receive_json() == {"revision": 0}
            task = store.enqueue(owner, "Private first", "private", agent="general")
            private = owner_window.receive_json()
            assert client.get("/api/tasks").json() == []
            store.invite(owner, task["thread_id"], "colleague")
            shared = owner_window.receive_json()
            assert shared["revision"] > private["revision"]
            assert colleague.receive_json() == shared
            assert client.post("/api/logout").is_success
            with pytest.raises(WebSocketDisconnect):
                colleague.receive_json()
        store.enqueue(owner, "A later message", "reply", thread=task["thread_id"])
        assert owner_window.receive_json()["revision"] > shared["revision"]
