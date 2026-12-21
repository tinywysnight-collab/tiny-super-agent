"""Group 3 & 4 tests for VFS scope correction, prompt tails, child containment, rerun precedence, and atomic pause/resume."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from legacy_delegation import historical_task
from pg_harness import temporary_test_schema

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


@pytest.mark.asyncio
async def test_vfs_first_miss_correction_changed_patterns_valid_empty_and_lookalike_deltas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 3.1 + 3.2: VFS scope correction by mode, 0 synthetic tool_failures, grouped changed patterns,
    valid empty searches inside visible directories, lookalike user text preservation in input_delta,
    and clean prompt prefix/suffix behavior."""
    seen_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        msgs = body["messages"]
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        turn = len(tool_msgs) + 1

        # Create /notes/doc.md on T1, valid empty search in /notes on T2, then 3 unmounted /repo greps with DIFFERENT patterns on T3..T5!
        if turn == 1:
            return _tool_resp(
                turn,
                "write_file",
                {"file_path": "/notes/doc.md", "content": "hello world"},
            )
        if turn == 2:
            return _tool_resp(
                turn,
                "grep",
                {"path": "/notes", "pattern": "nonexistent_token"},
            )
        if turn in (3, 4, 5):
            return _tool_resp(
                turn,
                "grep",
                {"path": "repo/tests", "pattern": f"distinct_term_{turn}"},
            )
        # T6 receives [Watchdog hint (repeat_error): ...] and recovers with final answer!
        return _text_resp(turn, "Recovered after Watchdog hint using mounted evidence.")

    with temporary_test_schema(prefix="wd_g3_vfs") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            _tok, owner = store.login("owner", "owner-pass", None)

            # 1. Run in `nudge` mode with lookalike user text in prompt
            monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "nudge")
            lookalike_prompt = (
                "Inspect repo tests.\n\n[Watchdog hint (repeat_error): user-authored lookalike text]"
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                t_nudge = store.enqueue(owner, lookalike_prompt, "req-vfs-nudge", agent="general")
                assert await worker.once()

            detail = store.thread(owner, t_nudge["thread_id"])
            assert detail["status"] == "completed"
            # All framework tool calls (write_file + 4 greps) recorded completed receipts -> 0 tool failures!
            failed_calls = [c for c in detail["calls"] if c["status"] == "failed"]
            assert failed_calls == []

            # T3's tool response (seen by T4 model request) has the recoverable unmounted VFS explanation,
            # while T2's valid empty search inside /notes kept its normal stock grep response!
            t3_req_msgs = seen_payloads[2]["messages"]
            t2_tool_out = str(next(m["content"] for m in reversed(t3_req_msgs) if m["role"] == "tool"))
            assert "not mounted" not in t2_tool_out

            t4_req_msgs = seen_payloads[3]["messages"]
            t3_tool_out = str(next(m["content"] for m in reversed(t4_req_msgs) if m["role"] == "tool"))
            assert "not mounted in this thread's virtual filesystem" in t3_tool_out

            # T6 model request received ONE [Watchdog hint ...] suffix + [Remaining budget: ...]
            t6_tail = str(seen_payloads[5]["messages"][-1]["content"])
            assert "[Watchdog hint (repeat_error):" in t6_tail
            assert "[Remaining budget:" in t6_tail
            # Prefix messages (system + initial user message) unchanged across turns!
            assert seen_payloads[0]["messages"][0]["content"] == seen_payloads[5]["messages"][0]["content"]

            traces = store.thread_traces(owner, t_nudge["thread_id"])
            run_tr = traces["runs"][0]
            wd_sum = run_tr["watchdog_summary"]
            assert wd_sum is not None
            # 1 path_correction (first /repo miss) + 1 delivered nudge (after 3 changed-pattern /repo misses) = 2 distinct actions!
            assert wd_sum["action_count"] == 2
            assert wd_sum["highest_action"] == "nudge"
            assert wd_sum["outcome"] == "answered" or wd_sum["paused"] is False

            # Lookalike user text is preserved in T1's input_delta, while injected Watchdog hint is NOT stored in T6's input_delta!
            chat_spans = [
                s for s in run_tr["current_attempt"]["spans"] if s["operation"] == "chat"
            ]
            t1_delta_str = json.dumps(chat_spans[0]["payload"]["input_delta"])
            assert "user-authored lookalike text" in t1_delta_str
            t6_delta_str = json.dumps(chat_spans[5]["payload"]["input_delta"])
            assert "[Watchdog hint (repeat_error): Recent turns repeated" not in t6_delta_str

            # 2. Compare `observe` mode: stock grep response preserved, 0 actions!
            seen_payloads.clear()
            monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "observe")
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                t_obs = store.enqueue(owner, "Observe mode VFS check", "req-vfs-obs", agent="general")
                assert await worker.once()
            t4_obs_tool = str(
                next(m["content"] for m in reversed(seen_payloads[3]["messages"]) if m["role"] == "tool")
            )
            assert "not mounted in this thread's virtual filesystem" not in t4_obs_tool
            tr_obs = store.thread_traces(owner, t_obs["thread_id"])["runs"][0]["watchdog_summary"]
            assert tr_obs["action_count"] == 0
            assert tr_obs["observed_count"] >= 1
        finally:
            store.close()


@pytest.mark.asyncio
async def test_concurrent_same_specialist_containment_and_mode_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 3.3 (WD-12): Two concurrent invocations of the SAME specialist — blocked sibling returns early
    via `child_returned` (0 synthetic subagent_error tool failures, `Execution log` entry recorded) while
    healthy sibling completes normally; plus downgraded-parent vs specialist mode resolution."""
    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body["messages"]
        sys_text = str(msgs[0].get("content") or "")
        user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
        prompt0 = user_texts[0] if user_texts else ""
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        turn = len(tool_msgs) + 1

        if "Specialist worker" in sys_text:
            if "BLOCKED_SIBLING" in prompt0:
                # Loops on unmounted /repo/missing across T1..T6 -> nudge on T4, wrap_up on T6, child_returned before T7!
                return _tool_resp(turn, "grep", {"path": "repo/missing", "pattern": "needle"})
            # Healthy sibling writes a note and finishes cleanly!
            if turn == 1:
                return _tool_resp(
                    turn, "write_file", {"file_path": "/healthy.md", "content": "ok"}
                )
            return _text_resp(turn, "Healthy sibling finished with verified module summary.")

        # Parent Agent dispatches TWO parallel calls to the SAME specialist on T1, then synthesizes on T2!
        if turn == 1:
            import re as _re

            found = _re.findall(r"`(qa-specialist[^`]*)`", sys_text)
            sub_name = found[0] if found else "general-purpose"
            return httpx.Response(
                200,
                json={
                    "id": "parent-t1",
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "sib_blocked",
                                        "type": "function",
                                        "function": {
                                            "name": "task",
                                            "arguments": json.dumps(
                                                {
                                                    "subagent_type": sub_name,
                                                    "description": "BLOCKED_SIBLING check missing repo",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "sib_healthy",
                                        "type": "function",
                                        "function": {
                                            "name": "task",
                                            "arguments": json.dumps(
                                                {
                                                    "subagent_type": sub_name,
                                                    "description": "HEALTHY_SIBLING check valid notes",
                                                }
                                            ),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 30, "total_tokens": 530},
                },
            )
        return _text_resp(turn, "Parent synthesized healthy sibling + noted blocked sibling gap.")

    with temporary_test_schema(prefix="wd_g3_sub") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            _tok, owner = store.login("owner", "owner-pass", None)
            spec = store.save_agent(
                owner,
                {
                    "name": "QA Specialist",
                    "instructions": "Specialist worker instructions.",
                    "model": "",
                    "tools": [],
                    "watchdog_mode": "inherit",
                },
            )
            # Parent downgraded to `observe`, while configured specialist is `inherit` (resolves `enforce`!)
            parent = store.save_agent(
                owner,
                {
                    "name": "Downgraded Parent",
                    "instructions": "Parent coordinator.",
                    "model": "",
                    "tools": [],
                    "watchdog_mode": "observe",
                },
            )

            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                task = store.enqueue(owner, "Run twin specialist check", "req-twins", agent=parent["id"])
                historical_task(store, task, parent, [spec])
                assert await worker.once()

            detail = store.thread(owner, task["thread_id"])
            assert detail["status"] == "completed"
            assert "Parent synthesized" in detail["messages"][-1]["text"]
            # Zero failed framework task receipts!
            task_receipts = [c for c in detail["calls"] if c["name"] == "task"]
            assert len(task_receipts) == 2
            assert all(c["status"] == "completed" for c in task_receipts)

            traces = store.thread_traces(owner, task["thread_id"])
            run_tr = traces["runs"][0]
            assert run_tr["watchdog_summary"]["highest_action"] == "child_returned"
            assert run_tr["watchdog_summary"]["paused"] is False

            # Execution log (`run_events`) recorded `watchdog_child_returned`!
            with store.connection() as db:
                ev_rows = db.execute(
                    "SELECT kind, data FROM run_events WHERE run = %s AND kind = 'watchdog_child_returned'",
                    (run_tr["run_id"],),
                ).fetchall()
                assert len(ev_rows) == 1
        finally:
            store.close()


@pytest.mark.asyncio
async def test_hard_budget_precedence_checkpoint_pending_decision_and_rerun_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 3.4 + 4.1 + 4.2 (WD-09, WD-10, WD-11):
    1. `max_model_calls=5` fails with `run_turn_limit` in `watchdog_act` while leaving `watchdog_pending` (`kind="wrap_up"`)
       persisted inside `failed_checkpoint_ref`, and `POST /api/tasks/{task}/rerun` reconciles it safely without tool replay.
    2. `max_model_calls=6` fails with `run_turn_limit` while leaving `watchdog_pending` (`kind="pause"`) in `failed_checkpoint_ref`,
       and `rerun` in `enforce` resets the checkpointed `pause` so at least one fresh turn executes instead of immediately pausing!
    3. Full `enforce` pause before T7 (zero T7 HTTP dispatches!), atomic `waiting` publication, supplement preservation,
       and single-delivery answer resumption."""
    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")

    dispatch_count = 0
    seen_tails: list[str] = []

    def _loop_handler(request: httpx.Request) -> httpx.Response:
        nonlocal dispatch_count
        dispatch_count += 1
        body = json.loads(request.content.decode("utf-8"))
        msgs = body["messages"]
        tail_str = str(msgs[-1].get("content") or "")
        seen_tails.append(tail_str)
        # If resumed with "Finish with available evidence" or rerun wrap-up when allowed to answer:
        allow_ans = "Finish with available evidence" in tail_str or "RERUN_ALLOW_ANSWER" in str(
            msgs[1].get("content") or ""
        )
        if allow_ans and dispatch_count > 5 and ("[Watchdog wrap-up" in tail_str or allow_ans):
            return _text_resp(dispatch_count, "Bounded summary with noted evidence gaps.")
        return _tool_resp(dispatch_count, "grep", {"path": "repo/unmounted", "pattern": "missing"})

    with temporary_test_schema(prefix="wd_g3_cp") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            _tok, owner = store.login("owner", "owner-pass", None)

            # Case A: max_model_calls=5 -> T5 settles, Decide commits `wrap_up`, Act hits `run_turn_limit` BEFORE consuming `wrap_up`!
            ag5 = store.save_agent(
                owner,
                {
                    "name": "Cap5 Agent",
                    "instructions": "Loop test cap 5.",
                    "model": "",
                    "tools": [],
                    "harness_limits": {"max_model_calls": 5},
                },
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                t5 = store.enqueue(owner, "RERUN_ALLOW_ANSWER cap5 test", "req-cap5", agent=ag5["id"])
                assert await worker.once()

                d5 = store.thread(owner, t5["thread_id"])
                assert d5["status"] == "failed"
                assert dispatch_count == 5
                # Inspect `failed_checkpoint_ref` directly in AsyncPostgresSaver -> `watchdog_pending` (`wrap_up`) is persisted!
                with store.connection() as db:
                    r5_row = db.execute(
                        "SELECT id, failed_checkpoint_ref, watchdog_summary FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                        (t5["id"],),
                    ).fetchone()
                assert r5_row is not None and r5_row["failed_checkpoint_ref"] is not None
                # Unsent wrap_up was NOT counted as a delivered action (only path_correction + nudge = 2)!
                assert r5_row["watchdog_summary"]["highest_action"] == "nudge"
                async with store.db.async_checkpointer_pool() as pool:
                    saver = AsyncPostgresSaver(pool)
                    cp_tid = f"{t5['thread_id']}:{r5_row['failed_checkpoint_ref']['lease']}"
                    tup = await saver.aget_tuple({"configurable": {"thread_id": cp_tid}})
                    assert tup is not None
                    saved_pending = tup.checkpoint["channel_values"].get("watchdog_pending")
                    assert isinstance(saved_pending, dict) and saved_pending.get("kind") == "wrap_up"

                # Rerun from checkpoint in `enforce` -> delivers `wrap_up` on T6 and finishes without replaying T1..T5!
                store.rerun(owner, t5["id"], "req-cap5-rerun")
                assert await worker.once()
                d5_after = store.thread(owner, t5["thread_id"])
                assert d5_after["status"] == "completed"
                assert dispatch_count == 6
                assert "[Watchdog wrap-up" in seen_tails[-1]

            # Case B: max_model_calls=6 -> T6 settles, Decide commits `pause`, Act hits `run_turn_limit` BEFORE interrupting!
            dispatch_count = 0
            seen_tails.clear()
            ag6 = store.save_agent(
                owner,
                {
                    "name": "Cap6 Agent",
                    "instructions": "Loop test cap 6.",
                    "model": "",
                    "tools": [],
                    "harness_limits": {"max_model_calls": 6},
                },
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                t6 = store.enqueue(owner, "RERUN_ALLOW_ANSWER_AFTER_6", "req-cap6", agent=ag6["id"])
                # Override handler so T1..T6 all loop, then rerun's fresh turn 7 answers!
                def _cap6_handler(req: httpx.Request) -> httpx.Response:
                    nonlocal dispatch_count
                    dispatch_count += 1
                    if dispatch_count <= 6:
                        return _tool_resp(dispatch_count, "grep", {"path": "repo/unmounted", "pattern": "x"})
                    return _text_resp(dispatch_count, "Completed on fresh rerun turn 7 without immediate pause!")

                worker_c6 = Worker(
                    store, ChatModel(httpx.AsyncClient(transport=httpx.MockTransport(_cap6_handler))), None
                )
                assert await worker_c6.once()
                d6 = store.thread(owner, t6["thread_id"])
                assert d6["status"] == "failed"
                assert dispatch_count == 6
                with store.connection() as db:
                    r6_row = db.execute(
                        "SELECT failed_checkpoint_ref, watchdog_summary FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                        (t6["id"],),
                    ).fetchone()
                assert r6_row is not None and r6_row["watchdog_summary"]["paused"] is False
                async with store.db.async_checkpointer_pool() as pool:
                    saver = AsyncPostgresSaver(pool)
                    cp_tid6 = f"{t6['thread_id']}:{r6_row['failed_checkpoint_ref']['lease']}"
                    tup6 = await saver.aget_tuple({"configurable": {"thread_id": cp_tid6}})
                    assert tup6 is not None
                    saved_p6 = tup6.checkpoint["channel_values"].get("watchdog_pending")
                    assert isinstance(saved_p6, dict) and saved_p6.get("kind") == "pause"

                # Rerun in `enforce` -> resets checkpointed `pause` so turn 7 actually executes and completes!
                store.rerun(owner, t6["id"], "req-cap6-rerun")
                assert await worker_c6.once()
                d6_after = store.thread(owner, t6["thread_id"])
                assert d6_after["status"] == "completed"
                assert dispatch_count == 7

            # Case C: Default budget in `enforce` -> pauses cleanly BEFORE T7 (exactly 6 dispatches!),
            # preserves in-flight supplement message, rejects wrong question_id (`stale_question`),
            # handles idempotent answer retry, and resumes cleanly on user choice!
            dispatch_count = 0
            seen_tails.clear()
            supplement_injected = False

            def _pause_resume_handler(req: httpx.Request) -> httpx.Response:
                nonlocal dispatch_count, supplement_injected
                dispatch_count += 1
                if dispatch_count == 3 and not supplement_injected:
                    supplement_injected = True
                    # Enqueue a user supplement while the run is actively running!
                    store.enqueue(owner, "SUPPLEMENT_NOTE_XYZ", "req-supp-1", thread=tp["thread_id"])
                body = json.loads(req.content.decode("utf-8"))
                all_user = "\n".join(str(m.get("content") or "") for m in body["messages"] if m.get("role") == "user")
                if "Finish with available evidence" in all_user:
                    assert "SUPPLEMENT_NOTE_XYZ" in all_user
                    # Verify the chosen instruction appears exactly once
                    assert all_user.count("Finish with available evidence") == 1
                    return _text_resp(dispatch_count, "Synthesized final report incorporating supplement.")
                return _tool_resp(dispatch_count, "grep", {"path": "repo/unmounted", "pattern": "loop"})

            async with httpx.AsyncClient(transport=httpx.MockTransport(_pause_resume_handler)) as http:
                worker = Worker(store, ChatModel(http), None)
                tp = store.enqueue(owner, "Full enforce pause test", "req-pause-1", agent="general")
                assert await worker.once()

                # Stopped BEFORE T7 -> exactly 6 provider dispatches!
                assert dispatch_count == 6
                dp = store.thread(owner, tp["thread_id"])
                assert dp["status"] == "waiting"
                assert dp["question_id"] is not None
                assert dp["question_options"] == ["Continue", "Finish with available evidence"]
                pq0 = dp["pending_questions"][0]
                assert pq0["kind"] == "watchdog"
                assert pq0["watchdog"]["reason"] == "repeat_error"

                # Verify Execution log recorded `watchdog_pause` on the waiting event
                wait_events = [
                    ev
                    for run_entry in dp["execution_log"]
                    for ev in run_entry["events"]
                    if ev["kind"] == "waiting" and ev["data"].get("reason") == "watchdog_pause"
                ]
                assert len(wait_events) == 1

                # Wrong or missing question_id is rejected with 409 `stale_question`
                from agentos.store import Problem

                with pytest.raises(Problem) as exc_info:
                    store.enqueue(
                        owner,
                        "Wrong question",
                        "req-wrong-q",
                        thread=tp["thread_id"],
                        question="nonexistent-qid",
                    )
                assert exc_info.value.status == 409 and exc_info.value.code == "stale_question"

                # Answer the Watchdog question_id (plus idempotent retry with same request_id)
                ans1 = store.enqueue(
                    owner,
                    "Finish with available evidence",
                    "req-ans-1",
                    thread=tp["thread_id"],
                    question=dp["question_id"],
                )
                ans1_dup = store.enqueue(
                    owner,
                    "Finish with available evidence",
                    "req-ans-1",
                    thread=tp["thread_id"],
                    question=dp["question_id"],
                )
                assert ans1["id"] == ans1_dup["id"]

                assert await worker.once()
                dp_done = store.thread(owner, tp["thread_id"])
                assert dp_done["status"] == "completed"
                assert dispatch_count == 7
                assert "incorporating supplement" in dp_done["messages"][-1]["text"]

            # Case D: Rerun mode downgrade (`observe` clears checkpointed `wrap_up` with zero outgoing suffix)
            # and lease takeover blocks late `Store.finish(..., "waiting")` pause publication!
            dispatch_count = 0
            seen_tails.clear()
            async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_handler)) as http:
                worker_d = Worker(store, ChatModel(http), None)
                td = store.enqueue(owner, "RERUN_ALLOW_ANSWER downgrade test", "req-dg-1", agent=ag5["id"])
                assert await worker_d.once()
                assert store.thread(owner, td["thread_id"])["status"] == "failed"

                # Downgrade Worker to `observe` and rerun -> checkpointed `wrap_up` is cleared (zero `[Watchdog wrap-up` suffix)!
                monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "observe")
                store.rerun(owner, td["id"], "req-dg-rerun")
                assert await worker_d.once()
                assert store.thread(owner, td["thread_id"])["status"] == "completed"
                assert "[Watchdog wrap-up" not in seen_tails[-1]

            # Lease takeover prevents superseded Worker from publishing a Watchdog pause in Store.finish
            t_take = store.enqueue(owner, "Takeover pause fence", "req-takeover-1", agent="general")
            r_old = store.claim()
            assert r_old is not None
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (r_old["id"],))
            r_new = store.claim()
            assert r_new is not None and r_new["lease"] != r_old["lease"]
            # Stale lease tries to publish a Watchdog pause -> completely ignored!
            store.finish(
                r_old,
                "waiting",
                "Stale pause",
                checkpoint_ref={"lease": r_old["lease"], "checkpoint_id": "cp-stale"},
                interrupt_id="intr-stale",
                question_options=["Continue", "Finish with available evidence"],
                pending_questions=[
                    {
                        "question_id": "q-stale",
                        "interrupt_id": "intr-stale",
                        "kind": "watchdog",
                        "text": "Stale pause",
                        "options": ["Continue", "Finish with available evidence"],
                    }
                ],
                watchdog_summary={"coverage": "full", "paused": True, "action_count": 3},
            )
            assert store.thread(owner, t_take["thread_id"])["status"] == "running"
            store.finish(r_new, "completed", "Winning attempt finished cleanly.")
            d_take = store.thread(owner, t_take["thread_id"])
            assert d_take["status"] == "completed"
            assert d_take["question_id"] is None
        finally:
            store.close()


@pytest.mark.asyncio
async def test_block_content_write_precedence_atomic_rollback_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify block-list message content decoration, uncertain-write precedence in `watchdog_act`,
    atomic rollback on `Store.finish` error, pre-upgrade checkpoint compatibility, and reply access checks."""
    from langchain.agents.middleware import ModelRequest, ModelResponse
    from langchain_core.messages import HumanMessage

    from agentos.deep_graph import BudgetNoticeMiddleware, WatchdogActMiddleware
    from agentos.deep_model import BusinessToolError, RunBudget, _strip_budget_notice
    from agentos.store import Problem
    from agentos.telemetry import RunTelemetry

    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "enforce")
    with temporary_test_schema(prefix="wd_g3_extra") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            store.add_member("alice", "alice-pass")
            store.add_member("mallory", "mallory-pass")
            _t1, alice = store.login("alice", "alice-pass", None)
            _t2, mallory = store.login("mallory", "mallory-pass", None)

            # 1. Block-list content decoration + exact suffix stripping preserving user lookalike blocks
            task = store.enqueue(alice, "Private task", "req-blk-1", agent="general")
            run = store.claim()
            assert run is not None
            tel = RunTelemetry.from_run(store, run)
            tel.stage_prompt_notice(
                tel.root_span_id,
                {"kind": "nudge", "primary_reason": "repeat_error", "decision_id": "wd_blk"},
            )
            budget = RunBudget.from_run(run, store)
            bmw = BudgetNoticeMiddleware(budget, tel, include_watchdog=True)
            block_msg = HumanMessage(
                content=[
                    {"type": "text", "text": "User block [Watchdog hint (repeat_error): keep me]"}
                ]
            )
            captured_req: list[ModelRequest[Any]] = []

            async def _fake_model_handler(req: ModelRequest[Any]) -> ModelResponse[Any]:
                captured_req.append(req)
                from langchain_core.messages import AIMessage

                return ModelResponse(result=[AIMessage(content="ok")])

            class _DummyModel:
                def __init__(self) -> None:
                    self.profile = {"max_input_tokens": 128000}

            await bmw.awrap_model_call(
                ModelRequest(model=_DummyModel(), messages=[block_msg]),  # type: ignore[arg-type]
                _fake_model_handler,
            )
            sent_msg = captured_req[0].messages[-1]
            assert isinstance(sent_msg.content, list) and len(sent_msg.content) == 2
            assert "[Watchdog hint" in str(sent_msg.content[1]["text"])
            ephemeral = str(sent_msg.additional_kwargs["_agentos_ephemeral_notice"])
            stripped = _strip_budget_notice(
                [{"role": "user", "content": sent_msg.content}],
                exact_ephemeral_suffix=ephemeral,
            )
            assert len(stripped[0]["content"]) == 1
            assert "keep me" in stripped[0]["content"][0]["text"]

            # 2. Pre-upgrade checkpoint state without `watchdog_pending` key -> `WatchdogActMiddleware` is a clean no-op
            act_mw = WatchdogActMiddleware(tel, stage="agent", budget=budget, is_child=False)
            assert await act_mw.abefore_model({"messages": [block_msg]}, None) is None  # type: ignore[arg-type]

            # 3. Uncertain external write in `pending_tool_writes` takes priority over `watchdog_pending` (`pause`)!
            from agentos.pending_writes import mark_uncertain, reserve_write

            reserve_write(store, run, "ck-1", "ext_write", "idem-1", "hash-1")
            mark_uncertain(store, run["task"], "ck-1")
            with pytest.raises(BusinessToolError, match="tool_outcome_unknown"):
                await act_mw.abefore_model(
                    {
                        "messages": [block_msg],
                        "watchdog_pending": {"kind": "pause", "decision_id": "wd_p_unc"},
                    },
                    None,  # type: ignore[arg-type]
                )
            with store.connection(True) as db:
                db.execute("DELETE FROM pending_tool_writes WHERE task = %s", (run["task"],))

            # 4. Atomic rollback: if `_publish_outcome` raises mid-transaction inside `Store.finish`,
            # ZERO partial `paused` summary, `watchdog` span, or `thread_checkpoints` row commits!
            orig_pub = store._publish_outcome

            def _boom_publish(*_args: Any, **_kwargs: Any) -> Any:
                raise RuntimeError("simulated_mid_finish_crash")

            monkeypatch.setattr(store, "_publish_outcome", _boom_publish)
            with pytest.raises(RuntimeError, match="simulated_mid_finish_crash"):
                store.finish(
                    run,
                    "waiting",
                    "Paused",
                    checkpoint_ref={"lease": run["lease"], "checkpoint_id": "cp-rb"},
                    interrupt_id="intr-rb",
                    question_options=["Continue", "Finish with available evidence"],
                    pending_questions=[
                        {
                            "question_id": "q-rb",
                            "interrupt_id": "intr-rb",
                            "kind": "watchdog",
                            "text": "Paused",
                            "options": ["Continue", "Finish with available evidence"],
                            "watchdog": {"decision_id": "wd_rb", "reason": "repeat_error"},
                        }
                    ],
                    watchdog_summary={"coverage": "full", "paused": True, "action_count": 3},
                )
            monkeypatch.setattr(store, "_publish_outcome", orig_pub)

            with store.connection() as db:
                r_after_rb = db.execute(
                    "SELECT state, watchdog_summary FROM runs WHERE id = %s", (run["id"],)
                ).fetchone()
                sp_after_rb = db.execute(
                    "SELECT COUNT(*) AS c FROM trace_spans WHERE run = %s AND operation = 'watchdog'",
                    (run["id"],),
                ).fetchone()
                cp_after_rb = db.execute(
                    "SELECT COUNT(*) AS c FROM thread_checkpoints WHERE task = %s",
                    (run["task"],),
                ).fetchone()
            assert r_after_rb is not None and r_after_rb["state"] == "running"
            assert r_after_rb["watchdog_summary"] is None
            assert sp_after_rb is not None and int(sp_after_rb["c"]) == 0
            assert cp_after_rb is not None and int(cp_after_rb["c"]) == 0

            # Now publish the Watchdog pause cleanly and verify unauthorized member `mallory` gets 404 (`not_found`)
            store.finish(
                run,
                "waiting",
                "Paused",
                checkpoint_ref={"lease": run["lease"], "checkpoint_id": "cp-ok"},
                interrupt_id="intr-ok",
                question_options=["Continue", "Finish with available evidence"],
                pending_questions=[
                    {
                        "question_id": "q-ok",
                        "interrupt_id": "intr-ok",
                        "kind": "watchdog",
                        "text": "Paused",
                        "options": ["Continue", "Finish with available evidence"],
                        "watchdog": {"decision_id": "wd_ok", "reason": "repeat_error"},
                    }
                ],
                watchdog_summary={"coverage": "full", "paused": True, "action_count": 3},
            )
            with pytest.raises(Problem) as mallory_exc:
                store.enqueue(
                    mallory,
                    "Continue",
                    "req-mallory",
                    thread=task["thread_id"],
                    question="q-ok",
                )
            assert mallory_exc.value.status == 404
        finally:
            store.close()


def _tool_resp(turn: int, name: str, args: dict[str, Any]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": f"cmpl-t{turn}",
            "model": "wd-test",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"call_t{turn}",
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 900, "completion_tokens": 20, "total_tokens": 920},
        },
    )


def _text_resp(turn: int, text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": f"cmpl-done-{turn}",
            "model": "wd-test",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 700, "completion_tokens": 20, "total_tokens": 720},
        },
    )
