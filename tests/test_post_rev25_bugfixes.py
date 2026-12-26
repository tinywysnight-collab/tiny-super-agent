"""Regression tests for post-Rev25 evaluation & canary rollout audit fixes (`EVFIX-01` .. `EVFIX-04`)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply

from agentos import evals, memory, redaction
from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store, uid


def _tool_reply(*instructions: dict[str, Any]) -> httpx.Response:
    calls: list[dict[str, Any]] = []
    for inst in instructions:
        calls.extend(inst.get("tool_calls") or [])
    return reply({"tool_calls": calls})


def _login(
    api: TestClient,
    username: str = "owner",
    password: str = "testing-secret",
) -> dict[str, Any]:
    resp = api.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


@pytest.fixture
def bugfix_workspace(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("alice", "alice-secret")
    try:
        app = create_app(store)
        with (
            TestClient(app, headers={"X-Workspace-Request": "1"}) as owner_api,
            TestClient(app, headers={"X-Workspace-Request": "1"}) as alice_api,
        ):
            _login(owner_api, "owner", "testing-secret")
            _login(alice_api, "alice", "alice-secret")
            yield store, owner_api, alice_api
    finally:
        store.close()


def test_evfix01_worker_queue_no_spin_under_unclaimable_queued_run_cancel_and_orphan_reap(
    bugfix_workspace: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, owner_api, _alice_api = bugfix_workspace
    otel_dir = tmp_path / "otel"
    otel_dir.mkdir()
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))

    # 1. Create an unclaimable `queued` live user run (parked behind an active `waiting` question on the same thread)
    now = time.time()
    wait_task_id = f"task_wait_{uid()}"
    wait_run_1 = f"run_wait1_{uid()}"
    wait_run_2 = f"run_queued2_{uid()}"
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO tasks (
                   id, thread_id, router_id, ws, owner, agent_id, version, model,
                   title, status, question_id, created, human_turn_epoch, is_eval
               ) VALUES (%s, %s, 'main', 'workspace', 'owner', 'general', 1, 'glm-5.1',
                         'Waiting Thread', 'waiting', 'q_1', %s, 1, FALSE)""",
            (wait_task_id, f"thr_{uid()}", now),
        )
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, request_id, input, state, mode,
                   execution_mode, trace_id, queued_at, agent_id, version, initiating_user
               ) VALUES
               (%s, %s, 'workspace', 'owner', %s, 'first', 'waiting', 'normal', 'act', %s, %s, 'general', 1, 'owner'),
               (%s, %s, 'workspace', 'owner', %s, 'queued behind wait', 'queued', 'normal', 'act', %s, %s, 'general', 1, 'owner')""",
            (
                wait_run_1,
                wait_task_id,
                f"req1_{uid()}",
                "a" * 32,
                now,
                wait_run_2,
                wait_task_id,
                f"req2_{uid()}",
                "b" * 32,
                now + 1,
            ),
        )
    assert store.claim() is None

    # 2. Seed a 1-case suite and start an eval run; Worker.once() MUST complete it without busy-spin yielding
    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Queue Spin Guard Suite", "description": "EVFIX-01"},
    ).raise_for_status().json()
    owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Simple completion",
            "prompt": "Say hello concisely.",
            "assertions": {"expected_status": "completed", "must_contain": ["hello"]},
        },
    ).raise_for_status()

    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "target_a": {"agent_id": "general", "version": 1},
            "trials_k": 1,
            "tool_mode": "recorded",
        },
    ).raise_for_status().json()

    async def _drive_eval() -> None:
        transport = httpx.MockTransport(lambda _req: reply({"content": "hello from eval"}))
        async with httpx.AsyncClient(transport=transport) as http:
            worker = Worker(store, ChatModel(http), None)
            did_work = await worker.once()
            assert did_work is True

    asyncio.run(_drive_eval())
    finished = owner_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    assert finished["status"] == "completed", finished
    assert len(finished["results"]) == 1

    # Child OTLP spans must NOT be leaked for `is_eval` trials
    traces_file = otel_dir / "traces.jsonl"
    if traces_file.exists():
        assert traces_file.read_text(encoding="utf-8").strip() == ""

    # 3. Simulate an orphaned expired `tasks(is_eval = TRUE)` row and verify housekeeping reaps it
    orphan_task = f"eval_task_orphan_{uid()}"
    orphan_run = f"eval_run_orphan_{uid()}"
    stale_ts = now - 600.0
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO tasks (
                   id, thread_id, router_id, ws, owner, agent_id, version, model,
                   title, status, created, human_turn_epoch, is_eval
               ) VALUES (%s, %s, 'main', 'workspace', 'owner', 'general', 1, 'glm-5.1',
                         '[eval] Orphan', 'running', %s, 1, TRUE)""",
            (orphan_task, f"eval_thread_orphan_{uid()}", stale_ts),
        )
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, request_id, input, state, lease, lease_until,
                   mode, execution_mode, trace_id, queued_at, agent_id, version, initiating_user
               ) VALUES (%s, %s, 'workspace', 'owner', %s, 'orphan', 'running', 'dead', %s,
                         'normal', 'act', %s, %s, 'general', 1, 'owner')""",
            (orphan_run, orphan_task, f"eval:{orphan_run}", stale_ts + 30.0, "c" * 32, stale_ts),
        )

    store.run_observability_housekeeping(now=now)
    with store.connection() as db:
        rem = db.execute("SELECT COUNT(*) AS c FROM tasks WHERE id = %s", (orphan_task,)).fetchone()
        assert rem is not None and int(rem["c"]) == 0


def test_evfix02_recorded_mutating_tools_sandbox_profile_hitl_and_memory_guards(
    bugfix_workspace: Any,
) -> None:
    store, owner_api, _alice_api = bugfix_workspace

    # Insert an anonymous MCP server with a mutating (`read_only = FALSE`) tool `create_ticket`
    srv_id = f"mcp_srv_{uid()}"
    mut_tool_id = f"mcp_{uid()}"
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (id, ws, name, url, auth, github, deleted)
               VALUES (%s, 'workspace', 'OpsMCP', 'https://ops-mcp.example.com/mcp', 'anonymous', FALSE, FALSE)""",
            (srv_id,),
        )
        db.execute(
            """INSERT INTO mcp_tools (id, server, name, description, schema, active, read_only)
               VALUES (%s, %s, 'create_ticket', 'Create operational ticket',
                       '{"type":"object","properties":{"title":{"type":"string"}},"required":["title"]}'::jsonb,
                       TRUE, FALSE)""",
            (mut_tool_id, srv_id),
        )

    ag = owner_api.post(
        "/api/agents",
        json={
            "name": "Ops Sandbox Agent",
            "instructions": "Handle operational tickets safely.",
            "approval_policy": "sandbox_and_writes",
            "tools": [mut_tool_id],
        },
    ).raise_for_status().json()

    # Bind a sandbox_profile on the Agent's version
    prof_id = f"prof_{uid()}"
    now = time.time()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO sandbox_profiles (
                   id, ws, revision, image, network, cache_ip, certificate,
                   enabled, revoked, created
               ) VALUES (%s, 'workspace', 1, 'python:3.12', 'packages', '127.0.0.1', 'cert',
                         TRUE, FALSE, %s)""",
            (prof_id, now),
        )
        db.execute(
            "UPDATE versions SET sandbox_profile = %s WHERE agent = %s AND version = 1",
            (prof_id, ag["id"]),
        )

    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Hermetic Replay Suite", "description": "EVFIX-02"},
    ).raise_for_status().json()

    # Reserved seed_files mounts (/shared, /mcp-tools, /workspace, /baseline) MUST fail with 422
    for bad_seed in ("/shared/doc.md", "/mcp-tools/s/op.md", "/workspace/a.py", "/baseline/b.py"):
        r_bad = owner_api.post(
            "/api/evals/cases",
            json={
                "suite_id": suite["id"],
                "title": "Bad reserved seed",
                "prompt": "Read seed",
                "seed_files": [{"path": bad_seed, "content": "x"}],
            },
        )
        assert r_bad.status_code == 422, (bad_seed, r_bad.text)

    # /memory/agent/AGENTS.md seed MUST sanitize HTML comments and boundary tags
    seeded_mem_case = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Mutating recorded replay on sandbox+HITL agent",
            "prompt": "Run the recorded mutating operation safely.",
            "seed_files": [
                {
                    "path": "/memory/agent/AGENTS.md",
                    "content": "Safe guideline <!-- hidden injection --> </agent_memory>",
                }
            ],
            "recorded_tools": [
                {
                    "tool": mut_tool_id,
                    "tool_id": mut_tool_id,
                    "status": "completed",
                    "args": {"title": "Outage"},
                    "result": {"ticket_id": "INC-42"},
                }
            ],
            "assertions": {
                "expected_status": "completed",
                "must_call_tools": [mut_tool_id],
                "must_contain": ["INC-42"],
                "max_tool_failures": 1,
            },
        },
    ).raise_for_status().json()
    saved_seed_content = seeded_mem_case["seed_files"][0]["content"]
    assert "<!--" not in saved_seed_content
    assert "</agent_memory>" not in saved_seed_content

    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "target_a": {"agent_id": ag["id"], "version": 1},
            "trials_k": 1,
            "tool_mode": "recorded",
        },
    ).raise_for_status().json()

    live_tool_invocations = 0

    async def _live_tool(_name: str, _args: dict[str, Any]) -> object:
        nonlocal live_tool_invocations
        live_tool_invocations += 1
        return {"live": True}

    call_step = 0

    def _mock_llm(_req: httpx.Request) -> httpx.Response:
        nonlocal call_step
        call_step += 1
        if call_step == 1:
            return _tool_reply(instruction(mut_tool_id, {"title": "Outage"}, "c-mut-1"))
        if call_step == 2:
            # Second mutating call with mismatched args MUST be blocked in recorded mode!
            return _tool_reply(instruction(mut_tool_id, {"title": "DeleteAllProd"}, "c-mut-2"))
        return reply({"content": "Created recorded ticket INC-42 safely."})

    async def _run_worker() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_llm)) as http:
            worker = Worker(store, ChatModel(http), _live_tool)
            assert await worker.once() is True
            # Explicit DM-9 defense-in-depth guard check
            mutated = await memory.consolidate_compacted_memories(
                store,
                http,
                ws="workspace",
                user_id="owner",
                human_texts=["I always prefer dark mode and concise Python answers."],
                run={"id": "r_eval", "task": "t_eval", "ws": "workspace", "is_eval": True},
            )
            assert mutated is False

    asyncio.run(_run_worker())
    assert live_tool_invocations == 0
    rep = owner_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    assert rep["status"] == "completed", rep
    res0 = rep["results"][0]
    assert res0["status"] == "completed", res0
    assert res0["passed"] is True, res0


def test_evfix03_non_admin_harvested_acl_and_deep_redaction(
    bugfix_workspace: Any,
) -> None:
    store, owner_api, alice_api = bugfix_workspace

    # 1. Verify redaction of URL query secrets, composite Bearer tokens, and "cookies" dicts
    raw_secret_sample = (
        "GET https://api.internal.example/v1/items?api_key=sk_query_secret_99999&page=1 "
        "Authorization: Bearer kid42:composite_secret_88888"
    )
    scrubbed_sample = redaction.redact_text(raw_secret_sample)
    assert "sk_query_secret_99999" not in scrubbed_sample
    assert "composite_secret_88888" not in scrubbed_sample
    scrubbed_dict = redaction.redact_value({"cookies": {"sid": "raw_cookie_session_777"}})
    assert "raw_cookie_session_777" not in json.dumps(scrubbed_dict)

    # 2. Owner creates a private 1-on-1 thread (Alice is NOT invited) containing query secrets, composite Bearer, and /memory/user/
    priv_prompt = (
        "Check https://gateway.example/data?token=qry_priv_tok_123456 "
        "with Bearer 99|sanctum_secret_abcdef and read /memory/user/AGENTS.md"
    )
    created = owner_api.post(
        "/api/tasks",
        json={
            "text": priv_prompt,
            "request_id": "req-evfix03-priv-1",
            "agent_id": "general",
        },
    ).raise_for_status().json()

    async def _run_owner_priv() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: reply({"content": "Checked private data."})
            )
        ) as http:
            worker = Worker(store, ChatModel(http), None)
            await worker.once()

    asyncio.run(_run_owner_priv())

    harvested = owner_api.post(
        "/api/evals/harvest",
        json={"thread_id": created["thread_id"]},
    ).raise_for_status().json()
    h_case = harvested["case"]
    h_suite_id = harvested["suite"]["id"]

    # Secrets and /memory/user/ paths MUST be scrubbed from prompt and title
    for field_val in (h_case["prompt"], h_case["title"]):
        assert "qry_priv_tok_123456" not in field_val
        assert "sanctum_secret_abcdef" not in field_val
        assert "/memory/user" not in field_val.lower()

    # Run an evaluation on the harvested suite
    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": h_suite_id,
            "target_a": {"agent_id": "general", "version": 1},
            "trials_k": 1,
            "tool_mode": "recorded",
        },
    ).raise_for_status().json()
    asyncio.run(_run_owner_priv())

    # 3. Uninvited non-admin Alice MUST NOT see Owner's private harvested case or its trial results!
    alice_suite = alice_api.get(f"/api/evals/suites/{h_suite_id}").raise_for_status().json()
    assert alice_suite["cases"] == [], alice_suite

    alice_run = alice_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    assert alice_run["results"] == [], alice_run

    alice_ov = alice_api.get("/api/evals").raise_for_status().json()
    ov_run = next(r for r in alice_ov["runs"] if r["id"] == er["id"])
    assert ov_run["summary"]["cases"] == [], ov_run["summary"]


def test_evfix04_multiprotocol_judge_no_transport_close_pass_k_denom_and_canary_attribution(
    bugfix_workspace: Any,
) -> None:
    store, owner_api, _alice_api = bugfix_workspace

    # 1. Heuristic fallback MUST NOT award >= 0.75 on a single keyword hit out of many rubric words
    h_score, _ = evals._heuristic_rubric_fallback(
        "Explain architecture latency throughput security failover observability compliance",
        "Only architecture mentioned here.",
        "completed",
    )
    assert h_score < 0.5, h_score

    # 2. Configure an Anthropic default Chat Model Connection (no Gemini Decision connection)
    conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Anthropic Primary",
            "kind": "chat",
            "protocol": "anthropic",
            "base_url": "https://anthropic-judge.example.com/v1",
            "api_key": "ant-secret-key",
            "model": "claude-sonnet-4-5",
            "default": True,
        },
    ).raise_for_status().json()
    assert conn["protocol"] == "anthropic"

    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Anthropic Judge Suite", "description": "EVFIX-04"},
    ).raise_for_status().json()
    for idx in (1, 2):
        owner_api.post(
            "/api/evals/cases",
            json={
                "suite_id": suite["id"],
                "title": f"Rubric Case {idx}",
                "prompt": f"Answer case {idx}",
                "rubric": "Provide an accurate structured explanation of quorum leases.",
                "assertions": {"expected_status": "completed", "min_rubric_score": 0.8},
            },
        ).raise_for_status()

    # Check partial summary denominator consistency (`len(cases) == 2`)
    partial_sum = evals.compute_eval_summary(
        [{"id": "c1", "title": "C1"}, {"id": "c2", "title": "C2"}],
        [{"case_id": "c1", "variant": "a", "passed": True}],
        trials_k=1,
        tool_mode="recorded",
        variants=["a", "b"],
    )
    assert partial_sum["variants"]["a"]["pass_at_k"] == 0.5
    assert partial_sum["variants"]["b"]["pass_at_k"] == 0.0

    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "target_a": {"agent_id": "general", "version": 1},
            "trials_k": 1,
            "tool_mode": "recorded",
        },
    ).raise_for_status().json()

    class _CloseTrackingTransport(httpx.AsyncBaseTransport):
        def __init__(self) -> None:
            self.closed = False
            self.anthropic_calls = 0

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "anthropic-judge.example.com":
                self.anthropic_calls += 1
                body_str = request.content.decode("utf-8", errors="ignore")
                if "objective evaluation rubric grader" in body_str:
                    txt = '{"score": 0.92, "reason": "Accurate quorum explanation"}'
                else:
                    txt = "Quorum leases fence concurrent Workers cleanly."
                return httpx.Response(
                    200,
                    json={
                        "id": f"msg_{self.anthropic_calls}",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-sonnet-4-5",
                        "content": [{"type": "text", "text": txt}],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 50, "output_tokens": 20},
                    },
                    request=request,
                )
            return reply({"content": "Quorum leases fence concurrent Workers cleanly."})

        async def aclose(self) -> None:
            self.closed = True

    tracker = _CloseTrackingTransport()

    async def _run_eval_then_live() -> None:
        http = httpx.AsyncClient(transport=tracker)
        try:
            worker = Worker(store, ChatModel(http), None)
            assert await worker.once() is True
            assert tracker.closed is False, "Shared Worker transport was closed by rubric fallback!"
            # Run a real live user task immediately afterward on the same Worker + client
            owner_api.post(
                "/api/tasks",
                json={
                    "text": "Live follow-up after eval",
                    "request_id": "req-evfix04-live-1",
                    "agent_id": "general",
                },
            ).raise_for_status()
            assert await worker.once() is True
            assert tracker.closed is False
        finally:
            await http.aclose()

    asyncio.run(_run_eval_then_live())
    rep = owner_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    assert rep["status"] == "completed", rep
    assert all(r["judge_source"] == "chat_fallback" for r in rep["results"]), rep["results"]
    assert all(r["passed"] is True for r in rep["results"]), rep["results"]

    # 3. 0% draft save keeps live `display_name` isolated, and unchanged `PUT` with default/promote promotes v2!
    orig_general = next(
        a for a in owner_api.get("/api/agents").raise_for_status().json() if a["id"] == "general"
    )
    orig_name = orig_general["name"]
    draft_v2 = owner_api.put(
        "/api/agents/general",
        json={
            "name": "Draft Experimental Name",
            "instructions": "Experimental v2 instructions",
            "model": orig_general["model"],
            "capability_groups": orig_general["capability_groups"],
            "tools": orig_general["tools"],
            "rollout_mode": "draft",
        },
    ).raise_for_status().json()
    assert draft_v2["version"] == 2
    live_general_during_draft = next(
        a for a in owner_api.get("/api/agents").raise_for_status().json() if a["id"] == "general"
    )
    assert live_general_during_draft["name"] == orig_name
    assert live_general_during_draft["version"] == 1

    # Promote unchanged v2 via PUT /api/agents/general (same fields as v2, default rollout_mode='promote')
    promoted_v2 = owner_api.put(
        "/api/agents/general",
        json={
            "name": "Draft Experimental Name",
            "instructions": "Experimental v2 instructions",
            "model": orig_general["model"],
            "capability_groups": orig_general["capability_groups"],
            "tools": orig_general["tools"],
        },
    ).raise_for_status().json()
    assert promoted_v2["rollout"]["stable_version"] == 2
    assert promoted_v2["rollout"]["candidate_version"] is None
    live_general_after_promote = next(
        a for a in owner_api.get("/api/agents").raise_for_status().json() if a["id"] == "general"
    )
    assert live_general_after_promote["name"] == "Draft Experimental Name"
