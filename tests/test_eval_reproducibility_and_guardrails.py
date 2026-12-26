"""Regression tests for evaluation reproducibility, revision pinning, and calibrated rubric judging (`EVR-01` .. `EVR-03`)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_deep_worker import reply

from agentos import evals
from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


def _login(
    api: TestClient,
    username: str = "owner",
    password: str = "testing-secret",
) -> dict[str, Any]:
    resp = api.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


def _decision_json_response(answers: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"answers": answers})


@pytest.fixture
def repro_workspace(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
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


def test_evr01_frozen_case_snapshots_survive_mid_run_edits_deletes_and_preserve_member_acl(
    repro_workspace: Any,
) -> None:
    store, owner_api, alice_api = repro_workspace

    # 1. Owner creates a private 1-on-1 thread (Alice is NOT invited) and harvests it into a suite
    priv_task = owner_api.post(
        "/api/tasks",
        json={
            "text": "PRIVATE-HARVEST-PROMPT-77 check internal ledger",
            "request_id": "req-evr01-priv-1",
            "agent_id": "general",
        },
    ).raise_for_status().json()

    async def _run_once_with(handler: Any) -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            worker = Worker(store, ChatModel(http), None)
            while await worker.once():
                pass

    asyncio.run(_run_once_with(lambda _req: reply({"content": "PRIVATE-LEDGER-OK"})))

    custom_suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Frozen Snapshot & ACL Suite", "description": "EVR-01"},
    ).raise_for_status().json()
    suite_id = custom_suite["id"]

    harvested = owner_api.post(
        "/api/evals/harvest",
        json={"thread_id": priv_task["thread_id"], "suite_id": suite_id},
    ).raise_for_status().json()
    harvest_case_id = harvested["case"]["id"]

    # 2. Add a second case C-edit to the same suite
    edit_case = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite_id,
            "title": "Frozen Snapshot Case",
            "prompt": "Return token FROZEN-ALPHA-1",
            "assertions": {
                "expected_status": "completed",
                "must_contain": ["FROZEN-ALPHA-1"],
            },
        },
    ).raise_for_status().json()
    edit_case_id = edit_case["id"]

    # 3. Queue a k=2 evaluation run BEFORE mutating C-edit and deleting C-harvest!
    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite_id,
            "target_a": {"agent_id": "general", "version": 1},
            "trials_k": 2,
            "tool_mode": "recorded",
        },
    ).raise_for_status().json()
    assert er["summary"].get("suite_digest"), er["summary"]
    orig_suite_digest = er["summary"]["suite_digest"]

    # Mutate C-edit in place AND delete C-harvest while ER is queued
    owner_api.put(
        f"/api/evals/cases/{edit_case_id}",
        json={
            "title": "Mutated Mid-Run Title",
            "prompt": "Return token MUTATED-BETA-2",
            "assertions": {
                "expected_status": "completed",
                "must_contain": ["MUTATED-BETA-2"],
            },
        },
    ).raise_for_status()
    owner_api.delete(f"/api/evals/cases/{harvest_case_id}").raise_for_status()

    seen_prompts: list[str] = []

    def _eval_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs_txt = json.dumps(body.get("messages") or [])
        seen_prompts.append(msgs_txt)
        assert "MUTATED-BETA-2" not in msgs_txt
        if "FROZEN-ALPHA-1" in msgs_txt:
            return reply({"content": "Token FROZEN-ALPHA-1 confirmed."})
        return reply({"content": "PRIVATE-LEDGER-OK"})

    asyncio.run(_run_once_with(_eval_llm))

    detail = owner_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    assert detail["status"] == "completed", detail
    assert detail["summary"]["suite_digest"] == orig_suite_digest
    assert detail["summary"]["completed_trials"] == 4
    assert detail["summary"]["variants"]["a"]["trials_passed"] == 4
    assert len(detail["results"]) == 4
    assert all(bool(r.get("case_digest")) for r in detail["results"]), detail["results"]
    edit_digests = {
        r["case_digest"] for r in detail["results"] if r["case_id"] == edit_case_id
    }
    assert len(edit_digests) == 1

    # 4. Uninvited non-admin Alice MUST still NOT see deleted private harvested case results!
    alice_detail = alice_api.get(f"/api/evals/runs/{er['id']}").raise_for_status().json()
    alice_cids = {r["case_id"] for r in alice_detail["results"]}
    assert harvest_case_id not in alice_cids
    assert edit_case_id in alice_cids
    assert "PRIVATE-LEDGER-OK" not in json.dumps(alice_detail)

    alice_ov = alice_api.get("/api/evals").raise_for_status().json()
    ov_run = next(r for r in alice_ov["runs"] if r["id"] == er["id"])
    ov_cids = {c["case_id"] for c in ov_run["summary"]["cases"]}
    assert harvest_case_id not in ov_cids


def test_evr02_pinned_model_connection_revisions_across_explicit_and_bound_targets(
    repro_workspace: Any,
) -> None:
    store, owner_api, _alice_api = repro_workspace

    conn_bound = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Bound Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18801/v1",
            "model": "pinned-bound-v1",
            "api_key": "sk-bound-v1",
            "default": True,
        },
    ).raise_for_status().json()

    conn_explicit = owner_api.post(
        "/api/model-connections",
        json={
            "name": "Explicit Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18802/v1",
            "model": "pinned-explicit-v1",
            "api_key": "sk-explicit-v1",
            "default": False,
        },
    ).raise_for_status().json()

    ag = owner_api.post(
        "/api/agents",
        json={
            "name": "Revision Pin Agent",
            "instructions": "Answer concisely.",
            "model_connection": conn_bound["id"],
        },
    ).raise_for_status().json()

    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Revision Pin Suite", "description": "EVR-02"},
    ).raise_for_status().json()
    owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Check pinned model",
            "prompt": "Report your active revision.",
            "assertions": {"expected_status": "completed"},
        },
    ).raise_for_status()

    # Start A/B run: Variant A uses Agent-bound connection, Variant B uses explicit connection override
    er = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "trials_k": 2,
            "tool_mode": "recorded",
            "target_a": {"agent_id": ag["id"], "version": 1},
            "target_b": {
                "agent_id": ag["id"],
                "version": 1,
                "model_connection": conn_explicit["id"],
            },
        },
    ).raise_for_status().json()
    assert isinstance(er["target_a"].get("model_revision"), int), er["target_a"]
    assert isinstance(er["target_b"].get("model_revision"), int), er["target_b"]

    # Update BOTH model connections before Worker executes the queued eval run!
    owner_api.put(
        f"/api/model-connections/{conn_bound['id']}",
        json={
            "name": "Bound Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18811/v1",
            "model": "drifted-bound-v2",
            "api_key": "sk-bound-v2",
            "default": True,
        },
    ).raise_for_status()
    owner_api.put(
        f"/api/model-connections/{conn_explicit['id']}",
        json={
            "name": "Explicit Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18812/v1",
            "model": "drifted-explicit-v2",
            "api_key": "sk-explicit-v2",
            "default": False,
        },
    ).raise_for_status()

    called_models: list[str] = []

    def _pin_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        m = str(body.get("model") or "")
        called_models.append(m)
        return reply({"content": f"Served by {m}"})

    async def _drive() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_pin_llm)) as http:
            worker = Worker(store, ChatModel(http), None)
            while await worker.once():
                pass

    asyncio.run(_drive())

    assert sorted(called_models) == [
        "pinned-bound-v1",
        "pinned-bound-v1",
        "pinned-explicit-v1",
        "pinned-explicit-v1",
    ], called_models

    # Verify explicit failure when a pinned model_connection_revisions row is unavailable
    er_missing = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "trials_k": 1,
            "tool_mode": "recorded",
            "target_a": {
                "agent_id": ag["id"],
                "version": 1,
                "model_connection": conn_explicit["id"],
            },
        },
    ).raise_for_status().json()
    pinned_missing_rev = int(er_missing["target_a"]["model_revision"])
    owner_api.put(
        f"/api/model-connections/{conn_explicit['id']}",
        json={
            "name": "Explicit Conn",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18813/v1",
            "model": "drifted-explicit-v3",
            "api_key": "sk-explicit-v3",
            "default": False,
        },
    ).raise_for_status()
    with store.connection(True) as db:
        db.execute(
            "DELETE FROM model_revision_prices WHERE revision = %s",
            (pinned_missing_rev,),
        )
        db.execute(
            "DELETE FROM model_connection_revisions WHERE revision = %s",
            (pinned_missing_rev,),
        )
    asyncio.run(_drive())
    missing_det = owner_api.get(f"/api/evals/runs/{er_missing['id']}").raise_for_status().json()
    assert missing_det["status"] == "failed", missing_det
    assert "pinned_model_revision_unavailable" in str(missing_det.get("error") or "")


def test_evr03_low_confidence_decision_escalation_and_fail_closed_inconclusive_rubric(
    repro_workspace: Any,
) -> None:
    store, owner_api, _alice_api = repro_workspace

    # 0. Unit check: stop-word-only rubric MUST NOT award 1.0 in heuristic fallback!
    stop_score, stop_reason = evals._heuristic_rubric_fallback(
        "the and for with report verify explain provide",
        "Any generic completed text.",
        "completed",
    )
    assert stop_score == 0.0, (stop_score, stop_reason)

    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Chat Primary",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18901/v1",
            "model": "chat-judge-v1",
            "api_key": "sk-chat-judge",
            "default": True,
        },
    ).raise_for_status()
    owner_api.post(
        "/api/model-connections",
        json={
            "name": "Workspace Decision",
            "kind": "decision",
            "protocol": "gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "model": "gemini-2.5-flash",
            "api_key": "AIzaSyDecisionKey999",
            "default": True,
        },
    ).raise_for_status()

    suite = owner_api.post(
        "/api/evals/suites",
        json={"name": "Rubric Calibration Suite", "description": "EVR-03"},
    ).raise_for_status().json()
    c_main = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Calibrated rubric case",
            "prompt": "Explain quorum fencing concisely.",
            "rubric": "Explain quorum lease fencing and split-brain prevention accurately.",
            "assertions": {"expected_status": "completed", "min_rubric_score": 0.7},
        },
    ).raise_for_status().json()
    c_stop = owner_api.post(
        "/api/evals/cases",
        json={
            "suite_id": suite["id"],
            "title": "Stop-word rubric case",
            "prompt": "Say done.",
            "rubric": "the and for with report verify",
            "assertions": {"expected_status": "completed", "min_rubric_score": 0.7},
        },
    ).raise_for_status().json()

    # Sub-run A: Decision returns high score 0.95 with LOW confidence 0.35 -> MUST escalate to chat_fallback!
    er_escalate = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "case_ids": [c_main["id"]],
            "trials_k": 1,
            "tool_mode": "recorded",
            "target_a": {"agent_id": "general", "version": 1},
        },
    ).raise_for_status().json()

    chat_judge_available = True

    def _judge_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1beta/decisions"):
            return _decision_json_response(
                {
                    "rubric_quality": {
                        "type": "score",
                        "score": 0.95,
                        "confidence": 0.35,
                        "probabilities": {"0": 0.05, "1": 0.95},
                    }
                }
            )
        body = json.loads(request.content.decode("utf-8"))
        raw_msgs = json.dumps(body.get("messages") or [])
        if "objective evaluation rubric grader" in raw_msgs:
            if not chat_judge_available:
                return httpx.Response(503, json={"error": {"message": "chat judge offline"}})
            return reply(
                {"content": json.dumps({"score": 0.88, "reason": "Verified by secondary chat judge"})}
            )
        return reply(
            {"content": "Quorum lease fencing prevents split-brain writes cleanly."}
        )

    async def _run_worker() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_judge_handler)) as http:
            worker = Worker(store, ChatModel(http), None)
            while await worker.once():
                pass

    asyncio.run(_run_worker())
    esc_det = owner_api.get(f"/api/evals/runs/{er_escalate['id']}").raise_for_status().json()
    res_a = esc_det["results"][0]
    assert res_a["judge_source"] == "chat_fallback", res_a
    assert res_a["rubric_score"] == 0.88, res_a
    assert res_a["passed"] is True, res_a

    # Sub-run B: Decision returns low confidence 0.35 AND chat judge is offline -> MUST be inconclusive & passed=False!
    chat_judge_available = False
    er_inconc = owner_api.post(
        "/api/evals/runs",
        json={
            "suite_id": suite["id"],
            "case_ids": [c_main["id"], c_stop["id"]],
            "trials_k": 1,
            "tool_mode": "recorded",
            "target_a": {"agent_id": "general", "version": 1},
        },
    ).raise_for_status().json()
    asyncio.run(_run_worker())
    inc_det = owner_api.get(f"/api/evals/runs/{er_inconc['id']}").raise_for_status().json()
    assert inc_det["status"] == "completed", inc_det
    assert len(inc_det["results"]) == 2
    for tr in inc_det["results"]:
        assert tr["hard_passed"] is True, tr
        assert tr["judge_source"] == "inconclusive", tr
        assert tr["passed"] is False, tr
    assert inc_det["summary"]["variants"]["a"]["trials_inconclusive"] == 2
    assert inc_det["summary"]["variants"]["a"]["trials_passed"] == 0
