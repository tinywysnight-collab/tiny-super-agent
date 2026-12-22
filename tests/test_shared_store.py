import sys

import pytest

from agentos.main import main
from agentos.store import Problem, Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.fixture
def collaboration(pg_dsn):
    store = Store(
        Settings(pg_dsn, username="alice", password="owner-password")
    )
    store.initialize()
    store.add_member("bob", "bob-password")
    ta, alice = store.login("alice", "owner-password", None)
    tb, bob = store.login("bob", "bob-password", None)
    return store, alice, bob, (store.digest(ta), store.digest(tb))


def test_private_publications_authors_and_invitations(collaboration):
    store, alice, bob, sessions = collaboration
    a, b = sessions
    first = store.enqueue(alice, "weather", "same-key", agent="general")
    tid = first["thread_id"]
    run = store.claim()
    store.model_call(run, "only-receipt", "glm-5.4", 4, 2)
    store.finish(run, "waiting", "Which city?")
    latest = store.session_revisions(sessions)
    assert latest[a] > 0 and latest[b] == 0
    assert store.tasks(bob) == []
    assert store.workspace_usage(bob).model_calls == 0
    with pytest.raises(Problem, match="not_found"):
        store.thread(bob, tid)
    with pytest.raises(Problem, match="not_found"):
        store.enqueue(bob, "private?", "other", thread=tid)
    with pytest.raises(Problem, match="not_found"):
        store.invite(bob, tid, "alice")
    with pytest.raises(Problem, match="member_not_found"):
        store.invite(alice, tid, "absent")

    other = store.enqueue(bob, "weather", "same-key", agent="general")
    assert tid != other["thread_id"]
    assert store.enqueue(alice, "weather", "same-key", agent="general")["thread_id"] == tid
    before_invite = store.session_revisions(sessions)
    store.invite(alice, tid, "bob")
    invited = store.session_revisions(sessions)
    assert invited[b] > before_invite[b] and invited[b] == invited[a]
    store.invite(alice, tid, "bob")
    assert store.session_revisions(sessions) == invited
    assert [t["creator_name"] for t in store.tasks(bob)] == ["bob", "alice"]
    assert [t["thread_id"] for t in store.tasks(alice)] == [tid]
    assert store.thread(alice, tid)["can_invite"]
    view = store.thread(bob, tid)
    assert not view["can_invite"]
    assert store.workspace_usage(bob).model_calls == 1
    with pytest.raises(Problem, match="access_denied"):
        store.invite(bob, tid, "alice")
    answer = {"thread": tid, "question": view["question_id"]}
    store.enqueue(bob, "Shanghai", "answer", **answer)
    store.enqueue(bob, "Shanghai", "answer", **answer)
    messages = store.thread(alice, tid)["messages"]
    assert [m["author_id"] for m in messages] == [alice["id"], None, bob["id"]]
    assert [m["author_name"] for m in messages] == ["alice", None, "bob"]
    assert messages == store.thread(bob, tid)["messages"]


def test_unavailable_members_and_revoked_sessions(collaboration):
    store, alice, _, sessions = collaboration
    tid = store.enqueue(alice, "private", "x")["thread_id"]
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('other')")
        db.execute(
            "INSERT INTO users(id,ws,username,password) VALUES ('external','other','external','unused')"
        )
        db.execute("DELETE FROM sessions WHERE token=%s", (sessions[1],))
    with pytest.raises(Problem, match="member_not_found"):
        store.invite(alice, tid, "external")
    assert list(store.session_revisions(sessions)) == [sessions[0]]


def test_cli_add_member_preserves_existing_password(pg_dsn, monkeypatch):
    settings = Settings(pg_dsn, username="alice", password="owner-password")
    store = Store(settings)
    store.initialize()
    monkeypatch.setenv("AGENTOS_DB", str(settings.database))
    monkeypatch.setenv("AGENTOS_MEMBER_PASSWORD", "first-password")
    monkeypatch.setattr(sys, "argv", ["agentos", "add-member", "bob"])
    main()
    token, bob = store.login("bob", "first-password", None)
    assert bob["ws"] == "workspace"
    monkeypatch.setenv("AGENTOS_MEMBER_PASSWORD", "replacement")
    with pytest.raises(SystemExit) as failure:
        main()
    assert failure.value.code != 0
    assert store.identity(token)["id"] == bob["id"]
    assert store.login("bob", "first-password", None)[1] == bob


def test_upgrade_preserves_private_history_and_submission_ids(tmp_path, pg_dsn):
    del tmp_path
    from agentos.execution_log import record
    from agentos.store import salted_password

    store = Store(Settings(pg_dsn, username="alice", password="pw"))
    store.initialize_schema()
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces (id) VALUES ('workspace')")
        db.execute(
            """INSERT INTO users (id, ws, username, password, locale)
               VALUES ('owner', 'workspace', 'alice', %s, 'en')""",
            (salted_password("pw"),),
        )
        db.execute("INSERT INTO routers (id, ws, owner) VALUES ('main', 'workspace', 'owner')")
        db.execute(
            """INSERT INTO agents (id, ws, owner, display_name)
               VALUES ('general', 'workspace', 'owner', 'General Agent')"""
        )
        db.execute(
            """INSERT INTO versions (agent, version, name, instructions, tools, model)
               VALUES ('general', 1, 'General Agent', 'Help the user with their request.', '[]'::jsonb, 'glm-5.4')"""
        )
        db.execute(
            """INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created)
               VALUES ('t', 'thread', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'original', 'completed', NULL, 1)"""
        )
        db.execute("INSERT INTO task_members (member, task) VALUES ('owner', 't')")
        db.execute(
            """INSERT INTO runs (id, task, ws, author, request_id, input, state, agent_id, version)
               VALUES ('r', 't', 'workspace', 'owner', 'key', 'original', 'completed', 'general', 1)"""
        )
        db.execute(
            """INSERT INTO messages (task, run, role, text, created, time_source)
               VALUES ('t', 'r', 'user', 'original', 1.0, 'publication'),
                      ('t', 'r', 'assistant', 'done', 2.0, 'event')"""
        )
        record(db, "r", "completed", {}, created=2.0)
        db.execute(
            """INSERT INTO model_calls (id, run, model, input, output)
               VALUES ('m', 'r', 'glm-5.4', 5, 1)"""
        )
    store.initialize()
    _, owner = store.login("alice", "pw", None)
    store.add_member("bob", "pwd")
    bob = store.login("bob", "pwd", None)[1]
    assert store.tasks(bob) == []
    assert store.enqueue(owner, "original", "key", agent="general")["thread_id"] == "thread"
    messages = store.thread(owner, "thread")["messages"]
    assert [m["author_name"] for m in messages] == ["alice", None]
    assert [(m["time_source"], m["created"]) for m in messages] == [("publication", 1), ("event", 2)]
    assert store.workspace_usage(owner).total == 6


def test_task_activity_uses_persisted_events_and_preserves_publication(collaboration):
    store, owner, _, _ = collaboration
    older = store.enqueue(owner, "First task", "first", agent="general")
    run = store.claim()
    store.finish(run, "completed", "First result")
    newer = store.enqueue(owner, "Second task", "second", agent="general")
    store.enqueue(owner, "Follow up", "follow-up", thread=older["thread_id"])
    second, first = store.tasks(owner)
    assert first["created"] == older["created"] < second["created"]
    assert first["last_activity_at"] > second["last_activity_at"]
    with store.connection(True) as db:
        db.execute("DELETE FROM run_events WHERE run IN (SELECT id FROM runs WHERE task=%s)", (newer["id"],))
    assert store.tasks(owner)[0]["last_activity_at"] == newer["created"]


def test_each_message_has_a_durable_server_time(collaboration):
    store, owner, _, _ = collaboration
    task = store.enqueue(owner, "Weather?", "message-1", agent="general")
    run = store.claim()
    store.finish(run, "waiting", "Which city?", partial_text="I can check.")
    view = store.thread(owner, task["thread_id"])
    store.enqueue(owner, "Shanghai", "message-2", thread=task["thread_id"], question=view["question_id"])
    messages = store.thread(owner, task["thread_id"])["messages"]
    assert len(messages) == 4
    assert all(m["time_source"] == "sent" and m["created"] > 0 for m in messages)
    assert [m["created"] for m in messages] == sorted(m["created"] for m in messages)
    store.initialize()
    assert store.thread(owner, task["thread_id"])["messages"] == messages
