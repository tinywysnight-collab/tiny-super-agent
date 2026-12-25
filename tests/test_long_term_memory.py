"""Regression and integration tests for Long-Term Memory and Hybrid Semantic Retrieval (LTM-01..LTM-06)."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from langgraph.store.base import PutOp, SearchOp

from agentos import memory, model_connections
from agentos.api import create_app
from agentos.deep_model import RunBudget
from agentos.shared_store import AgentOSPostgresBaseStore
from agentos.store import Settings, Store


def _make_directional_vec(axis: int, second_axis: int | None = None) -> list[float]:
    vec = [0.0] * memory.EMBEDDING_DIM
    vec[axis % memory.EMBEDDING_DIM] = 1.0
    if second_axis is not None:
        vec[second_axis % memory.EMBEDDING_DIM] = 0.6
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def test_ltm01_schema_idempotence_and_embedding_connection_roles(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()
    # Second initialize_schema() pass MUST succeed idempotently
    st.initialize_schema()
    st.add_member("alice", "pw")

    with TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as client:
        r_login = client.post("/api/login", json={"username": "owner", "password": "pw"})
        assert r_login.status_code == 200

        # 1. Create Chat default, Decision default, and Gemini Chat connection
        r_chat = client.post(
            "/api/model-connections",
            json={
                "name": "Gemini-Helium",
                "kind": "chat",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com",
                "model": "gemini-2.5-flash",
                "api_key": "gem-test-key-1",
                "default": True,
            },
        )
        assert r_chat.status_code == 200, r_chat.text
        chat_id = r_chat.json()["id"]

        r_dec = client.post(
            "/api/model-connections",
            json={
                "name": "Gemini Decision 2",
                "kind": "decision",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com",
                "model": "gemini-decision-2",
                "api_key": "gem-dec-key-1",
                "default": True,
            },
        )
        assert r_dec.status_code == 200, r_dec.text
        dec_id = r_dec.json()["id"]

        # Before explicit embedding connection: auto-reuse picks configured Gemini connection
        with st.connection() as db:
            auto_cfg = model_connections.resolve_embedding(db, "workspace")
        assert auto_cfg is not None
        assert auto_cfg["source"] == "auto_reuse"
        assert auto_cfg["protocol"] == "gemini"
        assert auto_cfg["model"] == "gemini-embedding-001"
        assert auto_cfg["connection_id"] == chat_id

        # 2. Reject anthropic protocol or non-empty input_media on kind="embedding"
        r_bad_proto = client.post(
            "/api/model-connections",
            json={
                "name": "Bad Anthropic Embed",
                "kind": "embedding",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "model": "claude-embed",
                "api_key": "ant-key",
            },
        )
        assert r_bad_proto.status_code == 422

        r_bad_media = client.post(
            "/api/model-connections",
            json={
                "name": "Bad Media Embed",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "text-embedding-3-small",
                "input_media": ["image"],
            },
        )
        assert r_bad_media.status_code == 422

        # 3. Create explicit default kind="embedding" connection independently of chat & decision defaults
        r_emb = client.post(
            "/api/model-connections",
            json={
                "name": "Workspace Embeddings",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "text-embedding-3-small",
                "api_key": "oai-emb-key-1",
                "default": True,
            },
        )
        assert r_emb.status_code == 200, r_emb.text
        emb_id = r_emb.json()["id"]

        models_list = client.get("/api/models").json()
        by_id = {m["id"]: m for m in models_list}
        assert by_id[chat_id]["is_default"] is True
        assert by_id[dec_id]["is_decision_default"] is True
        assert by_id[emb_id]["is_embedding_default"] is True
        assert by_id[emb_id]["kind"] == "embedding"

        with st.connection() as db:
            exp_cfg = model_connections.resolve_embedding(db, "workspace")
        assert exp_cfg is not None
        assert exp_cfg["source"] == "explicit"
        assert exp_cfg["connection_id"] == emb_id
        assert exp_cfg["model"] == "text-embedding-3-small"

        # 4. Reject flipping in-use chat default to embedding or binding embedding as Agent chat model
        r_flip = client.put(
            f"/api/model-connections/{chat_id}",
            json={
                "name": "Gemini-Helium",
                "kind": "embedding",
                "protocol": "gemini",
                "base_url": "https://generativelanguage.googleapis.com",
                "model": "gemini-embedding-001",
            },
        )
        assert r_flip.status_code == 422

        r_bind_bad = client.post(
            "/api/agents",
            json={
                "name": "Misbound Agent",
                "instructions": "Test",
                "model_connection": emb_id,
            },
        )
        assert r_bind_bad.status_code == 422

        # 5. Non-admin member gets 403 on model mutation
        r_alice = client.post("/api/login", json={"username": "alice", "password": "pw"})
        assert r_alice.status_code == 200
        r_forbid = client.post(
            "/api/model-connections",
            json={
                "name": "Alice Embed",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "text-embedding-3-small",
            },
        )
        assert r_forbid.status_code == 403


@pytest.mark.asyncio
async def test_ltm01_ltm03_hybrid_cross_lingual_rrf_metering_and_lexical_fallback(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()

    # Configure explicit OpenAI embedding connection on loopback
    with TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as client:
        assert client.post("/api/login", json={"username": "owner", "password": "pw"}).status_code == 200
        r_emb = client.post(
            "/api/model-connections",
            json={
                "name": "Local Embed",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "http://127.0.0.1:19081/v1",
                "model": "bge-m3-test",
                "api_key": "emb-secret-key-xyz",
                "default": True,
            },
        )
        assert r_emb.status_code == 200

    fail_mode = False

    def _mock_embed_handler(request: httpx.Request) -> httpx.Response:
        if fail_mode:
            return httpx.Response(503, json={"error": {"message": "Embedding service overloaded"}})
        payload = json.loads(request.content.decode())
        inputs: list[str] = payload["input"]
        data: list[dict[str, Any]] = []
        for idx, text in enumerate(inputs):
            low = text.lower()
            # Map both English CAS/ABA concurrency and Chinese multi-bot overwrite concepts to axis 7!
            if any(k in low for k in ("cas", "aba", "tombstone")) or "覆盖" in low or "同时写" in low:
                vec = _make_directional_vec(7, 8)
            elif "ui" in low or "button" in low:
                vec = _make_directional_vec(42)
            else:
                vec = _make_directional_vec(100)
            data.append({"index": idx, "embedding": vec})
        return httpx.Response(
            200,
            json={"data": data, "usage": {"prompt_tokens": 18, "total_tokens": 18}},
        )

    orig_wrap = model_connections.wrap_model_transport
    mock_tr = httpx.MockTransport(_mock_embed_handler)
    monkeypatch.setattr(model_connections, "wrap_model_transport", lambda _inner: mock_tr)
    try:
        async with httpx.AsyncClient(transport=mock_tr) as http:
            # Index two English memory files under agent scope
            await memory.write_and_index_memory_file(
                st,
                http,
                ws="workspace",
                scope="agent",
                scope_id="general",
                file_name="concurrency.md",
                raw_content="# Concurrency Fencing\nShared file writes enforce CAS revision checks, ABA conflict detection, and tombstone fencing.",
            )
            await memory.write_and_index_memory_file(
                st,
                http,
                ws="workspace",
                scope="agent",
                scope_id="general",
                file_name="ui.md",
                raw_content="# UI Styling\nButtons use rounded corners and slate borders.",
            )
            await memory.write_and_index_memory_file(
                st,
                http,
                ws="workspace",
                scope="agent",
                scope_id="general",
                file_name="troubleshooting.md",
                raw_content="# 容器出网代理排障\nFake-IP 198.18.0.107 requires google_doh transport.",
            )

            # Create a claimed run so we can verify Run metering & stage="embedding" trace spans
            owner_row = {"id": "owner", "ws": "workspace"}
            enq = st.enqueue(owner_row, "Check concurrency", "req-ltm-embed-1", agent="general")
            claimed = st.claim()
            assert claimed is not None and claimed["task"] == enq["id"]
            budget = RunBudget(max_input_tokens=100_000, max_model_calls=20, max_run_seconds=120)

            # Query in Simplified Chinese with ZERO literal keyword overlap with concurrency.md!
            res_hybrid = await memory.search_memories_hybrid(
                st,
                http,
                ws="workspace",
                query="怎么防止多个机器人同时写同一个文件互相覆盖？",
                allowed_scopes=[("agent", "general")],
                run=claimed,
                budget=budget,
            )
            assert res_hybrid["retrieval_mode"] == "hybrid"
            assert len(res_hybrid["matches"]) >= 1
            assert res_hybrid["matches"][0]["path"] == "/memory/agent/concurrency.md"
            assert res_hybrid["matches"][0]["score"] > 0

            # Verify model_calls(output=0) and trace_spans(stage="embedding")
            with st.connection() as db:
                mc = db.execute(
                    "SELECT model, input, output FROM model_calls WHERE run = %s",
                    (claimed["id"],),
                ).fetchone()
                sp = db.execute(
                    "SELECT stage, operation, status FROM trace_spans WHERE run = %s AND stage = 'embedding'",
                    (claimed["id"],),
                ).fetchone()
            assert mc is not None and mc["model"] == "bge-m3-test" and mc["output"] == 0 and mc["input"] == 18
            assert sp is not None and sp["operation"] == "embeddings" and sp["status"] == "ok"

            # Now simulate upstream HTTP 503 -> MUST degrade non-fatally to English + CJK bigram GIN lexical search!
            fail_mode = True
            res_cjk = await memory.search_memories_hybrid(
                st,
                http,
                ws="workspace",
                query="出网代理",
                allowed_scopes=[("agent", "general")],
                run=claimed,
                budget=budget,
            )
            assert res_cjk["retrieval_mode"] == "lexical"
            assert any(m["path"] == "/memory/agent/troubleshooting.md" for m in res_cjk["matches"])

            res_ip = await memory.search_memories_hybrid(
                st,
                http,
                ws="workspace",
                query="198.18.0.107",
                allowed_scopes=[("agent", "general")],
            )
            assert any(m["path"] == "/memory/agent/troubleshooting.md" for m in res_ip["matches"])

            # Delete concurrency.md and verify immediate index cleanup
            memory.delete_memory_file_sync(
                st, ws="workspace", scope="agent", scope_id="general", file_name="concurrency.md"
            )
            fail_mode = False
            res_after_del = await memory.search_memories_hybrid(
                st,
                http,
                ws="workspace",
                query="CAS revision ABA conflict",
                allowed_scopes=[("agent", "general")],
            )
            assert all(m["path"] != "/memory/agent/concurrency.md" for m in res_after_del["matches"])
    finally:
        monkeypatch.setattr(model_connections, "wrap_model_transport", orig_wrap)

    # Also verify AgentOSPostgresBaseStore SearchOp returns positive relevance scores
    base_store = AgentOSPostgresBaseStore(st)
    base_store.batch(
        [
            PutOp(("test_ns", "a"), "doc1", {"text": "alpha beta gamma"}),
            PutOp(("test_ns", "a"), "doc2", {"text": "alpha only"}),
        ]
    )
    s_res = base_store.batch([SearchOp(("test_ns",), query="alpha beta")])[0]
    assert isinstance(s_res, list) and len(s_res) == 2
    assert s_res[0].key == "doc1"
    assert s_res[0].score is not None and s_res[1].score is not None
    assert s_res[0].score > s_res[1].score


@pytest.mark.asyncio
async def test_ltm02_memory_middleware_private_persistence_shared_isolation_redaction_and_plan_mode(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos.runtime import Adapter, ChatModel, Worker

    monkeypatch.setenv("AGENTOS_MODEL_URL", "http://127.0.0.1:19999/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "dummy-key")
    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()
    st.add_member("alice", "pw")
    st.add_member("bob", "pw")
    _, alice = st.login("alice", "pw", None)
    _, bob = st.login("bob", "pw", None)

    captured_system_prompts: list[str] = []
    step_idx = 0

    def _chat_transport(request: httpx.Request) -> httpx.Response:
        nonlocal step_idx
        body = json.loads(request.content.decode())
        msgs = body.get("messages") or []
        sys_texts = [
            str(m.get("content") or "")
            for m in msgs
            if isinstance(m, dict) and m.get("role") == "system"
        ]
        captured_system_prompts.append("\n".join(sys_texts))
        last_role = msgs[-1]["role"] if msgs else ""

        # Step 0: Thread A Turn 1 -> call write_file on /memory/user/AGENTS.md with a secret
        if step_idx == 0 and last_role == "user":
            step_idx += 1
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-ltm02-1",
                    "model": "gpt-test",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_mem_w1",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": "/memory/user/AGENTS.md",
                                                    "content": (
                                                        "# Alice Preferences\n"
                                                        "- Preferred chart palette: teal-slate-amber\n"
                                                        "- Token: Authorization: Bearer sk-live-secret-99887766554433221100\n"
                                                    ),
                                                }
                                            ),
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                },
            )
        if step_idx == 1 and last_role == "tool":
            step_idx += 1
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-ltm02-2",
                    "model": "gpt-test",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "Saved preference."},
                        }
                    ],
                    "usage": {"prompt_tokens": 60, "completion_tokens": 10, "total_tokens": 70},
                },
            )
        # Subsequent runs: reply directly after capturing system prompt
        return httpx.Response(
            200,
            json={
                "id": f"chatcmpl-ltm02-final-{len(captured_system_prompts)}",
                "model": "gpt-test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Acknowledged."},
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55},
            },
        )

    mock_chat_tr = httpx.MockTransport(_chat_transport)
    monkeypatch.setattr(model_connections, "wrap_model_transport", lambda _inner: mock_chat_tr)
    async with httpx.AsyncClient(transport=mock_chat_tr) as http:
        chat = ChatModel(http)
        worker = Worker(st, chat, Adapter(http))

        # 1. Private Thread A: alice saves preference + bearer secret into /memory/user/AGENTS.md
        t_a = st.enqueue(alice, "Save my preference", "req-ltm02-a", agent="general")
        assert await worker.once() is True
        th_a = st.thread(alice, t_a["thread_id"])
        assert th_a["status"] == "completed"

        with st.connection() as db:
            saved_files = memory.list_memory_scope_files_sync(
                db, ws="workspace", scope="user", scope_id=str(alice["id"])
            )
        assert len(saved_files) == 1
        assert "teal-slate-amber" in saved_files[0]["content"]
        assert "sk-live-secret-99887766554433221100" not in saved_files[0]["content"]

        # 2. Fresh Private Thread B as alice -> system prompt MUST contain teal-slate-amber inside <agent_memory>!
        captured_system_prompts.clear()
        t_b = st.enqueue(alice, "What is my chart palette?", "req-ltm02-b", agent="general")
        assert await worker.once() is True
        assert st.thread(alice, t_b["thread_id"])["status"] == "completed"
        assert any(
            "<agent_memory>" in sp and "teal-slate-amber" in sp
            for sp in captured_system_prompts
        )

        # 3. Shared Thread C (alice invites bob) -> system prompt MUST NOT inject alice's /memory/user/AGENTS.md!
        t_c = st.enqueue(alice, "Hello shared room", "req-ltm02-c1", agent="general")
        assert await worker.once() is True
        st.invite(alice, t_c["thread_id"], "bob")
        captured_system_prompts.clear()
        st.enqueue(
            alice,
            "Check memory in shared thread",
            "req-ltm02-c2",
            thread=t_c["thread_id"],
        )
        assert await worker.once() is True
        assert all("teal-slate-amber" not in sp for sp in captured_system_prompts)

        # Direct MemoryMountBackend checks for shared-thread barrier, Plan mode, non-owner guard, and 16 KiB limit
        shared_mb = memory.MemoryMountBackend(
            store=st,
            http=None,
            ws="workspace",
            agent_id="general",
            user_id=str(alice["id"]),
            allow_user_memory=False,
            can_write_agent=False,
            can_write_workspace=False,
            execution_mode="act",
        )
        ls_shared = await shared_mb.als("/")
        assert [e["path"] for e in (ls_shared.entries or [])] == ["/agent", "/workspace"]
        read_blocked = await shared_mb.aread("/memory/user/AGENTS.md")
        assert read_blocked.error is not None
        assert (await shared_mb.awrite("/memory/agent/AGENTS.md", "# Unauthorized")).error is not None
        assert (await shared_mb.awrite("/memory/workspace/rules.md", "# Unauthorized")).error is not None

        plan_mb = memory.MemoryMountBackend(
            store=st,
            http=None,
            ws="workspace",
            agent_id="general",
            user_id=str(bob["id"]),
            allow_user_memory=True,
            can_write_agent=True,
            can_write_workspace=True,
            execution_mode="plan",
        )
        plan_w = await plan_mb.awrite("/memory/user/AGENTS.md", "# Blocked in Plan")
        assert plan_w.error is not None and "Plan mode" in plan_w.error

        priv_mb = memory.MemoryMountBackend(
            store=st,
            http=None,
            ws="workspace",
            agent_id="general",
            user_id=str(bob["id"]),
            allow_user_memory=True,
            can_write_agent=False,
            can_write_workspace=False,
            execution_mode="act",
        )
        too_big = await priv_mb.awrite("/memory/user/AGENTS.md", "x" * (memory.MAX_AGENTS_MD_BYTES + 10))
        assert too_big.error is not None and "16 KiB" in too_big.error


@pytest.mark.asyncio
async def test_ltm04_dm9_compaction_memory_consolidation_and_nonfatal_fallback(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos import decision_model

    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()
    st.add_member("alice", "pw")
    _, alice = st.login("alice", "pw", None)

    mode = "add"

    async def _fake_eval_decisions(
        store: Store,
        http: httpx.AsyncClient,
        *,
        ws: str,
        input_text: str,
        questions: dict[str, Any],
        **kwargs: Any,
    ) -> decision_model.DecisionBatchResult | None:
        del store, http, ws, input_text, questions, kwargs
        if mode == "error":
            return None
        if mode == "add":
            return decision_model.DecisionBatchResult(
                model="gemini-decision-2",
                revision=1,
                connection_id="c1",
                connection_name="Dec",
                input_tokens=30,
                cached_tokens=0,
                choices={
                    "op_0": decision_model.ChoiceResult("ADD", 0.92, {"ADD": 0.92}),
                    "op_1": decision_model.ChoiceResult("NOOP", 0.95, {"NOOP": 0.95}),
                },
                nouls={
                    "worth_0": decision_model.NoulResult(0.88, 0.9),
                    "worth_1": decision_model.NoulResult(0.15, 0.9),
                },
                scores={},
            )
        return decision_model.DecisionBatchResult(
            model="gemini-decision-2",
            revision=1,
            connection_id="c1",
            connection_name="Dec",
            input_tokens=30,
            cached_tokens=0,
            choices={
                "op_0": decision_model.ChoiceResult("UPDATE", 0.91, {"UPDATE": 0.91}),
            },
            nouls={
                "worth_0": decision_model.NoulResult(0.91, 0.9),
            },
            scores={},
        )

    monkeypatch.setattr(decision_model, "evaluate_workspace_decisions", _fake_eval_decisions)

    async with httpx.AsyncClient() as http:
        ok1 = await memory.consolidate_compacted_memories(
            st,
            http,
            ws="workspace",
            user_id=str(alice["id"]),
            human_texts=[
                "Always format Python snippets with 4-space indentation and strict mypy types.",
                "Grabbing coffee, back in 5 minutes!",
            ],
        )
        assert ok1 is True
        with st.connection() as db:
            notes = memory.list_memory_scope_files_sync(
                db, ws="workspace", scope="user", scope_id=str(alice["id"])
            )
        assert len(notes) == 1 and notes[0]["file_name"] == "notes.md"
        assert "4-space indentation" in notes[0]["content"]
        assert "coffee" not in notes[0]["content"]

        # Second compaction updates the Python formatting preference in place without duplicating
        mode = "update"
        ok2 = await memory.consolidate_compacted_memories(
            st,
            http,
            ws="workspace",
            user_id=str(alice["id"]),
            human_texts=[
                "Always format Python snippets with 4-space indentation and Python 3.12 type syntax.",
            ],
        )
        assert ok2 is True
        with st.connection() as db:
            notes2 = memory.list_memory_scope_files_sync(
                db, ws="workspace", scope="user", scope_id=str(alice["id"])
            )
        bullets = [ln for ln in notes2[0]["content"].splitlines() if ln.startswith("- ")]
        assert len(bullets) == 1
        assert "Python 3.12 type syntax" in bullets[0]

        # Decision failure returns False cleanly without throwing
        mode = "error"
        ok3 = await memory.consolidate_compacted_memories(
            st,
            http,
            ws="workspace",
            user_id=str(alice["id"]),
            human_texts=["Another durable preference line here."],
        )
        assert ok3 is False


@pytest.mark.asyncio
async def test_ltm05_cross_thread_search_history_acl_and_context_info(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from langchain.tools import ToolRuntime

    from agentos.context_tools import build_context_info_tool, build_search_history_tool
    from agentos.general_tools import SYSTEM_TOOL_NAMES

    assert len(SYSTEM_TOOL_NAMES) == 22

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()
    st.add_member("alice", "pw")
    st.add_member("bob", "pw")
    _, alice = st.login("alice", "pw", None)
    _, bob = st.login("bob", "pw", None)

    with TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as client:
        assert client.post("/api/login", json={"username": "owner", "password": "pw"}).status_code == 200
        client.post(
            "/api/model-connections",
            json={
                "name": "Local Embed",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "http://127.0.0.1:19082/v1",
                "model": "bge-m3-test",
                "api_key": "emb-key-2",
                "default": True,
            },
        )

    def _embed_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        data = []
        for idx, txt in enumerate(payload["input"]):
            low = txt.lower()
            if any(k in low for k in ("198.18.0.107", "google_doh", "container proxy", "dns failure")):
                vec = _make_directional_vec(19)
            elif "teal-slate" in low or "palette" in low:
                vec = _make_directional_vec(33)
            else:
                vec = _make_directional_vec(77)
            data.append({"index": idx, "embedding": vec})
        return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 12}})

    mock_tr = httpx.MockTransport(_embed_handler)
    orig_wrap = model_connections.wrap_model_transport
    monkeypatch.setattr(model_connections, "wrap_model_transport", lambda _inner: mock_tr)
    try:
        async with httpx.AsyncClient(transport=mock_tr) as http:
            # 1. Alice completes Thread 1 discussing Fake-IP 198.18.0.107 + google_doh
            t1 = st.enqueue(alice, "Why did model connection fail in pod?", "req-ltm05-a1", agent="general")
            r1 = st.claim()
            assert r1 is not None
            st.finish(
                r1,
                "completed",
                "Fake-IP 198.18.0.107 was resolved by pinning google_doh transport.",
            )

            # 2. Bob completes private Thread 2 with confidential secret
            _t2 = st.enqueue(bob, "Bob private note", "req-ltm05-b1", agent="general")
            r2 = st.claim()
            assert r2 is not None
            st.finish(r2, "completed", "Confidential token marker: bob-confidential-roadmap-77.")

            # 3. Alice also has a personal memory entry
            await memory.write_and_index_memory_file(
                st,
                http,
                ws="workspace",
                scope="user",
                scope_id=str(alice["id"]),
                file_name="preferences.md",
                raw_content="# Design\nUse teal-slate palette for dashboards.",
            )

            # 4. Claim Alice Thread 3
            _t3 = st.enqueue(alice, "Search earlier troubleshooting", "req-ltm05-a3", agent="general")
            r3 = st.claim()
            assert r3 is not None
            r3["allow_user_memory"] = True
            budget = RunBudget(max_input_tokens=100_000, max_model_calls=20, max_run_seconds=120)

            # Verify context_info reports /memory/ and zero secrets in private vs shared mode
            ci_priv = build_context_info_tool(
                store=st,
                run=r3,
                scope_name="main",
                agent_id="general",
                agent_name="General",
                agent_version=1,
                is_child=False,
                model_name="gpt-test",
                connection_name="Default",
                model_inherited=True,
                context_window=128000,
                input_media=[],
                virtual_roots=["/", "/shared/", "/memory/"],
                delegates=[],
                allowed_system_tools=SYSTEM_TOOL_NAMES,
                budget=budget,
            )
            fake_rt = ToolRuntime(
                state={"messages": []},
                context=None,
                config={},
                stream_writer=lambda _x: None,
                tool_call_id="ci_1",
                store=None,
            )
            priv_payload = json.loads(await ci_priv.coroutine(runtime=fake_rt))  # type: ignore[union-attr]
            assert "/memory/" in priv_payload["virtual_roots"]
            assert priv_payload["memory"]["scopes"] == ["user", "agent", "workspace"]
            assert priv_payload["memory"]["user_memory_isolated"] is False
            assert priv_payload["memory"]["retrieval_mode"] == "hybrid"
            assert "emb-key-2" not in json.dumps(priv_payload)

            r3_shared = {**r3, "allow_user_memory": False}
            ci_shared = build_context_info_tool(
                store=st,
                run=r3_shared,
                scope_name="main",
                agent_id="general",
                agent_name="General",
                agent_version=1,
                is_child=False,
                model_name="gpt-test",
                connection_name="Default",
                model_inherited=True,
                context_window=128000,
                input_media=[],
                virtual_roots=["/", "/shared/", "/memory/"],
                delegates=[],
                allowed_system_tools=SYSTEM_TOOL_NAMES,
                budget=budget,
            )
            shared_payload = json.loads(await ci_shared.coroutine(runtime=fake_rt))  # type: ignore[union-attr]
            assert shared_payload["memory"]["scopes"] == ["agent", "workspace"]
            assert shared_payload["memory"]["user_memory_isolated"] is True

            # Build search_history tool for Alice Thread 3
            sh_tool = build_search_history_tool(
                store=st,
                run=r3,
                read_file_enabled=True,
                http=http,
                budget=budget,
            )

            # Default scope="thread" -> 0 hits from Thread 1
            res_single = json.loads(
                await sh_tool.coroutine(runtime=fake_rt, query="198.18.0.107")  # type: ignore[union-attr]
            )
            assert res_single["matches"] == []

            # scope="my_threads" with conceptual paraphrase -> finds Alice's Thread 1 via hybrid semantic RRF!
            res_my = json.loads(
                await sh_tool.coroutine(  # type: ignore[union-attr]
                    runtime=fake_rt,
                    query="container proxy DNS failure",
                    scope="my_threads",
                )
            )
            assert res_my["retrieval_mode"] == "hybrid"
            assert res_my["match_count"] >= 1
            assert any(m["thread_id"] == t1["thread_id"] for m in res_my["matches"])

            # scope="memories" -> finds Alice's preferences.md
            res_mem = json.loads(
                await sh_tool.coroutine(  # type: ignore[union-attr]
                    runtime=fake_rt,
                    query="dashboard color palette",
                    scope="memories",
                )
            )
            assert any(m["path"] == "/memory/user/preferences.md" for m in res_mem["matches"])

            # scope="all" searching Bob's confidential string -> MUST return 0 hits from Bob's private Thread 2!
            res_bob_check = json.loads(
                await sh_tool.coroutine(  # type: ignore[union-attr]
                    runtime=fake_rt,
                    query="bob-confidential-roadmap-77",
                    scope="all",
                )
            )
            assert all(
                "bob-confidential-roadmap-77" not in m.get("excerpt", "")
                for m in res_bob_check["matches"]
            )

            # In shared thread (allow_user_memory=False), scope="memories" MUST NOT return Alice's /memory/user/
            sh_shared = build_search_history_tool(
                store=st,
                run=r3_shared,
                read_file_enabled=True,
                http=http,
                budget=budget,
            )
            res_shared_mem = json.loads(
                await sh_shared.coroutine(  # type: ignore[union-attr]
                    runtime=fake_rt,
                    query="teal-slate",
                    scope="memories",
                )
            )
            assert all(m.get("scope") != "user" for m in res_shared_mem["matches"])
    finally:
        monkeypatch.setattr(model_connections, "wrap_model_transport", orig_wrap)


def test_ltm04_ltm06_memory_api_governance_permissions_and_ui_assets(
    pg_dsn_factory: Callable[[], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    from pathlib import Path
    from urllib.parse import urlsplit

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    dsn = pg_dsn_factory()
    st = Store(Settings(database=dsn, password="pw"))
    st.initialize()
    st.add_member("alice", "pw")
    st.add_member("bob", "pw")

    def _mock_embed(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        inputs = payload.get("input") or []
        data = []
        for idx, txt in enumerate(inputs):
            low = str(txt).lower()
            if "cas" in low or "覆盖" in low:
                vec = _make_directional_vec(11, 12)
            elif "bob-only" in low:
                vec = _make_directional_vec(77)
            else:
                vec = _make_directional_vec(33)
            data.append({"index": idx, "embedding": vec})
        return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 8, "total_tokens": 8}})

    mock_tr = httpx.MockTransport(_mock_embed)
    monkeypatch.setattr(model_connections, "wrap_model_transport", lambda _inner: mock_tr)

    with (
        TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as owner_client,
        TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as alice_client,
        TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as bob_client,
    ):
        assert owner_client.post("/api/login", json={"username": "owner", "password": "pw"}).status_code == 200
        assert alice_client.post("/api/login", json={"username": "alice", "password": "pw"}).status_code == 200
        assert bob_client.post("/api/login", json={"username": "bob", "password": "pw"}).status_code == 200

        # Verify POST /api/models alias works for explicit kind="embedding"
        r_emb = owner_client.post(
            "/api/models",
            json={
                "name": "API Embed",
                "kind": "embedding",
                "protocol": "openai",
                "base_url": "http://127.0.0.1:19191/v1",
                "model": "text-embedding-3-small",
                "api_key": "api-emb-secret-key",
                "default": True,
            },
        )
        assert r_emb.status_code == 200, r_emb.text

        # Owner saves workspace & agent memory files; secrets must not leak in GET /api/memory
        r_ws = owner_client.put(
            "/api/memory/file",
            json={
                "scope": "workspace",
                "file_name": "conventions.md",
                "content": "# Concurrency\n- Enforce CAS revision and ABA fencing.\n",
            },
        )
        assert r_ws.status_code == 200

        # Bob saves personal memory
        r_bob_u = bob_client.put(
            "/api/memory/file",
            json={
                "scope": "user",
                "file_name": "AGENTS.md",
                "content": "# Bob Private\n- bob-only-secret-preference-88\n",
            },
        )
        assert r_bob_u.status_code == 200

        # Alice saves personal memory containing an API bearer token -> scrubbed on save!
        r_alice_u = alice_client.put(
            "/api/memory/file",
            json={
                "scope": "user",
                "file_name": "AGENTS.md",
                "content": "# Alice Prefs\n- Concise tables\n- Authorization: Bearer sk-live-secret-112233445566778899\n",
            },
        )
        assert r_alice_u.status_code == 200
        assert "sk-live-secret-112233445566778899" not in r_alice_u.json()["content"]

        # Invalid filename or >16 KiB AGENTS.md -> HTTP 422
        assert (
            alice_client.put(
                "/api/memory/file",
                json={"scope": "user", "file_name": "../escape.txt", "content": "bad"},
            ).status_code
            == 422
        )
        assert (
            alice_client.put(
                "/api/memory/file",
                json={
                    "scope": "user",
                    "file_name": "AGENTS.md",
                    "content": "x" * (memory.MAX_AGENTS_MD_BYTES + 32),
                },
            ).status_code
            == 422
        )

        # Non-admin Alice is denied write/delete/clear on workspace & non-owned agent scopes (HTTP 403)
        assert (
            alice_client.put(
                "/api/memory/file",
                json={"scope": "workspace", "file_name": "AGENTS.md", "content": "nope"},
            ).status_code
            == 403
        )
        assert (
            alice_client.delete(
                "/api/memory/file", params={"scope": "workspace", "file_name": "conventions.md"}
            ).status_code
            == 403
        )
        assert (
            alice_client.delete("/api/memory/clear", params={"scope": "workspace"}).status_code == 403
        )

        # GET /api/memory as Alice shows active hybrid embedding status (zero secrets), Alice's user files,
        # workspace conventions.md (read-only), and NEVER Bob's personal files!
        st_alice = alice_client.get("/api/memory").json()
        assert st_alice["embedding_status"]["retrieval_mode"] == "hybrid"
        assert st_alice["embedding_status"]["source"] == "explicit"
        assert "api-emb-secret-key" not in json.dumps(st_alice)
        assert st_alice["can_write_user"] is True
        assert st_alice["can_write_workspace"] is False
        assert [f["file_name"] for f in st_alice["files"]["user"]] == ["AGENTS.md"]
        assert "bob-only-secret-preference-88" not in json.dumps(st_alice)

        # POST /api/memory/search as Alice finds workspace conventions cross-lingually, never Bob's user memory
        sr_cross = alice_client.post(
            "/api/memory/search",
            json={"query": "防止多个机器人同时写互相覆盖", "scope": "all"},
        ).json()
        assert sr_cross["retrieval_mode"] == "hybrid"
        assert sr_cross["matches"][0]["path"] == "/memory/workspace/conventions.md"

        sr_bob = alice_client.post(
            "/api/memory/search",
            json={"query": "bob-only-secret-preference-88", "scope": "all"},
        ).json()
        assert all("bob-only" not in m["excerpt"] for m in sr_bob["matches"])

        # Alice deletes and clears her own user scope cleanly
        r_topic = alice_client.put(
            "/api/memory/file",
            json={"scope": "user", "file_name": "notes.md", "content": "# Notes\n- Keep logs short\n"},
        )
        assert r_topic.status_code == 200
        r_del_one = alice_client.delete(
            "/api/memory/file", params={"scope": "user", "file_name": "notes.md"}
        )
        assert r_del_one.status_code == 200 and r_del_one.json()["deleted"] is True

        r_clr = alice_client.delete("/api/memory/clear", params={"scope": "user"})
        assert r_clr.status_code == 200 and r_clr.json()["removed_files"] == 1
        assert alice_client.get("/api/memory").json()["files"]["user"] == []
        # Bob's personal memory remains untouched after Alice clears hers
        assert len(bob_client.get("/api/memory").json()["files"]["user"]) == 1

    # Static localization parity & cache-bust check for #models embedding & #memory view
    static_dir = Path(__file__).resolve().parents[1] / "src/agentos/static"
    strings_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    en_part, zh_part = strings_js.split('"zh-CN":', 1)
    for key in (
        "kindEmbedding",
        "defaultEmbeddingModel",
        "embeddingProtocolNote",
        "embedding_protocol_unsupported",
        "connection_in_use_for_embedding",
        "traceStageEmbedding",
        "memory",
        "memoryScopeUser",
        "memoryScopeAgent",
        "memoryScopeWorkspace",
        "memoryModeHybrid",
        "memoryModeLexical",
        "memorySaveFile",
        "memoryDeleteFile",
        "memoryClearScope",
        "memorySearchAction",
        "invalid_memory_file",
    ):
        assert f"{key}:" in en_part, f"Missing {key} in copy.en"
        assert f"{key}:" in zh_part, f"Missing {key} in copy['zh-CN']"

    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    workspace_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    import re as _re

    urls = [u for u in _re.findall(r'(?:href|src)="(/assets/[^"]+)"', index_html) if "?" in u]
    urls.extend(_re.findall(r'from "(\./[^"]+)"', workspace_js))
    for url in urls:
        parsed = urlsplit(url)
        asset_name = Path(parsed.path).name
        digest = hashlib.sha256((static_dir / asset_name).read_bytes()).hexdigest()[:12]
        assert parsed.query == f"v={digest}", f"Stale cache-bust hash on {url} (expected v={digest})"
