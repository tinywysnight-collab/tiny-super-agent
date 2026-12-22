"""Tests for GitHub polling Channels, YAML identity/role map, dynamic access, and legacy retirement."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from legacy_delegation import historical_definition

from agentos.api import create_app
from agentos.channels import load_channel_map
from agentos.crypto import cipher
from agentos.execution_log import record
from agentos.store import Problem, Settings, Store, uid

_NEXT_PG_DSN = None


def _val(row: object) -> object:
    assert isinstance(row, dict)
    return next(iter(row.values()))


@pytest.fixture(autouse=True)
def _bind_channel_dsn_factory(pg_dsn_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("test_channels._NEXT_PG_DSN", pg_dsn_factory)


def _make_store(_unused_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    assert _NEXT_PG_DSN is not None
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(_NEXT_PG_DSN(), "owner", "owner-pass", "gpt-test"))
    store.initialize()
    return store


def _login(api: TestClient, username: str, password: str) -> dict:
    r = api.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _create_channel_task(
    store: Store,
    *,
    owner_id: str,
    repo: str,
    item_number: int = 17,
    item_kind: str = "pr",
    title: str = "PR #17: Checkout fix",
) -> dict:
    task_id = uid()
    thread_id = uid()
    run_id = uid()
    now = time.time()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO tasks(
                   id,thread_id,router_id,ws,owner,agent_id,version,model,title,status,question_id,created,rubric
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'',%s,NULL)""",
            (task_id, thread_id, "main", "workspace", owner_id, "general", 1, "gpt-test", title, "completed", now),
        )
        db.execute("UPDATE tasks SET question_id=NULL WHERE id=%s", (task_id,))
        db.execute("INSERT INTO task_members(member,task) VALUES (%s,%s)", (owner_id, task_id))
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
               VALUES ('workspace','github',%s,%s,%s,%s,%s)""",
            (repo.lower(), item_number, item_kind, task_id, now),
        )
        db.execute(
            """INSERT INTO runs(id,task,ws,author,request_id,input,state,mode)
               VALUES (%s,%s,'workspace',%s,%s,%s,'completed','channel_ingest')""",
            (run_id, task_id, owner_id, f"ingest:{repo}:{item_number}", title),
        )
        db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (%s,%s,'external',%s)",
            (task_id, run_id, f"GitHub PR {repo}#{item_number}"),
        )
        record(db, run_id, "queued", {"mode": "channel_ingest"})
        record(db, run_id, "model_request", {"model": "gpt-test"})
        db.execute(
            "INSERT INTO run_model_requests(run,model,count) VALUES (%s,%s,1)",
            (run_id, "gpt-test"),
        )
        db.execute(
            "INSERT INTO model_calls(id,run,model,input,output) VALUES (%s,%s,%s,%s,%s)",
            ("mc-1", run_id, "gpt-test", 100, 20),
        )
        record(db, run_id, "completed", {})
        return dict(db.execute("SELECT * FROM tasks WHERE id=%s", (task_id,)).fetchone())


def test_crypto_cipher_helper_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTOS_CREDENTIAL_KEY", raising=False)
    with pytest.raises(Problem) as missing:
        cipher()
    assert missing.value.status == 503 and missing.value.code == "credential_key_missing"

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", "not-a-valid-fernet-key")
    with pytest.raises(Problem) as invalid:
        cipher()
    assert invalid.value.status == 503 and invalid.value.code == "credential_key_invalid"

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    token = cipher().encrypt(b"secret")
    assert cipher().decrypt(token) == b"secret"


def test_channel_map_loader_validation_and_stat_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    map_file = tmp_path / "channel-map.yaml"
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    missing = load_channel_map()
    assert missing.status == "missing"
    assert missing.user_to_github == {}
    assert missing.repo_members == {}

    map_file.write_text(
        """
users:
  owner: Alice
  gb1: GH-GB1
  gb2: gh-gb2
repositories:
  Demo/Billing:
    developers: [gb1]
    testers: [gb2]
    reviewers: []
""",
        encoding="utf-8",
    )
    ok = load_channel_map()
    assert ok.status == "ok"
    assert ok.github_to_user == {"alice": "owner", "gh-gb1": "gb1", "gh-gb2": "gb2"}
    assert ok.repo_members == {"demo/billing": frozenset({"gb1", "gb2"})}
    # Stat cache returns identical object when untouched
    assert load_channel_map() is ok

    # Duplicate GitHub login fails closed
    map_file.write_text(
        "users:\n  gb1: same-gh\n  gb2: SAME-GH\nrepositories:\n  demo/billing:\n    members: [gb1]\n",
        encoding="utf-8",
    )
    dup = load_channel_map()
    assert dup.status == "invalid"
    assert dup.error == "duplicate_github_login"
    assert dup.repo_members == {} and dup.github_to_user == {}

    # Malformed YAML fails closed
    map_file.write_text("users: [\n  broken", encoding="utf-8")
    bad = load_channel_map()
    assert bad.status == "invalid"
    assert bad.error == "yaml_parse_error"

    # user_map alias is accepted
    map_file.write_text(
        "user_map:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    members: [gb1]\n",
        encoding="utf-8",
    )
    alias = load_channel_map()
    assert alias.status == "ok"
    assert alias.github_to_user == {"gh-gb1": "gb1"}


def test_dynamic_channel_thread_access_usage_revisions_and_retired_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    store.add_member("outsider_dev", "out-pass")

    with store.connection() as db:
        gb1_id = db.execute("SELECT id FROM users WHERE username='gb1'").fetchone()["id"]

    task = _create_channel_task(store, owner_id=gb1_id, repo="demo/billing", item_number=17)

    app = create_app(store)
    headers = {"x-workspace-request": "1"}
    with (
        TestClient(app, headers=headers) as admin_cli,
        TestClient(app, headers=headers) as gb1_cli,
        TestClient(app, headers=headers) as gb2_cli,
        TestClient(app, headers=headers) as out_cli,
    ):
        _login(admin_cli, "owner", "owner-pass")
        _login(gb1_cli, "gb1", "gb1-pass")
        _login(gb2_cli, "gb2", "gb2-pass")
        _login(out_cli, "outsider_dev", "out-pass")

        # Retired PR sync endpoints are gone
        assert admin_cli.get("/api/connections/github/sync").status_code == 404
        assert admin_cli.put("/api/connections/github/sync", json={"token": "x"}).status_code == 404
        assert admin_cli.delete("/api/connections/github/sync").status_code == 404
        assert admin_cli.post("/api/pr-tracking/1/takeover").status_code == 404
        assert admin_cli.post("/api/pr-actions/1", json={"action": "ignore"}).status_code == 404

        # Admin, owner gb1, and YAML member gb2 see thread & usage; outsider_dev does not
        for cli in (admin_cli, gb1_cli, gb2_cli):
            ids = [t["id"] for t in cli.get("/api/tasks").json()]
            assert task["id"] in ids
            detail = cli.get(f"/api/threads/{task['thread_id']}").json()
            assert detail["can_invite"] is False
            assert "pr_tracking" not in detail and "pr_actions" not in detail
            usage = cli.get("/api/usage").json()
            assert usage["model_requests"] == 1

        assert out_cli.get("/api/tasks").json() == []
        assert out_cli.get(f"/api/threads/{task['thread_id']}").status_code == 404
        assert out_cli.get("/api/usage").json()["model_requests"] == 0

        # Manual invitation is rejected on Channel threads even by owner
        inv = gb1_cli.post(
            f"/api/threads/{task['thread_id']}/members", json={"username": "outsider_dev"}
        )
        assert inv.status_code == 403
        assert inv.json() == {"error": "channel_membership_managed"}

        # Record session revisions before revoking gb2 in YAML
        gb2_tok = store.digest(gb2_cli.cookies["agentos_session"])
        rev_before = store.session_revisions((gb2_tok,))[gb2_tok]

        # Revoke gb2 from demo/billing in YAML (no new polling events)
        map_file.write_text(
            """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: []
""",
            encoding="utf-8",
        )
        rev_after = store.session_revisions((gb2_tok,))[gb2_tok]
        assert rev_after != rev_before

        # gb2 immediately loses list, detail, reply, and workspace usage visibility
        assert gb2_cli.get("/api/tasks").json() == []
        assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 404
        assert (
            gb2_cli.post(
                f"/api/threads/{task['thread_id']}/messages",
                json={"text": "still there?", "request_id": "gb2-revoked-reply"},
            ).status_code
            == 404
        )
        assert gb2_cli.get("/api/usage").json()["model_requests"] == 0

        # Admin and owner gb1 keep access even if YAML is broken/removed
        map_file.unlink()
        assert admin_cli.get(f"/api/threads/{task['thread_id']}").status_code == 200
        assert gb1_cli.get(f"/api/threads/{task['thread_id']}").status_code == 200
        assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 404

        # Restoring gb2 in YAML immediately restores visibility and usage
        map_file.write_text(
            """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
            encoding="utf-8",
        )
        assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 200
        assert gb2_cli.get("/api/usage").json()["model_requests"] == 1


def test_pre_upgrade_pr_approval_migration_scopes_only_active_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _make_store(tmp_path, monkeypatch)
    _, owner = store.login("owner", "owner-pass", None)

    # Task 1: Active waiting pr_approval_run -> must be failed & cleared cleanly
    t1 = store.enqueue(owner, "Approve PR #1", "t1-init", agent="general")
    r1 = store.claim()
    assert r1 is not None
    store.finish(r1, "waiting", "Need OAuth for PR #1", interrupt_id="int-1")
    t1_detail = store.thread(owner, t1["thread_id"])
    t1_qid = t1_detail["question_id"]
    with store.connection(True) as db:
        msg_seq = _val(db.execute(
            "SELECT seq FROM messages WHERE task=%s ORDER BY seq DESC LIMIT 1", (t1["id"],)
        ).fetchone())
        db.execute(
            """INSERT INTO thread_checkpoints(task,agent_id,checkpoint_ref,interrupt_id,input_seq)
               VALUES (%s,'general',%s::jsonb,%s,%s)
               ON CONFLICT (task, agent_id) DO UPDATE
               SET checkpoint_ref=EXCLUDED.checkpoint_ref,
                   interrupt_id=EXCLUDED.interrupt_id,
                   input_seq=EXCLUDED.input_seq""",
            (t1["id"], json.dumps({"cp": 1}), "int-1", msg_seq),
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS pr_approval_runs(run TEXT PRIMARY KEY, action BIGINT NOT NULL)"
        )
        db.execute("INSERT INTO pr_approval_runs VALUES (%s,%s)", (r1["id"], msg_seq))

    # Task 2: Historical completed pr_approval_run followed by a normal waiting question -> must stay untouched!
    t2 = store.enqueue(owner, "Old PR #2 approval", "t2-old", agent="general")
    r2_old = store.claim()
    assert r2_old is not None
    store.finish(r2_old, "completed", "Done old approval")
    store.enqueue(owner, "New normal turn", "t2-new", thread=t2["thread_id"])
    r2_new = store.claim()
    assert r2_new is not None
    store.finish(r2_new, "waiting", "Normal question?", interrupt_id="int-2")
    with store.connection(True) as db:
        msg_seq2 = _val(db.execute(
            "SELECT seq FROM messages WHERE task=%s ORDER BY seq LIMIT 1", (t2["id"],)
        ).fetchone())
        db.execute(
            """INSERT INTO thread_checkpoints(task,agent_id,checkpoint_ref,interrupt_id,input_seq)
               VALUES (%s,'general',%s::jsonb,%s,%s)
               ON CONFLICT (task, agent_id) DO UPDATE
               SET checkpoint_ref=EXCLUDED.checkpoint_ref,
                   interrupt_id=EXCLUDED.interrupt_id,
                   input_seq=EXCLUDED.input_seq""",
            (t2["id"], json.dumps({"cp": 2}), "int-2", msg_seq2),
        )
        db.execute("INSERT INTO pr_approval_runs VALUES (%s,%s)", (r2_old["id"], msg_seq2))

    # Task 3: Historical failed pr_approval_run -> stays failed, cannot rerun
    t3 = store.enqueue(owner, "Failed old PR #3", "t3-old", agent="general")
    r3 = store.claim()
    assert r3 is not None
    store.finish(r3, "failed", "model_http_503")
    with store.connection(True) as db:
        db.execute("INSERT INTO pr_approval_runs VALUES (%s,%s)", (r3["id"], 999))

    # Re-run Store.initialize() to execute _migrate
    store.initialize()

    # Verify Task 1 migrated cleanly: failed as retired_pr_approval, checkpoint cleared, rerun blocked, normal reply works
    d1 = store.thread(owner, t1["thread_id"])
    assert d1["status"] == "failed"
    assert d1["question_id"] is None
    assert d1["can_rerun"] is False
    assert d1["rerun_blocked_reason"] == "retired_pr_approval"
    assert t1_qid is not None
    with store.connection() as db:
        assert db.execute("SELECT 1 FROM thread_checkpoints WHERE task=%s", (t1["id"],)).fetchone() is None
    with pytest.raises(Problem) as err1:
        store.rerun(owner, t1["id"], "t1-rerun")
    assert err1.value.status == 409 and err1.value.code == "retired_pr_approval"
    # Subsequent normal web message succeeds without checkpoint_answer_missing
    resumed = store.enqueue(owner, "Follow up normally", "t1-followup", thread=t1["thread_id"])
    assert resumed["status"] == "queued"

    # Verify Task 2 was NOT touched by migration
    d2 = store.thread(owner, t2["thread_id"])
    assert d2["status"] == "waiting"
    assert d2["question_id"] is not None
    with store.connection() as db:
        assert db.execute("SELECT 1 FROM thread_checkpoints WHERE task=%s", (t2["id"],)).fetchone() is not None

    # Verify Task 3 cannot rerun
    d3 = store.thread(owner, t3["thread_id"])
    assert d3["can_rerun"] is False
    assert d3["rerun_blocked_reason"] == "retired_pr_approval"
    with pytest.raises(Problem) as err3:
        store.rerun(owner, t3["id"], "t3-rerun")
    assert err3.value.status == 409 and err3.value.code == "retired_pr_approval"


def test_channel_api_admin_crud_uniqueness_lease_fencing_and_member_filtering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock_file = tmp_path / "clock.txt"
    clock_file.write_text("1700000000.0", encoding="utf-8")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:9999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
  demo/payments:
    developers: [gb1]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    store.add_member("outsider_dev", "out-pass")

    app = create_app(store)
    headers = {"x-workspace-request": "1"}
    with (
        TestClient(app, headers=headers) as admin_cli,
        TestClient(app, headers=headers) as gb1_cli,
        TestClient(app, headers=headers) as gb2_cli,
        TestClient(app, headers=headers) as out_cli,
    ):
        _login(admin_cli, "owner", "owner-pass")
        _login(gb1_cli, "gb1", "gb1-pass")
        _login(gb2_cli, "gb2", "gb2-pass")
        _login(out_cli, "outsider_dev", "out-pass")

        # Ordinary member cannot create/edit/delete Channels
        denied = gb1_cli.post(
            "/api/channels",
            json={
                "name": "Nope",
                "agent_id": "general",
                "trigger_handle": "@agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "ghp_secret_nope",
                "interval_seconds": 30,
            },
        )
        assert denied.status_code == 403 and denied.json() == {"error": "access_denied"}

        # Admin creates GitHub Channel
        created = admin_cli.post(
            "/api/channels",
            json={
                "name": "Engineering GitHub",
                "agent_id": "general",
                "trigger_handle": "@agent",
                "events": ["pr_mention", "issue_mention"],
                "repositories": ["Demo/Billing", "demo/payments"],
                "token": "ghp_super_secret_pat_1",
                "interval_seconds": 30,
            },
        )
        assert created.status_code == 201, created.text
        ch = created.json()
        assert ch["trigger_handle"] == "agent"
        assert ch["repositories"] == ["demo/billing", "demo/payments"]
        assert "ghp_super_secret_pat_1" not in created.text
        assert "secret" not in ch

        # Duplicate repository on a second Channel is rejected with 409 channel_repo_in_use
        overlap = admin_cli.post(
            "/api/channels",
            json={
                "name": "Second Channel",
                "agent_id": "general",
                "trigger_handle": "bot",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "ghp_other",
                "interval_seconds": 60,
            },
        )
        assert overlap.status_code == 409 and overlap.json() == {"error": "channel_repo_in_use"}

        # Admin GET sees all repos + map diagnostics; never PAT
        admin_list = admin_cli.get("/api/channels")
        assert admin_list.status_code == 200
        assert "ghp_super_secret_pat_1" not in admin_list.text
        body = admin_list.json()
        assert body["map_status"] == "ok"
        assert body["channels"][0]["repositories"] == ["demo/billing", "demo/payments"]

        # Members see only YAML-authorized repositories and no admin diagnostics
        gb1_body = gb1_cli.get("/api/channels").json()
        assert "map_status" not in gb1_body and "map_path" not in gb1_body
        assert gb1_body["channels"][0]["repositories"] == ["demo/billing", "demo/payments"]
        gb2_body = gb2_cli.get("/api/channels").json()
        assert gb2_body["channels"][0]["repositories"] == ["demo/billing"]
        assert out_cli.get("/api/channels").json() == {"channels": []}

        # Simulate active poller lease + advanced cursor on demo/billing, then PUT with new repo & rotated PAT
        with store.connection(True) as db:
            orig_row = db.execute(
                "SELECT secret, secret_revision FROM event_channels WHERE id=%s", (ch["id"],)
            ).fetchone()
            db.execute(
                "UPDATE event_channels SET lease='active-lease', lease_until=9999999999.0, error='channel_auth_failed' WHERE id=%s",
                (ch["id"],),
            )
            db.execute(
                "UPDATE channel_cursors SET cursor_ts=1700000123.0 WHERE channel=%s AND repo='demo/billing'",
                (ch["id"],),
            )

        clock_file.write_text("1700000500.0", encoding="utf-8")
        # PUT without token preserves secret_revision, clears lease & error, keeps demo/billing cursor, seeds demo/core
        upd1 = admin_cli.put(
            f"/api/channels/{ch['id']}",
            json={
                "name": "Engineering GitHub",
                "agent_id": "general",
                "trigger_handle": "reviewer",
                "events": ["pr_mention"],
                "repositories": ["demo/billing", "demo/core"],
                "interval_seconds": 45,
                "enabled": True,
            },
        )
        assert upd1.status_code == 200, upd1.text
        assert upd1.json()["error"] is None
        with store.connection() as db:
            after1 = db.execute(
                "SELECT lease, lease_until, secret_revision, error FROM event_channels WHERE id=%s",
                (ch["id"],),
            ).fetchone()
            assert after1["lease"] is None and after1["lease_until"] is None
            assert after1["secret_revision"] == orig_row["secret_revision"]
            assert after1["error"] is None
            cursors = {
                (r["repo"], r["feed"]): (r["baseline_ts"], r["cursor_ts"])
                for r in db.execute(
                    "SELECT repo, feed, baseline_ts, cursor_ts FROM channel_cursors WHERE channel=%s",
                    (ch["id"],),
                )
            }
            assert cursors[("demo/billing", "items")] == (1700000000.0, 1700000123.0)
            assert cursors[("demo/core", "items")] == (1700000500.0, 1700000500.0)
            assert ("demo/payments", "items") not in cursors

        # PUT with new token rotates secret_revision
        upd2 = admin_cli.put(
            f"/api/channels/{ch['id']}",
            json={
                "name": "Engineering GitHub",
                "agent_id": "general",
                "trigger_handle": "reviewer",
                "events": ["pr_mention"],
                "repositories": ["demo/billing", "demo/core"],
                "token": "ghp_rotated_pat_2",
                "interval_seconds": 45,
                "enabled": True,
            },
        )
        assert upd2.status_code == 200
        assert "ghp_rotated_pat_2" not in upd2.text
        with store.connection() as db:
            after2 = db.execute(
                "SELECT secret_revision FROM event_channels WHERE id=%s", (ch["id"],)
            ).fetchone()
            assert after2["secret_revision"] != orig_row["secret_revision"]

        # Ordinary member cannot PUT or DELETE
        assert (
            gb1_cli.put(
                f"/api/channels/{ch['id']}",
                json={
                    "name": "Hacked",
                    "agent_id": "general",
                    "trigger_handle": "agent",
                    "events": ["pr_mention"],
                    "repositories": ["demo/billing"],
                    "interval_seconds": 60,
                    "enabled": True,
                },
            ).status_code
            == 403
        )
        assert gb1_cli.delete(f"/api/channels/{ch['id']}").status_code == 403

        # Historical channel_threads survive Channel DELETE
        hist = _create_channel_task(store, owner_id="owner", repo="demo/billing", item_number=42)
        deleted = admin_cli.delete(f"/api/channels/{ch['id']}")
        assert deleted.status_code == 200 and deleted.json() == {"ok": True}
        assert admin_cli.get("/api/channels").json()["channels"] == []
        assert admin_cli.get(f"/api/threads/{hist['thread_id']}").status_code == 200
        with store.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_cursors").fetchone()) == 0


@pytest.mark.asyncio
async def test_channel_poller_threads_baselines_lazy_init_comments_and_model_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller
    from agentos.model_connections import binding

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700000000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    store.add_member("outsider_dev", "out-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)
    _, outsider = store.login("outsider_dev", "out-pass", None)

    # Configure a workspace model connection and specialist delegate to verify enqueue_channel_run binding
    app = create_app(store)
    headers = {"x-workspace-request": "1"}
    with TestClient(app, headers=headers) as api:
        _login(api, "owner", "owner-pass")
        conn_res = api.post(
            "/api/model-connections",
            json={
                "name": "Channel LLM",
                "base_url": "https://llm.example/v1",
                "model": "channel-gpt-5",
                "api_key": "sk-test-channel",
            },
        )
        assert conn_res.status_code == 200, conn_res.text
        conn_id = conn_res.json()["id"]
        spec = store.save_agent(
            owner,
            {
                "name": "Diff Specialist",
                "instructions": "Inspect diffs.",
                "tools": [],
                "model": "",
                "model_connection": conn_id,
            },
        )
        reviewer_a = store.save_agent(
            owner,
            {
                "name": "Reviewer A",
                "instructions": "Review PRs.",
                "tools": [],
                "model": "",
                "model_connection": conn_id,
            },
        )
        historical_definition(store, reviewer_a, [spec])
        reviewer_b = store.save_agent(
            owner,
            {
                "name": "Reviewer B",
                "instructions": "Review PRs v2.",
                "tools": [],
                "model": "",
                "model_connection": conn_id,
            },
        )
        ch_res = api.post(
            "/api/channels",
            json={
                "name": "Billing GitHub",
                "agent_id": reviewer_a["id"],
                "trigger_handle": "@agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        )
        assert ch_res.status_code == 201, ch_res.text
        channel_id = ch_res.json()["id"]

    methods_seen: list[str] = []
    inner_transport = httpx.ASGITransport(app=mcp_fixture.app)

    async def recording_client() -> httpx.AsyncClient:
        class _RecordingTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                if request.url.path.startswith("/repos/"):
                    methods_seen.append(request.method)
                return await inner_transport.handle_async_request(request)

        return httpx.AsyncClient(base_url="http://127.0.0.1:5999", transport=_RecordingTransport())

    async with await recording_client() as gh:
        await gh.post("/reset")
        # 1. Pre-onboarding PR #10 updated after onboarding -> must be skipped!
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 10,
                "kind": "pr",
                "title": "Pre-onboarding PR",
                "body": "@agent old pre-onboarding body",
                "author": "gh-gb1",
                "created_at": base_ts - 500,
                "updated_at": base_ts + 10,
            },
        )
        # Pre-onboarding comment with @agent edited for typo after onboarding -> uniformly ignored!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 10,
                "id": 50,
                "kind": "pr",
                "body": "@agent typo fix on old comment",
                "author": "gh-gb2",
                "created_at": base_ts - 200,
                "updated_at": base_ts + 12,
            },
        )
        # 2. Post-onboarding PR #17 by mapped gh-gb1 without @agent -> canonical thread, 0 runs
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 17,
                "kind": "pr",
                "title": "Checkout rounding",
                "body": "Fixes rounding bug.",
                "author": "gh-gb1",
                "created_at": base_ts + 5,
                "updated_at": base_ts + 5,
            },
        )
        # 3. Post-onboarding Issue #19 by unmapped external user WITH @agent -> owner fallback, 0 runs
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 19,
                "kind": "issue",
                "title": "External bug report",
                "body": "@agent please triage",
                "author": "stranger-gh",
                "created_at": base_ts + 6,
                "updated_at": base_ts + 6,
            },
        )
        # 4. Post-onboarding PR #20 by mapped gh-gb1 WITH @agent in body -> canonical thread + 1 bound run
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 20,
                "kind": "pr",
                "title": "Add tax rule",
                "body": "<!-- @agent hidden -->\n@agent check edge cases",
                "author": "gh-gb1",
                "created_at": base_ts + 7,
                "updated_at": base_ts + 7,
            },
        )
        # 5. Post-onboarding comment #101 on PR #17 WITHOUT @agent initially
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 101,
                "kind": "pr",
                "body": "Looks promising so far.",
                "author": "gh-gb2",
                "created_at": base_ts + 8,
                "updated_at": base_ts + 8,
            },
        )
        # 6. Post-onboarding Issue comment with @agent while issue_mention is disabled -> 0 runs
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 19,
                "id": 102,
                "kind": "issue",
                "body": "@agent analyze issue",
                "author": "gh-gb2",
                "created_at": base_ts + 9,
                "updated_at": base_ts + 9,
            },
        )

        clock_file.write_text(str(base_ts + 15), encoding="utf-8")
        poller = ChannelPoller(store, gh)
        assert await poller.once()
        # Channel poller ONLY ever issues HTTP GET to GitHub REST endpoints
        assert methods_seen and set(methods_seen) == {"GET"}

        gb1_tasks = {t["channel_item_number"]: t for t in store.tasks(gb1)}
        assert set(gb1_tasks) == {17, 19, 20}
        assert 10 not in gb1_tasks
        assert gb1_tasks[17]["owner"] == gb1["id"]
        assert gb1_tasks[17]["status"] == "completed"
        assert gb1_tasks[19]["owner"] == owner["id"]
        assert gb1_tasks[19]["status"] == "completed"
        assert gb1_tasks[20]["status"] == "queued"
        assert store.tasks(outsider) == []
        assert {t["channel_item_number"] for t in store.tasks(gb2)} == {17, 19, 20}

        # Verify PR #20 run retains its model without inheriting historical specialists.
        run20 = store.claim()
        assert run20 is not None and run20["task"] == gb1_tasks[20]["id"]
        assert run20["mode"] == "channel" and run20["author"] == gb1["id"]
        assert run20["model"] == "channel-gpt-5"
        with store.connection() as db:
            sub_b = binding(db, run20["id"], f"sub:{spec['id']}")
            assert not sub_b
            assert not db.execute(
                "SELECT 1 FROM task_delegate_versions WHERE task = %s",
                (run20["task"],),
            ).fetchone()
        store.finish(run20, "completed", "Checked PR #20.")
        assert store.claim() is None

        # Edit post-onboarding comment #101 to ADD @agent -> fires ONCE!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 101,
                "kind": "pr",
                "body": "Edited: @agent please review billing.py",
                "author": "gh-gb2",
                "created_at": base_ts + 8,
                "updated_at": base_ts + 60,
            },
        )
        # Inline diff pull comment on PR #17 with @agent
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 201,
                "feed": "pull_comments",
                "kind": "pr",
                "path": "billing.py",
                "line": 88,
                "body": "@agent check rounding line 88",
                "author": "gh-gb1",
                "created_at": base_ts + 61,
                "updated_at": base_ts + 61,
            },
        )
        # Post-onboarding @agent comment on pre-onboarding PR #10 -> lazily creates PR #10 thread without firing on PR #10's old body!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 10,
                "id": 301,
                "kind": "pr",
                "body": "@agent review legacy PR 10",
                "author": "gh-gb2",
                "created_at": base_ts + 62,
                "updated_at": base_ts + 62,
            },
        )
        # Unmapped author @agent comment -> ignored
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 302,
                "kind": "pr",
                "body": "@agent from stranger",
                "author": "random-external",
                "created_at": base_ts + 63,
                "updated_at": base_ts + 63,
            },
        )

        clock_file.write_text(str(base_ts + 70), encoding="utf-8")
        assert await poller.once()

        # PR #10 lazily initialized with 1 run from gb2 (NOT from PR #10's old body!)
        all_tasks = {t["channel_item_number"]: t for t in store.tasks(gb1)}
        assert 10 in all_tasks
        # PR #17 got comment #101 immediately queued and comment #201 deferred sequentially!
        claimed_runs = []
        while (nxt := store.claim()) is not None:
            claimed_runs.append((nxt["task"], nxt["author"], nxt["input"]))
            store.finish(nxt, "completed", "Reviewed.")
        pr10_runs = [r for r in claimed_runs if r[0] == all_tasks[10]["id"]]
        pr17_runs = [r for r in claimed_runs if r[0] == all_tasks[17]["id"]]
        assert len(pr10_runs) == 1 and pr10_runs[0][1] == gb2["id"]
        assert "review legacy PR 10" in pr10_runs[0][2]
        assert len(pr17_runs) == 2
        assert pr17_runs[0][1] == gb2["id"] and "please review billing.py" in pr17_runs[0][2]
        assert pr17_runs[1][1] == gb1["id"] and "billing.py:88" in pr17_runs[1][2]

        # Re-editing comment #101 does NOT re-trigger
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 101,
                "kind": "pr",
                "body": "Edited again: @agent please review billing.py!!",
                "author": "gh-gb2",
                "created_at": base_ts + 8,
                "updated_at": base_ts + 110,
            },
        )
        # Rebind default agent_id on Channel -> new PR #21 uses Reviewer B while PR #17 stays on Reviewer A
        with TestClient(app, headers=headers) as api:
            _login(api, "owner", "owner-pass")
            upd = api.put(
                f"/api/channels/{channel_id}",
                json={
                    "name": "Billing GitHub",
                    "agent_id": reviewer_b["id"],
                    "trigger_handle": "agent",
                    "events": ["pr_mention", "issue_mention"],
                    "repositories": ["demo/billing"],
                    "interval_seconds": 30,
                    "enabled": True,
                },
            )
            assert upd.status_code == 200
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 21,
                "kind": "pr",
                "title": "New PR after agent change",
                "body": "Plain PR",
                "author": "gh-gb1",
                "created_at": base_ts + 115,
                "updated_at": base_ts + 115,
            },
        )
        clock_file.write_text(str(base_ts + 120), encoding="utf-8")
        assert await poller.once()
        assert store.claim() is None  # comment #101 did not re-fire
        refreshed = {t["channel_item_number"]: t for t in store.tasks(gb1)}
        assert refreshed[21]["agent_id"] == reviewer_b["id"]
        assert refreshed[17]["agent_id"] == reviewer_a["id"]


@pytest.mark.asyncio
async def test_channel_sequential_deferral_across_ask_user_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700001000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Deferral Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 30,
                "kind": "pr",
                "title": "Busy PR",
                "body": "@agent initial check",
                "author": "gh-gb1",
                "created_at": base_ts + 1,
                "updated_at": base_ts + 1,
            },
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        run1 = store.claim()
        assert run1 is not None
        task_id = run1["task"]
        thread_id = run1["thread_id"]

        # While run1 is running, two mapped @agent comments arrive!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 30,
                "id": 501,
                "kind": "pr",
                "body": "@agent first deferred task",
                "author": "gh-gb1",
                "created_at": base_ts + 10,
                "updated_at": base_ts + 10,
            },
        )
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 30,
                "id": 502,
                "kind": "pr",
                "body": "@agent second deferred task",
                "author": "gh-gb2",
                "created_at": base_ts + 11,
                "updated_at": base_ts + 11,
            },
        )
        clock_file.write_text(str(base_ts + 20), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

        # Verify ZERO extra queued runs exist; both triggers are deferred in channel_events!
        with store.connection() as db:
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM runs WHERE task=%s AND state='queued'", (task_id,)
                ).fetchone())
                == 0
            )
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM channel_events WHERE deferred_task=%s AND deferred_prompt IS NOT NULL",
                    (task_id,),
                ).fetchone())
                == 2
            )

        # Active run pauses on ask_user -> gb1 answers -> deferred mentions are NOT absorbed into 'included'!
        store.finish(run1, "waiting", "Which environment?", interrupt_id="ask-1")
        qid = store.thread(gb1, thread_id)["question_id"]
        assert qid is not None
        store.enqueue(gb1, "staging", "ans-staging", thread=thread_id, question=qid)
        with store.connection() as db:
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM runs WHERE task=%s AND state='included'", (task_id,)
                ).fetchone())
                == 0
            )
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM channel_events WHERE deferred_task=%s AND deferred_prompt IS NOT NULL",
                    (task_id,),
                ).fetchone())
                == 2
            )

        # Simulate Worker restart (brand new Store instance pointing to same SQLite DB)
        restarted_store = Store(store.cfg)
        ans_run = restarted_store.claim()
        assert ans_run is not None and ans_run["input"] == "staging"
        restarted_store.finish(ans_run, "completed", "Done with initial check.")

        # Exactly ONE oldest deferred mention (501 by gb1) promoted while 502 stays deferred
        with restarted_store.connection() as db:
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM channel_events WHERE deferred_task=%s AND deferred_prompt IS NOT NULL",
                    (task_id,),
                ).fetchone())
                == 1
            )
        def1 = restarted_store.claim()
        assert def1 is not None and def1["author"] == gb1["id"]
        assert "first deferred task" in def1["input"]
        restarted_store.finish(def1, "completed", "Done first.")

        # Now second deferred mention (502 by gb2) is promoted and executed once
        def2 = restarted_store.claim()
        assert def2 is not None and def2["author"] == gb2["id"]
        assert "second deferred task" in def2["input"]
        restarted_store.finish(def2, "completed", "Done second.")
        assert restarted_store.claim() is None


@pytest.mark.asyncio
async def test_channel_personal_mcp_deadlock_prevention_and_revoked_wait_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos import mcp_oauth
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700002000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
  outsider_mapped: gh-out
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    store.add_member("outsider_mapped", "out-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        srv_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Personal GitHub",
                "url": "http://127.0.0.1:5999/bearer",
                "auth": "bearer",
                "github": True,
            },
        ).raise_for_status().json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [
            {
                "name": "read_diff",
                "description": "Read PR diff",
                "annotations": {"readOnlyHint": True},
                "inputSchema": {
                    "type": "object",
                    "properties": {"repo": {"type": "string"}, "number": {"type": "integer"}},
                    "required": ["repo", "number"],
                },
            }
        ],
    )
    tool_id = mcp.catalog(store, "workspace")[0]["id"]
    agent = store.save_agent(
        owner,
        {
            "name": "Personal MCP Reviewer",
            "instructions": "Call read_diff.",
            "tools": [tool_id],
            "model": "",
        },
    )
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_id = api.post(
            "/api/channels",
            json={
                "name": "MCP Deadlock Channel",
                "agent_id": agent["id"],
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status().json()["id"]

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        # Case A: Out-of-repo mapped user mentions @agent -> fails cleanly with NO mcp_waits!
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 40,
                "kind": "pr",
                "title": "Personal MCP PR",
                "body": "Initial PR",
                "author": "gh-gb1",
                "created_at": base_ts + 1,
                "updated_at": base_ts + 1,
            },
        )
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 40,
                "id": 601,
                "kind": "pr",
                "body": "@agent outsider trigger",
                "author": "gh-out",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        turns_a = iter([instruction(tool_id, {"repo": "demo/billing", "number": 40}, "c-out")])
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: reply(next(turns_a)))
        ) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()
        t40 = store.tasks(gb1)[0]
        assert t40["status"] == "failed"
        with store.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM mcp_waits WHERE task=%s", (t40["id"],)).fetchone()) == 0

        # Case B: Authorized member gb2 triggers personal MCP -> enters waiting + mcp_waits + mcp_consents
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 40,
                "id": 602,
                "kind": "pr",
                "body": "@agent gb2 trigger",
                "author": "gh-gb2",
                "created_at": base_ts + 10,
                "updated_at": base_ts + 10,
            },
        )
        clock_file.write_text(str(base_ts + 15), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        turns_b = iter([instruction(tool_id, {"repo": "demo/billing", "number": 40}, "c-gb2")])
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: reply(next(turns_b)))
        ) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()
        d40 = store.thread(gb2, t40["thread_id"])
        assert d40["status"] == "waiting" and d40["question_id"] is not None
        wait_qid = d40["question_id"]
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO mcp_consents(state,server,member,verifier,token_url,resource,thread,question,expires)
                   VALUES ('st-gb2',%s,%s,%s,'http://127.0.0.1:5999/token','http://127.0.0.1:5999/oauth',%s,%s,%s)""",
                (srv_id, gb2["id"], b"pkce-secret", t40["thread_id"], wait_qid, time.time() + 600),
            )

        # While waiting, valid member gb1 comments @agent -> deferred!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 40,
                "id": 603,
                "kind": "pr",
                "body": "@agent gb1 follow-up after revoke",
                "author": "gh-gb1",
                "created_at": base_ts + 25,
                "updated_at": base_ts + 25,
            },
        )
        clock_file.write_text(str(base_ts + 30), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

        # Pause the Channel so poller won't even poll, revoke gb2 from YAML, and simulate Worker restart!
        with store.connection(True) as db:
            db.execute("UPDATE event_channels SET enabled=FALSE WHERE id=%s", (ch_id,))
        map_file.write_text(
            """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: []
""",
            encoding="utf-8",
        )
        restarted = Store(store.cfg)
        # Store.claim() reconciles revoked wait, clears checkpoint/consents, and promotes gb1's deferred trigger!
        promoted = restarted.claim()
        assert promoted is not None and promoted["author"] == gb1["id"]
        assert "gb1 follow-up after revoke" in promoted["input"]
        with restarted.connection() as db:
            w_row = db.execute("SELECT invalidated FROM mcp_waits WHERE question=%s", (wait_qid,)).fetchone()
            assert w_row is not None and w_row["invalidated"] == 1
            c_row = db.execute("SELECT verifier, token_url, resource FROM mcp_consents WHERE state='st-gb2'").fetchone()
            assert bytes(c_row["verifier"]) == b"" and c_row["token_url"] == ""
            assert db.execute("SELECT 1 FROM thread_checkpoints WHERE task=%s", (t40["id"],)).fetchone() is None
            # Zero forged "Connection declined"/"Connection authorized" user messages!
            user_msgs = [
                r["text"]
                for r in db.execute(
                    "SELECT text FROM messages WHERE task=%s AND role='user'", (t40["id"],)
                )
            ]
            assert not any("Connection " in m for m in user_msgs)
        # Late OAuth callback from revoked gb2 fails with 409!
        with pytest.raises(Problem) as cb_err:
            await mcp_oauth.complete(restarted, gb2, "st-gb2", "any-code")
        assert cb_err.value.status == 409


@pytest.mark.asyncio
async def test_channel_poller_lease_fencing_rate_limit_and_auth_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700003000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_id = api.post(
            "/api/channels",
            json={
                "name": "Fenced Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    # 1. Pause Channel while poll HTTP request is in flight -> zero threads/cursors committed!
    in_flight = asyncio.Event()
    release_http = asyncio.Event()
    inner = httpx.ASGITransport(app=mcp_fixture.app)

    class _SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/repos/demo/billing/issues" and not in_flight.is_set():
                in_flight.set()
                await release_http.wait()
            return await inner.handle_async_request(request)

    async with httpx.AsyncClient(base_url="http://127.0.0.1:5999", transport=_SlowTransport()) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 77,
                "kind": "pr",
                "title": "Should be fenced out",
                "body": "@agent do not run",
                "author": "gh-gb1",
                "created_at": base_ts + 5,
                "updated_at": base_ts + 5,
            },
        )
        clock_file.write_text(str(base_ts + 10), encoding="utf-8")
        poll_task = asyncio.create_task(ChannelPoller(store, gh).once())
        await in_flight.wait()
        # Admin pauses Channel mid-poll -> clears lease
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            api.put(
                f"/api/channels/{ch_id}",
                json={
                    "name": "Fenced Channel",
                    "agent_id": "general",
                    "trigger_handle": "agent",
                    "events": ["pr_mention"],
                    "repositories": ["demo/billing"],
                    "interval_seconds": 30,
                    "enabled": False,
                },
            ).raise_for_status()
        release_http.set()
        await poll_task
        with store.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 0
            cur = db.execute(
                "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='items'", (ch_id,)
            ).fetchone()
            assert cur["cursor_ts"] == base_ts

        # 2. Resume Channel, trigger 429 Retry-After -> backs off without error or cursor loss
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            api.put(
                f"/api/channels/{ch_id}",
                json={
                    "name": "Fenced Channel",
                    "agent_id": "general",
                    "trigger_handle": "agent",
                    "events": ["pr_mention"],
                    "repositories": ["demo/billing"],
                    "interval_seconds": 30,
                    "enabled": True,
                },
            ).raise_for_status()
        await gh.post("/fixture/channel/state", json={"force_status": 429, "retry_after": 120})
        assert await ChannelPoller(store, gh).once()
        with store.connection() as db:
            row = db.execute(
                "SELECT error, next_due FROM event_channels WHERE id=%s", (ch_id,)
            ).fetchone()
            assert row["error"] is None and row["next_due"] >= base_ts + 130

        # 3. 401 records channel_auth_failed; updating PAT clears error and resumes polling!
        clock_file.write_text(str(base_ts + 200), encoding="utf-8")
        await gh.post("/fixture/channel/state", json={"force_status": 401})
        assert await ChannelPoller(store, gh).once()
        with store.connection() as db:
            assert (
                db.execute("SELECT error FROM event_channels WHERE id=%s", (ch_id,)).fetchone()["error"]
                == "channel_auth_failed"
            )
        await gh.post(
            "/fixture/channel/state",
            json={"force_status": None, "auth_tokens": ["pat-rotated-ok"]},
        )
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            api.put(
                f"/api/channels/{ch_id}",
                json={
                    "name": "Fenced Channel",
                    "agent_id": "general",
                    "trigger_handle": "agent",
                    "events": ["pr_mention"],
                    "repositories": ["demo/billing"],
                    "token": "pat-rotated-ok",
                    "interval_seconds": 30,
                    "enabled": True,
                },
            ).raise_for_status()
        assert await ChannelPoller(store, gh).once()
        with store.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 1
            assert db.execute("SELECT error FROM event_channels WHERE id=%s", (ch_id,)).fetchone()["error"] is None


@pytest.mark.asyncio
async def test_declined_mcp_then_model_failure_never_replays_prior_member_tool_for_next_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700004000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        srv_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Personal GitHub",
                "url": "http://127.0.0.1:5999/bearer",
                "auth": "bearer",
                "github": True,
            },
        ).raise_for_status().json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [
            {
                "name": "read_diff",
                "description": "Read PR diff",
                "annotations": {"readOnlyHint": True},
                "inputSchema": {
                    "type": "object",
                    "properties": {"repo": {"type": "string"}, "number": {"type": "integer"}},
                    "required": ["repo", "number"],
                },
            }
        ],
    )
    tool_id = mcp.catalog(store, "workspace")[0]["id"]
    # Give gb1 a valid personal credential so a replay under gb1 WOULD actually succeed if not prevented!
    mcp.set_credential(store, srv_id, gb1["id"], {"access_token": "alice-read"})
    agent = store.save_agent(
        owner,
        {"name": "Personal Reviewer", "instructions": "Inspect PR.", "tools": [tool_id], "model": ""},
    )
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Decline Replay Channel",
                "agent_id": agent["id"],
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 41,
                "kind": "pr",
                "title": "PR 41",
                "body": "Initial",
                "author": "gh-gb1",
                "created_at": base_ts + 1,
                "updated_at": base_ts + 1,
            },
        )
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 41,
                "id": 701,
                "kind": "pr",
                "body": "@agent gb2 inspect diff",
                "author": "gh-gb2",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

        # gb2 enters waiting on personal read_diff (call_id="c-gb2")
        turns_1 = iter([instruction(tool_id, {"repo": "demo/billing", "number": 41}, "c-gb2")])
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: reply(next(turns_1)))
        ) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()

        t41 = store.tasks(gb1)[0]
        d41 = store.thread(gb2, t41["thread_id"])
        assert d41["status"] == "waiting" and d41["question_id"] is not None

        # Queue gb1's independent mention while gb2 is waiting
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 41,
                "id": 702,
                "kind": "pr",
                "body": "@agent gb1 plain summary please",
                "author": "gh-gb1",
                "created_at": base_ts + 12,
                "updated_at": base_ts + 12,
            },
        )
        clock_file.write_text(str(base_ts + 16), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

        # gb2 declines via /view, then model returns HTTP 400 on the decline turn
        with TestClient(app, headers={"x-workspace-request": "1"}) as gb2_api:
            _login(gb2_api, "gb2", "gb2-pass")
            dec = gb2_api.post(
                f"/api/mcp/servers/{srv_id}/view",
                json={"thread": t41["thread_id"], "question": d41["question_id"]},
            )
            assert dec.status_code == 200, dec.text

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(400, json={"error": "bad"}))
        ) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()

        # Now gb1's promoted run executes: spy on mcp.invoke and model prompts!
        mcp_invocations: list[tuple[str, str]] = []
        real_invoke = mcp.invoke

        async def spy_invoke(st, run_row, entry, args, **kwargs):
            mcp_invocations.append((str(run_row["author"]), str(entry["name"])))
            return await real_invoke(st, run_row, entry, args, **kwargs)

        monkeypatch.setattr(mcp, "invoke", spy_invoke)
        seen_prompts: list[str] = []

        def gb1_model(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            seen_prompts.append(str(payload["messages"][-1]["content"]))
            return reply({"content": "Plain summary for gb1."})

        async with httpx.AsyncClient(transport=httpx.MockTransport(gb1_model)) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()

        assert mcp_invocations == []
        assert seen_prompts and "gb1 plain summary please" in seen_prompts[0]
        final = store.thread(gb1, t41["thread_id"])
        assert final["status"] == "completed"
        assert not any(c.get("call_id") == "c-gb2" for c in final["calls"])


def test_chmod_000_yaml_immediately_fails_closed_for_thread_read_and_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1]\n    testers: [gb2]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    with store.connection() as db:
        gb1_id = db.execute("SELECT id FROM users WHERE username='gb1'").fetchone()["id"]
    task = _create_channel_task(store, owner_id=gb1_id, repo="demo/billing", item_number=55)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as gb2_cli:
        _login(gb2_cli, "gb2", "gb2-pass")
        # Warm cache
        assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 200
        try:
            os.chmod(map_file, 0o000)
            if os.geteuid() != 0:
                assert load_channel_map().status == "invalid"
                assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 404
                assert (
                    gb2_cli.post(
                        f"/api/threads/{task['thread_id']}/messages",
                        json={"text": "should fail", "request_id": "chmod-000-reply"},
                    ).status_code
                    == 404
                )
        finally:
            os.chmod(map_file, 0o644)
        # Restored permissions restore access
        assert gb2_cli.get(f"/api/threads/{task['thread_id']}").status_code == 200


@pytest.mark.asyncio
async def test_malformed_yaml_date_non_ascii_pat_and_non_json_upstream_do_not_crash_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from test_deep_worker import reply

    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700005000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    # 1. Invalid unquoted YAML date 2026-02-30 raises ValueError inside PyYAML -> fail closed, no 500!
    map_file.write_text("date: 2026-02-30\nusers:\n  gb1: gh-gb1\n", encoding="utf-8")
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    _, owner = store.login("owner", "owner-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_list = api.get("/api/channels")
        assert ch_list.status_code == 200
        assert ch_list.json()["map_status"] == "invalid"

        # 2. Non-ASCII PAT rejected with 422 invalid_channel_secret on POST and PUT
        bad_post = api.post(
            "/api/channels",
            json={
                "name": "Bad PAT",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "ghp_bad—emdash",
                "interval_seconds": 30,
            },
        )
        assert bad_post.status_code == 422 and bad_post.json() == {"error": "invalid_channel_secret"}

        ok_ch = api.post(
            "/api/channels",
            json={
                "name": "Good Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-valid-ascii",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()
        bad_put = api.put(
            f"/api/channels/{ok_ch['id']}",
            json={
                "name": "Good Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "ghp_bad—emdash",
                "interval_seconds": 30,
                "enabled": True,
            },
        )
        assert bad_put.status_code == 422 and bad_put.json() == {"error": "invalid_channel_secret"}

    # 3. Upstream HTTP 200 with non-JSON body backs off cleanly without advancing cursor or crashing Worker
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="<html>bad gateway</html>")),
    ) as bad_gh:
        assert await ChannelPoller(store, bad_gh).once()
    with store.connection() as db:
        ch_row = db.execute("SELECT error, next_due FROM event_channels WHERE id=%s", (ok_ch["id"],)).fetchone()
        assert ch_row["error"] is None and ch_row["next_due"] >= base_ts + 30
        cur_row = db.execute(
            "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='items'", (ok_ch["id"],)
        ).fetchone()
        assert cur_row["cursor_ts"] == base_ts

    # Legacy DB non-ASCII secret also fails gracefully to channel_secret_invalid without crashing
    with store.connection(True) as db:
        db.execute(
            "UPDATE event_channels SET secret=%s, next_due=0 WHERE id=%s",
            (cipher().encrypt("ghp_bad—emdash".encode()), ok_ch["id"]),
        )
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[])),
    ) as ok_gh:
        assert await ChannelPoller(store, ok_gh).once()
    with store.connection() as db:
        assert (
            db.execute("SELECT error FROM event_channels WHERE id=%s", (ok_ch["id"],)).fetchone()["error"]
            == "channel_secret_invalid"
        )

    # An ordinary task still completes normally in the Worker
    normal = store.enqueue(owner, "Hello normal task", "normal-survives", agent="general")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply({"content": "Normal task succeeded."}))
    ) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()
    assert store.thread(owner, normal["thread_id"])["status"] == "completed"


@pytest.mark.asyncio
async def test_delete_mcp_server_before_revoking_waiting_member_still_reconciles_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700006000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  owner: alice\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1]\n    testers: [gb2]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        srv_id = api.post(
            "/api/mcp/servers",
            json={"name": "Personal GitHub", "url": "http://127.0.0.1:5999/bearer", "auth": "bearer", "github": True},
        ).raise_for_status().json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [{"name": "read_diff", "description": "Diff", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object"}}],
    )
    tool_id = mcp.catalog(store, "workspace")[0]["id"]
    agent = store.save_agent(owner, {"name": "MCP Agent", "instructions": "Read.", "tools": [tool_id], "model": ""})
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Delete Then Revoke",
                "agent_id": agent["id"],
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={"repo": "demo/billing", "number": 42, "kind": "pr", "title": "PR 42", "body": "", "author": "gh-gb1", "created_at": base_ts + 1, "updated_at": base_ts + 1},
        )
        await gh.post(
            "/fixture/channel/comment",
            json={"repo": "demo/billing", "number": 42, "id": 801, "kind": "pr", "body": "@agent gb2 wait", "author": "gh-gb2", "created_at": base_ts + 2, "updated_at": base_ts + 2},
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        turns = iter([instruction(tool_id, {}, "c-del")])
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(next(turns)))) as m_http:
            assert await Worker(store, ChatModel(m_http), None).once()

        # Queue gb1's follow-up mention
        await gh.post(
            "/fixture/channel/comment",
            json={"repo": "demo/billing", "number": 42, "id": 802, "kind": "pr", "body": "@agent gb1 next", "author": "gh-gb1", "created_at": base_ts + 12, "updated_at": base_ts + 12},
        )
        clock_file.write_text(str(base_ts + 16), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

        # Admin DELETES the MCP server FIRST (marks mcp_waits.invalidated = 1), THEN revokes gb2 in YAML!
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            assert api.delete(f"/api/mcp/servers/{srv_id}").status_code == 200
        map_file.write_text(
            "users:\n  owner: alice\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
            encoding="utf-8",
        )

        # Restarted Worker reconciles the already-invalidated wait and promotes gb1's mention once!
        restarted = Store(store.cfg)
        claimed = restarted.claim()
        assert claimed is not None and claimed["author"] == gb1["id"]
        assert "gb1 next" in claimed["input"]
        with restarted.connection() as db:
            assert db.execute("SELECT 1 FROM thread_checkpoints WHERE task=%s", (claimed["task"],)).fetchone() is None
            assert (
                _val(db.execute(
                    "SELECT COUNT(*) FROM channel_events WHERE deferred_task=%s AND deferred_prompt IS NOT NULL",
                    (claimed["task"],),
                ).fetchone())
                == 0
            )
        restarted.finish(claimed, "completed", "Handled gb1 next.")
        assert restarted.claim() is None


@pytest.mark.asyncio
async def test_pagination_drift_during_concurrent_edit_does_not_skip_item_101(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700007000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Pagination Drift Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status()

    inner = httpx.ASGITransport(app=mcp_fixture.app)
    issue_reqs = 0

    class _DriftTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal issue_reqs
            resp = await inner.handle_async_request(request)
            if request.url.path == "/repos/demo/billing/issues":
                issue_reqs += 1
                if issue_reqs == 1:
                    # Between page 1 and page 2, edit issue #1 to base_ts + 151 (shifting #101!)
                    for item in mcp_fixture.channel_items["demo/billing"]:
                        if item["number"] == 1:
                            item["updated_at"] = mcp_fixture._iso(base_ts + 151)
            return resp

    async with httpx.AsyncClient(base_url="http://127.0.0.1:5999", transport=_DriftTransport()) as gh:
        await gh.post("/reset")
        for num in range(1, 102):
            await gh.post(
                "/fixture/channel/item",
                json={
                    "repo": "demo/billing",
                    "number": num,
                    "kind": "issue",
                    "title": f"Issue #{num}",
                    "body": "@agent handle 101" if num == 101 else f"Plain body {num}",
                    "author": "gh-gb1",
                    "created_at": base_ts + num,
                    "updated_at": base_ts + num,
                },
            )
        clock_file.write_text(str(base_ts + 160), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    with store.connection() as db:
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 101
        dispatched = db.execute("SELECT input FROM runs WHERE mode='channel'").fetchall()
        assert len(dispatched) == 1
        assert "handle 101" in dispatched[0]["input"]


@pytest.mark.asyncio
async def test_reenabling_issue_mention_does_not_retroactively_dispatch_unchanged_comment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700008000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_id = api.post(
            "/api/channels",
            json={
                "name": "Toggle Events Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 22,
                "kind": "issue",
                "title": "Issue 22",
                "body": "Initial issue body",
                "author": "gh-gb1",
                "created_at": base_ts + 1,
                "updated_at": base_ts + 1,
            },
        )
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 22,
                "id": 501,
                "kind": "issue",
                "body": "@agent check issue",
                "author": "gh-gb1",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        clock_file.write_text(str(base_ts + 10), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        assert store.claim() is None

        # 1 hour later: admin re-enables issue_mention WITHOUT comment 501 being edited
        clock_file.write_text(str(base_ts + 3610), encoding="utf-8")
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            api.put(
                f"/api/channels/{ch_id}",
                json={
                    "name": "Toggle Events Channel",
                    "agent_id": "general",
                    "trigger_handle": "agent",
                    "events": ["pr_mention", "issue_mention"],
                    "repositories": ["demo/billing"],
                    "interval_seconds": 30,
                    "enabled": True,
                },
            ).raise_for_status()
        assert await ChannelPoller(store, gh).once()
        # Must NOT retroactively dispatch unchanged comment 501!
        assert store.claim() is None

        # Now user genuinely edits comment 501 -> fires ONCE!
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 22,
                "id": 501,
                "kind": "issue",
                "body": "@agent check issue (edited now)",
                "author": "gh-gb1",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 3650,
            },
        )
        clock_file.write_text(str(base_ts + 3660), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        run = store.claim()
        assert run is not None and "edited now" in run["input"]
        store.finish(run, "completed", "Done.")
        assert store.claim() is None


@pytest.mark.asyncio
async def test_declined_mcp_then_model_failure_web_reply_never_replays_prior_member_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700009000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  owner: alice\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1]\n    testers: [gb2]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        srv_id = api.post(
            "/api/mcp/servers",
            json={"name": "Personal GitHub", "url": "http://127.0.0.1:5999/bearer", "auth": "bearer", "github": True},
        ).raise_for_status().json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [{"name": "read_diff", "description": "Diff", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object"}}],
    )
    tool_id = mcp.catalog(store, "workspace")[0]["id"]
    mcp.set_credential(store, srv_id, gb1["id"], {"access_token": "alice-read"})
    agent = store.save_agent(owner, {"name": "Web Reply Reviewer", "instructions": "Inspect.", "tools": [tool_id], "model": ""})
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Web Decline Replay",
                "agent_id": agent["id"],
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={"repo": "demo/billing", "number": 45, "kind": "pr", "title": "PR 45", "body": "", "author": "gh-gb1", "created_at": base_ts + 1, "updated_at": base_ts + 1},
        )
        await gh.post(
            "/fixture/channel/comment",
            json={"repo": "demo/billing", "number": 45, "id": 901, "kind": "pr", "body": "@agent gb2 diff", "author": "gh-gb2", "created_at": base_ts + 2, "updated_at": base_ts + 2},
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    turns_1 = iter([instruction(tool_id, {}, "c-gb2")])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(next(turns_1)))) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()

    t45 = store.tasks(gb1)[0]
    d45 = store.thread(gb2, t45["thread_id"])
    assert d45["status"] == "waiting" and d45["question_id"] is not None

    # No other GitHub mentions queued! gb2 declines via /view, model fails with HTTP 400.
    with TestClient(app, headers={"x-workspace-request": "1"}) as gb2_api:
        _login(gb2_api, "gb2", "gb2-pass")
        gb2_api.post(
            f"/api/mcp/servers/{srv_id}/view",
            json={"thread": t45["thread_id"], "question": d45["question_id"]},
        ).raise_for_status()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(400, json={"error": "bad"}))
    ) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()

    # Now gb1 continues directly from the Web UI!
    with TestClient(app, headers={"x-workspace-request": "1"}) as gb1_api:
        _login(gb1_api, "gb1", "gb1-pass")
        msg_res = gb1_api.post(
            f"/api/threads/{t45['thread_id']}/messages",
            json={"text": "plain summary please", "request_id": "gb1-web-reply"},
        )
        assert msg_res.status_code == 200, msg_res.text

    mcp_invocations: list[str] = []
    real_invoke = mcp.invoke

    async def spy_invoke(st, run_row, entry, args, **kwargs):
        mcp_invocations.append(str(entry["name"]))
        return await real_invoke(st, run_row, entry, args, **kwargs)

    monkeypatch.setattr(mcp, "invoke", spy_invoke)
    seen_prompts: list[str] = []

    def gb1_model(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen_prompts.append(str(payload["messages"][-1]["content"]))
        return reply({"content": "Web reply handled cleanly."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gb1_model)) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()

    assert mcp_invocations == []
    assert seen_prompts and "plain summary please" in seen_prompts[0]
    final = store.thread(gb1, t45["thread_id"])
    assert final["status"] == "completed"
    assert not any(c.get("call_id") == "c-gb2" for c in final["calls"])


@pytest.mark.asyncio
async def test_yaml_duplicate_raw_keys_fail_closed_and_block_dispatch_and_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700010000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  gb1: gh-gb1
  owner: gh-gb1
  gb1: gh-gb2
repositories:
  demo/billing: {members: [gb2]}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    with store.connection() as db:
        gb1_id = db.execute("SELECT id FROM users WHERE username='gb1'").fetchone()["id"]
    existing_task = _create_channel_task(store, owner_id=gb1_id, repo="demo/billing", item_number=88)

    app = create_app(store)
    with (
        TestClient(app, headers={"x-workspace-request": "1"}) as admin_cli,
        TestClient(app, headers={"x-workspace-request": "1"}) as gb2_cli,
    ):
        _login(admin_cli, "owner", "owner-pass")
        _login(gb2_cli, "gb2", "gb2-pass")
        ch_list = admin_cli.get("/api/channels").json()
        assert ch_list["map_status"] == "invalid"
        assert ch_list["map_error"] == "duplicate_yaml_key"
        # Non-owner member access fails closed (404)
        assert gb2_cli.get(f"/api/threads/{existing_task['thread_id']}").status_code == 404
        assert gb2_cli.get("/api/channels").json() == {"channels": []}

        admin_cli.post(
            "/api/channels",
            json={
                "name": "Dup Key Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 89,
                "kind": "issue",
                "title": "Mention under broken YAML",
                "body": "@agent should never run as owner",
                "author": "gh-gb1",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
    assert store.claim() is None


@pytest.mark.asyncio
async def test_same_second_full_page_drift_and_strict_since_boundary_across_all_feeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700011000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    # --- Part A: 201 issues with #1..#100 sharing base_ts+1, #1 edited to base_ts+250 after page 1 (zero duplicate IDs on page 2!) ---
    store_a = _make_store(tmp_path / "a", monkeypatch)
    store_a.add_member("gb1", "gb1-pass")
    with TestClient(create_app(store_a), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Same Second Drift",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status()

    inner = httpx.ASGITransport(app=mcp_fixture.app)
    issue_hits = 0
    ic_hits = 0
    pc_hits = 0

    class _SameSecDriftTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal issue_hits, ic_hits, pc_hits
            resp = await inner.handle_async_request(request)
            if request.url.path == "/repos/demo/billing/issues":
                issue_hits += 1
                if issue_hits == 1:
                    for it in mcp_fixture.channel_items["demo/billing"]:
                        if it["number"] == 1:
                            it["updated_at"] = mcp_fixture._iso(base_ts + 250)
            elif request.url.path == "/repos/demo/billing/issues/comments":
                ic_hits += 1
                if ic_hits == 1:
                    for c in mcp_fixture.channel_issue_comments["demo/billing"]:
                        if c["id"] == 1:
                            c["updated_at"] = mcp_fixture._iso(base_ts + 250)
            elif request.url.path == "/repos/demo/billing/pulls/comments":
                pc_hits += 1
                if pc_hits == 1:
                    for c in mcp_fixture.channel_pull_comments["demo/billing"]:
                        if c["id"] == 1:
                            c["updated_at"] = mcp_fixture._iso(base_ts + 250)
            return resp

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=_SameSecDriftTransport()
    ) as gh:
        await gh.post("/reset")
        for num in range(1, 202):
            ts = base_ts + 1 if num <= 100 else base_ts + (num - 99)
            await gh.post(
                "/fixture/channel/item",
                json={
                    "repo": "demo/billing",
                    "number": num,
                    "kind": "pr" if num == 201 else "issue",
                    "title": f"Item #{num}",
                    "body": "@agent catch 101" if num == 101 else f"Plain {num}",
                    "author": "gh-gb1",
                    "created_at": ts,
                    "updated_at": ts,
                },
            )
        # Also test same-second full-page drift on issue_comments and pull_comments!
        for cid in range(1, 103):
            ts = base_ts + 1 if cid <= 100 else base_ts + (cid - 99)
            await gh.post(
                "/fixture/channel/comment",
                json={
                    "repo": "demo/billing",
                    "number": 200,
                    "id": cid,
                    "feed": "issue_comments",
                    "kind": "issue",
                    "body": "@agent catch ic 101" if cid == 101 else f"Plain ic {cid}",
                    "author": "gh-gb1",
                    "created_at": ts,
                    "updated_at": ts,
                },
            )
            await gh.post(
                "/fixture/channel/comment",
                json={
                    "repo": "demo/billing",
                    "number": 201,
                    "id": cid,
                    "feed": "pull_comments",
                    "kind": "pr",
                    "body": "@agent catch pc 101" if cid == 101 else f"Plain pc {cid}",
                    "author": "gh-gb1",
                    "created_at": ts,
                    "updated_at": ts,
                },
            )
        clock_file.write_text(str(base_ts + 300), encoding="utf-8")
        assert await ChannelPoller(store_a, gh).once()

    with store_a.connection() as db:
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 201
        inputs = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(inputs) == 3
        assert any("catch 101" in x for x in inputs)
        assert any("catch ic 101" in x for x in inputs)
        assert any("catch pc 101" in x for x in inputs)

    # --- Part B: Strict `updated_at > since` upstream with #1..#101 sharing base_ts+1 and #102 at base_ts+2 ---
    clock_file.write_text(str(base_ts), encoding="utf-8")
    store_b = _make_store(tmp_path / "b", monkeypatch)
    store_b.add_member("gb1", "gb1-pass")
    with TestClient(create_app(store_b), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Strict Since Channel",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status()

    strict_items = [
        {
            "number": n,
            "title": f"Strict #{n}",
            "body": "@agent catch strict 101" if n == 101 else f"Plain {n}",
            "user": {"login": "gh-gb1"},
            "created_at": mcp_fixture._iso(base_ts + (1 if n <= 101 else 2)),
            "updated_at": mcp_fixture._iso(base_ts + (1 if n <= 101 else 2)),
            "html_url": f"https://github.com/demo/billing/issues/{n}",
        }
        for n in range(1, 103)
    ]

    def strict_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/repos/demo/billing/issues":
            return httpx.Response(200, json=[])
        since_ts = mcp_fixture._parse_since(request.url.params.get("since", ""))
        page = int(request.url.params.get("page", "1"))
        # Strict `>` inequality matching GitHub docs
        matching = [it for it in strict_items if mcp_fixture._parse_since(it["updated_at"]) > since_ts]
        start = (page - 1) * 100
        chunk = matching[start : start + 100]
        headers: dict[str, str] = {}
        if start + 100 < len(matching):
            next_u = str(request.url.copy_set_param("page", str(page + 1)))
            headers["Link"] = f'<{next_u}>; rel="next"'
        return httpx.Response(200, json=chunk, headers=headers)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(strict_handler)
    ) as strict_gh:
        clock_file.write_text(str(base_ts + 10), encoding="utf-8")
        assert await ChannelPoller(store_b, strict_gh).once()

    with store_b.connection() as db:
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 102
        dispatched = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched) == 1 and "catch strict 101" in dispatched[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_failure", ["404", "empty_list_200", "500"])
async def test_lazy_parent_fetch_404_and_non_dict_200_remain_retryable_until_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_failure: str
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700012000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")

    with TestClient(create_app(store), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Lazy Parent Recovery",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status()

    inner = httpx.ASGITransport(app=mcp_fixture.app)
    detail_calls = 0

    class _FlakyDetailTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal detail_calls
            if request.url.path == "/repos/demo/billing/issues/17":
                detail_calls += 1
                if detail_calls == 1:
                    if first_failure == "404":
                        return httpx.Response(404)
                    if first_failure == "empty_list_200":
                        return httpx.Response(200, json=[])
                    return httpx.Response(500)
            return await inner.handle_async_request(request)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=_FlakyDetailTransport()
    ) as gh:
        await gh.post("/reset")
        # Pre-onboarding Issue #17 (created before baseline)
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 17,
                "kind": "issue",
                "title": "Legacy Issue 17",
                "body": "Old body",
                "author": "gh-gb1",
                "created_at": base_ts - 500,
                "updated_at": base_ts - 500,
            },
        )
        # Post-onboarding comment 501 mentioning @agent on Issue #17
        await gh.post(
            "/fixture/channel/comment",
            json={
                "repo": "demo/billing",
                "number": 17,
                "id": 501,
                "kind": "issue",
                "body": "@agent analyze legacy issue 17",
                "author": "gh-gb1",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        # Unrelated post-onboarding Issue #18 to confirm 404 on #17 does not block other items
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 18,
                "kind": "issue",
                "title": "New Issue 18",
                "body": "Plain issue",
                "author": "gh-gb1",
                "created_at": base_ts + 3,
                "updated_at": base_ts + 3,
            },
        )

        # Poll 1: detail fails transiently (404 / 200 [] / 500)
        clock_file.write_text(str(base_ts + 10), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        if first_failure == "404":
            with store.connection() as db:
                assert (
                    _val(db.execute(
                        "SELECT COUNT(*) FROM channel_threads WHERE item_number=18"
                    ).fetchone())
                    == 1
                )

        # Poll 2: detail recovers -> lazily creates Issue #17 and dispatches comment 501 ONCE!
        clock_file.write_text(str(base_ts + 60), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        # Poll 3: steady state -> no extra detail calls or duplicate dispatches
        clock_file.write_text(str(base_ts + 120), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    assert detail_calls == 2
    with store.connection() as db:
        assert (
            _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=17").fetchone())
            == 1
        )
        dispatched = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched) == 1 and "analyze legacy issue 17" in dispatched[0]


@pytest.mark.asyncio
async def test_exhausted_mcp_decline_run_never_replays_prior_member_tool_on_web_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700013000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    _, owner = store.login("owner", "owner-pass", None)
    _, gb1 = store.login("gb1", "gb1-pass", None)
    _, gb2 = store.login("gb2", "gb2-pass", None)

    app = create_app(store)
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        srv_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Personal GitHub",
                "url": "http://127.0.0.1:5999/bearer",
                "auth": "bearer",
                "github": True,
            },
        ).raise_for_status().json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [
            {
                "name": "read_diff",
                "description": "Read PR diff",
                "annotations": {"readOnlyHint": True},
                "inputSchema": {
                    "type": "object",
                    "properties": {"repo": {"type": "string"}, "number": {"type": "integer"}},
                    "required": ["repo", "number"],
                },
            }
        ],
    )
    tool_id = mcp.catalog(store, "workspace")[0]["id"]
    mcp.set_credential(store, srv_id, gb1["id"], {"access_token": "alice-read"})
    agent = store.save_agent(
        owner,
        {"name": "Personal Reviewer", "instructions": "Inspect PR.", "tools": [tool_id], "model": ""},
    )
    with TestClient(app, headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post(
            "/api/channels",
            json={
                "name": "Exhausted Decline Channel",
                "agent_id": agent["id"],
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 10,
            },
        ).raise_for_status()

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.ASGITransport(app=mcp_fixture.app)
    ) as gh:
        await gh.post("/reset")
        await gh.post(
            "/fixture/channel/item",
            json={
                "repo": "demo/billing",
                "number": 46,
                "kind": "pr",
                "title": "Exhausted Decline PR",
                "body": "@agent inspect pr 46",
                "author": "gh-gb2",
                "created_at": base_ts + 2,
                "updated_at": base_ts + 2,
            },
        )
        clock_file.write_text(str(base_ts + 5), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    turns = iter([instruction(tool_id, {"repo": "demo/billing", "number": 46}, "c-gb2")])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply(next(turns)))
    ) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()

    t46 = store.tasks(gb2)[0]
    d46 = store.thread(gb2, t46["thread_id"])
    assert d46["status"] == "waiting" and d46["question_id"] is not None

    # gb2 declines via /view with NO other GitHub mentions queued.
    with TestClient(app, headers={"x-workspace-request": "1"}) as gb2_api:
        _login(gb2_api, "gb2", "gb2-pass")
        gb2_api.post(
            f"/api/mcp/servers/{srv_id}/view",
            json={"thread": t46["thread_id"], "question": d46["question_id"]},
        ).raise_for_status()

    # Simulate 3 Worker crashes (expired leases) so the 4th claim fails with run_attempts_exhausted.
    for _ in range(3):
        claimed = store.claim()
        assert claimed is not None
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (claimed["id"],))
    assert store.claim() is None

    failed_thread = store.thread(gb1, t46["thread_id"])
    assert failed_thread["status"] == "failed"
    with store.connection() as db:
        err_row = db.execute(
            """SELECT e.data->>'error' AS err
               FROM run_events e JOIN runs r ON r.id=e.run
               WHERE r.task=%s AND e.kind='failed'
               ORDER BY e.seq DESC LIMIT 1""",
            (t46["id"],),
        ).fetchone()
        assert err_row is not None and err_row["err"] == "run_attempts_exhausted"
        assert (
            db.execute(
                "SELECT 1 FROM thread_checkpoints WHERE task=%s AND interrupt_id IS NOT NULL",
                (t46["id"],),
            ).fetchone()
            is None
        )

    # Now gb1 replies from the Web UI -> must NOT replay gb2's declined personal MCP tool!
    with TestClient(app, headers={"x-workspace-request": "1"}) as gb1_api:
        _login(gb1_api, "gb1", "gb1-pass")
        gb1_api.post(
            f"/api/threads/{t46['thread_id']}/messages",
            json={"text": "plain summary please", "request_id": "gb1-after-exhausted"},
        ).raise_for_status()

    mcp_invocations: list[str] = []
    real_invoke = mcp.invoke

    async def spy_invoke(st, run_row, entry, args, **kwargs):
        mcp_invocations.append(str(entry["name"]))
        return await real_invoke(st, run_row, entry, args, **kwargs)

    monkeypatch.setattr(mcp, "invoke", spy_invoke)
    seen_prompts: list[str] = []

    def gb1_model(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen_prompts.append(str(payload["messages"][-1]["content"]))
        return reply({"content": "Web reply handled without replaying gb2 tool."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gb1_model)) as m_http:
        assert await Worker(store, ChatModel(m_http), None).once()

    assert mcp_invocations == []
    assert seen_prompts and "plain summary please" in seen_prompts[0]
    final = store.thread(gb1, t46["thread_id"])
    assert final["status"] == "completed"
    assert not any(c.get("call_id") == "c-gb2" for c in final["calls"])


@pytest.mark.asyncio
async def test_disabled_issue_mention_and_persistent_404_never_stall_high_volume_comment_feed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700014000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    def _make_comment(cid: int, item_num: int, ts: float, body: str) -> dict[str, object]:
        iso = mcp_fixture._iso(ts)
        return {
            "id": cid,
            "body": body,
            "user": {"login": "gh-gb1"},
            "created_at": iso,
            "updated_at": iso,
            "issue_url": f"https://api.github.com/repos/demo/billing/issues/{item_num}",
            "html_url": f"https://github.com/demo/billing/issues/{item_num}#issuecomment-{cid}",
        }

    def _make_item(num: int, kind: str, ts: float) -> dict[str, object]:
        iso = mcp_fixture._iso(ts)
        payload: dict[str, object] = {
            "number": num,
            "title": f"{kind.upper()} #{num}",
            "body": "Pre-onboarding body",
            "user": {"login": "gh-gb1"},
            "created_at": iso,
            "updated_at": iso,
            "html_url": f"https://github.com/demo/billing/{'pull' if kind == 'pr' else 'issues'}/{num}",
        }
        if kind == "pr":
            payload["pull_request"] = {"url": f"https://api.github.com/repos/demo/billing/pulls/{num}"}
        return payload

    # --- Case A: Disabled Issue mention on #17 followed by 4,000 comments ending with PR #18 ---
    store_a = _make_store(tmp_path / "a", monkeypatch)
    store_a.add_member("gb1", "gb1-pass")
    with TestClient(create_app(store_a), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_a = api.post(
            "/api/channels",
            json={
                "name": "PR Only High Volume",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    comments_a: list[dict[str, object]] = [
        _make_comment(1, 17, base_ts + 10, "@agent disabled issue mention")
    ]
    items_a = {
        17: _make_item(17, "issue", base_ts - 500),
        18: _make_item(18, "pr", base_ts - 400),
    }

    def handler_a(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/demo/billing/issues/comments":
            since_ts = mcp_fixture._parse_since(request.url.params.get("since", ""))
            page = int(request.url.params.get("page", "1"))
            matching = [
                c for c in comments_a if mcp_fixture._parse_since(str(c["updated_at"])) >= since_ts
            ]
            start = (page - 1) * 100
            chunk = matching[start : start + 100]
            headers: dict[str, str] = {}
            if start + 100 < len(matching):
                next_u = str(request.url.copy_set_param("page", str(page + 1)))
                headers["Link"] = f'<{next_u}>; rel="next"'
            return httpx.Response(200, json=chunk, headers=headers)
        if path.startswith("/repos/demo/billing/issues/"):
            num = int(path.rsplit("/", 1)[-1])
            if num in items_a:
                return httpx.Response(200, json=items_a[num])
            return httpx.Response(404)
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler_a)
    ) as gh_a:
        # Poll 1: sees disabled Issue #17 mention -> evaluates & ignores without stalling
        clock_file.write_text(str(base_ts + 30), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()
        # Add 4,000 more comments (ids 2..4001), with 4001 mentioning @agent on PR #18
        for cid in range(2, 4001):
            comments_a.append(_make_comment(cid, 17, base_ts + cid * 10, f"noise {cid}"))
        comments_a.append(_make_comment(4001, 18, base_ts + 40010, "@agent review pr 18"))
        # Poll 2 & Poll 3: advance past all 4,001 comments (>40 pages) and dispatch PR #18 once!
        clock_file.write_text(str(base_ts + 40100), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()
        clock_file.write_text(str(base_ts + 40200), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()

    with store_a.connection() as db:
        cur_ts = db.execute(
            "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='issue_comments'",
            (ch_a,),
        ).fetchone()["cursor_ts"]
        assert cur_ts >= base_ts + 40010
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=17").fetchone()) == 0
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=18").fetchone()) == 1
        dispatched_a = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched_a) == 1 and "review pr 18" in dispatched_a[0]

    # --- Case B: Persistent 404 on #17 + transient 404 on #19 + 4,000 comments ending with PR #18 ---
    clock_file.write_text(str(base_ts), encoding="utf-8")
    store_b = _make_store(tmp_path / "b", monkeypatch)
    store_b.add_member("gb1", "gb1-pass")
    with TestClient(create_app(store_b), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_b = api.post(
            "/api/channels",
            json={
                "name": "Persistent 404 Non-Stalling",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    comments_b: list[dict[str, object]] = [
        _make_comment(1, 17, base_ts + 10, "@agent permanent 404"),
        _make_comment(2, 19, base_ts + 20, "@agent transient 404 on pr 19"),
    ]
    for cid in range(3, 4002):
        comments_b.append(_make_comment(cid, 17, base_ts + cid * 10, f"noise {cid}"))
    comments_b.append(_make_comment(4002, 18, base_ts + 40020, "@agent review pr 18 after 404"))

    pr19_fetches = 0
    items_b = {
        18: _make_item(18, "pr", base_ts - 400),
        19: _make_item(19, "pr", base_ts - 300),
    }

    def handler_b(request: httpx.Request) -> httpx.Response:
        nonlocal pr19_fetches
        path = request.url.path
        if path == "/repos/demo/billing/issues/comments":
            since_ts = mcp_fixture._parse_since(request.url.params.get("since", ""))
            page = int(request.url.params.get("page", "1"))
            matching = [
                c for c in comments_b if mcp_fixture._parse_since(str(c["updated_at"])) >= since_ts
            ]
            start = (page - 1) * 100
            chunk = matching[start : start + 100]
            headers: dict[str, str] = {}
            if start + 100 < len(matching):
                next_u = str(request.url.copy_set_param("page", str(page + 1)))
                headers["Link"] = f'<{next_u}>; rel="next"'
            return httpx.Response(200, json=chunk, headers=headers)
        if path == "/repos/demo/billing/issues/17":
            return httpx.Response(404)
        if path == "/repos/demo/billing/issues/19":
            pr19_fetches += 1
            if pr19_fetches == 1:
                return httpx.Response(404)
            return httpx.Response(200, json=items_b[19])
        if path == "/repos/demo/billing/issues/18":
            return httpx.Response(200, json=items_b[18])
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler_b)
    ) as gh_b:
        for tick in (40100, 40200, 40300):
            clock_file.write_text(str(base_ts + tick), encoding="utf-8")
            assert await ChannelPoller(store_b, gh_b).once()

    with store_b.connection() as db:
        cur_ts = db.execute(
            "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='issue_comments'",
            (ch_b,),
        ).fetchone()["cursor_ts"]
        assert cur_ts >= base_ts + 40020
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=17").fetchone()) == 0
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=18").fetchone()) == 1
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads WHERE item_number=19").fetchone()) == 1
        # Transient 404 retry row for PR #19 was cleared after recovery; permanent 404 for #17 stays isolated
        r19 = db.execute(
            "SELECT deferred_prompt FROM channel_events WHERE event_key='retry_parent:issue_comment:2'"
        ).fetchone()
        assert r19 is not None and r19["deferred_prompt"] is None
        dispatched_b = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched_b) == 2
        assert any("review pr 18 after 404" in x for x in dispatched_b)
        assert any("transient 404 on pr 19" in x for x in dispatched_b)


@pytest.mark.asyncio
async def test_incomplete_http_200_entries_backoff_without_advancing_cursor_or_writing_unknown_dedupe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700015000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    # --- Case A: Issues feed returns HTTP 200 with item #10 missing `number` alongside valid #21 ---
    store_a = _make_store(tmp_path / "a", monkeypatch)
    store_a.add_member("gb1", "gb1-pass")
    with TestClient(create_app(store_a), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_a = api.post(
            "/api/channels",
            json={
                "name": "Malformed Issue Payload",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    issue_poll = 0

    def handler_a(request: httpx.Request) -> httpx.Response:
        nonlocal issue_poll
        if request.url.path != "/repos/demo/billing/issues":
            return httpx.Response(200, json=[])
        issue_poll += 1
        item10: dict[str, object] = {
            "title": "Issue 10",
            "body": "@agent inspect issue 10",
            "user": {"login": "gh-gb1"},
            "created_at": mcp_fixture._iso(base_ts + 10),
            "updated_at": mcp_fixture._iso(base_ts + 10),
            "html_url": "https://github.com/demo/billing/issues/10",
        }
        if issue_poll >= 2:
            item10["number"] = 10
        item21: dict[str, object] = {
            "number": 21,
            "title": "Issue 21 with null body",
            "body": None,
            "user": {"login": "gh-gb1"},
            "created_at": mcp_fixture._iso(base_ts + 21),
            "updated_at": mcp_fixture._iso(base_ts + 21),
            "html_url": "https://github.com/demo/billing/issues/21",
        }
        return httpx.Response(200, json=[item10, item21])

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler_a)
    ) as gh_a:
        # Poll 1: incomplete item #10 -> backs off without advancing cursor or creating threads
        clock_file.write_text(str(base_ts + 30), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()
        with store_a.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 0
            cur = db.execute(
                "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='items'", (ch_a,)
            ).fetchone()["cursor_ts"]
            assert cur == base_ts

        # Poll 2: complete payload (including legitimate body=None on #21) -> recovers cleanly
        clock_file.write_text(str(base_ts + 90), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()
        # Poll 3: steady state -> no duplicate dispatch
        clock_file.write_text(str(base_ts + 150), encoding="utf-8")
        assert await ChannelPoller(store_a, gh_a).once()

    with store_a.connection() as db:
        assert _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone()) == 2
        dispatched_a = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched_a) == 1 and "inspect issue 10" in dispatched_a[0]

    # --- Case B: Comments feed returns HTTP 200 with comment #501 missing `user` on existing thread ---
    clock_file.write_text(str(base_ts), encoding="utf-8")
    store_b = _make_store(tmp_path / "b", monkeypatch)
    store_b.add_member("gb1", "gb1-pass")
    with store_b.connection() as db:
        gb1_id = db.execute("SELECT id FROM users WHERE username='gb1'").fetchone()["id"]
    task50 = _create_channel_task(store_b, owner_id=gb1_id, repo="demo/billing", item_number=50)

    with TestClient(create_app(store_b), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_b = api.post(
            "/api/channels",
            json={
                "name": "Malformed Comment Payload",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    comment_poll = 0

    def handler_b(request: httpx.Request) -> httpx.Response:
        nonlocal comment_poll
        if request.url.path != "/repos/demo/billing/issues/comments":
            return httpx.Response(200, json=[])
        comment_poll += 1
        c501: dict[str, object] = {
            "id": 501,
            "body": "@agent check issue 50",
            "created_at": mcp_fixture._iso(base_ts + 15),
            "updated_at": mcp_fixture._iso(base_ts + 15),
            "issue_url": "https://api.github.com/repos/demo/billing/issues/50",
            "html_url": "https://github.com/demo/billing/issues/50#issuecomment-501",
        }
        if comment_poll >= 2:
            c501["user"] = {"login": "gh-gb1"}
        return httpx.Response(200, json=[c501])

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler_b)
    ) as gh_b:
        # Poll 1: comment #501 missing `user` -> backs off with ZERO dedupe keys or @unknown cards
        clock_file.write_text(str(base_ts + 30), encoding="utf-8")
        assert await ChannelPoller(store_b, gh_b).once()
        with store_b.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_events").fetchone()) == 0
            ext_after_poll1 = [
                r["text"]
                for r in db.execute(
                    "SELECT text FROM messages WHERE task=%s AND role='external'", (task50["id"],)
                )
            ]
            assert len(ext_after_poll1) == 1
            assert not any("@unknown" in m for m in ext_after_poll1)
            cur = db.execute(
                "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='issue_comments'",
                (ch_b,),
            ).fetchone()["cursor_ts"]
            assert cur == base_ts

        # Poll 2: complete `user.login` -> records external comment under @gh-gb1 and dispatches once!
        clock_file.write_text(str(base_ts + 90), encoding="utf-8")
        assert await ChannelPoller(store_b, gh_b).once()
        # Poll 3: steady state -> no duplicate dispatch
        clock_file.write_text(str(base_ts + 150), encoding="utf-8")
        assert await ChannelPoller(store_b, gh_b).once()

    with store_b.connection() as db:
        ext_msgs = [
            r["text"]
            for r in db.execute(
                "SELECT text FROM messages WHERE task=%s AND role='external' ORDER BY seq ASC",
                (task50["id"],),
            )
        ]
        assert len(ext_msgs) == 2
        assert "@gh-gb1" in ext_msgs[1] and not any("@unknown" in m for m in ext_msgs)
        runs = db.execute("SELECT author, input FROM runs WHERE mode='channel'").fetchall()
        assert len(runs) == 1
        assert runs[0]["author"] == gb1_id and "check issue 50" in runs[0]["input"]


@pytest.mark.asyncio
async def test_rebind_and_delete_clear_pending_parent_retries_while_pat_rotation_preserves_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700016000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  gb1: gh-gb1
repositories:
  demo/billing:
    developers: [gb1]
  demo/docs:
    developers: [gb1]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    def _make_old_comment(cid: int, ts: float) -> dict[str, object]:
        iso = mcp_fixture._iso(ts)
        return {
            "id": cid,
            "body": "@agent old channel only",
            "user": {"login": "gh-gb1"},
            "created_at": iso,
            "updated_at": iso,
            "issue_url": "https://api.github.com/repos/demo/billing/issues/17",
            "html_url": f"https://github.com/demo/billing/issues/17#issuecomment-{cid}",
        }

    def _make_pr17() -> dict[str, object]:
        iso = mcp_fixture._iso(base_ts - 500)
        return {
            "number": 17,
            "title": "Pre-onboarding PR 17",
            "body": "Old PR",
            "user": {"login": "gh-gb1"},
            "created_at": iso,
            "updated_at": iso,
            "pull_request": {"url": "https://api.github.com/repos/demo/billing/pulls/17"},
            "html_url": "https://github.com/demo/billing/pull/17",
        }

    async def _run_rebind_scenario(mode: str) -> tuple[int, int, int, list[str]]:
        clock_file.write_text(str(base_ts), encoding="utf-8")
        st = _make_store(tmp_path / mode, monkeypatch)
        st.add_member("gb1", "gb1-pass")
        _, owner = st.login("owner", "owner-pass", None)
        agent_a = st.save_agent(
            owner, {"name": "Agent A", "instructions": "Old agent", "tools": [], "model": ""}
        )
        agent_b = st.save_agent(
            owner, {"name": "Agent B", "instructions": "New agent", "tools": [], "model": ""}
        )
        app = create_app(st)
        with TestClient(app, headers={"x-workspace-request": "1"}) as api:
            _login(api, "owner", "owner-pass")
            ch_id = api.post(
                "/api/channels",
                json={
                    "name": f"Channel A {mode}",
                    "agent_id": agent_a["id"],
                    "trigger_handle": "agent",
                    "events": ["pr_mention"],
                    "repositories": ["demo/billing"],
                    "token": "pat-initial",
                    "interval_seconds": 30,
                },
            ).raise_for_status().json()["id"]

        parent_ready = False
        parent_fetches_after_rebind = 0
        c1 = _make_old_comment(1, base_ts + 10)

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal parent_fetches_after_rebind
            path = request.url.path
            if path == "/repos/demo/billing/issues/comments":
                since_ts = mcp_fixture._parse_since(request.url.params.get("since", ""))
                if mcp_fixture._parse_since(str(c1["updated_at"])) >= since_ts:
                    return httpx.Response(200, json=[c1])
                return httpx.Response(200, json=[])
            if path == "/repos/demo/billing/issues/17":
                if not parent_ready:
                    return httpx.Response(404)
                parent_fetches_after_rebind += 1
                return httpx.Response(200, json=_make_pr17())
            return httpx.Response(200, json=[])

        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler)
        ) as gh:
            # Poll 1 at t+20: parent #17 returns 404 -> retry_parent saved, 0 threads/runs
            clock_file.write_text(str(base_ts + 20), encoding="utf-8")
            assert await ChannelPoller(st, gh).once()
            with st.connection() as db:
                assert (
                    _val(db.execute(
                        "SELECT COUNT(*) FROM channel_events WHERE event_key='retry_parent:issue_comment:1'"
                    ).fetchone())
                    == 1
                )

            # At t+100: perform delete+recreate, remove+readd, or PAT-only rotation
            clock_file.write_text(str(base_ts + 100), encoding="utf-8")
            with TestClient(app, headers={"x-workspace-request": "1"}) as api:
                _login(api, "owner", "owner-pass")
                if mode == "delete_recreate":
                    api.delete(f"/api/channels/{ch_id}").raise_for_status()
                    api.post(
                        "/api/channels",
                        json={
                            "name": "Channel B",
                            "agent_id": agent_b["id"],
                            "trigger_handle": "agent",
                            "events": ["pr_mention"],
                            "repositories": ["demo/billing"],
                            "token": "pat-initial",
                            "interval_seconds": 30,
                        },
                    ).raise_for_status()
                elif mode == "remove_readd":
                    api.put(
                        f"/api/channels/{ch_id}",
                        json={
                            "name": f"Channel A {mode}",
                            "agent_id": agent_a["id"],
                            "trigger_handle": "agent",
                            "events": ["pr_mention"],
                            "repositories": ["demo/docs"],
                            "interval_seconds": 30,
                            "enabled": True,
                        },
                    ).raise_for_status()
                    api.put(
                        f"/api/channels/{ch_id}",
                        json={
                            "name": f"Channel A {mode}",
                            "agent_id": agent_b["id"],
                            "trigger_handle": "agent",
                            "events": ["pr_mention"],
                            "repositories": ["demo/billing"],
                            "interval_seconds": 30,
                            "enabled": True,
                        },
                    ).raise_for_status()
                elif mode == "pat_rotate":
                    api.put(
                        f"/api/channels/{ch_id}",
                        json={
                            "name": f"Channel A {mode}",
                            "agent_id": agent_a["id"],
                            "trigger_handle": "agent",
                            "events": ["pr_mention"],
                            "repositories": ["demo/billing"],
                            "token": "pat-rotated-ok",
                            "interval_seconds": 30,
                            "enabled": True,
                        },
                    ).raise_for_status()

            parent_ready = True
            clock_file.write_text(str(base_ts + 110), encoding="utf-8")
            assert await ChannelPoller(st, gh).once()

            # Defense-in-depth: even if a pre-baseline retry_parent row is injected, baseline_ts filters & clears it
            if mode == "delete_recreate":
                with st.connection(True) as db:
                    db.execute(
                        """INSERT INTO channel_events(
                               ws,provider,repo,event_key,deferred_task,deferred_author,deferred_prompt,created
                           ) VALUES ('workspace','github','demo/billing','retry_parent:issue_comment:99',NULL,NULL,%s,%s)""",
                        (
                            json.dumps(
                                {
                                    "feed_prefix": "issue_comment",
                                    "comment": _make_old_comment(99, base_ts + 10),
                                }
                            ),
                            base_ts + 10,
                        ),
                    )
                clock_file.write_text(str(base_ts + 160), encoding="utf-8")
                assert await ChannelPoller(st, gh).once()
                with st.connection() as db:
                    assert (
                        _val(db.execute(
                            "SELECT COUNT(*) FROM channel_events WHERE event_key='retry_parent:issue_comment:99'"
                        ).fetchone())
                        == 0
                    )

        with st.connection() as db:
            threads = _val(db.execute("SELECT COUNT(*) FROM channel_threads").fetchone())
            runs = [
                str(r["agent_id"])
                for r in db.execute(
                    "SELECT t.agent_id FROM runs r JOIN tasks t ON t.id=r.task WHERE r.mode='channel'"
                )
            ]
        return threads, len(runs), parent_fetches_after_rebind, runs

    t_del, r_del, f_del, _ = await _run_rebind_scenario("delete_recreate")
    assert (t_del, r_del, f_del) == (0, 0, 0)

    t_rem, r_rem, f_rem, _ = await _run_rebind_scenario("remove_readd")
    assert (t_rem, r_rem, f_rem) == (0, 0, 0)

    t_pat, r_pat, f_pat, agents_pat = await _run_rebind_scenario("pat_rotate")
    assert (t_pat, r_pat, f_pat) == (1, 1, 1)
    assert len(agents_pat) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("null_location", ["items", "issue_comments", "pull_comments", "parent_detail"])
async def test_valid_null_user_does_not_block_other_repositories_on_same_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, null_location: str
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700017000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  gb1: gh-gb1
repositories:
  demo/docs:
    developers: [gb1]
  demo/billing:
    developers: [gb1]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")

    with TestClient(create_app(store), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_id = api.post(
            "/api/channels",
            json={
                "name": "Multi Repo Null User",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/docs", "demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    ts10 = mcp_fixture._iso(base_ts + 10)
    ts_old = mcp_fixture._iso(base_ts - 500)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/demo/billing/issues":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 100,
                        "title": "Valid Billing PR",
                        "body": "@agent inspect billing 100",
                        "user": {"login": "gh-gb1"},
                        "created_at": ts10,
                        "updated_at": ts10,
                        "pull_request": {"url": "https://api.github.com/repos/demo/billing/pulls/100"},
                        "html_url": "https://github.com/demo/billing/pull/100",
                    }
                ],
            )
        if null_location == "items" and path == "/repos/demo/docs/issues":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 30,
                        "title": "Ghost-authored docs issue",
                        "body": "@agent ghost cannot trigger",
                        "user": None,
                        "created_at": ts10,
                        "updated_at": ts10,
                        "html_url": "https://github.com/demo/docs/issues/30",
                    }
                ],
            )
        if null_location == "issue_comments" and path == "/repos/demo/docs/issues/comments":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 301,
                        "body": "@agent ghost issue comment",
                        "user": None,
                        "created_at": ts10,
                        "updated_at": ts10,
                        "issue_url": "https://api.github.com/repos/demo/docs/issues/30",
                        "html_url": "https://github.com/demo/docs/issues/30#issuecomment-301",
                    }
                ],
            )
        if null_location == "pull_comments" and path == "/repos/demo/docs/pulls/comments":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 302,
                        "body": "@agent ghost inline comment",
                        "user": None,
                        "created_at": ts10,
                        "updated_at": ts10,
                        "pull_request_url": "https://api.github.com/repos/demo/docs/pulls/30",
                        "html_url": "https://github.com/demo/docs/pull/30#discussion_r302",
                        "path": "README.md",
                        "line": 12,
                    }
                ],
            )
        if null_location == "parent_detail" and path == "/repos/demo/docs/issues/comments":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 303,
                        "body": "@agent review ghost pr 30",
                        "user": {"login": "gh-gb1"},
                        "created_at": ts10,
                        "updated_at": ts10,
                        "issue_url": "https://api.github.com/repos/demo/docs/issues/30",
                        "html_url": "https://github.com/demo/docs/issues/30#issuecomment-303",
                    }
                ],
            )
        if null_location == "parent_detail" and path == "/repos/demo/docs/issues/30":
            return httpx.Response(
                200,
                json={
                    "number": 30,
                    "title": "Ghost-authored pre-onboarding PR",
                    "body": "Old PR by deleted account",
                    "user": None,
                    "created_at": ts_old,
                    "updated_at": ts_old,
                    "pull_request": {"url": "https://api.github.com/repos/demo/docs/pulls/30"},
                    "html_url": "https://github.com/demo/docs/pull/30",
                },
            )
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler)
    ) as gh:
        clock_file.write_text(str(base_ts + 30), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    with store.connection() as db:
        ch_row = db.execute(
            "SELECT last_sync, error FROM event_channels WHERE id=%s", (ch_id,)
        ).fetchone()
        assert ch_row["last_sync"] is not None and ch_row["error"] is None
        dispatched = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert any("inspect billing 100" in x for x in dispatched)
        if null_location == "parent_detail":
            assert len(dispatched) == 2
            assert any("review ghost pr 30" in x for x in dispatched)
            docs_owner = db.execute(
                """SELECT t.owner FROM channel_threads ct JOIN tasks t ON t.id=ct.task
                   WHERE ct.repo='demo/docs' AND ct.item_number=30"""
            ).fetchone()["owner"]
            assert docs_owner == "owner"
        else:
            assert len(dispatched) == 1
            if null_location == "items":
                docs_owner = db.execute(
                    """SELECT t.owner FROM channel_threads ct JOIN tasks t ON t.id=ct.task
                       WHERE ct.repo='demo/docs' AND ct.item_number=30"""
                ).fetchone()["owner"]
                assert docs_owner == "owner"


@pytest.mark.asyncio
async def test_pull_comment_and_issue_comment_missing_required_body_backoff_and_recover_without_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    import mcp_fixture

    from agentos.channels import ChannelPoller

    clock_file = tmp_path / "clock.txt"
    base_ts = 1700018000.0
    clock_file.write_text(str(base_ts), encoding="utf-8")
    monkeypatch.setattr(mcp_fixture, "clock_path", clock_file)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5999")
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock_file))

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n  gb1: gh-gb1\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    with store.connection() as db:
        gb1_id = db.execute("SELECT id FROM users WHERE username='gb1'").fetchone()["id"]
    _create_channel_task(store, owner_id=gb1_id, repo="demo/billing", item_number=60)

    with TestClient(create_app(store), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        ch_id = api.post(
            "/api/channels",
            json={
                "name": "Missing Pull Comment Body",
                "agent_id": "general",
                "trigger_handle": "agent",
                "events": ["issue_mention", "pr_mention"],
                "repositories": ["demo/billing"],
                "token": "pat-demo-valid",
                "interval_seconds": 30,
            },
        ).raise_for_status().json()["id"]

    pull_poll = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pull_poll
        if request.url.path != "/repos/demo/billing/pulls/comments":
            return httpx.Response(200, json=[])
        since_ts = mcp_fixture._parse_since(request.url.params.get("since", ""))
        pull_poll += 1
        c701: dict[str, object] = {
            "id": 701,
            "user": {"login": "gh-gb1"},
            "created_at": mcp_fixture._iso(base_ts + 50),
            "updated_at": mcp_fixture._iso(base_ts + 50),
            "pull_request_url": "https://api.github.com/repos/demo/billing/pulls/60",
            "html_url": "https://github.com/demo/billing/pull/60#discussion_r701",
            "path": "src/app.py",
            "line": 42,
        }
        if pull_poll >= 2:
            c701["body"] = "@agent review inline 701"
        c702: dict[str, object] = {
            "id": 702,
            "body": "plain inline comment",
            "user": {"login": "gh-gb1"},
            "created_at": mcp_fixture._iso(base_ts + 60),
            "updated_at": mcp_fixture._iso(base_ts + 60),
            "pull_request_url": "https://api.github.com/repos/demo/billing/pulls/60",
            "html_url": "https://github.com/demo/billing/pull/60#discussion_r702",
            "path": "src/app.py",
            "line": 45,
        }
        items = [
            c for c in (c701, c702) if mcp_fixture._parse_since(str(c["updated_at"])) >= since_ts
        ]
        return httpx.Response(200, json=items)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:5999", transport=httpx.MockTransport(handler)
    ) as gh:
        # Poll 1: c701 missing required `body` -> backs off with 0 dedupe rows & cursor stuck at base_ts
        clock_file.write_text(str(base_ts + 70), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        with store.connection() as db:
            assert _val(db.execute("SELECT COUNT(*) FROM channel_events").fetchone()) == 0
            cur = db.execute(
                "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='pull_comments'",
                (ch_id,),
            ).fetchone()["cursor_ts"]
            assert cur == base_ts

        # Poll 2: complete payload -> cursor advances to base_ts+60 and c701 dispatches ONCE
        clock_file.write_text(str(base_ts + 130), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()
        # Poll 3: steady state -> no duplicate dispatch
        clock_file.write_text(str(base_ts + 190), encoding="utf-8")
        assert await ChannelPoller(store, gh).once()

    with store.connection() as db:
        cur = db.execute(
            "SELECT cursor_ts FROM channel_cursors WHERE channel=%s AND feed='pull_comments'",
            (ch_id,),
        ).fetchone()["cursor_ts"]
        assert cur == base_ts + 60
        dispatched = [r["input"] for r in db.execute("SELECT input FROM runs WHERE mode='channel'")]
        assert len(dispatched) == 1 and "review inline 701" in dispatched[0]


async def test_github_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from mcp_fixture import _iso

    from agentos.channels import ChannelPoller

    now = 1700017000.0
    monkeypatch.setattr("agentos.channels.poll_clock", lambda: now)
    monkeypatch.setattr("agentos.channel_api.poll_clock", lambda: now)
    store = _make_store(tmp_path, monkeypatch)
    owner = {"id": "owner", "username": "owner", "ws": "workspace"}
    repo = "demo/billing"
    with TestClient(create_app(store), headers={"x-workspace-request": "1"}) as api:
        _login(api, "owner", "owner-pass")
        api.post("/api/channels", json={
            "name": "Lifecycle", "agent_id": "general", "trigger_handle": "agent",
            "events": ["issue_mention", "pr_mention"], "repositories": [repo],
            "token": "pat-demo-valid", "interval_seconds": 30,
        }).raise_for_status()

    old = _create_channel_task(store, owner_id="owner", repo=repo, item_number=7)
    old_issue = _create_channel_task(
        store, owner_id="owner", repo=repo, item_number=8, item_kind="issue"
    )
    activity = {t["id"]: t["last_activity_at"] for t in store.tasks(owner)}
    # Simulate upgrading a populated pre-lifecycle workspace.
    with store.connection(True) as db:
        db.execute("""ALTER TABLE channel_threads DROP COLUMN github_state,
                      DROP COLUMN github_updated_at, DROP COLUMN github_refresh_after""")
    store.initialize_schema()
    store.initialize_schema()
    created = _iso(now + 1)
    item = {"number": 9, "title": "Fix", "user": None, "state": "open",
            "created_at": created, "updated_at": created, "pull_request": {"merged_at": None}}
    issue = {k: v for k, v in item.items() if k != "pull_request"} | {"number": 10}
    feed = [item, issue]
    lookups = []
    expire = False

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path.endswith("/issues/8"):
            return httpx.Response(200, json={
                "number": 8, "state": "closed", "user": None, "title": "Earlier",
                "created_at": _iso(now - 12000), "updated_at": _iso(now - 10000),
            })
        if path.endswith("/pulls/9"):
            return httpx.Response(200, json={
                "number": 9, "state": "closed", "merged": True,
                "merged_at": item["updated_at"], "updated_at": item["updated_at"],
            })
        if path.endswith("/pulls/7"):
            lookups.append(path)
            if len(lookups) == 1:
                return httpx.Response(404)
            return httpx.Response(200, json={
                "number": 7, "state": "closed", "merged": True, "body": "@agent review",
                "merged_at": _iso(now - 9000), "updated_at": _iso(now - 8000),
            })
        if expire:
            with store.connection(True) as db:
                db.execute("UPDATE event_channels SET lease_until=0")
        return httpx.Response(200, json=feed if path.endswith("/issues") else [])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        poller = ChannelPoller(store, client)

        async def tick():
            nonlocal now
            now += 3600
            assert await poller.once()
            return {t["channel_item_number"]: t for t in store.tasks(owner)}

        tasks = await tick()
        assert tasks[9]["github_state"] == tasks[10]["github_state"] == "open"
        assert tasks[7]["github_state"] is None
        assert tasks[8]["github_state"] == "closed"
        assert tasks[8]["last_activity_at"] == activity[old_issue["id"]]
        with store.connection(True) as db:
            db.execute("UPDATE tasks SET status='waiting', question_id='pending' WHERE id=%s",
                       (tasks[9]["id"],))
        item.update(state="closed", updated_at=_iso(now))
        issue.update(state="closed", updated_at=_iso(now))
        tasks = await tick()
        assert tasks[9]["github_state"] == tasks[10]["github_state"] == "closed"
        assert tasks[7]["github_state"] == "merged"
        assert tasks[7]["id"] == old["id"]
        assert tasks[7]["last_activity_at"] == activity[old["id"]]
        item.update(state="open", updated_at=_iso(now))
        issue.update(state="open", updated_at=_iso(now))
        tasks = await tick()
        assert tasks[9]["github_state"] == tasks[10]["github_state"] == "open"
        # Some feeds omit merge metadata. Resolve closure from a bounded detail read.
        item.update(state="closed", updated_at=_iso(now), pull_request={})
        expire = True
        assert (await tick())[9]["github_state"] == "open"
        expire = False
        assert (await tick())[9]["github_state"] == "open"
        for _ in range(2):
            assert (await tick())[9]["github_state"] == "merged"
        item.update(state="open", updated_at=created)
        assert (await tick())[9]["github_state"] == "merged"
        assert len(lookups) == 2
        thread = store.thread(owner, tasks[9]["thread_id"])
        assert thread["github_state"] == "merged"
        assert thread["status"] == "waiting" and thread["question_id"] == "pending"
        assert [m["role"] for m in thread["messages"]] == ["external"] * 4
        assert len(store.thread(owner, old["thread_id"])["messages"]) == 2
        assert len(store.thread(owner, old_issue["thread_id"])["messages"]) == 2
        with store.connection() as db:
            assert _val(db.execute("SELECT count(*) FROM runs").fetchone()) == 4


@pytest.mark.parametrize("phase", ["parked", "queued", "settling"])
def test_revoked_channel_peer_chain_never_resumes(tmp_path, monkeypatch, phase):
    mapping = tmp_path / "channel-map.yaml"
    mapping.write_text(
        "users:\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1, gb2]\n"
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(mapping))
    store = _make_store(tmp_path, monkeypatch)
    store.add_member("gb1", "gb1-pass")
    store.add_member("gb2", "gb2-pass")
    deferred = store.login("gb2", "gb2-pass", None)[1]
    user = store.login("gb1", "gb1-pass", None)[1]
    peer = store.save_agent(
        {"ws": "workspace", "id": "owner"},
        {"name": "Reviewer", "instructions": "Review", "model": "", "tools": []},
    )
    task = store.enqueue(user, "Review PR", uid(), agent="general")
    store.invite_thread_agent(user, task["thread_id"], peer["id"])
    with store.connection(True) as db:
        # The initiator is a mapped member. The thread owner retains access.
        db.execute("UPDATE tasks SET owner='owner' WHERE id=%s", (task["id"],))
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
               VALUES ('workspace','github','demo/billing',17,'pr',%s,%s)""",
            (task["id"], time.time()),
        )
    caller = store.claim()
    ref = {"lease": caller["lease"], "checkpoint_id": uid()}
    store.finish(
        caller,
        "awaiting_children",
        "",
        checkpoint_ref=ref,
        cancel_checkpoint={**ref, "checkpoint_id": uid()},
        peer_calls=[
            {
                "call_id": "audit",
                "interrupt_id": uid(),
                "mode": "parallel",
                "model_turn": "model-turn",
                "agent_ids": [peer["id"]],
                "prompt": "Review",
            }
        ],
    )
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_events(ws,provider,repo,event_key,deferred_task,
                   deferred_author,deferred_prompt,created) VALUES ('workspace','github','demo/billing',
                   'bob-18',%s,%s,'Review callback PR 18',%s)""",
            (task["id"], deferred["id"], time.time()),
        )
        assert store.promote_next_deferred_channel_event(db, task["id"]) == 0
    if phase != "parked":
        reviewer = store.claim()
        assert reviewer["agent_id"] == peer["id"]
        if phase == "queued":
            store.finish(reviewer, "completed", "Approved")
    mapping.write_text(
        "users:\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb2]\n"
    )
    if phase == "settling":
        store.finish(reviewer, "completed", "Approved")
    promoted = store.claim()
    assert promoted and promoted["mode"] == "channel"
    assert promoted["author"] == deferred["id"] and promoted["input"] == "Review callback PR 18"
    store.finish(promoted, "completed", "Authorized review")
    assert not store.claim() and not store.claim()
    with store.connection() as db:
        assert store.task_is_idle(db, task["id"])
        barrier = db.execute("SELECT * FROM peer_barriers WHERE run=%s", (caller["id"],)).fetchone()
        assert barrier["status"] == "cancelled"
        if phase != "queued":
            assert barrier["successor"] is None
