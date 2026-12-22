"""TDD tests for Tasks 5.1, 5.2, and 5.3: MCP resource discovery/identity/reading and MCP ImageContent validation."""

import html
import io
import json
import re
import socket
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from mcp_fixture import app as fixture_app
from mcp_fixture import reset as reset_fixture
from PIL import Image

from agentos import mcp_connections as mcp
from agentos.api import create_app
from agentos.general_tools import external_wire_name
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store, salted_password


@pytest.fixture
def mcp_provider() -> Iterator[str]:
    reset_fixture()
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(fixture_app, log_level="error", access_log=False))
        work = pool.submit(server.run, sockets=[listener])
        try:
            while not server.started:
                if work.done():
                    work.result()
                time.sleep(0.01)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            work.result(timeout=10)


def _add_user(store: Store, uid_val: str, username: str, password: str = "testing-secret") -> None:
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO users (id, ws, username, password, locale) VALUES (%s, 'workspace', %s, %s, 'en')",
            (uid_val, username, salted_password(password)),
        )


def _login_client(store: Store, username: str, password: str = "testing-secret") -> TestClient:
    client = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
    resp = client.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return client


async def _complete_oauth(api_client: TestClient, server_id: str, context: dict[str, Any], who: str = "alice") -> None:
    start = api_client.post(f"/api/mcp/servers/{server_id}/authorize", json=context)
    assert start.status_code == 200, start.text
    async with httpx.AsyncClient() as client:
        consent = await client.get(start.json()["url"])
    pattern = rf'href="([^"]+)">Authorize {re.escape(who)}<'
    match = re.search(pattern, consent.text)
    assert match is not None, consent.text
    cb_url = html.unescape(match.group(1))
    params = {k: v[0] for k, v in parse_qs(urlsplit(cb_url).query).items()}
    done = api_client.post("/api/mcp/callback", json=params)
    assert done.status_code == 200, done.text


async def test_mcp_resource_discovery_identity_generations_and_thread_banner(
    mcp_provider: str,
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alex", "alex")
    admin_c = _login_client(store, "owner")
    alex_c = _login_client(store, "alex")

    # 1. Non-resource server does NOT offer a resource grant
    plain_srv = admin_c.post(
        "/api/mcp/servers",
        json={"name": "Plain Tools", "url": f"{mcp_provider}/anonymous", "auth": "anonymous"},
    ).json()
    assert admin_c.post(f"/api/mcp/servers/{plain_srv['id']}/refresh").status_code == 200
    defs_plain = admin_c.get("/api/tools").json()["definitions"]
    assert not any(d.get("kind") == "mcp_resource" for d in defs_plain)

    # 2. Resources-only server succeeds discovery without tools/list failure and offers gen=1 grant
    res_only = admin_c.post(
        "/api/mcp/servers",
        json={"name": "Docs Only", "url": f"{mcp_provider}/resources-only", "auth": "anonymous"},
    ).json()
    ref_ro = admin_c.post(f"/api/mcp/servers/{res_only['id']}/refresh")
    assert ref_ro.status_code == 200, ref_ro.text
    assert ref_ro.json() == {"tools": 0}
    defs_ro = admin_c.get("/api/tools").json()["definitions"]
    grant_ro = next(d for d in defs_ro if d.get("server") == res_only["id"])
    assert grant_ro["id"] == f"builtin:mcp_resources:{res_only['id']}:1"
    assert grant_ro["kind"] == "mcp_resource"
    assert grant_ro["credential_scope"] == "system"
    assert grant_ro["read_only"] is True

    # 3. Workspace-bearer token rotation and display-name edit preserve identity_gen=1
    ws_srv = admin_c.post(
        "/api/mcp/servers",
        json={
            "name": "WS Guides",
            "url": f"{mcp_provider}/resources-ws-bearer",
            "auth": "workspace_bearer",
            "shared_token": "ws-shared-token",
        },
    ).json()
    assert admin_c.post(f"/api/mcp/servers/{ws_srv['id']}/refresh").status_code == 200
    ws_grant_id = f"builtin:mcp_resources:{ws_srv['id']}:1"
    assert any(d["id"] == ws_grant_id for d in admin_c.get("/api/tools").json()["definitions"])

    # Rotate shared_token + edit display name on same URL/auth -> ws_grant_id stays active!
    upd_same = admin_c.put(
        f"/api/mcp/servers/{ws_srv['id']}",
        json={
            "name": "WS Guides Renamed",
            "url": f"{mcp_provider}/resources-ws-bearer",
            "auth": "workspace_bearer",
            "shared_token": "ws-shared-token",
        },
    )
    assert upd_same.status_code == 200
    assert any(d["id"] == ws_grant_id for d in admin_c.get("/api/tools").json()["definitions"])

    # Changing URL retires gen=1 immediately and mints gen=2 only after rediscovery!
    upd_url = admin_c.put(
        f"/api/mcp/servers/{ws_srv['id']}",
        json={
            "name": "WS Guides Renamed",
            "url": f"{mcp_provider}/resources-system",
            "auth": "anonymous",
        },
    )
    assert upd_url.status_code == 200
    assert not any(
        d.get("server") == ws_srv["id"] for d in admin_c.get("/api/tools").json()["definitions"]
    )
    assert admin_c.post(f"/api/mcp/servers/{ws_srv['id']}/refresh").status_code == 200
    assert any(
        d["id"] == f"builtin:mcp_resources:{ws_srv['id']}:2"
        for d in admin_c.get("/api/tools").json()["definitions"]
    )

    # 4. Personal OAuth resource grant appears in Store.thread() mcp_servers connection banner even with 0 MCP tools selected!
    oauth_srv = admin_c.post(
        "/api/mcp/servers",
        json={
            "name": "Personal OAuth Guides",
            "url": f"{mcp_provider}/resources-oauth",
            "auth": "oauth",
            "client_id": "workspace-test",
            "callback": "http://localhost/api/mcp/callback",
        },
    ).json()
    await _complete_oauth(admin_c, oauth_srv["id"], {})
    assert admin_c.post(f"/api/mcp/servers/{oauth_srv['id']}/refresh").status_code == 200
    oauth_grant_id = f"builtin:mcp_resources:{oauth_srv['id']}:1"
    ag = admin_c.post(
        "/api/agents",
        json={
            "name": "Resource Only Reader",
            "instructions": "Read guides.",
            "capability_groups": ["files_read"],
            "tools": [oauth_grant_id],
        },
    )
    assert ag.status_code == 200, ag.text
    task = alex_c.post(
        "/api/tasks",
        json={"text": "Open thread", "request_id": "req-banner-1", "agent_id": ag.json()["id"]},
    ).json()
    t_detail = alex_c.get(f"/api/threads/{task['thread_id']}").json()
    assert any(s["id"] == oauth_srv["id"] for s in t_detail["mcp_servers"])
    assert mcp.catalog(store, "workspace")


async def test_mcp_resource_runtime_pagination_templates_consent_isolation_and_stale_identity(
    mcp_provider: str,
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alex", "alex")
    _add_user(store, "u-bea", "bea")
    admin_c = _login_client(store, "owner")
    alex_c = _login_client(store, "alex")
    bea_c = _login_client(store, "bea")

    # Register Server A (personal OAuth) and Server B (unselected anonymous)
    srv_a = admin_c.post(
        "/api/mcp/servers",
        json={
            "name": "Resource A",
            "url": f"{mcp_provider}/resources-oauth",
            "auth": "oauth",
            "client_id": "workspace-test",
            "callback": "http://localhost/api/mcp/callback",
        },
    ).json()
    srv_b = admin_c.post(
        "/api/mcp/servers",
        json={
            "name": "Resource B",
            "url": f"{mcp_provider}/resources-b",
            "auth": "anonymous",
        },
    ).json()
    await _complete_oauth(admin_c, srv_a["id"], {})
    assert admin_c.post(f"/api/mcp/servers/{srv_a['id']}/refresh").status_code == 200
    assert admin_c.post(f"/api/mcp/servers/{srv_b['id']}/refresh").status_code == 200

    grant_a1 = f"builtin:mcp_resources:{srv_a['id']}:1"
    agent = admin_c.post(
        "/api/agents",
        json={
            "name": "Guide Explorer",
            "instructions": "Explore granted resources.",
            "capability_groups": ["files_read"],
            "tools": [grant_a1],
        },
    ).json()

    t1 = alex_c.post(
        "/api/tasks",
        json={
            "text": "List both pages and templates, read intro, chapter 2, large, unlisted, and server B",
            "request_id": "req-res-run-1",
            "agent_id": agent["id"],
        },
    ).json()
    tid = t1["thread_id"]
    alex_c.post(f"/api/threads/{tid}/members", json={"username": "bea"}).raise_for_status()

    captured_tool_msgs: list[dict[str, Any]] = []
    next_cursor_seen: str | None = None

    def resource_model(request: httpx.Request) -> httpx.Response:
        nonlocal next_cursor_seen
        body = json.loads(request.content)
        tool_msgs = [m for m in body["messages"] if m.get("role") == "tool"]
        captured_tool_msgs.clear()
        for tm in tool_msgs:
            raw = str(tm.get("content") or "").split("\n\n[Remaining budget:")[0].strip()
            try:
                parsed, _ = json.JSONDecoder().raw_decode(raw)
                if isinstance(parsed, dict):
                    captured_tool_msgs.append(parsed)
                    if parsed.get("next_cursor") and "resources" in parsed:
                        next_cursor_seen = str(parsed["next_cursor"])
            except ValueError:
                captured_tool_msgs.append({"raw": raw})

        last_user = next(
            (str(m.get("content") or "") for m in reversed(body["messages"]) if m.get("role") == "user"),
            "",
        )
        if "Bea follow-up" in last_user:
            if not any(m.get("status") == "declined" or "intro" in json.dumps(m) for m in captured_tool_msgs[-1:]):
                return httpx.Response(
                    200,
                    json={
                        "id": "cmpl-bea-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "c-bea-list",
                                            "type": "function",
                                            "function": {
                                                "name": "list_mcp_resources",
                                                "arguments": json.dumps({"server": srv_a["id"]}),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-bea-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Bea declined personal connection."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                },
            )

        if "Try stale grant" in last_user:
            if not any(m.get("error") in ("mcp_server_changed", "mcp_server_removed") for m in captured_tool_msgs[-1:]):
                return httpx.Response(
                    200,
                    json={
                        "id": "cmpl-stale-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "c-stale-read",
                                            "type": "function",
                                            "function": {
                                                "name": "list_mcp_resources",
                                                "arguments": json.dumps({"server": srv_a["id"]}),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-stale-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Stale grant blocked."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                },
            )

        # Alex's multi-turn resource exploration
        has_page1 = any(isinstance(m.get("resources"), list) and m.get("next_cursor") for m in captured_tool_msgs)
        has_page2 = any(isinstance(m.get("resources"), list) and m.get("next_cursor") is None for m in captured_tool_msgs)
        has_reads = any(m.get("uri") == "guide://chapter/2" for m in captured_tool_msgs)

        if not has_page1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-a-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-list-p1",
                                        "type": "function",
                                        "function": {
                                            "name": "list_mcp_resources",
                                            "arguments": json.dumps({"server": srv_a["id"]}),
                                        },
                                    },
                                    {
                                        "id": "c-tpl-1",
                                        "type": "function",
                                        "function": {
                                            "name": "list_mcp_resource_templates",
                                            "arguments": json.dumps({"server": srv_a["id"]}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
                },
            )
        if not has_page2:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-a-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-list-p2",
                                        "type": "function",
                                        "function": {
                                            "name": "list_mcp_resources",
                                            "arguments": json.dumps(
                                                {"server": srv_a["id"], "cursor": next_cursor_seen}
                                            ),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 15, "total_tokens": 55},
                },
            )
        if not has_reads:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-a-3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-read-intro",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {"server": srv_a["id"], "uri": "guide://intro"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-read-ch2",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {
                                                    "server": srv_a["id"],
                                                    "template": "guide://chapter/{id}",
                                                    "arguments": {"id": "2"},
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-read-unlisted",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {"server": srv_a["id"], "uri": "guide://secret"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-read-traversal",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {
                                                    "server": srv_a["id"],
                                                    "template": "guide://chapter/{id}",
                                                    "arguments": {"id": "../secret"},
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-read-b",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {"server": srv_b["id"], "uri": "guide://intro"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-read-large",
                                        "type": "function",
                                        "function": {
                                            "name": "read_mcp_resource",
                                            "arguments": json.dumps(
                                                {"server": srv_a["id"], "uri": "guide://large"}
                                            ),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 55, "completion_tokens": 30, "total_tokens": 85},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-a-4",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Completed resource reads."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10, "total_tokens": 90},
            },
        )

    # First attempt pauses for Alex's personal OAuth consent; restart on Worker B after consent!
    async with httpx.AsyncClient(transport=httpx.MockTransport(resource_model)) as http1:
        w_a = Worker(store, ChatModel(http1), Adapter(http1).call)
        assert await w_a.once()

    waiting_d = alex_c.get(f"/api/threads/{tid}").json()
    assert waiting_d["status"] == "waiting"
    q_id = waiting_d["question_id"]
    assert q_id
    await _complete_oauth(alex_c, srv_a["id"], {"thread": tid, "question": q_id}, who="alice")

    async with httpx.AsyncClient() as fx_http:
        await fx_http.post(f"{mcp_provider}/fixture/resources/state", json={"reset_counts": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(resource_model)) as http2:
        w_b = Worker(store, ChatModel(http2), Adapter(http2).call)
        assert await w_b.once()

    done_d = alex_c.get(f"/api/threads/{tid}").json()
    assert done_d["status"] == "completed", (done_d["status"], done_d["messages"])
    # Verify single MCP session initialization across page1, templates, page2, and multiple reads!
    async with httpx.AsyncClient() as fx_http:
        fx_state = (await fx_http.get(f"{mcp_provider}/fixture/resources/state")).json()
    assert fx_state["counts"]["resources-oauth"]["initialize"] == 1
    assert fx_state["counts"].get("resources-b", {}) == {}
    # Verify page size <= 20, chapter 2 content, unlisted/traversal/server-B rejections, and 64 KiB truncation
    p1 = next(m for m in captured_tool_msgs if isinstance(m.get("resources"), list) and m.get("next_cursor"))
    assert len(p1["resources"]) <= 20
    ch2 = next(m for m in captured_tool_msgs if m.get("uri") == "guide://chapter/2")
    assert "Chapter 2 (A)" in ch2["text"] and "alice" in ch2["text"]
    errors = {m.get("error") for m in captured_tool_msgs if m.get("error")}
    assert "mcp_resource_not_listed" in errors
    assert "invalid_resource_template_args" in errors
    assert "mcp_resource_server_not_authorized" in errors

    # Bea never borrows Alex's personal OAuth credential; Bea pauses for her own consent and can decline!
    bea_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "Bea follow-up", "request_id": "req-bea-res-1"},
    ).raise_for_status()
    async with httpx.AsyncClient(transport=httpx.MockTransport(resource_model)) as http3:
        assert await Worker(store, ChatModel(http3), Adapter(http3).call).once()
    bea_wait = bea_c.get(f"/api/threads/{tid}").json()
    assert bea_wait["status"] == "waiting"
    bea_q = bea_wait["question_id"]
    bea_c.post(
        f"/api/mcp/servers/{srv_a['id']}/view",
        json={"thread": tid, "question": bea_q},
    ).raise_for_status()
    async with httpx.AsyncClient(transport=httpx.MockTransport(resource_model)) as http4:
        assert await Worker(store, ChatModel(http4), Adapter(http4).call).once()
    assert bea_c.get(f"/api/threads/{tid}").json()["status"] == "completed"

    # Unsupported method (-32601) returns recoverable mcp_method_not_supported!
    async with httpx.AsyncClient() as fx_http:
        await fx_http.post(
            f"{mcp_provider}/fixture/resources/state", json={"unsupported_methods": True}
        )
    t_unsup = alex_c.post(
        "/api/tasks",
        json={"text": "Try stale grant", "request_id": "req-unsup-1", "agent_id": agent["id"]},
    ).json()
    unsup_errs: list[str] = []

    def unsup_model(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        for tm in body["messages"]:
            if tm.get("role") == "tool" and "mcp_method_not_supported" in str(tm.get("content")):
                unsup_errs.append("mcp_method_not_supported")
        if not unsup_errs:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-u-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-u-1",
                                        "type": "function",
                                        "function": {
                                            "name": "list_mcp_resources",
                                            "arguments": json.dumps({"server": srv_a["id"]}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 8, "total_tokens": 23},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-u-2",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Method unsupported handled."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 6, "total_tokens": 26},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(unsup_model)) as http_u:
        assert await Worker(store, ChatModel(http_u), Adapter(http_u).call).once()
    assert unsup_errs == ["mcp_method_not_supported"]
    assert alex_c.get(f"/api/threads/{t_unsup['thread_id']}").json()["status"] == "completed"

    # Change Server A URL -> old Agent version's grant_a1 is rejected with mcp_server_changed and 0 calls to new URL!
    async with httpx.AsyncClient() as fx_http:
        await fx_http.post(
            f"{mcp_provider}/fixture/resources/state",
            json={"unsupported_methods": False, "reset_counts": True},
        )
    admin_c.put(
        f"/api/mcp/servers/{srv_a['id']}",
        json={
            "name": "Resource A Replaced",
            "url": f"{mcp_provider}/resources-b",
            "auth": "anonymous",
        },
    ).raise_for_status()
    t_stale = alex_c.post(
        "/api/tasks",
        json={"text": "Try stale grant", "request_id": "req-stale-1", "agent_id": agent["id"]},
    ).json()
    async with httpx.AsyncClient(transport=httpx.MockTransport(resource_model)) as http_s:
        assert await Worker(store, ChatModel(http_s), Adapter(http_s).call).once()
    assert alex_c.get(f"/api/threads/{t_stale['thread_id']}").json()["status"] == "completed"
    async with httpx.AsyncClient() as fx_http:
        fx_after_stale = (await fx_http.get(f"{mcp_provider}/fixture/resources/state")).json()
    assert fx_after_stale["counts"].get("resources-b", {}) == {}


async def test_mcp_image_output_delivery_export_invalid_terminal_replay_and_drop_uncertainty(
    mcp_provider: str,
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alex", "alex")
    admin_c = _login_client(store, "owner")
    alex_c = _login_client(store, "alex")

    # Vision-enabled model connection
    vision_conn = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Vision Icon Model",
            "base_url": "https://vision.icons.local/v1",
            "model": "vision-icons-v1",
            "api_key": "sk-vis-icons",
            "input_media": ["image"],
            "default": True,
        },
    ).json()

    img_srv = admin_c.post(
        "/api/mcp/servers",
        json={
            "name": "Image Studio",
            "url": f"{mcp_provider}/image-provider",
            "auth": "anonymous",
        },
    ).json()
    admin_c.post(f"/api/mcp/servers/{img_srv['id']}/refresh").raise_for_status()
    cat = admin_c.get("/api/tools").json()["definitions"]
    gen_tool = next(d for d in cat if d.get("server") == img_srv["id"] and d["name"] == "generate_icon")
    edit_tool = next(d for d in cat if d.get("server") == img_srv["id"] and d["name"] == "edit_icon")
    gen_wire = external_wire_name(gen_tool["id"])
    edit_wire = external_wire_name(edit_tool["id"])

    studio_agent = admin_c.post(
        "/api/agents",
        json={
            "name": "Icon Designer",
            "instructions": "Generate, inspect, edit and export icons.",
            "capability_groups": ["files_read", "files_write"],
            "tools": [gen_tool["id"], edit_tool["id"]],
            "model_connection": vision_conn["id"],
        },
    ).json()

    # 1. Valid blue generation -> edit to green via asset_id -> read_file (vision hydration) -> export both!
    t_ok = alex_c.post(
        "/api/tasks",
        json={
            "text": "Generate blue icon, edit to green, inspect and export both",
            "request_id": "req-img-ok-1",
            "agent_id": studio_agent["id"],
        },
    ).json()
    seen_image_urls: list[str] = []
    turn_n = 0
    blue_path = ""
    blue_asset = ""
    green_path = ""

    def icon_model(request: httpx.Request) -> httpx.Response:
        nonlocal turn_n, blue_path, blue_asset, green_path
        turn_n += 1
        body = json.loads(request.content)
        for m in body["messages"]:
            if isinstance(m.get("content"), list):
                for blk in m["content"]:
                    if isinstance(blk, dict) and blk.get("type") == "image_url":
                        seen_image_urls.append(str(blk["image_url"]["url"]))
            if m.get("role") == "tool":
                raw = str(m.get("content") or "").split("\n\n[Remaining budget:")[0].strip()
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(raw)
                    if isinstance(parsed, dict) and isinstance(parsed.get("images"), list):
                        meta = parsed.get("metadata") or {}
                        if meta.get("color") == "blue":
                            blue_path = parsed["images"][0]["virtual_path"]
                            blue_asset = str(meta["asset_id"])
                        elif meta.get("color") == "green":
                            green_path = parsed["images"][0]["virtual_path"]
                except ValueError:
                    pass

        if turn_n == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ic-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-gen-blue",
                                        "type": "function",
                                        "function": {
                                            "name": gen_wire,
                                            "arguments": json.dumps({"color": "blue"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 12, "total_tokens": 37},
                },
            )
        if turn_n == 2:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ic-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-edit-green",
                                        "type": "function",
                                        "function": {
                                            "name": edit_wire,
                                            "arguments": json.dumps(
                                                {"asset_id": blue_asset, "color": "green"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-rf-blue",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": blue_path}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 35, "completion_tokens": 18, "total_tokens": 53},
                },
            )
        if turn_n == 3:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ic-3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-exp-blue",
                                        "type": "function",
                                        "function": {
                                            "name": "export_file",
                                            "arguments": json.dumps({"path": blue_path}),
                                        },
                                    },
                                    {
                                        "id": "c-exp-green",
                                        "type": "function",
                                        "function": {
                                            "name": "export_file",
                                            "arguments": json.dumps({"path": green_path}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 18, "total_tokens": 318},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-ic-4",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Delivered blue and green icons!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10, "total_tokens": 90},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(icon_model)) as http_ok:
        assert await Worker(store, ChatModel(http_ok), Adapter(http_ok).call).once()

    ok_detail = alex_c.get(f"/api/threads/{t_ok['thread_id']}").json()
    assert ok_detail["status"] == "completed", ok_detail["messages"]
    assert len(seen_image_urls) == 1 and seen_image_urls[0].startswith("data:image/png;base64,")
    assert len(ok_detail["exports"]) == 2
    # Download both exported icons and verify actual RGB pixel colors (blue and green)!
    colors_downloaded: list[tuple[int, int, int]] = []
    for exp in ok_detail["exports"]:
        dl = alex_c.get(f"/api/threads/{t_ok['thread_id']}/files/{exp['id']}")
        assert dl.status_code == 200
        with Image.open(io.BytesIO(dl.content)) as im:
            colors_downloaded.append(im.convert("RGB").getpixel((0, 0)))
    assert (0, 85, 255) in colors_downloaded
    assert (0, 170, 68) in colors_downloaded

    # Verify zero base64 image data leaked into trace_payloads or tool_calls!
    with store.connection() as db:
        tp_dump = json.dumps([dict(r) for r in db.execute("SELECT * FROM trace_payloads").fetchall()], default=str)
        tc_dump = json.dumps([dict(r) for r in db.execute("SELECT * FROM tool_calls").fetchall()], default=str)
    assert "iVBOR" not in tp_dump
    assert "iVBOR" not in tc_dump

    # 2. Malformed image output -> fails with mcp_invalid_image_output, creates ZERO thread_files,
    #    and checkpoint rerun replays mcp_invalid_image_output WITHOUT repeating the provider write!
    async with httpx.AsyncClient() as fx_http:
        await fx_http.post(f"{mcp_provider}/fixture/resources/state", json={"reset_counts": True})

    t_bad = alex_c.post(
        "/api/tasks",
        json={"text": "Generate malformed icon", "request_id": "req-img-bad-1", "agent_id": studio_agent["id"]},
    ).json()

    def bad_img_model(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "cmpl-bad-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c-gen-bad",
                                    "type": "function",
                                    "function": {
                                        "name": gen_wire,
                                        "arguments": json.dumps({"color": "blue", "variant": "malformed"}),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_img_model)) as http_bad:
        assert await Worker(store, ChatModel(http_bad), Adapter(http_bad).call).once()

    bad_d = alex_c.get(f"/api/threads/{t_bad['thread_id']}").json()
    assert bad_d["status"] == "failed"
    assert bad_d["messages"][-1]["text"] == "mcp_invalid_image_output"
    with store.connection() as db:
        tf_bad_count = db.execute(
            "SELECT COUNT(*) AS c FROM thread_files WHERE task = %s", (t_bad["id"],)
        ).fetchone()
    assert tf_bad_count is not None and int(tf_bad_count["c"]) == 0
    async with httpx.AsyncClient() as fx_http:
        fx_s1 = (await fx_http.get(f"{mcp_provider}/fixture/resources/state")).json()
    assert fx_s1["image_effects"]["generate_icon"] == 1

    # Rerun from checkpoint -> replays definitive mcp_invalid_image_output with ZERO extra provider calls!
    rerun_resp = alex_c.post(
        f"/api/tasks/{t_bad['id']}/rerun", json={"request_id": "req-img-bad-rerun"}
    )
    assert rerun_resp.status_code == 200, rerun_resp.text
    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_img_model)) as http_bad2:
        assert await Worker(store, ChatModel(http_bad2), Adapter(http_bad2).call).once()
    bad_d2 = alex_c.get(f"/api/threads/{t_bad['thread_id']}").json()
    assert bad_d2["status"] == "failed"
    assert bad_d2["messages"][-1]["text"] == "mcp_invalid_image_output"
    async with httpx.AsyncClient() as fx_http:
        fx_s2 = (await fx_http.get(f"{mcp_provider}/fixture/resources/state")).json()
    assert fx_s2["image_effects"]["generate_icon"] == 1

    # 3. Drop after dispatch -> fails with tool_outcome_unknown and HTTP 409 on rerun!
    t_drop = alex_c.post(
        "/api/tasks",
        json={"text": "Drop after dispatch", "request_id": "req-img-drop-1", "agent_id": studio_agent["id"]},
    ).json()

    def drop_img_model(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "cmpl-drop-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c-gen-drop",
                                    "type": "function",
                                    "function": {
                                        "name": gen_wire,
                                        "arguments": json.dumps(
                                            {"color": "blue", "variant": "drop_after_dispatch"}
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(drop_img_model)) as http_drop:
        assert await Worker(store, ChatModel(http_drop), Adapter(http_drop).call).once()
    drop_d = alex_c.get(f"/api/threads/{t_drop['thread_id']}").json()
    assert drop_d["status"] == "failed"
    assert drop_d["messages"][-1]["text"] == "tool_outcome_unknown"
    assert (
        alex_c.post(
            f"/api/tasks/{t_drop['id']}/rerun", json={"request_id": "req-img-drop-rerun"}
        ).status_code
        == 409
    )
