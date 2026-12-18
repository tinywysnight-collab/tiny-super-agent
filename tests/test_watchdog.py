"""Deterministic unit, policy, schema, and launcher tests for Watchdog V1."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pg_harness import temporary_test_schema

from agentos.api import create_app
from agentos.store import Settings, Store
from agentos.watchdog import (
    WATCHDOG_POLICY_VERSION,
    InvocationWatchdog,
    OperationFact,
    TurnFact,
    check_virtual_path_availability,
    parse_worker_watchdog_mode,
    replay_watchdog_from_spans,
    resolve_effective_mode,
)


def test_worker_mode_parsing_and_invocation_mode_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTOS_WATCHDOG_MODE", raising=False)
    assert parse_worker_watchdog_mode() == "observe"

    for valid in ("observe", "nudge", "enforce", " ENFORCE "):
        monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", valid)
        assert parse_worker_watchdog_mode() == valid.strip().lower()

    for bad in ("", "strict", "off", "v2"):
        monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", bad)
        with pytest.raises(ValueError, match="invalid_watchdog_mode"):
            parse_worker_watchdog_mode()

    # Main Agent resolution
    assert resolve_effective_mode("enforce", "inherit") == "enforce"
    assert resolve_effective_mode("enforce", "nudge") == "nudge"
    assert resolve_effective_mode("enforce", "observe") == "observe"
    assert resolve_effective_mode("observe", "enforce") == "observe"

    # Built-in general-purpose inherits caller's effective mode
    assert (
        resolve_effective_mode(
            "enforce",
            "inherit",
            caller_effective_mode="observe",
            is_general_purpose_subagent=True,
        )
        == "observe"
    )
    assert (
        resolve_effective_mode(
            "observe",
            "inherit",
            caller_effective_mode="enforce",
            is_general_purpose_subagent=True,
        )
        == "observe"
    )

    # Configured specialist resolves from its own pinned version capped only by Worker mode
    assert (
        resolve_effective_mode(
            "enforce",
            "inherit",
            caller_effective_mode="observe",
            is_general_purpose_subagent=False,
        )
        == "enforce"
    )
    assert (
        resolve_effective_mode(
            "enforce",
            "observe",
            caller_effective_mode="enforce",
            is_general_purpose_subagent=False,
        )
        == "observe"
    )
    assert (
        resolve_effective_mode(
            "observe",
            "enforce",
            caller_effective_mode="enforce",
            is_general_purpose_subagent=False,
        )
        == "observe"
    )


def test_repeat_error_read_cycle_and_mixed_batch_boundaries() -> None:
    wd = InvocationWatchdog(
        invocation_id="inv-main",
        stage="agent",
        effective_mode="enforce",
        worker_mode="enforce",
        is_child=False,
    )
    assert wd.policy_version == WATCHDOG_POLICY_VERSION

    # Two consecutive recoverable errors with reordered JSON keys -> no trigger yet
    t1 = wd.evaluate_settled_turn(
        TurnFact(
            turn_index=1,
            chat_span_id="c1",
            input_tokens=1200,
            operations=(
                OperationFact(
                    tool_name="lookup_pr",
                    args={"number": 17, "repo": "demo/shop"},
                    status="error",
                    error_class="missing_required_arguments",
                    result={"error": "missing_required_arguments", "missing": ["summary"]},
                    span_id="t1",
                    read_only=True,
                ),
            ),
        )
    )
    assert t1 is None

    t2 = wd.evaluate_settled_turn(
        TurnFact(
            turn_index=2,
            chat_span_id="c2",
            input_tokens=1300,
            operations=(
                OperationFact(
                    tool_name="lookup_pr",
                    args={"repo": "demo/shop", "number": 17},
                    status="error",
                    error_class="missing_required_arguments",
                    result={"missing": ["summary"], "error": "missing_required_arguments"},
                    span_id="t2",
                    read_only=True,
                ),
            ),
        )
    )
    assert t2 is None

    # Third equivalent error -> repeat_error nudge
    t3 = wd.evaluate_settled_turn(
        TurnFact(
            turn_index=3,
            chat_span_id="c3",
            input_tokens=1400,
            operations=(
                OperationFact(
                    tool_name="lookup_pr",
                    args={"repo": "demo/shop", "number": 17},
                    status="error",
                    error_class="missing_required_arguments",
                    result={"error": "missing_required_arguments", "missing": ["summary"]},
                    span_id="t3",
                    read_only=True,
                ),
            ),
        )
    )
    assert t3 is not None
    assert t3.primary_reason == "repeat_error"
    assert t3.pending_action == "nudge"
    wd.confirm_action_dispatched(t3.decision_id)

    # Mixed batch with one duplicate failure and one new valid read -> clears escalation!
    t4 = wd.evaluate_settled_turn(
        TurnFact(
            turn_index=4,
            chat_span_id="c4",
            input_tokens=1500,
            operations=(
                OperationFact(
                    tool_name="lookup_pr",
                    args={"repo": "demo/shop", "number": 17},
                    status="error",
                    error_class="missing_required_arguments",
                    result={"error": "missing_required_arguments", "missing": ["summary"]},
                    span_id="t4a",
                    read_only=True,
                ),
                OperationFact(
                    tool_name="read_repo_file",
                    args={"repo": "demo/shop", "path": "README.md", "ref": "a1b2c3"},
                    status="ok",
                    result={"content": "# Shop service"},
                    span_id="t4b",
                    read_only=True,
                    immutable_read=True,
                ),
            ),
        )
    )
    assert t4 is not None and t4.outcome == "recovered" and t4.pending_action is None

    # Two later failures cannot inherit the cleared streak
    for idx in (5, 6):
        res = wd.evaluate_settled_turn(
            TurnFact(
                turn_index=idx,
                chat_span_id=f"c{idx}",
                input_tokens=1000,
                operations=(
                    OperationFact(
                        tool_name="lookup_pr",
                        args={"repo": "demo/shop", "number": 17},
                        status="error",
                        error_class="missing_required_arguments",
                        result={"error": "missing_required_arguments", "missing": ["summary"]},
                        span_id=f"t{idx}",
                        read_only=True,
                    ),
                ),
            )
        )
        assert res is None

    # Repeat read: 3 equal immutable reads in 5 turns without intervening new evidence (A, todo, A, err, A)
    rep = InvocationWatchdog(
        invocation_id="inv-rep",
        stage="agent",
        effective_mode="nudge",
        worker_mode="nudge",
        is_child=False,
    )
    op_a = OperationFact(
        tool_name="read_repo_file",
        args={"path": "a.py", "ref": "rev1"},
        status="ok",
        result={"text": "alpha"},
        span_id="sa",
        read_only=True,
        immutable_read=True,
    )
    op_b = OperationFact(
        tool_name="read_repo_file",
        args={"path": "b.py", "ref": "rev1"},
        status="ok",
        result={"text": "beta"},
        span_id="sb",
        read_only=True,
        immutable_read=True,
    )
    op_todo = OperationFact(
        tool_name="write_todos",
        args={"todos": ["check a"]},
        status="ok",
        result={"ok": True},
        span_id="stodo",
        read_only=False,
        is_todo=True,
    )
    rep_seq = [op_a, op_todo, op_a, op_todo, op_a]
    rep_decs = [
        rep.evaluate_settled_turn(
            TurnFact(turn_index=i, chat_span_id=f"r-{i}", input_tokens=1000, operations=(op,))
        )
        for i, op in enumerate(rep_seq, start=1)
    ]
    assert rep_decs[3] is None
    assert rep_decs[4] is not None and rep_decs[4].primary_reason == "repeat_read"

    # Fresh cycle A B A B A B: T1(A) and T2(B) establish first pair; T5 has no trigger yet; T6 triggers cycle!
    cyc = InvocationWatchdog(
        invocation_id="inv-cycle",
        stage="agent",
        effective_mode="nudge",
        worker_mode="nudge",
        is_child=False,
    )
    decisions = []
    for idx, op in enumerate((op_a, op_b, op_a, op_b, op_a, op_b), start=1):
        d = cyc.evaluate_settled_turn(
            TurnFact(
                turn_index=idx,
                chat_span_id=f"cyc-{idx}",
                input_tokens=2000,
                operations=(
                    OperationFact(
                        tool_name=op.tool_name,
                        args=op.args,
                        status=op.status,
                        result=op.result,
                        span_id=f"sp-{idx}",
                        read_only=True,
                        immutable_read=True,
                    ),
                ),
            )
        )
        if d is not None and d.pending_action:
            cyc.confirm_action_dispatched(d.decision_id)
        decisions.append(d)
    assert decisions[4] is None
    assert decisions[5] is not None and decisions[5].primary_reason == "cycle"
    assert decisions[5].pending_action == "nudge"

    # Overlapping repeat_read + cycle when A and B were already read once: nudge fires once on T7, T8 upgrades to cycle with no 2nd hint!
    cyc2 = InvocationWatchdog(
        invocation_id="inv-cycle2",
        stage="agent",
        effective_mode="nudge",
        worker_mode="nudge",
        is_child=False,
    )
    decs2 = []
    for idx, op in enumerate((op_a, op_b, op_a, op_b, op_a, op_b, op_a, op_b), start=1):
        d = cyc2.evaluate_settled_turn(
            TurnFact(
                turn_index=idx,
                chat_span_id=f"cyc2-{idx}",
                input_tokens=1000,
                operations=(op,),
            )
        )
        if d is not None and d.pending_action:
            cyc2.confirm_action_dispatched(d.decision_id)
        decs2.append(d)
    # T1(A), T2(B), T3(A), T4(B), T5(A), T6(B): T6 hits cycle -> nudge once; T7/T8 keep episode with zero second hint!
    assert sum(1 for d in decs2 if d and d.pending_action == "nudge") == 1


def test_weak_signals_token_thresholds_polling_and_full_enforce_escalation() -> None:
    # 49,999 vs 50,000 tokens and missing token counts on 4 planning turns
    for tokens_seq, expect_high in (
        ((12500, 12500, 12500, 12499), False),
        ((12500, 12500, 12500, 12500), True),
        ((12500, 12500, 12500, None), False),
    ):
        wd = InvocationWatchdog(
            invocation_id="inv-plan",
            stage="agent",
            effective_mode="enforce",
            worker_mode="enforce",
            is_child=False,
        )
        last = None
        for idx, tok in enumerate(tokens_seq, start=1):
            last = wd.evaluate_settled_turn(
                TurnFact(
                    turn_index=idx,
                    chat_span_id=f"p{idx}",
                    input_tokens=tok,
                    operations=(
                        OperationFact(
                            tool_name="write_todos",
                            args={"todos": [f"step-{idx}"]},
                            status="ok",
                            result={"ok": True},
                            span_id=f"todo-{idx}",
                            read_only=False,
                            is_todo=True,
                        ),
                    ),
                )
            )
            if idx < 4:
                assert last is None
        assert last is not None
        assert "no_progress" in last.reasons
        assert ("high_input" in last.reasons) is expect_high
        assert last.pending_action == "nudge"
        wd.confirm_action_dispatched(last.decision_id)

        # Further planning turns in enforce MUST NOT trigger wrap_up or pause
        for idx in (5, 6, 7):
            nxt = wd.evaluate_settled_turn(
                TurnFact(
                    turn_index=idx,
                    chat_span_id=f"p{idx}",
                    input_tokens=15000,
                    operations=(
                        OperationFact(
                            tool_name="write_todos",
                            args={"todos": [f"step-{idx}"]},
                            status="ok",
                            result={"ok": True},
                            span_id=f"todo-{idx}",
                            read_only=False,
                            is_todo=True,
                        ),
                    ),
                )
            )
            assert nxt is None or nxt.pending_action is None

    # Full enforce sequence on persistent blocker: T1..T3 -> nudge on T4; T4,T5 -> wrap_up on T6; T6 -> pause before T7
    enf = InvocationWatchdog(
        invocation_id="inv-enf",
        stage="agent",
        effective_mode="enforce",
        worker_mode="enforce",
        is_child=False,
    )
    actions: dict[int, str | None] = {}
    for idx in range(1, 7):
        dec = enf.evaluate_settled_turn(
            TurnFact(
                turn_index=idx,
                chat_span_id=f"e{idx}",
                input_tokens=1000,
                operations=(
                    OperationFact(
                        tool_name="read_repo_file",
                        args={"repo": "demo/shop", "path": "missing.py"},
                        status="error",
                        error_class="tool_http_404",
                        result={"error": "tool_http_404"},
                        span_id=f"ef{idx}",
                        read_only=True,
                    ),
                ),
            )
        )
        actions[idx] = dec.pending_action if dec else None
        if dec and dec.pending_action in ("nudge", "wrap_up"):
            enf.confirm_action_dispatched(dec.decision_id)
    assert actions == {1: None, 2: None, 3: "nudge", 4: None, 5: "wrap_up", 6: "pause"}


def test_virtual_path_availability_and_agent_policy_persistence() -> None:
    files = {
        "/notes/report.md": {"content": ["hello"]},
        "/large_tool_results/call_1": {"content": ["saved"]},
    }
    routes = {"/skills/main/"}
    denied = ["/skills/sub-other/**"]

    # Unmounted repository directory -> unavailable under /repo
    miss = check_virtual_path_availability(
        tool_name="grep",
        args={"path": "repo/tests", "pattern": "accept"},
        state_files=files,
        authorized_mounts=routes,
        denied_globs=denied,
        enabled_tools=["read_repo_file", "unrelated_write"],
        read_only_tools={"read_repo_file"},
    )
    assert not miss.available
    assert miss.unavailable_root == "/repo"
    assert "/large_tool_results/call_1" in miss.suggested_handles
    assert miss.suggested_tools == ("read_repo_file",)

    # Implied directory /notes, root glob **/auth.py, and missing file inside /notes -> valid
    for tool_name, args in (
        ("grep", {"path": "/notes", "pattern": "absent"}),
        ("ls", {"path": "/notes"}),
        ("glob", {"path": "/", "pattern": "**/auth.py"}),
        ("read_file", {"file_path": "/notes/missing.md"}),
    ):
        ok = check_virtual_path_availability(
            tool_name=tool_name,
            args=args,
            state_files=files,
            authorized_mounts=routes,
            denied_globs=denied,
            enabled_tools=["read_repo_file"],
            read_only_tools={"read_repo_file"},
        )
        assert ok.available

    # Denied sibling skill path -> treated as permission-governed (available=True so stock denial runs)
    den = check_virtual_path_availability(
        tool_name="read_file",
        args={"file_path": "/skills/sub-other/SKILL.md"},
        state_files=files,
        authorized_mounts=routes,
        denied_globs=denied,
        enabled_tools=["read_repo_file"],
        read_only_tools={"read_repo_file"},
    )
    assert den.available and den.permission_denied

    # Replay reducer rejects legacy empty_result-only spans as proof of scope_unavailable
    legacy_replay = replay_watchdog_from_spans(
        [
            {
                "span_id": "c1",
                "parent_span_id": "root",
                "operation": "chat",
                "stage": "agent",
                "status": "ok",
                "started_at": 1.0,
                "attributes": {"gen_ai.usage.input_tokens": 500},
            },
            {
                "span_id": "t1",
                "parent_span_id": "c1",
                "operation": "execute_tool",
                "stage": "agent",
                "name": "grep",
                "status": "ok",
                "started_at": 1.1,
                "attributes": {
                    "gen_ai.tool.name": "grep",
                    "agentos.vfs.path": "repo/tests",
                    "agentos.vfs.empty_result": True,
                },
            },
        ]
    )
    assert legacy_replay["coverage"] in ("partial", "unavailable")
    assert not any(f["reason"] == "scope_unavailable" for f in legacy_replay["findings"])

    # Database & API persistence of watchdog_mode across partial updates and heartbeats
    with temporary_test_schema(prefix="wd_pol") as (_schema, dsn):
        store = Store(Settings(dsn, "owner", "owner-pass"))
        try:
            store.initialize()
            store.add_member("alice", "alice-pass")
            with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
                client.post(
                    "/api/login", json={"username": "owner", "password": "owner-pass"}
                ).raise_for_status()
                created = (
                    client.post(
                        "/api/agents",
                        json={
                            "name": "Polling Watcher",
                            "instructions": "Check build status.",
                            "tools": [],
                            "watchdog_mode": "observe",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                assert created["watchdog_mode"] == "observe"
                assert created["version"] == 1

                # Partial update omitting watchdog_mode preserves "observe" on version 2
                updated = (
                    client.put(
                        f"/api/agents/{created['id']}",
                        json={
                            "name": "Polling Watcher",
                            "instructions": "Check build status carefully.",
                            "tools": [],
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                assert updated["version"] == 2
                assert updated["watchdog_mode"] == "observe"
                listed = next(
                    a for a in client.get("/api/agents").json() if a["id"] == created["id"]
                )
                assert listed["watchdog_mode"] == "observe"

                # Non-admin member rejected with 403
                client.post(
                    "/api/login", json={"username": "alice", "password": "alice-pass"}
                ).raise_for_status()
                resp = client.put(
                    f"/api/agents/{created['id']}",
                    json={
                        "name": "Polling Watcher",
                        "instructions": "Tamper",
                        "tools": [],
                        "watchdog_mode": "enforce",
                    },
                )
                assert resp.status_code == 403

            store.upsert_worker_heartbeat(
                worker_id="w1",
                instance="i1",
                hostname="local",
                pid=1234,
                managed=False,
                state="idle",
                active_run=None,
                started_at=100.0,
                watchdog_mode="enforce",
                now=105.0,
            )
            with store.connection() as db:
                hb = db.execute(
                    "SELECT watchdog_mode FROM worker_heartbeats WHERE worker_id = 'w1'"
                ).fetchone()
                assert hb is not None and hb["watchdog_mode"] == "enforce"
        finally:
            store.close()


def test_unknown_evidence_gap_and_invalid_worker_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    import psycopg
    from acceptance_watchdog import run_watchdog_harness, validate_launcher_dsn

    from agentos import main as agentos_main

    # 1.2: Unknown evidence (incomplete_provenance / overflowed) breaks trailing streak cleanly
    wd = InvocationWatchdog(
        invocation_id="inv-gap",
        stage="agent",
        effective_mode="enforce",
        worker_mode="enforce",
        is_child=False,
    )
    err_op = OperationFact(
        tool_name="lookup_pr",
        args={"repo": "demo/shop", "number": 9},
        status="error",
        error_class="missing_required_arguments",
        result={"error": "missing_required_arguments"},
        span_id="sp-e",
        read_only=True,
    )
    assert wd.evaluate_settled_turn(TurnFact(1, "c1", 500, (err_op,))) is None
    assert wd.evaluate_settled_turn(TurnFact(2, "c2", 500, (err_op,))) is None
    # Turn 3 has incomplete provenance -> must act as a gap rather than 3rd confirmed error
    assert (
        wd.evaluate_settled_turn(
            TurnFact(3, "c3", 500, (err_op,), incomplete_provenance=True)
        )
        is None
    )
    # Turn 4 is only 1 confirmed error after the gap -> must NOT trigger repeat_error
    assert wd.evaluate_settled_turn(TurnFact(4, "c4", 500, (err_op,))) is None

    # 1.3: Invalid AGENTOS_WATCHDOG_MODE fails fast at Worker startup
    import asyncio
    from typing import Any, cast

    monkeypatch.setenv("AGENTOS_WATCHDOG_MODE", "bogus_mode")
    with pytest.raises(ValueError, match="invalid_watchdog_mode"):
        asyncio.run(agentos_main.work(cast(Any, None)))
    monkeypatch.delenv("AGENTOS_WATCHDOG_MODE", raising=False)

    # 1.3 UI wiring check: models.js, workspace.js, strings.js, and README.md
    static_dir = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    models_js = (static_dir / "models.js").read_text(encoding="utf-8")
    workspace_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    strings_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    readme_md = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert 'name="watchdog_mode"' in models_js
    assert "[name=watchdog_mode]" in workspace_js
    assert "watchdogMode:" in strings_js
    assert "AGENTOS_WATCHDOG_MODE" in readme_md

    # 1.1: Refusal of non-test DSNs + isolated harness smoke turn + schema removal
    for forbidden in ("postgresql:///agentos_dev", "postgresql:///agentos_uat"):
        with pytest.raises(RuntimeError):
            validate_launcher_dsn(forbidden)

    observed: dict[str, object] = {}

    def _run_normal_turn(info: dict[str, object]) -> None:
        client = info["client"]
        accounts = info["accounts"]
        agents = info["agents"]
        fixture = info["fixture"]
        assert hasattr(client, "post")
        assert isinstance(accounts, dict) and isinstance(agents, dict)
        client.post(
            "/api/login", json={"username": "alice", "password": accounts["alice"]}
        ).raise_for_status()
        dispatched = (
            client.post(
                "/api/tasks",
                json={
                    "text": "WD writing summarize paragraph cleanly",
                    "request_id": "wd-smoke-1",
                    "agent_id": agents["qa_reviewer"],
                },
            )
            .raise_for_status()
            .json()
        )
        import time

        tid = dispatched["thread_id"]
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            d = client.get(f"/api/threads/{tid}").raise_for_status().json()
            if d["status"] == "completed":
                observed["detail"] = d
                break
            assert d["status"] != "failed", f"Unexpected smoke failure: {d}"
            time.sleep(0.1)
        assert "detail" in observed
        ledger = fixture.sanitized_ledger()  # type: ignore[attr-defined]
        assert len(ledger) >= 1
        assert "wd-local-fixture" not in str(ledger)

    summary = run_watchdog_harness(mode=None, on_ready=_run_normal_turn)
    assert str(summary["schema"]).startswith("wd_")
    with psycopg.connect(str(summary["root_dsn"]), autocommit=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            (summary["schema"],),
        ).fetchone()
        assert row is None


def test_launcher_documented_queries_and_controls() -> None:
    import time
    from typing import Any

    from acceptance_watchdog import run_watchdog_harness

    def _exercise_wd13(info: dict[str, Any]) -> None:
        ctrl = info["controller"]
        seeded = ctrl.execute("seed explorer")
        assert seeded["seeded_tasks"] == 16

        ctrl.execute("spawn worker-b observe")
        with ctrl.client_for("owner") as owner_c:
            obs = owner_c.get("/api/observability").raise_for_status().json()
            assert obs["workers"]["watchdog_modes"] == {"enforce": 1, "observe": 1, "nudge": 0}
            assert obs["workers"]["mixed_modes"] is True
            assert obs["queue"]["waiting_tasks"] == 2
            assert obs["queue"]["watchdog_waiting_tasks"] == 1
            assert obs["traces"]["watchdog_paused_24h"] == 2
            assert obs["traces"]["watchdog_intervened_24h"] == 2
            assert obs["traces"]["watchdog_observed_24h"] == 2

            prom = owner_c.get("/metrics").raise_for_status().text
            assert 'agentos_watchdog_workers{mode="enforce"} 1' in prom
            assert 'agentos_watchdog_workers{mode="observe"} 1' in prom
            assert "agentos_watchdog_waiting_tasks 1" in prom
            assert 'agentos_watchdog_runs_24h{disposition="paused"} 2' in prom
            assert 'agentos_watchdog_runs_24h{disposition="intervened"} 2' in prom
            assert 'agentos_watchdog_runs_24h{disposition="observed"} 2' in prom

            om = owner_c.get(
                "/metrics", headers={"Accept": "application/openmetrics-text"}
            ).raise_for_status().text
            assert om.strip().endswith("# EOF")
            assert 'agentos_watchdog_runs_24h{disposition="paused"} 2' in om

        ctrl.execute("stop worker-b")

        with ctrl.client_for("alice") as alice_c:
            p1 = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "intervened"},
            ).raise_for_status().json()
            assert len(p1["items"]) == 10
            assert p1["next"]
            p2 = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "intervened", "before": p1["next"]},
            ).raise_for_status().json()
            assert len(p2["items"]) == 2

            obs_only = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "observed"},
            ).raise_for_status().json()
            assert len(obs_only["items"]) == 1

            paused_all = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "paused"},
            ).raise_for_status().json()
            assert len(paused_all["items"]) == 4

            paused_wait = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "paused", "state": "waiting"},
            ).raise_for_status().json()
            assert len(paused_wait["items"]) == 1

            paused_done = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "paused", "state": "completed"},
            ).raise_for_status().json()
            assert len(paused_done["items"]) == 3

            paused_24h = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "paused", "days": 1},
            ).raise_for_status().json()
            assert len(paused_24h["items"]) == 1

            pre_part = ctrl.execute("audit partitions")
            assert pre_part["m_expired_attached"] is True
            assert pre_part["m_retained_attached"] is True

            ctrl.execute("prune spans 90")
            post_part = ctrl.execute("audit partitions")
            assert post_part["m_expired_attached"] is False
            assert post_part["m_expired_spans"] == 0
            assert post_part["m_retained_attached"] is True
            assert post_part["m_retained_spans"] > 0

            paused_after_prune = alice_c.get(
                "/api/observability/traces",
                params={"q": "WD list", "watchdog": "paused"},
            ).raise_for_status().json()
            assert len(paused_after_prune["items"]) == 4

    run_watchdog_harness(mode="enforce", on_ready=_exercise_wd13)

    def _exercise_wd15(info: dict[str, Any]) -> None:
        ctrl = info["controller"]
        with ctrl.client_for("alice") as alice_c:
            disp = (
                alice_c.post(
                    "/api/tasks",
                    json={
                        "text": "WD modes missing-summary",
                        "request_id": "wd15-run-1",
                        "agent_id": info["agents"]["qa_reviewer"],
                    },
                )
                .raise_for_status()
                .json()
            )
            th_id = disp["thread_id"]
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                det = alice_c.get(f"/api/threads/{th_id}").raise_for_status().json()
                if det["status"] == "completed":
                    break
                assert det["status"] != "failed"
                time.sleep(0.15)
            assert det["status"] == "completed"
            tr = alice_c.get(f"/api/threads/{th_id}/traces").raise_for_status().json()
            run_id = tr["runs"][0]["run_id"]
            ledger_before = ctrl.execute("ledger")["count"]

            rep_a = alice_c.get(
                f"/api/threads/{th_id}/runs/{run_id}/watchdog-replay",
                params={"mode": "enforce"},
            ).raise_for_status().json()
            rep_b = alice_c.get(
                f"/api/threads/{th_id}/runs/{run_id}/watchdog-replay",
                params={"mode": "enforce"},
            ).raise_for_status().json()
            assert rep_a == rep_b
            assert rep_a["coverage"] == "full"
            assert any(f["reason"] == "repeat_error" and f["turn_index"] == 3 for f in rep_a["findings"])

            ctrl.execute(f"prune payloads {run_id}")
            rep_c = alice_c.get(
                f"/api/threads/{th_id}/runs/{run_id}/watchdog-replay",
                params={"mode": "enforce"},
            ).raise_for_status().json()
            assert rep_c["findings"] == rep_a["findings"]

            seeded_rep = ctrl.execute("seed replay")
            emp = seeded_rep["empty_flags_only"]
            emp_rep = alice_c.get(
                f"/api/threads/{emp['thread_id']}/runs/{emp['run_id']}/watchdog-replay",
                params={"mode": "enforce"},
            ).raise_for_status().json()
            assert not any(f["reason"] == "scope_unavailable" for f in emp_rep["findings"])

            miss = seeded_rep["missing_spans"]
            miss_rep = alice_c.get(
                f"/api/threads/{miss['thread_id']}/runs/{miss['run_id']}/watchdog-replay",
                params={"mode": "enforce"},
            ).raise_for_status().json()
            assert miss_rep["coverage"] == "unavailable"

            mismatch = ctrl.execute("probe mismatch")
            assert mismatch["status_code"] == 404
            assert ctrl.execute("ledger")["count"] == ledger_before

    run_watchdog_harness(mode="observe", on_ready=_exercise_wd15)
