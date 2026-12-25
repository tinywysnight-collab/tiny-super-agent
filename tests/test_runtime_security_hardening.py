"""Regression and security hardening tests for harden-runtime-consistency-and-security (RCS-01..RCS-06)."""

from __future__ import annotations

import asyncio
import io
import json
import sys
import time
import zlib
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage
from langgraph.store.base import PutOp, SearchOp

from agentos import api as api_mod
from agentos import channels, crypto, skills, worker_plugins
from agentos.context_tools import (
    bind_parent_task_call,
    build_send_update_tool,
    build_tool_search_tool,
)
from agentos.db import is_transient_db_error, jsonb
from agentos.deep_model import RunBudget
from agentos.image_generation import build_generate_image_tool
from agentos.mcp_resources import build_mcp_resource_tools
from agentos.redaction import REDACTED, StreamRedactor, redact_value
from agentos.runtime import Worker
from agentos.sandbox_tools import slot_for
from agentos.shared_store import AgentOSPostgresBaseStore
from agentos.store import Problem, Row, Settings, Store, uid
from agentos.tool_lifecycle import (
    ToolLifecycleState,
    bind_tool_lifecycle,
)

# Minimal valid 1x1 PNG for deterministic image generation responses
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def _init_store(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Store, str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key)
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    st = Store(
        Settings(
            database=pg_dsn,
            username="owner",
            password="owner-password-123",
            default_model="glm-5",
        )
    )
    st.initialize()
    return st, key


# ---------------------------------------------------------------------------
# Group 1: Subagent Crash-Takeover Idempotency & Worker Heartbeat Supervision
# ---------------------------------------------------------------------------


@pytest.mark.models
@pytest.mark.asyncio
async def test_subagent_generate_image_deduplicates_across_crash_takeover_and_rejects_bad_model(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    _, owner = st.login("owner", "owner-password-123", None)
    with st.connection(True) as db:
        cid = uid()
        sec = crypto.cipher().encrypt(b"gem-secret-key")
        db.execute(
            "INSERT INTO model_connections (id, ws, current_revision) VALUES (%s, %s, 0)",
            (cid, owner["ws"]),
        )
        rev_row = db.execute(
            """INSERT INTO model_connection_revisions (
                   connection, name, kind, protocol, base_url, model, secret, context_window, input_media
               ) VALUES (%s, 'NanoImg', 'image', 'gemini', 'http://127.0.0.1:18980', 'gemini-2.5-flash-image',
                         %s, 128000, '["image"]'::jsonb)
               RETURNING revision""",
            (cid, sec),
        ).fetchone()
        assert rev_row is not None
        rev_id = int(rev_row["revision"])
        db.execute("UPDATE model_connections SET current_revision = %s WHERE id = %s", (rev_id, cid))
    task = st.enqueue(owner, "Generate icon", "req-img-sub", agent="general")
    claimed = st.claim()
    assert claimed is not None

    upstream_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upstream_calls
        upstream_calls += 1
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"inlineData": {"mimeType": "image/png", "data": _TINY_PNG_B64}}
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 40},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        binding = {
            "revision": rev_id,
            "model": "gemini-2.5-flash-image",
            "connection_id": cid,
            "connection_name": "NanoImg",
            "input_media": ["image"],
        }
        budget = RunBudget()

        # Worker A executes helper `generate_image` under parent (ai_parent_1, call_task_1)
        tool_a = build_generate_image_tool(
            store=st,
            run=claimed,
            http=http_client,
            image_binding=binding,
            budget=budget,
            execution_scope="sub:general-purpose",
            effective_agent_id="general",
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "write_file"),
            primary_input_media=("image",),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        state_a = {
            "messages": [
                AIMessage(
                    content="",
                    id="ai_child_attempt1",
                    tool_calls=[
                        {
                            "id": "call_child_attempt1",
                            "name": "generate_image",
                            "args": {"prompt": "Clean studio desk"},
                        }
                    ],
                )
            ]
        }
        rt_a = ToolRuntime(
            state=state_a,
            context=None,
            config={"configurable": {"thread_id": task["thread_id"]}},
            stream_writer=lambda _: None,
            tool_call_id="call_child_attempt1",
            store=None,
        )
        with bind_parent_task_call("ai_parent_1", "call_task_1"):
            out_a = json.loads(str(await tool_a.coroutine(runtime=rt_a, prompt="Clean studio desk")))  # type: ignore[attr-defined]
        assert upstream_calls == 1

        # Simulate crash takeover: Worker B runs fresh tool instance with newly minted child IDs
        tool_b = build_generate_image_tool(
            store=st,
            run=claimed,
            http=http_client,
            image_binding=binding,
            budget=budget,
            execution_scope="sub:general-purpose",
            effective_agent_id="general",
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "write_file"),
            primary_input_media=("image",),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        state_b = {
            "messages": [
                AIMessage(
                    content="",
                    id="ai_child_attempt2_fresh",
                    tool_calls=[
                        {
                            "id": "call_child_attempt2_fresh",
                            "name": "generate_image",
                            "args": {"prompt": "Clean studio desk"},
                        }
                    ],
                )
            ]
        }
        rt_b = ToolRuntime(
            state=state_b,
            context=None,
            config={"configurable": {"thread_id": task["thread_id"]}},
            stream_writer=lambda _: None,
            tool_call_id="call_child_attempt2_fresh",
            store=None,
        )
        with bind_parent_task_call("ai_parent_1", "call_task_1"):
            out_b = json.loads(str(await tool_b.coroutine(runtime=rt_b, prompt="Clean studio desk")))  # type: ignore[attr-defined]
        assert upstream_calls == 1
        assert out_b["file_id"] == out_a["file_id"]

        # Conflicting prompt at the same parent ordinal fails closed without upstream dispatch
        tool_conflict = build_generate_image_tool(
            store=st,
            run=claimed,
            http=http_client,
            image_binding=binding,
            budget=budget,
            execution_scope="sub:general-purpose",
            effective_agent_id="general",
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "write_file"),
            primary_input_media=("image",),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        with bind_parent_task_call("ai_parent_1", "call_task_1"):
            conflict_res = await tool_conflict.coroutine(runtime=rt_b, prompt="DIFFERENT PROMPT")  # type: ignore[attr-defined]
        assert getattr(conflict_res, "status", None) == "error"
        assert json.loads(str(conflict_res.content))["error"] == "request_conflict"
        assert upstream_calls == 1

        # Unsafe model identifier with URL path traversal / query injection fails pre-dispatch
        bad_tool = build_generate_image_tool(
            store=st,
            run=claimed,
            http=http_client,
            image_binding={**binding, "model": "gemini-2.5/../../v1/admin?key=1"},
            budget=budget,
            execution_scope="main",
            effective_agent_id="general",
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file",),
            primary_input_media=("image",),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        bad_res = await bad_tool.coroutine(runtime=rt_b, prompt="Safe prompt")  # type: ignore[attr-defined]
        assert getattr(bad_res, "status", None) == "error"
        assert json.loads(str(bad_res.content))["error"] == "invalid_image_model"
        assert upstream_calls == 1


@pytest.mark.sandbox
@pytest.mark.unit
def test_subagent_sandbox_slot_anchors_to_parent_task_call() -> None:
    # Attempt 1 in child subgraph with random checkpoint_ns UUID_1 and child AI/call IDs
    with (
        bind_parent_task_call("parent_ai_turn_7", "parent_task_call_3"),
        bind_tool_lifecycle(
            ToolLifecycleState(owning_ai=None, owning_ai_id="child_ai_a1", call_id="child_call_a1")
        ),
    ):
        slot_a1 = slot_for(
            True,
            {"configurable": {"checkpoint_ns": "tools:uuid-attempt-1"}},
            ordinal=1,
        )

    # Attempt 2 after crash takeover has a NEW random checkpoint_ns UUID_2 and NEW child AI/call IDs
    with (
        bind_parent_task_call("parent_ai_turn_7", "parent_task_call_3"),
        bind_tool_lifecycle(
            ToolLifecycleState(owning_ai=None, owning_ai_id="child_ai_b2", call_id="child_call_b2")
        ),
    ):
        slot_b2 = slot_for(
            True,
            {"configurable": {"checkpoint_ns": "tools:uuid-attempt-2"}},
            ordinal=1,
        )

    assert slot_a1 == slot_b2
    assert slot_a1.scope == "helper"
    assert slot_a1.turn == "parent_ai_turn_7"


@pytest.mark.multi_agent
@pytest.mark.asyncio
async def test_interface_error_is_transient_and_heartbeat_exit_cancels_foreground_execute(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert is_transient_db_error(psycopg.InterfaceError("connection already closed")) is True

    st, _ = _init_store(pg_dsn, monkeypatch)
    _, owner = st.login("owner", "owner-password-123", None)
    st.enqueue(owner, "Long running job", "req-hb", agent="general")
    claimed = st.claim()
    assert claimed is not None

    cancelled_event = asyncio.Event()

    class _FaultyWorker(Worker):
        async def heartbeat(self, run: Row) -> None:
            # Simulate lost lease (store.renew -> False)
            await asyncio.sleep(0.05)

        async def execute(self, run: Row) -> None:
            try:
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                cancelled_event.set()
                raise

    w = _FaultyWorker(st, None, None)
    t0 = time.monotonic()
    await w._run_claimed(claimed)
    elapsed = time.monotonic() - t0
    assert cancelled_event.is_set()
    assert elapsed < 2.0


# ---------------------------------------------------------------------------
# Group 2: Store Watermark, Rerun Continuation, Shared Store & Scope Metadata
# ---------------------------------------------------------------------------


@pytest.mark.multi_agent
def test_finish_preserves_input_seq_and_rerun_preserves_continuation_metadata(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    _, owner = st.login("owner", "owner-password-123", None)
    task = st.enqueue(owner, "Initial task", "req-wm-1", agent="general")
    claimed = st.claim()
    assert claimed is not None

    # Seed thread_checkpoints with a higher input_seq watermark (msg2) while run.snapshot_msg_seq is lower (msg1)
    cp_ref = {"thread_id": f"{task['thread_id']}:general", "checkpoint_ns": "", "checkpoint_id": "cp-1", "lease": claimed["lease"]}
    with st.connection(True) as db:
        m1 = db.execute("SELECT MIN(seq) AS s FROM messages WHERE task = %s", (task["id"],)).fetchone()
        assert m1 is not None and m1["s"] is not None
        seq1 = int(m1["s"])
        m2 = db.execute(
            "INSERT INTO messages (task, run, role, text) VALUES (%s, %s, 'assistant', 'peer msg') RETURNING seq",
            (task["id"], claimed["id"]),
        ).fetchone()
        assert m2 is not None
        seq2 = int(m2["seq"])
        assert seq2 > seq1
        db.execute("UPDATE runs SET snapshot_msg_seq = %s WHERE id = %s", (seq1, claimed["id"]))
        db.execute(
            """INSERT INTO thread_checkpoints (task, agent_id, checkpoint_ref, input_seq)
               VALUES (%s, 'general', %s, %s)
               ON CONFLICT (task, agent_id) DO UPDATE SET input_seq = EXCLUDED.input_seq, checkpoint_ref = EXCLUDED.checkpoint_ref""",
            (task["id"], jsonb(cp_ref), seq2),
        )
    claimed["snapshot_msg_seq"] = seq1

    # Finish without passing explicit checkpoint_input_seq -> input_seq MUST stay seq2 (not regress to seq1)
    st.finish(claimed, "completed", "Done!", checkpoint_ref=cp_ref, checkpoint_input_seq=None)
    with st.connection() as db:
        cp_row = db.execute(
            "SELECT input_seq FROM thread_checkpoints WHERE task = %s AND agent_id = 'general'",
            (task["id"],),
        ).fetchone()
    assert cp_row is not None
    assert int(cp_row["input_seq"]) == seq2

    # Now create a rename-confirm continuation run (tests BOTH confirm_thread_rename.resumed_from_run AND rerun preservation)
    task2 = st.enqueue(owner, "Rename flow", "req-rr-1", agent="general")
    run_wait = st.claim()
    assert run_wait is not None
    wait_cp = {"thread_id": f"{task2['thread_id']}:general", "checkpoint_ns": "", "checkpoint_id": "cp-wait-1", "lease": run_wait["lease"]}
    pending_q = [
        {
            "question_id": "q-ren-1",
            "interrupt_id": "int-1",
            "kind": "rename_thread",
            "proposed_title": "Refined Thread Title",
            "title_revision": 0,
            "text": "Rename thread?",
        }
    ]
    st.finish(
        run_wait,
        "waiting",
        "Rename thread?",
        interrupt_id="int-1",
        checkpoint_ref=wait_cp,
        pending_questions=pending_q,
    )
    st.confirm_thread_rename(owner, task2["thread_id"], "q-ren-1", "confirm", "req-rr-ans")
    run_ans = st.claim()
    assert run_ans is not None
    assert run_ans["resumed_from_run"] == run_wait["id"]
    expected_payload = {"int-1": {"confirmed": True, "title": "Refined Thread Title"}}
    assert run_ans.get("resume_payload") == expected_payload
    # Fail run_ans at the same checkpoint before advancing past the interrupt tool node
    st.finish(run_ans, "failed", "model_unavailable", failed_checkpoint_ref=wait_cp)

    st.rerun(owner, task2["id"], "req-rr-2")
    with st.connection() as db:
        rerun_row = db.execute(
            "SELECT mode, resume_payload, question_id, answered_interrupt_id FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
            (task2["id"],),
        ).fetchone()
    assert rerun_row is not None
    assert rerun_row["resume_payload"] == expected_payload
    assert rerun_row["question_id"] == "q-ren-1"
    assert rerun_row["answered_interrupt_id"] == "int-1"


@pytest.mark.tools
@pytest.mark.asyncio
async def test_shared_store_escapes_wildcards_filters_and_send_update_sets_speaker_agent(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    _, owner = st.login("owner", "owner-password-123", None)
    base_store = AgentOSPostgresBaseStore(st)
    await base_store.abatch(
        [
            PutOp(("shared", "team_a"), "doc1", {"tag": "alpha", "text": "hello world"}),
            PutOp(("shared", "team_a", "sub"), "doc2", {"tag": "beta", "text": "notes"}),
            PutOp(("shared", "teamXa"), "doc3", {"tag": "alpha", "text": "wrong namespace"}),
        ]
    )
    # `_` in `team_a` must NOT match `teamXa`, and `filter` must filter by JSON key/value
    res_all = (await base_store.abatch([SearchOp(("shared", "team_a"), filter=None, limit=10, offset=0)]))[0]
    assert isinstance(res_all, list)
    assert {it.key for it in res_all} == {"doc1", "doc2"}

    res_filtered = (
        await base_store.abatch([SearchOp(("shared", "team_a"), filter={"tag": "alpha"}, limit=10, offset=0)])
    )[0]
    assert isinstance(res_filtered, list)
    assert [it.key for it in res_filtered] == ["doc1"]

    # Verify send_update sets speaker_agent = run["agent_id"]
    task = st.enqueue(owner, "Send progress", "req-su-1", agent="general")
    claimed = st.claim()
    assert claimed is not None
    su_tool = build_send_update_tool(
        store=st,
        run=claimed,
        get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
    )
    rt = ToolRuntime(
        state={"messages": [AIMessage(content="", id="ai-su", tool_calls=[{"id": "c-su", "name": "send_update", "args": {"text": "Halfway there"}}])]},
        context=None,
        config={"configurable": {"thread_id": task["thread_id"]}},
        stream_writer=lambda _: None,
        tool_call_id="c-su",
        store=None,
    )
    await su_tool.coroutine(runtime=rt, text="Halfway there")  # type: ignore[attr-defined]
    with st.connection() as db:
        msg_row = db.execute(
            "SELECT speaker_agent FROM messages WHERE run = %s AND kind = 'progress'",
            (claimed["id"],),
        ).fetchone()
    assert msg_row is not None
    assert msg_row["speaker_agent"] == "general"

    # Verify child tool_search and mcp_resources report scope="sub:general-purpose" while preserving /skills/main/
    ts_tool = build_tool_search_tool(
        store=st,
        run=claimed,
        scope_name="main",
        is_child=True,
        allowed_system_tools=("read_file", "tool_search"),
        enabled_external_tools=(),
        plugins={},
        bound_skills=({"name": "demo-skill", "description": "Demo skill"},),
        delegates=(),
    )
    ts_res = json.loads(str(await ts_tool.coroutine(runtime=rt, query="demo")))  # type: ignore[attr-defined]
    assert ts_res["scope"] == "sub:general-purpose"
    skill_matches = [m for m in ts_res["items"] if m.get("kind") == "skill"]
    assert skill_matches[0]["discovery_path"] == "/skills/main/demo-skill/SKILL.md"

    mcp_tools = build_mcp_resource_tools(
        store=st,
        run=claimed,
        scope_name="main",
        is_child=True,
        version_tools=("builtin:mcp_resources:srv1:1",),
        catalog_map={"builtin:mcp_resources:srv1:1": {"server": "srv1", "server_name": "Docs"}},
        budget=RunBudget(),
    )
    assert len(mcp_tools) == 3


# ---------------------------------------------------------------------------
# Group 3: SSRF, GitHub Pagination PAT Guard, OAuth Callbacks & ZIP/Pipe Caps
# ---------------------------------------------------------------------------


@pytest.mark.mcp_channels
@pytest.mark.asyncio
async def test_ssrf_model_url_github_next_link_oauth_callback_and_zip_pipe_bounds(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    st, _ = _init_store(pg_dsn, monkeypatch)
    app = api_mod.create_app(st)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:5184",
        headers={"Origin": "http://127.0.0.1:5184", "X-Workspace-Request": "1"},
    ) as client:
        login_res = await client.post("/api/login", json={"username": "owner", "password": "owner-password-123"})
        assert login_res.status_code == 200

        # 1. Private/link-local HTTPS model URLs rejected while loopback HTTP still works
        r_priv = await client.post(
            "/api/model-connections",
            json={
                "name": "InternalSSRF",
                "base_url": "https://10.244.0.15/v1",
                "model": "qwen",
                "protocol": "openai",
            },
        )
        assert r_priv.status_code == 422
        r_loop = await client.post(
            "/api/model-connections",
            json={
                "name": "LocalRelay",
                "base_url": "http://127.0.0.1:18980/v1",
                "model": "qwen",
                "protocol": "openai",
            },
        )
        assert r_loop.status_code in (200, 201)

        # 2. OAuth MCP callback must have exact path `/api/mcp/callback` without query/extra prefix
        for bad_cb in (
            "http://127.0.0.1:5184/evil/api/mcp/callback",
            "http://127.0.0.1:5184/api/mcp/callback?leak=1",
        ):
            r_cb = await client.post(
                "/api/mcp/servers",
                json={
                    "name": "BadOAuth",
                    "url": "https://mcp.example.com/sse",
                    "auth": "oauth",
                    "client_id": "cid-1",
                    "callback": bad_cb,
                },
            )
            assert r_cb.status_code == 422

    # 3. GitHub Channel pagination refuses cross-origin Link rel="next" before sending PAT
    leaked_headers: list[str] = []
    monkeypatch.setenv("AGENTOS_GITHUB_API_URL", "https://api.github.com")

    def gh_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host != "api.github.com":
            leaked_headers.append(req.headers.get("authorization", ""))
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            headers={"Link": '<https://evil.attacker.invalid/repos/o/r/pulls?page=2>; rel="next"'},
            json=[
                {
                    "number": 1,
                    "title": "PR 1",
                    "body": "hi",
                    "user": {"login": "alice"},
                    "created_at": "2026-12-24T10:00:00Z",
                    "updated_at": "2026-12-24T10:00:00Z",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_client:
        with pytest.raises(channels._TransientPollError):
            await channels._fetch_feed_windowed(
                gh_client,
                "https://api.github.com/repos/o/r/pulls",
                {"Authorization": "Bearer ghp_superSecretPatToken1234567890123456"},
                {"state": "all", "sort": "updated", "direction": "asc", "per_page": 1},
                feed="items",
                id_key="number",
                initial_cursor=1798106400.0,
                now=1798106500.0,
            )
    assert leaked_headers == []

    # 4. Forged ZipInfo.file_size (spoofed small header, >2 MiB expanded payload) rejected in skills.preview
    raw_big = b"# Oversized\n" + (b"A" * (skills.MAX_BYTES + 65536))
    compressed = zlib.compressobj(level=9, wbits=-15)
    deflated = compressed.compress(raw_big) + compressed.flush()
    crc = zlib.crc32(raw_big) & 0xFFFFFFFF

    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        zf.writestr("demo/SKILL.md", "---\nname: demo\ndescription: d\n---\nbody\n")
        zi = ZipInfo("demo/huge.md")
        zi.compress_type = ZIP_DEFLATED
        zf.writestr(zi, raw_big)
    # Tamper central-directory & local-header uncompressed size fields of `demo/huge.md` down to 32 bytes
    forged_bytes = bytearray(buf.getvalue())
    orig_size_le = len(raw_big).to_bytes(4, "little")
    fake_size_le = (32).to_bytes(4, "little")
    assert orig_size_le in forged_bytes
    forged_archive = bytes(forged_bytes).replace(orig_size_le, fake_size_le)
    del deflated, crc
    with pytest.raises(Problem) as zip_exc:
        skills.preview(forged_archive)
    assert zip_exc.value.status == 422

    # 5. Runaway plugin subprocess stdout (>4 MiB) is killed cleanly without OOM
    fake_host = tmp_path / "runaway.py"
    fake_host.write_text("import sys\nsys.stdout.write('X' * (6 * 1024 * 1024))\nsys.stdout.flush()\n")
    monkeypatch.setattr(worker_plugins, "HOST", fake_host)
    with pytest.raises(ValueError, match="output exceeded"):
        await worker_plugins.run_host(Path(sys.executable), {"op": "call"}, timeout=10.0)


# ---------------------------------------------------------------------------
# Group 4: StreamRedactor Overflow, MultiFernet, Multi-Replica Login & Headers
# ---------------------------------------------------------------------------


@pytest.mark.observability
@pytest.mark.asyncio
async def test_stream_redactor_whitespace_overflow_multifernet_login_throttle_and_csp(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. StreamRedactor >512 whitespace padding between sensitive key and quoted secret
    red = StreamRedactor(max_holdback_chars=128)
    chunks = ['{"access_token":', " " * 350, '"myUltraSecretBearer999"', "}"]
    emitted = "".join(red.push(c) for c in chunks) + red.finish()
    assert "myUltraSecretBearer999" not in emitted
    assert REDACTED in emitted

    # 2. DSN password, Proxy-Authorization, URL userinfo, and deep JSON (>4 levels) redaction
    monkeypatch.setenv("AGENTOS_DB", "postgresql://agent_u:dbSuperSecret777@127.0.0.1:5432/agentos_test")
    deep_obj: Any = {"msg": "conn=postgresql://agent_u:dbSuperSecret777@127.0.0.1:5432/agentos_test https://u:urlPass666@host.example/path Proxy-Authorization: Basic cHJveHlTZWNyZXQ="}
    for _ in range(8):
        deep_obj = {"nested": deep_obj}
    scrubbed = json.dumps(redact_value(json.dumps(deep_obj)))
    assert "dbSuperSecret777" not in scrubbed
    assert "urlPass666" not in scrubbed
    assert "cHJveHlTZWNyZXQ=" not in scrubbed

    # 3. MultiFernet key rotation
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", old_key)
    old_token = crypto.cipher().encrypt(b"legacy-api-key")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", f"{new_key},{old_key}")
    assert crypto.cipher().decrypt(old_token) == b"legacy-api-key"
    rotated_token = crypto.cipher().encrypt(b"fresh-api-key")
    assert Fernet(new_key).decrypt(rotated_token) == b"fresh-api-key"

    # 4. Deployed-mode wildcard XFF rejection, cross-replica login throttling & security headers
    st, _ = _init_store(pg_dsn, monkeypatch)
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    app_1 = api_mod.create_app(st)
    app_2 = api_mod.create_app(st)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_1),
            base_url="http://127.0.0.1:5194",
            headers={"Origin": "http://127.0.0.1:5194", "X-Workspace-Request": "1"},
        ) as c1,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_2),
            base_url="http://127.0.0.1:5195",
            headers={"Origin": "http://127.0.0.1:5195", "X-Workspace-Request": "1"},
        ) as c2,
    ):
        root_res = await c1.get("/")
        assert root_res.status_code == 200
        assert "frame-ancestors 'none'" in root_res.headers.get("content-security-policy", "")
        assert root_res.headers.get("x-frame-options") == "DENY"
        assert root_res.headers.get("x-content-type-options") == "nosniff"

        # Alternate failed login attempts across replica 1 and replica 2 with distinct spoofed XFFs
        statuses: list[int] = []
        for idx in range(api_mod.LOGIN_MAX_ACCOUNT_FAILURES + 2):
            target = c1 if idx % 2 == 0 else c2
            r = await target.post(
                "/api/login",
                headers={"X-Forwarded-For": f"203.0.113.{(idx % 200) + 1}"},
                json={"username": "owner", "password": "wrong-password"},
            )
            statuses.append(r.status_code)
        assert 429 in statuses
