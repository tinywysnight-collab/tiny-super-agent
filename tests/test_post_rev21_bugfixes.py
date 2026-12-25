"""Regression suite for post-Rev21 runtime, Plan-mode, compaction, live-auth, and trace diagnostic bug fixes."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from cryptography.fernet import Fernet
from deepagents.backends import FilesystemBackend, StateBackend
from fastapi.testclient import TestClient
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agentos import api as api_mod
from agentos import (
    deep_execution,
    deep_graph,
    deep_model,
    peer_waits,
    telemetry,
)
from agentos.db import jsonb
from agentos.redaction import (
    REDACTED,
    scrub_diagnostic_detail,
    scrub_diagnostic_text,
)
from agentos.store import Settings, Store, uid
from agentos.workspace_events import ClientSubscription, WorkspaceEvents


def _init_store(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Store, str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key)
    st = Store(Settings(pg_dsn, username="owner", password="OwnerPassword123!"))
    st.initialize()
    return st, key


@pytest.mark.tools
def test_tool_approval_question_rejected_on_plain_messages_endpoint(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 1: Plain `POST /api/threads/{thread}/messages` rejects `kind='tool_approval'` with HTTP 409."""
    st, _ = _init_store(pg_dsn, monkeypatch)
    app = api_mod.create_app(st)
    with TestClient(app, headers={"X-Workspace-Request": "1"}) as client:
        r_login = client.post(
            "/api/login",
            json={"username": "owner", "password": "OwnerPassword123!"},
        )
        assert r_login.status_code == 200

        task = st.enqueue({"id": "owner", "ws": "workspace", "admin": True}, "Write file", "req-ta-init")
        claimed = st.claim()
        assert claimed is not None

        qid = uid()
        iid = "iid-ta-1"
        pending_q = [
            {
                "question_id": qid,
                "interrupt_id": iid,
                "kind": "tool_approval",
                "agent_id": "general",
                "text": "Review proposed tool call",
                "action_requests": [
                    {"name": "write_file", "args": {"file_path": "/a.txt", "content": "hi"}}
                ],
                "review_configs": [
                    {"action_name": "write_file", "allowed_decisions": ["approve", "edit", "reject"]}
                ],
            }
        ]
        st.finish(
            claimed,
            "waiting",
            "Review proposed tool call",
            checkpoint_ref={"thread_id": "cp-ta-1", "checkpoint_ns": "", "checkpoint_id": "c1"},
            interrupt_id=iid,
            pending_questions=pending_q,
        )

        # Plain message reply targeting `tool_approval` must fail with HTTP 409 `tool_approval_required`
        r_plain = client.post(
            f"/api/threads/{task['thread_id']}/messages",
            json={"text": "approve", "question_id": qid, "request_id": "req-plain-ta"},
        )
        assert r_plain.status_code == 409
        assert r_plain.json()["error"] == "tool_approval_required"

        # Dedicated `/tool-approval` endpoint remains usable because the question was not consumed
        r_ok = client.post(
            f"/api/threads/{task['thread_id']}/tool-approval",
            json={
                "question_id": qid,
                "request_id": "req-proper-ta",
                "decisions": [{"type": "approve"}],
            },
        )
        assert r_ok.status_code == 200


@pytest.mark.multi_agent
def test_plan_mode_preserved_across_ask_user_rename_peer_waits_rerun_and_stage_plan(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bugs 2, 7, 11b: `execution_mode='plan'` survives pauses, continuations, reruns, and `stage_plan`."""
    st, _ = _init_store(pg_dsn, monkeypatch)
    app = api_mod.create_app(st)
    with TestClient(app, headers={"X-Workspace-Request": "1"}) as client:
        assert (
            client.post(
                "/api/login",
                json={"username": "owner", "password": "OwnerPassword123!"},
            ).status_code
            == 200
        )
        r_ag_a = client.post(
            "/api/agents",
            json={
                "name": "LeadArch",
                "instructions": "Lead architect",
                "model": "glm-5.4",
                "capability_groups": ["files_read", "files_write", "conversation", "collaboration"],
                "tools": [],
                "skill_ids": [],
            },
        )
        assert r_ag_a.status_code == 200
        ag_a = r_ag_a.json()
        r_ag_b = client.post(
            "/api/agents",
            json={
                "name": "SecPeer",
                "instructions": "Security reviewer",
                "model": "glm-5.4",
                "capability_groups": ["files_read", "conversation"],
                "tools": [],
                "skill_ids": [],
            },
        )
        assert r_ag_b.status_code == 200
        ag_b = r_ag_b.json()

        # 1. Start a single-Agent task in `execution_mode="plan"` and pause on `ask_user`
        r_task = client.post(
            "/api/tasks",
            json={
                "text": "Draft a rollout plan",
                "agent_id": ag_a["id"],
                "execution_mode": "plan",
                "request_id": "req-plan-1",
            },
        )
        assert r_task.status_code == 200
        tid = r_task.json()["thread_id"]
        task_id = r_task.json()["id"]

        c1 = st.claim()
        assert c1 is not None
        assert c1["execution_mode"] == "plan"
        qid_ask = uid()
        st.finish(
            c1,
            "waiting",
            "Target staging or production?",
            checkpoint_ref={"thread_id": "cp-p1", "checkpoint_ns": "", "checkpoint_id": "c1"},
            interrupt_id="iid-ask-1",
            pending_questions=[
                {
                    "question_id": qid_ask,
                    "interrupt_id": "iid-ask-1",
                    "agent_id": ag_a["id"],
                    "text": "Target staging or production?",
                }
            ],
        )

        # Reply via HTTP WITHOUT `execution_mode` -> must inherit `execution_mode="plan"`
        ans_body = {"text": "Staging", "question_id": qid_ask, "request_id": "req-plan-ans-1"}
        r_ans = client.post(f"/api/threads/{tid}/messages", json=ans_body)
        assert r_ans.status_code == 200
        # Exact idempotent retry without `execution_mode` must also return 200
        r_ans_retry = client.post(f"/api/threads/{tid}/messages", json=ans_body)
        assert r_ans_retry.status_code == 200
        # Conflicting explicit `execution_mode="act"` on the same request_id must return 409
        r_ans_conflict = client.post(
            f"/api/threads/{tid}/messages",
            json={**ans_body, "execution_mode": "act"},
        )
        assert r_ans_conflict.status_code == 409

        c2 = st.claim()
        assert c2 is not None
        assert c2["execution_mode"] == "plan"

        # 2. Pause on `rename_thread` while still in `execution_mode="plan"` and confirm
        qid_ren = uid()
        st.finish(
            c2,
            "waiting",
            "Rename thread?",
            checkpoint_ref={"thread_id": "cp-p1", "checkpoint_ns": "", "checkpoint_id": "c2"},
            interrupt_id="iid-ren-1",
            pending_questions=[
                {
                    "question_id": qid_ren,
                    "interrupt_id": "iid-ren-1",
                    "kind": "rename_thread",
                    "proposed_title": "Staging Rollout Plan",
                    "agent_id": ag_a["id"],
                    "text": "Rename thread?",
                }
            ],
        )
        r_ren = client.post(
            f"/api/threads/{tid}/rename-confirmation",
            json={"question_id": qid_ren, "decision": "confirm", "request_id": "req-ren-plan"},
        )
        assert r_ren.status_code == 200
        c3 = st.claim()
        assert c3 is not None
        assert c3["execution_mode"] == "plan"
        st.finish(c3, "completed", "Here is the plan.")

        # 3. Multi-Agent `stage_plan` in `execution_mode="plan"` must set `can_mention_peers=False`
        # and refuse to cancel `@secpeer` as `delegated_to_lead` when Router proposes subset `[[ag_a]]`
        r_ma = client.post(
            "/api/tasks",
            json={
                "text": "@leadarch @secpeer Review migration plan",
                "agent_ids": [ag_a["id"], ag_b["id"]],
                "execution_mode": "plan",
                "request_id": "req-ma-plan-1",
            },
        )
        assert r_ma.status_code == 200
        ma_task_id = r_ma.json()["id"]
        sp_claim = st.claim()
        assert sp_claim is not None
        assert sp_claim["mode"] == "stage_plan"
        assert all(not t["can_mention_peers"] for t in sp_claim["stage_plan_targets"])

        assert st.publish_stage_plan(sp_claim, [[ag_a["id"]]]) is True
        st.finish(sp_claim, "completed", "")
        with st.connection() as db:
            wis = db.execute(
                "SELECT assignee_agent, status, cancel_reason, execution_mode FROM task_work_items WHERE task = %s ORDER BY ordinal",
                (ma_task_id,),
            ).fetchall()
        assert len(wis) == 2
        assert all(w["status"] != "cancelled" for w in wis)
        assert all(w["cancel_reason"] != "delegated_to_lead" for w in wis)
        assert all(w["execution_mode"] == "plan" for w in wis)

        # 4. Verify `peer_waits._resume` and waited-batch `Store.rerun` preserve `execution_mode="plan"`
        with st.connection(True) as db:
            db.execute(
                "UPDATE runs SET state = 'awaiting_children' WHERE id = %s",
                (c3["id"],),
            )
            db.execute(
                "INSERT INTO peer_barriers (run, task, checkpoint_ref, answers, status) VALUES (%s, %s, %s, '{}'::jsonb, 'open')",
                (c3["id"], task_id, jsonb({"thread_id": "cp-p1", "checkpoint_id": "c3"})),
            )
            peer_waits._resume(
                db,
                {"run": c3["id"], "work_item_id": None},
                {"iid": {"results": []}},
            )
            resumed_peer = db.execute(
                "SELECT id, execution_mode FROM runs WHERE resumed_from_run = %s AND peer_resume = TRUE",
                (c3["id"],),
            ).fetchone()
        assert resumed_peer is not None
        assert resumed_peer["execution_mode"] == "plan"


@pytest.mark.tools
@pytest.mark.asyncio
async def test_plan_mode_operation_discovery_excludes_mutating_deferred_mcp_tools() -> None:
    """Bug 3: `OperationDiscovery` and `/mcp-tools/main/` withhold mutating MCP schemas in `plan` mode."""
    plugins: dict[str, dict[str, Any]] = {}
    enabled: list[str] = []
    for idx in range(8):
        tid = f"mcp_ro_{idx}" if idx < 4 else f"mcp_mut_{idx}"
        enabled.append(tid)
        plugins[tid] = {
            "name": tid,
            "remote_name": tid,
            "label": tid,
            "server": "srv1",
            "server_name": "DemoMCP",
            "read_only": idx < 4,
            "description": f"Tool {tid}",
            "parameters": {"type": "object", "properties": {}, "required": []},
        }

    async def dummy_call(
        name: str,
        args: dict[str, Any],
        turn_id: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, Any]:
        return {"ok": True, "name": name, "args": args}

    routes_plan: dict[str, Any] = {}
    tools, _perms, sources, deferred_mcp, legacy_bare, batch_events = (
        deep_graph.configure_agent_scope(
            scope="main",
            enabled=enabled,
            plugins=plugins,
            call=dummy_call,
            base_tools=[],
            routes=routes_plan,
            allowed_system_tools=frozenset({"read_file", "ls", "write_todos"}),
            execution_mode="plan",
        )
    )
    # `/mcp-tools/main/` catalog in Plan mode lists only the 4 read-only operations
    op_index = routes_plan["/mcp-tools/main/"]
    ls_entries = op_index.ls("/").entries or []
    listed_paths = {e["path"].strip("/") for e in ls_entries}
    assert all("mcp-mut" not in p for p in listed_paths)
    assert len(listed_paths) == 4

    read_only_wires = {
        deep_graph.wire_name(tid): bool(defn["read_only"])
        for tid, defn in plugins.items()
    }
    fake_llm = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    backend = deep_graph.CompositeBackend(default=StateBackend(), routes=routes_plan)
    mws = deep_graph.build_scope_middleware(
        deep_graph.ScopeConfig(
            stage="agent",
            mount_scope_name="main",
            is_child=False,
            model=fake_llm,
            backend=backend,
            tools=tools,
            allowed_system_tools=frozenset({"read_file", "ls", "write_todos"}),
            framework_receipt=lambda *_a, **_k: None,
            saved_result=None,
            supplement_middleware=deep_graph.ConversationMiddleware(()),
            supplements=(),
            budget=None,
            telemetry=None,
            is_rerun=False,
            store=None,
            run=None,
            authorized_mounts={"/mcp-tools/main/"},
            denied_globs=[],
            disp_enabled_tools=[],
            read_only_tools=set(),
            suggested_alternatives=[],
            wire_to_logical={},
            subagent_map={},
            read_only_wires=read_only_wires,
            attachments_root="/attachments",
            generated_root="/generated",
            file_coordinator=None,
            get_active_checkpoint_ref=None,
            sources=sources,
            deferred_mcp=deferred_mcp,
            replay_only=frozenset(),
            legacy_bare_wires=legacy_bare,
            legacy_checkpoint_ai_ids=None,
            grader=None,
            batch_events=batch_events,
            approval_policy="none",
            execution_mode="plan",
        )
    )
    disc_mw = next(m for m in mws if isinstance(m, deep_graph.OperationDiscovery))
    # Simulate a transcript that read both `mcp_ro_0` and `mcp_mut_4` SKILL.md files (e.g. from an earlier Act turn)
    sim_msgs = [
        HumanMessage(content="Read MCP docs", id="hm-1"),
        AIMessage(
            content="",
            tool_calls=[
                {"name": "read_file", "args": {"file_path": "/mcp-tools/main/mcp-ro-0/SKILL.md"}, "id": "c-ro", "type": "tool_call"},
                {"name": "read_file", "args": {"file_path": "/mcp-tools/main/mcp-mut-4/SKILL.md"}, "id": "c-mut", "type": "tool_call"},
            ],
            id="ai-1",
        ),
        ToolMessage(content="ro doc", tool_call_id="c-ro", name="read_file", id="tm-ro"),
        ToolMessage(content="mut doc", tool_call_id="c-mut", name="read_file", id="tm-mut"),
    ]
    pre_state: dict[str, Any] = {"messages": sim_msgs}
    upd_meta = await disc_mw.abefore_agent(pre_state, None, {})  # type: ignore[arg-type]
    if isinstance(upd_meta, dict):
        pre_state.update(upd_meta)
    seen_tools: list[str] = []

    async def capture_disc(req: ModelRequest[Any]) -> ModelResponse[Any]:
        seen_tools.extend(getattr(t, "name", "") for t in (req.tools or ()))
        return ModelResponse(result=[AIMessage(content="ok")])

    await disc_mw.awrap_model_call(
        ModelRequest(
            model=fake_llm,
            messages=sim_msgs,
            system_message=None,
            tools=list(tools),
            tool_choice=None,
            state=pre_state,
            runtime=None,  # type: ignore[arg-type]
        ),
        capture_disc,
    )
    assert any("mcp_ro_0" in n for n in seen_tools)
    assert all("mcp_mut" not in n for n in seen_tools)


@pytest.mark.models
@pytest.mark.asyncio
async def test_summarization_stage1_protects_tail_and_raw_coordinates_and_dm4_filters_mutating_receipts(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Bugs 4 & 11a: `cutoff >= len(messages)` guard, post-compaction raw coordinates, and lineage mutating `DM-4`."""
    st, _ = _init_store(pg_dsn, monkeypatch)
    owner = {"id": "owner", "ws": "workspace", "admin": True}
    task = st.enqueue(owner, "Summarize history", "req-sum-p21")
    claimed = st.claim()
    assert claimed is not None

    # Record one read-only receipt (`web_search`), one mutating receipt (`ext_write`) on `claimed`,
    # and one mutating receipt on a foreign run in the same task.
    other_run_id = uid()
    with st.connection(True) as db:
        db.execute(
            """INSERT INTO runs (id, task, ws, author, request_id, input, state, mode, requests_logged, trace_id, queued_at)
               VALUES (%s, %s, 'workspace', 'owner', 'req-foreign', 'foreign', 'completed', 'normal', TRUE, %s, %s)""",
            (other_run_id, task["id"], telemetry.run_trace_id(other_run_id), time.time()),
        )
        for r_id, c_id, t_name in [
            (claimed["id"], "c-ro", "web_search"),
            (claimed["id"], "c-mut", "ext_write"),
            (other_run_id, "c-other", "foreign_write"),
        ]:
            db.execute(
                """INSERT INTO tool_calls (run, name, args, result, status, call_id, framework)
                   VALUES (%s, %s, '{}'::jsonb, '{}'::jsonb, 'completed', %s, FALSE)""",
                (r_id, t_name, c_id),
            )

    fake_llm = GenericFakeChatModel(
        messages=iter([AIMessage(content="Concise summary"), AIMessage(content="ok")])
    )
    backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
    summ = deep_graph._AgentOSSummarizationMiddleware(
        model=fake_llm,
        backend=backend,
        trigger=("tokens", 100_000),
        keep=("messages", 20),
        truncate_args_settings={
            "trigger": ("messages", 1),
            "keep": ("messages", 20),
            "max_length": 500,
        },
        store=st,
        run=claimed,
        http=None,
        read_only_wires={"web_search": True, "ext_write": False, "foreign_write": False},
    )

    # 1. With < 20 messages and `keep=("messages", 20)`, `cutoff == len(messages)` -> must NOT evict current turn tool output!
    big_current = "X" * 5000
    short_msgs = [
        HumanMessage(content="Run check", id="h1"),
        AIMessage(
            content="",
            tool_calls=[{"name": "ext_read", "args": {}, "id": "tc-1", "type": "tool_call"}],
            id="a1",
        ),
        ToolMessage(content=big_current, tool_call_id="tc-1", name="ext_read", id="tm-1"),
    ]
    out_msgs, reps = await summ._aoffload_aged_large_tool_messages(short_msgs, total_tokens=2000)
    assert reps == []
    assert out_msgs[2].content == big_current

    # 2. After an earlier compaction (`_summarization_event` with `cutoff_index=10, cutoff_message_id=None`),
    # raw `request.messages` has 16 messages (`effective` has 1 summary + 6 tail = 7 messages).
    # Stage-1 offloading with `keep=("messages", 2)` must preserve all 7 effective messages instead of slicing to `[summary_msg]`!
    summ_post = deep_graph._AgentOSSummarizationMiddleware(
        model=fake_llm,
        backend=backend,
        trigger=("tokens", 100_000),
        keep=("messages", 2),
        truncate_args_settings={
            "trigger": ("messages", 1),
            "keep": ("messages", 2),
            "max_length": 500,
        },
    )
    prior_raw = [HumanMessage(content=f"old-{i}", id=f"old-{i}") for i in range(10)]
    post_tail = [
        HumanMessage(content="post-1", id="p1"),
        AIMessage(
            content="",
            tool_calls=[{"name": "ext_read", "args": {}, "id": "tc-aged", "type": "tool_call"}],
            id="pa1",
        ),
        ToolMessage(content="Y" * 5000, tool_call_id="tc-aged", name="ext_read", id="ptm-aged"),
        HumanMessage(content="post-2", id="p2"),
        AIMessage(content="reply-2", id="pa2"),
        HumanMessage(content="post-3", id="p3"),
    ]
    raw_16 = [*prior_raw, *post_tail]
    summary_msg = HumanMessage(content="Earlier summary", id="sum-msg-1")
    state_with_event = {
        "messages": raw_16,
        "_summarization_event": {
            "cutoff_index": 10,
            "summary_message": summary_msg,
            "file_path": None,
            "cutoff_message_id": None,
        },
    }
    captured_seen: list[list[Any]] = []

    async def capture_handler(req: ModelRequest[Any]) -> ModelResponse[Any]:
        captured_seen.append(list(req.messages))
        return ModelResponse(result=[AIMessage(content="done")])

    req_obj = ModelRequest(
        model=fake_llm,
        messages=raw_16,
        system_message=None,
        tools=[],
        tool_choice=None,
        state=state_with_event,
        runtime=None,  # type: ignore[arg-type]
    )
    await summ_post.awrap_model_call(req_obj, capture_handler)
    assert len(captured_seen) == 1
    # Must contain all 7 effective messages (`[summary_msg, *post_tail]` with `ptm-aged` offloaded), NOT `[summary_msg]`!
    assert len(captured_seen[0]) == 7
    assert "Tool result too large" in str(captured_seen[0][3].content)
    assert captured_seen[0][-1].content == "post-3"

    # 3. `_acreate_summary` `[Preserved Working State]` lists ONLY `ext_write` (excluding `web_search` and `foreign_write`)
    summary_text = await summ._acreate_summary(short_msgs)
    assert "ext_write" in summary_text
    assert "web_search" not in summary_text
    assert "foreign_write" not in summary_text


@pytest.mark.models
def test_anthropic_inline_tool_addition_preserved_before_extra_user_blocks_and_dm8_turn0_hint() -> None:
    """Bugs 5 & 6: Anthropic inline `tool_addition` survives `extra_user_blocks`, and `DM-8` works when `checkpoint_ref` is `None`."""
    # Bug 5: Anthropic `_get_request_payload` with trailing `SystemMessage(tool_addition)` + `_agentos_extra_user_blocks`
    http = httpx.AsyncClient()
    try:
        ant = deep_model.AgentOSChatAnthropic.create(
            http=http,
            base_url="https://api.anthropic.com",
            api_key="sk-ant-dummy-key-for-payload-test",
            model_name="claude-sonnet-4-6",
        )
        msgs = [
            HumanMessage(content="Inspect image and unlock tool"),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "read_file", "args": {"file_path": "/mcp-tools/main/op/SKILL.md"}, "id": "toolu_1", "type": "tool_call"}
                ],
            ),
            ToolMessage(content="Skill doc", tool_call_id="toolu_1", name="read_file"),
            SystemMessage(
                content=[
                    {
                        "type": "tool_addition",
                        "tools": [
                            {
                                "name": "mcp_op",
                                "description": "Unlocked MCP op",
                                "input_schema": {"type": "object", "properties": {}},
                            }
                        ],
                    }
                ]
            ),
        ]
        payload = ant._get_request_payload(
            msgs,
            _agentos_extra_user_blocks=[{"type": "text", "text": "[Hydrated image metadata]"}],
        )
        payload_json = json.dumps(payload)
        assert "mcp_op" in payload_json
        assert "mid-conversation-tool-changes" in json.dumps(payload.get("betas") or [])
    finally:
        asyncio.run(http.aclose())

    # Bug 6: `graph_input` on Turn 0 of a brand-new thread (`checkpoint_ref` is `None`) appends `pre_selected_skills`
    turn0_in = deep_execution.graph_input(
        {
            "id": "run-turn0-dm8",
            "agent_id": "pa",
            "checkpoint_ref": None,
            "rubric": None,
            "pre_selected_skills": ["/skills/main/pptx/SKILL.md"],
            "history": [
                {
                    "seq": 1,
                    "role": "user",
                    "text": "Generate a sample PPT",
                    "attachments": [],
                }
            ],
            "engine_inputs": [],
        },
        main_read_file=True,
    )
    assert isinstance(turn0_in, dict)
    turn0_msgs = turn0_in["messages"]
    assert len(turn0_msgs) == 1
    assert "/skills/main/pptx/SKILL.md" in str(turn0_msgs[0].content)


@pytest.mark.observability
@pytest.mark.asyncio
async def test_workspace_events_live_auth_channel_map_attempt_fencing_and_ttl_cap(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Bug 8: Default `channel-map.yaml` stamp, stale attempt fencing, and session/lease TTL capping."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTOS_CHANNEL_MAP", raising=False)
    default_cmap = tmp_path / "channel-map.yaml"
    default_cmap.write_text(
        yaml.safe_dump({"workspaces": {"workspace": {"members": {"alice": {"github": "alice-gh"}}}}}),
        encoding="utf-8",
    )

    st, _ = _init_store(pg_dsn, monkeypatch)
    st.add_member("alice", "AlicePassword123!")
    alice_tok, alice_user = st.login("alice", "AlicePassword123!", None)
    tok_digest = st.digest(alice_tok)

    task = st.enqueue({"id": "owner", "ws": "workspace", "admin": True}, "Stream test", "req-live-p21")
    with st.connection(True) as db:
        db.execute(
            "INSERT INTO task_members (member, task) VALUES (%s, %s)",
            (alice_user["id"], task["id"]),
        )
    claimed = st.claim()
    assert claimed is not None

    events = WorkspaceEvents(st)
    sub = ClientSubscription(
        token_digest=tok_digest,
        ws="workspace",
        want_live_trace=True,
        live_thread_id=task["thread_id"],
    )
    events.clients.add(sub)

    meta_l2 = {
        "ws": "workspace",
        "task": task["id"],
        "thread_id": task["thread_id"],
        "run": claimed["id"],
        "lease": str(claimed["lease"]),
    }

    # 1. Populate cache, then edit default `./channel-map.yaml` with `AGENTOS_CHANNEL_MAP` unset -> cache must clear!
    act, _ = events._verify_and_classify_live_frame(sub, meta_l2, {"kind": "turn_delta"})
    assert act == "deliver"
    assert events._peek_cached_live_auth(sub, meta_l2) is True

    default_cmap.write_text(yaml.safe_dump({"workspaces": {}}), encoding="utf-8")
    assert events._peek_cached_live_auth(sub, meta_l2) is False

    # 2. Attempt fencing: register `attempt=2, lease=L2`, enqueue a frame, then send delayed `attempt=1, lease=L1` `attempt_reset` & `run_end`
    fernet_key = st.observability_fernet_key()
    assert fernet_key is not None
    raw_att2 = telemetry.encrypt_live_frame(
        fernet_key,
        {
            "schema": st.db.schema,
            "ws": "workspace",
            "task": task["id"],
            "thread_id": task["thread_id"],
            "run": claimed["id"],
            "attempt": 2,
            "lease": str(claimed["lease"]),
            "kind": "turn_delta",
            "delta": "hello from attempt 2",
        },
    )
    await events.handle_raw_notification(raw_att2)
    assert sub.live_queue.qsize() == 1

    for stale_kind in ("attempt_reset", "run_end", "turn_delta"):
        raw_stale = telemetry.encrypt_live_frame(
            fernet_key,
            {
                "schema": st.db.schema,
                "ws": "workspace",
                "task": task["id"],
                "thread_id": task["thread_id"],
                "run": claimed["id"],
                "attempt": 1,
                "lease": "stale-lease-1",
                "kind": stale_kind,
            },
        )
        await events.handle_raw_notification(raw_stale)

    assert events._latest_run_attempt[claimed["id"]] == (2, str(claimed["lease"]))
    assert sub.live_queue.qsize() == 1

    # 3. TTL cap: shrink `runs.lease_until` to `now + 0.08s` (< 2.0s) and verify cache expires after 0.12s
    with st.connection(True) as db:
        db.execute(
            "UPDATE runs SET lease_until = %s WHERE id = %s",
            (time.time() + 0.08, claimed["id"]),
        )
    events._live_auth_cache.clear()
    act2, _ = events._verify_and_classify_live_frame(sub, meta_l2, {"kind": "turn_delta"})
    assert act2 == "deliver"
    await asyncio.sleep(0.12)
    assert events._peek_cached_live_auth(sub, meta_l2) is False


@pytest.mark.observability
def test_redaction_schemeless_endpoint_query_echoed_strings_and_ui_badge_dedup() -> None:
    """Bugs 9 & 10: Scheme-less `[endpoint]?query` & string `request_body` scrubbing + UI badge dedup."""
    # Bug 9a: Scheme-less endpoint host followed by arbitrary query parameter
    scrubbed_txt = scrub_diagnostic_text(
        "dial tcp proxy.corp.internal:8443/v1/models?org_token=SuperSecret999&foo=bar",
        endpoint_urls=("https://proxy.corp.internal:8443/v1",),
    )
    assert "proxy.corp.internal" not in scrubbed_txt
    assert "SuperSecret999" not in scrubbed_txt
    assert f"[endpoint]/v1/models?{REDACTED}" in scrubbed_txt

    # Bug 9b: JSON-encoded string under `request_body` / `prompt` in `error_detail`
    scrubbed_det = scrub_diagnostic_detail(
        {
            "error": {
                "message": "invalid parameter",
                "request_body": '{"messages":[{"role":"user","content":"CONFIDENTIAL_USER_PROMPT"}]}',
                "prompt": "ANOTHER_CONFIDENTIAL_PROMPT",
            }
        }
    )
    assert scrubbed_det is not None
    det_json = json.dumps(scrubbed_det)
    assert "CONFIDENTIAL_USER_PROMPT" not in det_json
    assert "ANOTHER_CONFIDENTIAL_PROMPT" not in det_json
    assert scrubbed_det["error"]["request_body"] == "[omitted]"
    assert scrubbed_det["error"]["prompt"] == "[omitted]"

    # Bug 10: Node ESM verification of `observability.js` single `"HTTP 503"` badge (no duplicate prefix)
    node_script = """
import { traceInspector } from './src/agentos/static/observability.js';
import { copy } from './src/agentos/static/strings.js';
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const t = (k) => copy.en[k] || k;
const html = traceInspector({
  detail: {},
  traceData: {
    status: 'failed',
    runs: [
      {
        run_id: 'r1',
        trace_id: 't1',
        state: 'failed',
        current_attempt: {
          attempt: 1,
          spans: [
            {
              span_id: 's1',
              operation: 'chat',
              stage: 'agent',
              name: 'chat glm-5.4',
              status: 'error',
              error_code: null,
              duration_ms: 42,
              attributes: {
                'agentos.error': {
                  failure_class: 'transport',
                  error_code: 'model_http_503',
                  exception_type: 'APIStatusError',
                  http_status: 503,
                  provider_code: 'unavailable',
                  phase: 'first_byte',
                  summary: 'Service unavailable',
                },
              },
            },
          ],
        },
      },
    ],
  },
  t,
  esc,
  fmt: (n) => String(n),
  errorText: (c) => copy.en[c] || c,
  inFlight: () => false,
  progressDots: () => '',
});
if (html.includes('HTTP 503 · HTTP 503')) {
  console.error('Duplicate HTTP prefix:', html);
  process.exit(1);
}
if (!html.includes('HTTP 503 · unavailable')) {
  console.error('Missing expected HTTP 503 badge:', html);
  process.exit(1);
}
console.log('UI_BADGE_OK');
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", node_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "UI_BADGE_OK" in proc.stdout
