"""Group 2 runtime telemetry, fake-clock slow-call, fenced summary, and observability/metrics tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_harness import temporary_test_schema

from agentos.api import create_app
from agentos.observability_api import OPENMETRICS_CONTENT_TYPE, render_metrics_exposition
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store
from agentos.watchdog import FakeMonotonicClock, InFlightSlowCallMonitor, RunWatchdogCollector


@pytest.mark.asyncio
async def test_fake_clock_slow_call_thresholds_and_cleanup() -> None:
    clock = FakeMonotonicClock(initial=1000.0)
    fired_events: list[tuple[str, float]] = []

    async def _on_slow(elapsed: float) -> None:
        fired_events.append(("slow_call", elapsed))

    monitor = InFlightSlowCallMonitor(
        threshold_seconds=180.0,
        on_slow=_on_slow,
        clock=clock,
    )
    monitor.start()
    assert monitor.active

    # Below 180s (179.9s) -> must NOT fire
    await clock.advance(179.9)
    assert fired_events == []
    assert not monitor.triggered

    # At 180.0s -> fires exactly once
    await clock.advance(0.1)
    assert len(fired_events) == 1
    assert fired_events[0][0] == "slow_call"
    assert fired_events[0][1] == pytest.approx(180.0)
    assert monitor.triggered

    # Above 180s (240.0s) -> does NOT fire a second time for the same call
    await clock.advance(60.0)
    assert len(fired_events) == 1

    # Cleanup cancels and drains cleanly
    await monitor.aclose()
    assert not monitor.active

    # Fast call finishing below 180s cleans up timer without firing
    fired_fast: list[float] = []
    fast_mon = InFlightSlowCallMonitor(
        threshold_seconds=180.0,
        on_slow=lambda el: _append_async(fired_fast, el),
        clock=clock,
    )
    fast_mon.start()
    await clock.advance(25.0)
    await fast_mon.aclose()
    await clock.advance(300.0)
    assert fired_fast == []


async def _append_async(target: list[float], val: float) -> None:
    target.append(val)


@pytest.mark.asyncio
async def test_graph_parallel_order_retries_fallback_grading_and_long_productive_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    with temporary_test_schema(prefix="wd_g2") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            _tok, owner = store.login("owner", "owner-pass", None)

            with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api_client:
                api_client.post(
                    "/api/login", json={"username": "owner", "password": "owner-pass"}
                ).raise_for_status()
                primary_conn = (
                    api_client.post(
                        "/api/model-connections",
                        json={
                            "name": "Primary",
                            "base_url": "http://127.0.0.1:18081/primary",
                            "model": "wd-primary",
                            "api_key": "sk-secret-primary-1234567890",
                            "default": True,
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                fallback_conn = (
                    api_client.post(
                        "/api/model-connections",
                        json={
                            "name": "Fallback",
                            "base_url": "http://127.0.0.1:18081/fallback",
                            "model": "wd-fallback",
                            "api_key": "sk-secret-fallback-1234567890",
                            "default": False,
                        },
                    )
                    .raise_for_status()
                    .json()
                )

            # Two distinct specialists sharing the same display name "QA Specialist"
            spec_a = store.save_agent(
                owner,
                {
                    "name": "QA Specialist",
                    "instructions": "Inspect module A.",
                    "tools": ["web_search"],
                    "model_connection": primary_conn["id"],
                },
            )
            spec_b = store.save_agent(
                owner,
                {
                    "name": "QA Specialist",
                    "instructions": "Inspect module B.",
                    "tools": ["web_search"],
                    "model_connection": primary_conn["id"],
                },
            )
            reviewer = store.save_agent(
                owner,
                {
                    "name": "PR Reviewer",
                    "instructions": "Review PR thoroughly.",
                    "tools": ["web_search"],
                    "delegate_ids": [spec_a["id"], spec_b["id"]],
                    "model_connection": primary_conn["id"],
                    "fallback_model_connection": fallback_conn["id"],
                },
            )

            call_counter = 0

            def _transport_handler(request: httpx.Request) -> httpx.Response:
                nonlocal call_counter
                call_counter += 1
                body = json.loads(request.content.decode("utf-8"))
                msgs = body["messages"]
                sys_text = str(msgs[0].get("content") or "")
                user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
                prompt0 = user_texts[0] if user_texts else ""

                # Grader call -> pass rubric
                if "rubric" in sys_text.lower() or "evaluate" in sys_text.lower():
                    return httpx.Response(
                        200,
                        json={
                            "id": f"grader-{call_counter}",
                            "model": body["model"],
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {
                                        "role": "assistant",
                                        "content": '{"passed": true, "feedback": "Verified."}',
                                    },
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {"prompt_tokens": 300, "completion_tokens": 15, "total_tokens": 315},
                        },
                    )

                # Subagent calls -> complete in 1 tool call + 1 answer
                if "Inspect module" in sys_text:
                    has_tool = any(m.get("role") == "tool" for m in msgs)
                    if not has_tool:
                        city = "Shanghai" if "module A" in sys_text else "Singapore"
                        return httpx.Response(
                            200,
                            json={
                                "id": f"sub-{call_counter}",
                                "model": body["model"],
                                "choices": [
                                    {
                                        "index": 0,
                                        "message": {
                                            "role": "assistant",
                                            "content": "",
                                            "tool_calls": [
                                                {
                                                    "id": f"sub_tc_{call_counter}",
                                                    "type": "function",
                                                    "function": {
                                                        "name": "agentos_wheel_"
                                                        + __import__("hashlib")
                                                        .sha256(b"web_search")
                                                        .hexdigest()[:48]
                                                        if any(
                                                            t["function"]["name"].startswith("agentos_wheel_")
                                                            for t in (body.get("tools") or [])
                                                        )
                                                        else "web_search",
                                                        "arguments": json.dumps({"query": city}),
                                                    },
                                                }
                                            ],
                                        },
                                        "finish_reason": "tool_calls",
                                    }
                                ],
                                "usage": {"prompt_tokens": 400, "completion_tokens": 20, "total_tokens": 420},
                            },
                        )
                    return httpx.Response(
                        200,
                        json={
                            "id": f"sub-done-{call_counter}",
                            "model": body["model"],
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": f"Subagent report {call_counter}"},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {"prompt_tokens": 450, "completion_tokens": 18, "total_tokens": 468},
                        },
                    )

                # Long productive 16-turn PR review (>50,000 input tokens, retry on call 1, fallback on call 3)
                if "WD-02 long review" in prompt0:
                    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
                    turn_idx = len(tool_msgs) + 1
                    if call_counter == 1:
                        return httpx.Response(503, json={"error": {"message": "transient overload"}})
                    if str(request.url).startswith("http://127.0.0.1:18081/primary") and turn_idx == 2:
                        return httpx.Response(
                            429,
                            json={"error": {"code": "insufficient_quota", "message": "quota exhausted"}},
                        )
                    if turn_idx == 1:
                        # Parallel batch of two distinct specialist calls + two weather calls
                        t_specs = [
                            (t["function"]["name"])
                            for t in (body.get("tools") or [])
                            if t["function"]["name"] == "task"
                        ]
                        assert t_specs
                        # Extract specialist subagent names from system prompt
                        import re as _re

                        found_subs = _re.findall(r"`(qa-specialist[^`]*)`", sys_text)
                        return httpx.Response(
                            200,
                            json={
                                "id": f"rev-t1-{call_counter}",
                                "model": body["model"],
                                "choices": [
                                    {
                                        "index": 0,
                                        "message": {
                                            "role": "assistant",
                                            "content": "",
                                            "tool_calls": [
                                                {
                                                    "id": "par_1",
                                                    "type": "function",
                                                    "function": {
                                                        "name": "task",
                                                        "arguments": json.dumps(
                                                            {
                                                                "subagent_type": found_subs[0],
                                                                "description": "Check A",
                                                            }
                                                        ),
                                                    },
                                                },
                                                {
                                                    "id": "par_2",
                                                    "type": "function",
                                                    "function": {
                                                        "name": "task",
                                                        "arguments": json.dumps(
                                                            {
                                                                "subagent_type": found_subs[1],
                                                                "description": "Check B",
                                                            }
                                                        ),
                                                    },
                                                },
                                            ],
                                        },
                                        "finish_reason": "tool_calls",
                                    }
                                ],
                                "usage": {"prompt_tokens": 4000, "completion_tokens": 40, "total_tokens": 4040},
                            },
                        )
                    if turn_idx <= 16:
                        return httpx.Response(
                            200,
                            json={
                                "id": f"rev-t{turn_idx}-{call_counter}",
                                "model": body["model"],
                                "choices": [
                                    {
                                        "index": 0,
                                        "message": {
                                            "role": "assistant",
                                            "content": "",
                                            "tool_calls": [
                                                {
                                                    "id": f"w_call_{turn_idx}",
                                                    "type": "function",
                                                    "function": {
                                                        "name": "web_search",
                                                        "arguments": json.dumps({"query": f"City-{turn_idx}"}),
                                                    },
                                                }
                                            ],
                                        },
                                        "finish_reason": "tool_calls",
                                    }
                                ],
                                "usage": {"prompt_tokens": 4200, "completion_tokens": 25, "total_tokens": 4225},
                            },
                        )
                    return httpx.Response(
                        200,
                        json={
                            "id": f"rev-final-{call_counter}",
                            "model": body["model"],
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {
                                        "role": "assistant",
                                        "content": "Complete 16-turn PR review with verified evidence.",
                                    },
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {"prompt_tokens": 4500, "completion_tokens": 35, "total_tokens": 4535},
                        },
                    )

                return httpx.Response(
                    200,
                    json={
                        "id": f"plain-{call_counter}",
                        "model": body["model"],
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "Pure writing answer."},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                    },
                )

            async def _fake_tool(name: str, args: dict[str, Any]) -> object:
                q = str(args.get("query") or "")
                if q == "Shanghai":
                    # Delay slightly so Singapore finishes first -> tests reordered parallel completion!
                    await asyncio.sleep(0.03)
                return {"tool": name, "query": q, "results": [{"title": f"Doc {q}", "url": f"https://example.com/{q}"}]}

            async with httpx.AsyncClient(transport=httpx.MockTransport(_transport_handler)) as http:
                worker = Worker(
                    store,
                    ChatModel(http),
                    _fake_tool,
                )
                task = store.enqueue(
                    owner,
                    "WD-02 long review across 16 files\n/verify Confirm review mentions verified evidence",
                    "req-wd02",
                    agent=reviewer["id"],
                )
                assert await worker.once()
                detail = store.thread(owner, task["thread_id"])
                assert detail["status"] == "completed"
                assert sum(m["input"] or 0 for m in detail["usage"]["models"]) > 50_000

                traces = store.thread_traces(owner, task["thread_id"])
                run_trace = traces["runs"][0]
                wd_sum = run_trace["watchdog_summary"]
                assert wd_sum is not None
                assert wd_sum["coverage"] == "full"
                assert wd_sum["mode"] == "enforce"
                assert wd_sum["action_count"] == 0
                assert wd_sum["paused"] is False

                # Parallel tool spans carry deterministic call_order (0 and 1) and target/outcome labels
                par_spans = [
                    s
                    for s in run_trace["current_attempt"]["spans"]
                    if s["operation"] == "execute_tool" and s["name"] == "task"
                ]
                assert len(par_spans) == 2
                orders = sorted(s["attributes"].get("agentos.watchdog.call_order") for s in par_spans)
                assert orders == [0, 1]
                for ps in par_spans:
                    assert ps["attributes"]["agentos.watchdog.target_label"].startswith("t#")
                    assert ps["attributes"]["agentos.watchdog.outcome_label"].startswith("o#")
        finally:
            store.close()


def test_fenced_watchdog_summary_24h_metrics_pruning_and_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    otel_dir = tmp_path / "otel"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))
    monkeypatch.setenv("AGENTOS_METRICS_TOKEN", "metrics-tok-123")

    with temporary_test_schema(prefix="wd_obs") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            _tok, owner = store.login("owner", "owner-pass", None)
            now = 1_800_000_000.0

            # Mixed-mode live Workers (enforce + observe) plus one stale nudge Worker (>45s old)
            store.upsert_worker_heartbeat(
                worker_id="w-enf",
                instance="i1",
                hostname="h1",
                pid=101,
                managed=True,
                state="busy",
                active_run=None,
                started_at=now - 100,
                watchdog_mode="enforce",
                now=now - 5,
            )
            store.upsert_worker_heartbeat(
                worker_id="w-obs",
                instance="i2",
                hostname="h2",
                pid=102,
                managed=False,
                state="idle",
                active_run=None,
                started_at=now - 100,
                watchdog_mode="observe",
                now=now - 10,
            )
            store.upsert_worker_heartbeat(
                worker_id="w-stale",
                instance="i3",
                hostname="h3",
                pid=103,
                managed=False,
                state="idle",
                active_run=None,
                started_at=now - 500,
                watchdog_mode="nudge",
                now=now - 90,
            )

            # Sample 1: Multi-attempt takeover run (Attempt 1 recorded valid model_call then expired; Attempt 2 won with 2 actions)
            t1 = store.enqueue(owner, "Multi-attempt intervened task", "r-obs-1", agent="general")
            r1_a1 = store.claim()
            assert r1_a1 is not None
            store.model_call(r1_a1, "mc-a1", "wd-m", 700, 30, 0)
            # Expire lease 1 and reclaim as attempt 2
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until = %s WHERE id = %s", (time_past := 1.0, r1_a1["id"]))
            r1_a2 = store.claim()
            assert r1_a2 is not None and r1_a2["id"] == r1_a1["id"]
            assert r1_a2["lease"] != r1_a1["lease"]

            # Attempt 2 writes a watchdog summary with 2 actions (still in-flight running -> counts 1 in intervened_24h!)
            col_a2 = RunWatchdogCollector(
                run_id=r1_a2["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            col_a2.record_confirmed_action(
                decision_id="wd_1",
                action="path_correction",
                reason="scope_unavailable",
                stage="agent",
                timestamp=now - 300,
            )
            col_a2.record_confirmed_action(
                decision_id="wd_2",
                action="nudge",
                reason="repeat_error",
                stage="agent",
                timestamp=now - 200,
            )
            assert store.update_watchdog_summary(r1_a2, col_a2.summary()) is True

            # Stale Attempt 1 tries to overwrite watchdog_summary and write a late span -> rejected / superseded!
            stale_col = RunWatchdogCollector(
                run_id=r1_a1["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            stale_col.record_confirmed_action(
                decision_id="wd_stale",
                action="pause",
                reason="cycle",
                stage="agent",
                timestamp=now - 100,
            )
            assert store.update_watchdog_summary(r1_a1, stale_col.summary()) is False
            store.record_trace_span(
                r1_a1,
                span_id="abcd1234abcd1234",
                parent_span_id=None,
                operation="watchdog",
                stage="agent",
                name="watchdog cycle",
                status="ok",
                started_at=now - 100,
                attributes={"Authorization": "Bearer secret-leak-xyz987654321"},
            )
            store.model_call(r1_a2, "mc-a2", "wd-m", 500, 25, 0)
            # Keep r1_a2 in-flight running during snapshot check, or verify both billing & summary:
            detail_t1 = store.thread(owner, t1["thread_id"])
            # Both valid pre-expiry attempt 1 (700) and attempt 2 (500) tokens are preserved!
            assert sum(m["input"] or 0 for m in detail_t1["usage"]["models"]) == 1200

            # Sample 2: Run started >24h ago, paused within 24h, and later resumed to completion!
            t2 = store.enqueue(owner, "Cross-window paused then resumed", "r-obs-2", agent="general")
            r2_1 = store.claim()
            assert r2_1 is not None
            col_p = RunWatchdogCollector(
                run_id=r2_1["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            col_p.record_confirmed_action(
                decision_id="wd_p2",
                action="pause",
                reason="repeat_error",
                stage="agent",
                timestamp=now - 3600,
            )
            store.finish(
                r2_1,
                "waiting",
                "Paused by Watchdog",
                checkpoint_ref={"lease": r2_1["lease"], "checkpoint_id": "cp-p2"},
                interrupt_id="intr-p2",
                question_options=["Continue", "Finish with available evidence"],
                pending_questions=[
                    {
                        "question_id": "q-wd-2",
                        "interrupt_id": "intr-p2",
                        "kind": "watchdog",
                        "text": "Paused by Watchdog",
                        "options": ["Continue", "Finish with available evidence"],
                    }
                ],
                watchdog_summary=col_p.summary(),
            )
            with store.connection(True) as db:
                db.execute(
                    "UPDATE runs SET queued_at = %s, first_started_at = %s WHERE id = %s",
                    (now - 100_000, now - 100_000, r2_1["id"]),
                )
            # Resume t2 to completion so t2 is no longer currently waiting
            store.enqueue(
                owner, "Finish with available evidence", "r-obs-2b", thread=t2["thread_id"], question="q-wd-2"
            )
            r2_2 = store.claim()
            assert r2_2 is not None
            store.finish(r2_2, "completed", "Resumed and finished.")

            # Sample 3: Active Watchdog waiting task (<24h) + active ordinary ask_user waiting task
            store.enqueue(owner, "Currently paused Watchdog task", "r-obs-3", agent="general")
            r3 = store.claim()
            assert r3 is not None
            col_p3 = RunWatchdogCollector(
                run_id=r3["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            col_p3.record_confirmed_action(
                decision_id="wd_p3",
                action="pause",
                reason="cycle",
                stage="agent",
                timestamp=now - 600,
            )
            store.finish(
                r3,
                "waiting",
                "Watchdog wait",
                checkpoint_ref={"lease": r3["lease"], "checkpoint_id": "cp-p3"},
                interrupt_id="intr-p3",
                question_options=["Continue", "Finish with available evidence"],
                pending_questions=[
                    {
                        "question_id": "q-wd-3",
                        "interrupt_id": "intr-p3",
                        "kind": "watchdog",
                        "text": "Watchdog wait",
                        "options": ["Continue", "Finish with available evidence"],
                    }
                ],
                watchdog_summary=col_p3.summary(),
            )

            store.enqueue(owner, "Ordinary ask_user wait", "r-obs-ask", agent="general")
            r_ask = store.claim()
            assert r_ask is not None
            store.finish(
                r_ask,
                "waiting",
                "Which environment?",
                checkpoint_ref={"lease": r_ask["lease"], "checkpoint_id": "cp-ask"},
                interrupt_id="intr-ask",
                question_options=["Staging", "Prod"],
            )

            # Sample 4: Observation-only run (<24h) on a task that also had an older (>24h) intervened run, plus >24h paused run
            t4 = store.enqueue(owner, "Older intervention + fresh observation", "r-obs-4", agent="general")
            r4_old = store.claim()
            assert r4_old is not None
            col_old = RunWatchdogCollector(
                run_id=r4_old["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            col_old.record_confirmed_action(
                decision_id="wd_old",
                action="nudge",
                reason="repeat_read",
                stage="agent",
                timestamp=now - 100_000,
            )
            store.finish(r4_old, "completed", "Old done", watchdog_summary=col_old.summary())

            store.enqueue(owner, "Follow-up observed only", "r-obs-4b", thread=t4["thread_id"])
            r4_new = store.claim()
            assert r4_new is not None
            col_obs = RunWatchdogCollector(
                run_id=r4_new["id"], worker_mode="observe", main_effective_mode="observe"
            )
            col_obs.record_observation(
                decision_id="wd_obs4",
                reason="slow_call",
                stage="agent",
                timestamp=now - 120,
            )
            store.finish(r4_new, "completed", "Observed done", watchdog_summary=col_obs.summary())

            # Old >120d paused run whose trace_spans month partition will be pruned while runs.watchdog_summary survives!
            t_old_p = store.enqueue(owner, "Ancient >120d paused run", "r-obs-oldp", agent="general")
            r_old_p = store.claim()
            assert r_old_p is not None
            ancient_ts = now - 130 * 86400.0
            col_anc = RunWatchdogCollector(
                run_id=r_old_p["id"], worker_mode="enforce", main_effective_mode="enforce"
            )
            col_anc.record_confirmed_action(
                decision_id="wd_anc",
                action="pause",
                reason="repeat_error",
                stage="agent",
                timestamp=ancient_ts,
            )
            store.record_trace_span(
                r_old_p,
                span_id="1111222233334444",
                parent_span_id=None,
                operation="watchdog",
                stage="agent",
                name="watchdog repeat_error",
                status="ok",
                started_at=ancient_ts,
                ended_at=ancient_ts,
                attributes={"agentos.watchdog.decision_id": "wd_anc"},
            )
            store.finish(r_old_p, "completed", "Ancient done", watchdog_summary=col_anc.summary())
            with store.connection(True) as db:
                db.execute(
                    "UPDATE trace_spans SET created = %s, started_at = %s, ended_at = %s WHERE run = %s",
                    (ancient_ts, ancient_ts, ancient_ts, r_old_p["id"]),
                )

            from agentos.observability_api import build_observability_snapshot

            snap = build_observability_snapshot(store, owner, now=now)
            assert snap["workers"]["watchdog_modes"] == {"observe": 1, "nudge": 0, "enforce": 1}
            assert snap["workers"]["mixed_modes"] is True
            # waiting_tasks = 2 (t3 + t_ask), watchdog_waiting_tasks = 1 (t3 only!)
            assert snap["queue"]["waiting_tasks"] == 2
            assert snap["queue"]["watchdog_waiting_tasks"] == 1
            # 24h run buckets:
            # paused = 2 (r2_1 cross-window later-resumed + r3 active; r_old_p is >24h so excluded!)
            # intervened = 1 (r1_a2 in-flight 2-action run counted once; r4_old is >24h!)
            # observed = 1 (r4_new observation-only run on t4!)
            assert snap["traces"]["watchdog_paused_24h"] == 2
            assert snap["traces"]["watchdog_intervened_24h"] == 1
            assert snap["traces"]["watchdog_observed_24h"] == 1

            prom_text = render_metrics_exposition(store, openmetrics=False, now=now)
            assert 'agentos_watchdog_workers{mode="observe"} 1' in prom_text
            assert 'agentos_watchdog_workers{mode="nudge"} 0' in prom_text
            assert 'agentos_watchdog_workers{mode="enforce"} 1' in prom_text
            assert "agentos_watchdog_waiting_tasks 1" in prom_text
            assert 'agentos_watchdog_runs_24h{disposition="paused"} 2' in prom_text
            assert 'agentos_watchdog_runs_24h{disposition="intervened"} 1' in prom_text
            assert 'agentos_watchdog_runs_24h{disposition="observed"} 1' in prom_text

            with TestClient(create_app(store)) as client:
                om_resp = client.get(
                    "/metrics",
                    headers={
                        "Authorization": "Bearer metrics-tok-123",
                        "Accept": OPENMETRICS_CONTENT_TYPE,
                    },
                )
                assert om_resp.status_code == 200
                assert om_resp.text.endswith("# EOF\n")
                assert "agentos_watchdog_waiting_tasks 1" in om_resp.text

            # Finish r1_a2 so no active run blocks pruning, then prune 90-day trace_spans partitions
            store.finish(r1_a2, "completed", "Finished r1", watchdog_summary=col_a2.summary())
            pruned = store.db.prune_trace_partitions(span_retention_days=90, now=now)
            assert pruned["trace_spans"], "Expected ancient whole-UTC-month trace_spans partition to detach"
            # Verify runs.watchdog_summary survived partition detachment!
            tr_anc = store.thread_traces(owner, t_old_p["thread_id"])
            assert tr_anc["runs"][0]["current_attempt"]["spans"] == []
            assert tr_anc["runs"][0]["watchdog_summary"]["paused"] is True

            # Redaction check on OTLP traces.jsonl
            otel_content = (otel_dir / "traces.jsonl").read_text(encoding="utf-8")
            assert "secret-leak-xyz987654321" not in otel_content
            assert time_past == 1.0
        finally:
            store.close()
