import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.store import Settings, Store


@pytest.fixture
def workspace(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        yield store, api


def test_agent_reasoning_fallback_and_harness_limits_lifecycle(workspace):
    _store, api = workspace
    primary = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Primary",
                "base_url": "https://primary.example/v1",
                "model": "glm-5.4",
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    backup = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Backup",
                "base_url": "https://backup.example/v1",
                "model": "qwen-max",
            },
        )
        .raise_for_status()
        .json()
    )

    created = (
        api.post(
            "/api/agents",
            json={
                "name": "Reasoner",
                "instructions": "Think carefully.",
                "tools": [],
                "model_connection": primary["id"],
                "fallback_model_connection": backup["id"],
                "api_compatibility": "openai",
                "reasoning_enabled": True,
                "reasoning_effort": "high",
                "harness_limits": {
                    "max_input_tokens": 500000,
                    "max_model_calls": 40,
                    "max_run_seconds": 600,
                },
            },
        )
        .raise_for_status()
        .json()
    )
    assert created["version"] == 1
    assert "api_compatibility" not in created
    assert created["reasoning_enabled"] is True
    assert created["reasoning_effort"] == "high"
    assert created["fallback_model_connection"] == backup["id"]
    assert created["harness_limits"] == {
        "max_input_tokens": 500000,
        "max_model_calls": 40,
        "max_run_seconds": 600,
    }

    # Partial update omitting reasoning, fallback, and harness_limits must preserve all of them.
    updated = (
        api.put(
            f"/api/agents/{created['id']}",
            json={
                "name": "Reasoner",
                "instructions": "Updated instructions.",
                "tools": [],
            },
        )
        .raise_for_status()
        .json()
    )
    assert updated["version"] == 2
    assert "api_compatibility" not in updated
    assert updated["reasoning_enabled"] is True
    assert updated["reasoning_effort"] == "high"
    assert updated["fallback_model_connection"] == backup["id"]
    assert updated["harness_limits"] == {
        "max_input_tokens": 500000,
        "max_model_calls": 40,
        "max_run_seconds": 600,
    }

    listed = api.get("/api/agents").raise_for_status().json()
    found = next(a for a in listed if a["id"] == created["id"])
    assert "api_compatibility" not in found
    assert found["reasoning_enabled"] is True
    assert found["reasoning_effort"] == "high"
    assert found["fallback_model_connection"] == backup["id"]
    assert found["harness_limits"]["max_model_calls"] == 40

    # Invalid fallback connection is rejected.
    bad = api.put(
        f"/api/agents/{created['id']}",
        json={
            "name": "Reasoner",
            "instructions": "Updated instructions.",
            "tools": [],
            "fallback_model_connection": "nonexistent",
        },
    )
    assert bad.status_code == 422


def test_per_turn_reasoning_override_and_inline_verify_directive(workspace):
    store, api = workspace
    agent = next(a for a in api.get("/api/agents").json() if a["id"] == "general")
    task = (
        api.post(
            "/api/tasks",
            json={
                "text": "Summarize the status.\n/verify Must cite exact status ID.",
                "request_id": "req-verify-1",
                "agent_id": agent["id"],
                "reasoning_effort": "low",
            },
        )
        .raise_for_status()
        .json()
    )
    assert task["rubric"] == "Must cite exact status ID."
    # Idempotent retry with identical request_id and raw text returns the same task.
    retry = (
        api.post(
            "/api/tasks",
            json={
                "text": "Summarize the status.\n/verify Must cite exact status ID.",
                "request_id": "req-verify-1",
                "agent_id": agent["id"],
                "reasoning_effort": "low",
            },
        )
        .raise_for_status()
        .json()
    )
    assert retry["id"] == task["id"]

    claimed = store.claim()
    assert claimed is not None
    assert claimed["input"] == "Summarize the status."
    assert claimed["rubric"] == "Must cite exact status ID."
    assert claimed["reasoning_effort"] == "low"
    assert claimed["history"][0]["text"] == "Summarize the status."

    # Fenced code blocks containing /verify are NOT stripped as directives.
    fenced_text = "Explain this snippet:\n```text\n/verify inside code block\n```"
    fenced = (
        api.post(
            "/api/tasks",
            json={
                "text": fenced_text,
                "request_id": "req-fenced-1",
                "agent_id": agent["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    assert fenced["rubric"] is None

    # Empty /verify or prompt with only /verify is rejected with 422.
    assert (
        api.post(
            "/api/tasks",
            json={"text": "Do work\n/verify   ", "request_id": "bad-1", "agent_id": agent["id"]},
        ).status_code
        == 422
    )
    assert (
        api.post(
            "/api/tasks",
            json={"text": "/verify only rubric", "request_id": "bad-2", "agent_id": agent["id"]},
        ).status_code
        == 422
    )


async def test_reasoning_wire_execution_fallback_and_claude_rejection(workspace):
    from agentos.runtime import ChatModel, Worker

    store, api = workspace
    conn = (
        api.post(
            "/api/model-connections",
            json={
                "name": "GLM",
                "base_url": "https://glm.example/v1",
                "model": "glm-5.4",
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    agent = (
        api.post(
            "/api/agents",
            json={
                "name": "Reasoner",
                "instructions": "Be concise.",
                "tools": [],
                "model_connection": conn["id"],
                "api_compatibility": "openai",
                "reasoning_enabled": True,
                "reasoning_effort": "medium",
            },
        )
        .raise_for_status()
        .json()
    )

    import json

    import httpx

    seen_efforts: list[str | None] = []

    def provider(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_efforts.append(body.get("reasoning_effort"))
        if len(seen_efforts) == 2 and "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: reasoning_effort"}})
        return httpx.Response(
            200,
            json={
                "id": "call-1",
                "model": "glm-5.4",
                "choices": [{"message": {"content": "4"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    t1 = api.post(
        "/api/tasks",
        json={
            "text": "2+2",
            "request_id": "turn-override",
            "agent_id": agent["id"],
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()
    t2 = api.post(
        "/api/tasks",
        json={
            "text": "3+3",
            "request_id": "turn-strip",
            "agent_id": agent["id"],
        },
    ).raise_for_status().json()

    async def noop_tool(name: str, args: dict) -> object:
        return {}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), noop_tool)
        assert await worker.once()
        assert await worker.once()

    assert seen_efforts == ["high", "medium", None]
    d1 = api.get("/api/threads/" + t1["thread_id"]).raise_for_status().json()
    d2 = api.get("/api/threads/" + t2["thread_id"]).raise_for_status().json()
    assert d1["status"] == "completed" and d2["status"] == "completed"
    req_event = next(e["data"] for e in d1["execution_log"][0]["events"] if e["kind"] == "model_request")
    assert req_event["reasoning_effort"] == "high"

    # Historical `'claude'` api_compatibility rows execute normally under the bound connection's protocol.
    claude_agent = (
        api.post(
            "/api/agents",
            json={
                "name": "ClaudeAgent",
                "instructions": "Hi",
                "tools": [],
                "model_connection": conn["id"],
                "api_compatibility": "claude",
            },
        )
        .raise_for_status()
        .json()
    )
    assert "api_compatibility" not in claude_agent
    with store.connection(True) as db:
        db.execute(
            "UPDATE version_reasoning_policy SET api_compatibility = 'claude' WHERE agent = %s AND version = %s",
            (claude_agent["id"], claude_agent["version"]),
        )
    t3 = api.post(
        "/api/tasks",
        json={"text": "Hello", "request_id": "claude-run", "agent_id": claude_agent["id"]},
    ).raise_for_status().json()
    before_calls = len(seen_efforts)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), noop_tool).once()
    assert len(seen_efforts) == before_calls + 1
    d3 = api.get("/api/threads/" + t3["thread_id"]).raise_for_status().json()
    assert d3["status"] == "completed"
    assert d3["messages"][-1]["text"] == "4"


async def test_cross_worker_quota_cooldown_and_fallback_failover(workspace):
    import json

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api = workspace
    primary = (
        api.post(
            "/api/model-connections",
            json={
                "name": "PrimaryA",
                "base_url": "https://primary-a.example/v1",
                "model": "primary-model",
                "input_rate": 10.0,
                "output_rate": 20.0,
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    backup = (
        api.post(
            "/api/model-connections",
            json={
                "name": "BackupB",
                "base_url": "https://backup-b.example/v1",
                "model": "backup-model",
                "input_rate": 1.0,
                "output_rate": 2.0,
            },
        )
        .raise_for_status()
        .json()
    )
    agent_with_fb = (
        api.post(
            "/api/agents",
            json={
                "name": "Resilient",
                "instructions": "Answer.",
                "tools": [],
                "model_connection": primary["id"],
                "fallback_model_connection": backup["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    agent_no_fb = (
        api.post(
            "/api/agents",
            json={
                "name": "Fragile",
                "instructions": "Answer.",
                "tools": [],
                "model_connection": primary["id"],
            },
        )
        .raise_for_status()
        .json()
    )

    hits: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        host = request.url.host or ""
        hits.append(host)
        if "primary-a" in host:
            return httpx.Response(
                429,
                json={"error": {"message": "Insufficient quota: account credit balance exhausted"}},
            )
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "fb-ok",
                "model": body["model"],
                "choices": [{"message": {"content": "Answered by backup."}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
        )

    async def noop_tool(name: str, args: dict) -> object:
        return {}

    # Task 1 on Worker 1 hits quota exhaustion on PrimaryA -> opens cooldown and fails over to BackupB.
    t1 = api.post(
        "/api/tasks",
        json={"text": "First", "request_id": "q-1", "agent_id": agent_with_fb["id"]},
    ).raise_for_status().json()
    # Task 2 on Worker 2 skips PrimaryA immediately (0 new hits to primary-a!) and uses BackupB.
    t2 = api.post(
        "/api/tasks",
        json={"text": "Second", "request_id": "q-2", "agent_id": agent_with_fb["id"]},
    ).raise_for_status().json()
    # Task 3 on Worker 3 without fallback fails fast without retrying PrimaryA.
    t3 = api.post(
        "/api/tasks",
        json={"text": "Third", "request_id": "q-3", "agent_id": agent_no_fb["id"]},
    ).raise_for_status().json()

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), noop_tool).once()
        assert hits == ["primary-a.example", "backup-b.example"]
        assert await Worker(store, ChatModel(http), noop_tool).once()
        assert hits == ["primary-a.example", "backup-b.example", "backup-b.example"]
        assert await Worker(store, ChatModel(http), noop_tool).once()
        assert hits == ["primary-a.example", "backup-b.example", "backup-b.example"]

    d1 = api.get("/api/threads/" + t1["thread_id"]).json()
    d2 = api.get("/api/threads/" + t2["thread_id"]).json()
    d3 = api.get("/api/threads/" + t3["thread_id"]).json()
    assert d1["status"] == "completed" and d2["status"] == "completed"
    assert any(e["kind"] == "model_cooldown" for e in d2["execution_log"][0]["events"])
    assert any(e["kind"] == "model_fallback" for e in d2["execution_log"][0]["events"])
    assert d2["usage"]["estimated_usd"] == pytest.approx(0.002)
    assert d3["status"] == "failed" and d3["messages"][-1]["text"] == "model_quota_credit"


def test_legacy_claude_api_compatibility_omitted_and_no_version_bump_on_rename(workspace):
    store, api = workspace
    conn = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Claude Conn",
                "base_url": "https://claude.example",
                "model": "claude-sonnet-4-6",
                "default": True,
            },
        )
        .raise_for_status()
        .json()
    )
    created = (
        api.post(
            "/api/agents",
            json={
                "name": "Legacy Claude Bot",
                "instructions": "Initial v1",
                "tools": [],
                "model_connection": conn["id"],
                "api_compatibility": "claude",
            },
        )
        .raise_for_status()
        .json()
    )
    assert "api_compatibility" not in created
    assert created["version"] == 1

    # Bump once to version 2 and seed historical `'claude'` in `version_reasoning_policy`.
    v2 = (
        api.put(
            f"/api/agents/{created['id']}",
            json={
                "name": "Legacy Claude Bot",
                "instructions": "Instructions at v2",
                "tools": [],
                "model_connection": conn["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    assert v2["version"] == 2
    assert "api_compatibility" not in v2
    with store.connection(True) as db:
        db.execute(
            "UPDATE version_reasoning_policy SET api_compatibility = 'claude' WHERE agent = %s AND version = 2",
            (created["id"],),
        )

    # Rename-only PUT omitting api_compatibility MUST keep version == 2!
    r_rename = (
        api.put(
            f"/api/agents/{created['id']}",
            json={
                "name": "Legacy Claude Bot Renamed",
                "instructions": "Instructions at v2",
                "tools": [],
                "model_connection": conn["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    assert r_rename["version"] == 2
    assert "api_compatibility" not in r_rename

    # Identical resave sending legacy `"api_compatibility": "openai"` or `"claude"` MUST also keep version == 2!
    for compat_val in ("claude", "openai"):
        r_noop = (
            api.put(
                f"/api/agents/{created['id']}",
                json={
                    "name": "Legacy Claude Bot Renamed",
                    "instructions": "Instructions at v2",
                    "tools": [],
                    "model_connection": conn["id"],
                    "api_compatibility": compat_val,
                },
            )
            .raise_for_status()
            .json()
        )
        assert r_noop["version"] == 2
        assert "api_compatibility" not in r_noop

    patched = (
        api.patch(f"/api/agents/{created['id']}", json={"name": "Legacy Claude Patched"})
        .raise_for_status()
        .json()
    )
    assert patched["version"] == 2
    assert "api_compatibility" not in patched
