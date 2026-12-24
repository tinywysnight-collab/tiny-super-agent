"""Sandbox contracts against isolated PostgreSQL and controlled transports."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from cryptography.fernet import Fernet

from agentos import deployment, skills
from agentos.db import extract_primary_schema
from agentos.main import main
from agentos.store import Problem, Settings, Store


def pptx_package(extra=None):
    package = io.BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as z:
        for p in sorted(Path("examples/pptx").rglob("*")):
            if p.is_file() and p.suffix in {".py", ".md", ".txt"}:
                z.writestr(str(p.relative_to("examples")), p.read_bytes())
        for path, value in (extra or {}).items():
            z.writestr(path, value)
    return package.getvalue()


def test_pptx_script_archive():
    clean = skills.preview(pptx_package())
    assert clean["scripts"] == ["scripts/generate.py", "scripts/verify.py"]
    assert len(clean["files"]) == 4
    assert skills.preview(pptx_package({"pptx/.DS_Store": b"\xff"})) == clean
    extras = {f"pptx/scripts/lib/helper.{ext}": "# source" for ext in ("py", "mjs", "js", "cjs")}
    extras.update({"pptx/package.json": "{}", "pptx/package-lock.json": '{"name":"demo"}'})
    assert skills.preview(pptx_package(extras))["digest"] != clean["digest"]
    mode = ZipInfo("pptx/scripts/a.py")
    mode.external_attr = 0o100755 << 16
    for name, value in [
        (mode, "pass"),
        ("pptx/helper.py", "x"),
        ("pptx/sub/package.json", "{}"),
        ("pptx/package.json", "[]"),
        ("pptx/package-lock.json", "{"),
        ("pptx/package.json", '{"v": NaN}'),
        ("pptx/scripts/a.py", b"\xff"),
        ("pptx/scripts/a.py", "x" * skills.MAX_BYTES),
    ]:
        with pytest.raises(Problem) as exc:
            skills.preview(pptx_package({name: value}))
        assert exc.value.status == 422


@pytest.fixture
def tenant(pg_dsn):
    db = Store(Settings(pg_dsn, password="testing-secret"))
    db.initialize()
    return db


def test_migrate_offline(tenant, monkeypatch):
    cfg = tenant.cfg
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    monkeypatch.setenv("AGENTOS_DB", cfg.database)
    monkeypatch.setenv("AGENTOS_DB_SCHEMA", extract_primary_schema(cfg.database))
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    with tenant.connection(True) as db:
        db.execute(
            "CREATE TABLE agentos_schema_version (generation integer, state text, origin text)"
        )
        db.execute("INSERT INTO agentos_schema_version VALUES (1,'ready','import')")
    with pytest.raises(RuntimeError):
        tenant.initialize(check_only=True)
    monkeypatch.setattr(sys, "argv", ["agentos", "init", "--migrate-generation-2"])
    main()
    main()
    tenant.initialize(check_only=True)
    with tenant.connection() as db:
        assert db.execute("SELECT * FROM agentos_schema_version").fetchone() == {
            "generation": 2,
            "state": "ready",
            "origin": "import",
        }
        assert db.execute("SELECT count(*) n FROM sandbox_workspaces").fetchone()["n"] == 0
    assert deployment.SUPPORTED_GENERATIONS == (2,)


@pytest.fixture
def enabled(pg_dsn, monkeypatch):
    from fastapi.testclient import TestClient

    from agentos.api import create_app

    monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "1")
    monkeypatch.setenv("AGENTOS_SANDBOX_IMAGE", "trial@sha256:" + "a" * 64)
    monkeypatch.setenv("AGENTOS_SANDBOX_CACHE_IP", "10.96.1.2")
    monkeypatch.setenv("AGENTOS_SANDBOX_CERT_SHA256", "b" * 64)
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post(
            "/api/login", json={"username": "owner", "password": "testing-secret"}
        ).raise_for_status()
        yield store, api


def allow(api):
    return (
        api.post("/api/sandbox/profiles", json={"network": "packages", "expected_revision": 0})
        .raise_for_status()
        .json()["id"]
    )


def agent(api, name, profile=None):
    data = {"name": name, "instructions": "Work carefully.", "sandbox_profile": profile}
    return api.post("/api/agents", json=data).raise_for_status().json()["id"]


@pytest.mark.parametrize("proxy", [None, "", " \t "])
def test_approved_https_unavailable_keeps_packages(enabled, monkeypatch, proxy):
    _, api = enabled
    path = "/api/sandbox/profiles"
    setting = "AGENTOS_SANDBOX_HTTPS_PROXY"
    if proxy is None:
        monkeypatch.delenv(setting, raising=False)
    else:
        monkeypatch.setenv(setting, proxy)
    assert api.get(path).raise_for_status().json() == {
        "enabled": True,
        "approved_https_available": False,
        "profiles": [],
    }
    response = api.post(path, json={"network": "approved_https", "expected_revision": 0})
    assert response.status_code == 422 and response.json()["error"] == "sandbox_unavailable"
    assert api.get(path).json()["profiles"] == []
    p = allow(api)
    (profile,) = api.get(path).json()["profiles"]
    assert profile["id"] == p and profile["network"] == "packages"


def test_approved_https_availability_and_pins(enabled, monkeypatch):
    store, api = enabled
    path = "/api/sandbox/profiles"
    setting = "AGENTOS_SANDBOX_HTTPS_PROXY"
    proxy = "http://proxy.invalid:3128"
    monkeypatch.setenv(setting, proxy)
    p = allow(api)
    aid = agent(api, "Developer", p)
    original = api.get(path).json()
    assert original["approved_https_available"] is True
    create = {"network": "approved_https", "expected_revision": 1}
    profile = api.post(path, json=create).raise_for_status().json()
    assert profile["network"] == "approved_https" and profile["revision"] == 2
    assert api.post(path, json=create).status_code == 409
    profiles = [profile, *original["profiles"]]
    assert api.get(path).json()["profiles"] == profiles
    assert "proxy.invalid" not in api.get(path).text
    pinned = next(a for a in api.get("/api/agents").json() if a["id"] == aid)
    assert pinned["sandbox_profile"] == p and pinned["version"] == 1

    # A browser can submit a previously valid selection after a configuration change.
    create["expected_revision"] = 2
    monkeypatch.setenv(setting, "  ")
    assert api.post(path, json=create).status_code == 422
    assert api.get(path).json()["approved_https_available"] is False
    monkeypatch.setenv(setting, proxy)
    monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "0")
    assert api.get(path).json()["approved_https_available"] is False
    assert api.post(path, json=create).status_code == 422
    monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "1")
    store.add_member("reader", "reader-pass")
    api.post("/api/login", json={"username": "reader", "password": "reader-pass"}).raise_for_status()
    assert api.post(path, json=create).status_code == 403
    assert api.get(path).json()["profiles"] == profiles


def test_pinned_grant_and_isolation(enabled, monkeypatch):
    store, api = enabled
    p = allow(api)
    aid = agent(api, "Developer", p)
    path = f"/api/agents/{aid}"
    update = {"name": "Developer", "instructions": "updated"}
    assert api.put(path, json=update | {"capability_groups": ["files_read"]}).status_code == 422
    assert api.put(path, json=update).json()["sandbox_profile"] == p
    req = {"agent_id": aid, "request_id": "start", "text": "hello"}
    task = api.post("/api/tasks", json=req).raise_for_status().json()
    endpoint = f"/api/tasks/{task['id']}/sandboxes"
    (item,) = api.get(endpoint).raise_for_status().json()
    assert item["mode"] == "dedicated" and item["generation"] == 0
    assert api.post("/api/tasks", json=req | {"sandbox_choices": {aid: "none"}}).status_code == 409
    assert (
        api.put(path, json=update | {"sandbox_profile": None, "capability_groups": []}).json()[
            "sandbox_profile"
        ]
        is None
    )
    assert api.get(endpoint).json() == [item]
    other = api.post("/api/tasks", json=req | {"request_id": "next"}).json()
    assert api.get(f"/api/tasks/{other['id']}/sandboxes").json() == []
    with store.connection() as db:
        assert (
            db.execute("select sandbox_target from runs where task=%s", (task["id"],)).fetchone()[
                "sandbox_target"
            ]
            == item["id"]
        )
    assert store.claim()["task"] == other["id"]
    store.add_member("reader", "reader-pass")
    api.post(
        "/api/login", json={"username": "reader", "password": "reader-pass"}
    ).raise_for_status()
    assert api.get(endpoint).status_code == 404
    assert api.post("/api/sandbox/profiles", json={"expected_revision": 1}).status_code == 403
    assert api.put(path, json=update | {"sandbox_profile": p}).status_code == 403


def test_share_and_remove(enabled):
    _store, api = enabled
    p = allow(api)
    a, b, c = agent(api, "A", p), agent(api, "B", p), agent(api, "C")
    body = {
        "text": "check",
        "request_id": "abc",
        "agent_ids": [a, b, c],
        "sandbox_choices": {a: "shared", b: "shared", c: "none"},
    }
    assert api.post("/api/tasks", json=body).status_code == 422
    body["confirm_shared"] = True
    task = api.post("/api/tasks", json=body).raise_for_status().json()
    path = f"/api/tasks/{task['id']}/sandboxes"
    (item,) = api.get(path).json()
    assert item["mode"] == "shared" and set(item["agents"]) == {a, b}
    assert api.post("/api/tasks", json=body).json()["id"] == task["id"]
    action = {
        "action": "recycle",
        "project": item["id"],
        "expected_revision": item["revision"],
        "request_id": "recycle",
    }
    resp = api.post(path, json=action).raise_for_status()
    assert api.post(path, json=action).json() == resp.json()
    assert api.post(path, json=action | {"request_id": "stale"}).status_code == 409
    api.delete(f"/api/threads/{task['thread_id']}/agents/{b}").raise_for_status()
    assert api.get(path).json()[0]["agents"] == [a]


def test_migration_rollback(tenant, monkeypatch):
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    with tenant.connection(True) as db:
        db.execute("CREATE TABLE agentos_schema_version (generation int,state text,origin text)")
        db.execute("INSERT INTO agentos_schema_version VALUES (1,'ready','bootstrap')")
        db.execute("ALTER TABLE sandbox_operations RENAME TO saved_operations")
        db.execute("CREATE TABLE sandbox_operations (bad text)")
    import psycopg

    with pytest.raises(psycopg.Error):
        tenant.migrate_generation_2()
    with tenant.connection() as db:
        assert (
            db.execute("select generation from agentos_schema_version").fetchone()["generation"]
            == 1
        )


def test_script_preview_limits_and_immutable_releases(enabled):
    _, api = enabled
    endpoint = "/api/skills/preview"
    assert api.post(endpoint, content=b"x" * (skills.MAX_BYTES + 1)).status_code == 413
    assert (
        api.post(
            endpoint, content=pptx_package({f"pptx/{i}.txt": "x" for i in range(61)})
        ).status_code
        == 422
    )
    bundle = pptx_package()
    preview = api.post(endpoint, content=bundle).raise_for_status().json()
    url = "/api/skills/publish?digest=" + preview["digest"]
    result = api.post(url, content=bundle).raise_for_status().json()
    assert api.post(url, content=bundle).json() == result
    assert (
        api.post(url, content=pptx_package({"pptx/scripts/new.py": "# changed"})).status_code == 409
    )


def test_unauthorized_grants_and_cross_task_target(enabled):
    import psycopg

    from agentos.general_tools import RESERVED_MODEL_NAMES
    from agentos.store import RESERVED_TOOL_NAMES

    store, api = enabled
    p = allow(api)
    a = agent(api, "Author", p)
    grant = {"name": "A", "instructions": "ok", "expected_version": 999, "sandbox_profile": p}
    assert api.put("/api/agents/" + a, json=grant).status_code == 409
    assert "execute" in RESERVED_MODEL_NAMES and "execute" in RESERVED_TOOL_NAMES
    row = {"agent_id": a, "request_id": "auth1", "text": "hi"}
    task = api.post("/api/tasks", json=row).raise_for_status().json()
    other = api.post("/api/tasks", json=row | {"request_id": "auth2"}).raise_for_status().json()
    with pytest.raises(psycopg.errors.ForeignKeyViolation), store.connection(True) as db:
        db.execute(
            """UPDATE runs SET sandbox_target=(SELECT id FROM sandbox_workspaces WHERE task=%s)
            WHERE task=%s""",
            (other["id"], task["id"]),
        )
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('other')")
        db.execute(
            """INSERT INTO sandbox_profiles SELECT 'foreign','other',1,image,network,
                cache_ip,certificate,true,false,created FROM sandbox_profiles WHERE id=%s""",
            (p,),
        )
    assert (
        api.post(
            "/api/agents", json={"name": "x", "instructions": "test", "sandbox_profile": "foreign"}
        ).status_code
        == 422
    )
    assert (
        api.post(
            "/api/sandbox/profiles", json={"profile": p, "action": "pause", "expected_revision": 1}
        ).status_code
        == 200
    )
    assert api.post("/api/tasks", json=row | {"request_id": "paused"}).status_code == 200
    assert store.claim()["request_id"] == "paused"


@pytest.fixture
def active(enabled, monkeypatch):
    from agentos import sandbox_projects

    store, api = enabled
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    p = allow(api)
    a = agent(api, "Runner", p)
    task = (
        api.post("/api/tasks", json={"agent_id": a, "request_id": "one", "text": "run"})
        .raise_for_status()
        .json()
    )
    run = store.claim()
    assert run and run["sandbox_target"]
    return store, api, task, run


def test_journal_fences_replay_and_guard(active):
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    project = Project(store, run)
    assert project.context({"/workspace/old.txt"})["root"].startswith("/agentos-workspace-")
    slot = Slot("main", "turn1", "call1")
    first = project.acquire(slot, {"command": "true"})
    with pytest.raises(Problem, match="sandbox_busy"):
        project.acquire(Slot("main", "turn2", "call1"), {"command": "true"})
    project.dispatched(first)
    project.finish(first, {"exit_code": 0})
    assert project.acquire(slot, {"command": "true"}).replay == {"exit_code": 0}
    with pytest.raises(Problem, match="request_conflict"):
        project.acquire(slot, {"command": "other"})
    child = project.acquire(Slot("helper", "turn1", "call1", "child-1"), {"command": "true"})
    project.dispatched(child)
    project.lost(child)
    with pytest.raises(Problem, match="sandbox_quarantined"):
        project.acquire(Slot("helper", "turn1", "call1", "child-2"), {"command": "other"})
    with pytest.raises(Problem):
        project.finish(child, {"exit_code": 0})
    path = f"/api/tasks/{task['id']}/sandboxes"
    (info,) = api.get(path).json()
    assert info["state"] == "quarantined"
    params = {"project": info["id"], "expected_revision": info["revision"], "incident": child.id}
    assert (
        api.post(path, json=params | {"action": "acknowledge", "request_id": "early"}).status_code
        == 409
    )
    inspection = (
        api.post(path, json=params | {"action": "inspect", "request_id": "inspect"})
        .raise_for_status()
        .json()
    )
    confirm = params | {
        "action": "acknowledge",
        "inspection": inspection["inspection"],
        "request_id": "ack",
        "confirmed": True,
    }
    assert api.post(path, json=confirm).raise_for_status().json()["projects"][0]["state"] == "idle"
    with store.connection() as db:
        assert store._rerun_blocked_by_writes(db, task["id"], run["id"], None)
        assert not db.execute("SELECT 1 FROM pending_tool_writes").fetchone()


def test_target_preserved_across_resume(active):
    store, api, task, run = active
    with store.connection(True) as db:
        db.execute("SET LOCAL agentos.sandbox_enabled='off'")
        resumed = db.execute(
            """INSERT INTO runs(id,task,ws,author,request_id,input,state,resumed_from_run,agent_id,version)
            SELECT 'retry',task,ws,author,'retry',input,'queued',id,agent_id,version FROM runs WHERE id=%s
            RETURNING sandbox_target""",
            (run["id"],),
        ).fetchone()
        assert resumed["sandbox_target"] == run["sandbox_target"]
    assert run["sandbox_target"] == api.get(f"/api/tasks/{task['id']}/sandboxes").json()[0]["id"]


class Controlled:
    def __init__(self):
        self.creates = 0
        self.stops = []
        self.executions = []
        self.records = {}
        self.claims = {}
        self.drop = False
        self.delay = False

    async def volume(self, vol, action):
        if action == "delete":
            assert self.claims.get(vol["name"]) == vol["uid"]
            self.claims.pop(vol["name"])
            return vol["uid"]
        return self.claims.setdefault(vol["name"], "uid-" + vol["name"])

    async def find(self, plan):
        return self.records.get(plan["correlation"])

    async def start(self, plan):
        self.creates += 1
        pid = "id" + str(self.creates)
        self.records[plan["correlation"]] = pid
        if self.drop:
            raise TimeoutError
        return pid

    async def stop(self, plan):
        self.stops.append(plan["provider_id"])
        self.records.pop(plan["correlation"], None)

    async def renew(self, plan):
        assert await self.find(plan) == plan["provider_id"]

    async def files(self, plan, query):
        from agentos.sandbox_io import process

        return process(self.root, query)

    async def command(self, plan, command, cwd, timeout, background):
        import asyncio

        self.executions.append(command)
        if self.delay:
            await asyncio.sleep(5)
        return {"stdout": "hi", "stderr": "warning", "exit_code": 17, "truncated": False}


async def test_provider_handoff_and_recycle(active):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    first = Slot("main", "one", "call")
    result = await engine.execute(first, command="exit 17")
    assert result["exit_code"] == 17
    assert (await engine.execute(first, command="exit 17")) == result
    assert len(provider.executions) == 1
    await engine.execute(Slot("main", "two", "call"), command="echo ok")
    assert provider.creates == 1
    path = f"/api/tasks/{task['id']}/sandboxes"
    (item,) = api.get(path).json()
    assert item["state"] == "live"
    params = {
        "project": item["id"],
        "action": "recycle",
        "expected_revision": item["revision"],
        "request_id": "recycle",
    }
    api.post(path, json=params).raise_for_status()
    await reconcile(store, provider)
    assert provider.stops == ["id1"] and len(provider.claims) == 1
    await engine.execute(Slot("main", "three", "call"), command="echo again")
    assert provider.creates == 2 and len(provider.claims) == 1
    (item,) = api.get(path).json()
    api.post(
        path,
        json=params
        | {
            "action": "delete",
            "request_id": "end",
            "expected_revision": item["revision"],
            "confirmed": True,
        },
    ).raise_for_status()
    await reconcile(store, provider)
    assert not provider.claims and api.get(path).json() == []


async def test_ambiguous_create_and_missing_claim(active):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_journal import Project, Slot

    store, _api, _task, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    provider.drop = True
    assert (await engine.execute(Slot("main", "x", "y"), command="echo ok"))["stdout"] == "hi"
    assert provider.creates == 1
    provider.claims = {k: "replacement" for k in provider.claims}
    with pytest.raises(Problem, match="sandbox_volume_missing"):
        await engine.execute(Slot("main", "x", "z"), command="echo blocked")
    assert provider.executions == ["echo ok"]
    assert engine.project.context()["reason"] == "sandbox_volume_missing"


async def test_validate_runner_and_timeout(active):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_journal import Project, Slot

    store, _api, _task, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    for kw in (
        {},
        {"command": "   "},
        {"command": "id", "cwd": "/etc"},
        {"command": "x", "timeout_seconds": 601},
    ):
        with pytest.raises(Problem):
            await engine.execute(Slot("main", "x", "bad"), **kw)
    assert not provider.creates
    provider.delay = True
    with pytest.raises(Problem, match="tool_outcome_unknown"):
        await engine.execute(Slot("main", "x", "timeout"), command="sleep 5", timeout_seconds=1)
    assert engine.project.context()["reason"] == "sandbox_quarantined"
    with store.connection() as db:
        assert db.execute(
            "SELECT outcome FROM sandbox_operations WHERE state='unknown'"
        ).fetchone()["outcome"] == {"cause": "timeout"}


async def test_concurrent_ownership_and_stale_lease(active):
    import asyncio

    from agentos.sandbox_journal import Project, Slot

    store, api, _, run = active
    p = Project(store, run)
    ops = await asyncio.gather(
        *(
            asyncio.to_thread(p.acquire, Slot("main", "turn", str(k)), {"cmd": "x"})
            for k in range(3)
        ),
        return_exceptions=True,
    )
    (ticket,) = [v for v in ops if not isinstance(v, Exception)]
    assert [x.code for x in ops if isinstance(x, Problem)] == ["sandbox_busy"] * 2
    p.renew(ticket)
    other = (
        api.post(
            "/api/tasks",
            json={"agent_id": run["agent_id"], "text": "other", "request_id": "parallel"},
        )
        .raise_for_status()
        .json()
    )
    peer = store.claim()
    assert peer["task"] == other["id"]
    second = Project(store, peer)
    child = second.acquire(Slot("helper", "turn", "same", "1"), {"op": "read"})
    second.finish(child, {"ok": True})
    assert second.acquire(Slot("helper", "turn", "same", "2"), {"op": "read"}).id != child.id
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease='other-worker' WHERE id=%s", (run["id"],))
    with pytest.raises(Problem, match="superseded"):
        p.dispatched(ticket)


async def test_adapter_output_and_identity(enabled, monkeypatch):
    from types import SimpleNamespace

    from agentos.sandbox_provider import Output, config, labels

    monkeypatch.setenv("AGENTOS_SANDBOX_API_KEY", "osb-test-key-anon-112233")
    monkeypatch.setenv("AGENTOS_SANDBOX_ENDPOINT", "https://osb.example")
    stream = Output()
    await stream.push(SimpleNamespace(text="osb-test-key-"))
    await stream.push(SimpleNamespace(text="anon-112233 " + "文" * 40000))
    assert stream.truncated and len(stream.value().encode()) <= 32768
    assert "osb-test-key" not in stream.value()
    assert config().domain == "osb.example"
    plan = {
        "correlation": "123",
        "project": "proj",
        "generation": 1,
        "volumes": [{"uid": "abc"}],
        "network": "packages",
    }
    assert labels(plan) != labels(plan | {"volumes": [{"uid": "def"}]})
    monkeypatch.setenv("AGENTOS_SANDBOX_ENDPOINT", "https://bad@osb.example/abc")
    with pytest.raises(Problem):
        config()


async def test_worker_execute_and_grader(enabled, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply

    from agentos import sandbox_projects, sandbox_provider
    from agentos.runtime import ChatModel, Worker

    store, api = enabled
    fake = Controlled()
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    monkeypatch.setattr(sandbox_provider, "OpenSandbox", lambda: fake)
    aid = agent(api, "Codes", allow(api))
    task = (
        api.post("/api/tasks", json={"agent_id": aid, "request_id": "cmd", "text": "Run it"})
        .raise_for_status()
        .json()
    )
    calls = []

    def model(req):
        body = json.loads(req.content)
        calls.append(body)
        if len(calls) == 1:
            return reply(instruction("context_info", {}, "info"))
        if len(calls) == 2:
            return reply(instruction("tool_search", {"query": "execute"}, "search"))
        if len(calls) == 3:
            return reply(instruction("execute", {"command": "echo sensitive-payload"}, "run"))
        return reply({"content": "Finished."})

    async def unexpected(*args):
        pytest.fail("unexpected tool")

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        assert await Worker(store, ChatModel(http), unexpected).once()
    assert "execute" in [t["function"]["name"] for t in calls[0]["tools"]]
    assert "/workspace" in str(calls[1]["messages"][-1])
    assert "execute" in str(calls[2]["messages"][-1])
    assert "warning" in str(calls[3]["messages"][-1])
    assert fake.executions == ["echo sensitive-payload"]
    with store.connection() as db:
        row = db.execute("SELECT * FROM tool_calls WHERE name='execute'").fetchone()
        assert row and row["framework"] and "sensitive-payload" not in str(row)
    evidence = store.task_business_receipts(task["id"], row["run"])
    assert evidence[-1]["result"]["exit_code"] == 17
    assert "warning" not in str(evidence) and "sensitive-payload" not in str(evidence)


def test_reader_no_follow_and_rollback(tmp_path, monkeypatch):
    import base64
    import os

    from agentos.sandbox_io import process

    root = tmp_path / "root"
    root.mkdir()
    (root / "file").write_text("original")
    (root / "link").symlink_to(root / "file")
    os.mkfifo(root / "pipe")
    os.link(root / "file", root / "hard")
    for path in ("link", "../escape", "pipe", "hard", "file"):
        assert "error" in process(root, {"op": "read", "path": path})
    (root / "hard").unlink()
    raw = process(root, {"op": "read", "path": "file"})
    assert base64.b64decode(raw["data"]) == b"original"
    update = {
        "op": "apply",
        "changes": [
            {"path": "new", "data": "YQ==", "base": None},
            {"path": "file", "data": "Yg==", "base": raw["sha256"]},
        ],
    }
    replace = os.replace

    def fail(src, dst, **kw):
        if dst == "file" and src.startswith(".tmp"):
            raise OSError
        return replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", fail)
    assert "error" in process(root, update)
    assert not (root / "new").exists() and (root / "file").read_text() == "original"
    monkeypatch.setattr(os, "replace", replace)
    assert process(root, update)["ok"]
    assert process(root, update).get("error")
    assert (root / "new").read_text() == "a" and (root / "file").read_text() == "b"
    (root / ".venv").mkdir()
    (root / ".venv" / "ignored").write_text("secret")
    assert "ignored" not in str(process(root, {"op": "grep", "path": "", "pattern": "secret"}))


def test_pptx_validation():
    from agentos.sandbox_files import verified_output

    def package(bad):
        def archive(items):
            buf = io.BytesIO()
            with ZipFile(buf, "w", ZIP_DEFLATED) as z:
                for k, v in items.items():
                    z.writestr(k, v)
            return buf.getvalue()

        return archive(
            {
                "[Content_Types].xml": '<Types><Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/></Types>',
                "_rels/.rels": '<Relationships><Relationship Type="officeDocument" Target="ppt/presentation.xml"/></Relationships>',
                "ppt/presentation.xml": "<presentation/>",
                "ppt/slides/slide1.xml": "<sld/>",
                "ppt/_rels/presentation.xml.rels": '<Relationships><Relationship Type="slide" Target="slides/slide1.xml"/></Relationships>',
                "ppt/embeddings/data.xlsx": archive(
                    {"[Content_Types].xml": "<Types/>", "xl/workbook.xml": "<workbook/>"}
                ),
                **bad,
            }
        )

    assert verified_output("ok.pptx", package({}))["suffix"] == ".pptx"
    assert (
        verified_output("  dir.pptx", package({"ppt/": "", "docProps/": ""}))["display_name"]
        == "dir.pptx"
    )
    for item in (
        {"../invalid": ""},
        {"../": ""},
        {"ppt/directory/": "hidden"},
        {"ppt/vbaProject.bin": "x"},
        {"ppt/presentation.xml": "<!DOCTYPE a><a/>"},
        {
            "evil.rels": '<Relationships><Relationship TargetMode="External" Target="https://example.com"/></Relationships>'
        },
        {"ppt/embeddings/data.xlsx": b"bad"},
    ):
        with pytest.raises(Problem):
            verified_output("test.pptx", package(item))


async def test_project_file_operations_and_media(active, tmp_path, monkeypatch):
    from PIL import Image

    from agentos import sandbox_provider
    from agentos.sandbox_files import file_call, hydrate, routed
    from agentos.sandbox_journal import Slot
    from agentos.sandbox_tools import engine

    store, api, _, run = active
    fake = Controlled()
    fake.root = tmp_path
    monkeypatch.setattr(sandbox_provider, "OpenSandbox", lambda: fake)
    eng = engine(store, run)
    run["sandbox_context"] = eng.project.context()
    allowed = {"read_file", "write_file", "apply_patch", "edit_file", "delete", "export_file", "ls"}

    async def invoke(name, **kwargs):
        assert routed("/workspace", name, kwargs)
        invoke.calls += 1
        return await file_call(eng, Slot("main", "turn", str(invoke.calls)), name, kwargs, allowed)

    invoke.calls = 0
    path = "/workspace/a.txt"
    await invoke("write_file", file_path=path, content="alpha")
    with pytest.raises(Problem, match="mixed_patch"):
        await invoke(
            "apply_patch",
            operations=[
                {"op": "delete", "path": path},
                {"op": "add", "path": "/shared/no.txt", "content": "x"},
            ],
        )
    await invoke(
        "apply_patch",
        operations=[
            {"op": "update", "path": path, "hunks": [{"old_text": "alpha", "new_text": "beta"}]}
        ],
    )
    assert (await invoke("read_file", file_path=path))["text"] == "beta"
    entry = await invoke("export_file", path=path)
    assert api.get(entry["download_path"]).content == b"beta"
    Image.new("RGB", (10, 10)).save(tmp_path / "image.png")
    image = "/workspace/image.png"
    run["input_media"] = []
    assert "disabled" in (await invoke("read_file", file_path=image))["text"]
    run["input_media"] = ["image"]
    ref = (await invoke("read_file", file_path=image))["media"]
    assert (await hydrate(store, run, ref, "main")) == (tmp_path / "image.png").read_bytes()
    assert not await hydrate(store, run, ref, "helper")
    assert not await hydrate(store, run, ref | {"digest": "fake"}, "main")
    Image.new("RGB", (20, 20)).save(tmp_path / "image.png")
    assert not await hydrate(store, run, ref, "main")


async def test_shared_staging_and_revisions(active, tmp_path):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import remember
    from agentos.sandbox_journal import Project, Slot
    from agentos.shared_store import SharedThreadBackend

    store, _, _, run = active
    fake = Controlled()
    fake.root = tmp_path
    engine = Engine(Project(store, run), fake)
    run["sandbox_context"] = engine.project.context()
    run["sandbox_roots"] = ["/attachments", "/generated", "/shared"]
    src = {"source": "/shared/doc.md", "destination": "a/doc.md"}
    backend = SharedThreadBackend(store=store, run=run)
    assert not backend.write("/doc.md", "hello").error
    with pytest.raises(Problem):
        await engine.execute(Slot("main", "t", "no"), inputs=[src])
    assert not backend.read("/doc.md").error
    remember(store, run, "main", src["source"])
    result = await engine.execute(Slot("main", "t", "stage"), inputs=[src])
    assert result["inputs"][0]["shell_path"] == "/workspace/inputs/a/doc.md"
    assert "exit_code" not in result and not fake.executions
    with pytest.raises(Problem):
        await engine.execute(
            Slot("main", "t", "dup"), inputs=[src | {"destination": "b"}, src], command="exit"
        )
    assert not (tmp_path / "inputs/b").exists() and not fake.executions
    assert (tmp_path / "inputs/a/doc.md").read_text() == "hello"
    other = SharedThreadBackend(store=store, run=run)
    other.read("/doc.md")
    assert not other.edit("/doc.md", "hello", "changed").error
    with pytest.raises(Problem, match="shared_file_conflict"):
        await engine.execute(Slot("main", "t", "stale"), inputs=[src | {"destination": "new.md"}])


def test_thread_inventory_and_member_controls(active):
    from fastapi.testclient import TestClient

    from agentos.api import create_app

    store, api, task, run = active
    path = f"/api/tasks/{task['id']}/sandboxes"
    detail = api.get("/api/threads/" + task["thread_id"]).raise_for_status().json()
    assert detail["sandboxes"] == api.get(path).json() and detail["sandbox_revision"] == 1
    store.add_member("member", "member-password")
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO task_members(task,member) SELECT %s,id FROM users WHERE username='member'",
            (task["id"],),
        )
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as member:
        member.post(
            "/api/login", json={"username": "member", "password": "member-password"}
        ).raise_for_status()
        assert member.get(path).status_code == 200
        assert (
            member.post(
                path,
                json={
                    "action": "delete",
                    "expected_revision": 1,
                    "project": run["sandbox_target"],
                    "request_id": "no",
                    "confirmed": True,
                },
            ).status_code
            == 403
        )


def test_fixture_refuses_non_agentos_database():
    from acceptance_sandbox import guard

    for dsn in [
        "postgresql:///agentos_dev",
        "postgresql:///agentos_uat",
        "postgresql:///other_test",
        "postgresql:///agentos_test?options=-csearch_path%3Dshared",
    ]:
        with pytest.raises(RuntimeError):
            guard(dsn)
    assert guard("postgresql:///agentos_test") == "postgresql:///agentos_test"


async def test_inventory_owned_resources_and_drift(enabled, monkeypatch):
    import os

    import httpx

    from agentos.sandbox_inventory import action, identity

    monkeypatch.setenv("AGENTOS_SANDBOX_NAMESPACE", "boxes")
    vol = {
        "namespace": "boxes",
        "project": "b" * 32,
        "generation": 0,
        "purpose": "primary",
        "name": "agentos-" + "c" * 32,
        "correlation": "d" * 32,
        "uid": None,
    }
    records = {}
    polls = []

    def respond(r):
        path = r.url.path
        if r.method == "POST":
            import json

            body = json.loads(r.content)
            body["metadata"]["uid"] = "owned"
            records[path + "/" + body["metadata"]["name"]] = body
            return httpx.Response(201, json=body)
        if r.method == "DELETE":
            assert b"owned" in r.content
            records.pop(path)
            return httpx.Response(200, json={})
        if path.endswith("/pods"):
            polls.append(1)
            mounted = {"spec": {"volumes": [{"persistentVolumeClaim": {"claimName": vol["name"]}}]}}
            return httpx.Response(200, json={"items": [mounted] if len(polls) == 1 else []})
        return (
            httpx.Response(200, json=records[path])
            if path in records
            else httpx.Response(404, json={})
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), base_url="https://kube"
    ) as client:
        assert (await action(client, "create", vol))["uid"] == "owned"
        assert identity(vol)["agentos-project"] == vol["project"]
        vol["uid"] = "other"
        with pytest.raises(Problem):
            await action(client, "delete", vol)
        with pytest.raises(Problem):
            await action(client, "verify", vol | {"namespace": "unrelated"})
        vol["uid"] = "owned"
        assert (await action(client, "verify", vol))["uid"] == "owned"
        await action(client, "detached", vol)
        assert len(polls) == 2
        await action(client, "delete", vol)
        assert not records
        with pytest.raises(Problem):
            await action(
                client,
                "attest",
                {
                    "image": os.environ["AGENTOS_SANDBOX_IMAGE"],
                    "ip": "10.96.1.9",
                    "certificate": "0" * 64,
                    "network": "packages",
                },
            )


async def test_cleanup_failure_and_concurrent_reconciliation(active, monkeypatch):
    import asyncio

    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    await engine.execute(Slot("main", "first", "x"), command="ls")
    path = f"/api/tasks/{task['id']}/sandboxes"
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET expires=0")
    await asyncio.gather(*(reconcile(store, provider) for _ in range(3)))
    assert provider.stops == ["id1"] and len(provider.claims) == 1
    (item,) = api.get(path).json()
    params = {
        "action": "delete",
        "project": item["id"],
        "expected_revision": item["revision"],
        "request_id": "delete",
    }
    assert api.post(path, json=params).status_code == 422
    api.post(path, json=params | {"confirmed": True}).raise_for_status()
    original = provider.volume

    async def down(*args):
        raise TimeoutError

    monkeypatch.setattr(provider, "volume", down)
    await reconcile(store, provider)
    assert api.get(path).json()[0]["failure"] == "sandbox_cleanup_pending"
    monkeypatch.setattr(provider, "volume", original)
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET reap_until=0")
    await reconcile(store, provider)
    assert not api.get(path).json() and not provider.claims


async def test_capture_seed_and_independent_storage(active, tmp_path):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_files import file_call
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active

    class SnapshotProvider(Controlled):
        interrupted = False

        async def volume(self, vol, action):
            if vol["purpose"] == "scratch":
                if action == "verify" and vol["name"] not in self.claims:
                    raise Problem(409, "sandbox_volume_missing")
                if action == "delete":
                    self.claims.pop(vol["name"], None)
                    if not self.interrupted:
                        self.interrupted = True
                        raise TimeoutError
                    return vol["uid"]
            return await super().volume(vol, action)

        async def prepare(self, plan, files):
            for name, data in files.items():
                (self.root / name).write_bytes(data)

    provider = SnapshotProvider()
    provider.root = tmp_path / "first"
    provider.root.mkdir()
    proj = Project(store, run)
    run["sandbox_context"] = proj.context()
    await file_call(
        Engine(proj, provider),
        Slot("main", "a", "x"),
        "write_file",
        {"file_path": "/workspace/doc.txt", "content": "saved"},
        {"write_file"},
    )
    url = "/api/tasks/" + task["id"] + "/sandboxes"
    (item,) = api.get(url).json()
    capture = {
        "action": "capture",
        "paths": ["doc.txt"],
        "expected_revision": item["revision"],
        "project": item["id"],
        "request_id": "cap",
    }
    source = api.post(url, json=capture).raise_for_status().json()["capture"]
    await reconcile(store, provider)
    assert api.get(url).json()[0]["failure"] == "sandbox_cleanup_pending"
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET reap_until=0")
    await reconcile(store, provider)
    assert api.get(url).json()[0]["captures"] == [source]
    reviewer = agent(api, "Reviewer", item["profile"])
    api.post(
        "/api/threads/" + task["thread_id"] + "/agents", json={"agent_id": reviewer}
    ).raise_for_status()
    current = api.get(url).json()[0]
    api.post(
        url,
        json={
            "action": "assign",
            "request_id": "assign",
            "agent": reviewer,
            "mode": "dedicated",
            "expected_revision": current["sandbox_revision"],
        },
    ).raise_for_status()
    dest_item = next(s for s in api.get(url).json() if reviewer in s["agents"])
    same = {
        "action": "seed",
        "request_id": "base",
        "baseline": True,
        "project": dest_item["id"],
        "expected_revision": dest_item["revision"],
        "source_revision": source,
    }
    assert api.post(url, json=same | {"baseline": False}).status_code == 409
    api.post(url, json=same).raise_for_status()
    assert next(s for s in api.get(url).json() if reviewer in s["agents"])["baseline"]
    (provider.root / "doc.txt").write_text("changed")
    for idx, baseline in enumerate([True, False]):
        dest = (
            api.post(
                "/api/tasks",
                json={
                    "agent_id": run["agent_id"],
                    "request_id": "copy" + str(idx),
                    "text": "start",
                },
            )
            .raise_for_status()
            .json()
        )
        url = "/api/tasks/" + dest["id"] + "/sandboxes"
        (item,) = api.get(url).json()
        body = {
            "action": "seed",
            "source_revision": source,
            "expected_revision": item["revision"],
            "project": item["id"],
            "request_id": "seed",
            "baseline": baseline,
        }
        api.post(url, json=body).raise_for_status()
        provider.root = tmp_path / str(idx)
        provider.root.mkdir()
        target = store.claim()
        await Engine(Project(store, target), provider).execute(
            Slot("main", "a", "b"), command="true"
        )
        assert (provider.root / "doc.txt").read_text() == "saved"
        with store.connection() as db:
            count = db.execute(
                "SELECT count(*) n FROM sandbox_volumes WHERE project=%s AND purpose='baseline'",
                (item["id"],),
            ).fetchone()["n"]
        assert count == int(baseline)


def test_legacy_roster_owner_assignment(enabled, monkeypatch):
    from agentos import sandbox_projects
    from agentos.sandbox_journal import Project

    store, api = enabled
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    p = allow(api)
    a = agent(api, "Legacy", p)
    t = (
        api.post(
            "/api/tasks",
            json={
                "text": "test",
                "request_id": "old",
                "agent_id": a,
                "sandbox_choices": {a: "none"},
            },
        )
        .raise_for_status()
        .json()
    )
    url = "/api/tasks/" + t["id"] + "/sandboxes"
    with store.connection(True) as db:
        db.execute("DELETE FROM task_agents WHERE task=%s", (t["id"],))
    data = {
        "action": "assign",
        "mode": "dedicated",
        "agent": a,
        "expected_revision": 0,
        "request_id": "add",
    }
    item = api.post(url, json=data).raise_for_status().json()["projects"][0]
    run = store.claim()
    assert Project(store, run | {"sandbox_target": item["id"]}).context()["mode"] == "dedicated"
    assert (
        api.post(
            url,
            json=data
            | {"request_id": "other", "expected_revision": 1, "agent": agent(api, "other", p)},
        ).status_code
        == 404
    )


def test_channel_revocation_during_dispatch(active, tmp_path, monkeypatch):
    from agentos.sandbox_journal import Project, Slot

    store, api, t, run = active
    mapping = tmp_path / "channels.yaml"
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(mapping))
    allowed = "users: {gb2: gh-gb2}\nrepositories:\n  Demo/Billing: {developers: [gb2], testers: [], reviewers: []}\n"
    mapping.write_text(allowed)
    store.add_member("gb2", "test-member-secret")
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
            VALUES ('workspace','github','demo/billing',42,'issue',%s,100)""",
            (t["id"],),
        )
        member = db.execute("SELECT id FROM users WHERE username='gb2'").fetchone()["id"]
        db.execute("UPDATE runs SET initiating_user=%s WHERE id=%s", (member, run["id"]))
    project = Project(store, run | {"initiating_user": member})
    ticket = project.acquire(Slot("main", "channel", "call"), {"command": "hello"})
    project.dispatched(ticket)
    mapping.write_text(allowed.replace("[gb2]", "[]"))
    for fn in [lambda: project.renew(ticket), lambda: project.finish(ticket, {}), project.context]:
        with pytest.raises(Problem, match="channel_access_revoked"):
            fn()
    project.lost(ticket)
    mapping.write_text(allowed)
    assert project.context()["reason"] == "sandbox_quarantined"
    assert api.get("/api/tasks/" + t["id"] + "/sandboxes").json()[0]["incident"] == ticket.id


async def test_recover_same_primary_only(active):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    await engine.execute(Slot("main", "a", "a"), command="init")
    name, key = next(iter(provider.claims.items()))
    provider.claims[name] = "replacement"
    with pytest.raises(Problem, match="sandbox_volume_missing"):
        await engine.execute(Slot("main", "a", "b"), command="denied")
    await reconcile(store, provider)
    assert engine.project.context()["reason"] == "sandbox_volume_missing"
    assert provider.claims[name] == "replacement" and provider.creates == 1
    provider.claims[name] = key
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET reap_until=NULL")
    await reconcile(store, provider)
    assert "reason" not in engine.project.context()
    result = await engine.execute(Slot("main", "a", "c"), command="again")
    assert result["generation"] == 2 and provider.executions == ["init", "again"]


async def test_provider_delayed_termination():
    from agentos.sandbox_engine import terminate

    class Delayed(Controlled):
        async def find(self, plan):
            if self.stops and not self.delay:
                self.delay = True
                return self.stops[-1]
            return await super().find(plan)

    provider = Delayed()
    plan = {"correlation": "sandbox"}
    await provider.start(plan)
    await terminate(provider, plan)
    assert provider.stops == ["id1"] and not provider.records


async def test_shared_worker_handoff(enabled, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply

    from agentos import sandbox_projects, sandbox_provider
    from agentos.runtime import ChatModel, Worker

    store, api = enabled

    class Service(Controlled):
        renewals = 0

        async def renew(self, plan):
            await super().renew(plan)
            self.renewals += 1

        async def command(self, plan, command, cwd, timeout, background):
            self.executions.append((plan["provider_id"], command, background))
            return {
                "exit_code": 0,
                "stdout": "HANDOFF-42",
                "stderr": "",
                "background": background,
                "truncated": False,
            }

    fake = Service()
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    monkeypatch.setattr(sandbox_provider, "OpenSandbox", lambda: fake)
    profile = allow(api)
    a, b = agent(api, "Developer", profile), agent(api, "Tester", profile)
    t = (
        api.post(
            "/api/tasks",
            json={
                "agent_id": a,
                "text": "handoff",
                "request_id": "begin",
                "sandbox_choices": {a: "shared"},
                "confirm_shared": True,
            },
        )
        .raise_for_status()
        .json()
    )
    api.post("/api/threads/" + t["thread_id"] + "/agents", json={"agent_id": b}).raise_for_status()
    url = "/api/tasks/" + t["id"] + "/sandboxes"
    item = api.get(url).json()[0]
    api.post(
        url,
        json={
            "action": "assign",
            "expected_revision": item["sandbox_revision"],
            "agent": b,
            "mode": "shared",
            "confirmed": True,
            "request_id": "attach",
        },
    ).raise_for_status()
    seen = []
    scripted = [
        instruction("execute", {"command": "serve", "background": True}, "serve"),
        instruction(
            "mention_agent",
            {
                "handles": ["tester"],
                "prompt": "Check local marker",
                "mode": "parallel",
                "wait": True,
            },
            "consult",
        ),
        instruction("execute", {"command": "read"}, "test"),
        {"content": "HANDOFF-42"},
        {"content": "Complete."},
    ]

    def model(req):
        seen.append(json.loads(req.content))
        return reply(scripted.pop(0))

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        with store.connection() as db:
            assert (
                db.execute("SELECT state FROM runs ORDER BY seq LIMIT 1").fetchone()["state"]
                == "awaiting_children"
            )
            assert not db.execute(
                "SELECT 1 FROM sandbox_workspaces WHERE holder IS NOT NULL"
            ).fetchone()
        assert fake.renewals == 2
        assert await worker.once()
        assert await worker.once()
    assert fake.executions == [("id1", "serve", True), ("id1", "read", False)]
    assert "HANDOFF-42" in str(seen[-1]["messages"])
    assert "handle" in str(seen[1]["messages"][-1])


async def test_worker_project_native_media(enabled, tmp_path, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply
    from test_media_policy import connect
    from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes

    from agentos import sandbox_projects, sandbox_provider
    from agentos.runtime import ChatModel, Worker

    store, api = enabled
    fake = Controlled()
    fake.root = tmp_path
    (tmp_path / "test.png").write_bytes(_make_png_bytes())
    (tmp_path / "test.pdf").write_bytes(_make_pdf_bytes())
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    monkeypatch.setattr(sandbox_provider, "OpenSandbox", lambda: fake)
    cid = connect(api, "native", ["image", "pdf"]).raise_for_status().json()["id"]
    aid = (
        api.post(
            "/api/agents",
            json={
                "name": "Renderer",
                "model_connection": cid,
                "instructions": "Inspect",
                "sandbox_profile": allow(api),
            },
        )
        .raise_for_status()
        .json()["id"]
    )
    api.post(
        "/api/tasks", json={"agent_id": aid, "text": "review", "request_id": "media"}
    ).raise_for_status()
    seen = []

    def model(req):
        seen.append(json.loads(req.content))
        if len(seen) < 3:
            ext = ["png", "pdf"][len(seen) - 1]
            return reply(instruction("read_file", {"file_path": "/workspace/test." + ext}, ext))
        return reply({"content": "Done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    assert len(seen) == 3
    assert "data:image/png;base64" in str(seen[1]["messages"])
    assert "data:application/pdf;base64" in str(seen[2]["messages"])
    with store.connection() as db:
        assert "base64" not in str(db.execute("SELECT * FROM tool_calls").fetchall())


def test_fixture_clock_and_ownership(active, tmp_path):
    from acceptance_sandbox import advance

    store, api, t, run = active
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET expires=1000")
    key = run["sandbox_target"]
    with pytest.raises(ValueError):
        advance(store, {"project": "foreign", "seconds": 901})
    advance(store, {"project": key, "seconds": 901})
    assert api.get("/api/tasks/" + t["id"] + "/sandboxes").json()[0]["expires"] == 99


@pytest.mark.parametrize("permission", [True, False])
async def test_project_overwrite_and_create_only(active, tmp_path, permission):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    fake = Controlled()
    fake.root = tmp_path
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    allowed = {"write_file", "apply_patch"}
    args = {"file_path": "/workspace/test.txt", "content": "one"}
    await file_call(eng, Slot("main", "a", "1"), "write_file", args, allowed)
    with pytest.raises(Problem, match="sandbox_input_collision"):
        await file_call(
            eng,
            Slot("main", "a", "2"),
            "apply_patch",
            {"operations": [{"op": "add", "path": args["file_path"], "content": "duplicate"}]},
            allowed,
        )
    args["content"] = "two"
    if permission:
        await file_call(eng, Slot("main", "a", "3"), "write_file", args, allowed | {"edit_file"})
    else:
        with pytest.raises(Problem, match="access_denied"):
            await file_call(eng, Slot("main", "a", "3"), "write_file", args, allowed)
    assert (tmp_path / "test.txt").read_text() == ("two" if permission else "one")
    assert eng.project.context().get("shell_root") == "/workspace"


async def test_absolute_and_recursive_glob(active, tmp_path):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call, routed
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    fake = Controlled()
    fake.root = tmp_path
    (tmp_path / "one.txt").touch()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    for i, args in enumerate(
        [{"pattern": "/workspace/*.txt"}, {"pattern": "**/*.txt", "path": "/workspace"}]
    ):
        assert routed("/workspace", "glob", args)
        result = await file_call(eng, Slot("main", "g", str(i)), "glob", args, {"glob"})
        assert "one.txt" in result["text"]


def test_grep_cumulative_budget(tmp_path):
    from agentos.sandbox_io import LIMIT, process

    for i in range(5):
        (tmp_path / str(i)).touch()
    # Follow the directory's actual iteration order on this filesystem.
    oversize, *logs, tail = tmp_path.iterdir()
    oversize.write_bytes(b"x" * (LIMIT + 1))
    for log in logs:
        log.write_bytes(b"a" * (4 * 1024 * 1024))
    tail.write_text("needle")
    result = process(tmp_path, {"op": "grep", "path": "", "pattern": "needle"})
    assert result["truncated"] and result["skipped"] == 1 and not result["text"]


async def test_adopt_after_delayed_discovery(active):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    class Delayed(Controlled):
        unavailable = True

        async def find(self, plan):
            if self.creates and self.unavailable:
                raise TimeoutError
            return await super().find(plan)

    store, _, _, run = active
    fake = Delayed()
    fake.drop = True
    eng = Engine(Project(store, run), fake)
    slot = Slot("main", "a", "1")
    for _ in range(2):
        with pytest.raises(Problem, match="sandbox_unavailable"):
            await eng.execute(slot, command="only once")
        await reconcile(store, fake)
    fake.unavailable = False
    await eng.execute(slot, command="only once")
    assert fake.creates == 1 and fake.executions == ["only once"] and not fake.stops


def seed_fixture(active, baseline):
    import base64
    import hashlib

    from agentos.db import jsonb

    store, api, task, run = active
    source = (
        api.post(
            "/api/tasks",
            json={"agent_id": run["agent_id"], "request_id": "source", "text": "draft"},
        )
        .raise_for_status()
        .json()
    )
    with store.connection(True) as db:
        project = db.execute(
            "SELECT id FROM sandbox_workspaces WHERE task=%s", (source["id"],)
        ).fetchone()["id"]
        manifest = {
            "files": {
                "public.txt": {
                    "data": base64.b64encode(b"REV-A").decode(),
                    "sha256": hashlib.sha256(b"REV-A").hexdigest(),
                }
            }
        }
        db.execute(
            "INSERT INTO sandbox_revisions VALUES('rev-a',%s,1,%s,%s,1)",
            (project, run["author"], jsonb(manifest)),
        )
        db.execute(
            "INSERT INTO sandbox_captures VALUES('rev-a',%s,%s,'[]',0,'ready',1)",
            (project, run["author"]),
        )
    url = "/api/tasks/" + task["id"] + "/sandboxes"
    (item,) = api.get(url).json()
    api.post(
        url,
        json={
            "action": "seed",
            "source_revision": "rev-a",
            "expected_revision": item["revision"],
            "project": item["id"],
            "request_id": "seed",
            "baseline": baseline,
        },
    ).raise_for_status()
    return source["id"]


@pytest.mark.parametrize("baseline", [True, False])
async def test_seed_rechecks_source_access(active, baseline, monkeypatch):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_journal import Project, Slot

    source = seed_fixture(active, baseline)
    store, _, _, run = active
    check = store.can_access_task
    monkeypatch.setattr(
        store,
        "can_access_task",
        lambda ws, user, task, **kw: task != source and check(ws, user, task, **kw),
    )
    fake = Controlled()
    with pytest.raises(Problem, match="sandbox_invalid_seed"):
        await Engine(Project(store, run), fake).execute(Slot("main", "a", "1"), command="read")
    assert not fake.claims and not fake.creates


async def test_baseline_routes_and_prepare_retry(active, tmp_path):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call, routed
    from agentos.sandbox_io import process
    from agentos.sandbox_journal import Project, Slot

    class Preparing(Controlled):
        attempts = 0

        async def prepare(self, plan, files):
            self.attempts += 1
            if self.attempts == 1:
                raise TimeoutError
            for path, data in files.items():
                (tmp_path / path).write_bytes(data)

        async def files(self, plan, query):
            assert query.get("baseline")
            return process(tmp_path, query)

    seed_fixture(active, True)
    store, _, _, run = active
    fake = Preparing()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    with pytest.raises(Problem, match="sandbox_unavailable"):
        await eng.execute(Slot("main", "a", "init"), command="ready")
    await eng.execute(Slot("main", "a", "init"), command="ready")
    assert fake.attempts == 2 and fake.creates == 1
    path = "/baseline/public.txt"
    for name, args, expected in [
        ("read_file", {"file_path": path}, "REV-A"),
        ("ls", {"path": "/baseline"}, "public.txt"),
        ("glob", {"pattern": "/baseline/*.txt"}, "public.txt"),
        ("grep", {"path": "/baseline", "pattern": "REV"}, "REV-A"),
    ]:
        assert routed("/workspace", name, args)
        result = await file_call(eng, Slot("main", "b", name), name, args, {name})
        assert expected in result["text"]
    for name in ["write_file", "edit_file", "delete", "apply_patch"]:
        args = (
            {"operations": [{"op": "delete", "path": path}]}
            if name == "apply_patch"
            else {"file_path": path, "content": "erase"}
        )
        assert routed("/workspace", name, args)
        with pytest.raises(Problem, match="access_denied"):
            await file_call(eng, Slot("main", "c", name), name, args, {name, "delete"})
    assert (tmp_path / "public.txt").read_text() == "REV-A"


async def test_atomic_fork_transport_and_retry(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from agentos import sandbox_io
    from agentos.sandbox_provider import OpenSandbox

    class Transport(OpenSandbox):
        @asynccontextmanager
        async def session(self, plan):
            async def write(path, data, mode):
                name = Path(path).name
                if name == "two":
                    raise OSError
                (tmp_path / name).write_bytes(data)

            yield SimpleNamespace(files=SimpleNamespace(write_file=write))

        async def start(self, plan):
            return "preparer"

        async def stop(self, plan):
            pass

        async def volume(self, vol, action):
            return "v"

        async def find(self, plan):
            return None

        async def files(self, plan, query):
            return sandbox_io.process(tmp_path, query)

    provider = Transport()
    plan = {"volumes": [{"purpose": "primary", "name": "vol"}]}
    files = {"one": b"A", "two": b"B"}
    put = sandbox_io.put

    def fail(fd, name, data, restore=False):
        if name == "two" and not restore:
            raise OSError
        put(fd, name, data, restore)

    with monkeypatch.context() as patch:
        patch.setattr(sandbox_io, "put", fail)
        with pytest.raises((OSError, Problem)):
            await provider.prepare(plan.copy(), files)
    assert not list(tmp_path.iterdir())
    await provider.prepare(plan.copy(), files)
    await provider.prepare(plan.copy(), files)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == files


async def test_stopped_incident_confirmed_delete(active):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    fake = Controlled()
    proj = Project(store, run)
    await Engine(proj, fake).execute(Slot("main", "a", "start"), command="hello")
    ticket = proj.acquire(Slot("main", "a", "lost"), {"command": "sleep"})
    proj.dispatched(ticket)
    proj.lost(ticket)
    url = "/api/tasks/" + task["id"] + "/sandboxes"

    def delete(confirmed):
        (s,) = api.get(url).json()
        return api.post(
            url,
            json={
                "action": "delete",
                "project": s["id"],
                "expected_revision": s["revision"],
                "request_id": "delete",
                "confirmed": confirmed,
            },
        )

    assert delete(True).status_code == 409
    await reconcile(store, fake)
    assert delete(False).status_code == 422
    delete(True).raise_for_status()
    await reconcile(store, fake)
    assert api.get(url).json() == [] and not fake.claims


@pytest.fixture
def workers(enabled, monkeypatch, tmp_path):
    import json
    from contextlib import asynccontextmanager

    import httpx
    from test_deep_worker import reply

    from agentos import sandbox_projects, sandbox_provider
    from agentos.runtime import ChatModel, Worker

    store, api = enabled
    fake = Controlled()
    fake.root = tmp_path
    fake.capable = True
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: fake.capable)
    monkeypatch.setattr(sandbox_provider, "OpenSandbox", lambda: fake)
    messages = []
    script = []

    def respond(req):
        messages.append(json.loads(req.content))
        step = script.pop(0)
        return reply(step() if callable(step) else step)

    @asynccontextmanager
    async def factory():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            yield Worker(store, ChatModel(http), None)

    return store, api, fake, factory, script, messages


def start_thread(api, *, peer=True, shared=False, grant=True):
    p = allow(api) if grant else None
    a = agent(api, "Developer", p)
    choices = {"sandbox_choices": {a: "shared"}, "confirm_shared": True} if shared else {}
    t = (
        api.post(
            "/api/tasks", json={"agent_id": a, "request_id": "init", "text": "Start", **choices}
        )
        .raise_for_status()
        .json()
    )
    if peer:
        b = agent(api, "Tester", p)
        invite(api, t, b, "shared" if shared else "dedicated").raise_for_status()
    return t, a


def invite(api, t, aid, mode="shared"):
    api.post(
        "/api/threads/" + t["thread_id"] + "/agents", json={"agent_id": aid}
    ).raise_for_status()
    url = "/api/tasks/" + t["id"] + "/sandboxes"
    return api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": mode,
            "request_id": aid,
            "confirmed": True,
            "expected_revision": api.get(url).json()[0]["sandbox_revision"],
        },
    )


@pytest.mark.parametrize("reroute", [True, False])
async def test_router_admits_bound_sandbox(workers, reroute):
    from test_deep_worker import instruction

    store, api, fake, factory, script, seen = workers
    t, aid = start_thread(api)
    script.extend(
        [
            {"content": "Ready."},
            {"content": aid},
            instruction("execute", {"command": "test"}, "test"),
            instruction("write_file", {"file_path": "/workspace/a.txt", "content": "OK"}, "write"),
            {"content": "Done."},
        ]
    )
    async with factory() as worker:
        assert await worker.once()
        api.post(
            "/api/threads/" + t["thread_id"] + "/messages",
            json={"text": "Follow up", "request_id": "follow"},
        ).raise_for_status()
        fake.capable = not reroute
        assert await worker.once()
        with store.connection() as db:
            r = db.execute("SELECT * FROM runs WHERE request_id='follow'").fetchone()
            assert r["agent_id"] == aid and r["sandbox_target"]
            if reroute:
                assert r["state"] == "queued" and not r["lease"] and r["attempts"] == 0
        if reroute:
            assert len(seen) == 2 and not await worker.once()
            fake.capable = True
            assert await worker.once()
        assert "execute" in {tool["function"]["name"] for tool in seen[2]["tools"]}
        assert fake.executions == ["test"] and (fake.root / "a.txt").read_text() == "OK"


@pytest.mark.parametrize("state", ["quarantined", "missing", "paused"])
async def test_blocked_forged_execute_recovers(workers, state):
    from test_deep_worker import instruction

    store, api, fake, factory, script, seen = workers
    start_thread(api, peer=False)
    with store.connection(True) as db:
        if state == "paused":
            db.execute("UPDATE sandbox_profiles SET enabled=false")
        else:
            db.execute("UPDATE sandbox_workspaces SET state=%s", (state,))

    def recover():
        with store.connection(True) as db:
            db.execute("UPDATE sandbox_workspaces SET state='idle'")
            db.execute("UPDATE sandbox_profiles SET enabled=true")
        return instruction("context_info", {}, "check")

    script.extend(
        [
            instruction("execute", {"command": "secret-test"}, "stale"),
            recover,
            {"content": "Recovered."},
        ]
    )
    async with factory() as worker:
        assert await worker.once()
    assert "execute" not in {t["function"]["name"] for t in seen[0]["tools"]}
    reason = {
        "quarantined": "sandbox_quarantined",
        "missing": "sandbox_volume_missing",
        "paused": "sandbox_unavailable",
    }[state]
    assert len(seen) == 3 and reason in str(seen[1]["messages"][-1])
    assert "execute" in {t["function"]["name"] for t in seen[-1]["tools"]}
    assert not fake.creates
    with store.connection() as db:
        assert db.execute("SELECT state FROM runs").fetchone()["state"] == "completed"
        rec = db.execute("SELECT * FROM tool_calls WHERE name='execute'").fetchone()
        assert rec and reason in str(rec) and "secret-test" not in str(rec)


@pytest.mark.parametrize("revoked", [True, False])
async def test_unassigned_context_and_private_path(workers, revoked):
    from test_deep_worker import instruction

    store, api, fake, factory, script, seen = workers
    start_thread(api, peer=False, grant=revoked)

    def change():
        if revoked:
            with store.connection(True) as db:
                db.execute("UPDATE sandbox_profiles SET revoked=true, enabled=false")
        return instruction("context_info", {}, "info")

    script.extend(
        [
            change,
            instruction(
                "write_file", {"file_path": "/workspace/legacy.txt", "content": "LEGACY"}, "write"
            ),
            instruction("read_file", {"file_path": "/workspace/legacy.txt"}, "read"),
            {"content": "Private."},
        ]
    )
    async with factory() as worker:
        assert await worker.once()
    assert '"sandbox"' not in str(seen[1]["messages"][-1])
    assert "LEGACY" in str(seen[3]["messages"][-1]) and not fake.creates


@pytest.mark.parametrize(
    "ext,before",
    [("csv", False), ("png", True), ("pdf", True), ("png", False), ("pdf", False), ("png", "lost")],
)
async def test_common_input_membership(workers, ext, before):
    from test_media_policy import connect
    from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes

    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import remember
    from agentos.sandbox_journal import Project, Slot

    store, api, fake, *_ = workers
    p = allow(api)
    native = connect(api, "native", ["image", "pdf"]).raise_for_status().json()["id"]
    a = (
        api.post(
            "/api/agents",
            json={
                "name": "Developer",
                "instructions": "Inspect",
                "model_connection": native,
                "sandbox_profile": p,
            },
        )
        .raise_for_status()
        .json()["id"]
    )
    b = agent(api, "Tester", p)
    raw = {"csv": b"name,value\nA,1\n", "png": _make_png_bytes(), "pdf": _make_pdf_bytes()}[ext]
    mime = {"csv": "text/csv", "png": "image/png", "pdf": "application/pdf"}[ext]
    fid = (
        api.post("/api/uploads?name=test." + ext, content=raw, headers={"Content-Type": mime})
        .raise_for_status()
        .json()["id"]
    )
    t = (
        api.post(
            "/api/tasks",
            json={
                "agent_id": a,
                "request_id": "start",
                "text": "Read",
                "sandbox_choices": {a: "shared"},
                "confirm_shared": True,
                "attachment_ids": [fid],
            },
        )
        .raise_for_status()
        .json()
    )
    if before is True:
        invite(api, t, b).raise_for_status()
    run = store.claim()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    run["sandbox_roots"] = ["/attachments", "/generated", "/shared"]
    source = f"/attachments/{fid}/source.{ext}"
    remember(store, run, "main", source)
    op = eng.execute(
        Slot("main", "first", "stage"), inputs=[{"source": source, "destination": "copy." + ext}]
    )
    if before == "lost":

        async def lose(plan, query):
            from agentos.sandbox_io import process

            assert process(fake.root, query)["ok"]
            raise TimeoutError

        fake.files = lose
        with pytest.raises(Problem, match="tool_outcome_unknown"):
            await op
        with store.connection() as db:
            assert (
                db.execute("SELECT sources FROM sandbox_workspaces").fetchone()["sources"][0][
                    "modality"
                ]
                == "image"
            )
    elif before:
        with pytest.raises(Problem, match="sandbox_input_denied"):
            await op
        assert not (fake.root / "inputs").exists()
    else:
        await op
        response = invite(api, t, b)
        if ext == "csv":
            response.raise_for_status()
        else:
            assert response.status_code == 422 and "sandbox_incompatible" in response.text
            url = "/api/tasks/" + t["id"] + "/sandboxes"
            api.post(
                url,
                json={
                    "action": "assign",
                    "mode": "dedicated",
                    "agent": b,
                    "request_id": "dedicated",
                    "expected_revision": api.get(url).json()[0]["sandbox_revision"],
                },
            ).raise_for_status()


async def test_staged_shared_read_survives_takeover(active, tmp_path):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import remember
    from agentos.sandbox_journal import Project, Slot
    from agentos.shared_store import SharedThreadBackend

    store, _, _, run = active
    provider = Controlled()
    provider.root = tmp_path
    engine = Engine(Project(store, run), provider)
    run["sandbox_context"] = engine.project.context()
    run["sandbox_roots"] = ["/attachments", "/generated", "/shared"]
    backend = SharedThreadBackend(store=store, run=run)
    assert not backend.write("/summary.md", "total 18").error
    backend.read("/summary.md")
    remember(store, run, "main", "/shared/summary.md")
    await engine.execute(
        Slot("main", "a", "stage"),
        inputs=[{"source": "/shared/summary.md", "destination": "copy.md"}],
    )
    peer = SharedThreadBackend(store=store, run=run)
    assert not peer.edit("/summary.md", "total 18", "total 18 reviewed").error
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (run["id"],))
    resumed = store.claim()
    assert resumed["id"] == run["id"]
    fresh = SharedThreadBackend(store=store, run=resumed)
    assert "shared_file_conflict" in str(
        fresh.edit("/summary.md", "total 18", "total 18 checked").error
    )
    with pytest.raises(Problem, match="shared_file_conflict"):
        fresh.apply_shared_batch(
            [
                {
                    "op": "update",
                    "rel_path": "/summary.md",
                    "hunks": [{"old_text": "total 18", "new_text": "total 18 checked"}],
                }
            ]
        )
    assert fresh.read_text_with_revision("/summary.md") == ("total 18 reviewed", 2)
    assert (tmp_path / "inputs/copy.md").read_text() == "total 18"
    fresh.read("/summary.md")
    assert not fresh.edit("/summary.md", "reviewed", "reviewed and checked").error
    assert fresh.read_text_with_revision("/summary.md") == ("total 18 reviewed and checked", 3)


async def test_worker_read_checkpoints_revision(workers):
    from test_deep_worker import instruction

    from agentos.shared_store import SharedThreadBackend

    store, api, _fake, factory, script, seen = workers

    t, _ = start_thread(api)
    initial = store.claim()
    assert not SharedThreadBackend(store=store, run=initial).write("/status.md", "start").error
    store.finish(initial, "completed", "Ready.")
    api.post(
        "/api/threads/" + t["thread_id"] + "/messages",
        json={"text": "@developer check", "request_id": "check"},
    ).raise_for_status()
    saved = []

    def observe():
        with store.connection() as db:
            saved.append(
                db.execute(
                    "SELECT active_checkpoint_ref FROM runs WHERE state='running'"
                ).fetchone()["active_checkpoint_ref"]
            )
        return {"content": "Done."}

    script.extend([instruction("read_file", {"file_path": "/shared/status.md"}, "read"), observe])
    async with factory() as worker:
        assert await worker.once()
    assert len(seen) == 2 and saved[0] and saved[0]["shared_revisions"]["/status.md"] == 1
    api.post(
        "/api/threads/" + t["thread_id"] + "/messages",
        json={"text": "@developer revise", "request_id": "revise"},
    ).raise_for_status()
    assert (
        SharedThreadBackend(store=store, run=store.claim()).last_seen_revisions["/status.md"] == 1
    )


@pytest.mark.parametrize(
    "when", ["start", "command", "file", "delivery", "parked", "renew", "consent", "reaper"]
)
async def test_channel_worker_revoked(workers, monkeypatch, when):
    from test_deep_worker import instruction

    from agentos.channels import reconcile_revoked_channel_waits
    from agentos.sandbox_engine import reconcile

    store, api, fake, factory, script, seen = workers
    t, _ = start_thread(api, shared=True)
    mapping = fake.root / "channel.yaml"
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(mapping))
    original = "users: {gb2: gh-gb2}\nrepositories:\n  Demo/Billing: {developers: [gb2], testers: [], reviewers: []}\n"
    mapping.write_text(original)
    store.add_member("gb2", "test-member-secret")
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
            VALUES ('workspace','github','demo/billing',42,'issue',%s,100)""",
            (t["id"],),
        )
        db.execute("UPDATE runs SET initiating_user=(SELECT id FROM users WHERE username='gb2')")

    def revoke():
        mapping.write_text(original.replace("[gb2]", "[]"))
        return {"content": "Late message"}

    if when in ("renew", "consent", "reaper"):
        from agentos.sandbox_engine import Engine
        from agentos.sandbox_journal import Project, Slot

        run = store.claim()
        await Engine(Project(store, run), fake).execute(
            Slot("main", "a", "serve"), command="serve", background=True
        )
        if when == "consent":
            with store.connection(True) as db:
                db.execute("""INSERT INTO mcp_servers (id,ws,name,url,auth,deleted)
                    VALUES ('srv','workspace','Consent','https://example.test/mcp','oauth',FALSE)""")
                db.execute(
                    "UPDATE runs SET state='waiting',question_id='consent',lease=NULL,lease_until=NULL"
                )
                db.execute(
                    """INSERT INTO thread_checkpoints(task,agent_id,checkpoint_ref,input_seq,interrupt_id,question_id,pending_questions)
                    VALUES(%s,%s,'{"lease":"l","checkpoint_id":"id"}',1,'interrupt','consent',
                    '[{"question_id":"consent","interrupt_id":"interrupt","text":"Authorize","mcp_server":"srv"}]')""",
                    (run["task"], run["agent_id"]),
                )
                db.execute(
                    """INSERT INTO mcp_waits(question,task,server,member,invalidated,agent_id,run)
                    VALUES('consent',%s,'srv',%s,FALSE,%s,%s)""",
                    (run["task"], run["initiating_user"], run["agent_id"], run["id"]),
                )
        revoke()
        if when == "consent":
            assert reconcile_revoked_channel_waits(store)
        elif when == "reaper":
            await reconcile(store, fake)
            with store.connection() as db:
                assert db.execute("SELECT fence FROM sandbox_workspaces").fetchone()["fence"] >= 2
            assert not fake.records
            return
        else:
            assert not store.renew(run)
    if when == "start":
        revoke()
    if when == "command":

        async def revoked(*_):
            revoke()
            return {"stdout": "late", "exit_code": 0}

        fake.command = revoked

    def second():
        if when == "file":
            revoke()
            return instruction("read_file", {"file_path": "/workspace/x.txt"}, "read")
        if when == "delivery":
            return revoke()
        if when == "parked":
            return instruction(
                "mention_agent",
                {"handles": ["tester"], "prompt": "Review", "mode": "parallel", "wait": True},
                "mention",
            )
        return {"content": "Late message"}

    script.extend(
        [
            instruction("execute", {"command": "serve", "background": True}, "serve"),
            second,
            {"content": "Late message"},
        ]
    )
    if when not in ("renew", "consent"):
        async with factory() as worker:
            assert await worker.once()
    if when == "parked":
        with store.connection() as db:
            assert (
                db.execute("SELECT state FROM runs ORDER BY seq LIMIT 1").fetchone()["state"]
                == "awaiting_children"
            )
        revoke()
        assert reconcile_revoked_channel_waits(store)
    with store.connection() as db:
        row = db.execute("SELECT state,error_code FROM runs ORDER BY seq LIMIT 1").fetchone()
        assert (
            row["state"] in ("failed", "cancelled")
            and row["error_code"] == "channel_access_revoked"
        )
        assert not db.execute("SELECT 1 FROM messages WHERE role='assistant'").fetchone()
        if when != "start":
            project = db.execute("SELECT * FROM sandbox_workspaces").fetchone()
            assert project["state"] in ("stopping", "quarantined") and project["fence"] >= 2
            assert not project["holder"]
            if when == "command":
                assert project["state"] == "quarantined" and len(seen) == 1
    await reconcile(store, fake)
    assert not fake.records
    mapping.write_text(original)
    async with factory() as worker:
        assert not await worker.once()


async def test_fixture_separates_baseline(tmp_path):
    from acceptance_sandbox import Fixture

    fixture = Fixture(tmp_path)
    plan = {"project": "sample", "volumes": [{"purpose": "baseline"}]}
    await fixture.prepare(plan, {"file.txt": b"A"})
    q = {"op": "read", "path": "file.txt"}
    assert (await fixture.files(plan, q))["error"] == "file_not_found"
    assert (await fixture.files(plan, q | {"baseline": True}))["data"] == "QQ=="


async def test_stale_execute_after_opt_out(workers):
    from test_deep_worker import instruction

    _store, api, fake, factory, script, seen = workers
    aid = agent(api, "Runner", allow(api))
    api.post(
        "/api/tasks",
        json={
            "text": "Test",
            "agent_id": aid,
            "request_id": "opt-out",
            "sandbox_choices": {aid: "none"},
        },
    ).raise_for_status()
    script.extend(
        [instruction("execute", {"command": "secret-test"}, "stale"), {"content": "Denied."}]
    )
    async with factory() as worker:
        assert await worker.once()
    assert "execute" not in {t["function"]["name"] for t in seen[0]["tools"]}
    assert len(seen) == 2 and "access_denied" in str(seen[1]["messages"][-1])
    assert not fake.creates


async def test_interrupted_skill_allocation_reconciles(active):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, api, _, run = active
    blob = pptx_package()
    digest = api.post("/api/skills/preview", content=blob).raise_for_status().json()["digest"]
    api.post("/api/skills/publish?digest=" + digest, content=blob).raise_for_status()
    with store.connection(True) as db:
        db.execute(
            "UPDATE sandbox_workspaces SET skills=(SELECT jsonb_agg(id) FROM skill_releases WHERE name='pptx')"
        )
    prepared = []

    class Skills(Controlled):
        async def prepare(self, plan, files):
            assert "pptx/SKILL.md" in files
            prepared.append(plan["correlation"])

    fake = Skills()
    eng = Engine(Project(store, run), fake)
    slot = Slot("main", "first", "allocate")
    ticket = eng.project.acquire(slot, {"command": "never dispatched"})
    plan = eng.plan(ticket)
    skill = next(v for v in plan["volumes"] if v["purpose"] == "skills")
    skill["uid"] = await fake.volume(skill, "create")
    eng.mark(ticket, "allocated", skill)
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET deadline=0")
    await reconcile(store, fake)
    await eng.execute(Slot("main", "other", "retry"), command="retry")
    assert prepared == [skill["correlation"]] and fake.creates == 1


@pytest.mark.parametrize(
    "tool,child,when",
    [
        ("execute", False, "next_model"),
        ("execute", False, "after_graph"),
        ("execute", False, "before_receipt"),
        ("write_file", False, "before_receipt"),
        ("execute", False, "after_receipt"),
        ("export_file", False, "after_receipt"),
        ("export_file", False, "next_model"),
        ("export_file", False, "before_receipt"),
        ("execute", True, "next_model"),
        ("write_file", True, "before_receipt"),
    ],
)
async def test_worker_takeover_preserves_sandbox_slot(workers, monkeypatch, tool, child, when):
    from test_deep_worker import instruction

    from agentos.sandbox_journal import Project

    store, api, fake, factory, script, seen = workers
    start_thread(api, peer=False)
    marker = fake.root / "counter.txt"
    if tool == "export_file":
        marker.write_text("once\n")

    async def append(plan, command, cwd, timeout, background):
        fake.executions.append(command)
        with marker.open("a") as f:
            f.write("once\n")
        return {"exit_code": 0, "stdout": "saved", "stderr": "", "truncated": False}

    fake.command = append
    path = "/workspace/counter.txt"
    args = {
        "execute": {"command": "printf 'once\\n' >> counter.txt"},
        "write_file": {"file_path": path, "content": "once\n"},
        "export_file": {"path": path},
    }[tool]

    def action():
        return instruction(tool, args, "write-once")

    def delegate():
        return instruction(
            "task",
            {"description": "Produce the marker file", "subagent_type": "general-purpose"},
            "helper",
        )

    if child:
        script.append(delegate)
    script.append(action)

    def expire():
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
        return {"content": "Expired."}

    with monkeypatch.context() as patch:
        if when == "next_model":
            script.append(expire)
        elif when == "before_receipt":
            finish = Project.finish

            def interrupt(project, *args, **kwargs):
                finish(project, *args, **kwargs)
                expire()

            patch.setattr(Project, "finish", interrupt)
        elif when == "after_receipt":
            receipt = store.tool_call

            def after_receipt(*args, **kwargs):
                result = receipt(*args, **kwargs)
                if args[1] == tool:
                    expire()
                return result

            patch.setattr(store, "tool_call", after_receipt)
        else:
            script.append({"content": "Already finished."})
            patch.setattr(store, "finish", lambda *args, **kwargs: expire())
        async with factory() as worker:
            assert await worker.once()
    with store.connection() as db:
        r = db.execute("SELECT * FROM runs").fetchone()
        assert r["state"] == "running" and r["lease_until"] == 0
        first = db.execute("SELECT * FROM sandbox_operations").fetchone()
        assert first and first["state"] == "completed"
        assert first["scope"] == ("helper" if child else "main")

    def respond():
        if any(msg.get("role") == "tool" for msg in seen[-1]["messages"]):
            return {"content": "Resumed."}
        return action()

    script.extend([respond, respond, respond])
    async with factory() as worker:
        assert await worker.once()
    with store.connection() as db:
        state = db.execute("SELECT state,error_code FROM runs").fetchone()
        assert state["state"] == "completed", state
        assert marker.read_text() == "once\n" and len(fake.executions) == int(tool == "execute")
        assert db.execute("SELECT count(*) n FROM thread_files WHERE role='export'").fetchone()[
            "n"
        ] == int(tool == "export_file")
        assert db.execute("SELECT count(*) n FROM sandbox_operations").fetchone()["n"] == 1
        receipts = db.execute(
            "SELECT model_turn,call_id,status FROM tool_calls WHERE name=%s", (tool,)
        ).fetchall()
        assert receipts == [
            {"model_turn": first["turn"], "call_id": first["call"], "status": "completed"}
        ]
        assert r["active_checkpoint_ref"] and r["active_checkpoint_ref"]["lease"] == r["lease"]
        if when == "after_graph":
            assert (
                db.execute("SELECT text FROM messages WHERE role='assistant'").fetchone()["text"]
                == "Already finished."
            )


@pytest.mark.parametrize("tool", ["execute", "write_file", "export_file", "read_file"])
async def test_sandbox_rerun_guard_without_checkpoint(active, tmp_path, tool):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call
    from agentos.sandbox_journal import Project, Slot

    store, api, t, run = active
    fake = Controlled()
    fake.root = tmp_path
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    slot = Slot("main", "turn", "once")
    path = "/workspace/marker.txt"
    if tool == "execute":
        await eng.execute(slot, command="append")
    else:
        (tmp_path / "marker.txt").write_text("old")
        args = {
            "write_file": {"file_path": path, "content": "changed"},
            "export_file": {"path": path},
            "read_file": {"file_path": path},
        }[tool]
        await file_call(eng, slot, tool, args, {tool, "read_file", "edit_file"})
    store.finish(run, "failed", "run_failed")
    with store.connection() as db:
        assert not store._rerun_blocked_by_writes(
            db, t["id"], run["id"], "run_failed", {"checkpoint_id": "ok"}
        )
        assert store._rerun_blocked_by_writes(db, t["id"], run["id"], "run_failed") == (
            tool != "read_file"
        )
    response = api.post(
        f"/api/tasks/{t['id']}/rerun", json={"request_id": "again", "agent_id": run["agent_id"]}
    )
    if tool == "read_file":
        response.raise_for_status()
    else:
        assert response.status_code == 409 and "rerun_write_outcome_unknown" in response.text


@pytest.mark.parametrize(
    "ext,shared,phase",
    [
        ("png", False, "followup"),
        ("pdf", False, "followup"),
        ("png", True, "followup"),
        ("pdf", True, "followup"),
        ("png", True, "staging"),
        ("pdf", True, "reaper"),
        ("png", False, "publication"),
    ],
)
async def test_retained_input_authority_rechecked(workers, ext, shared, phase):
    from test_media_policy import connect
    from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes

    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call, remember
    from agentos.sandbox_journal import Project, Slot

    store, api, fake, *_ = workers
    profile = allow(api)
    media = ["pdf"] if ext == "pdf" else ["image"]

    def create(name):
        cid = connect(api, name, media).raise_for_status().json()["id"]
        aid = (
            api.post(
                "/api/agents",
                json={
                    "name": name,
                    "instructions": "Read",
                    "model_connection": cid,
                    "sandbox_profile": profile,
                },
            )
            .raise_for_status()
            .json()["id"]
        )
        return aid, cid

    aid, cid = create("developer")
    data = _make_pdf_bytes() if ext == "pdf" else _make_png_bytes()
    fid = (
        api.post(
            "/api/uploads?name=secret." + ext,
            content=data,
            headers={"Content-Type": "application/pdf" if ext == "pdf" else "image/png"},
        )
        .raise_for_status()
        .json()["id"]
    )
    t = (
        api.post(
            "/api/tasks",
            json={
                "agent_id": aid,
                "request_id": "first",
                "text": "Read",
                "sandbox_choices": {aid: "shared" if shared else "dedicated"},
                "confirm_shared": shared,
                "attachment_ids": [fid],
            },
        )
        .raise_for_status()
        .json()
    )
    if shared:
        other, cid = create("tester")
        invite(api, t, other).raise_for_status()
    run = store.claim()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    run["sandbox_roots"] = ["/attachments", "/generated", "/shared"]
    source = f"/attachments/{fid}/source.{ext}"
    remember(store, run, "main", source)
    name = "tester" if shared else "developer"

    def restrict():
        connect(api, name, [], cid=cid).raise_for_status()

    inputs = [{"source": source, "destination": "secret." + ext}]
    files = fake.files

    async def interrupted(plan, query):
        answer = await files(plan, query)
        restrict()
        return answer

    if phase == "staging":
        fake.files = interrupted
        with pytest.raises(Problem, match="sandbox_unavailable"):
            await eng.execute(
                Slot("main", "first", "stage"), inputs=inputs, command="must not start"
            )
        assert not fake.executions
        return
    await eng.execute(Slot("main", "first", "stage"), inputs=inputs)
    if phase == "publication":
        fake.files = interrupted
        with pytest.raises(Problem, match="sandbox_unavailable"):
            await file_call(
                eng,
                Slot("main", "publish", "unsafe"),
                "export_file",
                {"path": "/workspace/inputs/secret." + ext},
                {"read_file", "export_file"},
            )
        with store.connection() as db:
            assert not db.execute("SELECT 1 FROM thread_files WHERE role='export'").fetchone()
        return
    store.finish(run, "completed", "Ready")
    restrict()
    if phase == "reaper":
        from agentos.sandbox_engine import reconcile

        await reconcile(store, fake)
        assert fake.stops == ["id1"] and not fake.records
        return
    api.post(
        "/api/threads/" + t["thread_id"] + "/messages",
        json={"text": "@developer Inspect project", "request_id": "next"},
    ).raise_for_status()
    next_run = store.claim()
    assert next_run and next_run["agent_id"] == aid
    project = Project(store, next_run)
    eng = Engine(project, fake)
    next_run["sandbox_context"] = project.context()
    path = "/workspace/inputs/secret." + ext
    for tool in ("execute", "read_file", "export_file"):
        with pytest.raises(Problem, match="sandbox_unavailable"):
            slot = Slot("main", "second", tool)
            if tool == "execute":
                await eng.execute(slot, command="copy")
            else:
                await file_call(
                    eng,
                    slot,
                    tool,
                    {"file_path" if tool == "read_file" else "path": path},
                    {"read_file", "export_file"},
                )
    assert not fake.executions and "shell_root" not in next_run["sandbox_context"]
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM thread_files WHERE role='export'").fetchone()
    connect(api, name, media, cid=cid).raise_for_status()
    assert project.context()["shell_root"] == "/workspace"
    await eng.execute(Slot("main", "restored", "verify"), command="verify")
    assert fake.executions == ["verify"]


@pytest.mark.parametrize(
    "name,args,expected",
    [
        ("ls", {"path": "/workspace/sub/"}, "sub/direct.txt"),
        ("grep", {"path": "/workspace/sub/", "pattern": "marker"}, "sub/direct.txt"),
        ("glob", {"path": "/workspace/sub/", "pattern": "*.txt"}, "sub/direct.txt"),
        ("glob", {"pattern": "/workspace/sub/**/*.txt"}, "sub/direct.txt"),
        ("glob", {"path": "/workspace", "pattern": "sub/**/*.txt"}, "sub/direct.txt"),
        ("read_file", {"file_path": "workspace/sub/direct.txt"}, "marker"),
        ("glob", {"path": "/workspace/sub/", "pattern": "**/*.txt"}, "sub/direct.txt"),
        (
            "glob",
            {"path": "/workspace/sub/", "pattern": "/workspace/sub/**/*.txt"},
            "sub/direct.txt",
        ),
        ("glob", {"pattern": "/workspace/**/sub/**/**/*.txt"}, "sub/direct.txt"),
    ],
)
async def test_sandbox_directory_paths(active, tmp_path, name, args, expected):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call, routed
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    fake = Controlled()
    fake.root = tmp_path
    (tmp_path / "sub/nested").mkdir(parents=True)
    (tmp_path / "sub/direct.txt").write_text("marker")
    (tmp_path / "sub/nested/deep.txt").write_text("marker")
    (tmp_path / "other.txt").touch()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    assert routed("/workspace", name, args)
    response = await file_call(eng, Slot("main", "a", "1"), name, args, {name})
    assert expected in response["text"] and "other.txt" not in response["text"]
    if "**" in args.get("pattern", ""):
        assert set(response["text"].splitlines()) == {"sub/direct.txt", "sub/nested/deep.txt"}


async def test_project_invalid_paths_do_not_provision(active):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_files import file_call, routed
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    fake = Controlled()
    eng = Engine(Project(store, run), fake)
    run["sandbox_context"] = eng.project.context()
    for i, (name, args) in enumerate(
        [
            ("ls", {"path": "workspace/sub/../"}),
            ("read_file", {"file_path": "/workspace/../shared/a"}),
            ("glob", {"pattern": "/workspace/sub/../*.txt"}),
            (
                "apply_patch",
                {"operations": [{"op": "add", "path": "/workspace/../other", "content": "x"}]},
            ),
        ]
    ):
        assert routed("/workspace", name, args)
        with pytest.raises(Problem, match="sandbox_unsafe_file"):
            await file_call(eng, Slot("main", "t", str(i)), name, args, {name, "write_file"})
    assert not fake.creates and not fake.claims


@pytest.fixture
def inventory_http(monkeypatch):
    import httpx

    from agentos.sandbox_provider import OpenSandbox

    requests = []
    responses = []

    def handle(request):
        requests.append(request.url.path)
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        status, data = response
        return httpx.Response(status, json=data)

    original = httpx.AsyncClient
    monkeypatch.setenv("AGENTOS_SANDBOX_INVENTORY", "http://inventory.test")
    monkeypatch.setenv("AGENTOS_SANDBOX_INVENTORY_KEY", "private-token")
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handle), **kw)
    )
    return OpenSandbox(), requests, responses


@pytest.mark.parametrize("action,reply", [("verify", {"uid": "vol"}), ("attest", {"ok": True})])
async def test_inventory_transient_read(inventory_http, action, reply, caplog):
    import httpx

    provider, requests, responses = inventory_http
    responses.extend(
        [(503, {"detail": "private-body"}), httpx.ReadError("private-error"), (200, reply)]
    )
    assert await provider.inventory(action, {"uid": "vol"}) == reply
    assert requests == ["/" + action] * 3
    assert "private-" not in caplog.text
    assert "503" in caplog.text and "ReadError" in caplog.text and action in caplog.text


@pytest.mark.parametrize(
    "action,status,body",
    [
        ("create", 503, {}),
        ("delete", 504, {}),
        ("detached", 502, {}),
        ("verify", 403, {}),
        ("verify", 409, {}),
        ("verify", 404, {}),
        ("verify", 200, {"uid": None}),
        ("attest", 409, {}),
        ("attest", 200, {"ok": False}),
        ("attest", 200, {"ok": 1}),
    ],
)
async def test_inventory_no_retry(inventory_http, action, status, body):
    provider, requests, responses = inventory_http
    responses.append((status, body))
    with pytest.raises(Problem) as exc:
        await provider.inventory(action, {})
    if action == "verify" and status in (404, 409):
        assert exc.value.code == "sandbox_volume_missing"
    assert requests == ["/" + action]


async def test_inventory_outage_before_dispatch(active, inventory_http, monkeypatch):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    provider = Controlled()
    engine = Engine(Project(store, run), provider)
    first = await engine.execute(Slot("main", "one", "call"), command="install")
    inventory, requests, responses = inventory_http
    monkeypatch.setattr(provider, "volume", inventory.volume)
    slot = Slot("main", "two", "call")

    def state():
        with store.connection() as db:
            return db.execute(
                "SELECT * FROM sandbox_workspaces WHERE id=%s", (run["sandbox_target"],)
            ).fetchone()

    before = state()
    responses.extend([(502, {}), (504, {}), (503, {})])
    with pytest.raises(Problem, match="sandbox_inventory_unavailable"):
        await engine.execute(slot, command="render")
    after = state()
    assert requests == ["/verify"] * 3
    assert after["state"] == "live" and after["holder"] is None and after["deadline"] is None
    assert after["expires"] == before["expires"] and after["fence"] > before["fence"]
    assert provider.executions == ["install"]
    await reconcile(store, provider)
    responses.append((200, {"uid": next(iter(provider.claims.values()))}))
    recovered = await engine.execute(slot, command="render")
    assert requests == ["/verify"] * 4
    assert recovered["generation"] == first["generation"]
    assert await engine.execute(slot, command="render") == recovered
    assert provider.executions == ["install", "render"] and not provider.stops


async def test_inventory_outage_after_dispatch(active, monkeypatch):
    from agentos.sandbox_engine import Engine
    from agentos.sandbox_journal import Project, Slot

    store, _, _, run = active
    provider = Controlled()

    async def lost(*args):
        provider.executions.append(args[1])
        raise Problem(503, "sandbox_inventory_unavailable")

    monkeypatch.setattr(provider, "command", lost)
    engine = Engine(Project(store, run), provider)
    with pytest.raises(Problem, match="sandbox_inventory_unavailable"):
        await engine.execute(Slot("main", "one", "call"), command="render")
    assert engine.project.context()["reason"] == "sandbox_quarantined"
    assert provider.executions == ["render"]


@pytest.mark.parametrize("valid", [True, False])
async def test_attestation_close_reset_preserves_peer_check(monkeypatch, valid):
    import hashlib
    import ssl
    from unittest.mock import AsyncMock, Mock

    import httpx

    from agentos import sandbox_inventory as inventory

    cert = hashlib.sha256(b"pinned").hexdigest()
    ip = "192.0.2.5"
    monkeypatch.setenv("AGENTOS_SANDBOX_CACHE_NAMESPACE", "cache")
    monkeypatch.setattr(inventory, "operator_profile", lambda: ("image", ip, cert))
    monkeypatch.setattr(inventory, "Path", Mock(return_value=Mock(read_text=lambda: "pem")))
    monkeypatch.setattr(ssl, "PEM_cert_to_DER_cert", lambda _: b"pinned")
    monkeypatch.setattr(ssl, "create_default_context", Mock())
    ports = []

    async def connect(host, port, **kwargs):
        ports.append(port)
        writer = Mock(wait_closed=AsyncMock(side_effect=ConnectionResetError()))
        writer.get_extra_info.return_value.getpeercert.return_value = (
            b"pinned" if valid else b"other"
        )
        return None, writer

    monkeypatch.setattr(inventory.asyncio, "open_connection", connect)
    spec = {"clusterIP": ip, "ports": [{"port": p} for p in [3141, 3143]]}
    response = httpx.Response(
        200, request=httpx.Request("GET", "https://kube"), json={"spec": spec}
    )
    client = Mock(get=AsyncMock(return_value=response))
    data = {"image": "image", "ip": ip, "certificate": cert}
    if valid:
        assert await inventory.attest(client, data) == {"ok": True}
        assert ports == [3141, 3143]
    else:
        with pytest.raises(Problem, match="sandbox_profile_changed"):
            await inventory.attest(client, data)


async def test_assign_idempotent_noop_and_preconditions(active, monkeypatch):
    import time

    from agentos.sandbox_engine import Engine
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    url = f"/api/tasks/{task['id']}/sandboxes"
    (initial,) = api.get(url).json()
    aid = run["agent_id"]

    # Hold a live lease on the dedicated project so we verify no-op preserves holder, fence, generation, revisions.
    proj = Project(store, run)
    ticket = proj.acquire(Slot("main", "noop", "c1"), {"command": "true"})
    with store.connection() as db:
        before = db.execute(
            "SELECT holder, fence, generation, revision, state FROM sandbox_workspaces WHERE id=%s",
            (initial["id"],),
        ).fetchone()
        rev_before = db.execute(
            "SELECT sandbox_revision FROM tasks WHERE id=%s", (task["id"],)
        ).fetchone()["sandbox_revision"]
    assert before["holder"] == ticket.id

    # Equivalent dedicated assignment with project=None -> 200 no-op preserving live lease.
    r1 = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": rev_before,
            "request_id": "noop-ded-none",
        },
    )
    assert r1.status_code == 200
    assert len(r1.json()["projects"]) == 1 and r1.json()["projects"][0]["id"] == initial["id"]
    with store.connection() as db:
        after = db.execute(
            "SELECT holder, fence, generation, revision, state FROM sandbox_workspaces WHERE id=%s",
            (initial["id"],),
        ).fetchone()
        rev_after = db.execute(
            "SELECT sandbox_revision FROM tasks WHERE id=%s", (task["id"],)
        ).fetchone()["sandbox_revision"]
    assert after == before and rev_after == rev_before

    # Replay with same request_id returns cached result; changed digest returns 409 request_conflict.
    assert (
        api.post(
            url,
            json={
                "action": "assign",
                "agent": aid,
                "mode": "dedicated",
                "expected_revision": rev_before,
                "request_id": "noop-ded-none",
            },
        ).status_code
        == 200
    )
    assert (
        api.post(
            url,
            json={
                "action": "assign",
                "agent": aid,
                "mode": "dedicated",
                "project": initial["id"],
                "expected_revision": rev_before,
                "request_id": "noop-ded-none",
            },
        ).status_code
        == 409
    )

    # Equivalent dedicated assignment with same explicit project ID -> 200 no-op.
    assert (
        api.post(
            url,
            json={
                "action": "assign",
                "agent": aid,
                "mode": "dedicated",
                "project": initial["id"],
                "expected_revision": rev_before,
                "request_id": "noop-ded-same",
            },
        ).status_code
        == 200
    )

    # Foreign project ID -> 404 not_found.
    assert (
        api.post(
            url,
            json={
                "action": "assign",
                "agent": aid,
                "mode": "dedicated",
                "project": "foreign-does-not-exist",
                "expected_revision": rev_before,
                "request_id": "foreign-id",
            },
        ).status_code
        == 404
    )

    # Stale expected_revision -> 409 sandbox_stale.
    assert (
        api.post(
            url,
            json={
                "action": "assign",
                "agent": aid,
                "mode": "dedicated",
                "expected_revision": rev_before + 99,
                "request_id": "stale-rev",
            },
        ).status_code
        == 409
    )

    # Release the lease cleanly and verify paused / revoked / disabled refusal BEFORE no-op.
    proj.finish(ticket, {"ok": True})
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_profiles SET enabled=false WHERE id=%s", (initial["profile"],))
    res_paused = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": rev_before,
            "request_id": "paused-refusal",
        },
    )
    assert res_paused.status_code == 422 and res_paused.json()["error"] == "sandbox_unavailable"

    with store.connection(True) as db:
        db.execute(
            "UPDATE sandbox_profiles SET enabled=false, revoked=true WHERE id=%s",
            (initial["profile"],),
        )
    res_revoked = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": rev_before,
            "request_id": "revoked-refusal",
        },
    )
    assert res_revoked.status_code == 422 and res_revoked.json()["error"] == "sandbox_unavailable"

    # mode="none" remains allowed even when profile is paused/revoked!
    res_none = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "none",
            "expected_revision": rev_before,
            "request_id": "turn-off-while-revoked",
        },
    )
    assert res_none.status_code == 200
    rev_off = res_none.json()["projects"][0]["sandbox_revision"]
    # Second mode="none" on already unassigned participant is a 200 no-op without bumping sandbox_revision.
    res_none_again = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "none",
            "expected_revision": rev_off,
            "request_id": "turn-off-noop",
        },
    )
    assert res_none_again.status_code == 200
    assert res_none_again.json()["projects"][0]["sandbox_revision"] == rev_off

    # Re-enable profile, test confirmed shared no-op, and deployment-disabled refusal.
    with store.connection(True) as db:
        db.execute(
            "UPDATE sandbox_profiles SET enabled=true, revoked=false WHERE id=%s",
            (initial["profile"],),
        )
    res_shared = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "shared",
            "confirmed": True,
            "expected_revision": rev_off,
            "request_id": "go-shared",
        },
    )
    assert res_shared.status_code == 200
    shared_proj = next(p for p in res_shared.json()["projects"] if p["mode"] == "shared")
    rev_shared = shared_proj["sandbox_revision"]
    # Confirmed shared no-op preserves revision and project count.
    res_shared_noop = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "shared",
            "confirmed": True,
            "expected_revision": rev_shared,
            "request_id": "go-shared-noop",
        },
    )
    assert res_shared_noop.status_code == 200
    assert (
        next(p for p in res_shared_noop.json()["projects"] if p["mode"] == "shared")[
            "sandbox_revision"
        ]
        == rev_shared
    )

    # Deployment disabled -> 422 sandbox_unavailable.
    monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "0")
    res_disabled = api.post(
        url,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "shared",
            "confirmed": True,
            "expected_revision": rev_shared,
            "request_id": "disabled-refusal",
        },
    )
    assert res_disabled.status_code == 422 and res_disabled.json()["error"] == "sandbox_unavailable"
    monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "1")
    assert Engine is not None and time.time() > 0


async def test_dedicated_restoration_matrix_and_choice_required(enabled, monkeypatch):
    import time

    from agentos import sandbox_projects
    from agentos.store import uid

    store, api = enabled
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    monkeypatch.setenv("AGENTOS_SANDBOX_HTTPS_PROXY", "http://proxy.invalid:3128")
    p1 = allow(api)
    p2 = (
        api.post(
            "/api/sandbox/profiles",
            json={"expected_revision": 1, "network": "approved_https"},
        )
        .raise_for_status()
        .json()["id"]
    )
    aid = agent(api, "Builder", p1)

    def make_thread(req_id: str) -> tuple[str, str]:
        t = (
            api.post(
                "/api/tasks",
                json={
                    "text": "work",
                    "request_id": req_id,
                    "agent_id": aid,
                    "sandbox_choices": {aid: "none"},
                },
            )
            .raise_for_status()
            .json()
        )
        return t["id"], f"/api/tasks/{t['id']}/sandboxes"

    def insert_project(
        task_id: str,
        *,
        profile: str = p1,
        created: float = 100.0,
        generation: int = 0,
        state: str = "idle",
        failure: str | None = None,
        with_primary_volume: str | None = None,
        with_operation: bool = False,
    ) -> str:
        pid = uid()
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO sandbox_workspaces
                   (id, ws, task, profile, dedicated_agent, prefix, skills, state, generation, failure, created)
                   VALUES (%s, 'workspace', %s, %s, %s, '/workspace', '[]'::jsonb, %s, %s, %s, %s)""",
                (pid, task_id, profile, aid, state, generation, failure, created),
            )
            if with_primary_volume is not None:
                db.execute(
                    """INSERT INTO sandbox_volumes
                       (name, namespace, project, generation, purpose, correlation, state, uid)
                       VALUES (%s, 'opensandbox', %s, 0, 'primary', %s, %s, %s)""",
                    ("agentos-" + uid(), pid, uid(), with_primary_volume, "uid-" + pid),
                )
            if with_operation:
                run_id = db.execute(
                    "SELECT id FROM runs WHERE task=%s ORDER BY seq DESC LIMIT 1", (task_id,)
                ).fetchone()["id"]
                db.execute(
                    """INSERT INTO sandbox_operations
                       (id, ws, task, project, run, origin, agent, scope, turn, call, child,
                        digest, generation, fence, attempt, state, created)
                       VALUES (%s, 'workspace', %s, %s, %s, %s, %s, 'main', 't1', 'c1', '',
                               'd', 1, 1, 1, 'unknown', %s)""",
                    (uid(), task_id, pid, run_id, run_id, aid, time.time()),
                )
        return pid

    # 1. one-used (RM=1, BM=0, plus RE=1 and BE=1) -> restores the single RM project.
    t1, url1 = make_thread("mat-one-used")
    be1 = insert_project(t1, profile=p2, created=10.0)
    re1 = insert_project(t1, profile=p1, created=20.0)
    rm1 = insert_project(
        t1, profile=p1, created=30.0, generation=1, with_primary_volume="detached"
    )
    res1 = api.post(
        url1,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-one-used",
        },
    ).raise_for_status()
    assigned1 = [p["id"] for p in res1.json()["projects"] if aid in p["agents"]]
    assert assigned1 == [rm1] and len(res1.json()["projects"]) == 3
    assert be1 != re1

    # 2. empty-only (RM=0, BM=0, RE=2) -> reuses earliest RE by (created, id).
    t2, url2 = make_thread("mat-empty-only")
    re_late = insert_project(t2, profile=p1, created=50.0)
    re_early = insert_project(t2, profile=p1, created=10.0)
    res2 = api.post(
        url2,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-empty-only",
        },
    ).raise_for_status()
    assert [p["id"] for p in res2.json()["projects"] if aid in p["agents"]] == [re_early]
    assert len(res2.json()["projects"]) == 2 and re_late != re_early

    # 3. empty-mixed (older BE + newer RE) -> ignores BE, reuses RE; explicit BE selection fails 422.
    t3, url3 = make_thread("mat-empty-mixed")
    be_old = insert_project(t3, profile=p2, created=5.0)
    re_new = insert_project(t3, profile=p1, created=25.0)
    res3 = api.post(
        url3,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-empty-mixed",
        },
    ).raise_for_status()
    assert [p["id"] for p in res3.json()["projects"] if aid in p["agents"]] == [re_new]
    rev3 = res3.json()["projects"][0]["sandbox_revision"]
    bad_be = api.post(
        url3,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "project": be_old,
            "expected_revision": rev3,
            "request_id": "explicit-be",
        },
    )
    assert bad_be.status_code == 422 and bad_be.json()["error"] == "sandbox_incompatible"

    # 4. empty-incompatible (RM=0, BM=0, RE=0, BE=1) -> creates 1 new project, preserves BE in History.
    t4, url4 = make_thread("mat-empty-incompat")
    be_only = insert_project(t4, profile=p2, created=10.0)
    res4 = api.post(
        url4,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-empty-incompat",
        },
    ).raise_for_status()
    projs4 = res4.json()["projects"]
    assert len(projs4) == 2
    assert any(p["id"] == be_only and p["agents"] == [] and p["recovery"] == "incompatible" for p in projs4)
    assert any(p["id"] != be_only and p["agents"] == [aid] for p in projs4)

    # 5. two-used (RM=2, BM=0) -> 409 sandbox_choice_required with ZERO sandbox_controls rows written.
    t5, url5 = make_thread("mat-two-used")
    rm_a = insert_project(t5, profile=p1, created=10.0, generation=1, with_primary_volume="detached")
    rm_b = insert_project(t5, profile=p1, created=20.0, generation=2, with_primary_volume="detached")
    res5 = api.post(
        url5,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-two-used",
        },
    )
    assert res5.status_code == 409 and res5.json() == {"error": "sandbox_choice_required"}
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM sandbox_controls WHERE task=%s", (t5,)
            ).fetchone()["n"]
            == 0
        )
    # Owner reloads inventory, sees both reusable + meaningful, and explicitly chooses rm_b.
    inv5 = api.get(url5).raise_for_status().json()
    choices5 = [p["id"] for p in inv5 if p["recovery"] == "reusable" and p["meaningful"]]
    assert set(choices5) == {rm_a, rm_b}
    res5_pick = api.post(
        url5,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "project": rm_b,
            "expected_revision": 0,
            "request_id": "restore-two-used-pick",
        },
    ).raise_for_status()
    assert [p["id"] for p in res5_pick.json()["projects"] if aid in p["agents"]] == [rm_b]

    # 6. mixed (RM=1, BM=1) -> 409 sandbox_choice_required with ZERO sandbox_controls rows written.
    t6, url6 = make_thread("mat-mixed")
    rm_ok = insert_project(t6, profile=p1, created=10.0, generation=1, with_primary_volume="detached")
    bm_inc = insert_project(
        t6,
        profile=p1,
        created=20.0,
        generation=1,
        state="quarantined",
        with_primary_volume="detached",
        with_operation=True,
    )
    res6 = api.post(
        url6,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-mixed",
        },
    )
    assert res6.status_code == 409 and res6.json() == {"error": "sandbox_choice_required"}
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM sandbox_controls WHERE task=%s", (t6,)
            ).fetchone()["n"]
            == 0
        )
    inv6 = {p["id"]: p for p in api.get(url6).raise_for_status().json()}
    assert inv6[rm_ok]["recovery"] == "reusable" and inv6[rm_ok]["meaningful"] is True
    assert inv6[bm_inc]["recovery"] == "inspection" and inv6[bm_inc]["meaningful"] is True

    # 7. blocked (RM=0, BM=1, even with RE=1) -> 409 sandbox_history_unavailable, NO silent empty fallback.
    t7, url7 = make_thread("mat-blocked")
    insert_project(t7, profile=p1, created=5.0)  # RE=1
    bm_missing = insert_project(
        t7, profile=p1, created=15.0, generation=1, with_primary_volume="missing"
    )
    res7 = api.post(
        url7,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "expected_revision": 0,
            "request_id": "restore-blocked",
        },
    )
    assert res7.status_code == 409 and res7.json() == {"error": "sandbox_history_unavailable"}
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM sandbox_controls WHERE task=%s", (t7,)
            ).fetchone()["n"]
            == 0
        )
    inv7 = {p["id"]: p for p in api.get(url7).raise_for_status().json()}
    assert inv7[bm_missing]["recovery"] == "missing" and inv7[bm_missing]["meaningful"] is True
    # Explicit selection of missing-primary record fails with 422 sandbox_incompatible.
    bad_miss = api.post(
        url7,
        json={
            "action": "assign",
            "agent": aid,
            "mode": "dedicated",
            "project": bm_missing,
            "expected_revision": 0,
            "request_id": "explicit-missing",
        },
    )
    assert bad_miss.status_code == 422 and bad_miss.json()["error"] == "sandbox_incompatible"


async def test_seed_revocation_installed_copy_inventory_and_exports_scope(active, tmp_path):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_files import file_call
    from agentos.sandbox_journal import Project, Slot

    store, api, src_task, src_run = active
    provider = Controlled()
    provider.root = tmp_path / "src"
    provider.root.mkdir()
    src_proj = Project(store, src_run)
    src_run["sandbox_context"] = src_proj.context()
    # Write and publish a file from the sandbox so we can verify exports[] source_scope="sandbox".
    await file_call(
        Engine(src_proj, provider),
        Slot("main", "w", "1"),
        "write_file",
        {"file_path": "/workspace/report.txt", "content": "sandbox-data"},
        {"write_file"},
    )
    await file_call(
        Engine(src_proj, provider),
        Slot("main", "e", "2"),
        "export_file",
        {"file_path": "/workspace/report.txt", "title": "Report"},
        {"read_file", "write_file", "export_file"},
    )
    # Also create a normal thread file directly to verify source_scope="thread".
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO thread_files
               (id, ws, creator, task, run, role, scope, digest,
                display_name, mime_type, suffix, width, height, page_count, size_bytes, created, content)
               VALUES ('tf-thread-only', 'workspace', 'owner', %s, %s, 'export', 'main', 'd',
                       'note.txt', 'text/plain', '.txt', NULL, NULL, NULL, 4, 100.0, %s)""",
            (src_task["id"], src_run["id"], b"note"),
        )
    # Verify exports attribution in thread snapshot.
    snap = api.get(f"/api/threads/{src_task['thread_id']}").raise_for_status().json()
    exports_by_name = {e["display_name"]: e for e in snap["exports"]}
    assert exports_by_name["report.txt"]["source_scope"] == "sandbox"
    assert exports_by_name["report.txt"]["agent_id"] == src_run["agent_id"]
    assert exports_by_name["report.txt"]["agent_name"]
    assert exports_by_name["note.txt"]["source_scope"] == "thread"
    assert exports_by_name["note.txt"]["agent_id"] == src_run["agent_id"]

    # Verify owner sees `meaningful` and `active_operation`, whereas authorized member omits `meaningful`
    # while still receiving `active_operation` and `recovery`.
    store.add_member("viewer", "testing-secret")
    with store.connection(True) as db:
        member_id = db.execute("SELECT id FROM users WHERE username='viewer'").fetchone()["id"]
        db.execute("INSERT INTO task_members (member, task) VALUES (%s, %s)", (member_id, src_task["id"]))
    owner_inv = api.get(f"/api/tasks/{src_task['id']}/sandboxes").raise_for_status().json()
    assert "meaningful" in owner_inv[0] and owner_inv[0]["meaningful"] is True
    assert owner_inv[0]["active_operation"] is None
    assert owner_inv[0]["seed_kind"] == "none"
    assert owner_inv[0]["profile_state"] == "enabled"

    # Acquire a live lease to verify active_operation is populated for both owner and member.
    ticket = src_proj.acquire(Slot("main", "live", "op1"), {"command": "sleep 1"})
    try:
        owner_live = api.get(f"/api/tasks/{src_task['id']}/sandboxes").raise_for_status().json()
        expected_op = {
            "id": ticket.id,
            "run": src_run["id"],
            "attempt": src_run["attempts"],
            "generation": ticket.generation,
        }
        assert owner_live[0]["active_operation"] == expected_op
        from fastapi.testclient import TestClient

        from agentos.api import create_app

        member_api = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
        try:
            member_api.post(
                "/api/login", json={"username": "viewer", "password": "testing-secret"}
            ).raise_for_status()
            mem_inv = (
                member_api.get(f"/api/tasks/{src_task['id']}/sandboxes").raise_for_status().json()
            )
            assert "meaningful" not in mem_inv[0]
            assert mem_inv[0]["active_operation"] == expected_op
            assert mem_inv[0]["recovery"] == "current"
        finally:
            member_api.close()
    finally:
        src_proj.finish(ticket, {"ok": True})

    # Capture from source project, then create two seeded destination threads:
    # - baseline=False, installed=True (installed independent copy) -> survives source deletion
    # - baseline=False, installed=False (uninstalled copy) -> blocked with 409 sandbox_invalid_seed
    src_url = f"/api/tasks/{src_task['id']}/sandboxes"
    (src_item,) = api.get(src_url).raise_for_status().json()
    cap_id = (
        api.post(
            src_url,
            json={
                "action": "capture",
                "paths": ["report.txt"],
                "expected_revision": src_item["revision"],
                "project": src_item["id"],
                "request_id": "cap-seed-src",
            },
        )
        .raise_for_status()
        .json()["capture"]
    )
    await reconcile(store, provider)

    def make_seeded(req_id: str, install: bool) -> tuple[str, str, str]:
        dest = (
            api.post(
                "/api/tasks",
                json={"agent_id": src_run["agent_id"], "request_id": req_id, "text": "seeded"},
            )
            .raise_for_status()
            .json()
        )
        d_url = f"/api/tasks/{dest['id']}/sandboxes"
        (d_item,) = api.get(d_url).raise_for_status().json()
        api.post(
            d_url,
            json={
                "action": "seed",
                "source_revision": cap_id,
                "expected_revision": d_item["revision"],
                "project": d_item["id"],
                "request_id": "seed-" + req_id,
                "baseline": False,
            },
        ).raise_for_status()
        if install:
            with store.connection(True) as db:
                db.execute("UPDATE sandbox_seeds SET installed=true WHERE project=%s", (d_item["id"],))
        # Detach so we test restoration after source deletion.
        cur_rev = api.get(d_url).raise_for_status().json()[0]["sandbox_revision"]
        api.post(
            d_url,
            json={
                "action": "assign",
                "agent": src_run["agent_id"],
                "mode": "none",
                "expected_revision": cur_rev,
                "request_id": "detach-" + req_id,
            },
        ).raise_for_status()
        return dest["id"], d_url, d_item["id"]

    _, url_installed, pid_installed = make_seeded("seed-installed", install=True)
    _, url_uninstalled, pid_uninstalled = make_seeded("seed-uninstalled", install=False)

    # Mark source project deleting to revoke seed source.
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET state='deleting' WHERE id=%s", (src_item["id"],))

    # Installed independent copy still restores cleanly!
    inv_inst = api.get(url_installed).raise_for_status().json()[0]
    assert inv_inst["seed_kind"] == "copy" and inv_inst["recovery"] == "reusable"
    res_inst = api.post(
        url_installed,
        json={
            "action": "assign",
            "agent": src_run["agent_id"],
            "mode": "dedicated",
            "expected_revision": inv_inst["sandbox_revision"],
            "request_id": "reopen-installed",
        },
    )
    assert res_inst.status_code == 200 and res_inst.json()["projects"][0]["id"] == pid_installed

    # Uninstalled copy is blocked on auto-restore (409 sandbox_history_unavailable) and
    # explicit selection returns 409 sandbox_invalid_seed!
    inv_uninst = api.get(url_uninstalled).raise_for_status().json()[0]
    assert inv_uninst["seed_kind"] == "copy" and inv_uninst["recovery"] == "unavailable"
    res_uninst_auto = api.post(
        url_uninstalled,
        json={
            "action": "assign",
            "agent": src_run["agent_id"],
            "mode": "dedicated",
            "expected_revision": inv_uninst["sandbox_revision"],
            "request_id": "reopen-uninstalled-auto",
        },
    )
    assert res_uninst_auto.status_code == 409
    assert res_uninst_auto.json() == {"error": "sandbox_history_unavailable"}
    res_uninst_explicit = api.post(
        url_uninstalled,
        json={
            "action": "assign",
            "agent": src_run["agent_id"],
            "mode": "dedicated",
            "project": pid_uninstalled,
            "expected_revision": inv_uninst["sandbox_revision"],
            "request_id": "reopen-uninstalled-explicit",
        },
    )
    assert res_uninst_explicit.status_code == 409
    assert res_uninst_explicit.json() == {"error": "sandbox_invalid_seed"}


def test_opposite_direction_concurrent_switches_no_deadlock(enabled, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from agentos import sandbox_projects
    from agentos.sandbox_projects import Control, control

    store, api = enabled
    monkeypatch.setattr(sandbox_projects, "capable_worker", lambda: True)
    p = allow(api)
    a1 = agent(api, "Alpha", p)
    a2 = agent(api, "Beta", p)
    t = (
        api.post(
            "/api/tasks",
            json={
                "text": "concurrent",
                "request_id": "conc-t",
                "agent_ids": [a1, a2],
                "sandbox_choices": {a1: "dedicated", a2: "dedicated"},
            },
        )
        .raise_for_status()
        .json()
    )
    rev = api.get(f"/api/tasks/{t['id']}/sandboxes").raise_for_status().json()[0]["sandbox_revision"]
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}

    def run_switch(req_id: str, aid: str, mode: str) -> str:
        try:
            with store.connection(True) as db:
                control(
                    store,
                    db,
                    owner,
                    t["id"],
                    Control(
                        action="assign",
                        agent=aid,
                        mode=mode,  # type: ignore[arg-type]
                        confirmed=mode == "shared",
                        expected_revision=rev,
                        request_id=req_id,
                    ),
                )
            return "ok"
        except Problem as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_switch, "conc-1", a1, "shared")
        f2 = pool.submit(run_switch, "conc-2", a2, "none")
        outcomes = sorted([f1.result(timeout=10), f2.result(timeout=10)])
    assert outcomes == ["ok", "sandbox_stale"]


def test_classify_sandbox_command_phase_literal_allowlist():
    from agentos.sandbox_engine import classify_sandbox_command_phase

    for cmd in [
        "npm install",
        "npm install --save-dev @scope/pkg@1.2.3",
        "npm ci",
        "pip install requests==2.32.0",
        "pip3 install ./local_pkg",
        "uv pip install ruff,mypy",
        "uv sync --locked",
        "apt install -y curl",
        "apt-get install -y jq+1",
        "npm   install   lodash",
    ]:
        assert classify_sandbox_command_phase(cmd) == "installing", cmd

    for cmd in [
        "",
        "python -m pip install requests",
        "sudo apt install curl",
        "env FOO=1 npm install",
        "npm install && echo done",
        "npm install; rm -rf /",
        "npm install | cat",
        "npm install > out.log",
        "npm install $(id)",
        "npm install $PKG",
        'pip install "requests"',
        "pip install 'requests'",
        "pip install req\\uests",
        "pip install pkg[extra]",
        "npm\tinstall",
        "npm install\necho hi",
        "pytest -q",
        "bash install.sh",
    ]:
        assert classify_sandbox_command_phase(cmd) == "running", cmd


async def test_sandbox_phase_events_replay_staging_and_session_revisions(active, tmp_path):
    from agentos.sandbox_engine import Engine, reconcile
    from agentos.sandbox_journal import Project, Slot

    store, api, task, run = active
    provider = Controlled()
    provider.root = tmp_path / "phase"
    provider.root.mkdir()
    proj = Project(store, run)
    engine = Engine(proj, provider)

    # First command creates compute and installs packages -> emits 'starting' then 'installing' with seq.
    res1 = await engine.execute(Slot("main", "t1", "call-install"), command="npm install lodash")
    assert res1["generation"] == 1
    # Replay of same slot emits NO additional sandbox_phase events.
    res1_replay = await engine.execute(Slot("main", "t1", "call-install"), command="npm install lodash")
    assert res1_replay == res1

    # Second command on warm compute runs generic command -> emits ONLY 'running' (no 'starting').
    await engine.execute(Slot("main", "t2", "call-run"), command="pytest -q")

    # Staging-only execute (command=None) -> emits NO 'running'/'installing' phase.
    from agentos.sandbox_files import remember
    from agentos.shared_store import SharedThreadBackend

    run["sandbox_context"] = proj.context()
    run["sandbox_roots"] = ["/attachments", "/generated", "/shared"]
    backend = SharedThreadBackend(store=store, run=run)
    assert not backend.write("/in.txt", "hi").error
    assert not backend.read("/in.txt").error
    remember(store, run, "main", "/shared/in.txt")
    await engine.execute(
        Slot("main", "t3", "call-stage-only"),
        inputs=[{"source": "/shared/in.txt", "destination": "in.txt"}],
    )
    # Staging + command -> emits 'installing' after staging!
    await engine.execute(
        Slot("main", "t3b", "call-stage-cmd"),
        inputs=[{"source": "/shared/in.txt", "destination": "in2.txt"}],
        command="uv sync --locked",
    )

    snap = api.get(f"/api/threads/{task['thread_id']}").raise_for_status().json()
    events = snap["execution_log"][0]["events"]
    assert all(isinstance(e.get("seq"), int) for e in events)
    phases = [e["data"] for e in events if e["kind"] == "sandbox_phase"]
    assert [(p["call_id"], p["phase"], p["generation"]) for p in phases] == [
        ("call-install", "starting", 1),
        ("call-install", "installing", 1),
        ("call-run", "running", 1),
        ("call-stage-cmd", "installing", 1),
    ]
    assert all("command" not in p for p in phases)

    # Session revisions: owner & member see sandbox changes; outsider does NOT; lease-only renewal does NOT change rev.
    store.add_member("member_s", "testing-secret")
    store.add_member("outsider_s", "testing-secret")
    with store.connection(True) as db:
        m_id = db.execute("SELECT id FROM users WHERE username='member_s'").fetchone()["id"]
        db.execute("INSERT INTO task_members (member, task) VALUES (%s, %s)", (m_id, task["id"]))
    tok_owner, _ = store.login("owner", "testing-secret", None)
    tok_member, _ = store.login("member_s", "testing-secret", None)
    tok_outsider, _ = store.login("outsider_s", "testing-secret", None)
    toks = (store.digest(tok_owner), store.digest(tok_member), store.digest(tok_outsider))

    r0 = store.session_revisions(toks)
    assert all(0 < v < (1 << 53) for v in r0.values())

    # Acquire lease -> owner & member revisions change, outsider stays identical!
    ticket = proj.acquire(Slot("main", "t4", "call-lease"), {"command": "sleep 1"})
    r1 = store.session_revisions(toks)
    assert r1[toks[0]] != r0[toks[0]]
    assert r1[toks[1]] != r0[toks[1]]
    assert r1[toks[2]] == r0[toks[2]]

    # Lease-only renewal (deadline update only) -> revisions DO NOT change!
    proj.renew(ticket)
    r2 = store.session_revisions(toks)
    assert r2 == r1

    # Same-ID attempt takeover -> active_operation.attempt changes -> owner & member change!
    with store.connection(True) as db:
        db.execute("UPDATE runs SET attempts = attempts + 1 WHERE id=%s", (run["id"],))
        db.execute(
            "UPDATE sandbox_operations SET attempt = attempt + 1 WHERE id=%s", (ticket.id,)
        )
    r3 = store.session_revisions(toks)
    assert r3[toks[0]] != r2[toks[0]] and r3[toks[1]] != r2[toks[1]]
    assert r3[toks[2]] == r2[toks[2]]

    # Finish clears active_operation -> owner & member change, outsider unchanged.
    with store.connection(True) as db:
        db.execute("UPDATE runs SET attempts = attempts - 1 WHERE id=%s", (run["id"],))
        db.execute(
            "UPDATE sandbox_operations SET attempt = attempt - 1 WHERE id=%s", (ticket.id,)
        )
    proj.finish(ticket, {"ok": True})
    r4 = store.session_revisions(toks)
    assert r4[toks[0]] != r3[toks[0]] and r4[toks[1]] != r3[toks[1]]
    assert r4[toks[2]] == r3[toks[2]]

    # Idle reap changes state live->idle -> owner & member change, outsider unchanged.
    with store.connection(True) as db:
        db.execute("UPDATE sandbox_workspaces SET expires=0, reap_until=NULL WHERE id=%s", (ticket.project,))
    await reconcile(store, provider)
    r5 = store.session_revisions(toks)
    assert r5[toks[0]] != r4[toks[0]] and r5[toks[1]] != r4[toks[1]]
    assert r5[toks[2]] == r4[toks[2]]

    # Profile pause affects workspace profiles -> ALL workspace members see change!
    (item,) = api.get(f"/api/tasks/{task['id']}/sandboxes").raise_for_status().json()
    api.post(
        "/api/sandbox/profiles",
        json={
            "action": "pause",
            "profile": item["profile"],
            "expected_revision": item["profile_revision"],
        },
    ).raise_for_status()
    r6 = store.session_revisions(toks)
    assert r6[toks[0]] != r5[toks[0]] and r6[toks[1]] != r5[toks[1]] and r6[toks[2]] != r5[toks[2]]
