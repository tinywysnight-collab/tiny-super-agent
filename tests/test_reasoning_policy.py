"""Tests for Agent reasoning defaults, per-turn overrides, and API compatibility."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

OWNER = {"id": "owner", "ws": "workspace"}


@pytest.fixture
def workspace(tmp_path: Path) -> Store:
    store = Store(Settings(tmp_path / "reasoning.sqlite3", password="test"))
    store.initialize()
    return store


def _login(client: TestClient) -> dict[str, str]:
    headers = {"x-workspace-request": "1"}
    r = client.post("/api/login", json={"username": "owner", "password": "test"}, headers=headers)
    assert r.status_code == 200
    return headers


def test_rea01_agent_reasoning_and_api_compatibility_api_versioning(workspace: Store) -> None:
    app = create_app(workspace)
    with TestClient(app) as client:
        headers = _login(client)
        created = client.post(
            "/api/agents",
            json={
                "name": "Reasoner",
                "instructions": "Be concise.",
                "tools": [],
                "api_compatibility": "openai",
                "reasoning_enabled": True,
                "reasoning_effort": "low",
            },
            headers=headers,
        )
        assert created.status_code == 200
        agent = created.json()
        assert agent["version"] == 1
        assert agent["api_compatibility"] == "openai"
        assert agent["reasoning_enabled"] is True
        assert agent["reasoning_effort"] == "low"
        assert "history_budget_fraction" not in agent
        schema = app.openapi()["components"]["schemas"]["Definition"]
        assert "history_budget_fraction" not in schema["properties"]
        with workspace.connection() as db:
            assert [r["name"] for r in db.execute("PRAGMA table_info(version_model_policy)")] == [
                "agent",
                "version",
                "fallback",
            ]

        # Partial PUT omitting reasoning fields preserves them without bumping version
        same = client.put(
            f"/api/agents/{agent['id']}",
            json={"name": "Reasoner", "instructions": "Be concise.", "tools": []},
            headers=headers,
        )
        assert same.status_code == 200
        assert same.json()["version"] == 1
        assert same.json()["reasoning_enabled"] is True
        assert same.json()["reasoning_effort"] == "low"

        # Updating reasoning_effort to max bumps version
        updated = client.put(
            f"/api/agents/{agent['id']}",
            json={
                "name": "Reasoner",
                "instructions": "Be concise.",
                "tools": [],
                "reasoning_effort": "max",
            },
            headers=headers,
        )
        assert updated.status_code == 200
        assert updated.json()["version"] == 2
        assert updated.json()["reasoning_effort"] == "max"
        assert updated.json()["reasoning_enabled"] is True


def test_history_setting_upgrade_preserves_versions_and_bound_models(
    workspace: Store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    with TestClient(create_app(workspace), headers={"X-Workspace-Request": "1"}) as client:
        _login(client)
        primary, fallback = [
            client.post(
                "/api/model-connections",
                json={
                    "name": name,
                    "model": name,
                    "base_url": "https://model.example",
                    "context_window": window,
                },
            )
            .raise_for_status()
            .json()["id"]
            for name, window in (("Alpha", 128000), ("Beta", 32000))
        ]
        definition = {
            "name": "Reader",
            "instructions": "Read.",
            "tools": [],
            "model_connection": primary,
            "fallback_model_connection": fallback,
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        }
        agent = client.post("/api/agents", json=definition).raise_for_status().json()["id"]
        thread = workspace.enqueue(OWNER, "Hello", "first", agent=agent)["thread_id"]
        run = workspace.claim()
        assert run is not None
        workspace.model_call(run, "one", "Alpha", 8, 2)
        workspace.finish(run, "completed", "Hello.")
        target = f"/api/agents/{agent}"
        revised = definition | {"instructions": "Read carefully."}
        assert client.put(target, json=revised).raise_for_status().json()["version"] == 2
        before = workspace.thread(OWNER, thread)
        with workspace.connection(True) as db:
            # Recreate the legacy layout on the populated test database.
            db.execute(
                "ALTER TABLE version_model_policy ADD COLUMN history_fraction REAL NOT NULL DEFAULT 0.8"
            )
            db.execute("UPDATE version_model_policy SET history_fraction=0.4 WHERE version=2")

        for _ in range(2):
            Store(workspace.cfg).initialize()
            with workspace.connection() as db:
                assert not list(db.execute("PRAGMA foreign_key_check"))
                policies = db.execute(
                    "SELECT * FROM version_model_policy WHERE agent=? ORDER BY version", (agent,)
                )
                assert list(map(tuple, policies)) == [(agent, 1, fallback), (agent, 2, fallback)]
                bindings = db.execute(
                    """SELECT stage, model, tokens FROM run_model_bindings
                       JOIN model_context_windows USING(revision) WHERE run=? ORDER BY stage""",
                    (run["id"],),
                )
                assert list(map(tuple, bindings)) == [
                    ("agent", "Alpha", 128000),
                    ("fallback", "Beta", 32000),
                ]
            assert workspace.thread(OWNER, thread) == before

        agents = client.get("/api/agents").raise_for_status().json()
        assert all("history_budget_fraction" not in row for row in agents)
        saved = next(row for row in agents if row["id"] == agent)
        assert saved["version"] == 2 and all(saved[k] == v for k, v in revised.items())
        stale = revised | {"history_budget_fraction": 0.6}
        assert client.put(target, json=stale).status_code == 422
        assert client.post("/api/agents", json=stale).status_code == 422
        assert client.get("/api/agents").json() == agents
        assert client.put(target, json=revised).raise_for_status().json()["version"] == 2
        edit = {
            "name": "Reader",
            "instructions": "Summarize.",
            "tools": [],
            "model_connection": primary,
        }
        assert client.put(target, json=edit).raise_for_status().json()["version"] == 3
        latest = next(row for row in client.get("/api/agents").json() if row["id"] == agent)
        assert latest["fallback_model_connection"] == fallback
        assert latest["reasoning_enabled"] and latest["reasoning_effort"] == "high"


@pytest.mark.asyncio
async def test_rea02_default_and_per_turn_reasoning_effort_override(workspace: Store) -> None:
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "Reasoner",
            "instructions": "Answer directly.",
            "tools": [],
            "model": "",
            "api_compatibility": "openai",
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    )
    t_default = workspace.enqueue(OWNER, "Use default", "req-rea-def", agent=agent["id"])["thread_id"]
    t_override = workspace.enqueue(
        OWNER, "Use low", "req-rea-low", agent=agent["id"], reasoning_effort="low"
    )["thread_id"]

    seen_payloads: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen_payloads.append(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await worker.once()
        assert await worker.once()

    assert seen_payloads[0].get("reasoning_effort") == "medium"
    assert seen_payloads[1].get("reasoning_effort") == "low"
    detail_def = workspace.thread(OWNER, t_default)
    detail_low = workspace.thread(OWNER, t_override)
    assert detail_def["reasoning_enabled"] is True
    assert detail_def["reasoning_effort"] == "medium"
    ev_low = [
        e["data"]
        for e in detail_low["execution_log"][0]["events"]
        if e["kind"] == "model_request"
    ]
    assert ev_low[0]["reasoning_effort"] == "low"

    # Follow-up reply with high override on the same thread
    workspace.enqueue(
        OWNER, "Follow up high", "req-rea-hi", thread=t_override, reasoning_effort="high"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    assert seen_payloads[-1].get("reasoning_effort") == "high"


@pytest.mark.asyncio
async def test_rea02_reasoning_disabled_omits_reasoning_effort(workspace: Store) -> None:
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "NoReason",
            "instructions": "Answer directly.",
            "tools": [],
            "model": "",
            "reasoning_enabled": False,
            "reasoning_effort": "high",
        },
    )
    workspace.enqueue(OWNER, "Hello", "req-rea-off", agent=agent["id"], reasoning_effort="low")
    seen: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hi"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    assert "reasoning_effort" not in seen[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 422])
async def test_rea03_reasoning_effort_fallback(workspace: Store, status_code: int) -> None:
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "FallbackReason",
            "instructions": "Answer directly.",
            "tools": [],
            "model": "",
            "reasoning_enabled": True,
            "reasoning_effort": "low",
        },
    )
    thread = workspace.enqueue(OWNER, "Hello", "req-rea-fb", agent=agent["id"])["thread_id"]
    seen: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        if "reasoning_effort" in payload:
            return httpx.Response(
                status_code,
                json={"error": {"message": "Unknown parameter: reasoning_effort"}},
                request=request,
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "Recovered"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    assert len(seen) == 2
    assert seen[0].get("reasoning_effort") == "low"
    assert "reasoning_effort" not in seen[1]
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Recovered"


@pytest.mark.asyncio
async def test_rea04_claude_api_compatibility_fails_cleanly_without_http(workspace: Store) -> None:
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "ClaudeReserved",
            "instructions": "Answer directly.",
            "tools": [],
            "model": "",
            "api_compatibility": "claude",
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    )
    thread = workspace.enqueue(OWNER, "Hello", "req-rea-claude", agent=agent["id"])["thread_id"]
    called = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "Should not run"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    assert called == 0
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "failed"
    assert detail["messages"][-1]["text"] == "claude_api_not_supported"


def test_rea05_bilingual_strings_and_ui_controls_present() -> None:
    static = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    strings = (static / "strings.js").read_text()
    for key in (
        "apiCompatibility",
        "apiCompatOpenai",
        "apiCompatClaude",
        "reasoningEnabled",
        "reasoningEffort",
        "effortLow",
        "effortMedium",
        "effortHigh",
        "effortMax",
        "claude_api_not_supported",
    ):
        assert strings.count(key + ":") >= 2, f"Missing bilingual string for {key}"
    models_js = (static / "models.js").read_text()
    assert 'name="api_compatibility"' in models_js
    assert 'name="reasoning_enabled"' in models_js
    assert 'name="reasoning_effort"' in models_js
    workspace_js = (static / "workspace.js").read_text()
    assert 'id="reasoning-effort"' in workspace_js
    assert "body.reasoning_effort" in workspace_js
