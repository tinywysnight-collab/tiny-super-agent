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


def setup_client(tmp_path, monkeypatch, administrator):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", administrator)
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"a": "test-a", "b": "test-b"}))
    store = Store(Settings(tmp_path / "test.db", password="test"))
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


def test_admin_permission_and_wheel_delivery(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch, "owner") as client:
        data = wheel()
        assert client.get("/api/plugins").status_code == 401
        assert signin(client, "author")["plugin_admin"] is False
        assert client.get("/api/tools").is_success
        assert client.get("/api/plugins").status_code == 403
        assert upload(client, data).status_code == 403
        assert client.post("/api/plugins/unused/retry/a").status_code == 403
        assert signin(client, "owner")["plugin_admin"] is True
        assert client.get("/api/me").json()["plugin_admin"] is True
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


def test_unconfigured_admin(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch, "") as client:
        assert signin(client, "owner")["plugin_admin"] is False
        assert upload(client, wheel()).status_code == 403


def test_published_catalog_signal_is_separate_from_task_revisions(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch, "owner") as client:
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


def test_retry_fences_previous_reports_and_replays_current_ack(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch, "owner") as client:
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


def test_migrate_worker_attempt_preserves_existing_install(tmp_path):
    from agentos.rollouts import Rollouts

    store = Store(Settings(tmp_path / "old.db", password="test"))
    store.initialize()
    releases = Rollouts(store)
    releases.register("b", "b1")
    digest = releases.upload("demo-clock", "1.0", FILENAME, wheel())["digest"]
    releases.report("b", "b1", digest, None, "first failure")
    with store.connection(True) as db:
        if "attempt" in {c["name"] for c in db.execute("PRAGMA table_info(plugin_installs)")}:
            db.execute("ALTER TABLE plugin_installs DROP COLUMN attempt")
    store.initialize()
    assert releases.list()[0]["workers"][0]["error"] == "first failure"
    releases.retry(digest, "b")
    store.initialize()
    (assignment,) = releases.heartbeat("b", "b1")["assignments"]
    assert assignment["attempt"] == 2
