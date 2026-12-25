"""Integration tests for Gemini Decision models (`DM-01` through `DM-07`)."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_channels import _create_channel_task
from test_deep_worker import instruction, reply

from agentos.api import create_app
from agentos.channels import ChannelPoller
from agentos.crypto import encrypt_secret
from agentos.general_tools import external_wire_name
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store, uid


def _login(api: TestClient, username: str = "owner", password: str = "testing-secret") -> dict[str, Any]:
    resp = api.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


@pytest.fixture
def dm_workspace(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    master = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", master)
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("alice", "alice-secret")
    try:
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as owner_api:
            _login(owner_api, "owner", "testing-secret")
            yield store, owner_api
    finally:
        store.close()


def _decision_json_response(
    answers: dict[str, dict[str, Any]],
    *,
    input_tokens: int = 148,
    cached_tokens: int = 40,
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "answers": answers,
            "usage": {
                "total_input_tokens": input_tokens,
                "total_cached_tokens": cached_tokens,
                "total_output_tokens": 0,
                "total_tokens": input_tokens,
            },
        },
    )


def test_dm01_decision_connection_crud_role_separation_and_static_hashes(
    dm_workspace: Any,
) -> None:
    store, owner_api = dm_workspace

    # Downgrade kind constraint to pre-decision check and verify idempotent schema upgrade
    with store.connection(True) as db:
        db.execute(
            "ALTER TABLE model_connection_revisions DROP CONSTRAINT IF EXISTS model_connection_revisions_kind_check"
        )
        db.execute(
            "ALTER TABLE model_connection_revisions ADD CONSTRAINT legacy_kind_chk CHECK (kind IN ('chat', 'image'))"
        )
        db.execute("DELETE FROM agentos_schema_migrations")
    store.initialize_schema()
    store.initialize_schema()

    chat_conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Default",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18190/v1",
            "model": "gpt-5.4-mini",
            "api_key": "sk-chat-secret-123456",
            "default": True,
        },
    )
    assert chat_conn.status_code == 200, chat_conn.text
    chat_id = chat_conn.json()["id"]

    img_conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Image Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18190",
            "model": "gemini-2.5-flash-image",
            "api_key": "AIzaSyImageSecret123456",
            "input_media": [],
            "default": False,
        },
    )
    assert img_conn.status_code == 200, img_conn.text
    img_id = img_conn.json()["id"]

    # Reject invalid protocol or non-empty input_media on kind="decision"
    bad_proto = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Bad Decision Proto",
            "kind": "decision",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18190/v1",
            "model": "gemini-decision-2",
            "default": True,
        },
    )
    assert bad_proto.status_code == 422

    bad_media = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Bad Decision Media",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18190",
            "model": "gemini-decision-2",
            "input_media": ["image"],
            "default": True,
        },
    )
    assert bad_media.status_code == 422

    dec_conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18190",
            "model": "models/gemini-decision-2",
            "api_key": "AIzaSyDecisionSecret123456",
            "input_media": [],
            "input_price": 0.15,
            "cached_input_price": 0.03,
            "output_price": 0.0,
            "default": True,
        },
    )
    assert dec_conn.status_code == 200, dec_conn.text
    dec_body = dec_conn.json()
    dec_id = dec_body["id"]
    assert dec_body["kind"] == "decision"
    assert dec_body["model"] == "gemini-decision-2"
    assert dec_body["is_decision_default"] is True
    assert dec_body["is_default"] is False

    # Verify chat default and decision default coexist and no secrets leak to owner or member
    catalog = owner_api.get("/api/models").raise_for_status().json()
    by_id = {c["id"]: c for c in catalog}
    assert by_id[chat_id]["is_default"] is True
    assert by_id[chat_id]["is_decision_default"] is False
    assert by_id[dec_id]["is_default"] is False
    assert by_id[dec_id]["is_decision_default"] is True
    assert "AIzaSyDecisionSecret" not in json.dumps(catalog)

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as member_api:
        _login(member_api, "alice", "alice-secret")
        m_cat = member_api.get("/api/models").raise_for_status().json()
        assert any(c["id"] == dec_id and c["is_decision_default"] is True for c in m_cat)
        forbidden = member_api.post(
            "/api/model-connections",
            json={
                "name": "Forbidden",
                "kind": "decision",
                "protocol": "gemini",
                "base_url": "http://127.0.0.1:18190",
                "model": "gemini-decision-2",
            },
        )
        assert forbidden.status_code == 403

    # Reject binding a decision connection to any Agent chat, fallback, or image slot
    for bad_field in ("model_connection", "fallback_model_connection", "image_model_connection"):
        resp = owner_api.post(
            "/api/agents",
            json={
                "name": f"Misbound {bad_field}",
                "instructions": "Test",
                "tools": [],
                bad_field: dec_id,
            },
        )
        assert resp.status_code == 422, (bad_field, resp.text)

    # Reject flipping an active chat default or Agent-bound image connection to kind="decision"
    flip_chat = owner_api.put(
        f"/api/model-connections/{chat_id}",
        json={
            "name": "Chat Default",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18190",
            "model": "gemini-decision-2",
        },
    )
    assert flip_chat.status_code == 422

    bound_agent = owner_api.post(
        "/api/agents",
        json={
            "name": "Image Agent",
            "instructions": "Draw.",
            "tools": [],
            "model_connection": chat_id,
            "image_model_connection": img_id,
        },
    )
    assert bound_agent.status_code == 200, bound_agent.text
    flip_img = owner_api.put(
        f"/api/model-connections/{img_id}",
        json={
            "name": "Image Studio",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18190",
            "model": "gemini-decision-2",
        },
    )
    assert flip_img.status_code == 422

    # Verify static asset cache-busting ?v= hashes and EN/ZH localization keys
    static_dir = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    workspace_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    ws_digest12 = hashlib.sha256((static_dir / "workspace.js").read_bytes()).hexdigest()[:12]
    assert f"workspace.js?v={ws_digest12}" in index_html, "Stale hash for workspace.js"
    for mod_name in ("strings.js", "models.js"):
        digest12 = hashlib.sha256((static_dir / mod_name).read_bytes()).hexdigest()[:12]
        assert f"{mod_name}?v={digest12}" in workspace_js, f"Stale hash for {mod_name}"
    strings_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    assert "Decision routing" in strings_js
    assert "决策路由" in strings_js


@pytest.mark.asyncio
async def test_dm02_zero_output_metering_trace_spans_and_outage_fallback(
    dm_workspace: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_MODEL_URL", "http://127.0.0.1:18191/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "sk-chat-123")
    store, owner_api = dm_workspace
    _tok, owner = store.login("owner", "testing-secret", None)

    chat_c = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Main",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18191/v1",
            "model": "gpt-5.4-mini",
            "api_key": "sk-chat-123",
            "default": True,
        },
    ).raise_for_status().json()
    dec_c = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Decision Main",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18191",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "input_price": 0.20,
            "cached_input_price": 0.05,
            "output_price": 0.0,
            "default": True,
        },
    ).raise_for_status().json()

    sec_agent = store.save_agent(
        owner,
        {
            "name": "Security Auditor",
            "instructions": "Audit Kubernetes Ingress TLS and NetworkPolicies.",
            "tools": [],
            "model_connection": chat_c["id"],
        },
    )

    decision_should_fail = False
    route_decision_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal route_decision_calls
        if request.url.path.endswith("/v1beta/decisions"):
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["model"] == "models/gemini-decision-2"
            if "route" in payload["questions"]:
                route_decision_calls += 1
            if decision_should_fail:
                return httpx.Response(503, json={"error": {"message": "Decision overloaded"}})
            answers: dict[str, dict[str, Any]] = {}
            for qk, qdef in payload["questions"].items():
                if qdef["type"] == "choice" and "route" in qk:
                    answers[qk] = {
                        "type": "choice",
                        "choice": sec_agent["id"],
                        "confidence": 0.94,
                        "probabilities": {sec_agent["id"]: 0.94, "general": 0.06},
                    }
            return _decision_json_response(answers, input_tokens=160, cached_tokens=40)

        body = json.loads(request.content.decode("utf-8"))
        tools = body.get("tools") or []
        tool_names = [t["function"]["name"] for t in tools if "function" in t]
        if "RouteSelectionOutput" in tool_names:
            return reply(
                instruction("RouteSelectionOutput", {"agent_id": sec_agent["id"]}, "router-1")
            )
        return reply({"content": "Ingress TLS audit complete."})

    http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        worker = Worker(store, ChatModel(http), None)
        # Run 1: Decision routing succeeds with output = 0 metering
        sub1 = store.enqueue(owner, "Audit the Kubernetes Ingress TLS settings", "req-dm02-1")
        while await worker.once():
            pass
        t1 = store.thread(owner, sub1["thread_id"])
        assert t1["status"] == "completed"
        assert t1["agent_id"] == sec_agent["id"]
        assert route_decision_calls == 1

        with store.connection() as db:
            dec_rev = int(
                db.execute(
                    "SELECT current_revision FROM model_connections WHERE id = %s",
                    (dec_c["id"],),
                ).fetchone()["current_revision"]
            )
            mc = db.execute(
                "SELECT * FROM model_calls WHERE model = 'gemini-decision-2' ORDER BY seq ASC LIMIT 1"
            ).fetchone()
            assert mc is not None
            assert int(mc["input"]) == 160
            assert int(mc["output"]) == 0
            assert int(mc["cached_input"]) == 40
            assert int(mc["price_revision"]) == dec_rev

            sp = db.execute(
                "SELECT * FROM trace_spans WHERE operation = 'decision' AND stage = 'decision'"
            ).fetchone()
            assert sp is not None
            assert sp["status"] == "ok"

        # Run 2: Decision endpoint returns HTTP 503 -> zero SDK retry delay + seamless fallback
        decision_should_fail = True
        route_decision_calls = 0
        sub2 = store.enqueue(owner, "Audit the NetworkPolicy egress rules", "req-dm02-2")
        while await worker.once():
            pass
        t2 = store.thread(owner, sub2["thread_id"])
        assert t2["status"] == "completed"
        assert t2["agent_id"] == sec_agent["id"]
        assert route_decision_calls == 1  # No exponential-backoff SDK retries on 503
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm03_turn0_routing_sticky_topk_mcp_promotion_and_reasoning_effort(
    dm_workspace: Any,
) -> None:
    store, owner_api = dm_workspace
    _tok, owner = store.login("owner", "testing-secret", None)

    chat_c = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Reasoning Chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18192/v1",
            "model": "o3-mini",
            "api_key": "sk-chat-123",
            "default": True,
        },
    ).raise_for_status().json()
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18192",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    # Seed an active MCP server with 8 tools (>= LAZY_MCP_THRESHOLD = 8)
    srv_id = "mcp_gh_srv"
    tool_ids: list[str] = []
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (id, ws, name, url, auth, github, deleted)
               VALUES (%s, 'workspace', 'GitHub MCP', 'https://mcp.example.test/sse', 'none', FALSE, FALSE)""",
            (srv_id,),
        )
        for idx, tname in enumerate(
            (
                "list_prs",
                "get_pr_diff",
                "list_comments",
                "merge_pr",
                "close_issue",
                "list_labels",
                "get_commit",
                "list_checks",
            )
        ):
            tid = f"mcp:{srv_id}:{tname}"
            tool_ids.append(tid)
            db.execute(
                """INSERT INTO mcp_tools (id, server, name, description, schema, active, read_only)
                   VALUES (%s, %s, %s, %s, %s, TRUE, %s)""",
                (
                    tid,
                    srv_id,
                    tname,
                    f"GitHub tool {tname}",
                    json.dumps({"type": "object", "properties": {}}),
                    idx != 3,
                ),
            )

    gh_agent = store.save_agent(
        owner,
        {
            "name": "GitHub Reviewer",
            "instructions": "Inspect pull requests and review comments.",
            "tools": tool_ids,
            "model_connection": chat_c["id"],
            "reasoning_enabled": True,
            "default_reasoning_effort": "low",
        },
    )
    want_promoted = sorted(
        [
            external_wire_name(f"mcp:{srv_id}:list_prs"),
            external_wire_name(f"mcp:{srv_id}:list_comments"),
        ]
    )

    preflight_calls = 0
    seen_chat_tools: list[list[str]] = []
    seen_efforts: list[str | None] = []
    fail_after_first_tool = True

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal preflight_calls, fail_after_first_tool
        if request.url.path.endswith("/v1beta/decisions"):
            payload = json.loads(request.content.decode("utf-8"))
            qs = payload["questions"]
            if "route" in qs:
                return _decision_json_response(
                    {
                        "route": {
                            "type": "choice",
                            "choice": gh_agent["id"],
                            "confidence": 0.93,
                            "probabilities": {gh_agent["id"]: 0.93, "general": 0.07},
                        }
                    }
                )
            if any(k.startswith("tool_") for k in qs):
                preflight_calls += 1
                ans: dict[str, dict[str, Any]] = {}
                for qk, qdef in qs.items():
                    if qk == "reasoning_effort":
                        ans[qk] = {
                            "type": "choice",
                            "choice": "high" if preflight_calls == 1 else "low",
                            "confidence": 0.88,
                            "probabilities": {"high": 0.88, "medium": 0.09, "low": 0.03},
                        }
                    elif qdef["type"] == "noul":
                        instr = qdef["instructions"]
                        # If called a second time on rerun, flip scores to detect any cache churn!
                        if preflight_calls == 1 and any(w in instr for w in want_promoted):
                            ans[qk] = {"type": "noul", "noul": 0.91, "confidence": 0.91}
                        elif preflight_calls > 1:
                            ans[qk] = {"type": "noul", "noul": 0.95, "confidence": 0.95}
                        else:
                            ans[qk] = {"type": "noul", "noul": 0.12, "confidence": 0.88}
                return _decision_json_response(ans)
            return _decision_json_response({})

        body = json.loads(request.content.decode("utf-8"))
        offered = [
            t["function"]["name"]
            for t in (body.get("tools") or [])
            if isinstance(t, dict) and "function" in t
        ]
        seen_chat_tools.append(offered)
        seen_efforts.append(body.get("reasoning_effort"))
        msgs = body.get("messages") or []
        has_tool_msg = any(m.get("role") == "tool" for m in msgs)
        if not has_tool_msg:
            return reply(instruction("tool_search", {"query": "list", "kind": "mcp"}, "call-ts-1"))
        if fail_after_first_tool:
            return httpx.Response(400, json={"error": {"message": "Simulated fatal turn-1 abort"}})
        # Verify tool_search reported pre-unlocked tools as callable_now=True
        tool_out = next(str(m.get("content") or "") for m in msgs if m.get("role") == "tool")
        for w in want_promoted:
            assert w in tool_out
        return reply({"content": "PR review list inspected cleanly."})

    http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        worker = Worker(store, ChatModel(http), None)
        sub = store.enqueue(
            owner,
            "List open pull requests and check review comments on org/repo",
            "req-dm03-1",
        )
        while await worker.once():
            pass
        failed_task = store.thread(owner, sub["thread_id"])
        assert failed_task["status"] == "failed"
        assert preflight_calls == 1
        assert seen_efforts[0] == "high"
        turn0_tools = seen_chat_tools[0]
        for w in want_promoted:
            assert w in turn0_tools
        assert external_wire_name(f"mcp:{srv_id}:close_issue") not in turn0_tools

        # Now rerun from checkpoint -> must reuse persisted pre_unlocked_mcp_wires without calling preflight again!
        fail_after_first_tool = False
        owner_api.post(
            f"/api/tasks/{sub['id']}/rerun",
            json={"request_id": "req-dm03-rerun"},
        ).raise_for_status()
        while await worker.once():
            pass
        done_task = store.thread(owner, sub["thread_id"])
        assert done_task["status"] == "completed"
        assert preflight_calls == 1
        assert seen_chat_tools[-1] == turn0_tools
        assert seen_efforts[-1] == "high"
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm04_multi_agent_stage_topology_preclassification_and_fallback(
    dm_workspace: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_MODEL_URL", "http://127.0.0.1:18193/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "sk-chat-123")
    store, owner_api = dm_workspace
    _tok, owner = store.login("owner", "testing-secret", None)

    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Default",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18193/v1",
            "model": "gpt-5.4-mini",
            "api_key": "sk-chat-123",
            "default": True,
        },
    ).raise_for_status()
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18193",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    next_topology = ("parallel_all", 0.91)
    llm_planner_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal llm_planner_calls
        if request.url.path.endswith("/v1beta/decisions"):
            choice_val, conf_val = next_topology
            return _decision_json_response(
                {
                    "topology": {
                        "type": "choice",
                        "choice": choice_val,
                        "confidence": conf_val,
                        "probabilities": {choice_val: conf_val},
                    }
                }
            )
        llm_planner_calls += 1
        return reply(
            instruction(
                "StagePlanOutput",
                {"stages": [["security"], ["perf"]]},
                "plan-fallback-1",
            )
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        chat = ChatModel(http)
        targets = [
            {"id": "security", "handle": "security", "name": "Security", "instructions": "Audit auth", "can_mention_peers": True},
            {"id": "perf", "handle": "perf", "name": "Perf", "instructions": "Audit latency", "can_mention_peers": True},
        ]
        sub = store.enqueue(owner, "Bootstrap task for stage planner", "req-dm04", agent="general")
        claimed = store.claim()
        assert claimed is not None

        stages_par, err_par = await chat.plan_stages(
            store,
            claimed,
            "@security @perf review independently in parallel",
            targets,
        )
        assert stages_par == [["security", "perf"]]
        assert err_par is None
        assert llm_planner_calls == 0

        next_topology = ("sequential_forward", 0.89)
        stages_seq, err_seq = await chat.plan_stages(
            store,
            claimed,
            "@security audit OAuth first, then @perf benchmark",
            targets,
        )
        assert stages_seq == [["security"], ["perf"]]
        assert err_seq is None
        assert llm_planner_calls == 0

        next_topology = ("parallel_all", 0.40)  # Below 0.65 confidence -> fallback to generative planner
        stages_fb, err_fb = await chat.plan_stages(
            store,
            claimed,
            "@security @perf coordinate conditional handoff",
            targets,
        )
        assert stages_fb == [["security"], ["perf"]]
        assert err_fb is None
        assert llm_planner_calls == 1
        del sub
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm05_watchdog_semantic_no_progress_adjudication(
    dm_workspace: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")
    store, owner_api = dm_workspace
    _tok, owner = store.login("owner", "testing-secret", None)

    chat_c = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Default",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18194/v1",
            "model": "gpt-5.4-mini",
            "api_key": "sk-chat-123",
            "default": True,
        },
    ).raise_for_status().json()
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18194",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    investigator = store.save_agent(
        owner,
        {
            "name": "Codebase Investigator",
            "instructions": "Search directory layout thoroughly before answering.",
            "tools": [],
            "model_connection": chat_c["id"],
        },
    )

    verdict = "making_progress"
    seen_supervisor_nudges = 0
    turn_idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_supervisor_nudges, turn_idx
        if request.url.path.endswith("/v1beta/decisions"):
            payload = json.loads(request.content.decode("utf-8"))
            qs = payload["questions"]
            if "watchdog" in qs:
                return _decision_json_response(
                    {
                        "watchdog": {
                            "type": "choice",
                            "choice": verdict,
                            "confidence": 0.89,
                            "probabilities": {verdict: 0.89},
                        }
                    }
                )
            return _decision_json_response({})

        body = json.loads(request.content.decode("utf-8"))
        msgs = body.get("messages") or []
        if any("[Watchdog hint (" in str(m.get("content") or "") for m in msgs):
            seen_supervisor_nudges += 1
        turn_idx += 1
        # Execute 5 consecutive `write_todos` turns (crosses syntactic no_progress nudge streak=4)
        if turn_idx <= 5:
            return reply(
                instruction(
                    "write_todos",
                    {
                        "todos": [
                            {
                                "content": f"Synthesize step {turn_idx}",
                                "status": "in_progress",
                            }
                        ]
                    },
                    f"todo-call-{turn_idx}",
                )
            )
        return reply({"content": "Investigation complete."})

    http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        worker = Worker(store, ChatModel(http), None)
        # Run 1: making_progress -> suppresses false-positive supervisor nudge
        sub1 = store.enqueue(owner, "Investigate directory layout", "req-dm05-1", agent=investigator["id"])
        while await worker.once():
            pass
        assert store.thread(owner, sub1["thread_id"])["status"] == "completed"
        assert seen_supervisor_nudges == 0
        with store.connection() as db:
            wd_span = db.execute(
                """SELECT attributes FROM trace_spans
                   WHERE task = %s AND operation = 'watchdog'
                     AND attributes->>'agentos.watchdog.decision_verdict' = 'making_progress'""",
                (sub1["id"],),
            ).fetchone()
            assert wd_span is not None

        # Run 2: semantic_loop -> enforces supervisor nudge on turn 5
        verdict = "semantic_loop"
        seen_supervisor_nudges = 0
        turn_idx = 0
        sub2 = store.enqueue(owner, "Repeat unproductive ls loop", "req-dm05-2", agent=investigator["id"])
        while await worker.once():
            pass
        assert store.thread(owner, sub2["thread_id"])["status"] == "completed"
        assert seen_supervisor_nudges >= 1
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm06_prefinish_side_effect_claim_vs_receipt_guard(
    dm_workspace: Any,
) -> None:
    store, owner_api = dm_workspace
    _tok, owner = store.login("owner", "testing-secret", None)

    chat_c = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Default",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18195/v1",
            "model": "gpt-5.4-mini",
            "api_key": "sk-chat-123",
            "default": True,
        },
    ).raise_for_status().json()
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18195",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    writer_agent = store.save_agent(
        owner,
        {
            "name": "Release Writer",
            "instructions": "Write requested files accurately.",
            "tools": [],
            "model_connection": chat_c["id"],
        },
    )

    chat_turns = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_turns
        if request.url.path.endswith("/v1beta/decisions"):
            payload = json.loads(request.content.decode("utf-8"))
            qs = payload["questions"]
            if "claims_mutation" in qs:
                return _decision_json_response(
                    {
                        "claims_mutation": {"type": "noul", "noul": 0.92, "confidence": 0.92},
                        "receipt_alignment": {
                            "type": "score",
                            "score": 0.1,
                            "confidence": 0.90,
                            "probabilities": {"0": 0.90, "1": 0.10, "2": 0.0},
                        },
                    }
                )
            return _decision_json_response({})

        chat_turns += 1
        if chat_turns == 1:
            return reply(
                {"content": "I have created /release_notes.md and opened PR #42 for deployment."}
            )
        return reply(
            {
                "content": (
                    "Correction: no file write or external PR mutation was executed yet; "
                    "here is the proposed draft text instead."
                )
            }
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        worker = Worker(store, ChatModel(http), None)
        sub = store.enqueue(owner, "Draft release notes", "req-dm06-1", agent=writer_agent["id"])
        while await worker.once():
            pass
        task_view = store.thread(owner, sub["thread_id"])
        assert task_view["status"] == "completed"
        assert chat_turns == 2
        assistant_msgs = [m["text"] for m in task_view["messages"] if m["role"] == "assistant"]
        assert any("Correction: no file write" in m for m in assistant_msgs)
        with store.connection() as db:
            ev = db.execute(
                "SELECT data FROM run_events WHERE kind = 'decision_receipt_guard'"
            ).fetchone()
            assert ev is not None
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm07_github_channel_polite_ack_noise_triage(
    dm_workspace: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, owner_api = dm_workspace

    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18196",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        "users:\n"
        "  alice: gh-alice\n"
        "repositories:\n"
        "  demo/billing:\n"
        "    developers:\n"
        "      - alice\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))

    task_row = _create_channel_task(
        store,
        owner_id="owner",
        repo="demo/billing",
        item_number=17,
        item_kind="pr",
    )
    now_ts = time.time()
    iso_comment_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts + 5))

    ch_id = uid()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO event_channels (
                   id, ws, provider, name, agent_id, trigger_handle, events, repositories,
                   secret, secret_revision, interval_seconds, enabled, next_due, created
               ) VALUES (%s, 'workspace', 'github', 'Billing PRs', 'general', 'super-agent',
                         %s, %s, %s, 'rev-1', 30, TRUE, %s, %s)""",
            (
                ch_id,
                json.dumps(["pr_mention", "issue_mention"]),
                json.dumps(["demo/billing"]),
                encrypt_secret("ghp_testChannelSecretToken123456", context="event_channels"),
                now_ts - 5,
                now_ts - 60,
            ),
        )
        for feed in ("items", "issue_comments", "pull_comments"):
            db.execute(
                """INSERT INTO channel_cursors (channel, repo, feed, baseline_ts, cursor_ts)
                   VALUES (%s, 'demo/billing', %s, %s, %s)""",
                (ch_id, feed, now_ts - 10, now_ts - 10),
            )

    def _gh_and_decision_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/v1beta/decisions"):
            payload = json.loads(request.content.decode("utf-8"))
            inp = payload["input"]
            if "thanks, looks great" in inp.lower():
                return _decision_json_response(
                    {
                        "triage": {
                            "type": "choice",
                            "choice": "non_actionable_ack",
                            "confidence": 0.94,
                            "probabilities": {
                                "non_actionable_ack": 0.94,
                                "actionable_request": 0.06,
                            },
                        }
                    }
                )
            return _decision_json_response(
                {
                    "triage": {
                        "type": "choice",
                        "choice": "actionable_request",
                        "confidence": 0.96,
                        "probabilities": {
                            "actionable_request": 0.96,
                            "non_actionable_ack": 0.04,
                        },
                    }
                }
            )
        if path.endswith("/issues/comments"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 9001,
                        "body": "@super-agent thanks, looks great!",
                        "created_at": iso_comment_ts,
                        "updated_at": iso_comment_ts,
                        "html_url": "https://github.com/demo/billing/pull/17#issuecomment-9001",
                        "issue_url": "https://api.github.com/repos/demo/billing/issues/17",
                        "user": {"login": "gh-alice"},
                    },
                    {
                        "id": 9002,
                        "body": "@super-agent please check why the HSTS header is missing on /health",
                        "created_at": iso_comment_ts,
                        "updated_at": iso_comment_ts,
                        "html_url": "https://github.com/demo/billing/pull/17#issuecomment-9002",
                        "issue_url": "https://api.github.com/repos/demo/billing/issues/17",
                        "user": {"login": "gh-alice"},
                    },
                ],
            )
        if re.search(r"/(issues|pulls)/17$", path):
            return httpx.Response(
                200,
                json={
                    "number": 17,
                    "title": "PR #17: Checkout fix",
                    "state": "open",
                    "merged": False,
                    "created_at": iso_comment_ts,
                    "updated_at": iso_comment_ts,
                    "pull_request": {},
                    "user": {"login": "gh-alice"},
                },
            )
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(_gh_and_decision_handler))
    try:
        poller = ChannelPoller(store, http)
        assert await poller.once() is True

        with store.connection() as db:
            ignored_rows = [
                str(r["event_key"])
                for r in db.execute(
                    """SELECT event_key FROM channel_events
                       WHERE ws = 'workspace' AND repo = 'demo/billing'
                         AND event_key LIKE 'ignored_non_actionable:%%'"""
                ).fetchall()
            ]
            assert ignored_rows == ["ignored_non_actionable:issue_comment:9001"]

            queued_runs = db.execute(
                "SELECT id, input FROM runs WHERE task = %s AND mode = 'channel' ORDER BY seq ASC",
                (task_row["id"],),
            ).fetchall()
            assert len(queued_runs) == 1
            assert "HSTS header" in str(queued_runs[0]["input"])
            assert "thanks, looks great" not in str(queued_runs[0]["input"])
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_dm08_decision_bounds_budget_cooldown_dm6_lineage_multiturn_and_ui_contracts(
    dm_workspace: Any,
) -> None:
    from langchain_core.messages import AIMessage

    from agentos import decision_model, deep_execution, deep_graph, deep_model
    from agentos.telemetry import root_run_span_id

    store, owner_api = dm_workspace
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18197",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    # 1) >256 KiB HTTP 200 response rejected cleanly without raising
    oversized_body = b'{"answers": {"q": {"type": "noul", "noul": 0.8, "confidence": 0.9}}, "pad": "' + (
        b"x" * 300_000
    ) + b'"}'
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=oversized_body))
    ) as big_http:
        res_big = await decision_model.evaluate_workspace_decisions(
            store,
            big_http,
            ws="workspace",
            input_text="Check oversized body cap",
            questions={"q": {"type": "noul", "instructions": "Test?"}},
            purpose="oversized_test",
        )
        assert res_big is None

    # 2) Non-finite / out-of-range numeric & token values clamped safely + RunBudget & root_run_span_id parity
    task_info = store.enqueue(
        {"id": "owner", "ws": "workspace"}, "Test decision budget & bounds", "req-dm08-1"
    )
    claimed = store.claim()
    assert claimed is not None
    budget = deep_model.RunBudget(max_input_tokens=50_000, max_model_calls=10, max_run_seconds=60)

    weird_payload = (
        '{"answers": {"q_noul": {"type": "noul", "noul": 1.8, "confidence": -0.4}, '
        '"q_bad": "not-a-dict"}, '
        '"usage": {"total_input_tokens": 200, "total_cached_tokens": 999}}'
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                content=weird_payload.encode("utf-8"),
                headers={"content-type": "application/json"},
            )
        )
    ) as weird_http:
        res_weird = await decision_model.evaluate_workspace_decisions(
            store,
            weird_http,
            ws="workspace",
            input_text="Check clamping and budget",
            questions={"q_noul": {"type": "noul", "instructions": "Need tool?"}},
            run=claimed,
            budget=budget,
            purpose="bounds_test",
        )
        assert res_weird is not None
        assert res_weird.nouls["q_noul"].noul == 1.0
        assert res_weird.nouls["q_noul"].confidence == 0.0
        assert res_weird.input_tokens == 200
        assert res_weird.cached_tokens == 200
        assert budget.calls_reserved == 1
        assert budget.input_tokens_settled == 200

    with store.connection() as db:
        mr_ev = db.execute(
            "SELECT data FROM run_events WHERE run = %s AND kind = 'model_response'",
            (claimed["id"],),
        ).fetchone()
        assert mr_ev is not None
        assert mr_ev["data"].get("request_id") == mr_ev["data"].get("call_id")

        sp_row = db.execute(
            "SELECT parent_span_id, attributes FROM trace_spans WHERE run = %s AND stage = 'decision'",
            (claimed["id"],),
        ).fetchone()
        assert sp_row is not None
        assert sp_row["parent_span_id"] == root_run_span_id(
            str(claimed["id"]), str(claimed["lease"])
        )
        assert sp_row["attributes"].get("gen_ai.usage.cache_read_input_tokens") == 200

    # 3) Failed decision call marks model_attempt_failed non_fatal=True & rolls back RunBudget reservation,
    #    and HTTP 429 with run=None opens cooldown respected on subsequent run=None poll!
    quota_hits = 0

    def _fail_429(req: httpx.Request) -> httpx.Response:
        nonlocal quota_hits
        quota_hits += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "120"},
            json={"error": {"message": "Quota exceeded for decision quota"}},
            request=req,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_429)) as q_http:
        res_fail_run = await decision_model.evaluate_workspace_decisions(
            store,
            q_http,
            ws="workspace",
            input_text="Trigger 429",
            questions={"q": {"type": "noul", "instructions": "Test?"}},
            run=claimed,
            budget=budget,
            purpose="fail_test",
        )
        assert res_fail_run is None
        assert budget.calls_reserved == 1  # rolled back failed decision reservation!
        assert quota_hits == 1

        # Subsequent run=None call (e.g. ChannelPoller DM-7) MUST honor active cooldown without hitting network!
        res_poll = await decision_model.evaluate_workspace_decisions(
            store,
            q_http,
            ws="workspace",
            input_text="Channel poll during cooldown",
            questions={"q": {"type": "noul", "instructions": "Test?"}},
            run=None,
            purpose="channel_triage",
        )
        assert res_poll is None
        assert quota_hits == 1

    with store.connection(True) as db:
        fail_ev = db.execute(
            "SELECT data FROM run_events WHERE run = %s AND kind = 'model_attempt_failed'",
            (claimed["id"],),
        ).fetchone()
        assert fail_ev is not None and fail_ev["data"].get("non_fatal") is True
        db.execute("DELETE FROM model_cooldowns")

    # 4) DM-6 PreFinishReceiptGuardMiddleware:
    #    a) Pure read-only Agent -> _has_mutating_tools is False (0 HTTP requests)
    ro_guard = deep_graph.PreFinishReceiptGuardMiddleware(
        store=store,
        run=claimed,
        http=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: (_ for _ in ()).throw(AssertionError("Read-only agent called DM-6!"))
            )
        ),
        telemetry=None,
        allowed_system_tools=frozenset({"read_file", "grep", "glob", "write_todos", "send_update"}),
        mutating_external_wires=frozenset(),
    )
    assert ro_guard._has_mutating_tools is False

    #    b) Mutating Agent that completed `write_todos` ONLY must STILL trigger DM-6 on unbacked claim!
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO tool_calls (run, model_turn, call_id, name, args, result, status)
               VALUES (%s, 't1', 'c_todo', 'write_todos', '{}'::jsonb, '{}'::jsonb, 'completed')""",
            (claimed["id"],),
        )
    dm6_hits = 0

    def _dm6_handler(req: httpx.Request) -> httpx.Response:
        nonlocal dm6_hits
        dm6_hits += 1
        return _decision_json_response(
            {
                "claims_mutation": {"type": "noul", "noul": 0.92, "confidence": 0.95},
                "receipt_alignment": {
                    "type": "score",
                    "score": 0.1,
                    "confidence": 0.93,
                    "probabilities": {"0": 0.9, "1": 0.1, "2": 0.0},
                },
            }
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_dm6_handler)) as dm6_http:
        mut_guard = deep_graph.PreFinishReceiptGuardMiddleware(
            store=store,
            run=claimed,
            http=dm6_http,
            telemetry=None,
            allowed_system_tools=frozenset({"read_file", "write_file", "write_todos"}),
            mutating_external_wires=frozenset(),
        )
        verdict = await mut_guard.aafter_agent(
            {"messages": [AIMessage(content="I have created /report.md and saved all updates.")]},
            runtime=None,  # type: ignore[arg-type]
        )
        assert dm6_hits == 1
        assert verdict is not None and verdict.get("jump_to") == "model"

        # c) Continuation Run whose ancestor Run completed `write_file` must recognize lineage receipt & skip DM-6!
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO tool_calls (run, model_turn, call_id, name, args, result, status)
                   VALUES (%s, 't1', 'c_wf', 'write_file', '{}'::jsonb, '{}'::jsonb, 'completed')""",
                (claimed["id"],),
            )
            child_run_id = "run_dm6_child"
            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, mode,
                       resumed_from_run, budget_owner, agent_id, version, trace_id, queued_at
                   ) VALUES (
                       %s, %s, 'workspace', 'owner', 'req-dm6-child', 'Yes', 'running', 'reply',
                       %s, %s, 'general', 1, 'tr_dm6_child', 200.0
                   )""",
                (child_run_id, task_info["id"], claimed["id"], claimed["id"]),
            )
            child_row = db.execute("SELECT * FROM runs WHERE id = %s", (child_run_id,)).fetchone()
            assert child_row is not None
        child_guard = deep_graph.PreFinishReceiptGuardMiddleware(
            store=store,
            run=dict(child_row),
            http=dm6_http,
            telemetry=None,
            allowed_system_tools=frozenset({"read_file", "write_file"}),
            mutating_external_wires=frozenset(),
        )
        child_verdict = await child_guard.aafter_agent(
            {"messages": [AIMessage(content="I created /report.md as you confirmed.")]},
            runtime=None,  # type: ignore[arg-type]
        )
        assert child_verdict is None
        assert dm6_hits == 1  # No extra DM-6 call because ancestor write_file receipt exists!

    # 5) Multi-turn DM-1b monotonic union + Turn 2+ DM-3 effort selection
    plugins = {
        f"srv:tool_{i}": {
            "server": "srv",
            "remote_name": f"tool_{i}",
            "label": f"Tool {i}",
            "description": f"MCP tool {i}",
            "read_only": True,
        }
        for i in range(10)
    }
    enabled_tools = list(plugins.keys())
    pf_calls = 0

    def _pf_handler(req: httpx.Request) -> httpx.Response:
        nonlocal pf_calls
        pf_calls += 1
        body = json.loads(req.content.decode("utf-8"))
        if "Turn 1 hello" in body["input"]:
            return _decision_json_response(
                {
                    "tool_0": {"type": "noul", "noul": 0.85, "confidence": 0.9},
                    "reasoning_effort": {
                        "type": "choice",
                        "choice": "low",
                        "confidence": 0.9,
                        "probabilities": {"low": 0.9, "medium": 0.08, "high": 0.02},
                    },
                }
            )
        return _decision_json_response(
            {
                "tool_2": {"type": "noul", "noul": 0.91, "confidence": 0.92},
                "reasoning_effort": {
                    "type": "choice",
                    "choice": "high",
                    "confidence": 0.88,
                    "probabilities": {"low": 0.02, "medium": 0.10, "high": 0.88},
                },
            }
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_pf_handler)) as pf_http:
        fake_chat = ChatModel(pf_http)
        from agentos.telemetry import RunTelemetry

        run_t1 = {
            **dict(claimed),
            "input": "Turn 1 hello",
            "engine_inputs": [{"text": "Turn 1 hello"}],
            "reasoning_enabled": True,
            "reasoning_effort": None,
        }
        telem = RunTelemetry.from_run(store, run_t1)
        w_t1 = await deep_execution._run_turn0_decision_preflight(
            store,
            fake_chat,
            run=run_t1,
            telemetry=telem,
            branch_tid="tid:general",
            enabled=enabled_tools,
            plugins=plugins,
            main_read_ok=True,
            is_checkpoint_resume=False,
        )
        assert w_t1 == frozenset({external_wire_name("srv:tool_0")})
        assert run_t1["reasoning_effort"] == "low"
        assert pf_calls == 1

        # Continuation resume reuses exact persisted set without a network call
        run_resume = {
            **dict(claimed),
            "input": "Turn 1 hello",
            "reasoning_enabled": True,
            "reasoning_effort": None,
        }
        w_res = await deep_execution._run_turn0_decision_preflight(
            store,
            fake_chat,
            run=run_resume,
            telemetry=telem,
            branch_tid="tid:general",
            enabled=enabled_tools,
            plugins=plugins,
            main_read_ok=True,
            is_checkpoint_resume=True,
        )
        assert w_res == frozenset({external_wire_name("srv:tool_0")})
        assert run_resume["reasoning_effort"] == "low"
        assert pf_calls == 1

        # Turn 2 new user prompt monotonically unions tool_2 onto tool_0 and selects "high" effort!
        run_t2 = {
            **dict(claimed),
            "input": "Turn 2 deep security audit",
            "engine_inputs": [{"text": "Turn 2 deep security audit"}],
            "reasoning_enabled": True,
            "reasoning_effort": None,
        }
        w_t2 = await deep_execution._run_turn0_decision_preflight(
            store,
            fake_chat,
            run=run_t2,
            telemetry=telem,
            branch_tid="tid:general",
            enabled=enabled_tools,
            plugins=plugins,
            main_read_ok=True,
            is_checkpoint_resume=False,
        )
        assert w_t2 == frozenset(
            {external_wire_name("srv:tool_0"), external_wire_name("srv:tool_2")}
        )
        assert run_t2["reasoning_effort"] == "high"
        assert pf_calls == 2

    # 6) Static JS contracts for non_fatal model_attempt_failed, context_window.disabled, effortAuto, and traceStageDecision
    static_root = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    ws_js = (static_root / "workspace.js").read_text(encoding="utf-8")
    obs_js = (static_root / "observability.js").read_text(encoding="utf-8")
    str_js = (static_root / "strings.js").read_text(encoding="utf-8")
    assert "non_fatal" in ws_js
    assert "context_window.disabled = locksGemini" in ws_js
    assert "effortAuto" in ws_js and "effortAuto" in str_js
    assert "traceStageDecision" in obs_js and "traceStageDecision" in str_js


@pytest.mark.asyncio
async def test_dm09_turn0_bound_skill_pre_hinting_dm8(
    dm_workspace: Any,
) -> None:
    from agentos import deep_execution
    from agentos.telemetry import RunTelemetry

    store, owner_api = dm_workspace
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18198",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionKey123",
            "default": True,
        },
    ).raise_for_status()

    task_info = store.enqueue(
        {"id": "owner", "ws": "workspace"}, "Generate a 3-slide PPT deck", "req-dm09-1"
    )
    assert task_info["id"]
    claimed = store.claim()
    assert claimed is not None

    bound_skills = [
        {"name": "pptx", "version": 1, "description": "Create and validate PowerPoint (.pptx) decks"},
        {"name": "sql-audit", "version": 1, "description": "Audit PostgreSQL migration locks"},
    ]
    pf_calls = 0

    def _dm8_handler(req: httpx.Request) -> httpx.Response:
        nonlocal pf_calls
        pf_calls += 1
        body = json.loads(req.content.decode("utf-8"))
        assert "skill_0" in body["questions"] and "skill_1" in body["questions"]
        return _decision_json_response(
            {
                "skill_0": {"type": "noul", "noul": 0.93, "confidence": 0.95},
                "skill_1": {"type": "noul", "noul": 0.12, "confidence": 0.90},
            }
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_dm8_handler)) as dm8_http:
        run_row = {
            **dict(claimed),
            "input": "Generate a 3-slide PPT deck",
            "engine_inputs": [{"text": "Generate a 3-slide PPT deck"}],
        }
        telem = RunTelemetry.from_run(store, run_row)
        await deep_execution._run_turn0_decision_preflight(
            store,
            ChatModel(dm8_http),
            run=run_row,
            telemetry=telem,
            branch_tid="tid:general",
            enabled=[],
            plugins={},
            main_read_ok=True,
            is_checkpoint_resume=False,
            bound_skills=bound_skills,
        )
        assert pf_calls == 1
        assert run_row.get("pre_selected_skills") == ["/skills/main/pptx/SKILL.md"]


@pytest.mark.asyncio
async def test_med_decision_span_records_redacted_error_diagnostic(
    dm_workspace: Any,
) -> None:
    from agentos import decision_model
    from agentos.telemetry import RunTelemetry

    store, owner_api = dm_workspace
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Decision MED",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18198",
            "model": "gemini-decision-2",
            "api_key": "AIzaSyDecisionMedSecret123456",
            "default": True,
        },
    ).raise_for_status()

    task_info = store.enqueue(
        {"id": "owner", "ws": "workspace"}, "Decision diagnostic test", "req-med-dec-1"
    )
    claimed = store.claim()
    assert claimed is not None
    telem = RunTelemetry.from_run(store, claimed)

    def _fail_503(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            headers={"x-goog-request-id": "req_dec_med_503"},
            json={
                "error": {
                    "code": 503,
                    "status": "UNAVAILABLE",
                    "message": "Decision overloaded at http://127.0.0.1:18198/v1beta?key=AIzaSyDecisionLeak12345678901234",
                }
            },
            request=req,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_503)) as d_http:
        res = await decision_model.evaluate_workspace_decisions(
            store,
            d_http,
            ws="workspace",
            input_text="Check decision failure span",
            questions={"q": {"type": "noul", "instructions": "Test?"}},
            run=claimed,
            telemetry=telem,
            purpose="med_test",
        )
        assert res is None

    store.finish(claimed, "completed", "Done")
    traces = owner_api.get(f"/api/threads/{task_info['thread_id']}/traces").raise_for_status().json()
    dec_span = next(
        s for s in traces["runs"][0]["current_attempt"]["spans"] if s["operation"] == "decision"
    )
    assert dec_span["status"] == "error"
    assert dec_span["error_code"] == "decision_http_503"
    err_attr = dec_span["attributes"]["agentos.error"]
    assert err_attr["http_status"] == 503
    assert err_attr["provider_code"] == "UNAVAILABLE"
    assert err_attr["request_id"] == "req_dec_med_503"
    assert "Decision overloaded" in err_attr["summary"]
    assert dec_span["payload"]["error_detail"]["error"]["status"] == "UNAVAILABLE"
    dumped = json.dumps(dec_span, ensure_ascii=False)
    assert "127.0.0.1:18198" not in dumped
    assert "AIzaSyDecisionLeak12345678901234" not in dumped

