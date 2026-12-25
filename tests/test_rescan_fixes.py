"""Regression suite for post-5642974 deep-rescan P0 runtime/security fixes and P1 wrapper slimming."""

from __future__ import annotations

import asyncio
import gc
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import yaml
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.base import SearchOp

from agentos import api as api_mod
from agentos import (
    channels,
    crypto,
    deep_graph,
    deep_model,
    deployment,
    image_generation,
    mcp_oauth,
    model_connections,
    peer_waits,
    sandbox_inventory,
    sandbox_provider,
    sandbox_tools,
    telemetry,
)
from agentos.db import jsonb
from agentos.redaction import REDACTED, StreamRedactor, runtime_env_secrets
from agentos.shared_store import AgentOSPostgresBaseStore
from agentos.store import Problem, Settings, Store
from agentos.workspace_events import ClientSubscription, WorkspaceEvents


def _init_store(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Store, str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key)
    st = Store(Settings(pg_dsn, username="owner", password="OwnerPassword123!"))
    st.initialize()
    return st, key


@pytest.mark.tools
@pytest.mark.asyncio
async def test_intra_turn_read_write_fence_and_parent_anchored_ordinals(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    task = st.enqueue({"id": "owner", "ws": "workspace"}, "Test RW barrier", "req-rw-1")
    claimed = st.claim()
    assert claimed is not None

    events_log: list[tuple[str, str, float]] = []
    active_reads = 0
    peak_reads = 0

    async def business_call(
        name: str,
        args: dict[str, Any],
        turn_id: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, Any]:
        del turn_id, call_id
        nonlocal active_reads, peak_reads
        item = str(args.get("item") or "")
        if name == "ext_read":
            t0 = asyncio.get_running_loop().time()
            events_log.append(("start", f"read:{item}", t0))
            active_reads += 1
            peak_reads = max(peak_reads, active_reads)
            await asyncio.sleep(0.05)
            active_reads -= 1
            t1 = asyncio.get_running_loop().time()
            events_log.append(("end", f"read:{item}", t1))
            return {"read": item}
        t0 = asyncio.get_running_loop().time()
        events_log.append(("start", f"write:{item}", t0))
        await asyncio.sleep(0.04)
        t1 = asyncio.get_running_loop().time()
        events_log.append(("end", f"write:{item}", t1))
        return {"wrote": item}

    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    completed_calls: set[tuple[str, str]] = set()
    business_wires = {"ext_read", "ext_write"}
    read_only_wires = {"ext_read"}
    budget = deep_model.RunBudget(max_input_tokens=200_000, max_model_calls=20, max_run_seconds=60)

    read_tool = deep_graph._business_tool(
        "ext_read",
        {"description": "Read-only external lookup", "read_only": True, "parameters": {"type": "object"}},
        business_call,
        batch_events=batch_events,
        business_wires=business_wires,
        completed_calls=completed_calls,
        budget=budget,
        read_only_wires=read_only_wires,
    )
    write_tool = deep_graph._business_tool(
        "ext_write",
        {"description": "Mutating external write", "read_only": False, "parameters": {"type": "object"}},
        business_call,
        batch_events=batch_events,
        business_wires=business_wires,
        completed_calls=completed_calls,
        budget=budget,
        read_only_wires=read_only_wires,
    )
    assert read_tool.coroutine is not None and write_tool.coroutine is not None

    # Case A: [read, read, write] -> reads run in parallel, write waits for both reads to finish
    ai_rrw = AIMessage(
        content="",
        id="turn-rrw",
        tool_calls=[
            {"id": "c1", "name": "ext_read", "args": {"item": "a"}},
            {"id": "c2", "name": "ext_read", "args": {"item": "b"}},
            {"id": "c3", "name": "ext_write", "args": {"item": "c"}},
        ],
    )
    state_rrw = {"messages": [HumanMessage(content="go"), ai_rrw]}
    await asyncio.gather(
        read_tool.coroutine(runtime=Mock(tool_call_id="c1", state=state_rrw, context=claimed)),
        read_tool.coroutine(runtime=Mock(tool_call_id="c2", state=state_rrw, context=claimed)),
        write_tool.coroutine(runtime=Mock(tool_call_id="c3", state=state_rrw, context=claimed)),
    )
    assert peak_reads == 2
    read_ends = [ts for kind, label, ts in events_log if kind == "end" and label.startswith("read:")]
    write_starts = [ts for kind, label, ts in events_log if kind == "start" and label == "write:c"]
    assert len(read_ends) == 2 and len(write_starts) == 1
    assert write_starts[0] >= max(read_ends) - 1e-4

    # Case B: [write, read, read] -> write finishes before either read starts, then reads run in parallel
    events_log.clear()
    peak_reads = 0
    ai_wrr = AIMessage(
        content="",
        id="turn-wrr",
        tool_calls=[
            {"id": "d1", "name": "ext_write", "args": {"item": "x"}},
            {"id": "d2", "name": "ext_read", "args": {"item": "y"}},
            {"id": "d3", "name": "ext_read", "args": {"item": "z"}},
        ],
    )
    state_wrr = {"messages": [HumanMessage(content="go2"), ai_wrr]}
    await asyncio.gather(
        write_tool.coroutine(runtime=Mock(tool_call_id="d1", state=state_wrr, context=claimed)),
        read_tool.coroutine(runtime=Mock(tool_call_id="d2", state=state_wrr, context=claimed)),
        read_tool.coroutine(runtime=Mock(tool_call_id="d3", state=state_wrr, context=claimed)),
    )
    assert peak_reads == 2
    write_end = next(ts for kind, label, ts in events_log if kind == "end" and label == "write:x")
    read_starts = [ts for kind, label, ts in events_log if kind == "start" and label.startswith("read:")]
    assert min(read_starts) >= write_end - 1e-4

    # AgentOSPostgresBaseStore empty root SearchOp(()) and deterministic subagent ordinals
    shared = AgentOSPostgresBaseStore(st)
    shared.put(
        (task["ws"], "notes"),
        "plan.md",
        {"content": ["hello"], "created_at": "t", "modified_at": "t"},
    )
    root_hits = shared.batch([SearchOp(())])[0]
    assert root_hits is not None and any(it.key == "plan.md" for it in root_hits)

    sub_state = {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "sb-1", "name": "execute", "args": {"command": "echo 1"}},
                    {"id": "sb-2", "name": "execute", "args": {"command": "echo 2"}},
                ],
            )
        ]
    }
    assert (
        sandbox_tools._resolve_subagent_sandbox_ordinal(
            sub_state, "sb-2", {"sandbox_context": {"shell_root": "/workspace"}}
        )
        == 2
    )
    assert (
        sandbox_tools._resolve_subagent_sandbox_ordinal(
            sub_state, "sb-1", {"sandbox_context": {"shell_root": "/workspace"}}
        )
        == 1
    )


@pytest.mark.models
@pytest.mark.unit
def test_anthropic_top_level_cache_control_stripped_and_unsigned_thinking_filtered() -> None:
    payload: dict[str, Any] = {
        "cache_control": {"type": "ephemeral"},
        "tools": [{"name": "t1", "input_schema": {"type": "object"}}],
        "system": [{"type": "text", "text": "System instructions"}],
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Hello"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "Hi"}]},
            {"role": "user", "content": [{"type": "text", "text": "Dynamic budget notice"}]},
        ],
    }
    deep_model._inject_anthropic_prompt_cache_breakpoints(payload)
    assert "cache_control" not in payload
    assert deep_model._count_anthropic_cache_breakpoints(payload) == 3
    assert "cache_control" not in payload["messages"][-1]["content"][-1]
    assert payload["messages"][-2]["content"][-1]["cache_control"] == {"type": "ephemeral"}

    legacy_msgs = [
        HumanMessage(content="Question"),
        AIMessage(
            content="Final answer",
            additional_kwargs={
                "_agentos_protocol_replay": {
                    "protocol": "anthropic",
                    "blocks": [
                        {"type": "thinking", "thinking": "unsigned legacy block"},
                        {"type": "thinking", "thinking": "signed block", "signature": "sig-valid"},
                        {"type": "text", "text": "Final answer"},
                    ],
                }
            },
        ),
    ]
    projected = deep_model._project_messages_for_protocol(legacy_msgs, "anthropic")
    ai_proj = projected[1]
    assert isinstance(ai_proj, AIMessage) and isinstance(ai_proj.content, list)
    thinking_blocks = [
        b for b in ai_proj.content if isinstance(b, dict) and b.get("type") == "thinking"
    ]
    assert len(thinking_blocks) == 1
    assert thinking_blocks[0].get("signature") == "sig-valid"


@pytest.mark.multi_agent
def test_peer_resume_double_continuation_rerun_advances_barrier_successor(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    owner = {"id": "owner", "ws": "workspace", "admin": True}
    task = st.enqueue(owner, "Coordinate peer review", "req-peer-rerun-0")
    caller_run = st.claim()
    assert caller_run is not None

    cp_ref = {"thread_id": task["thread_id"], "checkpoint_ns": "", "checkpoint_id": "cp-peer-1"}
    with st.connection(True) as db:
        cont_1_id = "run_cont_1"
        db.execute(
            """INSERT INTO runs (
                   id, ws, task, author, agent_id, version, mode, state,
                   input, request_id, resumed_from_run, peer_resume
               ) VALUES (%s, %s, %s, 'owner', %s, %s, 'normal', 'failed',
                         '[peer results ready]', 'peer-res-1', %s, TRUE)""",
            (
                cont_1_id,
                caller_run["ws"],
                caller_run["task"],
                caller_run["agent_id"],
                caller_run["version"],
                caller_run["id"],
            ),
        )
        db.execute(
            "UPDATE runs SET state = 'completed', lease = NULL, lease_until = NULL WHERE id = %s",
            (caller_run["id"],),
        )
        db.execute("UPDATE tasks SET status = 'failed' WHERE id = %s", (caller_run["task"],))
        db.execute(
            """INSERT INTO peer_barriers (run, task, checkpoint_ref, answers, status, successor)
               VALUES (%s, %s, %s, '{}'::jsonb, 'sealed', %s)""",
            (caller_run["id"], caller_run["task"], jsonb(cp_ref), cont_1_id),
        )
        db.execute(
            """INSERT INTO peer_batches (batch_id, caller, interrupt_id, call_id, model_turn, mode)
               VALUES ('batch_alpha', %s, 'intr_1', 'call_wait_alpha', 'turn_alpha', 'all')""",
            (caller_run["id"],),
        )

    st.rerun(owner, task["id"], "req-cont-rerun-1")
    with st.connection(True) as db:
        cont_2_row = db.execute(
            "SELECT * FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
            (caller_run["task"],),
        ).fetchone()
        assert cont_2_row is not None
        cont_2_id = str(cont_2_row["id"])
        b_row = db.execute(
            "SELECT successor FROM peer_barriers WHERE run = %s", (caller_run["id"],)
        ).fetchone()
        assert b_row is not None and b_row["successor"] == cont_2_id
        assert peer_waits.call_ids(db, dict(cont_2_row)) == {"call_wait_alpha": "turn_alpha"}
        db.execute(
            "UPDATE runs SET state = 'failed' WHERE id = %s",
            (cont_2_id,),
        )
        db.execute("UPDATE tasks SET status = 'failed' WHERE id = %s", (caller_run["task"],))

    st.rerun(owner, task["id"], "req-cont-rerun-2")
    with st.connection() as db:
        cont_3_row = db.execute(
            "SELECT * FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
            (caller_run["task"],),
        ).fetchone()
        assert cont_3_row is not None
        cont_3_id = str(cont_3_row["id"])
        assert cont_3_id != cont_2_id
        b_row2 = db.execute(
            "SELECT successor FROM peer_barriers WHERE run = %s", (caller_run["id"],)
        ).fetchone()
        assert b_row2 is not None and b_row2["successor"] == cont_3_id
        assert peer_waits.call_ids(db, dict(cont_3_row)) == {"call_wait_alpha": "turn_alpha"}


@pytest.mark.sandbox
@pytest.mark.asyncio
async def test_sandbox_output_boundary_stream_redaction_and_weakref_ckpt_locks(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = sandbox_provider.Output()
    prefix = "A" * 12_278
    secret_a = "ghp_1234567"
    secret_b = "890abcdef1234567890abcdef"
    tail = "\n" + ("B" * 24_000)
    for piece in (prefix, secret_a, secret_b, tail):
        await out.push(Mock(text=piece))
    rendered = out.value()
    assert out.truncated is True
    assert "ghp_1234567" not in rendered
    assert "890abcdef" not in rendered

    st, _ = _init_store(pg_dsn, monkeypatch)
    before_count = len(st.db._async_ckpt_locks)
    temp_loop = asyncio.new_event_loop()
    try:
        st.db._async_ckpt_locks[temp_loop] = asyncio.Lock()
        assert len(st.db._async_ckpt_locks) == before_count + 1
    finally:
        temp_loop.close()
    del temp_loop
    gc.collect()
    assert len(st.db._async_ckpt_locks) == before_count


@pytest.mark.workspace
@pytest.mark.asyncio
async def test_wall_clock_login_throttle_no_global_owner_dos_hsts_csp_and_multifernet(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key1 = Fernet.generate_key().decode()
    key2 = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", f"{key1},{key2}")
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    monkeypatch.setenv("AGENTOS_DB", pg_dsn)
    monkeypatch.setenv("AGENTOS_DATABASE_NAME", "agentos_test")
    from agentos.db import extract_primary_schema

    monkeypatch.setenv("AGENTOS_DB_SCHEMA", extract_primary_schema(pg_dsn))
    deployment.validate("serve", None)

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", f"{key1},not-a-fernet-key")
    with pytest.raises(ValueError, match="AGENTOS_CREDENTIAL_KEY"):
        deployment.validate("serve", None)
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", f"{key1},{key2}")

    # Context-bound secret envelopes prevent cross-table ciphertext transplanting
    tok_ch = crypto.encrypt_secret("ghp_channelToken12345", context="event_channels")
    assert crypto.decrypt_secret(tok_ch, context="event_channels") == "ghp_channelToken12345"
    with pytest.raises(InvalidToken):
        crypto.decrypt_secret(tok_ch, context="model_connections")
    with pytest.raises(InvalidToken):
        crypto.decrypt_secret(tok_ch)
    legacy_raw = crypto.cipher().encrypt(b"legacy-plain-secret")
    assert crypto.decrypt_secret(legacy_raw, context="model_connections") == "legacy-plain-secret"

    # Cross-replica wall-clock login throttling + no global owner lockout DoS + HSTS & CSP
    monkeypatch.setenv("AGENTOS_HTTPS", "1")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
    st = Store(Settings(pg_dsn, username="owner", password="OwnerPassword123!", secure_cookie=True))
    st.initialize(bootstrap=True)

    # Simulate Node A uptime = 5,000,000s vs Node B uptime = 100s while sharing UTC wall clock
    wall_clock = [1_798_100_000.0]
    mono_clock = [5_000_000.0]
    monkeypatch.setattr(api_mod, "LOGIN_CLOCK", lambda: mono_clock[0])
    monkeypatch.setattr(api_mod, "LOGIN_WALL_CLOCK", lambda: wall_clock[0])

    app_a = api_mod.create_app(st)
    app_b = api_mod.create_app(st)
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a),
            base_url="https://app.agentos.test",
            headers={"Origin": "https://app.agentos.test", "X-Workspace-Request": "1"},
        ) as ca,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b),
            base_url="https://app.agentos.test",
            headers={"Origin": "https://app.agentos.test", "X-Workspace-Request": "1"},
        ) as cb,
    ):
        root_resp = await ca.get("/")
        assert root_resp.headers.get("strict-transport-security") == "max-age=31536000"
        csp = root_resp.headers.get("content-security-policy", "")
        assert "connect-src 'self';" in csp
        assert "ws:" not in csp and "wss:" not in csp

        # 26 failed attempts against `owner` across 26 rotating external IPs MUST NOT lock out clean IP!
        for idx in range(26):
            client = ca if idx % 2 == 0 else cb
            mono_clock[0] = 5_000_000.0 if idx % 2 == 0 else 100.0
            res = await client.post(
                "/api/login",
                headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
                json={"username": "owner", "password": "wrong"},
            )
            assert res.status_code == 401

        clean_login = await cb.post(
            "/api/login",
            headers={"X-Forwarded-For": "203.0.113.88"},
            json={"username": "owner", "password": "OwnerPassword123!"},
        )
        assert clean_login.status_code == 200

        # Same IP failing across Node A (uptime 5,000,000) and Node B (uptime 100) locks cleanly with bounded Retry-After
        for idx in range(api_mod.LOGIN_MAX_ACCOUNT_FAILURES):
            client = ca if idx % 2 == 0 else cb
            mono_clock[0] = 5_000_000.0 if idx % 2 == 0 else 100.0
            res = await client.post(
                "/api/login",
                headers={"X-Forwarded-For": "192.0.2.55"},
                json={"username": "owner", "password": "wrong"},
            )
            assert res.status_code == 401

        mono_clock[0] = 100.0
        throttled = await cb.post(
            "/api/login",
            headers={"X-Forwarded-For": "192.0.2.55"},
            json={"username": "owner", "password": "OwnerPassword123!"},
        )
        assert throttled.status_code == 429
        assert 1 <= int(throttled.headers["Retry-After"]) <= int(api_mod.LOGIN_WINDOW_SECONDS * 2) + 1


@pytest.mark.mcp_channels
@pytest.mark.asyncio
async def test_deployed_model_ssrf_gemini_regex_oauth_pinned_issuer_and_ws_bounds(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    monkeypatch.delenv("AGENTOS_MODEL_ALLOWED_HOSTS", raising=False)

    # Deployed loopback model URL blocked unless allowlisted
    with pytest.raises(Problem) as loop_exc:
        model_connections.validate_model_base_url("http://127.0.0.1:15000/v1")
    assert loop_exc.value.status == 422 and loop_exc.value.code == "invalid_model_url"

    monkeypatch.setenv("AGENTOS_MODEL_ALLOWED_HOSTS", "127.0.0.1:8090")
    cleaned_url, use_direct = model_connections.validate_model_base_url("http://127.0.0.1:8090/v1")
    assert cleaned_url == "http://127.0.0.1:8090/v1" and use_direct is True

    # Gemini chat model-ID regex & transport cache reuse
    with pytest.raises(Problem) as gem_exc:
        model_connections.validate_gemini_model_name("gemini-2.5-flash/../../v1beta/files")
    assert gem_exc.value.status == 422 and gem_exc.value.code == "invalid_model_name"

    base_tr = httpx.AsyncHTTPTransport(trust_env=False)
    try:
        wrapped_1 = model_connections.wrap_model_transport(base_tr)
        wrapped_2 = model_connections.wrap_model_transport(base_tr)
        assert wrapped_1 is wrapped_2
    finally:
        await wrapped_1.aclose()
        await base_tr.aclose()

    # Public-PKCE MCP server with pinned PUBLIC issuer pointing token_endpoint at allowlisted internal host
    monkeypatch.setenv("AGENTOS_MCP_ALLOWED_HOSTS", "127.0.0.1:8090")
    srv = {
        "id": "srv_pub_pin",
        "ws": "workspace",
        "name": "PinnedPublic",
        "url": "https://mcp.public.example/mcp",
        "auth": "oauth",
        "client_id": "pub-pkce-client",
        "client_secret": None,
        "callback": "https://app.agentos.test/api/mcp/callback",
        "issuer": "https://auth.public.example",
        "scope": "read",
        "deleted": False,
    }

    async def fake_meta(_client: httpx.AsyncClient, urls: list[str]) -> dict[str, Any]:
        if any("oauth-protected-resource" in u for u in urls):
            return {
                "resource": "https://mcp.public.example/mcp",
                "authorization_servers": ["https://auth.public.example"],
            }
        return {
            "issuer": "https://auth.public.example",
            "authorization_endpoint": "https://auth.public.example/authorize?tenant=corp",
            "token_endpoint": "http://127.0.0.1:8090/oauth/token",
            "response_types_supported": ["code"],
        }

    monkeypatch.setattr(mcp_oauth, "metadata", fake_meta)
    with pytest.raises(Problem) as pin_ssrf_exc:
        await mcp_oauth.start(st, srv, {"id": "owner", "ws": "workspace"}, "", None)
    assert pin_ssrf_exc.value.status == 502 and pin_ssrf_exc.value.code == "mcp_oauth_discovery_invalid"

    # Valid public endpoints merge existing query params on authorization_endpoint without double `?`
    async def valid_meta(_client: httpx.AsyncClient, urls: list[str]) -> dict[str, Any]:
        if any("oauth-protected-resource" in u for u in urls):
            return {
                "resource": "https://mcp.public.example/mcp",
                "authorization_servers": ["https://auth.public.example"],
            }
        return {
            "issuer": "https://auth.public.example",
            "authorization_endpoint": "https://auth.public.example/authorize?tenant=corp",
            "token_endpoint": "https://auth.public.example/oauth/token",
            "response_types_supported": ["code"],
        }

    with st.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (
                   id, ws, name, url, auth, github, client_id, client_secret, callback, deleted
               ) VALUES ('srv_pub_pin', 'workspace', 'PinnedPublic', 'https://mcp.public.example/mcp',
                         'oauth', FALSE, 'pub-pkce-client', NULL, 'https://app.agentos.test/api/mcp/callback', FALSE)"""
        )
        db.execute(
            "INSERT INTO mcp_oauth_settings (server, issuer, scope) VALUES ('srv_pub_pin', 'https://auth.public.example', 'read')"
        )
    monkeypatch.setattr(mcp_oauth, "metadata", valid_meta)
    auth_redirect = await mcp_oauth.start(st, srv, {"id": "owner", "ws": "workspace"}, "", None)
    assert auth_redirect.count("?") == 1
    assert "tenant=corp" in auth_redirect and "code_challenge=" in auth_redirect

    # Oversized (>256 KiB) OAuth metadata response rejected before JSON parse
    huge_payload = b'{"issuer":"' + (b"a" * 300_000) + b'"}'
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=huge_payload))
    ) as mock_c:
        with pytest.raises(Problem) as huge_exc:
            await mcp_oauth._read_bounded_json_dict(
                mock_c,
                "GET",
                "https://auth.public.example/.well-known/oauth-authorization-server",
                invalid_code="mcp_oauth_discovery_invalid",
            )
        assert huge_exc.value.status == 502 and huge_exc.value.code == "mcp_oauth_discovery_invalid"

    # Off-origin MCP OAuth callback rejected when Origin header is present
    app = api_mod.create_app(st)
    with TestClient(
        app,
        base_url="https://app.agentos.test",
        headers={"Origin": "https://app.agentos.test", "X-Workspace-Request": "1"},
    ) as client:
        client.post(
            "/api/login", json={"username": "owner", "password": "OwnerPassword123!"}
        ).raise_for_status()
        bad_cb = client.post(
            "/api/mcp/servers",
            json={
                "name": "BadCallback",
                "url": "https://mcp.public.example/mcp",
                "auth": "oauth",
                "client_id": "cid",
                "callback": "https://evil.attacker.example/api/mcp/callback",
            },
        )
        assert bad_cb.status_code == 422 and bad_cb.json() == {"error": "invalid_oauth_client"}

    # WebSocket >4096-byte frame rejected, repo `./..` rejected, Retry-After NaN/Inf/huge clamped
    fake_ws = Mock()
    fake_ws.receive = AsyncMock(
        return_value={"type": "websocket.receive", "text": " " * 5000}
    )
    sub = ClientSubscription(token_digest="tok", ws="workspace")
    ws_reason = await WorkspaceEvents.receive_commands(fake_ws, sub, asyncio.Event())
    assert ws_reason == "invalid_client_message"

    for bad_repo in ("./repo", "../repo", "owner/.", "owner/.."):
        with pytest.raises(Problem) as repo_exc:
            channels.normalize_repo(bad_repo)
        assert repo_exc.value.code == "invalid_channel_repository"

    for hdr_val, expected_delay in (("NaN", 60.0), ("inf", 60.0), ("99999999", 3600.0)):
        r = httpx.Response(429, headers={"Retry-After": hdr_val})
        assert channels._rate_limit_delay(r, 1000.0) == expected_delay


@pytest.mark.observability
@pytest.mark.asyncio
async def test_stream_redactor_url_userinfo_escaped_json_overflow_and_k8s_attestation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    k1 = Fernet.generate_key().decode()
    k2 = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", f"{k1},{k2}")
    monkeypatch.setenv(
        "AGENTOS_DB",
        "host=127.0.0.1 dbname=agentos_test user=agent password=libpqSecretPassword888",
    )
    env_secs = runtime_env_secrets()
    assert k1 in env_secs and k2 in env_secs
    assert "libpqSecretPassword888" in env_secs

    # Cross-chunk URL userinfo holdback + clean non-userinfo URL pass-through
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", "ZZZZ_fixed_cred_secret")
    monkeypatch.delenv("AGENTOS_DB", raising=False)
    red_url = StreamRedactor()
    url_out = (
        red_url.push("Connecting to postgresql://agent_u")
        + red_url.push(":crossChunkDbPass999")
        + red_url.push("@db.internal:5432/agentos now")
        + red_url.finish()
    )
    assert "crossChunkDbPass999" not in url_out
    assert f"postgresql://agent_u:{REDACTED}@db.internal:5432/agentos" in url_out

    red_plain = StreamRedactor()
    plain_aborted = red_plain.push("See https://docs.example.com") + red_plain.abort()
    assert plain_aborted == "See https://docs.example.com"

    # Multiline escaped JSON overflow (> max_holdback whitespace + \n + \"secret\")
    red_esc = StreamRedactor(max_holdback_chars=96)
    esc_chunks = [
        '{\\"nested\\": \\"{\\"access_token\\":',
        " " * 180,
        '\n  \\"escapedOverflowSecret777\\"',
        '}\\"}\n',
    ]
    esc_out = "".join(red_esc.push(c) for c in esc_chunks) + red_esc.finish()
    assert "escapedOverflowSecret777" not in esc_out
    assert REDACTED in esc_out

    # OTLP rotating handler reuse across consecutive spans
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(tmp_path))
    telemetry.emit_otlp_span(
        trace_id="a" * 32,
        span_id="b" * 16,
        parent_span_id=None,
        name="span-1",
        started_at=100.0,
        ended_at=101.0,
        status="ok",
    )
    first_handler = next(iter(telemetry._JSONL_HANDLERS.values()))[2]
    telemetry.emit_otlp_span(
        trace_id="a" * 32,
        span_id="c" * 16,
        parent_span_id=None,
        name="span-2",
        started_at=101.0,
        ended_at=102.0,
        status="ok",
    )
    second_handler = next(iter(telemetry._JSONL_HANDLERS.values()))[2]
    assert first_handler is second_handler
    assert len((tmp_path / "traces.jsonl").read_text().splitlines()) == 2

    # Sandbox inventory osb-squid:3128 attestation for approved_https
    import hashlib
    import ssl

    cert = hashlib.sha256(b"pinned").hexdigest()
    ip = "192.0.2.5"
    monkeypatch.setenv("AGENTOS_SANDBOX_CACHE_NAMESPACE", "cache")
    monkeypatch.setattr(sandbox_inventory, "operator_profile", lambda: ("image", ip, cert))
    monkeypatch.setattr(sandbox_inventory, "Path", Mock(return_value=Mock(read_text=lambda: "pem")))
    monkeypatch.setattr(ssl, "PEM_cert_to_DER_cert", lambda _: b"pinned")
    monkeypatch.setattr(ssl, "create_default_context", Mock())

    async def fake_connect(host: str, port: int, **kwargs: Any) -> tuple[None, Any]:
        writer = Mock(wait_closed=AsyncMock())
        writer.get_extra_info.return_value.getpeercert.return_value = b"pinned"
        return None, writer

    monkeypatch.setattr(sandbox_inventory.asyncio, "open_connection", fake_connect)

    async def get_missing_squid(path: str) -> httpx.Response:
        if path.endswith("/osb-packages"):
            return httpx.Response(
                200,
                request=httpx.Request("GET", "https://kube" + path),
                json={"spec": {"clusterIP": ip, "ports": [{"port": 3141}, {"port": 3143}]}},
            )
        return httpx.Response(404, request=httpx.Request("GET", "https://kube" + path))

    with pytest.raises(Problem, match="sandbox_profile_changed"):
        await sandbox_inventory.attest(
            Mock(get=AsyncMock(side_effect=get_missing_squid)),
            {"image": "image", "ip": ip, "certificate": cert, "network": "approved_https"},
        )

    # Helm optional NetworkPolicy template rendering
    res = await asyncio.to_thread(
        subprocess.run,
        [
            "helm",
            "template",
            "agentos",
            "deploy/helm/agentos",
            "-n",
            "test-1",
            "-f",
            "deploy/minikube/render.yaml",
            "--set",
            "networkPolicy.enabled=true,networkPolicy.ingressNamespace=traefik",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    docs = [d for d in yaml.safe_load_all(res.stdout) if d]
    netpols = [d for d in docs if d.get("kind") == "NetworkPolicy"]
    assert {d["metadata"]["name"] for d in netpols} == {
        "agentos-api-ingress",
        "agentos-worker-ingress",
    }
    for np in netpols:
        assert "169.254.169.254/32" in str(np["spec"].get("egress"))

    # zstd bounded streaming decode in web_fetch
    from compression import zstd

    from agentos import web_fetch

    zstd_doc = zstd.compress(b'{"hello":"zstd"}')
    zstd_buf = bytearray()
    zstd_dec = zstd.ZstdDecompressor()
    web_fetch._decompress_bounded_stream_chunk(zstd_dec, zstd_doc, zstd_buf, is_zstd=True)
    assert bytes(zstd_buf) == b'{"hello":"zstd"}'
    zstd_bomb = zstd.compress(b"X" * (web_fetch.MAX_FETCH_BYTES + 8192))
    with pytest.raises(Problem) as zstd_bomb_exc:
        web_fetch._decompress_bounded_stream_chunk(
            zstd.ZstdDecompressor(), zstd_bomb, bytearray(), is_zstd=True
        )
    assert zstd_bomb_exc.value.code == "fetch_response_too_large"


@pytest.mark.models
@pytest.mark.asyncio
async def test_image_gen_attempt2_malformed_json_settled_cleanly(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    owner = {"id": "owner", "ws": "workspace", "admin": True}
    with st.connection(True) as db:
        db.execute(
            "INSERT INTO model_connections (id, ws, current_revision) VALUES ('img_c', 'workspace', 1)"
        )
        db.execute(
            """INSERT INTO model_connection_revisions (
                   revision, connection, name, kind, protocol, base_url, model, secret
               ) VALUES (1, 'img_c', 'GemImg', 'image', 'gemini', 'https://img.example.test',
                         'gemini-2.5-flash-image', %s)""",
            (crypto.cipher().encrypt(b"AIzaFakeTestKey123456789012345"),),
        )
    st.enqueue(owner, "Generate hero banner", "req-img-a2")
    claimed = st.claim()
    assert claimed is not None

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                400,
                json={"error": {"message": "Invalid argument: imageSize is not supported"}},
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b"<<<not-valid-json",
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        budget = deep_model.RunBudget(
            max_input_tokens=100_000, max_model_calls=10, max_run_seconds=60
        )
        tool = image_generation.build_generate_image_tool(
            store=st,
            run=claimed,
            http=http,
            image_binding={
                "revision": 1,
                "model": "gemini-2.5-flash-image",
                "connection_id": "img_c",
                "connection_name": "GemImg",
                "input_media": ["image"],
            },
            budget=budget,
            execution_scope="main",
            effective_agent_id="general",
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("generate_image",),
            primary_input_media=(),
            get_active_checkpoint_ref=AsyncMock(return_value=None),
        )
        assert not hasattr(
            image_generation._GeminiImageSdkTransport(http._transport), "last_ok_body"
        )
        assert tool.coroutine is not None
        ai_img = AIMessage(
            content="",
            id="turn-img-a2",
            tool_calls=[
                {
                    "id": "call_img_1",
                    "name": "generate_image",
                    "args": {"prompt": "A calm ocean horizon", "size": "2K"},
                }
            ],
        )
        raw_res = await tool.coroutine(
            runtime=Mock(
                tool_call_id="call_img_1",
                state={"messages": [ai_img]},
                context=claimed,
            ),
            prompt="A calm ocean horizon",
            size="2K",
        )
        text_res = raw_res.content if hasattr(raw_res, "content") else raw_res
        parsed_res = json.loads(text_res) if isinstance(text_res, str) else text_res
        assert calls == 2
        assert parsed_res.get("error") == "invalid_generated_image"


@pytest.mark.tools
@pytest.mark.asyncio
async def test_pinned_transport_doh_under_fake_ip_and_backend_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos import web_fetch

    # RESIDUAL-BUG-01: sleep and connect_unix_socket must live on PinnedPublicNetworkBackend
    backend = web_fetch.PinnedPublicNetworkBackend()
    await backend.sleep(0)
    with pytest.raises(Problem) as unix_exc:
        await backend.connect_unix_socket("/tmp/disallowed.sock")
    assert unix_exc.value.status == 403 and unix_exc.value.code == "fetch_destination_denied"

    # LIVE-BUG-00: under minikube host-proxy Fake-IP system DNS (198.18.0.x) + google_doh,
    # PinnedAsyncTransport() and allow_any_port=True must resolve via Google DoH and connect.
    monkeypatch.setenv("AGENTOS_WEB_DNS_MODE", "google_doh")
    monkeypatch.setattr(
        web_fetch,
        "_resolve_system_dns",
        lambda host, port: ["198.18.0.107"],
    )
    doh_calls: list[str] = []

    async def fake_doh(
        host: str,
        *,
        deadline: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> list[str]:
        del deadline, transport
        doh_calls.append(host)
        return ["93.184.216.34"]

    monkeypatch.setattr(web_fetch, "resolve_google_doh", fake_doh)

    dialed: list[tuple[str, int]] = []

    class _FakeStream:
        def get_extra_info(self, name: str) -> Any:
            if name == "peername":
                return ("93.184.216.34", 443)
            return None

        async def aclose(self) -> None:
            return None

    class _FakeInner:
        async def connect_tcp(self, host: str, port: int, **kwargs: Any) -> Any:
            del kwargs
            dialed.append((host, port))
            return _FakeStream()

    tr_default = web_fetch.PinnedAsyncTransport()
    tr_any_port = web_fetch.PinnedAsyncTransport(allow_any_port=True)
    try:
        tr_default.network_backend._inner = _FakeInner()  # type: ignore[assignment]
        tr_any_port.network_backend._inner = _FakeInner()  # type: ignore[assignment]
        await tr_default.network_backend.connect_tcp("api.z.ai", 443)
        await tr_any_port.network_backend.connect_tcp("generativelanguage.googleapis.com", 8443)
        assert doh_calls == ["api.z.ai", "generativelanguage.googleapis.com"]
        assert dialed == [("93.184.216.34", 443), ("93.184.216.34", 8443)]
    finally:
        await tr_default.aclose()
        await tr_any_port.aclose()


@pytest.mark.multi_agent
@pytest.mark.asyncio
async def test_two_hop_continuation_rerun_materialize_stop_and_subagent_patch_ordinal(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos.apply_patch_tool import ScopeFileCoordinator, build_apply_patch_tool
    from agentos.context_tools import bind_parent_task_call
    from agentos.shared_store import SharedThreadBackend

    st, _ = _init_store(pg_dsn, monkeypatch)
    owner = {"id": "owner", "ws": "workspace", "admin": True}
    peer_agent = st.save_agent(
        owner,
        {"name": "PeerHelper", "instructions": "Assist lead."},
    )
    t_resp = st.enqueue(
        owner,
        "Coordinate multi-hop continuation",
        "req-2hop-init",
        agent_ids=["general", peer_agent["id"]],
    )
    task_id = str(t_resp["id"])
    r0 = st.claim()
    assert r0 is not None
    r0_id = str(r0["id"])
    cancel_cp = {"lease": str(r0["lease"]), "checkpoint_id": "cp-before-barrier"}

    # Persist an answered member message recorded on R0 + a peer_barriers row pointing to R1,
    # then fail R1 -> rerun R2 -> fail R2 after advancing checkpoint -> rerun R3.
    with st.connection(True) as db:
        db.execute(
            """UPDATE runs
                  SET state = 'continued',
                      agent_id = 'general',
                      committed_lease = %s,
                      cancel_checkpoint = %s
                WHERE id = %s""",
            (r0["lease"], jsonb(cancel_cp), r0_id),
        )
        ans_row = db.execute(
            """INSERT INTO messages (task, run, role, text, speaker_user, consumed_by_run)
               VALUES (%s, %s, 'user', 'Approved module auth', 'owner', %s)
               RETURNING seq""",
            (task_id, r0_id, r0_id),
        ).fetchone()
        assert ans_row is not None
        ans_seq = int(ans_row["seq"])
        db.execute(
            """INSERT INTO thread_checkpoints (task, agent_id, checkpoint_ref, input_seq)
               VALUES (%s, 'general', %s, %s)
               ON CONFLICT (task, agent_id) DO UPDATE SET checkpoint_ref = EXCLUDED.checkpoint_ref""",
            (
                task_id,
                jsonb({"lease": str(r0["lease"]), "checkpoint_id": "cp-barrier"}),
                ans_seq,
            ),
        )

        r1_id = "run_hop_1"
        resume_pl = {
            "iid_ask": {"answer_seq": ans_seq, "attachment_ids": []},
            "iid_peer": {"results": []},
        }
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, request_id, input, state, mode,
                   resumed_from_run, agent_id, version, initiating_user,
                   resume_payload, peer_resume, failed_checkpoint_ref, error_code,
                   trace_id, queued_at
               ) VALUES (
                   %s, %s, 'workspace', 'owner', 'req-hop-1', '', 'failed', 'peer_resume',
                   %s, 'general', 1, 'owner',
                   %s, TRUE, %s, 'model_failed',
                   'trace_hop_1', 100.0
               )""",
            (
                r1_id,
                task_id,
                r0_id,
                jsonb(resume_pl),
                jsonb({"lease": "lease-r1", "checkpoint_id": "cp-barrier"}),
            ),
        )
        db.execute(
            """INSERT INTO peer_barriers (
                   run, task, checkpoint_ref, call_order, status, successor
               ) VALUES (%s, %s, %s, %s, 'sealed', %s)""",
            (
                r0_id,
                task_id,
                jsonb({"lease": str(r0["lease"]), "checkpoint_id": "cp-barrier"}),
                ["call_peer_1"],
                r1_id,
            ),
        )
        db.execute("UPDATE tasks SET status = 'failed' WHERE id = %s", (task_id,))

    # First rerun: R1 -> R2 (two hops from R0!)
    st.rerun(owner, task_id, "req-rerun-r2")
    with st.connection(True) as db:
        r2 = db.execute(
            "SELECT * FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1", (task_id,)
        ).fetchone()
        assert r2 is not None
        assert r2["resumed_from_run"] == "run_hop_1"
        mat_r2 = peer_waits.materialize(db, dict(r2))
        assert mat_r2["iid_ask"]["member_answer"] == "Approved module auth"

        # Now simulate R2 advancing past the barrier checkpoint and failing on a later model turn,
        # then rerunning R2 -> R3: peer_barriers.successor must still advance to R3!
        db.execute(
            """UPDATE runs
                  SET state = 'failed',
                      error_code = 'model_failed',
                      failed_checkpoint_ref = %s
                WHERE id = %s""",
            (jsonb({"lease": "lease-r2", "checkpoint_id": "cp-after-barrier"}), r2["id"]),
        )
        db.execute(
            """UPDATE thread_checkpoints
                  SET checkpoint_ref = %s
                WHERE task = %s AND agent_id = 'general'""",
            (jsonb({"lease": "lease-r2", "checkpoint_id": "cp-after-barrier"}), task_id),
        )
        db.execute("UPDATE tasks SET status = 'failed' WHERE id = %s", (task_id,))

    st.rerun(owner, task_id, "req-rerun-r3")
    with st.connection(True) as db:
        r3 = db.execute(
            "SELECT * FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1", (task_id,)
        ).fetchone()
        assert r3 is not None
        pb = db.execute("SELECT successor FROM peer_barriers WHERE run = %s", (r0_id,)).fetchone()
        assert pb is not None and pb["successor"] == r3["id"]

        # Also verify stop_run on a 2-hop barrier continuation restores R0's cancel_checkpoint
        db.execute(
            """UPDATE runs
                  SET peer_resume = TRUE,
                      resume_payload = %s,
                      cancel_checkpoint = NULL
                WHERE id = %s""",
            (jsonb(resume_pl), r3["id"]),
        )
        db.execute(
            """UPDATE thread_checkpoints
                  SET checkpoint_ref = %s
                WHERE task = %s AND agent_id = 'general'""",
            (jsonb({"lease": str(r0["lease"]), "checkpoint_id": "cp-barrier"}), task_id),
        )
        peer_waits.stop_run(db, str(r3["id"]), "cancelled_by_user")
        tc_after = db.execute(
            "SELECT checkpoint_ref FROM thread_checkpoints WHERE task = %s AND agent_id = 'general'",
            (task_id,),
        ).fetchone()
        assert tc_after is not None
        assert tc_after["checkpoint_ref"]["checkpoint_id"] == "cp-before-barrier"

    # RESIDUAL-BUG-06: subagent apply_patch with reused tool_call_id ("call_dup") across 2 turns
    st.enqueue(owner, "Subagent shared patch ordinal", "req-sub-patch-ord")
    sub_run = st.claim()
    assert sub_run is not None
    coord = ScopeFileCoordinator()
    shared_be = SharedThreadBackend(
        store=st,
        run=sub_run,
    )
    patch_tool = build_apply_patch_tool(
        store=st,
        run=sub_run,
        allowed_system_tools=("apply_patch", "write_file", "edit_file"),
        coordinator=coord,
        get_active_checkpoint_ref=AsyncMock(return_value=None),
        shared_backend=shared_be,
    )
    assert patch_tool.coroutine is not None
    ops_1 = [{"op": "add", "path": "/shared/plan.md", "content": "line1\n"}]
    ops_2 = [
        {
            "op": "update",
            "path": "/shared/plan.md",
            "hunks": [{"old_text": "line1", "new_text": "line1\nline2"}],
        }
    ]
    ai_t1 = AIMessage(
        content="",
        id="sub-turn-1",
        tool_calls=[{"id": "call_dup", "name": "apply_patch", "args": {"operations": ops_1}}],
    )
    ai_t2 = AIMessage(
        content="",
        id="sub-turn-2",
        tool_calls=[{"id": "call_dup", "name": "apply_patch", "args": {"operations": ops_2}}],
    )
    with bind_parent_task_call("parent-turn-1", "task-call-1"):
        await patch_tool.coroutine(
            operations=ops_1,
            runtime=Mock(
                tool_call_id="call_dup",
                state={"messages": [ai_t1], "files": {}},
                context=sub_run,
            ),
        )
        await patch_tool.coroutine(
            operations=ops_2,
            runtime=Mock(
                tool_call_id="call_dup",
                state={"messages": [ai_t1, ai_t2], "files": {}},
                context=sub_run,
            ),
        )

    read_shared = shared_be.download_files(["/plan.md"])
    assert read_shared[0].content is not None
    assert read_shared[0].content.decode("utf-8").strip().splitlines() == ["line1", "line2"]


@pytest.mark.workspace
@pytest.mark.asyncio
async def test_context_bound_model_secret_url_path_at_sign_and_support_egress_policies(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos.redaction import redact_text

    st, _ = _init_store(pg_dsn, monkeypatch)
    app = api_mod.create_app(st)
    with TestClient(app, headers={"X-Workspace-Request": "1"}) as client:
        client.post(
            "/api/login", json={"username": "owner", "password": "OwnerPassword123!"}
        ).raise_for_status()
        created = client.post(
            "/api/model-connections",
            json={
                "name": "ContextBoundModel",
                "kind": "chat",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-5.4-mini",
                "api_key": "sk-contextBoundSecret987654321",
            },
        )
        assert created.status_code == 200, created.text

    with st.connection() as db:
        row = db.execute(
            "SELECT secret FROM model_connection_revisions ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        assert row is not None and row["secret"] is not None
        raw_sec = bytes(row["secret"])
        assert crypto.decrypt_secret(raw_sec, context="model_connections") == "sk-contextBoundSecret987654321"
        with pytest.raises(InvalidToken):
            crypto.decrypt_secret(raw_sec, context="event_channels")

    # RESCAN-NEW-05: explicit `:port/path/.../alice@corp.com` must NOT be redacted as URL userinfo
    harmless_url = "https://registry.example.com:8443/orgs/acme/members/alice@corp.com"
    assert redact_text(harmless_url) == harmless_url
    sr = StreamRedactor()
    assert sr.push(harmless_url) + sr.finish() == harmless_url

    secret_url = "https://admin:myTopSecret99@registry.example.com:8443/v1"
    assert redact_text(secret_url) == f"https://admin:{REDACTED}@registry.example.com:8443/v1"

    # RESCAN-PRIOR-16: main chart IPv6 IMDS exclusion + support chart egress NetworkPolicy coverage
    main_res = await asyncio.to_thread(
        subprocess.run,
        [
            "helm",
            "template",
            "agentos",
            "deploy/helm/agentos",
            "-n",
            "test-1",
            "-f",
            "deploy/minikube/render.yaml",
            "--set",
            "networkPolicy.enabled=true",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    main_netpols = [
        d for d in yaml.safe_load_all(main_res.stdout) if d and d.get("kind") == "NetworkPolicy"
    ]
    for np in main_netpols:
        assert "fd00:ec2::254/128" in str(np["spec"].get("egress"))

    sup_res = await asyncio.to_thread(
        subprocess.run,
        [
            "helm",
            "template",
            "support",
            "deploy/sandbox/support",
            "-n",
            "packages",
            "--set",
            "boxes=boxes,workers=workers,system=control,enabled=true",
            "--set-string",
            "inventoryImage=inventory,cacheIP=10.96.1.1",
            "--set-string",
            "image=box@sha256:" + "a" * 64 + ",certificate=" + "b" * 64,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    sup_netpols = {
        d["metadata"]["name"]: d
        for d in yaml.safe_load_all(sup_res.stdout)
        if d and d.get("kind") == "NetworkPolicy"
    }
    assert "Egress" in sup_netpols["package-ingress"]["spec"]["policyTypes"]
    assert "Egress" in sup_netpols["inventory-ingress"]["spec"]["policyTypes"]
