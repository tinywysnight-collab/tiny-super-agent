import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from legacy_delegation import historical_definition, historical_task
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
        from agentos.crypto import decrypt_secret

        assert decrypt_secret(token, context="model_connections") == fake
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
        assert decrypt_secret(current, context="model_connections") == replacement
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
        },
    )
    historical_definition(store, parent, [child])
    task = store.enqueue(owner, "Project task", "routing")
    route = store.claim()
    assert route["candidates"] and route["connection_id"] == qwen["id"]
    update = {"name": "Hosted", "model": "glm", "base_url": glm["base_url"], "default": True}
    api.put("/api/model-connections/" + glm["id"], json=update).raise_for_status()
    candidate = next(a for a in route["candidates"] if a["id"] == parent["id"])
    assert store.bind_route(route, candidate)
    assert route["connection_id"] == glm["id"]
    api.put(
        "/api/model-connections/" + glm["id"],
        json=update | {"model": "renamed-model", "default": False},
    ).raise_for_status()
    store.finish(route, "completed", "Summary")
    store.enqueue(owner, "Continue", "next", thread=task["thread_id"])
    next_run = store.claim()
    assert next_run["model"] == store.cfg.default_model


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
        },
    )
    task = store.enqueue(owner, "Check pinned delegate", "pin-1", agent=parent["id"])
    historical_task(store, task, parent, [specialist])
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


def test_protocol_revisions_secret_clearing_binding_boundary_and_schema_upgrade(
    workspace, pg_dsn_factory
):
    import psycopg

    from agentos.model_connections import binding, provider

    store, api, _master = workspace
    owner = {"id": "owner", "ws": "workspace"}

    # 1. Create openai, anthropic, and gemini connections; reject unknown protocol with 422.
    bad_create = api.post(
        "/api/model-connections",
        json={
            "name": "Bad Bedrock",
            "protocol": "bedrock",
            "base_url": "https://bedrock.example",
            "model": "claude",
        },
    )
    assert bad_create.status_code == 422

    c_openai = (
        api.post(
            "/api/model-connections",
            json={
                "name": "OpenAI Main",
                "protocol": "openai",
                "base_url": "https://api.openai.example/v1",
                "model": "gpt-5.4",
                "api_key": "sk-conn-openai",
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    c_claude = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Claude Primary",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.example",
                "model": "claude-sonnet-4-6",
                "api_key": "sk-ant-conn-claude",
            },
        )
        .raise_for_status()
        .json()
    )
    c_gemini = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Gemini Pro",
                "protocol": "gemini",
                "base_url": "https://gemini.example",
                "model": "gemini-2.5-pro",
                "api_key": "AIzaSyConnGeminiKey0123456789",
            },
        )
        .raise_for_status()
        .json()
    )
    assert c_openai["protocol"] == "openai" and c_openai["configured"] is True
    assert c_claude["protocol"] == "anthropic" and c_claude["configured"] is True
    assert c_gemini["protocol"] == "gemini" and c_gemini["configured"] is True

    # 2. Rename omitting `protocol` and `api_key` preserves both `"anthropic"` and secret.
    renamed = (
        api.put(
            f"/api/model-connections/{c_claude['id']}",
            json={
                "name": "Claude Primary Renamed",
                "base_url": "https://api.anthropic.example",
                "model": "claude-sonnet-4-6",
            },
        )
        .raise_for_status()
        .json()
    )
    assert renamed["protocol"] == "anthropic" and renamed["configured"] is True

    # Pin an in-flight Run R1 to this Anthropic revision.
    agent = store.save_agent(
        owner,
        {
            "name": "Claude Worker",
            "instructions": "Work",
            "tools": [],
            "model_connection": c_claude["id"],
        },
    )
    task = store.enqueue(owner, "Pinned turn", "pin-proto-1", agent=agent["id"])
    r1 = store.claim()
    assert r1 is not None
    assert r1["protocol"] == "anthropic"
    pinned_rev = int(r1["revision"])

    # Verify binding() strictly omits base_url and secrets while exposing non-sensitive protocol.
    with store.connection() as db:
        b_meta = binding(db, r1["id"], "agent")
    assert b_meta["protocol"] == "anthropic"
    assert "base_url" not in b_meta
    assert "secret" not in b_meta
    assert "api_key" not in b_meta
    assert provider(store, pinned_rev) == ("https://api.anthropic.example", "sk-ant-conn-claude")

    # 3. Changing `protocol` ONLY (even with identical `base_url`) without `api_key` clears secret!
    switched_proto_only = (
        api.put(
            f"/api/model-connections/{c_claude['id']}",
            json={
                "name": "Claude Switched Protocol",
                "protocol": "gemini",
                "base_url": "https://api.anthropic.example",
                "model": "gemini-2.5-pro",
            },
        )
        .raise_for_status()
        .json()
    )
    assert switched_proto_only["protocol"] == "gemini"
    assert switched_proto_only["configured"] is False

    # Invalid protocol on PUT returns 422 without publishing a revision.
    with store.connection() as db:
        rev_before_bad = db.execute(
            "SELECT current_revision FROM model_connections WHERE id = %s",
            (c_claude["id"],),
        ).fetchone()["current_revision"]
    bad_edit = api.put(
        f"/api/model-connections/{c_claude['id']}",
        json={
            "name": "Claude Bad",
            "protocol": "bedrock",
            "base_url": "https://api.anthropic.example",
            "model": "claude-sonnet-4-6",
        },
    )
    assert bad_edit.status_code == 422
    with store.connection() as db:
        rev_after_bad = db.execute(
            "SELECT current_revision FROM model_connections WHERE id = %s",
            (c_claude["id"],),
        ).fetchone()["current_revision"]
    assert rev_after_bad == rev_before_bad

    # Pinned Run R1 STILL resolves its immutable Anthropic revision and secret!
    with store.connection() as db:
        assert binding(db, r1["id"], "agent")["protocol"] == "anthropic"
    assert provider(store, pinned_rev) == ("https://api.anthropic.example", "sk-ant-conn-claude")
    store.finish(r1, "completed", "Done turn 1")

    # Subsequent follow-up Run R2 in the same thread binds the new keyless Gemini revision.
    store.enqueue(owner, "Follow-up turn", "pin-proto-2", thread=task["thread_id"])
    r2 = store.claim()
    assert r2 is not None
    assert r2["protocol"] == "gemini"
    assert r2["revision"] != pinned_rev
    assert provider(store, int(r2["revision"])) == ("https://api.anthropic.example", None)

    # 4. Pre-upgrade schema migration test: seed a legacy connection + pinned run R0, drop the
    # `protocol` column & constraint to simulate a pre-upgrade DB, and run `initialize_schema()` twice.
    upg_dsn = pg_dsn_factory()
    upg_store = Store(Settings(upg_dsn, password="testing-secret"))
    upg_store.initialize()
    t0 = upg_store.enqueue(owner, "Pre-upgrade waiting", "r0-req", agent="general")
    with upg_store.connection(True) as db:
        db.execute(
            "ALTER TABLE model_connection_revisions DROP CONSTRAINT IF EXISTS model_connection_revisions_protocol_check"
        )
        db.execute("ALTER TABLE model_connection_revisions DROP COLUMN IF EXISTS protocol")
        db.execute(
            "INSERT INTO model_connections (id, ws, current_revision) VALUES ('leg_c', 'workspace', 0)"
        )
        rev0 = db.execute(
            """INSERT INTO model_connection_revisions (connection, name, base_url, model)
               VALUES ('leg_c', 'Legacy OpenAI', 'https://legacy.example/v1', 'gpt-4o')
               RETURNING revision"""
        ).fetchone()["revision"]
        db.execute("UPDATE model_connections SET current_revision = %s WHERE id = 'leg_c'", (rev0,))
        r0_id = db.execute("SELECT id FROM runs WHERE task = %s", (t0["id"],)).fetchone()["id"]
        db.execute(
            """INSERT INTO run_model_bindings (run, stage, revision, model)
               VALUES (%s, 'agent', %s, 'gpt-4o')
               ON CONFLICT (run, stage) DO UPDATE SET revision = EXCLUDED.revision, model = EXCLUDED.model""",
            (r0_id, rev0),
        )
    # Run initialize_schema() twice to prove idempotency and non-mutation of R0's pinned revision.
    upg_store.initialize_schema()
    upg_store.initialize_schema()
    with upg_store.connection(True) as db:
        col_row = db.execute(
            "SELECT protocol FROM model_connection_revisions WHERE revision = %s", (rev0,)
        ).fetchone()
        assert col_row is not None and col_row["protocol"] == "openai"
        assert binding(db, r0_id, "agent")["protocol"] == "openai"
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                """INSERT INTO model_connection_revisions (connection, name, protocol, base_url, model)
                   VALUES ('leg_c', 'Bad', 'bedrock', 'https://bad.example', 'm')"""
            )


def test_ui_protocol_controls_localization_symmetry_and_asset_hashes() -> None:
    import hashlib
    import re
    from pathlib import Path
    from urllib.parse import urlsplit

    static_dir = Path(__file__).resolve().parents[1] / "src/agentos/static"
    models_js = (static_dir / "models.js").read_text(encoding="utf-8")
    workspace_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    strings_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    readme_md = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")

    # 1. Agent `api_compatibility` UI control and submission logic must be retired completely.
    assert 'name="api_compatibility"' not in models_js
    assert "api_compatibility" not in models_js
    assert "api_compatibility" not in workspace_js
    assert "claude_api_not_supported" not in strings_js

    # 2. Model Connections must expose localized `protocol` selector, canonical defaults, and read-only display.
    assert 'name="protocol"' in models_js
    for proto_val, default_url in (
        ("openai", "https://api.openai.com/v1"),
        ("anthropic", "https://api.anthropic.com"),
        ("gemini", "https://generativelanguage.googleapis.com"),
    ):
        assert f'["{proto_val}",' in models_js
        assert default_url in models_js

    # 3. `strings.js` must define localized English and Simplified Chinese protocol copy symmetrically.
    en_part, zh_part = strings_js.split('"zh-CN":', 1)
    for key in (
        "modelProtocol",
        "protocolOpenai",
        "protocolAnthropic",
        "protocolGemini",
        "protocolUrlHintOpenai",
        "protocolUrlHintAnthropic",
        "protocolUrlHintGemini",
        "replaceKeyOnEndpointChange",
    ):
        assert f"{key}:" in en_part, f"Missing {key} in copy.en"
        assert f"{key}:" in zh_part, f"Missing {key} in copy['zh-CN']"
    assert '"OpenAI-compatible"' in en_part
    assert '"OpenAI 兼容"' in zh_part

    # 4. Static cache-bust query hashes (`?v=<sha256[:12]>`) must match actual asset bytes.
    urls = [u for u in re.findall(r'(?:href|src)="(/assets/[^"]+)"', index_html) if "?" in u]
    urls.extend(re.findall(r'from "(\./[^"]+)"', workspace_js))
    for url in urls:
        parsed = urlsplit(url)
        asset_name = Path(parsed.path).name
        digest = hashlib.sha256((static_dir / asset_name).read_bytes()).hexdigest()[:12]
        assert parsed.query == f"v={digest}", f"Stale cache-bust hash on {url} (expected v={digest})"

    # 5. README.md documents native `openai`, `anthropic`, and `gemini` connections without active `api_compatibility`.
    assert "`anthropic`" in readme_md and "`gemini`" in readme_md
    assert "(`api_compatibility`," not in readme_md


def test_put_empty_string_null_omitted_and_replacement_api_key_matrix(workspace):
    from agentos.model_connections import provider

    store, api, _key = workspace

    def _cur_rev(cid: str) -> int:
        with store.connection() as db:
            row = db.execute(
                "SELECT current_revision FROM model_connections WHERE id = %s",
                (cid,),
            ).fetchone()
            assert row is not None
            return int(row["current_revision"])

    for proto, base_url, model_name, init_key, next_key in (
        ("anthropic", "https://api.anthropic.com", "claude-sonnet-4-6", "sk-ant-init-1", "sk-ant-next-2"),
        ("gemini", "https://generativelanguage.googleapis.com", "gemini-2.5-pro", "AIzaSyInit1234567890", "AIzaSyNext0987654321"),
    ):
        created = (
            api.post(
                "/api/model-connections",
                json={
                    "name": f"Conn-{proto}",
                    "protocol": proto,
                    "base_url": base_url,
                    "model": model_name,
                    "api_key": init_key,
                },
            )
            .raise_for_status()
            .json()
        )
        assert created["configured"] is True
        rev_initial = _cur_rev(created["id"])

        # 1. Omitted api_key, null api_key, and explicit empty-string api_key="" on same endpoint+protocol MUST keep configured=True
        for extra_payload in ({}, {"api_key": None}, {"api_key": ""}):
            res_same = (
                api.put(
                    f"/api/model-connections/{created['id']}",
                    json={
                        "name": f"Conn-{proto}",
                        "protocol": proto,
                        "base_url": base_url,
                        "model": model_name,
                        **extra_payload,
                    },
                )
                .raise_for_status()
                .json()
            )
            assert res_same["configured"] is True, (proto, extra_payload)
            rev_same = _cur_rev(created["id"])
            assert provider(store, rev_same)[1] == init_key

        # 2. Non-empty replacement api_key updates current revision while keeping pinned initial revision intact
        res_replaced = (
            api.put(
                f"/api/model-connections/{created['id']}",
                json={
                    "name": f"Conn-{proto}",
                    "protocol": proto,
                    "base_url": base_url,
                    "model": model_name,
                    "api_key": next_key,
                },
            )
            .raise_for_status()
            .json()
        )
        assert res_replaced["configured"] is True
        rev_replaced = _cur_rev(created["id"])
        assert provider(store, rev_initial)[1] == init_key
        assert provider(store, rev_replaced)[1] == next_key

        # 3. Changing base_url with api_key="" clears the secret on the new revision while earlier revisions stay intact
        res_url_changed = (
            api.put(
                f"/api/model-connections/{created['id']}",
                json={
                    "name": f"Conn-{proto}",
                    "protocol": proto,
                    "base_url": f"{base_url}/proxy",
                    "model": model_name,
                    "api_key": "",
                },
            )
            .raise_for_status()
            .json()
        )
        assert res_url_changed["configured"] is False
        rev_changed = _cur_rev(created["id"])
        assert provider(store, rev_changed) == (f"{base_url}/proxy", None)
        assert provider(store, rev_initial)[1] == init_key
        assert provider(store, rev_replaced)[1] == next_key
