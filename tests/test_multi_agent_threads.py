"""Deterministic tests for multi-Agent shared threads (MAT-01 through MAT-12)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pg_harness import temporary_test_schema

from agentos.api import create_app
from agentos.channels import reconcile_revoked_channel_waits
from agentos.deep_model import BusinessToolError, FatalRunError
from agentos.general_tools import RESERVED_MODEL_NAMES, SYSTEM_TOOL_NAMES
from agentos.mentions import allocate_handle, resolve_mentions
from agentos.pending_writes import mark_uncertain, reserve_write, write_keys
from agentos.runtime import ChatModel, Worker
from agentos.shared_store import SharedThreadBackend, resolve_shared_mount_prefix
from agentos.sqlite_import import import_sqlite_workspace
from agentos.store import Problem, Settings, Store, salted_password, uid


def _reply(message: Mapping[str, Any], *, prompt_tokens: int = 20, completion_tokens: int = 10) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "cmpl-" + uid()[:8],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", **dict(message)},
                    "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def _tool_call(name: str, args: Mapping[str, Any], call_id: str | None = None) -> dict[str, Any]:
    return {
        "content": "",
        "tool_calls": [
            {
                "id": call_id or ("call_" + uid()[:8]),
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(dict(args), ensure_ascii=False)},
            }
        ],
    }


def _login_client(store: Store, username: str, password: str = "testing-secret") -> TestClient:
    app = create_app(store)
    client = TestClient(app, headers={"X-Workspace-Request": "1"})
    res = client.post("/api/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return client


def _add_user(store: Store, user_id: str, username: str) -> dict[str, Any]:
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO users (id, ws, username, password, locale)
               VALUES (%s, 'workspace', %s, %s, 'en')
               ON CONFLICT (id) DO NOTHING""",
            (user_id, username, salted_password("testing-secret")),
        )
    return {"id": user_id, "ws": "workspace", "username": username}


def _create_agent(
    admin_client: TestClient,
    name: str,
    instructions: str = "Assist carefully.",
    *,
    capability_groups: list[str] | None = None,
    tools: list[str] | None = None,
    model_connection: str | None = None,
    delegate_ids: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "instructions": instructions,
        "tools": tools or [],
    }
    if capability_groups is not None:
        payload["capability_groups"] = capability_groups
    if model_connection is not None:
        payload["model_connection"] = model_connection
    if delegate_ids is not None:
        payload["delegate_ids"] = delegate_ids
    res = admin_client.post("/api/agents", json=payload)
    assert res.status_code == 200, res.text
    return dict(res.json())


# ---------------------------------------------------------------------------
# MAT-01: Schema upgrade, two-pass SQLite import, offset-bound mentions,
#         collision-proof handles, and task_assign 503 retry continuity.
# ---------------------------------------------------------------------------


def test_schema_upgrade_and_sqlite_import(tmp_path: Path) -> None:
    # 1. Verify collision-proof handle allocation (reserved words + colliding 6-char ID prefixes)
    taken: set[str] = set()
    h_all = allocate_handle("All", "abcdef111111", taken)
    assert h_all == "all-abcdef"
    taken.add(h_all)
    h_dup_prefix = allocate_handle("All", "abcdef222222", taken)
    assert h_dup_prefix == "all-abcdef2222"
    taken.add(h_dup_prefix)
    h_dup_10 = allocate_handle("All", "abcdef222299", taken)
    assert h_dup_10 == "all-2"

    # 2. Verify offset-bound mention_tokens precedence over post-selection rename swap
    # Text: "@Reviewer @Perf Reviewer @Reviewer\n```md\n@Security Reviewer\n```"
    # Final span [25, 34) was menu-selected for Agent A before owner renamed A->"Lead Reviewer" and B->"Reviewer"
    text = "@Reviewer @Perf Reviewer @Reviewer\n```md\n@Security Reviewer\n```"
    assert text[25:34] == "@Reviewer"
    resolved = resolve_mentions(
        text,
        [{"agent_id": "agent-a", "start": 25, "end": 34, "text": "@Reviewer"}],
        [
            {"id": "agent-a", "name": "Lead Reviewer", "handle": "lead-reviewer"},
            {"id": "agent-b", "name": "Reviewer", "handle": "reviewer"},
            {"id": "agent-p", "name": "Perf Reviewer", "handle": "perf-reviewer"},
            {"id": "agent-s", "name": "Security Reviewer", "handle": "security-reviewer"},
        ],
        in_thread=False,
    )
    assert resolved == ["agent-b", "agent-p", "agent-a"]

    # Invalid span raises 422 invalid_mention_span
    with pytest.raises(Problem) as exc_span:
        resolve_mentions(
            "@Reviewer hello",
            [{"agent_id": "agent-a", "start": 0, "end": 5, "text": "@Wrong"}],
            [{"id": "agent-a", "name": "Reviewer"}],
            in_thread=False,
        )
    assert exc_span.value.status == 422 and exc_span.value.code == "invalid_mention_span"

    # 3. Verify two-pass idempotent SQLite import into fresh PG schema
    sqlite_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(sqlite_path))
    conn.executescript(
        """
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE routers (id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
        CREATE TABLE users (id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT NOT NULL, password TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, locale TEXT NOT NULL DEFAULT 'en');
        CREATE TABLE agents (id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE versions (agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, model TEXT NOT NULL, tools TEXT NOT NULL, PRIMARY KEY (agent, version));
        CREATE TABLE tasks (id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, router_id TEXT NOT NULL DEFAULT 'main', ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL);
        CREATE TABLE task_members (member TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY (member, task));
        CREATE TABLE runs (id TEXT PRIMARY KEY, seq INTEGER NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, request_id TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'normal', question_id TEXT, lease TEXT, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL, run TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL);
        CREATE TABLE pending_routes (run TEXT PRIMARY KEY, task TEXT NOT NULL UNIQUE, candidates TEXT NOT NULL);
        CREATE TABLE thread_checkpoints (task TEXT PRIMARY KEY, checkpoint_ref TEXT NOT NULL, input_seq INTEGER NOT NULL, interrupt_id TEXT, question_id TEXT, question_options TEXT, pending_questions TEXT);
        CREATE TABLE task_delegate_versions (task TEXT NOT NULL, delegate TEXT NOT NULL, version INTEGER NOT NULL, subagent_name TEXT NOT NULL, PRIMARY KEY (task, delegate));
        CREATE TABLE mcp_servers (id TEXT PRIMARY KEY, ws TEXT NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL DEFAULT 0, client_id TEXT, client_secret BLOB, callback TEXT, deleted INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE mcp_waits (question TEXT PRIMARY KEY, task TEXT NOT NULL, server TEXT NOT NULL, member TEXT NOT NULL, invalidated INTEGER NOT NULL DEFAULT 0);

        INSERT INTO workspaces VALUES ('workspace', 'Workspace');
        INSERT INTO routers VALUES ('main', 'workspace', 'owner');
        INSERT INTO users VALUES ('owner', 'workspace', 'owner', 'hash', 1, 'en');
        INSERT INTO agents VALUES ('general', 'workspace', 'owner', 'General Agent', 100.0);
        INSERT INTO agents VALUES ('spec1', 'workspace', 'owner', 'Specialist One', 101.0);
        INSERT INTO versions VALUES ('general', 1, 'General Agent', 'Help', 'glm-5.4', '[]');
        INSERT INTO versions VALUES ('spec1', 1, 'Specialist One', 'Specialize', 'glm-5.4', '[]');
        INSERT INTO mcp_servers VALUES ('srv1', 'workspace', 'Srv1', 'https://example.test/mcp', 'oauth', 0, NULL, NULL, NULL, 0);

        -- Assigned waiting task with delegate + checkpoint + mcp_wait
        INSERT INTO tasks VALUES ('t-assigned', 'th-assigned', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Assigned', 'waiting', 'q-1', 200.0);
        INSERT INTO task_members VALUES ('owner', 't-assigned');
        INSERT INTO runs VALUES ('r-assigned', 1, 't-assigned', 'workspace', 'owner', 'Hello', 'waiting', 'req-1', 'normal', 'q-1', NULL, NULL, 1);
        INSERT INTO messages (task, run, role, text) VALUES ('t-assigned', 'r-assigned', 'user', 'Hello');
        INSERT INTO messages (task, run, role, text) VALUES ('t-assigned', 'r-assigned', 'assistant', 'Need auth');
        INSERT INTO thread_checkpoints VALUES ('t-assigned', '{"lease":"l1","checkpoint_id":"cp1","file":"l1.sqlite"}', 1, 'intr-1', 'q-1', '[]', NULL);
        INSERT INTO task_delegate_versions VALUES ('t-assigned', 'spec1', 1, 'specialist-one');
        INSERT INTO mcp_waits VALUES ('q-1', 't-assigned', 'srv1', 'owner', 0);

        -- Unassigned task with active pending_routes -> must NOT seed task_agents!
        INSERT INTO tasks VALUES ('t-unassigned', 'th-unassigned', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Route me', 'failed', NULL, 201.0);
        INSERT INTO task_members VALUES ('owner', 't-unassigned');
        INSERT INTO runs VALUES ('r-unassigned', 2, 't-unassigned', 'workspace', 'owner', 'Route me', 'failed', 'req-2', 'normal', NULL, NULL, NULL, 1);
        INSERT INTO messages (task, run, role, text) VALUES ('t-unassigned', 'r-unassigned', 'user', 'Route me');
        INSERT INTO pending_routes VALUES ('r-unassigned', 't-unassigned', '[{"id":"general","version":1,"name":"General Agent","instructions":"Help"}]');
        """
    )
    conn.commit()
    conn.close()

    cp_dir = tmp_path / f"{sqlite_path.name}.checkpoints" / "th-assigned"
    cp_dir.mkdir(parents=True, exist_ok=True)
    cp_file = cp_dir / "l1.sqlite3"
    cp_conn = sqlite3.connect(str(cp_file))
    cp_payload = json.dumps(
        {
            "v": 1,
            "id": "cp1",
            "ts": "2026-01-01T00:00:00+00:00",
            "channel_values": {},
            "channel_versions": {},
            "versions_seen": {},
        }
    ).encode("utf-8")
    cp_meta = json.dumps({"source": "loop", "step": 0, "writes": {}}).encode("utf-8")
    cp_conn.executescript(
        """
        CREATE TABLE checkpoints (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT, parent_checkpoint_id TEXT, type TEXT, checkpoint BLOB, metadata BLOB);
        CREATE TABLE writes (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT, task_id TEXT, idx INTEGER, channel TEXT, type TEXT, value BLOB);
        """
    )
    cp_conn.execute(
        "INSERT INTO checkpoints VALUES ('th-assigned', '', 'cp1', NULL, 'json', ?, ?)",
        (cp_payload, cp_meta),
    )
    cp_conn.commit()
    cp_conn.close()

    with temporary_test_schema(prefix="mat01_imp") as (_schema, dsn):
        store = Store(Settings(dsn, password="testing-secret"))
        try:
            # Pass 1 & Pass 2 idempotency
            import_sqlite_workspace(store, sqlite_path)
            import_sqlite_workspace(store, sqlite_path)
            with store.connection() as db:
                ta_assigned = db.execute(
                    "SELECT agent_id, version, handle FROM task_agents WHERE task = 't-assigned'"
                ).fetchall()
                assert len(ta_assigned) == 1 and ta_assigned[0]["agent_id"] == "general"

                ta_unassigned = db.execute(
                    "SELECT * FROM task_agents WHERE task = 't-unassigned'"
                ).fetchall()
                assert ta_unassigned == []

                cp = db.execute(
                    "SELECT task, agent_id FROM thread_checkpoints WHERE task = 't-assigned'"
                ).fetchone()
                assert cp is not None and cp["agent_id"] == "general"

                tdv = db.execute(
                    "SELECT parent_agent, delegate FROM task_delegate_versions WHERE task = 't-assigned'"
                ).fetchone()
                assert tdv is not None and tdv["parent_agent"] == "general" and tdv["delegate"] == "spec1"

                mw = db.execute(
                    "SELECT agent_id, run FROM mcp_waits WHERE question = 'q-1'"
                ).fetchone()
                assert mw is not None and mw["agent_id"] == "general" and mw["run"] == "r-assigned"

                pr = db.execute(
                    "SELECT route_scope FROM pending_routes WHERE task = 't-unassigned'"
                ).fetchone()
                assert pr is not None and pr["route_scope"] == "task_assign"
        finally:
            store.db.close()


@pytest.mark.asyncio
async def test_task_assign_503_retry_defers_enrollment_and_preserves_v1(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    billing = _create_agent(admin_c, "Billing Helper", "Read billing docs.")

    # Fail initial Router call with 503 (exhausting all retries), then succeed on follow-up retry
    fail_routing = True

    def handler(req: httpx.Request) -> httpx.Response:
        if fail_routing:
            return httpx.Response(503, headers={"Retry-After": "0"})
        body = json.loads(req.content)
        msgs = json.dumps(body["messages"])
        if "Choose the best available agent" in msgs:
            return _reply({"content": billing["id"]})
        return _reply({"content": "Billing README handled."})

    # Submit unmentioned prompt -> automatic task_assign route
    t_res = admin_c.post(
        "/api/tasks",
        json={"text": "Read the billing README", "request_id": "req-ta-1"},
    )
    assert t_res.status_code == 200
    t = t_res.json()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()

        # After failed routing, task_agents MUST still be empty!
        with store.connection() as db:
            ta_before = db.execute(
                "SELECT * FROM task_agents WHERE task = %s", (t["id"],)
            ).fetchall()
            assert ta_before == []

        # Owner publishes v2 of Billing Helper before retry
        upd = admin_c.put(
            f"/api/agents/{billing['id']}",
            json={
                "name": "Billing Helper Pro",
                "instructions": "New v2 instructions",
                "model": "",
                "tools": [],
            },
        )
        assert upd.status_code == 200 and upd.json()["version"] == 2

        # Post follow-up retry -> must inherit v1 candidate snapshot and enroll once
        fail_routing = False
        r2 = admin_c.post(
            f"/api/threads/{t['thread_id']}/messages",
            json={"text": "Retry", "request_id": "req-ta-2"},
        )
        assert r2.status_code == 200
        assert await worker.once()

    detail = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert detail["status"] == "completed"
    assert detail["agent_id"] == billing["id"]
    assert detail["version"] == 1
    assert len(detail["agents"]) == 1
    assert detail["agents"][0]["agent_id"] == billing["id"]
    assert detail["agents"][0]["version"] == 1


# ---------------------------------------------------------------------------
# MAT-02: Roster invite/remove lifecycle, access checks, and mixed media gate
# ---------------------------------------------------------------------------


def test_roster_lifecycle_and_no_single_agent_accepts_mixed_media(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alice", "alice")
    _add_user(store, "u-charlie", "charlie")
    admin_c = _login_client(store, "owner")
    alice_c = _login_client(store, "alice")
    charlie_c = _login_client(store, "charlie")

    # Configure image-only connection and pdf-only connection
    c_img = admin_c.post(
        "/api/model-connections",
        json={
            "name": "ImgOnly",
            "base_url": "https://img.example/v1",
            "model": "img-model",
            "input_media": ["image"],
        },
    ).json()
    c_pdf = admin_c.post(
        "/api/model-connections",
        json={
            "name": "PdfOnly",
            "base_url": "https://pdf.example/v1",
            "model": "pdf-model",
            "input_media": ["pdf"],
        },
    ).json()

    a_img = _create_agent(admin_c, "Architect", "Design", model_connection=c_img["id"])
    a_pdf = _create_agent(admin_c, "Security Reviewer", "Audit", model_connection=c_pdf["id"])
    a_extra = _create_agent(admin_c, "Perf Reviewer", "Optimize")

    # Multi-Agent creation via agent_ids
    t = alice_c.post(
        "/api/tasks",
        json={
            "text": "Kick off review",
            "request_id": "req-mat02-1",
            "agent_ids": [a_img["id"], a_pdf["id"]],
        },
    ).json()
    tid = t["thread_id"]

    # Non-member charlie gets 404 on roster GET/POST/DELETE
    assert charlie_c.get(f"/api/threads/{tid}/agents").status_code == 404
    assert charlie_c.post(f"/api/threads/{tid}/agents", json={"agent_id": a_extra["id"]}).status_code == 404
    assert charlie_c.delete(f"/api/threads/{tid}/agents/{a_pdf['id']}").status_code == 404

    # Mentioning uninvited Perf Reviewer returns 422 agent_not_in_thread
    bad_m = alice_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@Perf Reviewer help", "request_id": "req-mat02-uninv"},
    )
    assert bad_m.status_code == 422 and bad_m.json()["error"] == "agent_not_in_thread"

    # Invite Perf Reviewer, then publish v2 of Perf Reviewer, remove and re-invite -> keeps v1 & handle!
    inv = alice_c.post(f"/api/threads/{tid}/agents", json={"agent_id": a_extra["id"]})
    assert inv.status_code == 200
    orig_handle = inv.json()["handle"]
    assert inv.json()["version"] == 1

    admin_c.put(
        f"/api/agents/{a_extra['id']}",
        json={"name": "Perf v2", "instructions": "v2", "model": "", "tools": []},
    )
    assert alice_c.delete(f"/api/threads/{tid}/agents/{a_extra['id']}").status_code == 200
    reinv = alice_c.post(f"/api/threads/{tid}/agents", json={"agent_id": a_extra["id"]})
    assert reinv.status_code == 200
    assert reinv.json()["version"] == 1
    assert reinv.json()["handle"] == orig_handle

    # Cannot remove last active Agent (409 last_agent_cannot_be_removed)
    assert alice_c.delete(f"/api/threads/{tid}/agents/{a_extra['id']}").status_code == 200
    assert alice_c.delete(f"/api/threads/{tid}/agents/{a_pdf['id']}").status_code == 200
    last_rm = alice_c.delete(f"/api/threads/{tid}/agents/{a_img['id']}")
    assert last_rm.status_code == 409 and last_rm.json()["error"] == "last_agent_cannot_be_removed"

    # Re-invite PDF agent and check mixed image + PDF attachment upload check -> 422 no_compatible_agent
    alice_c.post(f"/api/threads/{tid}/agents", json={"agent_id": a_pdf["id"]})
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    up_img = alice_c.post(
        "/api/uploads",
        params={"name": "shot.png", "thread_id": tid},
        content=buf.getvalue(),
        headers={"Content-Type": "image/png"},
    )
    assert up_img.status_code == 200, up_img.text
    minimal_pdf = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 100]>>endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
        b"0000000056 00000 n \n0000000111 00000 n \n"
        b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n178\n%%EOF\n"
    )
    up_pdf = alice_c.post(
        "/api/uploads",
        params={"name": "spec.pdf", "thread_id": tid},
        content=minimal_pdf,
        headers={"Content-Type": "application/pdf"},
    )
    assert up_pdf.status_code == 200, up_pdf.text

    # Submitting BOTH image and PDF without @mention (where neither Agent alone supports both) -> 422 no_compatible_agent
    mix_res = alice_c.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "Review both attachments",
            "request_id": "req-mat02-mix",
            "attachment_ids": [up_img.json()["id"], up_pdf.json()["id"]],
        },
    )
    assert mix_res.status_code == 422 and mix_res.json()["error"] == "no_compatible_agent"


# ---------------------------------------------------------------------------
# MAT-03: Target-serialized thread_turn routing without double-billing Router
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_target_serialized_thread_turn_routing(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design systems.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit security.")

    # Create thread with Architect, then invite Security Reviewer
    t = admin_c.post(
        "/api/tasks",
        json={"text": "Start thread", "request_id": "req-m3-0", "agent_id": arch["id"]},
    ).json()
    tid = t["thread_id"]
    admin_c.post(f"/api/threads/{tid}/agents", json={"agent_id": sec["id"]})

    # Complete initial run so Architect is idle
    def simple_handler(_req: httpx.Request) -> httpx.Response:
        return _reply({"content": "Initial done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simple_handler)) as http:
        assert await Worker(store, ChatModel(http), None).once()

    # Now enqueue explicit @architect (R1) AND unmentioned M1 (thread_turn -> picks Architect)
    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@architect Slow task R1", "request_id": "req-m3-r1"},
    )
    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "Unmentioned follow-up M1", "request_id": "req-m3-m1"},
    )

    # Claim R1 (so Architect is currently RUNNING!), then have Worker 2 run M1's thread_turn route
    r1 = store.claim()
    assert r1 is not None and r1["agent_id"] == arch["id"]

    router_calls = 0
    agent_calls: list[str] = []

    def transport(req: httpx.Request) -> httpx.Response:
        nonlocal router_calls
        body = json.loads(req.content)
        text_all = json.dumps(body["messages"])
        if (
            ("Choose" in text_all or "candidates" in text_all.lower() or "route" in text_all.lower())
            and arch["id"] in text_all
            and sec["id"] in text_all
        ):
            router_calls += 1
            return _reply({"content": arch["id"]})
        agent_calls.append(text_all)
        return _reply({"content": f"Reply #{len(agent_calls)}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        w2 = Worker(store, ChatModel(http), None)
        # Worker 2 claims M1 (thread_turn), routes to Architect, sees Architect is busy -> deletes pending_routes & re-queues!
        assert await w2.once()
        assert router_calls == 1
        assert agent_calls == []  # Did NOT enter execute_graph while R1 is running!

        with store.connection() as db:
            pr_left = db.execute("SELECT * FROM pending_routes WHERE task = %s", (t["id"],)).fetchall()
            assert pr_left == []
            m1_row = db.execute(
                "SELECT state, agent_id FROM runs WHERE request_id = 'req-m3-m1'"
            ).fetchone()
            assert m1_row is not None and m1_row["state"] == "queued" and m1_row["agent_id"] == arch["id"]

        # While R1 is still running, Worker 2 cannot claim M1 yet
        assert not await w2.once()

        # Finish R1 -> now Worker 2 claims M1 directly WITHOUT re-calling Router!
        store.finish(r1, "completed", "R1 finished.")
        assert await w2.once()
        assert router_calls == 1  # Zero double-billing of Router!
        assert len(agent_calls) == 1


# ---------------------------------------------------------------------------
# MAT-04 & MAT-05: Stage planning, parallel Stage-0, snapshot_msg_seq,
#                  all-peers-complete Stage-1 unlock, bound_model_snapshot,
#                  idempotency 200 vs 409, and sequential fallback.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_parallel_and_sequential_stages_snapshot_and_model_binding(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alice", "alice")
    admin_c = _login_client(store, "owner")
    alice_c = _login_client(store, "alice")

    conn1 = admin_c.post(
        "/api/model-connections",
        json={"name": "ConnV1", "base_url": "https://v1.example/v1", "model": "model-v1"},
    ).json()
    arch = _create_agent(admin_c, "Architect", "Design API.", model_connection=conn1["id"])
    sec = _create_agent(admin_c, "Security Reviewer", "Audit security.", model_connection=conn1["id"])
    perf = _create_agent(admin_c, "Perf Reviewer", "Audit perf.", model_connection=conn1["id"])

    # Create 3-Agent thread with @architect @security-reviewer @perf-reviewer
    res1 = alice_c.post(
        "/api/tasks",
        json={
            "text": "@Architect @Security Reviewer @Perf Reviewer Review this",
            "request_id": "req-mat05-plan",
            "agent_ids": [arch["id"], sec["id"], perf["id"]],
        },
    )
    assert res1.status_code == 200
    t = res1.json()
    tid = t["thread_id"]

    # Idempotency replay: identical returns 200; reversed target order returns 409!
    replay_ok = alice_c.post(
        "/api/tasks",
        json={
            "text": "@Architect @Security Reviewer @Perf Reviewer Review this",
            "request_id": "req-mat05-plan",
            "agent_ids": [arch["id"], sec["id"], perf["id"]],
        },
    )
    assert replay_ok.status_code == 200 and replay_ok.json()["id"] == t["id"]
    replay_conflict = alice_c.post(
        "/api/tasks",
        json={
            "text": "@Architect @Security Reviewer @Perf Reviewer Review this",
            "request_id": "req-mat05-plan",
            "agent_ids": [perf["id"], sec["id"], arch["id"]],
        },
    )
    assert replay_conflict.status_code == 409

    # Owner edits ConnV1 -> model-v2 AFTER submission acceptance!
    # In-flight Stage-0 and Stage-1 items MUST retain acceptance-time model-v1 via bound_model_snapshot!
    upd_conn = admin_c.put(
        f"/api/model-connections/{conn1['id']}",
        json={"name": "ConnV1", "base_url": "https://v1.example/v1", "model": "model-v2"},
    )
    assert upd_conn.status_code == 200

    # Plan stages: Stage 0 = [arch, sec] (parallel), Stage 1 = [perf] (sequential after both)
    def stage_plan_transport(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        sys_txt = json.dumps(body["messages"])
        if "stage_plan" in sys_txt or "stages" in sys_txt:
            return _reply(
                {
                    "content": json.dumps(
                        {"stages": [[arch["id"], sec["id"]], [perf["id"]]]}
                    )
                }
            )
        return _reply({"content": "Unexpected"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(stage_plan_transport)) as http:
        assert await Worker(store, ChatModel(http), None).once()

    # After stage_plan: Stage 0 has 2 queued runs, Stage 1 has ZERO runs yet!
    with store.connection() as db:
        s1_runs = db.execute(
            "SELECT * FROM runs WHERE task = %s AND stage_index = 1", (t["id"],)
        ).fetchall()
        assert s1_runs == []
        s1_wi = db.execute(
            "SELECT status, run_id FROM task_work_items WHERE task = %s AND stage_index = 1",
            (t["id"],),
        ).fetchone()
        assert s1_wi is not None and s1_wi["status"] == "pending" and s1_wi["run_id"] is None

    # Claim BOTH Stage-0 peers concurrently across two Workers!
    r_s0_a = store.claim()
    r_s0_b = store.claim()
    assert r_s0_a is not None and r_s0_b is not None
    assert {r_s0_a["agent_id"], r_s0_b["agent_id"]} == {arch["id"], sec["id"]}
    # Verify acceptance-time model-v1 snapshot was honored!
    assert r_s0_a["model"] == "model-v1" and r_s0_b["model"] == "model-v1"

    # Complete ONLY r_s0_a -> Stage 1 MUST STILL have ZERO runs!
    store.finish(r_s0_a, "completed", "FAST-PEER-901 complete.")
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) AS c FROM runs WHERE task = %s AND stage_index = 1",
                (t["id"],),
            ).fetchone()["c"]
            == 0
        )

    # Verify r_s0_b's snapshot_msg_seq EXCLUDES FAST-PEER-901 in search_history!
    from agentos.context_tools import build_search_history_tool

    search_tool = build_search_history_tool(store=store, run=r_s0_b)
    # Invoke directly via store query verification: snapshot_msg_seq < FAST-PEER-901 seq
    with store.connection() as db:
        fast_seq = db.execute(
            "SELECT seq FROM messages WHERE task = %s AND text LIKE '%%FAST-PEER-901%%'",
            (t["id"],),
        ).fetchone()["seq"]
        assert int(r_s0_b["snapshot_msg_seq"]) < int(fast_seq)
    assert search_tool.name == "search_history"

    # Now complete r_s0_b -> Stage 1 unlocks ONCE with BOTH replies inside snapshot_msg_seq and model-v1!
    store.finish(r_s0_b, "completed", "SECOND-PEER-902 complete.")
    r_s1 = store.claim()
    assert r_s1 is not None and r_s1["agent_id"] == perf["id"]
    assert r_s1["model"] == "model-v1"
    peer_texts = [p["text"] for p in r_s1["peer_updates"]]
    assert any("FAST-PEER-901" in x for x in peer_texts)
    assert any("SECOND-PEER-902" in x for x in peer_texts)
    store.finish(r_s1, "completed", "Perf synthesis complete.")

    # Verify malformed plan_stages output falls back to a single parallel stage [ordered_agents]
    alice_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@perf-reviewer @architect Fallback check", "request_id": "req-mat05-fb"},
    )

    def malformed_plan(_req: httpx.Request) -> httpx.Response:
        return _reply({"content": "not valid json {{"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(malformed_plan)) as http:
        assert await Worker(store, ChatModel(http), None).once()

    with store.connection() as db:
        fb_wis = db.execute(
            """SELECT stage_index, ordinal, assignee_agent, status
               FROM task_work_items
               WHERE task = %s AND prompt LIKE '%%Fallback check%%'
               ORDER BY ordinal ASC""",
            (t["id"],),
        ).fetchall()
        event = db.execute(
            """SELECT e.data FROM run_events e JOIN runs r ON r.id = e.run
               WHERE r.task = %s AND e.kind = 'stage_plan_published'
               ORDER BY e.seq DESC LIMIT 1""", (t["id"],),
        ).fetchone()
        assert event["data"]["fallback_reason"] == "invalid_stage_plan_fallback"
        # Single parallel stage fallback: Stage 0 = [perf, arch] both queued concurrently!
        assert [
            (w["stage_index"], w["ordinal"], w["assignee_agent"], w["status"]) for w in fb_wis
        ] == [
            (0, 0, perf["id"], "queued"),
            (0, 1, arch["id"], "queued"),
        ]


# ---------------------------------------------------------------------------
# MAT-06 & MAT-07: Per-Agent isolation, running-state OAuth, and revoked
#                  Channel orphaned-wait cleanup (including invalidated=TRUE)
# ---------------------------------------------------------------------------


def test_independent_waits_and_revoked_channel_orphaned_wait_isolation(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alice", "alice")
    _add_user(store, "u-bob", "bob")
    admin_c = _login_client(store, "owner")

    arch = _create_agent(admin_c, "Architect", "Design.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")

    # Create multi-Agent thread owned by owner and register as a channel thread
    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "@Architect @Security Reviewer Start",
            "request_id": "req-m7-0",
            "agent_ids": [arch["id"], sec["id"]],
        },
    ).json()
    tid = t["id"]

    # Create a personal OAuth MCP server
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (id, ws, name, url, auth, deleted)
               VALUES ('srv-gh', 'workspace', 'GitHub OAuth', 'https://gh.example/mcp', 'oauth', FALSE)"""
        )
        db.execute(
            """INSERT INTO channel_threads (ws, provider, repo, item_kind, item_number, task, github_state, created)
               VALUES ('workspace', 'github', 'acme/app', 'pr', 42, %s, 'open', %s)""",
            (tid, time.time()),
        )
        # Create two waiting Runs: Architect waiting on alice's MCP OAuth (with server later deleted -> invalidated=TRUE),
        # Security Reviewer waiting on bob's authorized ask_user/OAuth!
        r_arch = uid()
        r_sec = uid()
        db.execute(
            """INSERT INTO runs (id, task, ws, author, initiating_user, agent_id, version, input, state, request_id, mode, question_id)
               VALUES (%s, %s, 'workspace', 'u-alice', 'u-alice', %s, 1, 'arch turn', 'waiting', 'r-arch-w', 'normal', 'q-arch-oauth'),
                      (%s, %s, 'workspace', 'u-bob', 'u-bob', %s, 1, 'sec turn', 'waiting', 'r-sec-w', 'normal', 'q-sec-oauth')""",
            (r_arch, tid, arch["id"], r_sec, tid, sec["id"]),
        )
        db.execute(
            """INSERT INTO thread_checkpoints (task, agent_id, checkpoint_ref, input_seq, interrupt_id, question_id, pending_questions)
               VALUES (%s, %s, '{"lease":"la","checkpoint_id":"cpa"}'::jsonb, 1, 'intr-a', 'q-arch-oauth',
                       '[{"question_id":"q-arch-oauth","interrupt_id":"intr-a","text":"Auth A","mcp_server":"srv-gh"}]'::jsonb),
                      (%s, %s, '{"lease":"lb","checkpoint_id":"cpb"}'::jsonb, 1, 'intr-b', 'q-sec-oauth',
                       '[{"question_id":"q-sec-oauth","interrupt_id":"intr-b","text":"Auth B","mcp_server":"srv-gh"}]'::jsonb)""",
            (tid, arch["id"], tid, sec["id"]),
        )
        # Mark alice's wait as invalidated=TRUE (simulating admin deleting MCP server BEFORE revoking alice's channel access!)
        db.execute(
            """INSERT INTO mcp_waits (question, task, server, member, invalidated, agent_id, run)
               VALUES ('q-arch-oauth', %s, 'srv-gh', 'u-alice', TRUE, %s, %s),
                      ('q-sec-oauth', %s, 'srv-gh', 'u-bob', FALSE, %s, %s)""",
            (tid, arch["id"], r_arch, tid, sec["id"], r_sec),
        )
        db.execute("UPDATE tasks SET status = 'running' WHERE id = %s", (tid,))

    # Reconcile with ONLY bob authorized (alice revoked) -> must clear ONLY Architect's orphaned wait even though invalidated=TRUE & task was running!
    cmap = tmp_path / "channel-map.yaml"
    cmap.write_text(
        "users:\n"
        "  bob: bob-gh\n"
        "repositories:\n"
        "  acme/app:\n"
        "    developers: [bob]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap))
    reconcile_revoked_channel_waits(store)
    with store.connection() as db:
        cp_arch = db.execute(
            "SELECT interrupt_id FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
            (tid, arch["id"]),
        ).fetchone()
        cp_sec = db.execute(
            "SELECT interrupt_id FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
            (tid, sec["id"]),
        ).fetchone()
        run_arch = db.execute("SELECT state, error_code FROM runs WHERE id = %s", (r_arch,)).fetchone()
        run_sec = db.execute("SELECT state FROM runs WHERE id = %s", (r_sec,)).fetchone()
        assert cp_arch is None
        assert run_arch is not None and run_arch["state"] == "failed" and run_arch["error_code"] == "mcp_connection_required"
        # Security Reviewer's checkpoint & wait MUST remain intact!
        assert cp_sec is not None and cp_sec["interrupt_id"] == "intr-b"
        assert run_sec is not None and run_sec["state"] == "waiting"


# ---------------------------------------------------------------------------
# MAT-08 & MAT-09: mention_agent tool catalog invariant, max_hops,
#                  and atomic human_turn_epoch dual preemption + takeover
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mention_agent_handoff_max_hops_and_epoch_preemption(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Catalog invariant: 22 system tools (read_todos retired), mention_agent reserved!
    assert len(SYSTEM_TOOL_NAMES) == 22
    assert "mention_agent" not in SYSTEM_TOOL_NAMES
    assert "mention_agent" in RESERVED_MODEL_NAMES

    monkeypatch.setenv("AGENTOS_TEAM_MAX_HOPS", "2")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    arch = _create_agent(admin_c, "Architect", "Coordinate.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")
    zero_tool_agent = _create_agent(admin_c, "ZeroTool", "No tools.", capability_groups=[])

    # Create thread with Architect + Security Reviewer + ZeroTool
    t = admin_c.post(
        "/api/tasks",
        json={"text": "Init", "request_id": "req-m8-init", "agent_id": arch["id"]},
    ).json()
    tid = t["thread_id"]
    admin_c.post(f"/api/threads/{tid}/agents", json={"agent_id": sec["id"]})
    admin_c.post(f"/api/threads/{tid}/agents", json={"agent_id": zero_tool_agent["id"]})

    # Verify ZeroTool has ZERO mention_agent tool bound when it runs
    seen_tools_zero: list[str] = []

    def cap_tools(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if body.get("tools"):
            seen_tools_zero.extend(t_def["function"]["name"] for t_def in body["tools"])
        return _reply({"content": "Done zero."})

    # Complete init first
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: _reply({"content": "Init ok."}))) as http:
        assert await Worker(store, ChatModel(http), None).once()

    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@zerotool Hi", "request_id": "req-m8-zero"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(cap_tools)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    assert "mention_agent" not in seen_tools_zero

    # Now Architect calls mention_agent -> Security Reviewer (hop 1) -> Architect (hop 2) -> hop 3 rejected (hop_limit_reached)!
    step = 0
    seen_hop_error = False

    def handoff_transport(req: httpx.Request) -> httpx.Response:
        nonlocal step, seen_hop_error
        body = json.loads(req.content)
        msgs_txt = json.dumps(body["messages"])
        if "hop_limit_reached" in msgs_txt:
            seen_hop_error = True
            return _reply({"content": "Reached hop limit, stopping."})
        step += 1
        if step == 1:
            return _reply(_tool_call("mention_agent", {"handles": ["security-reviewer"], "prompt": "Audit hop 1"}))
        if step == 2:
            return _reply({"content": "Architect handed off to Security."})
        if step == 3:
            return _reply(_tool_call("mention_agent", {"handles": ["architect"], "prompt": "Follow-up hop 2"}))
        if step == 4:
            return _reply({"content": "Security handed back to Architect."})
        if step == 5:
            # At hop 2 (max_hops=2), attempting another mention_agent must return hop_limit_reached!
            return _reply(_tool_call("mention_agent", {"handles": ["security-reviewer"], "prompt": "Hop 3 blocked"}))
        return _reply({"content": "Fallback stop."})

    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@architect Start debate", "request_id": "req-m8-debate"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handoff_transport)) as http:
        w = Worker(store, ChatModel(http), None)
        assert await w.once()  # hop 0 Architect -> creates hop 1 Security
        assert await w.once()  # hop 1 Security -> creates hop 2 Architect
        assert await w.once()  # hop 2 Architect -> mention_agent returns hop_limit_reached
        assert not await w.once()
    assert seen_hop_error

    # Now test MAT-09: atomic human_turn_epoch preemption cancelling BOTH pending work_items AND unclaimed queued agent_handoff runs,
    # while an ALREADY-RUNNING autonomous run can still be reclaimed on lease expiry!
    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@architect Kick off preemptable chain", "request_id": "req-m9-kick"},
    )
    r_k = store.claim()
    assert r_k is not None
    # Finish r_k staging a sequential 2-stage handoff: Stage 0 = sec (materialized queued), Stage 1 = arch (pending)
    store.finish(
        r_k,
        "completed",
        "Handoff staged",
        staged_handoffs=[
            {
                "agent_ids": [sec["id"], arch["id"]],
                "handles": ["security-reviewer", "architect"],
                "prompt": "Chain",
                "mode": "sequential",
            }
        ],
    )
    # Claim Stage 0 (sec -> now 'running'), and ALSO manually stage another queued agent_handoff run to test queued cancellation!
    r_hop_running = store.claim()
    assert r_hop_running is not None and r_hop_running["trigger_kind"] == "agent_handoff"
    with store.connection(True) as db:
        q_handoff_id = uid()
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, initiating_user, agent_id, version, input, state,
                   request_id, mode, trigger_kind, hop_index, human_turn_epoch
               ) VALUES (%s, %s, 'workspace', 'owner', 'owner', %s, 1, 'Queued handoff', 'queued',
                         'req-m9-qh', 'normal', 'agent_handoff', 1, %s)""",
            (q_handoff_id, t["id"], arch["id"], int(r_hop_running["human_turn_epoch"])),
        )

    # Human posts a new steering message -> increments human_turn_epoch, cancels BOTH pending work_items AND unclaimed queued agent_handoff run!
    admin_c.post(
        f"/api/threads/{tid}/messages",
        json={"text": "@architect Stop debate, do this instead", "request_id": "req-m9-steer"},
    )
    with store.connection() as db:
        qh = db.execute("SELECT state, error_code FROM runs WHERE id = %s", (q_handoff_id,)).fetchone()
        assert qh is not None and qh["state"] == "cancelled" and qh["error_code"] == "preempted_by_user"
        s1_wi = db.execute(
            "SELECT status, cancel_reason FROM task_work_items WHERE task = %s AND stage_index = 1 AND trigger_kind = 'agent_handoff' ORDER BY created DESC LIMIT 1",
            (t["id"],),
        ).fetchone()
        assert s1_wi is not None and s1_wi["status"] == "cancelled" and s1_wi["cancel_reason"] == "preempted_by_user"

    # Expire the already-running older-epoch autonomous run -> MUST STILL BE RECLAIMABLE by a replacement Worker!
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (r_hop_running["id"],))
    reclaimed = store.claim()
    assert reclaimed is not None and reclaimed["id"] == r_hop_running["id"]
    # Finishing that older-epoch run with a staged handoff MUST suppress downstream handoff!
    store.finish(
        reclaimed,
        "completed",
        "Wrapped up old turn",
        staged_handoffs=[{"handles": ["architect"], "prompt": "Should be suppressed", "mode": "parallel"}],
    )
    with store.connection() as db:
        suppressed = db.execute(
            "SELECT * FROM runs WHERE task = %s AND trigger_kind = 'agent_handoff' AND state = 'queued'",
            (t["id"],),
        ).fetchall()
        assert suppressed == []


# ---------------------------------------------------------------------------
# MAT-10: Lease-fenced /shared/ StoreBackend: quotas, CAS/ABA, mixed apply_patch,
#         tool_effects takeover dedup, expired-lease fence, and legacy collision
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shared_atomic_cas_quota_mixed_patch_and_takeover(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Author.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")

    # (g) Legacy collision-free prefix resolution when private checkpoint already holds /shared/legacy.txt
    t_leg = admin_c.post(
        "/api/tasks",
        json={"text": "Legacy", "request_id": "req-m10-leg", "agent_id": arch["id"]},
    ).json()
    pref_leg = resolve_shared_mount_prefix(
        store, t_leg["id"], existing_state_paths={"/shared/legacy.txt"}
    )
    assert pref_leg.startswith("/agentos-shared-") and pref_leg != "/shared"
    r_leg = store.claim()
    assert r_leg is not None
    store.finish(r_leg, "completed", "Legacy done.")

    # Fresh multi-Agent thread mounts /shared with two parallel active Worker runs
    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Shared test",
            "request_id": "req-m10-main",
            "agent_ids": [arch["id"], sec["id"]],
        },
    ).json()
    plan_r = store.claim()
    assert plan_r is not None
    assert store.publish_stage_plan(plan_r, [[arch["id"], sec["id"]]])
    r = store.claim()
    r_peer = store.claim()
    assert r is not None and r_peer is not None
    pref = resolve_shared_mount_prefix(store, t["id"])
    assert pref == "/shared"

    backend = SharedThreadBackend(store=store, run=r, mount_prefix=pref)
    backend_peer = SharedThreadBackend(store=store, run=r_peer, mount_prefix=pref)

    # (a) > 5 MiB single file rejected with file_too_large
    big = "x" * (5 * 1024 * 1024 + 1024)
    res_big = backend.write("/huge.md", big)
    assert res_big.error and "file_too_large" in res_big.error

    # (b) Pre-seed 13.5 MiB across 3 files, then race TWO concurrent Workers writing 4.5 MiB each:
    #     under tasks FOR UPDATE serialization, exactly 1 succeeds (18 MiB) and 1 fails (shared_quota_exceeded)!
    chunk_4_5 = "a" * (4_500_000)
    for i in range(3):
        assert not backend.write(f"/seed-{i}.md", chunk_4_5).error
    barrier = threading.Barrier(2)
    race_results: dict[str, str | None] = {}

    def _race_write(label: str, bk: SharedThreadBackend, rel_path: str) -> None:
        barrier.wait(timeout=5.0)
        res = bk.write(rel_path, chunk_4_5)
        race_results[label] = res.error

    th_a = threading.Thread(target=_race_write, args=("a", backend, "/a.md"))
    th_b = threading.Thread(target=_race_write, args=("b", backend_peer, "/b.md"))
    th_a.start()
    th_b.start()
    th_a.join(timeout=10.0)
    th_b.join(timeout=10.0)
    assert not th_a.is_alive() and not th_b.is_alive()
    ok_labels = [k for k, err in race_results.items() if not err]
    fail_errs = [err for err in race_results.values() if err]
    assert len(ok_labels) == 1, race_results
    assert len(fail_errs) == 1 and "shared_quota_exceeded" in str(fail_errs[0]), race_results

    # Clean seed files and winner to test CAS / ABA / mixed patch / dedup / expired lease
    for i in range(3):
        backend.delete_file(f"/seed-{i}.md")
    winner_path = "/a.md" if ok_labels[0] == "a" else "/b.md"
    backend.delete_file(winner_path)

    # (c) Concurrent CAS conflict & delete-recreate ABA conflict
    assert not backend.write("/report.md", "v1 line\n").error
    pair_a = backend.read_text_with_revision("/report.md")
    assert pair_a is not None
    _txt, rev1 = pair_a
    # Simulate peer delete + recreate (tombstone rev2 -> live rev3)
    backend.delete_file("/report.md")
    assert not backend.write("/report.md", "v1 line\n").error
    # Stale edit with expected_revision=rev1 MUST fail with shared_file_conflict even though content matches!
    aba_res = backend.edit("/report.md", "v1 line", "v2 line", expected_revision=rev1)
    assert aba_res.error and "shared_file_conflict" in aba_res.error

    # (d) Atomic all-or-nothing mixed batch rollback on conflict
    with pytest.raises(Problem) as exc_batch:
        backend.apply_shared_batch(
            [
                {"op": "add", "rel_path": "/ok.md", "content": "should rollback\n"},
                {
                    "op": "update",
                    "rel_path": "/report.md",
                    "hunks": [{"old_text": "v1 line", "new_text": "conflict"}],
                },
            ],
            expected_revisions={"/report.md": rev1},
        )
    assert exc_batch.value.code == "shared_file_conflict"
    assert backend.read_text_with_revision("/ok.md") is None

    # (e) Post-commit crash takeover deduplication via tool_effects
    eff_key = "shared:patch:turn1:call1"
    cur_rev = backend.read_text_with_revision("/report.md")
    assert cur_rev is not None
    r_first = backend.apply_shared_batch(
        [
            {
                "op": "update",
                "rel_path": "/report.md",
                "hunks": [{"old_text": "v1 line", "new_text": "patched once"}],
            }
        ],
        expected_revisions={"/report.md": cur_rev[1]},
        effect_key=eff_key,
        model_turn="turn1",
        call_id="call1",
    )
    # Replaying the exact same effect_key with the now-stale rev MUST return the cached receipt cleanly!
    r_replay = backend.apply_shared_batch(
        [
            {
                "op": "update",
                "rel_path": "/report.md",
                "hunks": [{"old_text": "v1 line", "new_text": "patched once"}],
            }
        ],
        expected_revisions={"/report.md": cur_rev[1]},
        effect_key=eff_key,
        model_turn="turn1",
        call_id="call1",
    )
    assert r_replay == r_first

    # (f) Expired-lease write rejected with BusinessToolError("superseded")
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (r["id"],))
    with pytest.raises(BusinessToolError) as exc_sup:
        backend.write("/expired.md", "nope")
    assert str(exc_sup.value) == "superseded"
    assert backend.read_text_with_revision("/expired.md") is None


# ---------------------------------------------------------------------------
# MAT-11: Per-Agent rerun, ambiguous_failed_agent 409, dependency_failed restore,
#         and agent_id-namespaced pending_tool_writes isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_per_agent_rerun_uncertain_and_watchdog(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")
    perf = _create_agent(admin_c, "Perf Reviewer", "Optimize.")

    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Multi fail test",
            "request_id": "req-m11-0",
            "agent_ids": [arch["id"], sec["id"], perf["id"]],
        },
    ).json()
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[arch["id"], sec["id"]], [perf["id"]]])

    r_a = store.claim()
    r_b = store.claim()
    assert r_a is not None and r_b is not None
    # Ensure r_a is arch and r_b is sec
    if r_a["agent_id"] != arch["id"]:
        r_a, r_b = r_b, r_a

    # Fail both Stage-0 peers (Stage 1 becomes cancelled / dependency_failed)
    # Mark an uncertain write ONLY on Architect (namespaced by arch["id"])!
    ck, ik = write_keys(r_a, "create_ticket", "c1", "m1", {"title": "t"})
    assert ck.startswith(f"{arch['id']}:")
    reserve_write(store, r_a, ck, "create_ticket", ik, "h1")
    mark_uncertain(store, r_a, ck)

    store.finish(
        r_a,
        "failed",
        "tool_outcome_unknown",
        failed_checkpoint_ref={"lease": r_a["lease"], "checkpoint_id": "cp-fa"},
    )
    store.finish(
        r_b,
        "failed",
        "model_http_503",
        failed_checkpoint_ref={"lease": r_b["lease"], "checkpoint_id": "cp-fb"},
    )

    # Omitting agent_id when 2 peers failed -> 409 ambiguous_failed_agent
    amb = admin_c.post(f"/api/tasks/{t['id']}/rerun", json={"request_id": "req-m11-amb"})
    assert amb.status_code == 409 and amb.json()["error"] == "ambiguous_failed_agent"

    # Rerun Architect -> blocked by its own uncertain write (409 rerun_write_outcome_unknown)
    blk = admin_c.post(
        f"/api/tasks/{t['id']}/rerun",
        json={"request_id": "req-m11-blk", "agent_id": arch["id"]},
    )
    assert blk.status_code == 409 and blk.json()["error"] == "rerun_write_outcome_unknown"

    # Rerun Security Reviewer -> SUCCEEDS cleanly (Architect's uncertain write does NOT taint peer!)
    ok_sec = admin_c.post(
        f"/api/tasks/{t['id']}/rerun",
        json={"request_id": "req-m11-sec", "agent_id": sec["id"]},
    )
    assert ok_sec.status_code == 200
    r_sec_rerun = store.claim()
    assert r_sec_rerun is not None and r_sec_rerun["agent_id"] == sec["id"]
    store.finish(r_sec_rerun, "completed", "Sec recovered.")

    # Verify thread detail lists failed_agents with only Architect remaining
    det = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert len(det["failed_agents"]) == 1
    assert det["failed_agents"][0]["agent_id"] == arch["id"]
    assert det["failed_agents"][0]["rerun_blocked_reason"] == "rerun_write_outcome_unknown"

    # Part 2: Watchdog checkpoint pending_decision & enforce -> observe mode switch on multi-Agent rerun
    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")
    _tok, owner_user = store.login("owner", "testing-secret", None)
    wd_cap = store.save_agent(
        owner_user,
        {
            "name": "Watchdog Cap5",
            "instructions": "WD_CAP5_TAG loop test.",
            "model": "",
            "tools": [],
            "harness_limits": {"max_model_calls": 5},
        },
    )
    wd_peer = store.save_agent(
        owner_user,
        {
            "name": "Watchdog Peer",
            "instructions": "WD_PEER_TAG peer agent.",
            "model": "",
            "tools": [],
        },
    )
    t_wd = admin_c.post(
        "/api/tasks",
        json={
            "text": "Watchdog multi-Agent mode switch check",
            "request_id": "req-m11-wd-1",
            "agent_ids": [wd_cap["id"], wd_peer["id"]],
        },
    ).json()
    p_wd = store.claim()
    assert p_wd is not None
    assert store.publish_stage_plan(p_wd, [[wd_cap["id"], wd_peer["id"]]])

    wd_calls: dict[str, int] = {"cap": 0, "peer": 0}
    cap_tails: list[str] = []

    def _wd_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body["messages"]
        sys_txt = str(msgs[0].get("content") or "")
        if "WD_PEER_TAG" in sys_txt:
            wd_calls["peer"] += 1
            return _reply({"content": "Peer completed cleanly."})
        wd_calls["cap"] += 1
        cap_tails.append(str(msgs[-1].get("content") or ""))
        if wd_calls["cap"] <= 5:
            return _reply(
                _tool_call("grep", {"path": "repo/unmounted", "pattern": "missing"}, f"wd-c-{wd_calls['cap']}")
            )
        return _reply({"content": "Cap5 finished after observe-mode downgrade."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_wd_handler)) as http:
        w = Worker(store, ChatModel(http), None)
        assert await w.once() is True
        assert await w.once() is True

    assert wd_calls["peer"] == 1
    assert wd_calls["cap"] == 5
    with store.connection() as db:
        r_wd_fail = db.execute(
            """SELECT id, failed_checkpoint_ref FROM runs
               WHERE task = %s AND agent_id = %s ORDER BY seq DESC LIMIT 1""",
            (t_wd["id"], wd_cap["id"]),
        ).fetchone()
    assert r_wd_fail is not None and isinstance(r_wd_fail["failed_checkpoint_ref"], dict)
    async with store.db.async_checkpointer_pool() as pool:
        saver = AsyncPostgresSaver(pool)
        cp_tid = f"{t_wd['thread_id']}:{wd_cap['id']}:{r_wd_fail['failed_checkpoint_ref']['lease']}"
        tup = await saver.aget_tuple({"configurable": {"thread_id": cp_tid}})
        assert tup is not None
        saved_pending = tup.checkpoint["channel_values"].get("watchdog_pending")
        assert isinstance(saved_pending, dict) and saved_pending.get("kind") == "wrap_up"

    # Downgrade Worker mode from enforce -> observe and rerun ONLY Watchdog Cap5:
    # checkpointed `wrap_up` is cleared under `observe` (zero wrap-up directive injected),
    # completed T1..T5 tools are NOT replayed, and Watchdog Peer is NOT re-run!
    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "observe")
    rr_wd = admin_c.post(
        f"/api/tasks/{t_wd['id']}/rerun",
        json={"request_id": "req-m11-wd-rerun", "agent_id": wd_cap["id"]},
    )
    assert rr_wd.status_code == 200, rr_wd.text
    async with httpx.AsyncClient(transport=httpx.MockTransport(_wd_handler)) as http:
        w2 = Worker(store, ChatModel(http), None)
        assert await w2.once() is True

    det_wd = admin_c.get(f"/api/threads/{t_wd['thread_id']}").json()
    assert det_wd["status"] == "completed"
    assert wd_calls["peer"] == 1
    assert wd_calls["cap"] == 6
    assert "[Watchdog wrap-up" not in cap_tails[-1]


# ---------------------------------------------------------------------------
# MAT-12 Backend: Router vs Agent attribution in thread_traces & Trace Explorer
# ---------------------------------------------------------------------------


def test_trace_explorer_router_vs_agent_attribution(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")

    # Thread 1: ONLY a stage_plan run (neither Architect nor Security Reviewer has executed yet)
    t_plan_only = admin_c.post(
        "/api/tasks",
        json={
            "text": "Plan only topic",
            "request_id": "req-m12-planonly",
            "agent_ids": [arch["id"], sec["id"]],
        },
    ).json()

    # Searching q="Architect" in Trace Explorer MUST return ZERO matches for t_plan_only!
    srch = admin_c.get("/api/observability/traces", params={"q": "Architect"}).json()
    assert all(item["task_id"] != t_plan_only["id"] for item in srch["items"])

    # Compare runs for t_plan_only reports executor_kind="router", agent="Router", agent_id=None!
    cmp_runs = admin_c.post(
        "/api/observability/traces/runs", json={"tasks": [t_plan_only["id"]]}
    ).json()
    assert len(cmp_runs["items"]) == 1
    assert cmp_runs["items"][0]["executor_kind"] == "router"
    assert cmp_runs["items"][0]["agent"] == "Router"
    assert cmp_runs["items"][0]["agent_id"] is None

    # thread_traces reports the exact same Router attribution
    tr = admin_c.get(f"/api/threads/{t_plan_only['thread_id']}/traces").json()
    assert tr["runs"][0]["executor_kind"] == "router"
    assert tr["runs"][0]["agent_id"] is None
    assert tr["runs"][0]["agent_name"] == "Router"


# ---------------------------------------------------------------------------
# Fix 1 Regression Tests: MAT-C01 through MAT-C16
# ---------------------------------------------------------------------------


def test_mat_c01_media_reselection_reloads_full_peer_config(pg_dsn: str) -> None:
    """MAT-C01: Media re-selection in thread_turn bind_route reloads Peer's full pinned config."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    mm_lead = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Lead MM",
            "base_url": "https://lead.example/v1",
            "model": "lead-vision",
            "input_media": ["image"],
        },
    ).json()
    mm_peer = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Peer MM",
            "base_url": "https://peer.example/v1",
            "model": "peer-vision",
            "input_media": ["image"],
        },
    ).json()

    lead = _create_agent(
        admin_c,
        "Lead Writer",
        "LEAD-ONLY-INSTRUCTIONS",
        model_connection=mm_lead["id"],
        capability_groups=["files_read", "files_write"],
    )
    peer = _create_agent(
        admin_c,
        "Peer Reader",
        "PEER-READONLY-INSTRUCTIONS",
        model_connection=mm_peer["id"],
        capability_groups=["files_read"],
    )

    # Publish v2 of Peer so pinned v1 vs v2 version can also be verified
    t = admin_c.post(
        "/api/tasks",
        json={"text": "Init thread", "request_id": "c01-init", "agent_id": lead["id"]},
    ).json()
    r0 = store.claim()
    assert r0 is not None
    store.finish(r0, "completed", "Ready.")
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/agents", json={"agent_id": peer["id"]}
    ).status_code == 200
    # Upgrade Peer to v2 after pinning v1 in thread
    admin_c.put(
        f"/api/agents/{peer['id']}",
        json={
            "name": "Peer Reader",
            "instructions": "PEER-V2-SHOULD-NOT-LEAK",
            "model_connection": mm_peer["id"],
            "capability_groups": ["files_read", "files_write"],
            "tools": [],
        },
    )

    # Upload a synthetic 8x8 PNG
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(buf, format="PNG")
    up = admin_c.post(
        "/api/uploads",
        params={"name": "diagram.png", "thread_id": t["thread_id"]},
        content=buf.getvalue(),
        headers={"Content-Type": "image/png"},
    )
    assert up.status_code == 200, up.text
    att_id = up.json()["id"]

    # Send unmentioned prompt with PNG -> both Lead and Peer are initially eligible
    msg = admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "Inspect this image", "request_id": "c01-img", "attachment_ids": [att_id]},
    )
    assert msg.status_code == 200, msg.text
    run = store.claim()
    assert run is not None and len(run["candidates"]) == 2

    # Before bind_route, disable image input on Lead's model connection so only Peer is eligible
    upd = admin_c.put(
        f"/api/model-connections/{mm_lead['id']}",
        json={
            "name": "Lead MM",
            "base_url": "https://lead.example/v1",
            "model": "lead-vision",
            "input_media": [],
        },
    )
    assert upd.status_code == 200, upd.text

    lead_cand = next(c for c in run["candidates"] if c["id"] == lead["id"])
    assert store.bind_route(run, lead_cand) is True

    # Full pinned v1 Peer config MUST be bound (never Lead's name/instructions/write_file!)
    assert run["agent_id"] == peer["id"]
    assert run["version"] == 1
    assert run["agent_name"] == "Peer Reader"
    assert run["instructions"] == "PEER-READONLY-INSTRUCTIONS"
    assert "write_file" not in run["system_tools"]
    assert "read_file" in run["system_tools"]
    assert run["model"] == "peer-vision"

    det = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assigned_ev = [
        ev
        for r in det["execution_log"]
        if r["run"] == run["id"]
        for ev in r["events"]
        if ev["kind"] == "assigned"
    ]
    assert len(assigned_ev) == 1
    assert assigned_ev[0]["data"]["agent_id"] == peer["id"]
    assert assigned_ev[0]["data"]["agent"] == "Peer Reader"
    assert assigned_ev[0]["data"]["version"] == 1
    assert "write_file" not in assigned_ev[0]["data"]["system_tools"]


@pytest.mark.asyncio
async def test_mat_c02_peer_tool_results_isolated_from_new_agent(pg_dsn: str) -> None:
    """MAT-C02: Agent B never receives Agent A's tool calls/results in first run or follow-up."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    ag_a = admin_c.post(
        "/api/agents",
        json={
            "name": "Alpha",
            "instructions": "Run controlled tool.",
            "tools": [],
        },
    ).json()
    ag_b = admin_c.post(
        "/api/agents",
        json={"name": "Beta", "instructions": "Peer reviewer.", "tools": []},
    ).json()

    # Register synthetic business tool receipt on Alpha's Stage-0 run
    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Audit concurrently",
            "request_id": "c02-stage0",
            "agent_ids": [ag_a["id"], ag_b["id"]],
        },
    ).json()
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[ag_a["id"], ag_b["id"]]])

    r1 = store.claim()
    r2 = store.claim()
    assert r1 is not None and r2 is not None
    r_a, r_b = (r1, r2) if r1["agent_id"] == ag_a["id"] else (r2, r1)

    # Complete Alpha FIRST and record a business tool call containing marker A-TOOL-SECRET-99
    assert store.tool_call(
        r_a,
        "lookup_secret",
        {"key": "x"},
        {"secret": "A-TOOL-SECRET-99"},
        "completed",
        model_turn="mt-a1",
        call_id="tc-a1",
        framework=False,
    )
    store.finish(r_a, "completed", "Alpha public reply without secret.")

    # Release Beta's lease so Beta reclaims fresh after Alpha already committed its tool receipt
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET state = 'queued', lease = NULL, lease_until = NULL WHERE id = %s",
            (r_b["id"],),
        )
        db.execute(
            "UPDATE task_work_items SET status = 'queued' WHERE id = %s",
            (r_b["work_item_id"],),
        )

    captured_b_requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_b_requests.append(json.dumps(body["messages"], ensure_ascii=False))
        return _reply({"content": "Beta done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = Worker(store, ChatModel(client), None)
        assert await worker.once() is True

    assert len(captured_b_requests) == 1
    assert "A-TOOL-SECRET-99" not in captured_b_requests[0]
    assert "Alpha public reply" not in captured_b_requests[0]

    # Follow-up turn for Beta: sees Alpha's PUBLIC reply, STILL zero A-TOOL-SECRET-99!
    admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "@beta Follow up", "request_id": "c02-turn2"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = Worker(store, ChatModel(client), None)
        assert await worker.once() is True

    assert len(captured_b_requests) == 2
    assert "A-TOOL-SECRET-99" not in captured_b_requests[1]
    assert "Alpha public reply without secret." in captured_b_requests[1]


@pytest.mark.asyncio
async def test_mat_c03_shared_delete_and_adelete_lease_cas_dedup(pg_dsn: str) -> None:
    """MAT-C03: SharedThreadBackend.delete and adelete enforce lease, CAS revision, tombstone, and dedup."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    admin_c.post(
        "/api/tasks",
        json={"text": "Shared delete test", "request_id": "c03-init", "agent_id": arch["id"]},
    )
    r = store.claim()
    assert r is not None
    backend = SharedThreadBackend(store=store, run=r, mount_prefix="/shared")
    assert not backend.write("/report.md", "version 1").error
    rev1 = backend.read_text_with_revision("/report.md")
    assert rev1 is not None and rev1[1] == 1

    # Bump file to revision 2 via another backend instance (simulating peer edit)
    peer_backend = SharedThreadBackend(store=store, run=r, mount_prefix="/shared")
    assert not peer_backend.write("/report.md", "version 2").error

    # Stale delete on `backend` (still holding last_seen_revisions['/report.md'] == 1) MUST conflict!
    stale_del = await backend.adelete("/report.md")
    assert stale_del.error and "shared_file_conflict" in stale_del.error
    assert backend.read_text_with_revision("/report.md") == ("version 2", 2)

    # Expire lease -> adelete MUST raise BusinessToolError("superseded") and NOT delete!
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (r["id"],))
    with pytest.raises(BusinessToolError, match="superseded"):
        await backend.adelete("/report.md")
    assert backend.read_text_with_revision("/report.md") == ("version 2", 2)

    # Restore valid lease -> legitimate adelete with effect_key succeeds & replays idempotently
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = %s WHERE id = %s", (time.time() + 120.0, r["id"]))
    from agentos.shared_store import shared_tool_call_context

    with shared_tool_call_context(
        model_turn="m-del-1",
        call_id="c-del-1",
        effect_key="shared:delete:m-del-1:c-del-1",
    ):
        ok_del = await backend.adelete("/report.md")
    assert not ok_del.error and ok_del.path == "/report.md"
    assert backend.read_text_with_revision("/report.md") is None

    # Replay same effect_key after takeover -> returns cached success without 404
    with shared_tool_call_context(
        model_turn="m-del-1",
        call_id="c-del-1",
        effect_key="shared:delete:m-del-1:c-del-1",
    ):
        replay_del = await backend.adelete("/report.md")
    assert not replay_del.error and replay_del.path == "/report.md"


@pytest.mark.asyncio
async def test_mat_c04_shared_write_and_mixed_patch_atomic_checkpoint_takeover(pg_dsn: str) -> None:
    """MAT-C04: Shared write and mixed apply_patch persist active_checkpoint_ref so takeover applies once."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")

    # Part 1: write_file("/shared/report.md") followed by lease expiry during 2nd model request
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "Write shared report", "request_id": "c04-w1", "agent_id": arch["id"]},
    ).json()
    step = {"n": 0}
    saw_active_cp: list[Any] = []

    def handler_write(request: httpx.Request) -> httpx.Response:
        step["n"] += 1
        if step["n"] == 1:
            return _reply(
                _tool_call(
                    "write_file",
                    {"file_path": "/shared/report.md", "content": "shared-v1"},
                    call_id="call-w1-a",
                )
            )
        if step["n"] == 2:
            # Verify active_checkpoint_ref was persisted atomically with the shared write!
            with store.connection(True) as db:
                row = db.execute(
                    "SELECT id, active_checkpoint_ref FROM runs WHERE task = %s",
                    (t1["id"],),
                ).fetchone()
                assert row is not None
                saw_active_cp.append(row["active_checkpoint_ref"])
                # Expire Worker 1's lease right during the 2nd model call
                db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (row["id"],))
            return _reply({"content": "Stale worker reply"})
        # Replacement Worker 2 resumes from saved active_checkpoint_ref and finishes!
        return _reply({"content": "Replacement worker finished."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_write)) as client:
        model = ChatModel(client)
        worker1 = Worker(store, model, None)
        worker2 = Worker(store, model, None)
        await worker1.once()
        await worker2.once()

    assert saw_active_cp and isinstance(saw_active_cp[0], dict)
    det1 = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert det1["status"] == "completed"
    assert det1["messages"][-1]["text"] == "Replacement worker finished."
    with store.connection() as db:
        effs = db.execute(
            "SELECT effect_key FROM tool_effects WHERE tool = 'write_file'"
        ).fetchall()
        assert len(effs) == 1
        st_row = db.execute("SELECT value FROM store WHERE key = '/report.md'").fetchone()
        assert st_row is not None and st_row["value"]["revision"] == 1

    # Part 2: mixed private + /shared/ apply_patch with lease expiry during 2nd model request
    t2 = admin_c.post(
        "/api/tasks",
        json={"text": "Mixed patch takeover", "request_id": "c04-p1", "agent_id": arch["id"]},
    ).json()
    pstep = {"n": 0}

    def handler_patch(request: httpx.Request) -> httpx.Response:
        pstep["n"] += 1
        if pstep["n"] == 1:
            return _reply(
                _tool_call(
                    "apply_patch",
                    {
                        "operations": [
                            {"op": "add", "path": "/priv.txt", "content": "priv-v1"},
                            {"op": "add", "path": "/shared/mixed.md", "content": "mixed-v1"},
                        ]
                    },
                    call_id="call-mp-1",
                )
            )
        if pstep["n"] == 2:
            with store.connection(True) as db:
                row = db.execute(
                    "SELECT id, active_checkpoint_ref FROM runs WHERE task = %s",
                    (t2["id"],),
                ).fetchone()
                assert row is not None and isinstance(row["active_checkpoint_ref"], dict)
                db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (row["id"],))
            return _reply({"content": "Stale patch worker"})
        return _reply({"content": "Mixed patch recovered once."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_patch)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True
        assert await Worker(store, model, None).once() is True

    det2 = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
    assert det2["status"] == "completed"
    with store.connection() as db:
        peffs = db.execute(
            "SELECT effect_key FROM tool_effects WHERE tool = 'apply_patch'"
        ).fetchall()
        assert len(peffs) == 1
        ms = db.execute("SELECT value FROM store WHERE key = '/mixed.md'").fetchone()
        assert ms is not None and ms["value"]["revision"] == 1


@pytest.mark.asyncio
async def test_mat_c06_personal_oauth_authorize_while_peer_running(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAT-C06: Initiating member can start personal OAuth for paused Agent A while Agent B is running."""
    from agentos import mcp_oauth

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    ag_a = _create_agent(admin_c, "Security", "Audit.")
    ag_b = _create_agent(admin_c, "Perf", "Benchmark.")

    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Run parallel",
            "request_id": "c06-init",
            "agent_ids": [ag_a["id"], ag_b["id"]],
        },
    ).json()
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[ag_a["id"], ag_b["id"]]])

    r1 = store.claim()
    r2 = store.claim()
    assert r1 is not None and r2 is not None
    r_a, _r_b = (r1, r2) if r1["agent_id"] == ag_a["id"] else (r2, r1)

    # Register an OAuth MCP server row directly
    srv_id = uid()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (
                   id, ws, name, url, auth, client_id, callback
               ) VALUES (%s, 'workspace', 'OAuthSrv', 'https://mcp.example/mcp', 'oauth',
                         'cid-1', 'http://127.0.0.1/api/mcp/callback')""",
            (srv_id,),
        )

    # Agent A pauses on personal OAuth while Agent B stays RUNNING!
    store.finish(
        r_a,
        "waiting",
        "Connect OAuthSrv",
        checkpoint_ref={"lease": r_a["lease"], "checkpoint_id": "cp-oa"},
        interrupt_id="int-oa",
        pending_questions=[
            {
                "question_id": "q-oauth-a",
                "interrupt_id": "int-oa",
                "text": "Connect OAuthSrv",
                "options": [],
                "mcp_server": srv_id,
            }
        ],
    )

    # Confirm tasks.status == 'running' and top-level question_id is None!
    det = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det["status"] == "running"
    assert det["question_id"] is None
    assert any(q["question_id"] == "q-oauth-a" for q in det["pending_questions"])

    # Mock OAuth discovery network calls
    async def fake_metadata(_client: httpx.AsyncClient, urls: list[str]) -> dict[str, Any]:
        if any("protected-resource" in u for u in urls):
            return {
                "resource": "https://mcp.example/mcp",
                "authorization_servers": ["https://auth.example"],
            }
        return {
            "issuer": "https://auth.example",
            "authorization_endpoint": "https://auth.example/authorize",
            "token_endpoint": "https://auth.example/token",
        }

    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(mcp_oauth, "metadata", fake_metadata)
    monkeypatch.setattr(mcp_oauth, "endpoint", lambda u: u)

    with store.connection() as db:
        srv_row = dict(db.execute("SELECT * FROM mcp_servers WHERE id = %s", (srv_id,)).fetchone() or {})
    user = {"id": "owner", "ws": "workspace", "role": "admin"}

    # Starting OAuth while Agent B is still running MUST succeed (no 409 stale_question)!
    auth_url = await mcp_oauth.start(store, srv_row, user, t["thread_id"], "q-oauth-a")
    assert auth_url.startswith("https://auth.example/authorize?")

    # Stale/wrong question still returns 409 stale_question
    with pytest.raises(Problem) as exc_stale:
        await mcp_oauth.start(store, srv_row, user, t["thread_id"], "q-bogus")
    assert exc_stale.value.status == 409 and exc_stale.value.code == "stale_question"


def test_mat_c07_paused_handoff_answer_survives_human_interjection_both_orders(pg_dsn: str) -> None:
    """MAT-C07: Answering a paused handoff survives human interjection both before and after answer."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    ag_a = _create_agent(admin_c, "Alpha", "Lead.")
    ag_b = _create_agent(admin_c, "Beta", "Peer.")

    for order_idx, mode_name in enumerate(("interject_before_answer", "interject_after_answer")):
        t = admin_c.post(
            "/api/tasks",
            json={"text": f"Start {mode_name}", "request_id": f"c07-init-{order_idx}", "agent_id": ag_a["id"]},
        ).json()
        assert admin_c.post(
            f"/api/threads/{t['thread_id']}/agents", json={"agent_id": ag_b["id"]}
        ).status_code == 200
        r_a = store.claim()
        assert r_a is not None
        store.finish(
            r_a,
            "completed",
            "Handing to Beta.",
            staged_handoffs=[
                {
                    "agent_ids": [ag_b["id"]],
                    "handles": ["beta"],
                    "prompt": "Check details",
                    "mode": "sequential",
                }
            ],
        )
        # Beta claims autonomous handoff and pauses on ask_user
        r_b = store.claim()
        assert r_b is not None and r_b["agent_id"] == ag_b["id"]
        assert r_b["trigger_kind"] == "agent_handoff"
        store.finish(
            r_b,
            "waiting",
            "Need clarification?",
            checkpoint_ref={"lease": r_b["lease"], "checkpoint_id": f"cp-b-{order_idx}"},
            interrupt_id=f"int-b-{order_idx}",
            pending_questions=[
                {
                    "question_id": f"q-b-{order_idx}",
                    "interrupt_id": f"int-b-{order_idx}",
                    "text": "Need clarification?",
                    "options": ["Proceed"],
                }
            ],
        )

        if mode_name == "interject_before_answer":
            # Human interjects to Alpha first (bumping human_turn_epoch), then answers Beta
            assert admin_c.post(
                f"/api/threads/{t['thread_id']}/messages",
                json={"text": "@alpha New human turn", "request_id": f"c07-int-{order_idx}"},
            ).status_code == 200
            r_a2 = store.claim()
            assert r_a2 is not None and r_a2["agent_id"] == ag_a["id"]
            store.finish(r_a2, "completed", "Alpha handled interjection.")

            assert admin_c.post(
                f"/api/threads/{t['thread_id']}/messages",
                json={
                    "text": "Proceed",
                    "request_id": f"c07-ans-{order_idx}",
                    "question_id": f"q-b-{order_idx}",
                },
            ).status_code == 200
            r_b_ans = store.claim()
        else:
            # User answers Beta first (queued), THEN human interjects before Worker claims!
            assert admin_c.post(
                f"/api/threads/{t['thread_id']}/messages",
                json={
                    "text": "Proceed",
                    "request_id": f"c07-ans-{order_idx}",
                    "question_id": f"q-b-{order_idx}",
                },
            ).status_code == 200
            assert admin_c.post(
                f"/api/threads/{t['thread_id']}/messages",
                json={"text": "@alpha New human turn", "request_id": f"c07-int-{order_idx}"},
            ).status_code == 200
            claimed_runs = []
            for _ in range(2):
                c = store.claim()
                assert c is not None
                claimed_runs.append(c)
            r_b_ans = next(c for c in claimed_runs if c["agent_id"] == ag_b["id"])
            r_a2 = next(c for c in claimed_runs if c["agent_id"] == ag_a["id"])
            store.finish(r_a2, "completed", "Alpha handled interjection.")

        assert r_b_ans is not None and r_b_ans["agent_id"] == ag_b["id"]
        # Finishing old-epoch Beta answer wraps up once and MUST NOT spawn new old-epoch hops!
        store.finish(
            r_b_ans,
            "completed",
            "Beta wrapped up.",
            staged_handoffs=[
                {
                    "agent_ids": [ag_a["id"]],
                    "handles": ["alpha"],
                    "prompt": "Stale hop should be preempted",
                    "mode": "sequential",
                }
            ],
        )
        assert store.claim() is None
        det = admin_c.get(f"/api/threads/{t['thread_id']}").json()
        assert det["status"] == "completed"


@pytest.mark.asyncio
async def test_mat_c08_interrupt_answer_does_not_skip_peer_public_reply(pg_dsn: str) -> None:
    """MAT-C08: Answering an interrupt preserves public watermark so next turn sees peer reply once."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit security.")
    perf = _create_agent(admin_c, "Perf Reviewer", "Audit perf.")

    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Audit endpoint",
            "request_id": "c08-stage0",
            "agent_ids": [sec["id"], perf["id"]],
        },
    ).json()
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[sec["id"], perf["id"]]])

    r1 = store.claim()
    r2 = store.claim()
    assert r1 is not None and r2 is not None
    r_sec, r_perf = (r1, r2) if r1["agent_id"] == sec["id"] else (r2, r1)

    # Perf pauses on ask_user; Security publishes FAST-PEER-901
    perf_seen_prompts: list[str] = []
    perf_phase = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        blob = json.dumps(body["messages"], ensure_ascii=False)
        perf_seen_prompts.append(blob)
        perf_phase["n"] += 1
        if perf_phase["n"] == 1:
            return _reply(_tool_call("ask_user", {"text": "Confirm scope?", "options": ["Proceed"]}))
        if perf_phase["n"] == 2:
            return _reply(_tool_call("search_history", {"query": "FAST-PEER-901"}))
        if perf_phase["n"] == 3:
            return _reply({"content": "Perf stage0 done."})
        if perf_phase["n"] == 4:
            return _reply(_tool_call("search_history", {"query": "FAST-PEER-901"}))
        if perf_phase["n"] == 5:
            return _reply({"content": "Perf turn2 done."})
        return _reply({"content": "Perf turn3 done."})

    # Re-queue r_perf so Worker executes it via real execute_graph
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET state = 'queued', lease = NULL, lease_until = NULL WHERE id = %s",
            (r_perf["id"],),
        )
        db.execute("UPDATE task_work_items SET status = 'queued' WHERE id = %s", (r_perf["work_item_id"],))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = ChatModel(client)
        # Turn 1a: Perf pauses on ask_user
        assert await Worker(store, model, None).once() is True
        # Fast peer Security finishes publishing FAST-PEER-901
        store.finish(r_sec, "completed", "Security marker FAST-PEER-901")

        # User answers Perf's ask_user -> Stage-0 resumed run must STILL hide FAST-PEER-901!
        det_w = admin_c.get(f"/api/threads/{t['thread_id']}").json()
        qid = det_w["pending_questions"][0]["question_id"]
        assert admin_c.post(
            f"/api/threads/{t['thread_id']}/messages",
            json={"text": "Proceed", "request_id": "c08-ans", "question_id": qid},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True
        assert "Security marker FAST-PEER-901" not in perf_seen_prompts[1]  # resumed prompt hides peer
        assert '\\"matches\\": []' in perf_seen_prompts[2]  # Stage-0 search_history -> 0 hits

        # Turn 2: explicit prompt to Perf -> MUST see peer reply ONCE in prompt AND 1 hit in search_history!
        assert admin_c.post(
            f"/api/threads/{t['thread_id']}/messages",
            json={"text": "@perf-reviewer Check post-stage updates", "request_id": "c08-turn2"},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True
        assert (
            perf_seen_prompts[3].count(
                "[Agent Security Reviewer (@security-reviewer)]: Security marker FAST-PEER-901"
            )
            == 1
        )
        assert '\\"matches\\": [' in perf_seen_prompts[4]
        assert perf_seen_prompts[4].count("Security marker FAST-PEER-901") == 2

        # Turn 3: subsequent turn must NOT duplicate FAST-PEER-901 as a fresh peer update!
        assert admin_c.post(
            f"/api/threads/{t['thread_id']}/messages",
            json={"text": "@perf-reviewer Wrap up", "request_id": "c08-turn3"},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True
        assert (
            perf_seen_prompts[5].count(
                "[Agent Security Reviewer (@security-reviewer)]: Security marker FAST-PEER-901"
            )
            == 1
        )
        assert perf_seen_prompts[5].count("Security marker FAST-PEER-901") == 2


@pytest.mark.asyncio
async def test_mat_c09_mention_agent_persists_across_ask_user_takeover_and_preemption(
    pg_dsn: str,
) -> None:
    """MAT-C09: Committed mention_agent survives ask_user pause/resume, takeover, and respects preemption."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    rev = _create_agent(admin_c, "Reviewer", "Review.")

    # (a) mention_agent followed by ask_user -> user answers -> handoff dispatches ONCE on finish
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "Plan and confirm", "request_id": "c09-a", "agent_id": arch["id"]},
    ).json()
    assert admin_c.post(
        f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": rev["id"]}
    ).status_code == 200
    step_a = {"n": 0}

    def handler_a(request: httpx.Request) -> httpx.Response:
        step_a["n"] += 1
        if step_a["n"] == 1:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {"handles": ["reviewer"], "prompt": "Review final draft"},
                    call_id="ma-1",
                )
            )
        if step_a["n"] == 2:
            return _reply(
                _tool_call("ask_user", {"text": "Confirm handoff?", "options": ["Yes"]})
            )
        if step_a["n"] == 3:
            return _reply({"content": "Architect finished after confirmation."})
        return _reply({"content": "Reviewer completed handoff."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_a)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True  # pauses on ask_user
        det_w = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
        assert det_w["status"] == "waiting"
        qid = det_w["pending_questions"][0]["question_id"]
        assert admin_c.post(
            f"/api/threads/{t1['thread_id']}/messages",
            json={"text": "Yes", "request_id": "c09-a-ans", "question_id": qid},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True  # Architect finishes & dispatches Reviewer
        assert await Worker(store, model, None).once() is True  # Reviewer runs handoff!
        assert await Worker(store, model, None).once() is False  # Dispatched strictly once!

    det1 = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert det1["status"] == "completed"
    rev_msgs = [m for m in det1["messages"] if m.get("speaker_agent") == rev["id"]]
    assert len(rev_msgs) == 1 and "Reviewer completed handoff." in rev_msgs[0]["text"]

    # (b) Preemption during ask_user pause -> persisted handoff is cancelled (preempted_by_user)
    t2 = admin_c.post(
        "/api/tasks",
        json={"text": "Plan and get preempted", "request_id": "c09-b", "agent_id": arch["id"]},
    ).json()
    assert admin_c.post(
        f"/api/threads/{t2['thread_id']}/agents", json={"agent_id": rev["id"]}
    ).status_code == 200
    step_b = {"n": 0}

    def handler_b(request: httpx.Request) -> httpx.Response:
        step_b["n"] += 1
        if step_b["n"] == 1:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {"handles": ["reviewer"], "prompt": "Should be preempted"},
                    call_id="ma-2",
                )
            )
        if step_b["n"] == 2:
            return _reply(
                _tool_call("ask_user", {"text": "Confirm?", "options": ["Yes"]})
            )
        return _reply({"content": "Done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_b)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True
        det_w2 = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
        qid2 = det_w2["pending_questions"][0]["question_id"]
        # Human interjects (bumping epoch), then answers Architect
        assert admin_c.post(
            f"/api/threads/{t2['thread_id']}/messages",
            json={"text": "@reviewer Human override", "request_id": "c09-b-int"},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True  # Reviewer handles human override
        assert admin_c.post(
            f"/api/threads/{t2['thread_id']}/messages",
            json={"text": "Yes", "request_id": "c09-b-ans", "question_id": qid2},
        ).status_code == 200
        assert await Worker(store, model, None).once() is True  # Architect finishes
        assert await Worker(store, model, None).once() is False  # Zero autonomous handoff dispatched!

    with store.connection() as db:
        preempted_wis = db.execute(
            """SELECT status, cancel_reason FROM task_work_items
               WHERE task = %s AND trigger_kind = 'agent_handoff'""",
            (t2["id"],),
        ).fetchall()
        assert len(preempted_wis) == 1
        assert preempted_wis[0]["status"] == "cancelled"
        assert preempted_wis[0]["cancel_reason"] == "preempted_by_user"


@pytest.mark.asyncio
async def test_mat_c10_rerun_failed_thread_route_and_stage_plan(pg_dsn: str) -> None:
    """MAT-C10: Rerun of failed thread_turn route or failed stage_plan restores original task semantics."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    sec = _create_agent(admin_c, "Security", "Audit.")

    # Path 1: thread_turn route fails with HTTP 503 -> rerun re-routes with original prompt & candidates
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "Init", "request_id": "c10-t1-init", "agent_id": arch["id"]},
    ).json()
    assert admin_c.post(
        f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": sec["id"]}
    ).status_code == 200
    r0 = store.claim()
    assert r0 is not None
    store.finish(r0, "completed", "Ready.")

    assert admin_c.post(
        f"/api/threads/{t1['thread_id']}/messages",
        json={"text": "UNMENTIONED-PROMPT-C10", "request_id": "c10-t1-route"},
    ).status_code == 200

    route_calls: list[dict[str, Any]] = []
    agent_prompts: list[str] = []
    fail_routing = True

    def handler_route(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        blob = json.dumps(body["messages"], ensure_ascii=False)
        if "Choose the best available agent" in blob:
            payload = json.loads(body["messages"][-1]["content"])
            route_calls.append(payload)
            if fail_routing:
                return httpx.Response(503, headers={"Retry-After": "0"}, json={"error": "router_down"})
            return _reply({"content": sec["id"]})
        agent_prompts.append(blob)
        return _reply({"content": "Security answered original prompt."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_route)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True  # fails 503 after retries
        det_f = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
        assert det_f["status"] == "failed" and det_f["can_rerun"] is True

        fail_routing = False
        rr = admin_c.post(f"/api/tasks/{t1['id']}/rerun", json={"request_id": "c10-t1-rerun"})
        assert rr.status_code == 200, rr.text
        assert await Worker(store, model, None).once() is True  # re-routes & runs Security!

    assert len(route_calls) >= 2
    assert len(route_calls[-1]["agents"]) == 2
    assert "UNMENTIONED-PROMPT-C10" in json.dumps(route_calls[-1], ensure_ascii=False)
    assert len(agent_prompts) == 1 and "UNMENTIONED-PROMPT-C10" in agent_prompts[0]
    det_ok = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert det_ok["status"] == "completed"
    assert det_ok["messages"][-1]["speaker_agent"] == sec["id"]

    # Path 2: stage_plan fails after 3 lease expirations -> rerun invokes stage_plan and completes all targets!
    t2 = admin_c.post(
        "/api/tasks",
        json={
            "text": "Plan both targets",
            "request_id": "c10-t2-init",
            "agent_ids": [arch["id"], sec["id"]],
        },
    ).json()
    for _ in range(3):
        pr = store.claim()
        assert pr is not None and pr["mode"] == "stage_plan"
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (pr["id"],))
    # 4th claim exhausts attempts -> stage_plan fails, work_items cancelled ('stage_plan_failed')
    assert store.claim() is None
    det_sp_fail = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
    assert det_sp_fail["status"] == "failed" and det_sp_fail["can_rerun"] is True

    rr2 = admin_c.post(f"/api/tasks/{t2['id']}/rerun", json={"request_id": "c10-t2-rerun"})
    assert rr2.status_code == 200, rr2.text

    plan_invocations = {"count": 0}

    def handler_sp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        blob = json.dumps(body["messages"], ensure_ascii=False)
        if "stage_plan" in blob or "execution stages" in blob.lower():
            plan_invocations["count"] += 1
            return _reply({"content": json.dumps({"stages": [[arch["id"], sec["id"]]]})})
        return _reply({"content": "Target finished after stage_plan rerun."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_sp)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True  # runs stage_plan
        assert await Worker(store, model, None).once() is True  # target 1
        assert await Worker(store, model, None).once() is True  # target 2
        assert await Worker(store, model, None).once() is False

    assert plan_invocations["count"] == 1
    det_sp_ok = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
    assert det_sp_ok["status"] == "completed"
    speakers = {m["speaker_agent"] for m in det_sp_ok["messages"] if m["role"] == "assistant"}
    assert speakers == {arch["id"], sec["id"]}


def test_mat_c11_out_of_order_thread_routes_preserve_fifo_and_peer_parallelism(pg_dsn: str) -> None:
    """MAT-C11: M2 returning before M1 for same Agent re-queues behind M1; different Agents still run parallel."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    rev = _create_agent(admin_c, "Reviewer", "Review.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "Busy arch turn", "request_id": "c11-r0", "agent_id": arch["id"]},
    ).json()
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/agents", json={"agent_id": rev["id"]}
    ).status_code == 200
    r0 = store.claim()
    assert r0 is not None and r0["agent_id"] == arch["id"]

    # Submit M1 then M2 unmentioned while Architect is busy
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "M1 prompt", "request_id": "c11-m1"},
    ).status_code == 200
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "M2 prompt", "request_id": "c11-m2"},
    ).status_code == 200

    # Two Workers claim M1 and M2 concurrently for routing
    m1 = store.claim()
    m2 = store.claim()
    assert m1 is not None and m2 is not None
    if m1["seq"] > m2["seq"]:
        m1, m2 = m2, m1
    assert m1["input"] == "M1 prompt" and m2["input"] == "M2 prompt"

    # Original Architect run completes right BEFORE M2's router returns!
    store.finish(r0, "completed", "R0 done.", checkpoint_ref={"lease": r0["lease"], "checkpoint_id": "cp-r0"})

    arch_cand = next(c for c in m2["candidates"] if c["id"] == arch["id"])
    # M2 returns FIRST choosing Architect -> MUST re-queue because earlier M1 is still an unresolved route!
    assert store.bind_route(m2, arch_cand) is False
    # Another Worker calling claim() MUST NOT steal M2 ahead of unresolved M1!
    assert store.claim() is None

    # Now M1 returns choosing Architect -> M1 runs IMMEDIATELY!
    assert store.bind_route(m1, arch_cand) is True
    store.finish(
        m1,
        "completed",
        "M1 done.",
        checkpoint_ref={"lease": m1["lease"], "checkpoint_id": "cp-m1"},
    )

    # Now M2 claims cleanly (with zero pending_routes -> no second Router billing!) and loads M1's checkpoint!
    m2_reclaimed = store.claim()
    assert m2_reclaimed is not None and m2_reclaimed["id"] == m2["id"]
    assert m2_reclaimed["candidates"] == []
    assert m2_reclaimed["checkpoint_ref"] == {"lease": m1["lease"], "checkpoint_id": "cp-m1"}
    store.finish(m2_reclaimed, "completed", "M2 done.")

    # Verify different Agents still run in parallel when M3 chooses Reviewer and M4 chooses Architect!
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "M3 for reviewer", "request_id": "c11-m3"},
    ).status_code == 200
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "M4 for architect", "request_id": "c11-m4"},
    ).status_code == 200
    m3 = store.claim()
    m4 = store.claim()
    assert m3 is not None and m4 is not None
    if m3["seq"] > m4["seq"]:
        m3, m4 = m4, m3
    rev_cand = next(c for c in m3["candidates"] if c["id"] == rev["id"])
    arch_cand4 = next(c for c in m4["candidates"] if c["id"] == arch["id"])
    assert store.bind_route(m4, arch_cand4) is False  # waits for earlier unresolved M3
    assert store.bind_route(m3, rev_cand) is True  # M3 binds to Reviewer and starts running
    # M4 (Architect) is NOW immediately claimable in parallel with running M3 (Reviewer)!
    m4_parallel = store.claim()
    assert m4_parallel is not None and m4_parallel["id"] == m4["id"]
    store.finish(m3, "completed", "M3 done.")
    store.finish(m4_parallel, "completed", "M4 done.")


@pytest.mark.asyncio
async def test_mat_c12_shared_patch_rejects_overlapping_ambiguous_and_rolls_back_mixed(
    pg_dsn: str,
) -> None:
    """MAT-C12: Shared apply_patch rejects overlapping/ambiguous hunks and rolls back mixed batches."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    admin_c.post(
        "/api/tasks",
        json={"text": "Patch validation", "request_id": "c12-init", "agent_id": arch["id"]},
    )
    r = store.claim()
    assert r is not None
    backend = SharedThreadBackend(store=store, run=r, mount_prefix="/shared")
    assert not backend.write("/a.txt", "aaa").error
    assert backend.read_text_with_revision("/a.txt") == ("aaa", 1)

    # Overlapping ambiguous match ("aa" in "aaa") MUST fail with patch_hunk_ambiguous and NOT add /ok.md!
    with pytest.raises(Problem) as exc_amb:
        backend.apply_shared_batch(
            [
                {"op": "add", "rel_path": "/ok.md", "content": "should not exist"},
                {
                    "op": "update",
                    "rel_path": "/a.txt",
                    "hunks": [{"old_text": "aa", "new_text": "X"}],
                },
            ]
        )
    assert exc_amb.value.code == "patch_hunk_ambiguous"
    assert backend.read_text_with_revision("/a.txt") == ("aaa", 1)
    assert backend.read_text_with_revision("/ok.md") is None

    # Overlapping two hunks on "abcd" ("abc" and "bcd") MUST fail with patch_hunk_overlap!
    assert not backend.write("/b.txt", "abcd").error
    with pytest.raises(Problem) as exc_ov:
        backend.apply_shared_batch(
            [
                {"op": "add", "rel_path": "/ok2.md", "content": "nope"},
                {
                    "op": "update",
                    "rel_path": "/b.txt",
                    "hunks": [
                        {"old_text": "abc", "new_text": "X"},
                        {"old_text": "bcd", "new_text": "Y"},
                    ],
                },
            ]
        )
    assert exc_ov.value.code == "patch_hunk_overlap"
    assert backend.read_text_with_revision("/b.txt") == ("abcd", 1)
    assert backend.read_text_with_revision("/ok2.md") is None

    # Mixed private + shared apply_patch via real tool rolls back BOTH private and shared on ambiguity!
    from langchain_core.messages import AIMessage

    from agentos.apply_patch_tool import ScopeFileCoordinator, build_apply_patch_tool

    coord = ScopeFileCoordinator()
    patch_tool = build_apply_patch_tool(
        store=store,
        run=r,
        allowed_system_tools={"write_file", "edit_file", "delete", "apply_patch"},
        coordinator=coord,
        shared_backend=backend,
        shared_root="/shared",
    )

    class _FakeRuntime:
        def __init__(self) -> None:
            self.tool_call_id = "tc-mixed-amb"
            self.state: dict[str, Any] = {
                "messages": [
                    AIMessage(
                        id="ai-m1",
                        content="",
                        tool_calls=[{"id": "tc-mixed-amb", "name": "apply_patch", "args": {}}],
                    )
                ],
                "files": {},
            }

    res = await patch_tool.coroutine(  # type: ignore[misc]
        runtime=_FakeRuntime(),
        operations=[
            {"op": "add", "path": "/private_only.txt", "content": "must-rollback"},
            {"op": "add", "path": "/shared/ok3.md", "content": "must-rollback"},
            {
                "op": "update",
                "path": "/shared/a.txt",
                "hunks": [{"old_text": "aa", "new_text": "X"}],
            },
        ],
    )
    assert getattr(res, "status", None) == "error"
    assert "patch_hunk_ambiguous" in str(getattr(res, "content", ""))
    assert backend.read_text_with_revision("/a.txt") == ("aaa", 1)
    assert backend.read_text_with_revision("/ok3.md") is None


@pytest.mark.asyncio
async def test_mat_c13_removed_candidate_mid_route_no_second_router_call(pg_dsn: str) -> None:
    """MAT-C13: Removing the selected candidate mid-route does NOT trigger a 2nd Router LLM call."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    a1 = _create_agent(admin_c, "Alpha", "A.")
    a2 = _create_agent(admin_c, "Beta", "B.")
    a3 = _create_agent(admin_c, "Gamma", "C.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "Init", "request_id": "c13-init", "agent_id": a1["id"]},
    ).json()
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/agents", json={"agent_id": a2["id"]}
    ).status_code == 200
    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/agents", json={"agent_id": a3["id"]}
    ).status_code == 200
    r0 = store.claim()
    assert r0 is not None
    store.finish(r0, "completed", "Init done.")

    assert admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "Unmentioned prompt with mid-route removal", "request_id": "c13-m1"},
    ).status_code == 200

    router_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        blob = json.dumps(body["messages"], ensure_ascii=False)
        if "Choose the best available agent" in blob:
            payload = json.loads(body["messages"][-1]["content"])
            router_calls.append(len(payload["agents"]))
            # Remove a3 (the selected candidate) right before returning Router's response!
            assert admin_c.delete(
                f"/api/threads/{t['thread_id']}/agents/{a3['id']}"
            ).status_code == 200
            return _reply({"content": a3["id"]})
        return _reply({"content": "Unexpected agent call"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = ChatModel(client)
        assert await Worker(store, model, None).once() is True

    # Strictly ONE Router LLM call (never re-invoked with 2 candidates!), clean recoverable failure!
    assert router_calls == [3]
    det = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det["status"] == "failed"
    assert det["can_rerun"] is True
    assert det["messages"][-1]["text"] == "routed_agent_removed"


def test_mat_c14_sequential_handoff_removed_first_or_middle_target(pg_dsn: str) -> None:
    """MAT-C14: Sequential handoff re-indexes remaining active targets densely and updates message badges."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    lead = _create_agent(admin_c, "Lead", "Lead.")
    rev = _create_agent(admin_c, "Reviewer", "Review.")
    mid = _create_agent(admin_c, "Middle", "Middle.")
    synth = _create_agent(admin_c, "Synth", "Synthesize.")

    # (a) First target removed before parent finishes
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "Start handoff A", "request_id": "c14-a", "agent_id": lead["id"]},
    ).json()
    for ag in (rev, synth):
        assert admin_c.post(
            f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": ag["id"]}
        ).status_code == 200
    r_lead = store.claim()
    assert r_lead is not None
    # Remove Reviewer BEFORE Lead finishes!
    assert admin_c.delete(f"/api/threads/{t1['thread_id']}/agents/{rev['id']}").status_code == 200
    store.finish(
        r_lead,
        "completed",
        "Passing along.",
        staged_handoffs=[
            {
                "agent_ids": [rev["id"], synth["id"]],
                "handles": ["reviewer", "synth"],
                "prompt": "Sequential check",
                "mode": "sequential",
            }
        ],
    )
    det1_mid = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert det1_mid["status"] == "queued"
    lead_msg = [m for m in det1_mid["messages"] if m["role"] == "assistant"][-1]
    assert lead_msg["handoff_targets"] == ["synth"]  # removed reviewer omitted!

    r_synth = store.claim()
    assert r_synth is not None and r_synth["agent_id"] == synth["id"]
    assert r_synth["stage_index"] == 0
    store.finish(r_synth, "completed", "Synth finished.")
    assert admin_c.get(f"/api/threads/{t1['thread_id']}").json()["status"] == "completed"

    # (b) Middle target removed from [Reviewer, Middle, Synth]
    t2 = admin_c.post(
        "/api/tasks",
        json={"text": "Start handoff B", "request_id": "c14-b", "agent_id": lead["id"]},
    ).json()
    for ag in (rev, mid, synth):
        assert admin_c.post(
            f"/api/threads/{t2['thread_id']}/agents", json={"agent_id": ag["id"]}
        ).status_code == 200
    r_lead2 = store.claim()
    assert r_lead2 is not None
    assert admin_c.delete(f"/api/threads/{t2['thread_id']}/agents/{mid['id']}").status_code == 200
    store.finish(
        r_lead2,
        "completed",
        "Three-way handoff.",
        staged_handoffs=[
            {
                "agent_ids": [rev["id"], mid["id"], synth["id"]],
                "handles": ["reviewer", "middle", "synth"],
                "prompt": "Chain check",
                "mode": "sequential",
            }
        ],
    )
    det2_mid = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
    lead_msg2 = [m for m in det2_mid["messages"] if m["role"] == "assistant"][-1]
    assert lead_msg2["handoff_targets"] == ["reviewer", "synth"]

    r_rev2 = store.claim()
    assert r_rev2 is not None and r_rev2["agent_id"] == rev["id"] and r_rev2["stage_index"] == 0
    assert store.claim() is None  # Synth is stage 1 pending until Reviewer completes
    store.finish(r_rev2, "completed", "Reviewer done.")
    r_synth2 = store.claim()
    assert r_synth2 is not None and r_synth2["agent_id"] == synth["id"] and r_synth2["stage_index"] == 1
    store.finish(r_synth2, "completed", "Synth done.")
    assert admin_c.get(f"/api/threads/{t2['thread_id']}").json()["status"] == "completed"


def test_mat_c16_execution_log_attributes_stage_plan_to_router(pg_dsn: str) -> None:
    """MAT-C16: Execution log shares Trace Explorer attribution for stage_plan (Router) and Agents."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "Design.")
    sec = _create_agent(admin_c, "Security Reviewer", "Audit.")

    t = admin_c.post(
        "/api/tasks",
        json={
            "text": "Plan attribution check",
            "request_id": "c16-init",
            "agent_ids": [arch["id"], sec["id"]],
        },
    ).json()

    # While stage_plan is queued
    det_q = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert len(det_q["execution_log"]) == 1
    sp_q = det_q["execution_log"][0]
    assert sp_q["executor_kind"] == "router"
    assert sp_q["agent"] == "Router"
    assert sp_q["agent_id"] is None
    assert sp_q["mode"] == "stage_plan"

    # After stage_plan completes and Agents finish
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[arch["id"]], [sec["id"]]])
    r_a = store.claim()
    assert r_a is not None
    store.finish(r_a, "completed", "Arch done.")
    r_s = store.claim()
    assert r_s is not None
    store.finish(r_s, "completed", "Sec done.")

    det_done = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert len(det_done["execution_log"]) == 3
    assert det_done["execution_log"][0]["executor_kind"] == "router"
    assert det_done["execution_log"][0]["agent"] == "Router"
    assert det_done["execution_log"][0]["mode"] == "stage_plan"
    assert det_done["execution_log"][1]["executor_kind"] == "agent"
    assert det_done["execution_log"][1]["agent"] == "Architect"
    assert det_done["execution_log"][1]["agent_handle"] == "architect"
    assert det_done["execution_log"][2]["executor_kind"] == "agent"
    assert det_done["execution_log"][2]["agent"] == "Security Reviewer"
    assert det_done["execution_log"][2]["agent_handle"] == "security-reviewer"


# ---------------------------------------------------------------------------
# Fix 2 Regressions (MAT-C18 through MAT-C26)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mat_c18_unbound_thread_route_isolates_peer_tool_results(pg_dsn: str) -> None:
    """MAT-C18: Unbound thread_turn route never loads peer Agent private tool_calls into target history."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    alpha = _create_agent(admin_c, "Alpha", "ALPHA_TAG specialist.")
    beta = _create_agent(admin_c, "Beta", "BETA_TAG specialist.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "@alpha Inspect billing PR", "request_id": "c18-1", "agent_id": alpha["id"]},
    ).json()
    admin_c.post(f"/api/threads/{t['thread_id']}/agents", json={"agent_id": beta["id"]})

    # Run Alpha and record a private tool receipt containing secret string "Fix checkout totals"
    r_a = store.claim()
    assert r_a is not None and r_a["agent_id"] == alpha["id"]
    assert store.tool_call(
        r_a,
        "read_pr",
        {"number": 17},
        {"title": "Fix checkout totals"},
        "completed",
        model_turn="m-c18-1",
        call_id="c-c18-1",
        framework=False,
    )
    store.finish(r_a, "completed", "QA done.")

    # Submit an unmentioned thread_turn prompt -> Router chooses never-run Beta!
    m_unm = admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "Summarize next actions", "request_id": "c18-2"},
    )
    assert m_unm.status_code == 200, m_unm.text

    beta_payloads: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body["messages"]
        full = json.dumps(msgs, ensure_ascii=False)
        if "Choose the best available agent" in full:
            return _reply({"content": beta["id"]})
        if "BETA_TAG" in str(msgs[0].get("content") or ""):
            beta_payloads.append(full)
            return _reply({"content": "Beta summary complete."})
        return _reply({"content": "Unexpected agent."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once() is True

    assert len(beta_payloads) == 1
    assert "QA done." in beta_payloads[0]
    assert "Fix checkout totals" not in beta_payloads[0]


@pytest.mark.asyncio
async def test_mat_c19_rerun_lease_takeover_uses_active_checkpoint_ref(pg_dsn: str) -> None:
    """MAT-C19: Lease-expiry takeover during a rerun resumes rerun's active_checkpoint_ref, not old failed_checkpoint_ref."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "ARCH_C19_TAG design.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "Write shared and private docs", "request_id": "c19-init", "agent_id": arch["id"]},
    ).json()

    # Step 1: Initial run fails with 503 after saving a failed_checkpoint_ref
    call_n = {"n": 0}

    def fail_first(request: httpx.Request) -> httpx.Response:
        call_n["n"] += 1
        if call_n["n"] == 1:
            return _reply(_tool_call("ls", {"path": "/"}, "c19-ls-1"))
        return httpx.Response(503, json={"error": "simulated_503"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_first)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    det_fail = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_fail["status"] == "failed"

    # Step 2: Rerun -> writes mixed private + /shared/ via apply_patch (persisting active_checkpoint_ref),
    # then loses lease on 2nd model call; Worker 2 MUST resume active_checkpoint_ref and apply patch once!
    rr = admin_c.post(
        f"/api/tasks/{t['id']}/rerun",
        json={"request_id": "c19-rerun-1", "agent_id": arch["id"]},
    )
    assert rr.status_code == 200, rr.text

    rerun_step = {"n": 0}
    saw_active_cp: list[Any] = []

    def rerun_takeover_handler(request: httpx.Request) -> httpx.Response:
        rerun_step["n"] += 1
        if rerun_step["n"] == 1:
            return _reply(
                _tool_call(
                    "apply_patch",
                    {
                        "operations": [
                            {"op": "add", "path": "/priv-c19.txt", "content": "priv-c19-body"},
                            {"op": "add", "path": "/shared/c19-doc.md", "content": "shared-c19-body"},
                        ]
                    },
                    "c19-patch-1",
                )
            )
        if rerun_step["n"] == 2:
            with store.connection(True) as db:
                row = db.execute(
                    "SELECT id, mode, active_checkpoint_ref FROM runs WHERE task = %s AND state = 'running'",
                    (t["id"],),
                ).fetchone()
                assert row is not None and row["mode"] == "rerun"
                assert isinstance(row["active_checkpoint_ref"], dict)
                saw_active_cp.append(row["active_checkpoint_ref"])
                db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (row["id"],))
            return _reply({"content": "Stale worker 1 response"})
        # Worker 2 takes over rerun's active_checkpoint_ref and verifies private file survived
        if rerun_step["n"] == 3:
            return _reply(_tool_call("read_file", {"file_path": "/priv-c19.txt"}, "c19-read-priv"))
        body = json.loads(request.content.decode("utf-8"))
        tool_msgs = [str(m.get("content") or "") for m in body["messages"] if m.get("role") == "tool"]
        assert any("priv-c19-body" in tm for tm in tool_msgs), tool_msgs
        return _reply({"content": "Takeover rerun completed cleanly."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(rerun_takeover_handler)) as http:
        model = ChatModel(http)
        assert await Worker(store, model, None).once() is True
        assert await Worker(store, model, None).once() is True

    assert saw_active_cp
    det_ok = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_ok["status"] == "completed"
    assert det_ok["messages"][-1]["text"] == "Takeover rerun completed cleanly."
    with store.connection() as db:
        effs = db.execute("SELECT effect_key FROM tool_effects WHERE tool = 'apply_patch'").fetchall()
        assert len(effs) == 1
        st_row = db.execute("SELECT value FROM store WHERE key = '/c19-doc.md'").fetchone()
        assert st_row is not None and st_row["value"]["revision"] == 1


@pytest.mark.asyncio
async def test_mat_c20_shared_revisions_persist_across_ask_user_pause(pg_dsn: str) -> None:
    """MAT-C20: last_seen_revisions persists across ask_user pause so peer ABA recreate triggers shared_file_conflict."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "ARCH_C20_TAG design.")
    perf = _create_agent(admin_c, "Perf Reviewer", "PERF_C20_TAG perf.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "@architect Draft /shared/f.md", "request_id": "c20-init", "agent_id": arch["id"]},
    ).json()
    admin_c.post(f"/api/threads/{t['thread_id']}/agents", json={"agent_id": perf["id"]})

    arch_step = {"n": 0}
    edit_tool_results: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body["messages"]
        sys_txt = str(msgs[0].get("content") or "")
        if "PERF_C20_TAG" in sys_txt:
            return _reply({"content": "Perf done."})
        arch_step["n"] += 1
        if arch_step["n"] == 1:
            return _reply(
                _tool_call("write_file", {"file_path": "/shared/f.md", "content": "old body"}, "c20-w1")
            )
        if arch_step["n"] == 2:
            return _reply(_tool_call("read_file", {"file_path": "/shared/f.md"}, "c20-r1"))
        if arch_step["n"] == 3:
            return _reply(_tool_call("ask_user", {"text": "Ready to edit?", "options": ["Yes"]}, "c20-ask"))
        if arch_step["n"] == 4:
            # Resumed after pause WITHOUT re-reading -> MUST hit shared_file_conflict against rev 3!
            return _reply(
                _tool_call(
                    "edit_file",
                    {"file_path": "/shared/f.md", "old_string": "old body", "new_string": "stale edit"},
                    "c20-e-stale",
                )
            )
        if arch_step["n"] == 5:
            last_tool = str(msgs[-1].get("content") or "")
            edit_tool_results.append(last_tool)
            # Re-read to observe rev 3
            return _reply(_tool_call("read_file", {"file_path": "/shared/f.md"}, "c20-r2"))
        if arch_step["n"] == 6:
            return _reply(
                _tool_call(
                    "edit_file",
                    {"file_path": "/shared/f.md", "old_string": "old body", "new_string": "fresh edit"},
                    "c20-e-fresh",
                )
            )
        return _reply({"content": "Edited after re-read."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once() is True

    det_wait = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_wait["status"] == "waiting"
    qid = det_wait["pending_questions"][0]["question_id"]

    # While Architect is paused, Perf Reviewer deletes /shared/f.md (rev 2 tombstone) and recreates identical text (rev 3)
    admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "@perf-reviewer Touch shared file", "request_id": "c20-perf-aba"},
    )
    r_p = store.claim()
    assert r_p is not None and r_p["agent_id"] == perf["id"]
    bk_p = SharedThreadBackend(store=store, run=r_p, mount_prefix="/shared")
    bk_p.delete_file("/f.md")
    assert not bk_p.write("/f.md", "old body").error
    assert bk_p.read_text_with_revision("/f.md") == ("old body", 3)
    store.finish(r_p, "completed", "Recreated /shared/f.md at rev 3.")

    # Now answer Architect's question -> resumed backend MUST reject stale edit with shared_file_conflict, then succeed after re-read!
    ans = admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "Yes", "request_id": "c20-ans", "question_id": qid},
    )
    assert ans.status_code == 200, ans.text

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once() is True

    assert edit_tool_results and "shared_file_conflict" in edit_tool_results[0]
    with store.connection() as db:
        st_row = db.execute("SELECT value FROM store WHERE key = '/f.md'").fetchone()
        assert st_row is not None
        assert st_row["value"]["content"] == "fresh edit"
        assert st_row["value"]["revision"] == 4


@pytest.mark.asyncio
async def test_mat_c21_rerun_failed_handoff_after_human_interjection(pg_dsn: str) -> None:
    """MAT-C21: Explicit rerun of a failed agent_handoff claims across human_turn_epoch and suppresses old-epoch downstream hops."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    arch = _create_agent(admin_c, "Architect", "ARCH_C21 design.")
    sec = _create_agent(admin_c, "Security Reviewer", "SEC_C21 audit.")
    perf = _create_agent(admin_c, "Perf Reviewer", "PERF_C21 perf.")

    # Order A: human interjects while hop 1 is running -> hop 1 fails 503 -> explicit rerun claims & completes
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "@architect Hand off to security", "request_id": "c21-a1", "agent_id": arch["id"]},
    ).json()
    for ag in (sec, perf):
        admin_c.post(f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": ag["id"]})

    r_arch = store.claim()
    assert r_arch is not None
    store.finish(
        r_arch,
        "completed",
        "Handing off.",
        staged_handoffs=[{"handles": ["security-reviewer"], "agent_ids": [sec["id"]], "prompt": "Audit", "mode": "sequential"}],
    )
    r_hop1 = store.claim()
    assert r_hop1 is not None and r_hop1["agent_id"] == sec["id"] and r_hop1["trigger_kind"] == "agent_handoff"

    # Human interjects while hop 1 is running (advancing human_turn_epoch -> 2)
    interj = admin_c.post(
        f"/api/threads/{t1['thread_id']}/messages",
        json={"text": "@perf-reviewer Handle new human turn", "request_id": "c21-a-interj"},
    )
    assert interj.status_code == 200
    r_perf = store.claim()
    assert r_perf is not None and r_perf["agent_id"] == perf["id"]
    store.finish(r_perf, "completed", "Perf handled new epoch.")

    # Now hop 1 fails with 503
    store.finish(
        r_hop1,
        "failed",
        "model_http_503",
        failed_checkpoint_ref={"lease": r_hop1["lease"], "checkpoint_id": "cp-hop1"},
    )
    rr1 = admin_c.post(
        f"/api/tasks/{t1['id']}/rerun",
        json={"request_id": "c21-a-rerun", "agent_id": sec["id"]},
    )
    assert rr1.status_code == 200, rr1.text

    r_rr1 = store.claim()
    assert r_rr1 is not None and r_rr1["agent_id"] == sec["id"] and r_rr1["mode"] == "rerun"
    # Even if rerun stages a downstream handoff, old-epoch downstream hop MUST be cancelled as preempted_by_user!
    store.finish(
        r_rr1,
        "completed",
        "Sec rerun completed.",
        staged_handoffs=[{"handles": ["architect"], "agent_ids": [arch["id"]], "prompt": "Stale hop", "mode": "sequential"}],
    )
    assert store.claim() is None
    with store.connection() as db:
        preempted = db.execute(
            "SELECT status, cancel_reason FROM task_work_items WHERE task = %s AND assignee_agent = %s AND cancel_reason = 'preempted_by_user'",
            (t1["id"], arch["id"]),
        ).fetchall()
        assert len(preempted) == 1

    # Order B: rerun is queued first, THEN human interjects BEFORE claim -> rerun MUST NOT be cancelled!
    t2 = admin_c.post(
        "/api/tasks",
        json={"text": "@architect Hand off order B", "request_id": "c21-b1", "agent_id": arch["id"]},
    ).json()
    for ag in (sec, perf):
        admin_c.post(f"/api/threads/{t2['thread_id']}/agents", json={"agent_id": ag["id"]})
    r_arch2 = store.claim()
    assert r_arch2 is not None
    store.finish(
        r_arch2,
        "completed",
        "Handing off B.",
        staged_handoffs=[{"handles": ["security-reviewer"], "agent_ids": [sec["id"]], "prompt": "Audit B", "mode": "sequential"}],
    )
    r_hop1_b = store.claim()
    assert r_hop1_b is not None and r_hop1_b["agent_id"] == sec["id"]
    store.finish(
        r_hop1_b,
        "failed",
        "model_http_503",
        failed_checkpoint_ref={"lease": r_hop1_b["lease"], "checkpoint_id": "cp-hop1b"},
    )
    rr2 = admin_c.post(
        f"/api/tasks/{t2['id']}/rerun",
        json={"request_id": "c21-b-rerun", "agent_id": sec["id"]},
    )
    assert rr2.status_code == 200
    # Human interjects BEFORE rerun is claimed!
    admin_c.post(
        f"/api/threads/{t2['thread_id']}/messages",
        json={"text": "@perf-reviewer Interject before rerun claim", "request_id": "c21-b-interj"},
    )
    claimed_agents: set[str] = set()
    for _ in range(2):
        rc = store.claim()
        assert rc is not None
        claimed_agents.add(str(rc["agent_id"]))
        store.finish(rc, "completed", f"Done {rc['agent_id']}")
    assert claimed_agents == {sec["id"], perf["id"]}


@pytest.mark.asyncio
async def test_mat_c22_thread_route_rerun_no_duplicate_user_message(pg_dsn: str) -> None:
    """MAT-C22: bind_route excludes current turn engine_inputs seqs so rerouted prompts are never duplicated as peer updates."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    alpha = _create_agent(admin_c, "Alpha", "ALPHA_C22_TAG specialist.")
    beta = _create_agent(admin_c, "Beta", "BETA_C22_TAG specialist.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "@alpha Initial checkpoint turn", "request_id": "c22-1", "agent_id": alpha["id"]},
    ).json()
    admin_c.post(f"/api/threads/{t['thread_id']}/agents", json={"agent_id": beta["id"]})

    # Establish Alpha's initial checkpoint via real Worker
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: _reply({"content": "Alpha initial ack."}))
    ) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    # Submit unmentioned prompt -> Router fails 503 first, then rerun routes back to Alpha!
    unique_prompt = "UNIQUE_UNMENTIONED_C22_PROMPT"
    admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": unique_prompt, "request_id": "c22-2"},
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={"error": "router_503"}))
    ) as http:
        assert await Worker(store, ChatModel(http), None).once() is True
    assert admin_c.get(f"/api/threads/{t['thread_id']}").json()["status"] == "failed"

    rr = admin_c.post(f"/api/tasks/{t['id']}/rerun", json={"request_id": "c22-rerun"})
    assert rr.status_code == 200, rr.text

    alpha_wire: list[str] = []

    def route_and_run(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        full = json.dumps(body["messages"], ensure_ascii=False)
        if "Choose the best available agent" in full:
            return _reply({"content": alpha["id"]})
        alpha_wire.append(full)
        return _reply({"content": "Alpha handled rerouted turn."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(route_and_run)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    assert len(alpha_wire) == 1
    assert alpha_wire[0].count(unique_prompt) == 1, alpha_wire[0]


def test_mat_c23_route_and_stage_plan_rerun_idempotent_request_id(pg_dsn: str) -> None:
    """MAT-C23: Identical request_id on task_assign, thread_turn, and stage_plan reruns returns 200 twice and queues once."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    a = _create_agent(admin_c, "Alpha", "Alpha.")
    b = _create_agent(admin_c, "Beta", "Beta.")

    # 1. task_assign failure rerun idempotency
    t1 = admin_c.post(
        "/api/tasks",
        json={"text": "Route assign test", "request_id": "c23-ta-init"},
    ).json()
    r1 = store.claim()
    assert r1 is not None and r1.get("route_scope") == "task_assign"
    store.finish(r1, "failed", "model_http_503")
    rr1_a = admin_c.post(f"/api/tasks/{t1['id']}/rerun", json={"request_id": "c23-ta-rr"})
    rr1_b = admin_c.post(f"/api/tasks/{t1['id']}/rerun", json={"request_id": "c23-ta-rr"})
    assert rr1_a.status_code == 200 and rr1_b.status_code == 200
    # Reusing original message request_id MUST still return 409 request_conflict
    bad1 = admin_c.post(f"/api/tasks/{t1['id']}/rerun", json={"request_id": "c23-ta-init"})
    assert bad1.status_code == 409 and bad1.json()["error"] == "request_conflict"
    # Different request_id on now-queued task returns 409 task_not_failed
    stale1 = admin_c.post(f"/api/tasks/{t1['id']}/rerun", json={"request_id": "c23-ta-rr-other"})
    assert stale1.status_code == 409 and stale1.json()["error"] == "task_not_failed"
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM runs WHERE task = %s", (t1["id"],)).fetchone()["c"] == 2
    r1_rr = store.claim()
    assert r1_rr is not None and r1_rr["task"] == t1["id"]
    store.finish(r1_rr, "completed", "Done t1.")

    # 2. thread_turn failure rerun idempotency
    t2 = admin_c.post(
        "/api/tasks",
        json={"text": "@alpha Start", "request_id": "c23-tt-init", "agent_id": a["id"]},
    ).json()
    admin_c.post(f"/api/threads/{t2['thread_id']}/agents", json={"agent_id": b["id"]})
    r2_0 = store.claim()
    assert r2_0 is not None
    store.finish(r2_0, "completed", "Done.")
    admin_c.post(
        f"/api/threads/{t2['thread_id']}/messages",
        json={"text": "Unmentioned turn", "request_id": "c23-tt-msg"},
    )
    r2_rt = store.claim()
    assert r2_rt is not None and r2_rt.get("route_scope") == "thread_turn"
    store.finish(r2_rt, "failed", "model_http_503")
    rr2_a = admin_c.post(f"/api/tasks/{t2['id']}/rerun", json={"request_id": "c23-tt-rr"})
    rr2_b = admin_c.post(f"/api/tasks/{t2['id']}/rerun", json={"request_id": "c23-tt-rr"})
    assert rr2_a.status_code == 200 and rr2_b.status_code == 200
    bad2 = admin_c.post(f"/api/tasks/{t2['id']}/rerun", json={"request_id": "c23-tt-msg"})
    assert bad2.status_code == 409 and bad2.json()["error"] == "request_conflict"
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM runs WHERE task = %s", (t2["id"],)).fetchone()["c"] == 3
    r2_rr = store.claim()
    assert r2_rr is not None and r2_rr["task"] == t2["id"]
    store.finish(r2_rr, "completed", "Done t2.")

    # 3. stage_plan failure rerun idempotency
    t3 = admin_c.post(
        "/api/tasks",
        json={"text": "Plan fail test", "request_id": "c23-sp-init", "agent_ids": [a["id"], b["id"]]},
    ).json()
    r3_sp = store.claim()
    assert r3_sp is not None and r3_sp["mode"] == "stage_plan"
    store.finish(r3_sp, "failed", "model_http_503")
    rr3_a = admin_c.post(f"/api/tasks/{t3['id']}/rerun", json={"request_id": "c23-sp-rr"})
    rr3_b = admin_c.post(f"/api/tasks/{t3['id']}/rerun", json={"request_id": "c23-sp-rr"})
    assert rr3_a.status_code == 200 and rr3_b.status_code == 200
    bad3 = admin_c.post(f"/api/tasks/{t3['id']}/rerun", json={"request_id": "c23-sp-init"})
    assert bad3.status_code == 409 and bad3.json()["error"] == "request_conflict"
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM runs WHERE task = %s", (t3["id"],)).fetchone()["c"] == 2


@pytest.mark.asyncio
async def test_mat_c24_thread_turn_media_change_single_router_call(pg_dsn: str) -> None:
    """MAT-C24: thread_turn media capability changes never trigger a second Router call across 0/1/2 remaining candidates."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 200, 0)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    def _mk_conn(name: str, media: list[str]) -> str:
        resp = admin_c.post(
            "/api/model-connections",
            json={"name": name, "base_url": "http://127.0.0.1:9/v1", "model": f"m-{name}", "input_media": media},
        )
        assert resp.status_code == 200, resp.text
        return str(resp.json()["id"])

    def _mk_mm_agent(name: str, conn_id: str) -> dict[str, Any]:
        resp = admin_c.post(
            "/api/agents",
            json={"name": name, "instructions": f"{name} specialist.", "model_connection": conn_id, "tools": []},
        )
        assert resp.status_code == 200, resp.text
        return dict(resp.json())

    def _disable_img(conn_id: str, name: str) -> None:
        resp = admin_c.put(
            f"/api/model-connections/{conn_id}",
            json={"name": name, "base_url": "http://127.0.0.1:9/v1", "model": f"m-{name}", "input_media": []},
        )
        assert resp.status_code == 200, resp.text

    def _upload_png(thread_id: str) -> str:
        up = admin_c.post(
            "/api/uploads",
            params={"name": "shot.png", "thread_id": thread_id},
            content=png_bytes,
            headers={"Content-Type": "image/png"},
        )
        assert up.status_code == 200, up.text
        return str(up.json()["id"])

    # Case 1: 3 candidates -> disable chosen -> 2 remaining -> fails media_route_changed with EXACTLY 1 Router call
    c1, c2, c3 = _mk_conn("mm-c1", ["image"]), _mk_conn("mm-c2", ["image"]), _mk_conn("mm-c3", ["image"])
    a1, a2, a3 = _mk_mm_agent("ImgA", c1), _mk_mm_agent("ImgB", c2), _mk_mm_agent("ImgC", c3)
    t1 = admin_c.post("/api/tasks", json={"text": "@imga init", "request_id": "c24-1a", "agent_id": a1["id"]}).json()
    admin_c.post(f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": a2["id"]})
    admin_c.post(f"/api/threads/{t1['thread_id']}/agents", json={"agent_id": a3["id"]})
    r0 = store.claim()
    assert r0 is not None
    store.finish(r0, "completed", "Init ok.")

    up1 = _upload_png(t1["thread_id"])
    m1 = admin_c.post(
        f"/api/threads/{t1['thread_id']}/messages",
        json={"text": "Inspect png 2-rem", "request_id": "c24-1b", "attachment_ids": [up1]},
    )
    assert m1.status_code == 200, m1.text
    router_calls_1 = {"n": 0}

    def h1(request: httpx.Request) -> httpx.Response:
        router_calls_1["n"] += 1
        _disable_img(c1, "mm-c1")
        return _reply({"content": a1["id"]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(h1)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True
    assert router_calls_1["n"] == 1
    det1 = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert det1["status"] == "failed"
    assert any("media_route_changed" in m["text"] for m in det1["messages"])

    # Case 2: 2 candidates (a2, a3) -> disable chosen a2 -> 1 remaining (a3) -> binds a3 with 1 Router call
    c4, c5 = _mk_conn("mm-c4", ["image"]), _mk_conn("mm-c5", ["image"])
    a4, a5 = _mk_mm_agent("ImgD", c4), _mk_mm_agent("ImgE", c5)
    t2 = admin_c.post("/api/tasks", json={"text": "@imgd init", "request_id": "c24-2a", "agent_id": a4["id"]}).json()
    admin_c.post(f"/api/threads/{t2['thread_id']}/agents", json={"agent_id": a5["id"]})
    r0_2 = store.claim()
    assert r0_2 is not None
    store.finish(r0_2, "completed", "Init ok.")

    up2 = _upload_png(t2["thread_id"])
    m2 = admin_c.post(
        f"/api/threads/{t2['thread_id']}/messages",
        json={"text": "Inspect png 1-rem", "request_id": "c24-2b", "attachment_ids": [up2]},
    )
    assert m2.status_code == 200, m2.text
    router_calls_2 = {"n": 0}

    def h2(request: httpx.Request) -> httpx.Response:
        full = json.dumps(json.loads(request.content.decode("utf-8"))["messages"])
        if "Choose the best available agent" in full:
            router_calls_2["n"] += 1
            _disable_img(c4, "mm-c4")
            return _reply({"content": a4["id"]})
        return _reply({"content": "Sole remaining ImgE completed."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(h2)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True
    assert router_calls_2["n"] == 1
    det2 = admin_c.get(f"/api/threads/{t2['thread_id']}").json()
    assert det2["status"] == "completed"
    assert det2["messages"][-1]["speaker_agent"] == a5["id"]

    # Case 3: 2 candidates -> disable ALL image support mid-route -> 0 remaining -> fails no_compatible_agent with 1 Router call
    c6, c7 = _mk_conn("mm-c6", ["image"]), _mk_conn("mm-c7", ["image"])
    a6, a7 = _mk_mm_agent("ImgF", c6), _mk_mm_agent("ImgG", c7)
    t3 = admin_c.post("/api/tasks", json={"text": "@imgf init", "request_id": "c24-3a", "agent_id": a6["id"]}).json()
    admin_c.post(f"/api/threads/{t3['thread_id']}/agents", json={"agent_id": a7["id"]})
    r0_3 = store.claim()
    assert r0_3 is not None
    store.finish(r0_3, "completed", "Init ok.")

    up3 = _upload_png(t3["thread_id"])
    m3 = admin_c.post(
        f"/api/threads/{t3['thread_id']}/messages",
        json={"text": "Inspect png 0-rem", "request_id": "c24-3b", "attachment_ids": [up3]},
    )
    assert m3.status_code == 200, m3.text
    router_calls_3 = {"n": 0}

    def h3(request: httpx.Request) -> httpx.Response:
        router_calls_3["n"] += 1
        _disable_img(c6, "mm-c6")
        _disable_img(c7, "mm-c7")
        return _reply({"content": a6["id"]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(h3)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True
    assert router_calls_3["n"] == 1
    det3 = admin_c.get(f"/api/threads/{t3['thread_id']}").json()
    assert det3["status"] == "failed"
    assert any("no_compatible_agent" in m["text"] for m in det3["messages"])


@pytest.mark.asyncio
async def test_mat_c25_answered_wait_card_cleared_after_completion(pg_dsn: str) -> None:
    """MAT-C25: Answering ask_user clears only that Agent's pending_questions card and yields [] after all waits complete."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    alpha = _create_agent(admin_c, "Alpha", "ALPHA_C25 ask.")
    beta = _create_agent(admin_c, "Beta", "BETA_C25 ask.")

    t = admin_c.post(
        "/api/tasks",
        json={"text": "@alpha @beta Both ask", "request_id": "c25-init", "agent_ids": [alpha["id"], beta["id"]]},
    ).json()
    p_run = store.claim()
    assert p_run is not None
    assert store.publish_stage_plan(p_run, [[alpha["id"], beta["id"]]])

    step_counts = {"alpha": 0, "beta": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sys_txt = str(body["messages"][0].get("content") or "")
        if "ALPHA_C25" in sys_txt:
            step_counts["alpha"] += 1
            if step_counts["alpha"] == 1:
                return _reply(_tool_call("ask_user", {"text": "Alpha question?", "options": ["A1"]}, "c25-qa"))
            return _reply({"content": "Alpha completed."})
        step_counts["beta"] += 1
        if step_counts["beta"] == 1:
            return _reply(_tool_call("ask_user", {"text": "Beta question?", "options": ["B1"]}, "c25-qb"))
        return _reply({"content": "Beta completed."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        w = Worker(store, ChatModel(http), None)
        assert await w.once() is True
        assert await w.once() is True

    det_both = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_both["status"] == "waiting"
    pqs = {pq["agent_id"]: pq["question_id"] for pq in det_both["pending_questions"]}
    assert set(pqs.keys()) == {alpha["id"], beta["id"]}

    # Answer Alpha only -> Alpha completes and its card disappears; Beta's card remains active!
    ans_a = admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "A1", "request_id": "c25-ans-a", "question_id": pqs[alpha["id"]]},
    )
    assert ans_a.status_code == 200
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    det_mid = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_mid["status"] == "waiting"
    assert [pq["agent_id"] for pq in det_mid["pending_questions"]] == [beta["id"]]

    # Answer Beta -> Beta completes and pending_questions MUST be [] (no stale run_events fallback!)
    ans_b = admin_c.post(
        f"/api/threads/{t['thread_id']}/messages",
        json={"text": "B1", "request_id": "c25-ans-b", "question_id": pqs[beta["id"]]},
    )
    assert ans_b.status_code == 200
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    det_done = admin_c.get(f"/api/threads/{t['thread_id']}").json()
    assert det_done["status"] == "completed"
    assert det_done["pending_questions"] == []


def test_mat_c26_compat_agent_id_plus_mixed_mentions_idempotent_replay(pg_dsn: str) -> None:
    """MAT-C26: POST /api/tasks carrying both compat agent_id and mixed manual+menu mention_tokens replays idempotently."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")
    a = _create_agent(admin_c, "Alpha", "Alpha.")
    b = _create_agent(admin_c, "Beta", "Beta.")
    c = _create_agent(admin_c, "Gamma", "Gamma.")

    text = "@Alpha @Beta @Gamma review together"
    gamma_start = text.index("@Gamma")
    payload = {
        "text": text,
        "request_id": "c26-mixed-1",
        "agent_id": c["id"],
        "mention_tokens": [
            {"start": gamma_start, "end": gamma_start + len("@Gamma"), "agent_id": c["id"], "text": "@Gamma"}
        ],
    }
    r1 = admin_c.post("/api/tasks", json=payload)
    assert r1.status_code == 200, r1.text
    tid = r1.json()["thread_id"]
    task_id = r1.json()["id"]

    # Identical retry MUST return 200 with the exact same task and only 1 anchor run!
    r2 = admin_c.post("/api/tasks", json=payload)
    assert r2.status_code == 200, r2.text
    assert r2.json()["id"] == task_id
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM runs WHERE task = %s", (task_id,)).fetchone()["c"] == 1
        enrolled = [
            row["agent_id"]
            for row in db.execute(
                "SELECT agent_id FROM task_agents WHERE task = %s ORDER BY created ASC", (task_id,)
            ).fetchall()
        ]
        assert set(enrolled) == {a["id"], b["id"], c["id"]}

    # Reordered targets with the SAME request_id MUST return 409 request_conflict!
    reordered_text = "@Beta @Alpha @Gamma review together"
    g2 = reordered_text.index("@Gamma")
    r_bad = admin_c.post(
        "/api/tasks",
        json={
            "text": reordered_text,
            "request_id": "c26-mixed-1",
            "agent_id": c["id"],
            "mention_tokens": [
                {"start": g2, "end": g2 + len("@Gamma"), "agent_id": c["id"], "text": "@Gamma"}
            ],
        },
    )
    assert r_bad.status_code == 409 and r_bad.json()["error"] == "request_conflict"
    assert admin_c.get(f"/api/threads/{tid}").status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["parallel", "sequential"])
@pytest.mark.parametrize("wait", [True, False])
async def test_peer_return_policy(pg_dsn: str, mode: str, wait: bool) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    parent = _create_agent(client, "Architect")
    peer = _create_agent(client, "Security Reviewer")
    other = _create_agent(client, "Perf Reviewer")
    task = client.post(
        "/api/tasks",
        json={
            "text": "PUBLIC-01",
            "request_id": uid(),
            "agent_id": parent["id"],
        },
    ).json()
    for agent in (peer, other):
        assert client.post(
            f"/api/threads/{task['thread_id']}/agents", json={"agent_id": agent["id"]}
        ).is_success
    seen: list[dict[str, Any]] = []

    def respond(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body)
        if len(seen) == 1:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {
                        "handles": ["security-reviewer", peer["id"], "perf-reviewer"],
                        "prompt": "Audit",
                        "mode": mode,
                        "wait": wait,
                    },
                    "consult",
                )
            )
        return _reply({"content": f"receipt-{len(seen)}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        with store.connection() as db:
            states = db.execute("SELECT state FROM runs ORDER BY seq").fetchall()
        assert states[0]["state"] == ("awaiting_children" if wait else "completed")
        assert len(states) == (3 if mode == "parallel" else 2)
        for _ in range(2 + int(wait)):
            assert await worker.once()
        assert not await worker.once()
    assert len(seen) == 4
    msg = next(m for m in seen[3 if wait else 1]["messages"] if m.get("tool_call_id") == "consult")
    data, _ = json.JSONDecoder().raw_decode(msg["content"])
    if wait:
        assert [r["answer"] for r in data["results"]] == ["receipt-2", "receipt-3"]
        assert [r["agent_id"] for r in data["results"]] == [peer["id"], other["id"]]
        assert "PUBLIC-01" in json.dumps(seen[1]["messages"])
        trace = client.get(f"/api/threads/{task['thread_id']}/traces").json()["runs"]
        caller = next(r for r in trace if r["state"] == "continued")
        successor = next(r for r in trace if r.get("peer_resume"))
        assert caller["continuation"] == successor["run_id"]
        assert successor["origin_run_id"] == caller["run_id"] == successor["resumed_from_run"]
        assert caller["peer_calls"][0]["call_id"] == "consult"
        assert "receipt-2" not in json.dumps(caller["peer_calls"])
        assert {r["run_id"] for r in caller["peer_calls"][0]["items"]} == {
            r["run_id"] for r in data["results"]
        }
    else:
        assert data["queued_on_finish"] is True


@pytest.mark.asyncio
async def test_peer_rejects_malformed_arguments(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    peer = _create_agent(client, "Peer")
    task = client.post(
        "/api/tasks", json={"text": "Hi", "request_id": uid(), "agent_id": "general"}
    ).json()
    client.post(f"/api/threads/{task['thread_id']}/agents", json={"agent_id": peer["id"]})
    invalid = [
        {"wait": "false"},
        {"extra": 1},
        {"prompt": None},
        {"handles": []},
        {"handles": [None]},
        {"wait": None},
        {"wait": 1},
        {"handles": ["peer"] * 11},
        {"handles": "peer"},
        {"mode": "bogus"},
        {"prompt": " "},
        {"prompt": "x" * 4001},
    ]
    seen = []

    def respond(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if seen:
            seen[-1] = body["messages"][-1]
        if len(seen) == len(invalid):
            return _reply({"content": "Done"})
        args = {"handles": ["peer"], "prompt": "Review", **invalid[len(seen)]}
        seen.append(None)
        return _reply(_tool_call("mention_agent", args))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
    assert all(m and "invalid_input" in str(m) for m in seen), seen
    assert store.claim() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action", ["early", "late", "remove", "preempt", "cycle", "failed", "paused"]
)
async def test_peer_barrier_lifecycle(pg_dsn: str, action: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    arch = _create_agent(client, "Architect")
    peer = _create_agent(client, "Reviewer")
    task = client.post(
        "/api/tasks", json={"text": "PUBLIC-15", "agent_id": arch["id"], "request_id": uid()}
    ).json()
    url = f"/api/threads/{task['thread_id']}"
    client.post(url + "/agents", json={"agent_id": peer["id"]})
    seen = []

    def respond(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body)
        if len(seen) == 1:
            msg = _tool_call(
                "mention_agent",
                {"handles": ["reviewer"], "prompt": "review", "wait": True},
                "peer1",
            )
            if action in ("early", "late"):
                msg["tool_calls"] += _tool_call("ask_user", {"text": "City?"}, "city")["tool_calls"]
            return _reply(msg)
        if action == "paused" and len(seen) == 2:
            return _reply(_tool_call("ask_user", {"text": "City?"}))
        if action == "cycle" and len(seen) == 2:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {"handles": ["architect"], "prompt": "loop", "wait": True},
                    "loop",
                )
            )
        return _reply({"content": "OK"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        if action in ("early", "late"):
            if action == "late":
                assert await worker.once()
            q = client.get(url).json()["pending_questions"]
            assert len(q) == 1
            reply = {"question_id": q[0]["question_id"], "text": "Shanghai", "request_id": uid()}
            for _ in range(2):
                assert client.post(url + "/messages", json=reply).status_code == 200
            assert (
                client.post(url + "/messages", json={**reply, "text": "Tokyo"}).status_code == 409
            )
            assert (
                client.post(
                    f"/api/tasks/{task['id']}/rerun", json={"request_id": reply["request_id"]}
                ).status_code
                == 409
            )
            assert not client.get(url).json()["pending_questions"]
            if action == "early":
                assert await worker.once()
            assert len(seen) == 2
        if action in ("remove", "paused"):
            if action == "paused":
                assert await worker.once()
                assert len(client.get(url).json()["pending_questions"]) == 1
            assert client.delete(url + "/agents/" + peer["id"]).is_success
        if action == "preempt":
            assert client.post(
                url + "/messages", json={"text": "@architect new direction", "request_id": uid()}
            ).is_success
        if action == "failed":
            claimed = store.claim()
            assert claimed
            store.finish(claimed, "failed", "model_http_503")
        if action == "cycle":
            assert await worker.once()
            assert await worker.once()
            assert "wait_cycle" in json.dumps(seen[-1]["messages"])
        assert await worker.once()
        assert not await worker.once()
    last = json.dumps(seen[-1]["messages"])
    if action in ("early", "late"):
        assert "Shanghai" in last and "results" in last
    if action == "preempt":
        assert "new direction" in last and "PUBLIC-15" in last
    if action in ("remove", "paused"):
        assert "agent_not_in_thread" in last and not client.get(url).json()["pending_questions"]
    if action == "failed":
        assert "model_http_503" in last
    if action in ("remove", "paused"):
        assert "mention_agent" not in {tool["function"]["name"] for tool in seen[-1]["tools"]}
    assert client.get(url).json()["status"] == ("failed" if action == "failed" else "completed")
    if action == "failed":
        store.rerun({"id": "owner", "ws": "workspace"}, task["id"], uid(), agent_id=peer["id"])
        retry = store.claim()
        assert retry["batch_id"] != claimed["batch_id"]
        store.finish(retry, "completed", "Recovered")
        assert not store.claim()
        with store.connection() as db:
            original = db.execute(
                "SELECT * FROM task_work_items WHERE id=%s", (claimed["work_item_id"],)
            ).fetchone()
            assert original["status"] == "failed" and original["run_id"] == claimed["id"]


async def test_peer_long_origin_releases_early_handoff_once(pg_dsn):
    """PW-16. A staged asynchronous handoff must survive 17 parked segments."""
    from agentos.deep_model import RunBudget

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    architect = _create_agent(client, "Architect")
    review = _create_agent(client, "Review")
    report = _create_agent(client, "Report")
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    task = store.enqueue(owner, "Consult", uid(), agent=architect["id"])
    for agent in [review, report]:
        store.invite_thread_agent(owner, task["thread_id"], agent["id"])
    turns = []

    def respond(req):
        count = len(turns)
        turns.append(json.loads(req.content))
        if count == 0:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {
                        "handles": ["report"],
                        "prompt": "Report afterwards",
                    },
                    "later",
                )
            )
        if count <= 17:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {
                        "handles": ["review"],
                        "prompt": f"Review {count}",
                        "wait": True,
                    },
                    f"review-{count}",
                )
            )
        return _reply({"content": "All done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        for idx in range(17):
            assert await worker.once()
            peer = store.claim()
            assert peer and peer["agent_id"] == review["id"]
            store.finish(peer, "completed", f"Result {idx}")
        expired = store.claim()
        assert expired["peer_resume"]
        budget = RunBudget.from_run(expired, store)
        assert budget.calls_reserved == 18 and budget.input_tokens_settled == 360
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=1 WHERE id=%s", (expired["id"],))
        assert await worker.once()
        reporter = store.claim()
        assert reporter and reporter["agent_id"] == report["id"]
        store.finish(reporter, "completed", "Reported")
        assert not store.claim()
    assert len(turns) == 19
    assert sum(m.get("tool_call_id") == "review-17" for m in turns[-1]["messages"]) == 1


@pytest.mark.parametrize("fault", ["parallel", "sequential", "exhausted", "redirect"])
def test_peer_frozen_outcome_and_recovery(pg_dsn, fault):
    from concurrent.futures import ThreadPoolExecutor

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    parent = store.enqueue(owner, "Review", uid(), agent="general")
    agents = [
        store.save_agent(owner, {"name": name, "instructions": name, "tools": [], "model": ""})
        for name in ["Security", "Perf"]
    ]
    for agent in agents:
        store.invite_thread_agent(owner, parent["thread_id"], agent["id"])
    original = store.claim()
    ref = {"lease": original["lease"], "checkpoint_id": uid()}
    cancel = {"lease": uid(), "checkpoint_id": uid()}
    store.finish(
        original,
        "awaiting_children",
        "",
        checkpoint_ref=ref,
        cancel_checkpoint=cancel,
        peer_calls=[
            {
                "interrupt_id": "join",
                "call_id": "consult",
                "model_turn": "turn",
                "mode": "parallel" if fault in ("parallel", "redirect") else "sequential",
                "agent_ids": [a["id"] for a in agents],
                "prompt": "Review",
            }
        ],
    )
    with store.connection() as db:
        for checkpoint in [ref, cancel]:
            assert store._lease_is_referenced(db, parent["id"], checkpoint["lease"])
    a = store.claim()
    if fault in ("parallel", "redirect"):
        b = store.claim()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(store.finish, peer, "completed", txt)
                for peer, txt in [(a, "SEC"), (b, "PERF" * 10000)]
            ]
            for future in futures:
                future.result()
    elif fault == "exhausted":
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=1, attempts=99 WHERE id=%s", (a["id"],))
    else:
        store.finish(a, "failed", "model_http_503")
        store.rerun(owner, parent["id"], uid(), agent_id=a["agent_id"])
    if fault == "redirect":
        store.enqueue(owner, "@general-agent New direction", uid(), thread=parent["thread_id"])
    run = store.claim()
    assert run and run["agent_id"] == "general"
    if fault == "redirect":
        assert not run["peer_resume"] and run["checkpoint_ref"] == cancel
    else:
        results = run["resume_payload"]["join"]["results"]
        assert [r["agent_id"] for r in results] == [a["id"] for a in agents]
        if fault == "parallel":
            assert results[0]["answer"] == "SEC" and results[1]["truncated"]
            assert len(results[1]["answer"]) <= 6000
        else:
            assert results[0]["status"] == "failed"
            assert results[1]["error_code"] == "dependency_failed" and "run_id" not in results[1]
    store.finish(run, "completed", "Finished")
    if fault == "sequential":
        retry = store.claim()
        assert retry["batch_id"] != a["batch_id"]
        store.finish(retry, "completed", "Recovered")
    assert not store.claim()


async def test_peer_two_waits_and_member_files_survive_restart(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    caller, *others = [_create_agent(client, name) for name in ("Architect", "Security", "Perf")]
    task = client.post(
        "/api/tasks", json={"agent_id": caller["id"], "text": "Plan", "request_id": uid()}
    ).json()
    thread = task["thread_id"]
    endpoint = f"/api/threads/{thread}"
    for agent in others:
        client.post(endpoint + "/agents", json={"agent_id": agent["id"]}).raise_for_status()
    observed = []

    def respond(req):
        observed.append(json.loads(req.content))
        if len(observed) == 1:
            message = _tool_call("ask_user", {"text": "Which city?"}, "city")
            for target in ("security", "perf"):
                message["tool_calls"] += _tool_call(
                    "mention_agent", {"handles": [target], "prompt": "Check", "wait": True}, target
                )["tool_calls"]
            return _reply(message)
        return _reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
        (question,) = client.get(endpoint).json()["pending_questions"]
        files = [
            client.post(
                "/api/uploads",
                params={"name": f"{name}.txt", "thread_id": thread},
                content=b"BODY-06",
                headers={"Content-Type": "text/plain"},
            )
            .raise_for_status()
            .json()["id"]
            for name in ["city-b", "city-a"]
        ]
        answer = {
            "question_id": question["question_id"],
            "request_id": uid(),
            "text": "Shanghai",
            "attachment_ids": files,
        }
        assert client.post(endpoint + "/messages", json=answer).status_code == 200
        store.initialize()
        assert client.post(endpoint + "/messages", json=answer).status_code == 200
        assert (
            client.post(
                endpoint + "/messages", json={**answer, "attachment_ids": files[::-1]}
            ).status_code
            == 409
        )
        for attachments in (files, []):
            stale = client.post(
                endpoint + "/messages",
                json={**answer, "request_id": uid(), "attachment_ids": attachments},
            )
            assert stale.status_code == 409
            assert stale.json()["error"] == "stale_question"
        for _ in range(2):
            run = store.claim()
            assert "Shanghai" not in json.dumps(run["peer_updates"])
            store.finish(run, "completed", run["agent_name"] + " result")
        assert await Worker(store, ChatModel(http), None).once()
        assert not store.claim()
    tools = {
        m["tool_call_id"]: m["content"] for m in observed[-1]["messages"] if m["role"] == "tool"
    }
    assert "Security result" in tools["security"] and "Perf result" not in tools["security"]
    assert "Perf result" in tools["perf"] and "Security result" not in tools["perf"]
    assert "Shanghai" in tools["city"] and "BODY-06" not in tools["city"]
    assert tools["city"].index("city-b") < tools["city"].index("city-a")
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM barrier_requests").fetchone()["n"] == 1
        row = db.execute(
            "SELECT run,consumed_by_run FROM messages WHERE text='Shanghai'"
        ).fetchone()
        assert row["run"] == row["consumed_by_run"]
        from agentos.store import model_history

        history = model_history(db, task["id"], 10000, agent_id=caller["id"])
        calls = [
            c
            for msg in history
            if msg["role"] in ("tool", "tool_batch")
            for c in msg.get("results", [msg])
            if c["name"] == "mention_agent"
        ]
        assert [c["id"] for c in calls] == ["security", "perf"]
        assert all("BODY-06" not in c["text"] for c in calls)


async def test_helper_cannot_coordinate_peers_or_acquire_their_scope(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    agent = _create_agent(client, "Architect", capability_groups=["collaboration", "files_read"])
    peer = _create_agent(client, "Security")
    task = client.post(
        "/api/tasks", json={"agent_id": agent["id"], "text": "Check", "request_id": uid()}
    ).json()
    url = f"/api/threads/{task['thread_id']}"
    client.post(url + "/agents", json={"agent_id": peer["id"]}).raise_for_status()
    offers = []

    def respond(req):
        body = json.loads(req.content)
        offers.append({t["function"]["name"] for t in body.get("tools", [])})
        if len(offers) == 1:
            return _reply(
                _tool_call("task", {"subagent_type": "general-purpose", "description": "Check"})
            )
        if len(offers) == 3:
            return _reply(_tool_call("task", {"subagent_type": "security", "description": "Check"}))
        return _reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    assert len(offers) == 4
    assert {"mention_agent", "task"} <= offers[0]
    assert "read_file" in offers[1] and not {"mention_agent", "task", "write_file"} & offers[1]
    assert offers[2] == offers[3] == offers[0]
    assert len(client.get(url).json()["execution_log"]) == 1
    assert not store.claim()


async def test_peer_hops_are_spent_only_on_dispatch(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_TEAM_MAX_HOPS", "3")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    agents = [
        _create_agent(client, name) for name in ("Alpha", "Bravo", "Charlie", "Delta", "Echo")
    ]
    task = client.post(
        "/api/tasks", json={"agent_id": agents[0]["id"], "text": "Check", "request_id": uid()}
    ).json()
    url = f"/api/threads/{task['thread_id']}"
    for peer in agents[1:]:
        client.post(url + "/agents", json={"agent_id": peer["id"]}).raise_for_status()
    seen = []

    def respond(req):
        index = len(seen)
        seen.append(json.loads(req.content)["messages"])
        if index < 4:
            return _reply(
                _tool_call(
                    "mention_agent",
                    {
                        "handles": [agents[index + 1]["id"]],
                        "prompt": "Next",
                        "wait": True,
                    },
                    f"go-{index}",
                )
            )
        return _reply({"content": "Reviewed"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        for _ in range(7):
            assert await worker.once()
        assert not await worker.once()
    assert "hop_limit_reached" in json.dumps(seen[4])
    traces = client.get(url + "/traces").json()["runs"]
    assert [r["hop_index"] for r in traces] == [0, 1, 2, 3, 2, 1, 0]
    assert all(r["agent_id"] != agents[-1]["id"] for r in traces)


@pytest.mark.parametrize("action", ["rename", "consent", "decline", "before_park", "late_question"])
def test_peer_controls_and_preemption_are_atomic(pg_dsn, action):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    caller = _create_agent(client, "Architect")
    peer = _create_agent(client, "Reviewer")
    task = client.post(
        "/api/tasks", json={"agent_id": caller["id"], "text": "Plan", "request_id": uid()}
    ).json()
    url = f"/api/threads/{task['thread_id']}"
    client.post(url + "/agents", json={"agent_id": peer["id"]}).raise_for_status()
    user = {"id": "owner", "username": "owner", "ws": "workspace"}
    run = store.claim()
    q = {"question_id": uid(), "interrupt_id": "human", "text": "Confirm?"}
    if action == "rename":
        q.update(
            kind="rename_thread", proposed_title="Callback plan", title_revision=0, owner="owner"
        )
    if action in ("consent", "decline"):
        service = (
            client.post(
                "/api/mcp/servers",
                json={"name": "Account", "url": "https://example.org/mcp", "auth": "bearer"},
            )
            .raise_for_status()
            .json()
        )
        q.update(mcp_server=service["id"])
    if action == "before_park":
        client.post(
            url + "/messages", json={"text": "@architect New direction", "request_id": uid()}
        ).raise_for_status()
    store.finish(
        run,
        "awaiting_children",
        "Confirm?",
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": uid()},
        cancel_checkpoint={"lease": uid(), "checkpoint_id": uid()},
        pending_questions=[q],
        interrupt_id="human",
        peer_calls=[
            {
                "call_id": "audit",
                "interrupt_id": "wait",
                "model_turn": "turn",
                "mode": "parallel",
                "agent_ids": [peer["id"]],
                "prompt": "Check",
            }
        ],
    )
    if action == "before_park":
        assert not client.get(url).json()["pending_questions"]
        with store.connection() as db:
            assert not db.execute("SELECT id FROM task_work_items").fetchall()
            assert (
                db.execute("SELECT state FROM runs WHERE id=%s", (run["id"],)).fetchone()["state"]
                == "cancelled"
            )
        return
    review = store.claim()
    assert review["agent_id"] == peer["id"]
    if action == "late_question":
        client.post(
            url + "/messages", json={"text": "@architect New direction", "request_id": uid()}
        ).raise_for_status()
        store.finish(
            review,
            "waiting",
            "Late?",
            checkpoint_ref={"lease": review["lease"], "checkpoint_id": uid()},
            cancel_checkpoint={"lease": uid(), "checkpoint_id": uid()},
            interrupt_id="late",
            pending_questions=[{"question_id": uid(), "interrupt_id": "late", "text": "Late?"}],
        )
        assert not client.get(url).json()["pending_questions"]
        return
    if action == "rename":
        payload = {"decision": "confirm", "question_id": q["question_id"], "request_id": uid()}
        for _ in range(2):
            client.post(url + "/rename-confirmation", json=payload).raise_for_status()
        assert client.get(url).json()["title"] == "Callback plan"
        assert (
            client.post(
                url + "/messages", json={"text": "no", "request_id": payload["request_id"]}
            ).status_code
            == 409
        )
    else:
        assert (
            client.post(
                url + "/messages",
                json={"text": "OK", "question_id": q["question_id"], "request_id": uid()},
            ).status_code
            == 403
        )
        consent = "Connection declined" if action == "decline" else "Connection authorized"
        request = uid()
        for _ in range(2):
            store.enqueue(
                user,
                consent,
                request,
                thread=task["thread_id"],
                question=q["question_id"],
                consent=True,
            )
    assert not client.get(url).json()["pending_questions"]
    assert not store.claim()
    store.finish(review, "completed", "SEC")
    resumed = store.claim()
    assert set(resumed["resume_payload"]) == {"wait", "human"}
    if action == "rename":
        assert resumed["resume_payload"]["human"]["confirmed"]
    else:
        assert resumed["resume_payload"]["human"] == consent
        assert bool(resumed.get("declined_mcp_server")) == (action == "decline")


@pytest.mark.parametrize("phase", ["park", "transfer"])
async def test_peer_private_sibling_write_survives_first_turn_cancellation(pg_dsn, phase):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    caller = _create_agent(client, "Architect")
    peer = _create_agent(client, "Reviewer")
    task = client.post(
        "/api/tasks",
        json={
            "agent_id": caller["id"],
            "text": "PUBLIC-15",
            "request_id": uid(),
        },
    ).json()
    url = f"/api/threads/{task['thread_id']}"
    client.post(url + "/agents", json={"agent_id": peer["id"]}).raise_for_status()
    observed = []

    def respond(req):
        observed.append(json.loads(req.content)["messages"])
        if len(observed) == 1:
            message = _tool_call(
                "write_file", {"file_path": "/plan.txt", "content": "FIRST-32"}, "write"
            )
            message["tool_calls"] += _tool_call(
                "mention_agent",
                {
                    "handles": ["reviewer"],
                    "prompt": "Check",
                    "wait": True,
                },
                "consult",
            )["tool_calls"]
            return _reply(message)
        if len(observed) == 2:
            return _reply(_tool_call("read_file", {"file_path": "/plan.txt"}, "read"))
        return _reply({"content": "Recovered"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        if phase == "transfer":
            store.finish(store.claim(), "completed", "Old response")
        client.post(
            url + "/messages", json={"text": "@architect New direction", "request_id": uid()}
        ).raise_for_status()
        assert await worker.once()
        assert not store.claim()
    assert len(observed) == 3
    assert sum(m.get("tool_call_id") == "consult" for m in observed[1]) == 1
    assert sum("New direction" in str(m) for m in observed[1]) == 1
    assert "FIRST-32" in next(m["content"] for m in observed[2] if m.get("tool_call_id") == "read")



@pytest.mark.parametrize("wait", [True, False])
@pytest.mark.parametrize("reinvite", [True, False])
async def test_removed_caller_blocks_late_mentions(pg_dsn, wait, reinvite):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    caller, reviewer, perf = [_create_agent(client, n) for n in ("Architect", "Review", "Perf")]
    task = client.post(
        "/api/tasks", json={"agent_id": caller["id"], "text": "Review", "request_id": uid()}
    ).json()
    roster = f"/api/threads/{task['thread_id']}/agents"
    for agent in (reviewer, perf):
        client.post(roster, json={"agent_id": agent["id"]}).raise_for_status()
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return _reply(_tool_call(
                "mention_agent", {"handles": ["review"], "prompt": "Check", "wait": True}
            ))
        if len(calls) == 2:
            client.delete(roster + "/" + caller["id"]).raise_for_status()
            if reinvite:
                client.post(roster, json={"agent_id": caller["id"]}).raise_for_status()
            return _reply(_tool_call(
                "mention_agent", {"handles": ["perf"], "prompt": "Obsolete", "wait": wait}
            ))
        return _reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        for _ in range(6):
            if not await worker.once():
                break
    with store.connection() as db:
        states = db.execute("SELECT agent_id,state FROM runs ORDER BY seq").fetchall()
        assert states[0]["state"] == "cancelled"
        assert not [r for r in states if r["agent_id"] == perf["id"]]
        assert states[1]["state"] == ("cancelled" if wait else "completed")
        assert not db.execute("SELECT 1 FROM peer_barriers WHERE status='open'").fetchone()
    assert len(calls) == (2 if wait else 3)


async def test_peer_attachment_matches_history_once(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")
    parent, review, perf, observer = [
        _create_agent(client, n) for n in ("Architect", "Review", "Perf", "Observer")
    ]
    task = client.post(
        "/api/tasks", json={"agent_id": parent["id"], "text": "Ready", "request_id": uid()}
    ).json()
    endpoint = f"/api/threads/{task['thread_id']}"
    for agent in (review, perf):
        client.post(endpoint + "/agents", json={"agent_id": agent["id"]}).raise_for_status()
    seen = []

    def send(text, **extra):
        client.post(endpoint + "/messages", json={"text": text, "request_id": uid(), **extra}).raise_for_status()

    def respond(request):
        index = len(seen)
        seen.append(json.loads(request.content)["messages"])
        if index == 2:
            return _reply(_tool_call(
                "mention_agent",
                {"wait": True, "mode": "parallel", "handles": ["review", "perf"], "prompt": "Consult"},
            ))
        if index in (3, 5, 8):
            return _reply(_tool_call("search_history", {"query": "PUBLIC-06"}, f"search-{index}"))
        return _reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        send("@perf Say ready.")
        assert await worker.once()
        file_id = client.post(
            "/api/uploads",
            params={"name": "review06.txt", "thread_id": task["thread_id"]},
            content=b"BODY-06",
            headers={"Content-Type": "text/plain"},
        ).raise_for_status().json()["id"]
        send("@architect Review PUBLIC-06.", attachment_ids=[file_id])
        for _ in range(4):
            assert await worker.once()
        assert not await worker.once()
        client.post(endpoint + "/agents", json={"agent_id": observer["id"]}).raise_for_status()
        send("@observer Inspect the original request.")
        assert await worker.once()
    for index in (3, 5, 8):
        prompt = json.dumps([m for m in seen[index] if m["role"] == "user"])
        assert prompt.count("PUBLIC-06") == prompt.count("review06.txt") == 1
        reply = next(m for m in seen[index+1] if m.get("tool_call_id") == f"search-{index}")
        result = json.JSONDecoder().raw_decode(reply["content"])[0]
        (match,) = result["matches"]
        assert match["speaker"] == "owner"
        (attachment,) = match["attachments"]
        assert attachment["id"] == file_id and attachment["display_name"] == "review06.txt"
        assert "BODY-06" not in prompt + reply["content"]


async def test_coordinated_stage_plan_subset_delegation_context_and_parallel_fallback(
    pg_dsn: str,
) -> None:
    """ND-07: Coordinated stage_plan subset delegation with mention_agent(wait=true), can_mention_peers gating, recent thread context, and parallel error fallback."""
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    client = _login_client(store, "owner")

    arch = _create_agent(client, "Architect", "Lead design coordinator.")
    sec = _create_agent(client, "Security Reviewer", "Audit security.")
    perf = _create_agent(client, "Perf Reviewer", "Audit latency.")
    synth = _create_agent(client, "Stage Synth", "Synthesize outcomes.")
    critic = _create_agent(
        client,
        "Zero-Tool Critic",
        "Plain-text critique only.",
        capability_groups=[],
    )

    # Seed thread with > 5 prior turns + a progress update to verify bounded recent_messages (<= 5, <= 240 chars, public non-progress only)
    task = client.post(
        "/api/tasks",
        json={"agent_id": arch["id"], "text": "TURN-0-OLD-SHOULD-DROP", "request_id": uid()},
    ).json()
    tid = task["thread_id"]
    for peer in (sec, perf, synth, critic):
        client.post(f"/api/threads/{tid}/agents", json={"agent_id": peer["id"]}).raise_for_status()

    r_init = store.claim()
    assert r_init is not None
    store.finish(r_init, "completed", "REPLY-0-OLD-SHOULD-DROP")

    for turn_i in range(1, 4):
        client.post(
            f"/api/threads/{tid}/messages",
            json={
                "text": f"USER-CTX-{turn_i} " + ("X" * 300 if turn_i == 3 else "short"),
                "request_id": uid(),
            },
        ).raise_for_status()
        r_t = store.claim()
        assert r_t is not None
        if r_t.get("candidates"):
            cand_arch = next(c for c in r_t["candidates"] if c["id"] == arch["id"])
            assert store.bind_route(r_t, cand_arch)
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO messages (task, run, role, text, speaker_agent, visibility_scope, kind)
                   VALUES (%s, %s, 'assistant', %s, %s, 'public', 'progress')""",
                (task["id"], r_t["id"], f"PROGRESS-SHOULD-NOT-APPEAR-{turn_i}", arch["id"]),
            )
        store.finish(r_t, "completed", f"AGENT-CTX-{turn_i}")

    # 1. Lead with can_mention_peers=True (@architect) asked to consult @security-reviewer & @perf-reviewer and summarize:
    #    Planner emits structured subset [["architect"]]; omitted items marked cancelled ('delegated_to_lead');
    #    @security-reviewer and @perf-reviewer each run STRICTLY ONCE via mention_agent(wait=true)!
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": (
                "@architect Draft a plan in /shared/plan.md, ask @security-reviewer and "
                "@perf-reviewer to review it, and summarize the final design."
            ),
            "request_id": "nd07-lead-subset",
        },
    ).raise_for_status()

    seen_plan_payloads: list[dict[str, Any]] = []
    agent_exec_counts: dict[str, int] = {"arch": 0, "sec": 0, "perf": 0, "critic": 0, "synth": 0}
    arch_turn = 0

    def subset_transport(req: httpx.Request) -> httpx.Response:
        nonlocal arch_turn
        body = json.loads(req.content)
        sys_prompt = str(body["messages"][0]["content"])
        if "execution stages" in sys_prompt.lower():
            assert '[["agent_a"], ["agent_b"]]' in sys_prompt
            assert body.get("tools"), "Expected function_calling structured output tools on plan_stages"
            fn_name = body["tools"][0]["function"]["name"]
            user_payload = json.loads(body["messages"][-1]["content"])
            seen_plan_payloads.append(user_payload)
            return _reply(
                _tool_call(fn_name, {"stages": [[arch["id"]]]}, "sp-call-1")
            )
        if "Lead design coordinator." in sys_prompt:
            arch_turn += 1
            agent_exec_counts["arch"] += 1
            if arch_turn == 1:
                return _reply(
                    _tool_call(
                        "mention_agent",
                        {
                            "handles": ["security-reviewer", "perf-reviewer"],
                            "prompt": "Review the draft plan.",
                            "mode": "parallel",
                            "wait": True,
                        },
                        "consult-peers-1",
                    )
                )
            return _reply({"content": "Architect final synthesized summary."})
        if "Audit security." in sys_prompt:
            agent_exec_counts["sec"] += 1
            return _reply({"content": "Security LGTM."})
        if "Audit latency." in sys_prompt:
            agent_exec_counts["perf"] += 1
            return _reply({"content": "Perf LGTM."})
        return _reply({"content": "Other reply."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(subset_transport)) as http:
        worker = Worker(store, ChatModel(http), None)
        # 1) stage_plan -> 2) arch pauses on mention_agent(wait=true) -> 3) sec -> 4) perf -> 5) arch resumes & finishes
        for _ in range(5):
            assert await worker.once() is True
        # Zero duplicate Stage-1 runs queued after Architect finishes!
        assert await worker.once() is False

    assert len(seen_plan_payloads) == 1
    sp_payload = seen_plan_payloads[0]
    by_tid = {t["id"]: t for t in sp_payload["targets"]}
    assert set(by_tid) == {arch["id"], sec["id"], perf["id"]}
    assert by_tid[arch["id"]]["can_mention_peers"] is True
    assert by_tid[sec["id"]]["can_mention_peers"] is True
    assert by_tid[perf["id"]]["can_mention_peers"] is True

    # Verify bounded recent_messages (<= 5, chronological, <= 240 chars, zero progress messages, oldest turn dropped)
    recent_msgs = sp_payload["recent_messages"]
    assert len(recent_msgs) == 5
    recent_dump = json.dumps(recent_msgs, ensure_ascii=False)
    assert "PROGRESS-SHOULD-NOT-APPEAR" not in recent_dump
    assert "TURN-0-OLD-SHOULD-DROP" not in recent_dump
    assert "REPLY-0-OLD-SHOULD-DROP" not in recent_dump
    assert "AGENT-CTX-1" in recent_msgs[0]["excerpt"]
    assert "AGENT-CTX-3" in recent_msgs[-1]["excerpt"]
    assert all(len(m["excerpt"]) <= 240 for m in recent_msgs)
    assert all(m.get("speaker") for m in recent_msgs)

    # Verify security-reviewer and perf-reviewer each ran STRICTLY ONCE!
    assert agent_exec_counts["sec"] == 1
    assert agent_exec_counts["perf"] == 1
    assert agent_exec_counts["arch"] == 2  # initial turn + post-barrier resume turn

    with store.connection() as db:
        delegated_rows = db.execute(
            """SELECT assignee_agent, status, cancel_reason
               FROM task_work_items
               WHERE task = %s AND prompt LIKE '%%Draft a plan in /shared/plan.md%%'
               ORDER BY ordinal ASC, assignee_agent ASC""",
            (task["id"],),
        ).fetchall()
        status_by_agent = {
            r["assignee_agent"]: (r["status"], r["cancel_reason"]) for r in delegated_rows
        }
        assert status_by_agent[arch["id"]] == ("completed", None)
        assert status_by_agent[sec["id"]] == ("cancelled", "delegated_to_lead")
        assert status_by_agent[perf["id"]] == ("cancelled", "delegated_to_lead")

        # Verify router chat trace_span has agentos.stage_plan.stages == [[arch["id"]]]
        sp_span = db.execute(
            """SELECT attributes FROM trace_spans
               WHERE task = %s AND operation = 'chat' AND stage = 'router'
               ORDER BY started_at DESC LIMIT 1""",
            (task["id"],),
        ).fetchone()
        assert sp_span is not None
        assert sp_span["attributes"]["agentos.stage_plan.stages"] == [[arch["id"]]]

    # 1b. Verify 2-stage subset plan [["architect"], ["stage-synth"]] (omitting security-reviewer as delegated_to_lead)
    #     advances cleanly to Stage 1 without delegated_to_lead blocking Store.finish Step 6!
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "@architect @security-reviewer @stage-synth Two-stage subset check",
            "request_id": "nd07-two-stage-subset",
        },
    ).raise_for_status()
    plan_2s = store.claim()
    assert plan_2s is not None and plan_2s["mode"] == "stage_plan"
    assert store.publish_stage_plan(plan_2s, [[arch["id"]], [synth["id"]]]) is True
    r_arch_2s = store.claim()
    assert r_arch_2s is not None and r_arch_2s["agent_id"] == arch["id"]
    assert store.claim() is None
    store.finish(r_arch_2s, "completed", "Architect Stage 0 done.")
    r_synth_2s = store.claim()
    assert r_synth_2s is not None and r_synth_2s["agent_id"] == synth["id"]
    store.finish(r_synth_2s, "completed", "Synth Stage 1 done.")
    assert store.claim() is None

    # 2. Lead with can_mention_peers=False (@zero-tool-critic):
    #    (a) Verify can_mention_peers=False is passed in targets and ordered stages [["critic"], ["sec"]] run sequentially;
    #    (b) Verify if planner tries to omit @security-reviewer with ONLY @zero-tool-critic scheduled, publish_stage_plan
    #        rejects the invalid subset (never stranding @security-reviewer!) and falls back in parallel!
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "@zero-tool-critic Critique first, then @security-reviewer audit",
            "request_id": "nd07-noncollab-seq",
        },
    ).raise_for_status()
    noncollab_payloads: list[dict[str, Any]] = []

    def noncollab_seq_transport(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        sys_prompt = str(body["messages"][0]["content"])
        if "execution stages" in sys_prompt.lower():
            fn_name = body["tools"][0]["function"]["name"]
            user_payload = json.loads(body["messages"][-1]["content"])
            noncollab_payloads.append(user_payload)
            return _reply(_tool_call(fn_name, {"stages": [[critic["id"]], [sec["id"]]]}, "sp-nc-1"))
        return _reply({"content": "Sequential peer finished."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(noncollab_seq_transport)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once() is True  # stage_plan
        r_c0 = store.claim()
        assert r_c0 is not None and r_c0["agent_id"] == critic["id"]
        assert store.claim() is None  # Stage 1 gated until Stage 0 completes!
        store.finish(r_c0, "completed", "Critic Stage 0 done.")
        r_s1 = store.claim()
        assert r_s1 is not None and r_s1["agent_id"] == sec["id"]
        store.finish(r_s1, "completed", "Security Stage 1 done.")

    nc_by_id = {t["id"]: t for t in noncollab_payloads[0]["targets"]}
    assert nc_by_id[critic["id"]]["can_mention_peers"] is False
    assert nc_by_id[sec["id"]]["can_mention_peers"] is True

    # Also verify ND-08: an Agent with `files_read` + `conversation` (omitting `collaboration`)
    # receives file/conversation/core tools (14 tools) in a multi-Agent thread, has `can_mention_peers=False`,
    # and offers NEITHER `task` NOR `mention_agent` to the model!
    ro_rev = client.post(
        "/api/agents",
        json={
            "name": "Read-Only Reviewer",
            "instructions": "Review read-only without collaboration.",
            "capability_groups": ["files_read", "conversation"],
            "tools": [],
        },
    ).raise_for_status().json()
    assert ro_rev["capability_groups"] == ["files_read", "conversation"]
    assert "task" not in ro_rev["system_tools"]
    assert "write_todos" in ro_rev["system_tools"]
    client.post(f"/api/threads/{tid}/agents", json={"agent_id": ro_rev["id"]}).raise_for_status()
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "@read-only-reviewer Inspect files without collaboration",
            "request_id": "nd08-ro-reviewer-check",
        },
    ).raise_for_status()
    ro_exposed: list[set[str]] = []

    def ro_transport(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        ro_exposed.append({t["function"]["name"] for t in (body.get("tools") or ())})
        return _reply({"content": "Read-only review done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ro_transport)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True
    assert len(ro_exposed) == 1
    assert {"read_file", "ask_user", "write_todos"} <= ro_exposed[0]
    assert "task" not in ro_exposed[0]
    assert "mention_agent" not in ro_exposed[0]

    # (b) Reject invalid subset [["zero-tool-critic"]] so @security-reviewer is NEVER stranded!
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "@zero-tool-critic @security-reviewer Attempt invalid subset",
            "request_id": "nd07-noncollab-reject-subset",
        },
    ).raise_for_status()
    plan_bad_sub = store.claim()
    assert plan_bad_sub is not None and plan_bad_sub["mode"] == "stage_plan"
    assert store.publish_stage_plan(plan_bad_sub, [[critic["id"]]]) is True
    with store.connection() as db:
        bad_sub_wis = db.execute(
            """SELECT stage_index, assignee_agent, status, cancel_reason
               FROM task_work_items
               WHERE batch_id = %s
               ORDER BY ordinal ASC""",
            (plan_bad_sub["id"],),
        ).fetchall()
        assert [
            (w["stage_index"], w["assignee_agent"], w["status"], w["cancel_reason"])
            for w in bad_sub_wis
        ] == [
            (0, critic["id"], "queued", None),
            (0, sec["id"], "queued", None),
        ]
    store.finish(store.claim(), "completed", "Critic parallel fallback done.")
    store.finish(store.claim(), "completed", "Security parallel fallback done.")

    # 3. Planner HTTP 503 failure -> single parallel stage [ordered_agents] fallback!
    client.post(
        f"/api/threads/{tid}/messages",
        json={
            "text": "@security-reviewer @perf-reviewer Audit concurrently on planner 503",
            "request_id": "nd07-planner-503-parallel",
        },
    ).raise_for_status()

    def planner_503(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"Retry-After": "0"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(planner_503)) as http:
        assert await Worker(store, ChatModel(http), None).once() is True

    r_p1 = store.claim()
    r_p2 = store.claim()
    assert r_p1 is not None and r_p2 is not None
    assert {r_p1["agent_id"], r_p2["agent_id"]} == {sec["id"], perf["id"]}
    assert r_p1["stage_index"] == 0 and r_p2["stage_index"] == 0
    store.finish(r_p1, "completed", "Peer 1 ok.")
    store.finish(r_p2, "completed", "Peer 2 ok.")


@pytest.mark.parametrize("failure", [RuntimeError(), AssertionError(), FatalRunError("timeout")])
async def test_planner_failure_always_publishes_parallel_stage(failure):
    from unittest.mock import AsyncMock, Mock

    store = Mock()
    model = Mock(plan_stages=AsyncMock(side_effect=failure))
    run = {"mode": "stage_plan", "input": "Review", "stage_plan_targets": [{"id": "a"}, {"id": "b"}]}
    await Worker(store, model, None).execute(run)
    store.publish_stage_plan.assert_called_once_with(
        run, [["a", "b"]], fallback_reason="parallel_error_fallback"
    )
