import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.store import Settings, Store


@pytest.fixture
def workspace(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    master = Fernet.generate_key()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", master.decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        yield store, api, master


def connection(api, name, secret=None, default=False):
    return (
        api.post(
            "/api/model-connections",
            json={
                "name": name,
                "base_url": f"https://{name}.example/v1",
                "model": name,
                "api_key": secret,
                "default": default,
            },
        )
        .raise_for_status()
        .json()
    )


def test_storage_and_permissions(workspace, monkeypatch):
    store, api, master = workspace
    fake = "disposable-provider-secret"
    conn = connection(api, "qwen", fake, True)
    assert conn["configured"] and fake not in str(conn)
    assert fake not in api.get("/api/model-connections").text
    with store.connection() as db:
        rows = db.execute("SELECT * FROM model_connection_revisions").fetchall()
        token = bytes(rows[0]["secret"])
        assert Fernet(master).decrypt(token).decode() == fake
        raw_dump = repr(rows)
        assert fake not in raw_dump
        assert master.decode() not in raw_dump
    replacement = "disposable-replacement"
    update = {
        "name": "Local",
        "model": "qwen",
        "base_url": conn["base_url"],
        "api_key": replacement,
    }
    result = api.put("/api/model-connections/" + conn["id"], json=update)
    assert result.is_success and replacement not in result.text
    with store.connection() as db:
        rows = db.execute(
            "SELECT * FROM model_connection_revisions ORDER BY revision DESC"
        ).fetchall()
        current = bytes(rows[0]["secret"])
        assert Fernet(master).decrypt(current).decode() == replacement
        raw_bytes = b"".join(
            bytes(r["secret"]) for r in rows if r["secret"] is not None
        ) + repr(rows).encode()
        assert all(key not in raw_bytes for key in (fake.encode(), replacement.encode(), master))
    monkeypatch.delenv("AGENTOS_CREDENTIAL_KEY")
    payload = {
        "name": "Local",
        "base_url": conn["base_url"],
        "model": "qwen",
        "api_key": "new-secret",
    }
    assert api.put("/api/model-connections/" + conn["id"], json=payload).status_code == 503
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", "malformed")
    assert api.put("/api/model-connections/" + conn["id"], json=payload).status_code == 503
    with store.connection() as db:
        assert (
            bytes(
                db.execute(
                    "SELECT secret FROM model_connection_revisions ORDER BY revision DESC LIMIT 1"
                ).fetchone()["secret"]
            )
            == current
        )
        assert (
            db.execute("SELECT COUNT(*) AS cnt FROM model_connection_revisions").fetchone()["cnt"]
            == 2
        )
    store.add_member("guest", "test")
    api.post("/api/login", json={"username": "guest", "password": "test"})
    assert api.get("/api/model-connections").is_success
    assert api.put("/api/model-connections/" + conn["id"], json=payload).status_code == 403


def test_new_turn_switches_existing_thread(workspace):
    store, api, _ = workspace
    first = connection(api, "qwen", default=True)
    second = connection(api, "glm")
    cfg = {
        "name": "Reviewer",
        "instructions": "First scope",
        "tools": [],
        "model_connection": first["id"],
    }
    agent = api.post("/api/agents", json=cfg).raise_for_status().json()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Review", "one", agent=agent["id"])
    api.put(
        "/api/agents/" + agent["id"],
        json=cfg
        | {
            "model_connection": second["id"],
            "instructions": "New scope",
        },
    ).raise_for_status()
    store.enqueue(owner, "Review", "one", agent=agent["id"])
    run = store.claim()
    assert run["model"] == "qwen"
    store.finish(run, "completed", "Reviewed change X")
    store.enqueue(owner, "Explain X", "two", thread=task["thread_id"])
    next_run = store.claim()
    assert next_run["model"] == "glm" and next_run["instructions"] == "First scope"
    assert next_run["thread_id"] == task["thread_id"]
    assert any("Reviewed change X" in m["text"] for m in next_run["history"])


def test_default_routing_delegation_and_internal_continuation(workspace):
    store, api, _ = workspace
    owner = {"id": "owner", "ws": "workspace"}
    qwen = connection(api, "qwen", default=True)
    glm = connection(api, "glm")
    child = store.save_agent(
        owner,
        {
            "name": "Specialist",
            "instructions": "Analyze",
            "tools": [],
            "model": "",
            "model_connection": glm["id"],
        },
    )
    parent = store.save_agent(
        owner,
        {
            "name": "Project",
            "instructions": "Delegate",
            "tools": [],
            "model": "",
            "delegate_ids": [child["id"]],
        },
    )
    task = store.enqueue(owner, "Project task", "routing")
    route = store.claim()
    assert route["candidates"] and route["connection_id"] == qwen["id"]
    update = {"name": "Hosted", "model": "glm", "base_url": glm["base_url"], "default": True}
    api.put("/api/model-connections/" + glm["id"], json=update).raise_for_status()
    candidate = next(a for a in route["candidates"] if a["id"] == parent["id"])
    assert store.bind_route(route, candidate)
    assert route["connection_id"] == glm["id"]
    delegates = store.delegate_candidates(route)
    assert len(delegates) == 1 and delegates[0]["id"] == child["id"]
    assert delegates[0]["model_binding"]["model"] == "glm"
    api.put(
        "/api/model-connections/" + glm["id"],
        json=update | {"model": "renamed-model", "default": False},
    ).raise_for_status()
    # Current bound run keeps its pinned revision for both parent and specialist.
    assert store.delegate_candidates(route)[0]["model_binding"]["model"] == "glm"
    store.finish(route, "completed", "Summary")
    store.enqueue(owner, "Continue", "next", thread=task["thread_id"])
    next_run = store.claim()
    assert next_run["model"] == store.cfg.default_model
    assert store.delegate_candidates(next_run)[0]["model_binding"]["model"] == "renamed-model"


def test_legacy_pending_work_and_replacement_worker(workspace, monkeypatch):
    from agentos.model_connections import provider

    store, api, _ = workspace
    owner = {"id": "owner", "ws": "workspace"}
    first = connection(api, "qwen", "disposable-key", True)
    old = store.save_agent(
        owner, {"name": "Legacy", "tools": [], "instructions": "Help", "model": "old-model"}
    )
    task = store.enqueue(owner, "First", "legacy", agent=old["id"])
    with store.connection(True) as db:
        db.execute("DELETE FROM run_model_bindings")
    store.initialize()
    run = store.claim()
    assert run["model"] == "old-model" and run["revision"] is None
    store.finish(run, "completed", "Old result")
    store.save_agent(owner, old | {"model_connection": first["id"]}, old["id"])
    store.enqueue(owner, "Follow up", "later", thread=task["thread_id"])
    run = store.claim()
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (run["id"],))
    connection(api, "glm", default=True)
    replacement = Store(store.cfg)
    recovered = replacement.claim()
    assert recovered["revision"] == run["revision"]
    assert provider(replacement, recovered["revision"]) == (first["base_url"], "disposable-key")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    from agentos.store import Problem

    with pytest.raises(Problem, match="credential_key_invalid"):
        provider(replacement, recovered["revision"])


def test_followup_answer_uses_new_default(workspace):
    store, api, _ = workspace
    who = {"id": "owner", "ws": "workspace"}
    qwen = connection(api, "qwen", default=True)
    task = store.enqueue(who, "Ask me which file", "start", agent="general")
    waiting = store.claim()
    assert waiting["connection_id"] == qwen["id"]
    store.finish(waiting, "waiting", "Which file?")
    question = store.thread(who, task["thread_id"])["question_id"]
    glm = connection(api, "glm", default=True)
    store.enqueue(who, "README", "answer", thread=task["thread_id"], question=question)
    answer = store.claim()
    assert answer["connection_id"] == glm["id"] and answer["input"] == "README"


def test_optional_connection_prices_and_cache_coverage(workspace):
    store, api, _ = workspace
    conn = connection(api, "reviewer", default=True)
    payload = {k: conn[k] for k in ("name", "model", "base_url")} | {"default": True}
    url = "/api/model-connections/" + conn["id"]
    rates = {"input_rate": 1, "cached_rate": 0, "output_rate": 2}
    assert api.put(url, json=payload | rates).raise_for_status().json()["cached_rate"] == 0
    assert api.put(url, json=payload).json()["input_rate"] == 1
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "First", "one", agent="general")
    run = store.claim()
    api.put(url, json=payload | {"input_rate": 3}).raise_for_status()
    store.model_call(run, "a", "provider-alias", 1000, 100, 200)
    store.model_call(run, "a", "provider-alias", 1000, 100, 200)
    store.finish(run, "completed", "done")
    store.enqueue(owner, "Again", "two", thread=task["thread_id"])
    run = store.claim()
    store.model_call(run, "b", "provider-alias", 100, 10)
    store.model_call(run, "c", "provider-alias", 100, 10, 0)
    usage = api.get("/api/usage").json()
    assert usage["estimated_usd"] == pytest.approx(.00164)
    assert usage["cached_input"] == 200 and usage["uncached_input"] == 900
    assert usage["cache_partial"] and usage["models"][0]["cache_partial"]
    assert api.put(url, json=payload | {"input_rate": None}).json()["input_rate"] is None


def test_context_window_persistence_and_lean_schema_migration(workspace):
    store, api, _ = workspace
    created = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Hosted GLM",
                "base_url": "https://glm.example/v1",
                "model": "glm-5.4",
                "context_window": 64000,
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    assert created["context_window"] == 64000
    renamed = (
        api.put(
            "/api/model-connections/" + created["id"],
            json={
                "name": "Hosted GLM 64k",
                "base_url": "https://glm.example/v1",
                "model": "glm-5.4",
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    assert renamed["context_window"] == 64000
    listed = api.get("/api/models").raise_for_status().json()
    assert any(item["id"] == created["id"] and item["context_window"] == 64000 for item in listed)
    cleared = (
        api.put(
            "/api/model-connections/" + created["id"],
            json={
                "name": "Hosted GLM Default",
                "base_url": "https://glm.example/v1",
                "model": "glm-5.4",
                "context_window": None,
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    assert cleared["context_window"] == 128000

    # Verify lean tables, new columns, idempotent re-initialization, and delegate version pinning.
    owner = {"id": "owner", "ws": "workspace"}
    specialist = store.save_agent(
        owner, {"name": "Spec", "instructions": "v1", "tools": [], "model": ""}
    )
    parent = store.save_agent(
        owner,
        {
            "name": "Parent",
            "instructions": "Coord",
            "tools": [],
            "model": "",
            "delegate_ids": [specialist["id"]],
        },
    )
    task = store.enqueue(owner, "Check pinned delegate", "pin-1", agent=parent["id"])
    store.save_agent(
        owner, {"name": "Spec", "instructions": "v2", "tools": [], "model": ""}, specialist["id"]
    )
    store.initialize()
    with store.connection() as db:
        tables = {
            r["table_name"]
            for r in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
            )
        }
        assert {
            "version_reasoning_policy",
            "model_cooldowns",
            "task_delegate_versions",
            "pending_tool_writes",
        }.issubset(tables)
        pinned = db.execute(
            "SELECT version FROM task_delegate_versions WHERE task=%s AND delegate=%s",
            (task["id"], specialist["id"]),
        ).fetchone()
        assert pinned is not None and pinned["version"] == 1
