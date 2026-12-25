"""TDD verification for optimize-prompt-cache-and-live-streaming (PCS-01..PCS-04)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agentos.deep_graph import _business_tool
from agentos.deep_model import AgentOSChatAnthropic
from agentos.sandbox_provider import Output
from agentos.store import Settings, Store


@pytest.mark.models
@pytest.mark.unit
@pytest.mark.asyncio
async def test_anthropic_prompt_cache_breakpoints_and_parallel_readonly_tools() -> None:
    # 1. Anthropic payload carries ephemeral cache_control on tools[-1], system[-1], and messages[-2]
    async with httpx.AsyncClient() as http_client:
        ant = AgentOSChatAnthropic.create(
            http=http_client,
            base_url="http://127.0.0.1:18980/anthropic",
            api_key="ant-cache-key",
            model_name="claude-sonnet-4-5",
            streaming=False,
        )
        bound = ant.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "description": "Check health",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "status",
                        "description": "Read status",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
            ]
        )
        msgs = [
            SystemMessage(content="You are a careful systems engineer."),
            HumanMessage(content="Inspect system"),
            AIMessage(
                content="Checking status",
                id="ai_1",
                tool_calls=[{"id": "toolu_1", "name": "ping", "args": {}}],
            ),
            ToolMessage(content='{"ok": true}\n\n[Remaining budget: 9 calls]', tool_call_id="toolu_1", name="ping"),
        ]
        # Retrieve underlying payload from bound kwargs
        kwargs = dict(getattr(bound, "kwargs", {}))
        payload = ant._get_request_payload(msgs, **kwargs)

    assert payload["tools"][-1].get("cache_control") == {"type": "ephemeral"}
    assert "cache_control" not in payload["tools"][0]
    assert isinstance(payload["system"], list)
    assert payload["system"][-1].get("cache_control") == {"type": "ephemeral"}
    msg_prefix_content = payload["messages"][-2]["content"]
    assert isinstance(msg_prefix_content, list)
    assert any(
        isinstance(b, dict) and b.get("cache_control") == {"type": "ephemeral"}
        for b in msg_prefix_content
    )

    # 2. Intra-turn read_only=True business tools overlap concurrently instead of waiting serially
    active = 0
    max_active = 0

    async def slow_read_call(name: str, args: dict[str, Any], call_id: str, turn_id: str) -> str:
        nonlocal active, max_active
        del name, args, call_id, turn_id
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.06)
        active -= 1
        return '{"ok": true}'

    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    ro_def = {"read_only": True, "parameters": {"type": "object", "properties": {}}}
    t_ro_a = _business_tool("lookup_a", ro_def, slow_read_call, batch_events=batch_events, business_wires=set())
    t_ro_b = _business_tool("lookup_b", ro_def, slow_read_call, batch_events=batch_events, business_wires=set())
    turn_ai = AIMessage(
        content="",
        id="turn_ro",
        tool_calls=[
            {"id": "c1", "name": t_ro_a.name, "args": {}},
            {"id": "c2", "name": t_ro_b.name, "args": {}},
        ],
    )
    rt1 = MagicMock(tool_call_id="c1", state={"messages": [turn_ai]})
    rt2 = MagicMock(tool_call_id="c2", state={"messages": [turn_ai]})
    await asyncio.gather(t_ro_a.coroutine(runtime=rt1), t_ro_b.coroutine(runtime=rt2))  # type: ignore[misc]
    assert max_active == 2


@pytest.mark.sandbox
@pytest.mark.unit
@pytest.mark.asyncio
async def test_head_and_tail_sandbox_output_truncation_and_live_chat_dom_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_SANDBOX_API_KEY", "osb-secret-head-token-999")
    out = Output()
    await out.push(SimpleNamespace(text="HEADER key=osb-secret-head-token-999\n"))
    await out.push(SimpleNamespace(text=("middle log line 1234567890\n" * 2500)))
    await out.push(SimpleNamespace(text="\nTraceback (most recent call last):\nAssertionError: TAIL_SENTINEL_42\n"))
    rendered = out.value()
    assert out.truncated is True
    assert len(rendered.encode("utf-8")) <= 32768
    assert "osb-secret-head-token-999" not in rendered
    assert "HEADER key=" in rendered
    assert "TAIL_SENTINEL_42" in rendered

    ws_js = Path("src/agentos/static/workspace.js").read_text(encoding="utf-8")
    assert "live-chat-stream" in ws_js


@pytest.mark.observability
@pytest.mark.asyncio
async def test_async_checkpointer_pool_reuse_and_commit_notify_trigger(pg_dsn: str) -> None:
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        async with store.db.async_checkpointer_pool() as pool_1:
            p1_id = id(pool_1)
        async with store.db.async_checkpointer_pool() as pool_2:
            p2_id = id(pool_2)
        assert p1_id == p2_id

        with store.connection() as db:
            trig = db.execute(
                """SELECT 1 FROM pg_trigger t
                   JOIN pg_class c ON c.oid = t.tgrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = current_schema()
                     AND t.tgname = 'trg_agentos_rev_run_events'"""
            ).fetchone()
            assert trig is not None

        # Verify reactive push delivery across independent Store instances via LISTEN/NOTIFY
        import time

        from fastapi.testclient import TestClient

        from agentos.api import create_app

        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
            assert client.post("/api/login", json={"username": "owner", "password": "pw"}).is_success
            with client.websocket_connect("/api/events", headers={"Origin": "http://testserver"}) as ws:
                t_init = time.monotonic()
                init_msg = ws.receive_json()
                assert init_msg == {"revision": 0}
                assert (time.monotonic() - t_init) < 0.25

                _, owner = store.login("owner", "pw", None)
                worker_store = Store(store.cfg)
                try:
                    t_push = time.monotonic()
                    worker_store.enqueue(owner, "Reactive push test", "req-push-1", agent="general")
                    pushed = ws.receive_json()
                    assert pushed["revision"] > 0
                    # Trigger-driven LISTEN/NOTIFY wakes well ahead of the 5.0s fallback sweep
                    assert (time.monotonic() - t_push) < 1.5
                finally:
                    worker_store.close()
    finally:
        store.close()


@pytest.mark.models
@pytest.mark.asyncio
async def test_cec01_mid_conversation_inline_tool_disclosure_and_append_only_order() -> None:
    from deepagents.backends import CompositeBackend, StateBackend
    from langchain_core.tools import StructuredTool

    from agentos.deep_graph import OperationDiscovery
    from agentos.deep_model import AgentOSChatAnthropic, AgentOSChatOpenAI
    from agentos.skill_backend import OperationIndex

    def _dummy_tool(name: str) -> StructuredTool:
        async def _fn() -> str:
            return name

        return StructuredTool.from_function(
            coroutine=_fn,
            name=name,
            description=f"Tool {name}",
        )

    eager_tool = _dummy_tool("read_file")
    tool_z = _dummy_tool("mcp_zeta_tool")
    tool_a = _dummy_tool("mcp_alpha_tool")
    op_index = OperationIndex(
        {
            "mcp_zeta_tool": "Zeta — late tool unlocked first",
            "mcp_alpha_tool": "Alpha — late tool unlocked second",
        }
    )
    deferred_paths = {
        "mcp_zeta_tool": "/mcp-tools/main/mcp-zeta-tool/SKILL.md",
        "mcp_alpha_tool": "/mcp-tools/main/mcp-alpha-tool/SKILL.md",
    }
    comp_backend = CompositeBackend(
        default=StateBackend(),
        routes={"/mcp-tools/main/": op_index},
    )
    discovery = OperationDiscovery(
        backend=comp_backend,
        sources=[("/mcp-tools/main/", "MCP Operation")],
        tools=[tool_z, tool_a],
        deferred_paths=deferred_paths,
    )

    # Load skills metadata once via abefore_agent
    init_update = await discovery.abefore_agent({"messages": []}, MagicMock(), {})
    skills_meta = (init_update or {}).get("skills_metadata") or []

    t1_ai = AIMessage(
        content="",
        id="turn_1",
        tool_calls=[
            {
                "id": "call_dup",
                "name": "read_file",
                "args": {"file_path": "/mcp-tools/main/mcp-zeta-tool/SKILL.md"},
            }
        ],
    )
    t1_tm = ToolMessage(
        content=op_index.entries["/mcp-zeta-tool/SKILL.md"],
        tool_call_id="call_dup",
        name="read_file",
    )
    t2_ai = AIMessage(
        content="",
        id="turn_2",
        tool_calls=[
            {
                "id": "call_dup",
                "name": "read_file",
                "args": {"file_path": "/mcp-tools/main/mcp-alpha-tool/SKILL.md"},
            }
        ],
    )
    t2_tm = ToolMessage(
        content=op_index.entries["/mcp-alpha-tool/SKILL.md"],
        tool_call_id="call_dup",
        name="read_file",
    )
    full_msgs = [HumanMessage(content="Run ops"), t1_ai, t1_tm, t2_ai, t2_tm]

    from langchain.agents.middleware.types import ModelRequest, ModelResponse

    async with httpx.AsyncClient() as http_client:
        ant_llm = AgentOSChatAnthropic.create(
            http=http_client,
            base_url="http://127.0.0.1:18980/anthropic",
            api_key="ant-key",
            model_name="claude-sonnet-4-5",
            streaming=False,
        )
        assert ant_llm.profile.get("mid_conversation_tools") is True
        assert ant_llm.profile.get("mid_conversation_system_messages") is True

        captured_ant: list[ModelRequest[Any]] = []

        async def _ant_handler(req: ModelRequest[Any]) -> ModelResponse[Any]:
            captured_ant.append(req)
            return ModelResponse(result=[AIMessage(content="done")])

        ant_req = ModelRequest(
            model=ant_llm,
            system_message=SystemMessage(content="Base system"),
            messages=full_msgs,
            tool_choice=None,
            tools=[eager_tool],
            response_format=None,
            state={"messages": full_msgs, "skills_metadata": skills_meta},
            runtime=MagicMock(),
        )
        await discovery.awrap_model_call(ant_req, _ant_handler)
        assert len(captured_ant) == 1
        dispatched_ant = captured_ant[0]
        # Top-level tools list stays 100% immutable on Anthropic!
        assert [t.name for t in dispatched_ant.tools] == ["read_file"]  # type: ignore[union-attr]
        # Original unprefixed tool_call_ids preserved alongside inline tool_addition SystemMessages!
        inline_sys = [
            m
            for m in dispatched_ant.messages
            if isinstance(m, SystemMessage) and isinstance(m.content, list)
        ]
        assert len(inline_sys) == 2
        assert any(
            isinstance(b, dict) and b.get("type") == "tool_addition"
            for m in inline_sys
            for b in m.content  # type: ignore[union-attr]
        )
        tool_msgs_sent = [m for m in dispatched_ant.messages if isinstance(m, ToolMessage)]
        assert [m.tool_call_id for m in tool_msgs_sent] == ["call_dup", "call_dup"]

        # Non-inline protocol (OpenAI Chat Completions): strictly append-only in first-read anchor order
        oai_llm = AgentOSChatOpenAI.create(
            http=http_client,
            base_url="http://127.0.0.1:18980/openai/v1",
            api_key="oai-key",
            model_name="gpt-5.4",
            streaming=False,
        )
        captured_oai: list[ModelRequest[Any]] = []

        async def _oai_handler(req: ModelRequest[Any]) -> ModelResponse[Any]:
            captured_oai.append(req)
            return ModelResponse(result=[AIMessage(content="done")])

        oai_req = ModelRequest(
            model=oai_llm,
            system_message=SystemMessage(content="Base system"),
            messages=full_msgs,
            tool_choice=None,
            tools=[eager_tool],
            response_format=None,
            state={"messages": full_msgs, "skills_metadata": skills_meta},
            runtime=MagicMock(),
        )
        await discovery.awrap_model_call(oai_req, _oai_handler)
        assert len(captured_oai) == 1
        # mcp_zeta_tool was unlocked at Turn 1 BEFORE mcp_alpha_tool at Turn 2 -> zeta MUST stay before alpha!
        assert [t.name for t in captured_oai[0].tools] == [  # type: ignore[union-attr]
            "read_file",
            "mcp_zeta_tool",
            "mcp_alpha_tool",
        ]

        # Proxy HTTP 400 inline_tools_unsupported downgrade converts tool_addition messages back to tools
        from agentos.deep_model import _strip_inline_tool_addition_messages

        fb_msgs, fb_tools = _strip_inline_tool_addition_messages(
            dispatched_ant.messages, dispatched_ant.tools
        )
        assert not any(
            isinstance(m, SystemMessage) and isinstance(m.content, list) for m in fb_msgs
        )
        fb_tool_names = [
            t.name if hasattr(t, "name") else t["function"]["name"] for t in fb_tools
        ]
        assert fb_tool_names == ["read_file", "mcp_zeta_tool", "mcp_alpha_tool"]


@pytest.mark.models
@pytest.mark.asyncio
async def test_cec02_openai_prompt_cache_key_and_gateway_400_fallback(pg_dsn: str) -> None:
    from agentos.deep_model import RunBudget, ScopeModel

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        owner = {"id": "owner", "ws": "workspace", "admin": True}
        store.enqueue(owner, "Test OpenAI prompt_cache_key", "req-pck-1")
        claimed = store.claim()
        assert claimed is not None

        seen_payloads: list[dict[str, Any]] = []
        reject_first_pck = True

        def _oai_gateway(req: httpx.Request) -> httpx.Response:
            nonlocal reject_first_pck
            import json as _json

            body = _json.loads(req.content.decode("utf-8"))
            seen_payloads.append(body)
            if reject_first_pck and "prompt_cache_key" in body:
                reject_first_pck = False
                return httpx.Response(
                    400,
                    json={"error": {"message": "Extra inputs are not permitted: prompt_cache_key"}},
                    request=req,
                )
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl_pck_1",
                    "model": "gpt-5.4-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "OK cached"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 4, "total_tokens": 24},
                },
                request=req,
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_oai_gateway)) as http_c:
            budget = RunBudget(max_input_tokens=50_000, max_model_calls=10, max_run_seconds=60)
            sm = await ScopeModel.create_for_scope(
                http=http_c,
                base_url="https://api.openai.com/v1",
                api_key="sk-test-pck",
                model_name="gpt-5.4-mini",
                store=store,
                run={**dict(claimed), "protocol": "openai", "streaming": False},
                budget=budget,
                telemetry=None,
                stage="agent",
            )
            # Force non-streaming for simple JSON response check
            sm._primary_target.streaming_supported = False
            from langchain.agents.middleware.types import ModelRequest

            async def _invoke_scope(msgs: list[Any]) -> AIMessage:
                req = ModelRequest(
                    model=sm.native_model,
                    system_message=SystemMessage(content="System"),
                    messages=msgs,
                    tool_choice=None,
                    tools=[],
                    response_format=None,
                    state={"messages": msgs},
                    runtime=MagicMock(),
                )
                from agentos.deep_model import _run_model_middleware_pipeline

                return await _run_model_middleware_pipeline(req, sm.scope_middleware)

            reply_1 = await _invoke_scope([HumanMessage(content="Hello cache shard")])
            assert reply_1.text == "OK cached"
            assert len(seen_payloads) == 2
            first_key = seen_payloads[0].get("prompt_cache_key")
            assert isinstance(first_key, str) and len(first_key) == 32
            assert "Hello" not in first_key and "workspace" not in first_key
            assert "prompt_cache_key" not in seen_payloads[1]
    finally:
        store.close()


@pytest.mark.models
@pytest.mark.asyncio
async def test_cec03_presummarization_truncation_and_preserved_working_state_anchors(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    from agentos.deep_graph import _format_preserved_working_state

    msgs = [
        HumanMessage(content="Never modify legacy_v1 tables and keep all ports above 8000."),
        AIMessage(
            content="",
            id="t1",
            tool_calls=[
                {
                    "id": "c1",
                    "name": "write_file",
                    "args": {"file_path": "/shared/architecture.md", "content": "# Plan"},
                },
                {
                    "id": "c2",
                    "name": "write_todos",
                    "args": {
                        "todos": [
                            {"content": "Draft schema", "status": "completed"},
                            {"content": "Verify OAuth callback origin", "status": "in_progress"},
                        ]
                    },
                },
            ],
        ),
        ToolMessage(content="Wrote /shared/architecture.md", tool_call_id="c1", name="write_file"),
        ToolMessage(content="Updated todos", tool_call_id="c2", name="write_todos"),
    ]
    anchor = _format_preserved_working_state(
        msgs,
        completed_mutations=["write_file"],
        anchored_constraints=["Never modify legacy_v1 tables and keep all ports above 8000."],
    )
    assert anchor.startswith("[Preserved Working State]")
    assert "/shared/architecture.md" in anchor
    assert "Verify OAuth callback origin" in anchor
    assert "write_file" in anchor
    assert "Never modify legacy_v1 tables" in anchor

    # Verify _AgentOSSummarizationMiddleware 60% arg truncation + >4,000 char offload + DM-4 Decision scoring
    from cryptography.fernet import Fernet
    from deepagents.backends import FilesystemBackend
    from fastapi.testclient import TestClient
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from agentos.api import create_app
    from agentos.deep_graph import _AgentOSSummarizationMiddleware

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        owner = {"id": "owner", "ws": "workspace", "admin": True}
        with TestClient(
            create_app(store), headers={"X-Workspace-Request": "1"}
        ) as client:
            client.post(
                "/api/login", json={"username": "owner", "password": "pw"}
            ).raise_for_status()
            client.post(
                "/api/model-connections",
                json={
                    "name": "Gemini Decision DM4",
                    "kind": "decision",
                    "protocol": "gemini",
                    "base_url": "http://127.0.0.1:18199",
                    "model": "gemini-decision-2",
                    "api_key": "AIzaSyDecisionDM4Key",
                    "default": True,
                },
            ).raise_for_status()
        store.enqueue(owner, "Test DM-4 compaction anchors", "req-cec03-1")
        claimed = store.claim()
        assert claimed is not None

        dm4_calls = 0

        def _dm4_transport(req: httpx.Request) -> httpx.Response:
            nonlocal dm4_calls
            import json as _json

            dm4_calls += 1
            body = _json.loads(req.content.decode("utf-8"))
            ans = {
                qk: {"type": "noul", "noul": 0.92, "confidence": 0.94}
                for qk in body["questions"]
            }
            return httpx.Response(200, json={"answers": ans}, request=req)

        async with httpx.AsyncClient(transport=httpx.MockTransport(_dm4_transport)) as dm4_http:
            fake_llm = FakeListChatModel(responses=["Concise base summary of prior turns."])
            backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
            summ_mw = _AgentOSSummarizationMiddleware(
                model=fake_llm,
                backend=backend,
                trigger=("messages", 10),
                keep=("messages", 2),
                truncate_args_settings={
                    "trigger": ("messages", 2),
                    "keep": ("messages", 1),
                    "max_length": 100,
                },
                store=store,
                run=dict(claimed),
                http=dm4_http,
            )
            full_summary = await summ_mw._acreate_summary(msgs)
            assert dm4_calls == 1
            assert full_summary.startswith("[Preserved Working State]")
            assert "Never modify legacy_v1 tables" in full_summary
            assert "Concise base summary of prior turns." in full_summary

            huge_tm = ToolMessage(
                content="LINE\n" * 1200,
                tool_call_id="c_huge",
                name="read_file",
                id="tm_huge_1",
            )
            aged_in: list[Any] = [
                HumanMessage(content="Read huge log"),
                AIMessage(
                    content="",
                    id="t_huge",
                    tool_calls=[
                        {"id": "c_huge", "name": "read_file", "args": {"file_path": "/big.log"}}
                    ],
                ),
                huge_tm,
                HumanMessage(content="Recent follow-up"),
            ]
            aged_out, aged_rep = await summ_mw._aoffload_aged_large_tool_messages(aged_in, 5000)
            assert len(aged_rep) == 1
            assert "/large_tool_results/c_huge" in str(aged_out[2].content)
    finally:
        store.close()


@pytest.mark.models
@pytest.mark.asyncio
async def test_shp01_60ms_streaming_auth_cache_and_notify_invalidation(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentos import telemetry
    from agentos.workspace_events import ClientSubscription, WorkspaceEvents

    assert telemetry.LIVE_THROTTLE_SECONDS == 0.06

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        tok, owner = store.login("owner", "pw", None)
        sub_info = store.enqueue(owner, "Test live auth cache", "req-shp01-1")
        claimed = store.claim()
        assert claimed is not None

        events = WorkspaceEvents(store)
        client_sub = ClientSubscription(
            token_digest=store.digest(tok),
            ws=str(owner["ws"]),
            want_live_trace=True,
            live_thread_id=str(sub_info["thread_id"]),
        )
        meta = {
            "ws": str(owner["ws"]),
            "task": str(claimed["task"]),
            "thread_id": str(sub_info["thread_id"]),
            "run": str(claimed["id"]),
            "lease": str(claimed["lease"]),
        }
        frame = {"kind": "content_delta", "delta": "hello"}

        db_checks = 0
        orig_check = store.session_can_deliver_live_frame

        def _counted_check(*args: Any, **kwargs: Any) -> str:
            nonlocal db_checks
            db_checks += 1
            return orig_check(*args, **kwargs)

        monkeypatch.setattr(store, "session_can_deliver_live_frame", _counted_check)

        for _ in range(5):
            action, payload = events._verify_and_classify_live_frame(client_sub, meta, frame)
            assert action == "deliver" and payload == frame
        assert db_checks == 1

        # Logout + rev_channel commit wakeup invalidates the cache immediately -> close_1008!
        store.logout(tok)
        events._trigger_commit_wakeup()
        action_after, payload_after = events._verify_and_classify_live_frame(
            client_sub, meta, frame
        )
        assert action_after == "close_1008" and payload_after is None
        assert db_checks == 2
    finally:
        store.close()
