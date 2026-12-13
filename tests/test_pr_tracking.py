import httpx
import pytest
from cryptography.fernet import Fernet
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, ignore_framework_receipt, invoke_tool

from agentos.deep_graph import build_graph, wire_name
from agentos.store import TOOL_NAMES, Problem, Settings, Store

URL = "https://github.com/example/project/pull/17"


async def test_empty_agent_has_internal_tracking_tool_and_can_change_interval(tmp_path):
    from agentos.pr_tracking import track

    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    store.enqueue(user, "Track this PR", "start", agent="general")
    run = store.claim()
    tool_calls = [
        {"pr_url": URL},
        {"interval_minutes": 10},
        {"pr_url": URL},
    ]
    results = []

    async def schedule(**kwargs):
        result = track(store, run, **kwargs)
        results.append(result)
        return result

    async def forbidden(*args):
        raise AssertionError(args)

    model = ScriptModel(
        responses=[
            *(invoke_tool("track_pull_request", args, str(i)) for i, args in enumerate(tool_calls)),
            AIMessage(content="Done"),
        ]
    )
    graph = build_graph(
        model, "", [], {}, forbidden, InMemorySaver(), ignore_framework_receipt, track_pr=schedule
    )
    await graph.ainvoke({"messages": [("user", "Track this PR")]}, config("general"))
    assert [r["interval_minutes"] for r in results] == [1, 10, 10]
    assert len({r["thread_id"] for r in results}) == 1
    assert all("track_pull_request" in offered for offered in model.exposures)
    assert "track_pull_request" not in TOOL_NAMES
    assert wire_name("track_pull_request") != "track_pull_request"


async def test_poller_uses_personal_sync_token_and_keeps_due_time(tmp_path, monkeypatch):
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(user, "Track this PR", "start", agent="general")["thread_id"]
    run = store.claim()
    save_sync_token(store, user, "fixture-token")
    track(store, run, URL, 3)
    seen = []

    def provider(req):
        assert req.headers["authorization"] == "Bearer fixture-token"
        seen.append(req.url.path)
        if req.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {"sha": "intermediate", "commit": {"message": "Earlier change"}},
                    {"sha": "abcdef", "commit": {"message": "Current head"}},
                ],
            )
        if req.url.path.endswith("/17"):
            return httpx.Response(200, json={"head": {"sha": "abcdef"}, "title": "Demo"})
        return httpx.Response(
            200,
            json=[
                {
                    "id": 42,
                    "updated_at": "2026-01-01",
                    "html_url": URL + "#comment-42",
                    "body": "Ready",
                    "user": {"login": "alice"},
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        poller = GitHubPoller(store, http)
        assert await poller.once()
        assert not await poller.once()
        with store.connection(True) as db:
            due = db.execute("SELECT next_due FROM pr_tracks").fetchone()[0]
            import time

            assert time.time() + 175 < due <= time.time() + 181
            db.execute("UPDATE pr_tracks SET next_due=0")
        assert await GitHubPoller(store, http).once()
    texts = [m["text"] for m in store.thread(user, thread)["messages"]]
    assert sum("abcdef" in s for s in texts) == 1
    assert sum("intermediate" in s for s in texts) == 1
    assert len(seen) == 7
    assert not any("fixture-token" in s for s in texts)
    with pytest.raises(Problem):
        track(store, run, "https://other.example/example/project/pull/17", 2)


async def test_independent_comment_cursors_survive_failure_and_worker_handoff(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from agentos.pr_tracking import GitHubPoller, save_sync_token, track

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Track this PR", "start", agent="general")["thread_id"]
    run = store.claim()
    save_sync_token(store, owner, "fixture-token")
    track(store, run, URL)
    marks = {"issues": 1000, "pulls": 2000}
    queries = {}
    fail_inline = False

    def provider(request):
        path = request.url.path
        if path.endswith("/commits"):
            return httpx.Response(200, json=[])
        if path.endswith("/17"):
            return httpx.Response(200, json={"head": {"sha": "head"}, "title": "Demo"})
        feed = path.split("/")[-3]
        since = request.url.params.get("since")
        queries[feed] = datetime.fromisoformat(since).timestamp() if since else None
        if feed == "pulls" and fail_inline:
            return httpx.Response(503)
        stamp = datetime.fromtimestamp(marks[feed], UTC).isoformat()
        return httpx.Response(200, json=[{"updated_at": stamp, "id": 1,
            "html_url": URL, "body": f"{feed}-{marks[feed]}", "user": {"login": "alice"}}])

    async def poll():
        with store.connection(True) as db:
            db.execute("UPDATE pr_tracks SET next_due=0")
        assert await GitHubPoller(store, http).once()

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        # Existing tracks begin at the last fully committed poll.
        with store.connection(True) as db:
            db.execute("UPDATE pr_tracks SET last_sync=500")
        await poll()
        assert queries == {"issues": 499, "pulls": 499}
        marks["issues"] = 1100
        fail_inline = True
        await poll()
        assert queries == {"issues": 999, "pulls": 1999}
        assert not any("issues-1100" in m["text"] for m in store.thread(owner, thread)["messages"])
        fail_inline = False
        await poll()
        assert queries == {"issues": 999, "pulls": 1999}
        await poll()
        assert queries == {"issues": 1099, "pulls": 1999}
    texts = [m["text"] for m in store.thread(owner, thread)["messages"]]
    for value in ("issues-1000", "issues-1100", "pulls-2000"):
        assert sum(value in text for text in texts) == 1


async def test_takeover_and_approval_bind_distinct_members(tmp_path, monkeypatch):
    from agentos.pr_actions import approved_tool, decide, takeover
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "db", password="test", native_harness=True))
    store.initialize()
    owner = {"id": "owner", "username": "owner", "ws": "workspace"}
    store.add_member("bob", "test")
    _, bob = store.login("bob", "test", None)
    thread = store.enqueue(owner, "Track " + URL, "start", agent="general")["thread_id"]
    run = store.claim()
    track(store, run, URL, 10)
    store.finish(run, "completed", "Tracking")
    store.invite(owner, thread, "bob")
    save_sync_token(store, bob, "bob-token")
    track_id = store.thread(owner, thread)["pr_tracking"][0]["id"]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(403))
    ) as http:
        with pytest.raises(Problem, match="sync_access_required"):
            await takeover(store, bob, track_id, http)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as http:
        await takeover(store, bob, track_id, http)
        with pytest.raises(Problem, match="tracking_active"):
            await takeover(store, bob, track_id, http)
        poller = GitHubPoller(store, http)
        claimed = poller.claim()
        assert claimed["interval_minutes"] == 10 and claimed["sync_owner"] == bob["id"]
        poller.finish(
            claimed, [("issues:1:v1", "sam: @Agent review this PR\n" + URL)], None, 0, True
        )
    action = store.thread(owner, thread)["pr_actions"][0]
    assert action["state"] == "pending"
    decide(store, owner, action["message"], "approve", "thread")
    with pytest.raises(Problem, match="action_already_handled"):
        decide(store, bob, action["message"], "approve", "pr")
    review = store.claim()
    assert review["author"] == owner["id"] and review["approval_scope"]["destination"] == "thread"
    assert review["verification_trigger"] == "approval"
    args = {"repo": "example/project", "number": 17}
    assert approved_tool(review["approval_scope"], {"github": True, "name": "read_diff"}, args)
    assert not approved_tool(
        review["approval_scope"], {"github": True, "name": "post_comment"}, args
    )
    assert not approved_tool(
        review["approval_scope"], {"github": True, "name": "read_pr"}, args | {"number": 18}
    )
    assert (
        store.enqueue(owner, "Keep tracking " + URL, "again", agent="general")["thread_id"]
        == thread
    )


async def test_renewable_sync_retries_only_with_its_own_rotated_grant(tmp_path, monkeypatch):
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_GITHUB_SYNC_CLIENT_ID", "sync-app")
    monkeypatch.setenv("AGENTOS_GITHUB_SYNC_CLIENT_SECRET", "test-secret")
    store = Store(Settings(tmp_path / "sync.db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    store.enqueue(user, "Track a PR", "start", agent="general")
    save_sync_token(store, user, "expired-access", "sync-refresh")
    track(store, store.claim(), URL)
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/login/oauth/access_token":
            assert b"refresh_token=sync-refresh" in request.content
            return httpx.Response(
                200, json={"access_token": "new-access", "refresh_token": "new-refresh"}
            )
        if request.headers["Authorization"] == "Bearer expired-access":
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer new-access"
        return httpx.Response(
            200,
            json={"head": {"sha": "a"}, "title": "Demo"}
            if request.url.path.endswith("/17")
            else [],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await GitHubPoller(store, http).once()
    assert calls.count("/login/oauth/access_token") == 1
    with store.connection() as db:
        assert db.execute("SELECT pause,last_sync FROM pr_tracks").fetchone()["last_sync"]
