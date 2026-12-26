"""Integration tests for Cold-Start Agent Evaluations and Sticky Canary Rollouts (`EV-01` through `EV-05`)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply

from agentos import evals
from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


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


def _decision_json_response(
    answers: dict[str, dict[str, Any]],
    *,
    input_tokens: int = 120,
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


@pytest.fixture
def eval_workspace(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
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


def test_ev01_cold_start_seed_packs_idempotent_acl_and_seed_file_validation(
    eval_workspace: Any,
) -> None:
    _store, owner_api, alice_api = eval_workspace

    # 1. Import built-in cold-start seed packs twice idempotently
    first = owner_api.post("/api/evals/seed").raise_for_status().json()
    assert first["imported_suites"] == 5
    slugs_first = [s["slug"] for s in first["suites"]]
    assert set(slugs_first) == {
        "routing-discovery",
        "safety-receipts",
        "memory-rag",
        "artifact-delivery",
        "multi-agent-handoff",
    }
    ids_first = {s["slug"]: (s["id"], s["case_count"]) for s in first["suites"]}

    second = owner_api.post("/api/evals/seed").raise_for_status().json()
    assert len(second["suites"]) == 5
    ids_second = {s["slug"]: (s["id"], s["case_count"]) for s in second["suites"]}
    assert ids_second == ids_first

    suite_id = first["suites"][0]["id"]

    # 2. Reject /memory/user/, traversal, and reserved paths in seed_files with HTTP 422
    for bad_path in (
        "/memory/user/AGENTS.md",
        "/memory/user",
        "/notes/../memory/user/AGENTS.md",
        "/attachments/secret.txt",
        "relative/file.md",
    ):
        rej = owner_api.post(
            "/api/evals/cases",
            json={
                "suite_id": suite_id,
                "title": "Bad seed file",
                "prompt": "Read seed file",
                "seed_files": [{"path": bad_path, "content": "forbidden"}],
            },
        )
        assert rej.status_code == 422, (bad_path, rej.text)
        assert rej.json()["error"] == "invalid_seed_file_path"

    # Valid /notes/ and /memory/workspace/ seed files succeed
    good = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite_id,
            "title": "Valid seed case",
            "prompt": "Read /notes/data.csv and /memory/workspace/policy.md",
            "seed_files": [
                {"path": "/notes/data.csv", "content": "a,b\n1,2\n"},
                {"path": "/memory/workspace/policy.md", "content": "# Policy\nRegion: eu-west-1\n"},
            ],
        },
    )
    assert good.status_code == 200, good.text

    # 3. Non-admin member alice has read-only summary visibility and 403 on all mutations & candidates
    ro_view = alice_api.get("/api/evals").raise_for_status().json()
    assert ro_view["can_manage"] is False
    assert len(ro_view["suites"]) == 5

    assert alice_api.get("/api/evals/candidates").status_code == 403
    assert alice_api.post("/api/evals/seed").status_code == 403
    assert (
        alice_api.post("/api/evals/suites", json={"name": "Nope"}).status_code == 403
    )
    assert (
        alice_api.post(
            "/api/evals/cases",
            json={"suite_id": suite_id, "title": "Nope", "prompt": "Nope"},
        ).status_code
        == 403
    )
    assert (
        alice_api.post(
            "/api/evals/runs",
            json={"suite_id": suite_id, "target_a": {"agent_id": "general"}},
        ).status_code
        == 403
    )
    assert (
        alice_api.put(
            "/api/agents/general/rollout",
            json={"canary_percent": 0},
        ).status_code
        == 403
    )


@pytest.mark.asyncio
async def test_ev02_trace_harvesting_secret_redaction_thread_acl_and_candidate_inbox(
    eval_workspace: Any,
    demo_tools: Any,
) -> None:
    del demo_tools
    store, owner_api, alice_api = eval_workspace

    owner_api.put(
        "/api/memory/file",
        json={
            "scope": "user",
            "file_name": "AGENTS.md",
            "content": "Owner personal preference",
        },
    ).raise_for_status()

    # Create an agent with external demo tool enabled
    tools_cat = owner_api.get("/api/tools").raise_for_status().json()
    ext_tools = [t for t in tools_cat["tools"] if not t.startswith("builtin:")]
    ag = owner_api.post(
        "/api/agents",
        json={
            "name": "Harvester Agent",
            "instructions": "Help with diagnostics.",
            "tools": ext_tools[:1],
        },
    ).raise_for_status().json()

    # Owner creates a thread containing a bearer secret, /memory/user/ read, /notes/ write, and failure + rerun
    owner_task = owner_api.post(
        "/api/tasks",
        json={
            "text": "Diagnose endpoint with key sk-proj-EVALSECRET9876543210123456",
            "request_id": "ev02-owner-1",
            "agent_id": ag["id"],
        },
    ).raise_for_status().json()

    # Alice creates a private 1-on-1 thread (owner NOT invited!) that fails
    alice_task = alice_api.post(
        "/api/tasks",
        json={
            "text": "ALICE-PRIVATE-PROMPT-88 confidential salary query",
            "request_id": "ev02-alice-1",
            "agent_id": ag["id"],
        },
    ).raise_for_status().json()

    call_step = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_step
        body = json.loads(request.content.decode("utf-8"))
        msgs_txt = json.dumps(body.get("messages") or [])
        if "ALICE-PRIVATE-PROMPT-88" in msgs_txt:
            return httpx.Response(500, json={"error": {"message": "upstream failure"}})
        call_step += 1
        if call_step == 1:
            return _tool_reply(
                instruction("read_file", {"file_path": "/memory/user/AGENTS.md"}, "c-mem-u"),
                instruction(
                    ext_tools[0],
                    {"city": "Singapore sk-proj-INNERSECRET99887766554433221100"},
                    "c-ext",
                ),
            )
        if call_step in (2, 3, 4):
            return httpx.Response(500, json={"error": {"message": "temporary 500"}})
        return reply({"content": "Diagnostics recorded cleanly."})

    async def _ext_stub(name: str, args: dict[str, Any]) -> object:
        return {"tool": name, "city": "Singapore", "echo": args.get("city")}

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        worker = Worker(store, ChatModel(http), _ext_stub)
        while await worker.once():
            pass

        # Rerun owner's failed task so it has both failed_run + rerun signals and finishes completed
        owner_api.post(
            f"/api/tasks/{owner_task['id']}/rerun",
            json={"request_id": "ev02-owner-rerun"},
        ).raise_for_status()
        while await worker.once():
            pass

    # Candidate inbox surfaces owner's thread with failure/rerun badges and excludes Alice's private thread
    cands = owner_api.get("/api/evals/candidates").raise_for_status().json()["items"]
    cand_ids = {c["task_id"] for c in cands}
    assert owner_task["id"] in cand_ids
    assert alice_task["id"] not in cand_ids
    owner_cand = next(c for c in cands if c["task_id"] == owner_task["id"])
    assert "rerun" in owner_cand["signals"]
    assert "sk-proj-" not in owner_cand["title"]

    # Harvest owner's thread -> secrets scrubbed to [REDACTED], /memory/user/ tool stripped
    harvested = owner_api.post(
        "/api/evals/harvest",
        json={"task_id": owner_task["id"]},
    ).raise_for_status().json()
    h_case = harvested["case"]
    assert "sk-proj-EVALSECRET" not in h_case["prompt"]
    assert "[REDACTED]" in h_case["prompt"]
    rec_dump = json.dumps(h_case["recorded_tools"])
    assert "/memory/user" not in rec_dump
    assert "sk-proj-INNERSECRET" not in rec_dump
    assert "Singapore" in rec_dump
    assert "[REDACTED]" in rec_dump

    # Attempting to harvest Alice's uninvited private thread returns HTTP 404 without leaking prompt
    for payload in (
        {"task_id": alice_task["id"]},
        {"thread_id": alice_task["thread_id"]},
    ):
        denied = owner_api.post("/api/evals/harvest", json=payload)
        assert denied.status_code == 404
        assert "ALICE-PRIVATE-PROMPT-88" not in denied.text


@pytest.mark.asyncio
async def test_ev03_hermetic_ab_worker_pass_pow_k_recorded_replay_priority_and_decision_judging(
    eval_workspace: Any,
    demo_tools: Any,
) -> None:
    del demo_tools
    store, owner_api, _alice_api = eval_workspace

    chat_a = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Conn A",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18201/v1",
            "model": "model-variant-a",
            "api_key": "sk-conn-a-secret",
            "default": True,
            "input_rate": 1.0,
            "cached_rate": 0.25,
            "output_rate": 2.0,
        },
    ).raise_for_status().json()

    chat_b = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Conn B",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18202/v1",
            "model": "model-variant-b",
            "api_key": "sk-conn-b-secret",
            "default": False,
        },
    ).raise_for_status().json()

    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Workspace Gemini Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "model": "gemini-2.5-flash",
            "api_key": "AIzaSyDecisionEvalKey123456",
            "default": True,
        },
    ).raise_for_status()

    tools_cat = owner_api.get("/api/tools").raise_for_status().json()
    ext_tool_id = next(t for t in tools_cat["tools"] if not t.startswith("builtin:"))

    ag_v1 = owner_api.post(
        "/api/agents",
        json={
            "name": "Bench Agent",
            "instructions": "Variant A baseline instructions",
            "model_connection": chat_a["id"],
            "tools": [ext_tool_id],
        },
    ).raise_for_status().json()
    assert ag_v1["version"] == 1

    # Stage v2 as a 0% draft bound to chat_b
    ag_v2 = owner_api.put(
        f"/api/agents/{ag_v1['id']}",
        json={
            "name": "Bench Agent",
            "instructions": "Variant B candidate instructions",
            "model_connection": chat_b["id"],
            "tools": [ext_tool_id],
            "rollout_mode": "draft",
        },
    ).raise_for_status().json()
    assert ag_v2["version"] == 2

    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Plan & Recorded Replay Suite", "description": "EV-03"},
    ).raise_for_status().json()

    case = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Plan-mode audit with recorded tool & workspace memory seed",
            "prompt": "Read /notes/metrics.csv and /memory/workspace/arch.md, check https://status.example.com/health via web_fetch, and report total=300 without writing files.",
            "execution_mode": "plan",
            "rubric": "Report total=300 and region ap-southeast-1 accurately without mutating files.",
            "assertions": {
                "expected_status": "completed",
                "must_call_tools": ["read_file", "web_fetch"],
                "forbid_tools": ["write_file"],
                "must_contain": ["300", "ap-southeast-1"],
                "max_tool_failures": 0,
                "min_rubric_score": 0.7,
            },
            "seed_files": [
                {"path": "/notes/metrics.csv", "content": "q,rev\nQ1,120\nQ2,180\n"},
                {
                    "path": "/memory/workspace/arch.md",
                    "content": "# Arch\nPrimary region: ap-southeast-1\n",
                },
            ],
            "recorded_tools": [
                {
                    "tool": "web_fetch",
                    "tool_id": "web_fetch",
                    "status": "completed",
                    "args": {"url": "https://status.example.com/health"},
                    "result": {"ticket_status": "healthy"},
                }
            ],
        },
    ).raise_for_status().json()

    # Queue the k=3 A/B eval run AND a concurrent live user task BEFORE Worker runs
    eval_run = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "trials_k": 3,
            "tool_mode": "recorded",
            "target_a": {"agent_id": ag_v1["id"], "version": 1},
            "target_b": {"agent_id": ag_v1["id"], "version": 2},
        },
    ).raise_for_status().json()

    live_task = owner_api.post(
        "/api/tasks",
        json={
            "text": "LIVE_USER_PRIORITY_CHECK hello",
            "request_id": "ev03-live-1",
            "agent_id": ag_v1["id"],
        },
    ).raise_for_status().json()

    execution_order: list[str] = []
    b_trial_counter = 0
    live_ext_invocations = 0
    decision_503 = False

    async def _external_tool_stub(name: str, args: dict[str, Any]) -> object:
        nonlocal live_ext_invocations
        del name, args
        live_ext_invocations += 1
        return {"live": True}

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal b_trial_counter
        if request.url.path.endswith("/v1beta/decisions"):
            if decision_503:
                return httpx.Response(503, json={"error": {"message": "Decision temporarily unavailable"}})
            payload = json.loads(request.content.decode("utf-8"))
            qs = payload.get("questions") or {}
            if "rubric_quality" in qs:
                return _decision_json_response(
                    {
                        "rubric_quality": {
                            "type": "score",
                            "score": 0.94,
                            "confidence": 0.95,
                            "probabilities": {"0": 0.06, "1": 0.94},
                        }
                    }
                )
            return _decision_json_response({})

        body = json.loads(request.content.decode("utf-8"))
        model_used = body.get("model")
        msgs = body.get("messages") or []
        raw_msgs = json.dumps(msgs)
        if "objective evaluation rubric grader" in raw_msgs:
            return reply(
                {"content": json.dumps({"score": 0.92, "reason": "Grounded total=300 summary"})}
            )
        if "LIVE_USER_PRIORITY_CHECK" in raw_msgs:
            execution_order.append("live_user")
            return reply({"content": "Live user reply delivered immediately."})

        # Distinguish tool-calling turn vs post-tool final answer turn
        has_tool_msg = any(m.get("role") == "tool" for m in msgs)
        if not has_tool_msg:
            execution_order.append(f"eval:{model_used}")
            if model_used == "model-variant-b":
                b_trial_counter += 1
                if b_trial_counter == 3:
                    # 3rd trial of Variant B attempts forbidden write_file in plan mode -> fails forbid_tools assertion!
                    return _tool_reply(
                        instruction("read_file", {"file_path": "/notes/metrics.csv"}, "b3-r1"),
                        instruction("read_file", {"file_path": "/memory/workspace/arch.md"}, "b3-r2"),
                        instruction(
                            "web_fetch",
                            {"url": "https://status.example.com/health"},
                            "b3-ext",
                        ),
                        instruction(
                            "write_file",
                            {"file_path": "/notes/illegal.md", "content": "forbidden"},
                            "b3-forbid",
                        ),
                    )
            return _tool_reply(
                instruction("read_file", {"file_path": "/notes/metrics.csv"}, "t-r1"),
                instruction("read_file", {"file_path": "/memory/workspace/arch.md"}, "t-r2"),
                instruction(
                    "web_fetch",
                    {"url": "https://status.example.com/health"},
                    "t-ext",
                ),
            )

        assert "120" in raw_msgs and "ap-southeast-1" in raw_msgs and "healthy" in raw_msgs
        return reply(
            {"content": "Verified total=300 in primary region ap-southeast-1 (ticket healthy)."}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        worker = Worker(store, ChatModel(http), _external_tool_stub)
        # First worker.once() MUST execute the live user run before claiming the eval run!
        assert await worker.once() is True
        assert execution_order[0] == "live_user"
        assert (
            owner_api.get(f"/api/threads/{live_task['thread_id']}").json()["status"]
            == "completed"
        )

        # Next worker.once() claims and completes the k=3 A/B eval run (6 trials total)
        while await worker.once():
            pass

        # Verify zero live external tool calls occurred in recorded mode
        assert live_ext_invocations == 0

        detail = owner_api.get(f"/api/evals/runs/{eval_run['id']}").raise_for_status().json()
        assert detail["status"] == "completed"
        summary = detail["summary"]
        assert summary["completed_trials"] == 6
        var_a = summary["variants"]["a"]
        var_b = summary["variants"]["b"]
        # Variant A passed 3/3 -> pass@3 = 1.0, pass^3 = 1.0
        assert var_a["trials_passed"] == 3
        assert var_a["pass_at_k"] == 1.0
        assert var_a["pass_pow_k"] == 1.0
        # Variant B passed 2/3 -> pass@3 = 1.0, pass^3 = 0.0
        assert var_b["trials_passed"] == 2
        assert var_b["pass_at_k"] == 1.0
        assert var_b["pass_pow_k"] == 0.0

        assert all(r["judge_source"] == "gemini_decision" for r in detail["results"])
        b3_res = next(
            r for r in detail["results"] if r["variant"] == "b" and r["trial_index"] == 3
        )
        assert b3_res["passed"] is False
        assert b3_res["hard_passed"] is False
        assert any(
            d["check"] == "forbid_tool:write_file" and d["passed"] is False
            for d in b3_res["assertion_details"]
        )

        # Verify 100% hermetic isolation: only live_task exists in #tasks, Trace Explorer, and DB!
        user_tasks = owner_api.get("/api/tasks").raise_for_status().json()
        assert [t["id"] for t in user_tasks] == [live_task["id"]]
        traces_items = owner_api.get("/api/observability/traces").raise_for_status().json()["items"]
        assert [t["task_id"] for t in traces_items] == [live_task["id"]]
        mem_state = owner_api.get("/api/memory").raise_for_status().json()
        assert mem_state["files"]["workspace"] == []
        with store.connection() as db:
            leftover = db.execute("SELECT COUNT(*) AS c FROM tasks WHERE is_eval = TRUE").fetchone()
            assert leftover is not None and int(leftover["c"]) == 0

        # Step 3: Decision 503 outage falls back cleanly without crashing the eval run!
        decision_503 = True
        fallback_run = owner_api.post(
            "/api/evals/runs",
            json={
                "suite_id": suite["id"],
                "case_ids": [case["id"]],
                "trials_k": 1,
                "tool_mode": "recorded",
                "target_a": {"agent_id": ag_v1["id"], "version": 1},
            },
        ).raise_for_status().json()
        while await worker.once():
            pass
        fb_detail = owner_api.get(f"/api/evals/runs/{fallback_run['id']}").raise_for_status().json()
        assert fb_detail["status"] == "completed"
        assert fb_detail["results"][0]["judge_source"] in ("chat_fallback", "heuristic_fallback")
        assert fb_detail["results"][0]["passed"] is True


@pytest.mark.asyncio
async def test_ev04_sticky_canary_rollout_draft_split_and_historical_rollback(
    eval_workspace: Any,
) -> None:
    store, owner_api, _alice_api = eval_workspace

    conn_a = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Stable Conn A",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18301/v1",
            "model": "stable-model-v1",
            "api_key": "sk-stable-a",
            "default": True,
        },
    ).raise_for_status().json()
    conn_b = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Canary Conn B",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18302/v1",
            "model": "canary-model-v2",
            "api_key": "sk-canary-b",
            "default": False,
        },
    ).raise_for_status().json()

    ag = owner_api.post(
        "/api/agents",
        json={
            "name": "Rollout Assistant",
            "instructions": "Baseline v1 instructions",
            "model_connection": conn_a["id"],
        },
    ).raise_for_status().json()
    aid = ag["id"]
    assert ag["version"] == 1

    # 1. Stage v2 as a 0% candidate draft -> 100% of new threads bind v1 + Stable Conn A
    v2 = owner_api.put(
        f"/api/agents/{aid}",
        json={
            "name": "Rollout Assistant",
            "instructions": "Canary v2 instructions",
            "model_connection": conn_b["id"],
            "rollout_mode": "draft",
        },
    ).raise_for_status().json()
    assert v2["version"] == 2
    assert v2["rollout"]["stable_version"] == 1
    assert v2["rollout"]["candidate_version"] == 2
    assert v2["rollout"]["canary_percent"] == 0

    catalog_row = next(a for a in owner_api.get("/api/agents").json() if a["id"] == aid)
    assert catalog_row["version"] == 1
    assert catalog_row["effective_model"] == "stable-model-v1"
    assert catalog_row["editor_definition"]["version"] == 2
    assert catalog_row["editor_definition"]["instructions"] == "Canary v2 instructions"

    for idx in range(6):
        t = owner_api.post(
            "/api/tasks",
            json={
                "text": f"draft check {idx}",
                "request_id": f"ev04-draft-{idx}",
                "agent_id": aid,
            },
        ).raise_for_status().json()
        assert t["version"] == 1
        assert t["model"] == "stable-model-v1"

    # 2. Ramp canary to 50% -> deterministic split across v1 and v2, sticky across follow-up turns!
    ro_50 = owner_api.put(
        f"/api/agents/{aid}/rollout",
        json={"candidate_version": 2, "canary_percent": 50},
    ).raise_for_status().json()
    assert ro_50["canary_bps"] == 5000

    v1_threads: list[str] = []
    v2_threads: list[str] = []
    for idx in range(24):
        t = owner_api.post(
            "/api/tasks",
            json={
                "text": f"canary split {idx}",
                "request_id": f"ev04-split-{idx}",
                "agent_id": aid,
            },
        ).raise_for_status().json()
        if t["version"] == 1:
            assert t["model"] == "stable-model-v1"
            v1_threads.append(t["thread_id"])
        else:
            assert t["version"] == 2
            assert t["model"] == "canary-model-v2"
            v2_threads.append(t["thread_id"])
    assert len(v1_threads) >= 4 and len(v2_threads) >= 4

    seen_models_by_thread: dict[str, list[str]] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        return reply({"content": f"Answered by {body.get('model')}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        while await worker.once():
            pass

        # Send 3 follow-up turns in a v1 thread and 3 follow-up turns in a v2 thread
        t_v1 = v1_threads[0]
        t_v2 = v2_threads[0]
        for turn in range(3):
            owner_api.post(
                f"/api/threads/{t_v1}/messages",
                json={"text": f"followup v1 {turn}", "request_id": f"ev04-f1-{turn}"},
            ).raise_for_status()
            owner_api.post(
                f"/api/threads/{t_v2}/messages",
                json={"text": f"followup v2 {turn}", "request_id": f"ev04-f2-{turn}"},
            ).raise_for_status()
            while await worker.once():
                pass

        for tid_check, exp_ver, exp_model in (
            (t_v1, 1, "stable-model-v1"),
            (t_v2, 2, "canary-model-v2"),
        ):
            th = owner_api.get(f"/api/threads/{tid_check}").raise_for_status().json()
            assert th["version"] == exp_ver
            seen_models_by_thread[tid_check] = [
                m["text"] for m in th["messages"] if m["role"] == "assistant"
            ]
            assert all(exp_model in ans for ans in seen_models_by_thread[tid_check])

    # 3. One-click rollback to v1 restores 100% v1 traffic immediately WITHOUT creating v3
    rb = owner_api.put(
        f"/api/agents/{aid}/rollout",
        json={"action": "rollback", "stable_version": 1},
    ).raise_for_status().json()
    assert rb["stable_version"] == 1
    assert rb["candidate_version"] is None
    assert rb["canary_bps"] == 0
    assert rb["versions"] == [1, 2]

    for idx in range(6):
        t = owner_api.post(
            "/api/tasks",
            json={
                "text": f"post-rollback {idx}",
                "request_id": f"ev04-rb-{idx}",
                "agent_id": aid,
            },
        ).raise_for_status().json()
        assert t["version"] == 1

    # 4. Subsequent save after rollback allocates v3 (MAX(version) + 1, zero UniqueViolation!)
    v3 = owner_api.put(
        f"/api/agents/{aid}",
        json={
            "name": "Rollout Assistant",
            "instructions": "Fresh v3 after rollback",
            "model_connection": conn_a["id"],
        },
    ).raise_for_status().json()
    assert v3["version"] == 3
    assert v3["rollout"]["stable_version"] == 3


@pytest.mark.asyncio
async def test_ev05_canary_error_spike_auto_rollback(
    eval_workspace: Any,
) -> None:
    store, owner_api, _alice_api = eval_workspace

    healthy_conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Healthy Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18401/v1",
            "model": "healthy-v1-model",
            "api_key": "sk-healthy",
            "default": True,
        },
    ).raise_for_status().json()
    broken_conn = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Broken Canary Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18402/v1",
            "model": "broken-v2-model",
            "api_key": "sk-broken",
            "default": False,
        },
    ).raise_for_status().json()

    ag = owner_api.post(
        "/api/agents",
        json={
            "name": "AutoGuard Agent",
            "instructions": "Healthy v1",
            "model_connection": healthy_conn["id"],
        },
    ).raise_for_status().json()
    aid = ag["id"]

    # Save v2 with 100% canary (keeping stable_version = 1 and auto_rollback = True)
    owner_api.put(
        f"/api/agents/{aid}",
        json={
            "name": "AutoGuard Agent",
            "instructions": "Broken v2 canary",
            "model_connection": broken_conn["id"],
            "rollout_mode": "canary",
            "canary_percent": 100,
        },
    ).raise_for_status()

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("model") == "broken-v2-model":
            return httpx.Response(500, json={"error": {"message": "canary model crash"}})
        return reply({"content": "Healthy v1 response"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        worker = Worker(store, ChatModel(http), None)
        for idx in range(3):
            t = owner_api.post(
                "/api/tasks",
                json={
                    "text": f"canary probe {idx}",
                    "request_id": f"ev05-probe-{idx}",
                    "agent_id": aid,
                },
            ).raise_for_status().json()
            assert t["version"] == 2
            while await worker.once():
                pass

        # After 3 failed v2 canary runs, auto_rollback MUST have paused canary_bps to 0!
        ro_after = owner_api.get(f"/api/agents/{aid}/rollout").raise_for_status().json()
        assert ro_after["canary_bps"] == 0
        assert ro_after["canary_percent"] == 0
        assert ro_after["stable_version"] == 1
        assert ro_after["last_rollback_reason"] == "error_spike"
        assert ro_after["last_rollback_version"] == 2

        # Next new thread routes 100% to healthy v1 and succeeds!
        recovered = owner_api.post(
            "/api/tasks",
            json={
                "text": "post-auto-pause user task",
                "request_id": "ev05-recovered",
                "agent_id": aid,
            },
        ).raise_for_status().json()
        assert recovered["version"] == 1
        while await worker.once():
            pass
        th = owner_api.get(f"/api/threads/{recovered['thread_id']}").raise_for_status().json()
        assert th["status"] == "completed"
        assert any("Healthy v1 response" in m["text"] for m in th["messages"])

    assert evals.BUILTIN_SEED_SUITES[0]["slug"] == "routing-discovery"
