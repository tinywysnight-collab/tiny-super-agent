import hashlib
import io
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store

FILENAME = "demo_clock-1.0-py3-none-any.whl"


def wheel(extra=""):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr(
            "demo_clock-1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: demo-clock\nVersion: 1.0\n",
        )
        archive.writestr(
            "demo_clock-1.0.dist-info/WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr("demo_clock.py", "raise RuntimeError('API imported a wheel')\n" + extra)
    return buf.getvalue()


def setup_client(pg_dsn, monkeypatch, administrator):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", administrator)
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"a": "test-a", "b": "test-b"}))
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    store.add_member("author", "test")
    return TestClient(create_app(store), headers={"X-Workspace-Request": "1"})


def signin(client, username):
    return client.post("/api/login", json={"username": username, "password": "test"}).json()


def upload(client, body, filename=FILENAME):
    return client.post(
        "/api/plugins",
        params={"filename": filename},
        content=body,
        headers={"Content-Type": "application/octet-stream"},
    )


def test_admin_permission_and_wheel_delivery(pg_dsn, monkeypatch):
    with setup_client(pg_dsn, monkeypatch, "owner") as client:
        data = wheel()
        assert client.get("/api/plugins").status_code == 401
        assert signin(client, "author")["plugin_admin"] is False
        assert client.get("/api/me").json()["admin"] is False
        assert client.get("/api/tools").is_success
        assert client.get("/api/plugins").json() == {"releases": []}
        assert upload(client, data).status_code == 403
        assert client.post("/api/plugins/unused/retry/a").status_code == 403
        assert signin(client, "owner")["plugin_admin"] is True
        assert client.get("/api/me").json()["admin"] is True
        release = upload(client, data).json()
        digest = hashlib.sha256(data).hexdigest()
        assert (release["digest"], release["name"], release["version"]) == (
            digest,
            "demo-clock",
            "1.0",
        )
        assert upload(client, data).json()["digest"] == digest
        assert len(client.get("/api/plugins").json()["releases"]) == 1
        assert upload(client, wheel("# different")).status_code == 409
        assert upload(client, b"bad").status_code == 422
        assert upload(client, data, "../" + FILENAME).status_code == 422
        assert upload(client, data, "other-7-py3-none-any.whl").status_code == 422

        entry = "/api/worker/a"
        request = {"instance_id": "instance-a"}
        assert client.post(entry + "/register", json=request).status_code in (401, 403)
        wrong = {"Authorization": "Bearer test-b"}
        assert client.post(entry + "/register", json=request, headers=wrong).status_code == 403
        auth = {"Authorization": "Bearer test-a"}
        runtime = client.post(entry + "/register", json=request, headers=auth).json()
        assert runtime["eligible"] is False
        assert runtime["releases"][0]["filename"] == FILENAME
        download = entry + "/wheels/" + digest
        assert client.get(download, params=request).status_code in (401, 403)
        assert client.get(download, params=request, headers=auth).content == data


def test_unconfigured_admin(pg_dsn, monkeypatch):
    with setup_client(pg_dsn, monkeypatch, "") as client:
        logged = signin(client, "owner")
        assert logged["admin"] is True and logged["plugin_admin"] is False
        assert upload(client, wheel()).status_code == 403
        assert client.get("/api/plugins").json() == {"releases": []}
        # Default owner can preview and publish text skills without AGENTOS_PLUGIN_ADMIN
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr(
                "guide/SKILL.md",
                "---\nname: guide\ndescription: Guide.\n---\nFollow steps.",
            )
        prev = client.post("/api/skills/preview", content=buf.getvalue())
        assert prev.is_success, prev.text
        pub = client.post(
            "/api/skills/publish",
            params={"digest": prev.json()["digest"]},
            content=buf.getvalue(),
        )
        assert pub.is_success, pub.text


def test_workspace_admin_boundaries_and_sanitized_plugin_summaries(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "ops")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"a": "test-a"}))
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    from agentos.store import salted_password

    store.add_member("ops", "test")
    store.add_member("member", "test")
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('other')")
        db.execute(
            "INSERT INTO users(id,ws,username,password) VALUES ('out','other','outsider',%s)",
            (salted_password("test"),),
        )

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        # 1. Designated plugin admin (ops) has both admin=True and plugin_admin=True
        ops_me = signin(client, "ops")
        assert ops_me["admin"] is True and ops_me["plugin_admin"] is True
        auth = {"Authorization": "Bearer test-a"}
        client.post("/api/worker/a/register", json={"instance_id": "a1"}, headers=auth).raise_for_status()
        pub_wheel = wheel()
        pub_digest = upload(client, pub_wheel, FILENAME).raise_for_status().json()["digest"]
        tool = {
            "id": "clock",
            "label": "Clock",
            "description": "Time",
            "parameters": {"type": "object", "properties": {}},
        }
        client.post(
            "/api/worker/a/report",
            json={"instance_id": "a1", "digest": pub_digest, "attempt": 1, "tools": [tool]},
            headers=auth,
        ).raise_for_status()
        # Upload a second wheel that fails install so it stays unpublished with a Worker error string
        fail_name = "demo_fail-1.0-py3-none-any.whl"
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("demo_fail-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: demo-fail\nVersion: 1.0\n")
            archive.writestr("demo_fail-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            archive.writestr("demo_fail.py", "x = 1\n")
        fail_digest = upload(client, buf.getvalue(), fail_name).raise_for_status().json()["digest"]
        client.post(
            "/api/worker/a/report",
            json={"instance_id": "a1", "digest": fail_digest, "attempt": 1, "error": "secret-internal-trace"},
            headers=auth,
        ).raise_for_status()
        ops_releases = client.get("/api/plugins").raise_for_status().json()["releases"]
        assert len(ops_releases) == 2
        assert any("workers" in r and any(w.get("error") == "secret-internal-trace" for w in r["workers"]) for r in ops_releases)

        # 2. Provisioned owner retains admin=True even when AGENTOS_PLUGIN_ADMIN=ops, but plugin_admin=False
        owner_me = signin(client, "owner")
        assert owner_me["admin"] is True and owner_me["plugin_admin"] is False
        assert client.get("/api/me").json()["admin"] is True
        created = client.post(
            "/api/agents",
            json={"name": "Owner Agent", "instructions": "Help.", "tools": []},
        )
        assert created.is_success, created.text
        agent_id = created.json()["id"]
        assert client.patch(f"/api/agents/{agent_id}", json={"name": "Owner Renamed"}).is_success
        conn = client.post(
            "/api/model-connections",
            json={"name": "Owner Model", "base_url": "https://m.example/v1", "model": "m1"},
        )
        assert conn.is_success, conn.text
        assert upload(client, wheel("# owner")).status_code == 403
        assert client.post(f"/api/plugins/{fail_digest}/retry/a").status_code == 403
        owner_plugins = client.get("/api/plugins").raise_for_status().json()["releases"]
        assert len(owner_plugins) == 1
        assert owner_plugins[0]["digest"] == pub_digest
        assert "workers" not in owner_plugins[0]
        assert "secret-internal-trace" not in json.dumps(owner_plugins)

        # 3. Ordinary member has admin=False, plugin_admin=False: read-only across all catalogs, 403 on mutations
        member_me = signin(client, "member")
        assert member_me["admin"] is False and member_me["plugin_admin"] is False
        assert client.get("/api/agents").is_success
        assert client.get("/api/models").is_success
        assert client.get("/api/tools").is_success
        assert client.get("/api/mcp/servers").is_success
        assert client.get("/api/skills").is_success
        member_plugins = client.get("/api/plugins").raise_for_status().json()["releases"]
        assert member_plugins == owner_plugins
        assert client.post("/api/agents", json={"name": "X", "instructions": "Y", "tools": []}).status_code == 403
        assert client.put(f"/api/agents/{agent_id}", json={"name": "X", "instructions": "Y", "tools": []}).status_code == 403
        assert client.patch(f"/api/agents/{agent_id}", json={"name": "X"}).status_code == 403
        assert client.post("/api/model-connections", json={"name": "M", "base_url": "https://m.example/v1", "model": "m"}).status_code == 403
        assert client.put(f"/api/model-connections/{conn.json()['id']}", json={"name": "M", "base_url": "https://m.example/v1", "model": "m"}).status_code == 403
        assert client.post("/api/mcp/servers", json={"name": "S", "url": "https://mcp.example/mcp", "auth": "anonymous"}).status_code == 403
        assert client.post("/api/skills/preview", content=b"zip").status_code == 403
        assert client.post("/api/plugins", params={"filename": FILENAME}, content=pub_wheel).status_code == 403
        assert client.post(f"/api/plugins/{fail_digest}/retry/a").status_code == 403

        # 4. Member in another workspace sees empty plugin list
        signin(client, "outsider")
        assert client.get("/api/plugins").raise_for_status().json() == {"releases": []}


def test_published_catalog_signal_is_separate_from_task_revisions(pg_dsn, monkeypatch):
    with setup_client(pg_dsn, monkeypatch, "owner") as client:
        signin(client, "owner")
        instance = {"instance_id": "incarnation"}

        def worker(worker_id, action, **fields):
            return client.post(
                f"/api/worker/{worker_id}/{action}",
                json=instance | fields,
                headers={"Authorization": f"Bearer test-{worker_id}"},
            )

        assert worker("a", "register").json()["eligible"]
        assert worker("b", "register").json()["eligible"]
        digest = upload(client, wheel()).json()["digest"]
        tool = {
            "id": "clock",
            "label": "Clock",
            "description": "Return a time",
            "parameters": {"type": "object", "properties": {}},
        }
        signin(client, "author")
        with client.websocket_connect(
            "/api/events", headers={"Origin": "http://testserver"}
        ) as socket:
            assert socket.receive_json() == {"revision": 0}
            assert worker("a", "report", digest=digest, tools=[tool]).is_success
            assert "clock" not in client.get("/api/tools").json()["tools"]
            assert worker("b", "report", digest=digest, tools=[tool]).is_success
            notice = socket.receive_json()
            assert notice["revision"] == 0 and notice["catalog_revision"] > 0
            catalog = client.get("/api/tools").json()
            assert catalog["tools"].count("clock") == 1
            assert tool in catalog["definitions"]


def test_retry_fences_previous_reports_and_replays_current_ack(pg_dsn, monkeypatch):
    with setup_client(pg_dsn, monkeypatch, "owner") as client:
        signin(client, "owner")
        headers = {"Authorization": "Bearer test-b"}
        instance = {"instance_id": "b1"}

        def worker(action, **fields):
            response = client.post(
                "/api/worker/b/" + action, headers=headers, json=instance | fields
            )
            assert response.is_success
            return response.json()

        worker("register")
        digest = upload(client, wheel()).json()["digest"]
        (first,) = worker("heartbeat")["releases"]
        original = {"digest": digest, "attempt": first["attempt"], "error": "first failure"}
        assert worker("report", **original)["accepted"] is False

        assert client.post(f"/api/plugins/{digest}/retry/b").is_success
        (retry,) = worker("heartbeat")["releases"]
        assert retry["attempt"] > first["attempt"]
        tool = {
            "id": "clock",
            "label": "Clock",
            "description": "Read the time",
            "parameters": {"type": "object"},
        }
        for delayed in (
            original,
            {"digest": digest, "attempt": first["attempt"], "tools": [tool]},
            {"digest": digest, "error": "legacy report"},
        ):
            assert worker("report", **delayed)["accepted"] is False
        assert worker("heartbeat")["releases"] == [retry]
        assert "clock" not in client.get("/api/tools").json()["tools"]

        success = {"digest": digest, "attempt": retry["attempt"], "tools": [tool]}
        assert worker("report", **success)["accepted"] is True
        assert worker("report", **original)["accepted"] is False
        assert worker("report", **success)["accepted"] is True
        (release,) = client.get("/api/plugins").json()["releases"]
        assert release["state"] == "published" and release["ready"] == release["total"] == 1
        assert client.get("/api/tools").json()["tools"].count("clock") == 1


def test_migrate_worker_attempt_preserves_existing_install(tmp_path, pg_dsn):
    import sqlite3
    from contextlib import closing

    from agentos.rollouts import Rollouts
    from agentos.sqlite_import import import_sqlite_workspace

    data = wheel()
    digest = hashlib.sha256(data).hexdigest()
    old_db = tmp_path / "old.db"
    with closing(sqlite3.connect(old_db)) as raw, raw:
        raw.executescript(
            """
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE plugin_wheels(digest TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, version TEXT NOT NULL, filename TEXT NOT NULL, content BLOB NOT NULL, manifest TEXT, published INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE plugin_workers(worker_id TEXT PRIMARY KEY, instance TEXT NOT NULL, phase TEXT NOT NULL, last_seen REAL NOT NULL);
            CREATE TABLE plugin_instances(worker_id TEXT NOT NULL, instance TEXT NOT NULL, PRIMARY KEY(worker_id, instance));
            CREATE TABLE plugin_installs(digest TEXT NOT NULL, worker_id TEXT NOT NULL, instance TEXT NOT NULL, target INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending', error TEXT, PRIMARY KEY(digest, worker_id, instance));
            INSERT INTO plugin_workers VALUES ('b', 'b1', 'active', 1700000000.0);
            INSERT INTO plugin_instances VALUES ('b', 'b1');
            """
        )
        raw.execute(
            "INSERT INTO plugin_wheels VALUES (?, 'demo-clock', '1.0', ?, ?, NULL, 0)",
            (digest, FILENAME, data),
        )
        raw.execute(
            "INSERT INTO plugin_installs VALUES (?, 'b', 'b1', 1, 'failed', 'first failure')",
            (digest,),
        )

    store = Store(Settings(pg_dsn, password="test"))
    import_sqlite_workspace(store, old_db)
    store.initialize()
    releases = Rollouts(store)
    assert releases.list()[0]["workers"][0]["error"] == "first failure"
    releases.retry(digest, "b")
    store.initialize()
    (assignment,) = releases.heartbeat("b", "b1")["assignments"]
    assert assignment["attempt"] == 2
