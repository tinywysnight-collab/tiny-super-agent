"""PostgreSQL storage pool, schema, partitioning, concurrency, and migration tests."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pg_harness
import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from test_deep_worker import instruction, reply

from agentos.api import create_app
from agentos.channels import ChannelPoller
from agentos.crypto import cipher
from agentos.db import (
    DEFAULT_DB_SCHEMA,
    Database,
    _assert_non_public_current_schema,
    assert_test_database_dsn,
    ensure_run_events_partitions_on_conn,
    extract_search_path_schemas,
    is_transient_db_error,
    jsonb,
    partition_name_for_month,
    run_with_db_retry,
    shift_utc_month,
    utc_month_bounds,
    utc_month_for_timestamp,
    validate_postgres_dsn,
    with_search_path,
)
from agentos.main import main as cli_main
from agentos.runtime import ChatModel, ModelReply, Worker
from agentos.sqlite_import import (
    ImportConflictError,
    ImportPreFlightError,
    import_sqlite_workspace,
)
from agentos.store import Settings, Store

OWNED_SEQUENCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("runs", "seq"),
    ("messages", "seq"),
    ("tool_calls", "seq"),
    ("run_events", "seq"),
    ("model_connection_revisions", "revision"),
    ("users", "seq"),
    ("agents", "seq"),
    ("model_calls", "seq"),
    ("plugin_wheels", "seq"),
    ("plugin_installs", "seq"),
    ("channel_events", "seq"),
    ("mcp_waits", "seq"),
)

SCHEMA_SQL_PATH = Path(__file__).resolve().parents[1] / "src" / "agentos" / "schema.sql"


def _apply_schema(database: Database) -> None:
    ddl = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with database.connection(True) as db:
        db.execute(ddl)
    database.ensure_rolling_run_events_partitions()
    database.setup_checkpointer_schema()


def test_dsn_validation_rejects_sqlite_paths_and_guard_blocks_non_test_db() -> None:
    for bad in (
        ".agentos/workspace.sqlite3",
        "workspace.db",
        "file:///tmp/test.sqlite",
        Path(".agentos/workspace.sqlite3"),
        "",
        "postgresql://127.0.0.1:5432/",
    ):
        with pytest.raises(ValueError, match="PostgreSQL"):
            validate_postgres_dsn(bad)

    assert validate_postgres_dsn("postgresql:///agentos_test") == "postgresql:///agentos_test"

    # Dedicated `agentos` schema defaulting (never `public`, zero `,public` fallback)
    default_cfg = Settings("postgresql:///agentos_dev")
    assert default_cfg.schema == DEFAULT_DB_SCHEMA == "agentos"
    assert extract_search_path_schemas(default_cfg.database) == ["agentos"]

    # Hard rejection of `public` schema across DSNs, helpers, Settings, Database, and runtime hook
    for public_dsn in (
        "postgresql:///agentos_dev?options=-csearch_path%3Dpublic",
        "postgresql:///agentos_dev?options=-csearch_path%3DPUBLIC",
        "postgresql:///agentos_dev?options=-csearch_path%3Dagentos%2Cpublic",
    ):
        with pytest.raises(ValueError, match="public"):
            validate_postgres_dsn(public_dsn)
        with pytest.raises(ValueError, match="public"):
            Settings(public_dsn)
        with pytest.raises(ValueError, match="public"):
            Database(public_dsn)

    with pytest.raises(ValueError, match="public"):
        with_search_path("postgresql:///agentos_dev", "public")
    with pytest.raises(ValueError, match="public"):
        Settings("postgresql:///agentos_dev", schema="public")
    with pytest.raises(ValueError, match="public"):
        Database("postgresql:///agentos_dev", schema="public")
    with pytest.raises(RuntimeError, match="public"):
        _assert_non_public_current_schema("public")

    for non_test in (
        "postgresql:///agentos_dev",
        "postgresql:///agentos_uat",
        "postgresql://127.0.0.1:5432/production",
    ):
        with pytest.raises(RuntimeError, match="Refusing destructive test schema"):
            assert_test_database_dsn(non_test)
        with (
            pytest.raises(RuntimeError, match="Refusing destructive test schema"),
            pg_harness.temporary_test_schema(non_test),
        ):
            pass


def test_pool_guardrails_idempotent_schema_and_all_12_owned_sequences() -> None:
    with pg_harness.temporary_test_schema() as (_schema, dsn):
        database = Database(dsn, min_size=1, max_size=4)
        try:
            with database.connection() as db:
                tz = db.execute("SHOW TIME ZONE").fetchone()
                lock_to = db.execute("SHOW lock_timeout").fetchone()
                stmt_to = db.execute("SHOW statement_timeout").fetchone()
                idle_to = db.execute("SHOW idle_in_transaction_session_timeout").fetchone()
                assert tz is not None and str(tz["TimeZone"]).upper() == "UTC"
                assert lock_to == {"lock_timeout": "5s"}
                assert stmt_to == {"statement_timeout": "1min"}
                assert idle_to == {"idle_in_transaction_session_timeout": "30s"}

            # Idempotent twice
            _apply_schema(database)
            _apply_schema(database)

            with database.connection() as db:
                for table, col in OWNED_SEQUENCE_COLUMNS:
                    row = db.execute(
                        "SELECT pg_get_serial_sequence(%s, %s) AS seq_name",
                        (table, col),
                    ).fetchone()
                    assert row is not None and row["seq_name"] is not None, (
                        f"Expected owned sequence for {table}.{col}"
                    )

                default_part = db.execute(
                    """SELECT c.relname
                       FROM pg_inherits i
                       JOIN pg_class c ON c.oid = i.inhrelid
                       JOIN pg_class p ON p.oid = i.inhparent
                       JOIN pg_namespace n ON n.oid = p.relnamespace
                       WHERE p.relname = 'run_events'
                         AND n.nspname = current_schema()
                         AND pg_get_expr(c.relpartbound, c.oid) = 'DEFAULT'"""
                ).fetchone()
                assert default_part is None
        finally:
            database.close()

    # Concurrent cold-start Store.initialize() across 4 separate connection pools
    with pg_harness.temporary_test_schema() as (_race_schema, race_dsn):

        def _cold_init(_idx: int) -> None:
            s = Store(Settings(database=race_dsn, password="test-password"))
            try:
                s.initialize()
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(_cold_init, range(4)))


def test_auto_create_dedicated_non_public_schema_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_DB", "postgresql:///agentos_test")
    monkeypatch.setenv("AGENTOS_DB_SCHEMA", "public")
    with pytest.raises(ValueError, match="public"):
        Settings.environment()

    base_url = pg_harness.test_database_url()
    auto_schema = f"test_auto_{os.urandom(6).hex()}"
    monkeypatch.setenv("AGENTOS_DB", base_url)
    monkeypatch.setenv("AGENTOS_DB_SCHEMA", auto_schema)
    monkeypatch.setenv("AGENTOS_PASSWORD", "test-secret")
    cfg = Settings.environment()
    assert cfg.schema == auto_schema
    assert extract_search_path_schemas(cfg.database) == [auto_schema]

    store = Store(cfg)
    try:
        # Schema does NOT exist yet in agentos_test; initialize() must create it automatically
        # and leave `public` completely untouched!
        store.initialize()
        with store.connection() as db:
            cur = db.execute("SELECT current_schema() AS s").fetchone()
            assert cur is not None and cur["s"] == auto_schema
            tables = {
                str(r["tablename"])
                for r in db.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                    (auto_schema,),
                )
            }
            assert {"workspaces", "users", "tasks", "runs", "checkpoints"}.issubset(tables)
    finally:
        store.close()
        with psycopg.connect(base_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE").format(
                    s=sql.Identifier(auto_schema)
                )
            )


def test_run_events_partition_routing_online_detach_and_historical_waiting_guard() -> None:
    now_ts = datetime(2026, 12, 15, 10, 0, tzinfo=UTC).timestamp()
    cur_y, cur_m = utc_month_for_timestamp(now_ts)
    p3_y, p3_m = shift_utc_month(cur_y, cur_m, -3)
    p2_y, p2_m = shift_utc_month(cur_y, cur_m, -2)
    p3_ts = utc_month_bounds(p3_y, p3_m)[0] + 3600.0
    p2_ts = utc_month_bounds(p2_y, p2_m)[0] + 3600.0
    p3_name = partition_name_for_month(p3_y, p3_m)
    p2_name = partition_name_for_month(p2_y, p2_m)

    with pg_harness.temporary_test_schema() as (_schema, dsn):
        database = Database(dsn, min_size=1, max_size=4)
        try:
            _apply_schema(database)
            database.ensure_run_events_partitions([p3_ts, p2_ts, now_ts])

            with database.connection(True) as db:
                db.execute("INSERT INTO workspaces (id) VALUES ('ws1')")
                db.execute(
                    "INSERT INTO users (id, ws, username, password) VALUES ('u1', 'ws1', 'owner', 'pw')"
                )
                db.execute("INSERT INTO routers (id, ws, owner) VALUES ('main', 'ws1', 'u1')")
                db.execute(
                    "INSERT INTO agents (id, ws, owner, display_name) VALUES ('general', 'ws1', 'u1', 'General')"
                )
                db.execute(
                    "INSERT INTO versions (agent, version, name, instructions, tools, model) "
                    "VALUES ('general', 1, 'General', 'Help.', '[]'::jsonb, 'glm')"
                )
                # Task C in PREV3: completed task that had a historical waiting run (PG-12)
                db.execute(
                    "INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created) "
                    "VALUES ('tc', 'th_c', 'main', 'ws1', 'u1', 'general', 1, 'glm', 'Done', 'completed', NULL, %s)",
                    (p3_ts,),
                )
                db.execute(
                    "INSERT INTO runs (id, task, ws, author, request_id, input, state) "
                    "VALUES ('rc_wait', 'tc', 'ws1', 'u1', 'req_cw', 'hi', 'waiting'), "
                    "       ('rc_done', 'tc', 'ws1', 'u1', 'req_cd', 'ans', 'completed')"
                )
                ensure_run_events_partitions_on_conn(
                    db, [p3_ts, p2_ts, now_ts], cache=database.provisioned_months
                )
                db.execute(
                    "INSERT INTO run_events (run, created, kind, data) VALUES (%s, %s, 'waiting', %s), (%s, %s, 'completed', %s)",
                    ("rc_wait", p3_ts, jsonb({"question_id": "q_old"}), "rc_done", p3_ts + 10, jsonb({})),
                )

                # Task W in PREV2: actively waiting task with unconsumed interrupt
                db.execute(
                    "INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created) "
                    "VALUES ('tw', 'th_w', 'main', 'ws1', 'u1', 'general', 1, 'glm', 'Wait', 'waiting', 'q_live', %s)",
                    (p2_ts,),
                )
                db.execute(
                    "INSERT INTO runs (id, task, ws, author, request_id, input, state) "
                    "VALUES ('rw_wait', 'tw', 'ws1', 'u1', 'req_ww', 'ask', 'waiting')"
                )
                msg_row = db.execute(
                    "INSERT INTO messages (task, run, role, text) VALUES ('tw', 'rw_wait', 'user', 'ask') RETURNING seq, created"
                ).fetchone()
                assert msg_row is not None and msg_row["created"] is not None
                db.execute(
                    "INSERT INTO thread_checkpoints (task, agent_id, checkpoint_ref, interrupt_id, input_seq, question_id) "
                    "VALUES ('tw', 'general', %s, 'intr_1', %s, 'q_live')",
                    (jsonb({"lease": "l1"}), msg_row["seq"]),
                )
                db.execute(
                    "INSERT INTO run_events (run, created, kind, data) VALUES ('rw_wait', %s, 'waiting', %s)",
                    (p2_ts, jsonb({"question_id": "q_live"})),
                )

            # Prune with 30-day retention: PREV3 detaches CONCURRENTLY despite historical waiting run, PREV2 skipped!
            pruned_first = database.prune_run_events_partitions(retention_days=30, now=now_ts)
            assert p3_name in pruned_first
            assert p2_name not in pruned_first

            # Once Task W finishes and clears interrupt_id, PREV2 detaches cleanly too!
            with database.connection(True) as db:
                db.execute("UPDATE tasks SET status = 'completed', question_id = NULL WHERE id = 'tw'")
                db.execute("UPDATE thread_checkpoints SET interrupt_id = NULL WHERE task = 'tw'")

            pruned_second = database.prune_run_events_partitions(retention_days=30, now=now_ts)
            assert p2_name in pruned_second
        finally:
            database.close()


def test_transient_sqlstate_retry_recovers_deadlock_and_serialization() -> None:
    calls = 0

    def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise psycopg.errors.DeadlockDetected("simulated 40P01")
        if calls == 2:
            raise psycopg.errors.SerializationFailure("simulated 40001")
        return "recovered"

    err_40p01 = psycopg.errors.DeadlockDetected("40P01")
    assert is_transient_db_error(err_40p01)
    assert run_with_db_retry(flaky, min_delay=0.001, max_delay=0.002) == "recovered"
    assert calls == 3


def test_schema_vs_seed_separation_two_session_skip_locked_and_late_tool_fencing(
    pg_dsn: str, demo_tools: None
) -> None:
    del demo_tools
    store = Store(Settings(pg_dsn, password="testing-secret"))
    # 1. initialize_schema() creates tables + checkpointer DDL with zero seed rows (Task 2.1, PG-01)
    store.initialize_schema()
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM workspaces").fetchone()["c"] == 0  # type: ignore[index]
        assert db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 0  # type: ignore[index]
        assert db.execute("SELECT to_regclass('checkpoints') AS t").fetchone()["t"] is not None  # type: ignore[index]

    # initialize() seeds workspace/owner/general v1 once and is idempotent
    store.initialize()
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 2. Two-session FOR UPDATE OF t, r SKIP LOCKED non-blocking claim (Task 2.1, PG-07)
    t1 = store.enqueue(owner, "Task one locked", "skip-1", agent="general")
    t2 = store.enqueue(owner, "Task two available", "skip-2", agent="general")
    with psycopg.connect(store.cfg.database) as lock_conn, lock_conn.transaction():
        lock_conn.execute("SELECT 1 FROM tasks WHERE id = %s FOR UPDATE", (t1["id"],))
        t0 = time.monotonic()
        claimed_second = store.claim()
        elapsed = time.monotonic() - t0
        assert elapsed < 1.0, "FOR UPDATE OF t, r SKIP LOCKED must never wait for lock_timeout"
        assert claimed_second is not None and claimed_second["task"] == t2["id"]
        store.finish(claimed_second, "completed", "Task two finished while one locked.")

    # Once session 1 releases the parent task row lock, Task 1 is immediately claimable
    claimed_first = store.claim()
    assert claimed_first is not None and claimed_first["task"] == t1["id"]

    # 3. Late-tool `superseded` receipt deduplication under expired-unreplaced AND replaced leases (PG-18)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (claimed_first["id"],))

    # (a) Expired on wall clock BEFORE any replacement claimer arrives:
    assert not store.tool_call(
        claimed_first, "weather", {"city": "LateExpired"}, {"temp": 1}, "completed", "mt-1", "cid-1"
    )
    # Duplicate callback with same (run, model_turn, call_id) is deduplicated:
    assert not store.tool_call(
        claimed_first, "weather", {"city": "LateExpired"}, {"temp": 1}, "completed", "mt-1", "cid-1"
    )

    # (b) Replacement claimer takes over the run; stale lease callback again blocked & deduplicated:
    reclaimed = store.claim()
    assert reclaimed is not None and reclaimed["id"] == claimed_first["id"]
    assert reclaimed["lease"] != claimed_first["lease"]
    assert not store.tool_call(
        claimed_first, "weather", {"city": "LateReplaced"}, {"temp": 2}, "completed", "mt-2", "cid-2"
    )
    assert not store.tool_call(
        claimed_first, "weather", {"city": "LateReplaced"}, {"temp": 2}, "completed", "mt-2", "cid-2"
    )
    # Valid active lease succeeds and is included in continuation history:
    assert store.tool_call(
        reclaimed, "weather", {"city": "Shanghai"}, {"temp": 22}, "completed", "mt-ok", "cid-ok"
    )
    store.finish(reclaimed, "completed", "Shanghai is 22C.")

    detail = store.thread(owner, t1["thread_id"])
    statuses = [(c["call_id"], c["status"]) for c in detail["calls"]]
    assert statuses == [
        ("cid-1", "superseded"),
        ("cid-2", "superseded"),
        ("cid-ok", "completed"),
    ]
    assert detail["usage"]["tool_calls"] == 3
    store.enqueue(owner, "Follow up", "skip-1-next", thread=t1["thread_id"])
    followup = store.claim()
    assert followup is not None
    hist_txt = json.dumps(followup["history"])
    assert "Shanghai" in hist_txt
    assert "LateExpired" not in hist_txt and "LateReplaced" not in hist_txt


def test_null_safe_cache_hit_pricing_and_cross_month_partition_pruned_durability(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch, demo_tools: None
) -> None:
    del demo_tools
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1. NULL-safe cache-hit pricing (PG-17): input=$2.00/1M, cached=$0.20/1M, output=$4.00/1M
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post(
            "/api/login", json={"username": "owner", "password": "testing-secret"}
        ).raise_for_status()
        conn = (
            api.post(
                "/api/model-connections",
                json={
                    "name": "Priced",
                    "base_url": "https://priced.example/v1",
                    "model": "priced-1",
                    "default": True,
                    "input_rate": 2.0,
                    "cached_rate": 0.2,
                    "output_rate": 4.0,
                },
            )
            .raise_for_status()
            .json()
        )
        assert conn["input_rate"] == 2.0 and conn["cached_rate"] == 0.2

    cases: list[tuple[str, int | None, float, int | None]] = [
        ("null-cache", None, 2.00, None),  # NULL cached_input MUST charge uncached $2.00, never $0.20!
        ("zero-cache", 0, 2.00, 0),
        ("partial-cache", 400_000, 1.28, 400_000),  # 600k * $2.0 + 400k * $0.2 = $1.28
        ("full-cache", 1_000_000, 0.20, 1_000_000),
    ]
    for slug, cached_tokens, expected_usd, expected_cached in cases:
        t = store.enqueue(owner, f"Price {slug}", f"req-{slug}", agent="general")
        r = store.claim()
        assert r is not None
        store.trace(r, "model_request", {"model": "priced-1", "stage": "agent"})
        store.model_call(r, f"mc-{slug}", "priced-1", 1_000_000, 0, cached_tokens)
        store.finish(r, "completed", "ok")
        u = store.thread(owner, t["thread_id"])["usage"]
        assert u["estimated_usd"] == pytest.approx(expected_usd), slug
        assert u["cached_input"] == expected_cached, slug
    # Workspace aggregate mixing NULL and non-NULL cached_input reports cache_partial = True!
    assert store.workspace_usage(owner).cache_partial is True

    # 2. Cross-month partition pruning preserves 2 requests / 1 receipt, failed-checkpoint Rerun, and attempts >= 3 (PG-03, PG-12, PG-16)
    now_ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC).timestamp()
    old_y, old_m = shift_utc_month(2026, 12, -4)
    old_ts = utc_month_bounds(old_y, old_m)[0] + 7200.0
    old_part = partition_name_for_month(old_y, old_m)
    store.db.ensure_run_events_partitions([old_ts])

    # (a) Completed task with 2 physical model requests and only 1 receipt
    t_meter = store.enqueue(owner, "Two requests one receipt", "m-2req", agent="general")
    r_meter = store.claim()
    assert r_meter is not None
    store.trace(r_meter, "model_request", {"model": "priced-1", "stage": "agent"})
    store.trace(r_meter, "model_request", {"model": "priced-1", "stage": "agent"})
    store.model_call(r_meter, "mc-once", "priced-1", 500, 50, 0)
    store.finish(r_meter, "completed", "Recovered on retry.")

    # (b) Failed task with durable failed_checkpoint_ref
    t_rerun = store.enqueue(owner, "Checkpoint rerun across prune", "m-rerun", agent="general")
    r_rerun = store.claim()
    assert r_rerun is not None
    expected_ckpt = {"lease": r_rerun["lease"], "checkpoint_id": "ckpt-survives-prune"}
    store.finish(
        r_rerun, "failed", "model_http_503", failed_checkpoint_ref=expected_ckpt
    )

    # (c) Failed task after 2 lease crashes; move all run_events for (a), (b), (c) into old_part and prune!
    t_att = store.enqueue(owner, "Attempts survive prune", "m-att", agent="general")
    r_att1 = store.claim()
    assert r_att1 is not None
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (r_att1["id"],))
    r_att2 = store.claim()
    assert r_att2 is not None and r_att2["attempts"] == 2
    # Temporarily mark completed so old_part is eligible for pruning, backdate events into old_part, prune, then test 3rd attempt!
    with store.connection(True) as db:
        for tid in (t_meter["id"], t_rerun["id"], t_att["id"]):
            rows = db.execute(
                """SELECT e.seq, e.run, e.kind, e.data
                   FROM run_events e JOIN runs r ON r.id = e.run
                   WHERE r.task = %s ORDER BY e.seq ASC""",
                (tid,),
            ).fetchall()
            db.execute(
                "DELETE FROM run_events WHERE run IN (SELECT id FROM runs WHERE task = %s)",
                (tid,),
            )
            # Restore requests_logged = TRUE (the DELETE trigger marks legacy delete unlogged, whereas DETACH/DROP does not)
            db.execute("UPDATE runs SET requests_logged = TRUE WHERE task = %s", (tid,))
            for idx, ev in enumerate(rows):
                db.execute(
                    "INSERT INTO run_events (seq, run, created, kind, data) VALUES (%s, %s, %s, %s, %s)",
                    (ev["seq"], ev["run"], old_ts + idx, ev["kind"], jsonb(ev["data"])),
                )
        db.execute("UPDATE runs SET state = 'failed', lease = NULL, lease_until = NULL WHERE id = %s", (r_att2["id"],))
        db.execute("UPDATE tasks SET status = 'failed' WHERE id = %s", (t_att["id"],))

    pruned = store.db.prune_run_events_partitions(retention_days=30, now=now_ts)
    assert old_part in pruned

    # Verify (a) 2 model requests / 1 receipt intact after partition drop!
    u_after = store.thread(owner, t_meter["thread_id"])["usage"]
    assert u_after["model_requests"] == 2
    assert u_after["model_calls"] == 1
    assert u_after["requests_complete"] is True
    assert u_after["partial"] is True

    # Verify (b) Rerun still resolves failed_checkpoint_ref after partition drop!
    store.rerun(owner, t_rerun["id"], "m-rerun-2")
    claimed_rerun = store.claim()
    assert claimed_rerun is not None
    assert claimed_rerun["rerun_from_checkpoint"] is True
    assert claimed_rerun["checkpoint_ref"] == expected_ckpt
    store.finish(claimed_rerun, "completed", "Reran cleanly.")

    # Verify (c) Reclaiming a 3-attempt expired run still fails with run_attempts_exhausted after partition drop!
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET state = 'running', attempts = 3, lease = 'expired-3', lease_until = 0 WHERE id = %s",
            (r_att2["id"],),
        )
        db.execute("UPDATE tasks SET status = 'running' WHERE id = %s", (t_att["id"],))
    assert store.claim() is None
    att_detail = store.thread(owner, t_att["thread_id"])
    assert att_detail["status"] == "failed"
    assert att_detail["messages"][-1]["text"] == "run_attempts_exhausted"


async def test_five_worker_concurrent_skip_locked_claims_and_channel_wall_clock_fencing(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    clock_file = tmp_path / "clock.txt"
    clock_file.write_text("1700000100.0", encoding="utf-8")
    monkeypatch.setenv("AGENTOS_CHANNEL_TEST_CLOCK_FILE", str(clock_file))

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1. Enqueue 25 tasks and claim concurrently across 5 independent Store pools / worker threads (PGM-02)
    for i in range(25):
        store.enqueue(owner, f"Concurrent job {i}", f"conc-{i}", agent="general")

    worker_stores = [Store(Settings(pg_dsn, password="testing-secret")) for _ in range(5)]

    def worker_drain(ws_inst: Store) -> list[tuple[str, str]]:
        claimed_pairs: list[tuple[str, str]] = []
        while True:
            job = ws_inst.claim()
            if job is None:
                break
            claimed_pairs.append((str(job["id"]), str(job["lease"])))
            ws_inst.finish(job, "completed", "ok")
        return claimed_pairs

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(worker_drain, worker_stores))

    all_claimed_runs = [run_id for batch in results for run_id, _ in batch]
    all_leases = [lease for batch in results for _, lease in batch]
    assert len(all_claimed_runs) == 25
    assert len(set(all_claimed_runs)) == 25
    assert len(set(all_leases)) == 25

    # 2. Register 2 due Channels (+ verify repo uniqueness serialization on workspaces FOR UPDATE)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post(
            "/api/login", json={"username": "owner", "password": "testing-secret"}
        ).raise_for_status()
        ch1 = (
            api.post(
                "/api/channels",
                json={
                    "name": "Channel One",
                    "agent_id": "general",
                    "trigger_handle": "@agent",
                    "repositories": ["demo/repo-one"],
                    "token": "ghp_validtoken1",
                    "interval_seconds": 30,
                },
            )
            .raise_for_status()
            .json()
        )
        ch2 = (
            api.post(
                "/api/channels",
                json={
                    "name": "Channel Two",
                    "agent_id": "general",
                    "trigger_handle": "@agent",
                    "repositories": ["demo/repo-two"],
                    "token": "ghp_validtoken2",
                    "interval_seconds": 30,
                },
            )
            .raise_for_status()
            .json()
        )
        dup_repo = api.post(
            "/api/channels",
            json={
                "name": "Duplicate Repo",
                "agent_id": "general",
                "trigger_handle": "@agent",
                "repositories": ["demo/repo-one"],
                "token": "ghp_validtoken3",
                "interval_seconds": 30,
            },
        )
        assert dup_repo.status_code == 409

    with store.connection(True) as db:
        db.execute("UPDATE event_channels SET next_due = 0")

    async with httpx.AsyncClient() as dummy_http:
        pollers = [ChannelPoller(ws_inst, dummy_http) for ws_inst in worker_stores]
        with ThreadPoolExecutor(max_workers=5) as pool:
            ch_claims = [c for c in pool.map(lambda p: p._claim_channel(), pollers) if c is not None]
        assert len(ch_claims) == 2
        assert {c["id"] for c in ch_claims} == {ch1["id"], ch2["id"]}

        # 3. Verify all 4 ChannelPoller wall-clock lease-expiry fencing cases (PG-05):
        #    (a) wall-clock expired WITHOUT a replacement claimer (`lease_until = 0`, same `lease`!)
        #    (b) reclaimed by another Worker (`lease = 'other'`)
        #    (c) disabled (`enabled = FALSE`)
        #    (d) `secret_revision` rotated!
        poller = ChannelPoller(store, dummy_http)
        for mode in ("expired_unreplaced", "reclaimed", "disabled", "secret_rotated"):
            with store.connection(True) as db:
                db.execute(
                    """UPDATE event_channels
                       SET enabled = TRUE, error = NULL, next_due = 0, lease = NULL, lease_until = NULL
                       WHERE id = %s""",
                    (ch1["id"],),
                )
                db.execute(
                    "UPDATE channel_cursors SET cursor_ts = 100.0 WHERE channel = %s",
                    (ch1["id"],),
                )
            claimed_ch = poller._claim_channel()
            assert claimed_ch is not None and claimed_ch["id"] == ch1["id"]

            if mode == "secret_rotated":
                with store.connection(True) as db:
                    db.execute(
                        "UPDATE event_channels SET secret_revision = 'rotated-rev' WHERE id = %s",
                        (ch1["id"],),
                    )
                # _record_error fences on secret_revision even while lease is still active!
                poller._record_error(claimed_ch, "channel_auth_failed")
                with store.connection(True) as db:
                    db.execute(
                        "UPDATE event_channels SET lease = NULL, lease_until = NULL WHERE id = %s",
                        (ch1["id"],),
                    )
            else:
                with store.connection(True) as db:
                    if mode == "expired_unreplaced":
                        db.execute(
                            "UPDATE event_channels SET lease_until = 0 WHERE id = %s",
                            (ch1["id"],),
                        )
                    elif mode == "reclaimed":
                        db.execute(
                            "UPDATE event_channels SET lease = 'other-worker', lease_until = %s WHERE id = %s",
                            (time.time() + 120.0, ch1["id"]),
                        )
                    elif mode == "disabled":
                        db.execute(
                            "UPDATE event_channels SET enabled = FALSE WHERE id = %s",
                            (ch1["id"],),
                        )

            poller._backoff(claimed_ch, 999.0)
            poller._record_error(claimed_ch, "channel_auth_failed")
            poller._commit_poll(
                claimed_ch,
                [],
                {},
                [],
                {("demo/repo-one", "items"): 999999.0},
                [],
            )

            with store.connection() as db:
                after_ch = db.execute(
                    "SELECT error, next_due FROM event_channels WHERE id = %s",
                    (ch1["id"],),
                ).fetchone()
                cur_rows = db.execute(
                    "SELECT cursor_ts FROM channel_cursors WHERE channel = %s",
                    (ch1["id"],),
                ).fetchall()
                assert after_ch is not None
                assert after_ch["error"] is None, mode
                assert float(after_ch["next_due"]) == 0.0, mode
                assert all(float(r["cursor_ts"]) == 100.0 for r in cur_rows), mode


async def test_out_of_order_parallel_questions_reclaim_and_stateless_cross_dir_worker(
    pg_dsn: str, tmp_path: Path, demo_tools: None
) -> None:
    del demo_tools
    dir_a = tmp_path / "worker_dir_a"
    dir_b = tmp_path / "worker_dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    orig_cwd = Path.cwd()

    store_a = Store(Settings(pg_dsn, password="testing-secret"))
    store_a.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1. Stateless cross-directory out-of-order parallel questions + crash/reclaim mid-resume (PG-03, PGM-04)
    task = store_a.enqueue(owner, "Plan trip", "stateless-q", agent="general")
    thread = task["thread_id"]
    weather_calls: list[str] = []

    async def weather_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        weather_calls.append(args["city"])
        return {"city": args["city"], "temp_c": 20}

    turn1_done = False

    def transport_a(req: httpx.Request) -> httpx.Response:
        nonlocal turn1_done
        turn1_done = True
        return reply(
            {
                "tool_calls": [
                    *instruction("ask_user", {"text": "First city?"}, "ask-q1")["tool_calls"],
                    *instruction("ask_user", {"text": "Travel date?"}, "ask-q2")["tool_calls"],
                ]
            }
        )

    try:
        os.chdir(dir_a)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport_a)) as http_a:
            assert await Worker(store_a, ChatModel(http_a), weather_tool).once()
    finally:
        os.chdir(orig_cwd)
    assert turn1_done
    store_a.close()
    # Completely remove Worker A's working directory to prove zero local checkpoint files exist!
    shutil.rmtree(dir_a)
    assert not dir_a.exists()

    store_b = Store(Settings(pg_dsn, password="testing-secret"))
    waiting_1 = store_b.thread(owner, thread)
    assert waiting_1["status"] == "waiting"
    pending_qs = waiting_1["pending_questions"]
    assert len(pending_qs) == 2
    q1_id = next(q["question_id"] for q in pending_qs if q["text"] == "First city?")
    q2_id = next(q["question_id"] for q in pending_qs if q["text"] == "Travel date?")

    # Answer Q2 FIRST (out-of-order!), then simulate Worker crash after claim before finish!
    store_b.enqueue(owner, "Friday", "ans-q2", thread=thread, question=q2_id)
    crashed_claim = store_b.claim()
    assert crashed_claim is not None
    with store_b.connection(True) as db:
        # thread_checkpoints.pending_questions MUST still retain both questions until Store.finish commits!
        cp_row = db.execute(
            "SELECT pending_questions FROM thread_checkpoints WHERE task = %s",
            (task["id"],),
        ).fetchone()
        assert cp_row is not None and len(cp_row["pending_questions"]) == 2
        db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (crashed_claim["id"],))

    b_turns = iter(
        [
            instruction("weather", {"city": "Shanghai"}, "wx-1"),
            {"content": "Shanghai on Friday: 20C."},
        ]
    )

    try:
        os.chdir(dir_b)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: reply(next(b_turns)))
        ) as http_b:
            # Reclaims the crashed Q2 answer run and transitions to waiting on remaining Q1!
            assert await Worker(store_b, ChatModel(http_b), weather_tool).once()
            waiting_2 = store_b.thread(owner, thread)
            assert waiting_2["status"] == "waiting"
            assert waiting_2["question_id"] == q1_id
            store_b.enqueue(owner, "Shanghai", "ans-q1", thread=thread, question=q1_id)
            assert await Worker(store_b, ChatModel(http_b), weather_tool).once()
    finally:
        os.chdir(orig_cwd)

    done_detail = store_b.thread(owner, thread)
    assert done_detail["status"] == "completed"
    assert done_detail["messages"][-1]["text"] == "Shanghai on Friday: 20C."
    assert weather_calls == ["Shanghai"]

    # 2. Stateless cross-directory failed-node `/verify` Rerun without re-running completed tool!
    dir_c = tmp_path / "worker_dir_c"
    dir_d = tmp_path / "worker_dir_d"
    dir_c.mkdir()
    dir_d.mkdir()
    reviewer = store_b.save_agent(
        owner,
        {
            "name": "CrossDirReviewer",
            "instructions": "Check weather.",
            "model": "",
            "tools": ["weather"],
            "harness_limits": {"max_model_calls": 2},
        },
    )
    v_task = store_b.enqueue(
        owner,
        "Verify Singapore weather.\n/verify Confirm 20C.",
        "xdir-verify",
        agent=reviewer["id"],
    )
    weather_calls.clear()
    agent_step = 0

    def verify_transport(req: httpx.Request) -> httpx.Response:
        nonlocal agent_step
        payload = json.loads(req.content)
        if str(payload["messages"][0]["content"]).startswith("You are a grader."):
            return reply(
                instruction(
                    "GraderResponse",
                    {
                        "result": "satisfied",
                        "explanation": "20C confirmed.",
                        "criteria": [{"name": "20C", "passed": True}],
                    },
                    "gr-xdir",
                )
            )
        agent_step += 1
        if agent_step == 1:
            return reply(instruction("weather", {"city": "Singapore"}, "wx-sg"))
        return reply({"content": "Singapore is 20C."})

    try:
        os.chdir(dir_c)
        async with httpx.AsyncClient(transport=httpx.MockTransport(verify_transport)) as http_c:
            assert await Worker(store_b, ChatModel(http_c), weather_tool).once()
    finally:
        os.chdir(orig_cwd)

    shutil.rmtree(dir_c)
    assert not dir_c.exists()
    failed_v = store_b.thread(owner, v_task["thread_id"])
    assert failed_v["status"] == "failed" and failed_v["can_rerun"] is True
    assert weather_calls == ["Singapore"]

    store_b.rerun(owner, v_task["id"], "xdir-verify-rerun")
    store_d = Store(Settings(pg_dsn, password="testing-secret"))
    try:
        os.chdir(dir_d)
        async with httpx.AsyncClient(transport=httpx.MockTransport(verify_transport)) as http_d:
            assert await Worker(store_d, ChatModel(http_d), weather_tool).once()
    finally:
        os.chdir(orig_cwd)

    recovered_v = store_d.thread(owner, v_task["thread_id"])
    assert recovered_v["status"] == "completed"
    assert recovered_v["messages"][-1]["text"] == "Singapore is 20C."
    assert weather_calls == ["Singapore"]  # Tool ran ONCE across directory deletion & Rerun!


def _export_pg_store_to_legacy_sqlite(pg_store: Store, sqlite_path: Path) -> None:
    """Snapshot a PostgreSQL Store + PostgresSaver branches into a real SQLite + .checkpoints layout."""
    ckpt_root = sqlite_path.parent / f"{sqlite_path.name}.checkpoints"
    ckpt_root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(sqlite_path)) as sq, sq, pg_store.connection() as pg:
        sq.executescript(
            """
            PRAGMA user_version=4;
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE sessions(token TEXT PRIMARY KEY, user TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT NOT NULL);
            CREATE TABLE agent_catalog_revisions(ws TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE versions(agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent, version));
            CREATE TABLE version_delegates(agent TEXT NOT NULL, version INTEGER NOT NULL, delegate TEXT NOT NULL, PRIMARY KEY(agent, version, delegate));
            CREATE TABLE tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL, ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL, rubric TEXT);
            CREATE TABLE task_members(member TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY(member, task));
            CREATE TABLE runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL, reasoning_effort TEXT, mode TEXT NOT NULL DEFAULT 'normal');
            CREATE TABLE messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL, run TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
            CREATE TABLE thread_checkpoints(task TEXT PRIMARY KEY, checkpoint_ref TEXT NOT NULL, interrupt_id TEXT, input_seq INTEGER NOT NULL);
            CREATE TABLE model_connections(id TEXT PRIMARY KEY, ws TEXT NOT NULL, current_revision INTEGER NOT NULL);
            CREATE TABLE model_connection_revisions(revision INTEGER PRIMARY KEY, connection TEXT NOT NULL, name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL, secret BLOB, context_window INTEGER NOT NULL DEFAULT 128000);
            CREATE TABLE workspace_model_defaults(ws TEXT PRIMARY KEY, connection TEXT NOT NULL);
            CREATE TABLE version_model_connections(agent TEXT NOT NULL, version INTEGER NOT NULL, connection TEXT NOT NULL, PRIMARY KEY(agent, version));
            CREATE TABLE run_model_bindings(run TEXT NOT NULL, stage TEXT NOT NULL, revision INTEGER, model TEXT NOT NULL, PRIMARY KEY(run, stage));
            CREATE TABLE model_revision_prices(revision INTEGER PRIMARY KEY, input_rate REAL, cached_rate REAL, output_rate REAL);
            CREATE TABLE version_reasoning_policy(agent TEXT NOT NULL, version INTEGER NOT NULL, api_compatibility TEXT NOT NULL DEFAULT 'openai', reasoning_enabled INTEGER NOT NULL DEFAULT 0, reasoning_effort TEXT NOT NULL DEFAULT 'medium', fallback_connection TEXT, max_input_tokens INTEGER NOT NULL DEFAULT 2000000, max_model_calls INTEGER NOT NULL DEFAULT 80, max_run_seconds INTEGER NOT NULL DEFAULT 1800, PRIMARY KEY(agent, version));
            CREATE TABLE tool_calls(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, name TEXT NOT NULL, args TEXT NOT NULL, result TEXT NOT NULL, status TEXT NOT NULL, model_turn TEXT, call_id TEXT, framework INTEGER NOT NULL DEFAULT 0, server_name TEXT, remote_name TEXT);
            CREATE TABLE model_calls(id TEXT NOT NULL, run TEXT NOT NULL, model TEXT NOT NULL, input INTEGER, output INTEGER, cached_input INTEGER, price_revision INTEGER, PRIMARY KEY(run, id));
            CREATE TABLE pending_routes(run TEXT PRIMARY KEY, task TEXT UNIQUE NOT NULL, candidates TEXT NOT NULL);
            CREATE TABLE run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE event_channels(id TEXT PRIMARY KEY, ws TEXT NOT NULL, provider TEXT NOT NULL, name TEXT NOT NULL, agent_id TEXT NOT NULL, trigger_handle TEXT NOT NULL, events TEXT NOT NULL, repositories TEXT NOT NULL, secret BLOB NOT NULL, secret_revision TEXT NOT NULL, interval_seconds INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, error TEXT, next_due REAL NOT NULL, last_sync REAL, lease TEXT, lease_until REAL, created REAL NOT NULL);
            CREATE TABLE mcp_servers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL DEFAULT 0, client_id TEXT, client_secret BLOB, callback TEXT, shared_secret BLOB, shared_revision TEXT, deleted INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE mcp_tools(id TEXT PRIMARY KEY, server TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, schema TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, read_only INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE mcp_credentials(server TEXT NOT NULL, member TEXT NOT NULL, secret BLOB NOT NULL, revision TEXT NOT NULL, PRIMARY KEY(server, member));
            CREATE TABLE mcp_consents(state TEXT PRIMARY KEY, server TEXT NOT NULL, member TEXT NOT NULL, verifier BLOB NOT NULL, token_url TEXT NOT NULL, resource TEXT NOT NULL, thread TEXT NOT NULL, question TEXT, expires REAL NOT NULL);
            CREATE TABLE mcp_waits(question TEXT PRIMARY KEY, task TEXT NOT NULL, server TEXT NOT NULL, member TEXT NOT NULL, invalidated INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE task_delegate_versions(task TEXT NOT NULL, delegate TEXT NOT NULL, version INTEGER NOT NULL, subagent_name TEXT, PRIMARY KEY(task, delegate));
            """
        )

        def copy_rows(
            pg_query: str,
            sq_insert: str,
            transform: Any,
        ) -> None:
            for r in pg.execute(pg_query).fetchall():
                sq.execute(sq_insert, transform(r))

        copy_rows("SELECT id FROM workspaces", "INSERT INTO workspaces VALUES (?)", lambda r: (r["id"],))
        copy_rows(
            "SELECT id, ws, username, password, locale FROM users ORDER BY seq",
            "INSERT INTO users VALUES (?,?,?,?,?)",
            lambda r: (r["id"], r["ws"], r["username"], r["password"], r["locale"]),
        )
        copy_rows(
            "SELECT id, ws, owner FROM routers",
            "INSERT INTO routers VALUES (?,?,?)",
            lambda r: (r["id"], r["ws"], r["owner"]),
        )
        copy_rows(
            "SELECT id, ws, owner, display_name FROM agents ORDER BY seq",
            "INSERT INTO agents VALUES (?,?,?,?)",
            lambda r: (r["id"], r["ws"], r["owner"], r["display_name"]),
        )
        copy_rows(
            "SELECT ws, revision FROM agent_catalog_revisions",
            "INSERT INTO agent_catalog_revisions VALUES (?,?)",
            lambda r: (r["ws"], r["revision"]),
        )
        copy_rows(
            "SELECT agent, version, name, instructions, tools, model FROM versions ORDER BY agent, version",
            "INSERT INTO versions VALUES (?,?,?,?,?,?)",
            lambda r: (r["agent"], r["version"], r["name"], r["instructions"], json.dumps(r["tools"]), r["model"]),
        )
        copy_rows(
            "SELECT agent, version, delegate FROM version_delegates",
            "INSERT INTO version_delegates VALUES (?,?,?)",
            lambda r: (r["agent"], r["version"], r["delegate"]),
        )
        copy_rows(
            "SELECT id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created, rubric FROM tasks",
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            lambda r: (
                r["id"], r["thread_id"], r["router_id"], r["ws"], r["owner"],
                r["agent_id"], r["version"], r["model"], r["title"], r["status"],
                r["question_id"], r["created"], r["rubric"],
            ),
        )
        copy_rows(
            "SELECT member, task FROM task_members",
            "INSERT INTO task_members VALUES (?,?)",
            lambda r: (r["member"], r["task"]),
        )
        copy_rows(
            "SELECT seq, id, task, ws, author, request_id, input, state, lease, lease_until, reasoning_effort, mode FROM runs ORDER BY seq",
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            lambda r: (
                r["seq"], r["id"], r["task"], r["ws"], r["author"], r["request_id"],
                r["input"], r["state"], r["lease"], r["lease_until"], r["reasoning_effort"], r["mode"],
            ),
        )
        copy_rows(
            "SELECT seq, task, run, role, text, created, time_source FROM messages ORDER BY seq",
            "INSERT INTO messages VALUES (?,?,?,?,?,?,?)",
            lambda r: (r["seq"], r["task"], r["run"], r["role"], r["text"], r["created"], r["time_source"]),
        )
        copy_rows(
            "SELECT task, checkpoint_ref, interrupt_id, input_seq FROM thread_checkpoints",
            "INSERT INTO thread_checkpoints VALUES (?,?,?,?)",
            lambda r: (r["task"], json.dumps(r["checkpoint_ref"]), r["interrupt_id"], r["input_seq"]),
        )
        copy_rows(
            "SELECT id, ws, current_revision FROM model_connections",
            "INSERT INTO model_connections VALUES (?,?,?)",
            lambda r: (r["id"], r["ws"], r["current_revision"]),
        )
        copy_rows(
            "SELECT revision, connection, name, base_url, model, secret, context_window FROM model_connection_revisions ORDER BY revision",
            "INSERT INTO model_connection_revisions VALUES (?,?,?,?,?,?,?)",
            lambda r: (
                r["revision"], r["connection"], r["name"], r["base_url"], r["model"],
                bytes(r["secret"]) if r["secret"] is not None else None, r["context_window"],
            ),
        )
        copy_rows(
            "SELECT ws, connection FROM workspace_model_defaults",
            "INSERT INTO workspace_model_defaults VALUES (?,?)",
            lambda r: (r["ws"], r["connection"]),
        )
        copy_rows(
            "SELECT agent, version, connection FROM version_model_connections",
            "INSERT INTO version_model_connections VALUES (?,?,?)",
            lambda r: (r["agent"], r["version"], r["connection"]),
        )
        copy_rows(
            "SELECT run, stage, revision, model FROM run_model_bindings",
            "INSERT INTO run_model_bindings VALUES (?,?,?,?)",
            lambda r: (r["run"], r["stage"], r["revision"], r["model"]),
        )
        copy_rows(
            "SELECT agent, version, api_compatibility, reasoning_enabled, reasoning_effort, fallback_connection, max_input_tokens, max_model_calls, max_run_seconds FROM version_reasoning_policy",
            "INSERT INTO version_reasoning_policy VALUES (?,?,?,?,?,?,?,?,?)",
            lambda r: (
                r["agent"], r["version"], r["api_compatibility"], int(bool(r["reasoning_enabled"])),
                r["reasoning_effort"], r["fallback_connection"], r["max_input_tokens"],
                r["max_model_calls"], r["max_run_seconds"],
            ),
        )
        copy_rows(
            "SELECT seq, run, name, args, result, status, model_turn, call_id, framework, server_name, remote_name FROM tool_calls ORDER BY seq",
            "INSERT INTO tool_calls VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            lambda r: (
                r["seq"], r["run"], r["name"], json.dumps(r["args"]), json.dumps(r["result"]),
                r["status"], r["model_turn"], r["call_id"], int(bool(r["framework"])),
                r["server_name"], r["remote_name"],
            ),
        )
        copy_rows(
            "SELECT id, run, model, input, output, cached_input, price_revision FROM model_calls ORDER BY seq",
            "INSERT INTO model_calls VALUES (?,?,?,?,?,?,?)",
            lambda r: (r["id"], r["run"], r["model"], r["input"], r["output"], r["cached_input"], r["price_revision"]),
        )
        copy_rows(
            "SELECT run, task, candidates FROM pending_routes",
            "INSERT INTO pending_routes VALUES (?,?,?)",
            lambda r: (r["run"], r["task"], json.dumps(r["candidates"])),
        )
        copy_rows(
            "SELECT seq, run, created, kind, data FROM run_events ORDER BY seq",
            "INSERT INTO run_events VALUES (?,?,?,?,?)",
            lambda r: (r["seq"], r["run"], r["created"], r["kind"], json.dumps(r["data"])),
        )
        copy_rows(
            "SELECT task, delegate, version, subagent_name FROM task_delegate_versions",
            "INSERT INTO task_delegate_versions VALUES (?,?,?,?)",
            lambda r: (r["task"], r["delegate"], r["version"], r["subagent_name"]),
        )

    # Export every PostgresSaver branch `<thread_id>:<lease>` into `.checkpoints/<thread_id>/<lease>.sqlite3`
    with pg_store.db.autocommit_connection() as pg_auto:
        saver = PostgresSaver(pg_auto)
        branch_rows = pg_auto.execute("SELECT DISTINCT thread_id FROM checkpoints").fetchall()
        for br in branch_rows:
            full_tid = str(br["thread_id"])
            if ":" not in full_tid:
                continue
            th_id, lease = full_tid.split(":", 1)
            ns_rows = pg_auto.execute(
                "SELECT DISTINCT checkpoint_ns FROM checkpoints WHERE thread_id = %s",
                (full_tid,),
            ).fetchall()
            t_dir = ckpt_root / th_id
            t_dir.mkdir(parents=True, exist_ok=True)
            ck_file = t_dir / f"{lease}.sqlite3"
            with closing(sqlite3.connect(ck_file)) as ck_sq, ck_sq:
                ck_sq.executescript(
                    """
                    CREATE TABLE checkpoints(
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL DEFAULT '',
                        checkpoint_id TEXT NOT NULL,
                        parent_checkpoint_id TEXT,
                        type TEXT,
                        checkpoint BLOB,
                        metadata BLOB,
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                    );
                    CREATE TABLE writes(
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL DEFAULT '',
                        checkpoint_id TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        idx INTEGER NOT NULL,
                        channel TEXT NOT NULL,
                        type TEXT,
                        value BLOB,
                        task_path TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                    );
                    """
                )
                for nsr in ns_rows:
                    ns = str(nsr["checkpoint_ns"])
                    for tup in saver.list(
                        {"configurable": {"thread_id": full_tid, "checkpoint_ns": ns}}
                    ):
                        cp_type, cp_bytes = saver.serde.dumps_typed(tup.checkpoint)
                        meta_bytes = json.dumps(dict(tup.metadata)).encode("utf-8")
                        parent_cid = (
                            tup.parent_config["configurable"]["checkpoint_id"]
                            if tup.parent_config
                            else None
                        )
                        ck_sq.execute(
                            "INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?)",
                            (
                                th_id,
                                ns,
                                tup.checkpoint["id"],
                                parent_cid,
                                cp_type,
                                cp_bytes,
                                meta_bytes,
                            ),
                        )
                for wr in pg_auto.execute(
                    """SELECT checkpoint_ns, checkpoint_id, task_id, idx, channel, type, blob, task_path
                       FROM checkpoint_writes WHERE thread_id = %s""",
                    (full_tid,),
                ).fetchall():
                    ck_sq.execute(
                        "INSERT INTO writes VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            th_id,
                            wr["checkpoint_ns"],
                            wr["checkpoint_id"],
                            wr["task_id"],
                            wr["idx"],
                            wr["channel"],
                            wr["type"],
                            bytes(wr["blob"]),
                            wr["task_path"],
                        ),
                    )


def test_sqlite_import_preflight_secrets_conflicts_active_leases_and_sequence_rollback(
    tmp_path: Path, pg_dsn_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_good = Fernet.generate_key()
    key_wrong = Fernet.generate_key()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key_good.decode())

    src_pg = Store(
        Settings(
            pg_dsn_factory(),
            username="custom_owner",
            password="custom-password-123",
            default_model="custom-default",
        )
    )
    src_pg.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    # Customize `owner` locale and `general` v1 instructions (PG-01)!
    src_pg.locale(owner, "zh-CN")
    with src_pg.connection(True) as db:
        db.execute(
            "UPDATE versions SET instructions = 'Custom general v1 prompt' WHERE agent = 'general' AND version = 1"
        )
        db.execute("INSERT INTO model_connections (id, ws, current_revision) VALUES ('mc1', 'workspace', 7)")
        db.execute(
            """INSERT INTO model_connection_revisions (revision, connection, name, base_url, model, secret, context_window)
               VALUES (7, 'mc1', 'Primary', 'https://p.example/v1', 'glm-5.4', %s, 128000)""",
            (cipher().encrypt(b"super-secret-api-key"),),
        )

    snap_dir = tmp_path / "snap1"
    snap_dir.mkdir()
    sq_file = snap_dir / "workspace.sqlite3"
    _export_pg_store_to_legacy_sqlite(src_pg, sq_file)

    # Populate all 6 BYTEA secret columns + an empty X'' invalidated consent verifier (PG-13)
    secret_marker = "TOP_SECRET_PAT_DO_NOT_LEAK_9911"
    enc_good = Fernet(key_good).encrypt(secret_marker.encode())
    with closing(sqlite3.connect(sq_file)) as sq, sq:
        sq.execute(
            """INSERT INTO event_channels VALUES (
                   'ch1','workspace','github','GH','general','@agent','["pr_mention"]','["demo/r"]',
                   ?,'rev1',60,1,NULL,0,NULL,NULL,NULL,1700000000.0
               )""",
            (enc_good,),
        )
        sq.execute(
            """INSERT INTO mcp_servers VALUES (
                   'srv1','workspace','MCP1','https://m.example/mcp','oauth',1,'cid',?,'http://localhost/cb',?,'srev',0
               )""",
            (enc_good, enc_good),
        )
        sq.execute(
            "INSERT INTO mcp_credentials VALUES ('srv1','owner',?,'crev')",
            (enc_good,),
        )
        # Active encrypted PKCE verifier AND invalidated empty X'' verifier!
        sq.execute(
            "INSERT INTO mcp_consents VALUES ('st-live','srv1','owner',?,'https://t','https://r','th1',NULL,9999999999.0)",
            (enc_good,),
        )
        sq.execute(
            "INSERT INTO mcp_consents VALUES ('st-inv','srv1','owner',X'','','','th1',NULL,0.0)"
        )

    # 1. Mixed-key / wrong-key ciphertext across any of the 6 secret columns is rejected WITHOUT leaking secrets (PG-13)
    target_bad_key = Store(Settings(pg_dsn_factory(), password="other"))
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key_wrong.decode())
    with pytest.raises(ImportPreFlightError) as key_err:
        import_sqlite_workspace(target_bad_key, sq_file)
    err_msg = str(key_err.value)
    assert "credential_key_mismatch" in err_msg
    assert "table=" in err_msg and "pk=" in err_msg and "column=" in err_msg
    assert secret_marker not in err_msg
    assert key_good.decode() not in err_msg and key_wrong.decode() not in err_msg
    with target_bad_key.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM workspaces").fetchone()["c"] == 0  # type: ignore[index]

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key_good.decode())

    # 2. Active Channel lease or running Run lease rejected pre-flight with zero writes
    active_sq = tmp_path / "active_lease.sqlite3"
    shutil.copy2(sq_file, active_sq)
    with closing(sqlite3.connect(active_sq)) as sq, sq:
        sq.execute("UPDATE event_channels SET lease = 'live-lease', lease_until = 9999999999.0")
    target_active = Store(Settings(pg_dsn_factory(), password="other"))
    with pytest.raises(ImportPreFlightError, match="event_channels hold active leases"):
        import_sqlite_workspace(target_active, active_sq)

    # 3. Conflict rollback against pre-seeded `agentos init` target (`Store.initialize()` ran before import, PG-01)
    pre_seeded_dsn = pg_dsn_factory()
    pre_seeded = Store(Settings(pre_seeded_dsn, username="default_admin", password="default-password"))
    pre_seeded.initialize()
    with pytest.raises(ImportConflictError):
        import_sqlite_workspace(pre_seeded, sq_file)
    # Pre-seeded target remains untouched (rolled back cleanly)
    _, still_default = pre_seeded.login("default_admin", "default-password", None)
    assert still_default["locale"] == "en"

    # 4. Mid-sequence-sync injected failure rolls back BOTH rows AND sequence watermarks atomically (PG-14)!
    rollback_dsn = pg_dsn_factory()
    rollback_store = Store(Settings(rollback_dsn, password="other"))

    def fail_on_last_sequence(tbl: str, col: str) -> None:
        if (tbl, col) == ("mcp_waits", "seq"):
            raise RuntimeError("injected mid-sequence failure")

    with pytest.raises(RuntimeError, match="injected mid-sequence failure"):
        import_sqlite_workspace(
            rollback_store, sq_file, _after_sequence_hook=fail_on_last_sequence
        )
    with rollback_store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM workspaces").fetchone()["c"] == 0  # type: ignore[index]
        assert db.execute("SELECT COUNT(*) AS c FROM model_connection_revisions").fetchone()["c"] == 0  # type: ignore[index]
        # Verify transactional ALTER SEQUENCE RESTART rolled back model_connection_revisions.revision to 1 (NOT 8)!
        rev_next = db.execute(
            "SELECT nextval(pg_get_serial_sequence('model_connection_revisions', 'revision')) AS nv"
        ).fetchone()
        assert rev_next is not None and int(rev_next["nv"]) == 1

    # 5. Clean import into empty target preserves customized `owner` & `general` v1, advances sequence watermarks, and is CLI-idempotent (PG-01, PG-04, PG-09)!
    clean_dsn = pg_dsn_factory()
    clean_store = Store(Settings(clean_dsn, password="other"))
    summary1 = import_sqlite_workspace(clean_store, sq_file)
    assert summary1["verified_secrets"] == 6  # 5 encrypted + 1 model_connection_revision; X'' skipped!
    assert summary1["sequence_next_values"]["model_connection_revisions.revision"] == 8

    # Customized owner login + locale + customized general v1 survived intact!
    _, imported_owner = clean_store.login("custom_owner", "custom-password-123", None)
    assert imported_owner["locale"] == "zh-CN"
    (gen_agent,) = clean_store.agents(owner)
    assert gen_agent["instructions"] == "Custom general v1 prompt"

    # Re-running `agentos import-sqlite <path>` via CLI main() is idempotent and inserts 0 duplicates
    monkeypatch.setenv("AGENTOS_DB", clean_dsn)
    monkeypatch.setattr(sys, "argv", ["agentos", "import-sqlite", str(sq_file)])
    cli_main()

    # Post-import model connection edit via API increments revision cleanly to 8 without PK collision (PG-09)!
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "custom_owner")
    with TestClient(create_app(clean_store), headers={"X-Workspace-Request": "1"}) as api:
        api.post(
            "/api/login",
            json={"username": "custom_owner", "password": "custom-password-123"},
        ).raise_for_status()
        api.put(
            "/api/model-connections/mc1",
            json={
                "name": "Primary Edited",
                "base_url": "https://p.example/v1",
                "model": "glm-5.4-new",
                "default": True,
            },
        ).raise_for_status()
    with clean_store.connection() as db:
        mc_row = db.execute(
            "SELECT current_revision FROM model_connections WHERE id = 'mc1'"
        ).fetchone()
        assert mc_row is not None and int(mc_row["current_revision"]) == 8


@pytest.mark.parametrize(
    "mutation",
    [
        pytest.param("UPDATE checkpoints SET checkpoint_ns='child:1'", id="subgraph-only"),
        pytest.param("UPDATE checkpoints SET thread_id='other'", id="wrong-thread"),
        pytest.param(
            """UPDATE checkpoints SET checkpoint=(
                   SELECT checkpoint FROM checkpoints WHERE checkpoint_ns=''
                   ORDER BY checkpoint_id LIMIT 1
               )""",
            id="wrong-payload-id",
        ),
    ],
)
async def test_import_rejects_mismatched_wait_checkpoint(
    tmp_path: Path, pg_dsn_factory: Any, mutation: str
) -> None:
    source = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    source.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = source.enqueue(owner, "Ask before lookup", "wait", agent="general")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: reply(instruction("ask_user", {"text": "Which city?"}, "ask"))
        )
    ) as http:
        assert await Worker(source, ChatModel(http), None).once()
    snapshot = tmp_path / "workspace.sqlite3"
    _export_pg_store_to_legacy_sqlite(source, snapshot)
    source.close()
    with closing(sqlite3.connect(snapshot)) as db:
        ref = json.loads(db.execute("SELECT checkpoint_ref FROM thread_checkpoints").fetchone()[0])
    branch = tmp_path / "workspace.sqlite3.checkpoints" / task["thread_id"]
    with closing(sqlite3.connect(branch / f"{ref['lease']}.sqlite3")) as ck, ck:
        changed = ck.execute(
            mutation + " WHERE checkpoint_ns='' AND checkpoint_id=?", (ref["checkpoint_id"],)
        )
        assert changed.rowcount == 1

    target = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    with pytest.raises(ImportPreFlightError, match=ref["checkpoint_id"]):
        import_sqlite_workspace(target, snapshot)
    with target.connection() as pg:
        assert pg.execute("SELECT 1 FROM tasks").fetchone() is None
        assert pg.execute("SELECT 1 FROM checkpoints").fetchone() is None


async def test_sqlite_import_checkpoints_queued_reruns_and_post_cutover_execution(
    tmp_path: Path, pg_dsn_factory: Any, monkeypatch: pytest.MonkeyPatch, demo_tools: None
) -> None:
    del demo_tools
    key = Fernet.generate_key()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", key.decode())

    # Build a synthetic SQLite workspace containing THREE in-flight scenarios (PG-02, PGM-05):
    #   (A) A paused `ask_user` thread waiting for user answer
    #   (B) A pre-graph router `503` task with an already-queued `mode = 'rerun'` run (`failed_checkpoint_ref = NULL`)
    #   (C) A 2-turn thread where Turn 1 completed at checkpoint A (`thread_checkpoints` = A), Turn 2 executed a tool
    #       then failed at `/verify` rubric checkpoint B (`failed_checkpoint_ref` = B), and the user ALREADY clicked
    #       `Rerun` (`mode = 'rerun'`, `state = 'queued'`) before SQLite cutover!
    src_store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    src_store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    reviewer = src_store.save_agent(
        owner,
        {
            "name": "CutoverReviewer",
            "instructions": "Fetch weather once.",
            "model": "",
            "tools": ["weather"],
            "harness_limits": {"max_model_calls": 2},
        },
    )

    tool_executions: list[str] = []

    async def weather_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        tool_executions.append(args["city"])
        return {"city": args["city"], "temp_c": 24}

    # (A) Paused `ask_user` thread
    task_wait = src_store.enqueue(owner, "Ask before lookup", "cut-wait-1", agent="general")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: reply(instruction("ask_user", {"text": "Which city?"}, "cut-ask"))
        )
    ) as http:
        assert await Worker(src_store, ChatModel(http), weather_tool).once()
    wait_qid = src_store.thread(owner, task_wait["thread_id"])["question_id"]
    assert wait_qid is not None

    # (B) Pre-graph router 503 failure -> queued Rerun (`failed_checkpoint_ref = NULL`)
    task_router = src_store.enqueue(owner, "Route me automatically", "cut-route-1")

    class FailingRouterModel:
        async def route(self, model: str, text: str, agents: list[dict[str, Any]]) -> ModelReply:
            resp = httpx.Response(503, request=httpx.Request("POST", "http://127.0.0.1/v1"))
            resp.raise_for_status()
            raise AssertionError  # unreachable

        async def decide(
            self, model: str, instructions: str, history: list[dict[str, Any]], tools: list[str]
        ) -> ModelReply:
            return ModelReply({"action": "finish", "text": "ok"}, model, 1, 1)

    assert await Worker(src_store, FailingRouterModel(), weather_tool).once()
    assert src_store.thread(owner, task_router["thread_id"])["status"] == "failed"

    # (C) Turn 1 completes (creating checkpoint A on `thread_checkpoints`), Turn 2 runs tool + fails at rubric (checkpoint B), user queues Rerun!
    task_mid = src_store.enqueue(owner, "Hello turn 1", "cut-mid-1", agent=reviewer["id"])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply({"content": "Turn 1 done."}))
    ) as http:
        assert await Worker(src_store, ChatModel(http), weather_tool).once()

    src_store.enqueue(
        owner,
        "Check Singapore.",
        "cut-mid-2",
        thread=task_mid["thread_id"],
    )
    mid_calls = 0

    def mid_transport(req: httpx.Request) -> httpx.Response:
        nonlocal mid_calls
        mid_calls += 1
        if mid_calls == 1:
            return reply(instruction("weather", {"city": "Singapore"}, "wx-cut-sg"))
        return httpx.Response(503, headers={"Retry-After": "0"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mid_transport)) as http:
        assert await Worker(src_store, ChatModel(http), weather_tool).once()

    assert tool_executions == ["Singapore"]
    assert src_store.thread(owner, task_mid["thread_id"])["status"] == "failed"
    with src_store.connection() as db:
        cp_a = db.execute(
            "SELECT checkpoint_ref FROM thread_checkpoints WHERE task = %s",
            (task_mid["id"],),
        ).fetchone()
        failed_b = db.execute(
            "SELECT failed_checkpoint_ref FROM runs WHERE task = %s AND state = 'failed' ORDER BY seq DESC LIMIT 1",
            (task_mid["id"],),
        ).fetchone()
        assert cp_a is not None and failed_b is not None
        lease_b = str(failed_b["failed_checkpoint_ref"]["lease"])
        assert cp_a["checkpoint_ref"]["lease"] != lease_b

    # Queue BOTH Reruns BEFORE exporting to SQLite!
    src_store.rerun(owner, task_router["id"], "cut-route-rerun")
    src_store.rerun(owner, task_mid["id"], "cut-mid-rerun")

    sqlite_dir = tmp_path / "legacy_cutover"
    sqlite_dir.mkdir()
    sqlite_db = sqlite_dir / "workspace.sqlite3"
    _export_pg_store_to_legacy_sqlite(src_store, sqlite_db)
    src_store.close()

    # Negative check (PG-02 Round-3): if checkpoint B's `.sqlite3` file is missing while checkpoint A exists, pre-flight rejects!
    broken_dir = tmp_path / "broken_cutover"
    shutil.copytree(sqlite_dir, broken_dir)
    broken_ckpt_b = (
        broken_dir
        / "workspace.sqlite3.checkpoints"
        / task_mid["thread_id"]
        / f"{lease_b}.sqlite3"
    )
    assert broken_ckpt_b.is_file()
    broken_ckpt_b.unlink()
    rejected_target = Store(Settings(pg_dsn_factory(), password="other"))
    with pytest.raises(ImportPreFlightError, match=lease_b):
        import_sqlite_workspace(rejected_target, broken_dir / "workspace.sqlite3")
    with rejected_target.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"] == 0  # type: ignore[index]

    # Positive cutover import into fresh PostgreSQL target, then DELETE the entire SQLite directory!
    target_store = Store(Settings(pg_dsn_factory(), password="other"))
    result = import_sqlite_workspace(target_store, sqlite_db)
    assert result["reachable_checkpoint_branches"] >= 3  # wait branch + cp_A + failed_B!
    shutil.rmtree(sqlite_dir)
    assert not sqlite_dir.exists()

    # 1) Queued pre-graph router Rerun + queued mid-graph checkpoint B Rerun both execute cleanly from PostgreSQL!
    tool_executions.clear()

    def post_cutover_transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        sys_prompt = str(payload["messages"][0]["content"])
        if "Choose the best available agent" in sys_prompt:
            return reply({"content": "general"})
        if any(m.get("role") == "tool" and "Singapore" in str(m.get("content")) for m in payload["messages"]):
            return reply({"content": "Singapore is 24C."})
        return reply({"content": "Routed and answered post-import."})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(post_cutover_transport)
    ) as http:
        worker = Worker(target_store, ChatModel(http), weather_tool)
        assert await worker.once()
        assert await worker.once()
        assert not await worker.once()

    assert target_store.thread(owner, task_router["thread_id"])["status"] == "completed"
    mid_recovered = target_store.thread(owner, task_mid["thread_id"])
    assert mid_recovered["status"] == "completed"
    assert mid_recovered["messages"][-1]["text"] == "Singapore is 24C."
    assert tool_executions == []  # Zero tool re-executions: resumed directly at rubric checkpoint B!

    # 2) Answer the imported `ask_user` thread and verify seamless continuation from PostgresSaver!
    target_store.enqueue(
        owner, "Shanghai", "cut-wait-ans", thread=task_wait["thread_id"], question=wait_qid
    )
    wait_turns = iter(
        [
            instruction("weather", {"city": "Shanghai"}, "wx-post-wait"),
            {"content": "Shanghai is 24C post-import."},
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply(next(wait_turns)))
    ) as http:
        assert await Worker(target_store, ChatModel(http), weather_tool).once()

    wait_done = target_store.thread(owner, task_wait["thread_id"])
    assert wait_done["status"] == "completed"
    assert wait_done["messages"][-1]["text"] == "Shanghai is 24C post-import."
    assert tool_executions == ["Shanghai"]

    # Wait brief moment for any background async tasks
    await asyncio.sleep(0.01)


def test_code_review_edge_cases_jsonb_null_concurrent_versioning_and_branch_cleanup(
    tmp_path: Path, pg_dsn_factory: Any
) -> None:
    from agentos import skills
    from agentos.pending_writes import check_existing_write, complete_write, reserve_write

    store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    store.initialize()
    _, owner = store.login("owner", "testing-secret", "en")

    # 1) JSONB `'null'::jsonb` vs SQL NULL on completed write tools returning `None`
    store.enqueue(owner, "Null write test", "req-null-write", agent="general")
    claimed = store.claim()
    assert claimed is not None
    is_new, existing_val = reserve_write(
        store, claimed, "ck-null", "mutating_tool", "idem-null", "hash-null"
    )
    assert (is_new, existing_val) == (True, None)
    complete_write(store, str(claimed["task"]), "ck-null", None)

    hit, cached_val = check_existing_write(store, claimed, "ck-null")
    assert (hit, cached_val) == (True, None)
    is_new_2, cached_val_2 = reserve_write(
        store, claimed, "ck-null", "mutating_tool", "idem-null", "hash-null"
    )
    assert (is_new_2, cached_val_2) == (False, None)

    # 2) Orphaned checkpoint branch cleanup on failed run without failed_checkpoint_ref
    orphan_branch = f"{claimed['thread_id']}:{claimed['lease']}"
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint, metadata)
               VALUES (%s, '', 'cp-orphan', '{}'::jsonb, '{}'::jsonb)""",
            (orphan_branch,),
        )
    store.finish(claimed, "failed", "model_failed", failed_checkpoint_ref=None)
    with store.connection() as db:
        leftover = db.execute(
            "SELECT 1 FROM checkpoints WHERE thread_id = %s", (orphan_branch,)
        ).fetchone()
    assert leftover is None

    # 3) Concurrent `skills.publish` and `Store.save_agent` serialization under READ COMMITTED
    def _pub_skill(idx: int) -> dict[str, Any]:
        files = {"SKILL.md": f"---\nname: rev-skill\ndescription: v{idx}\n---\nBody {idx}"}
        digest = f"digest-{idx}"
        bundle = {
            "name": "rev-skill",
            "description": f"v{idx}",
            "digest": digest,
            "files": files,
        }
        return skills.publish(store, str(owner["ws"]), bundle, digest)

    def _edit_agent(idx: int) -> dict[str, Any]:
        return store.save_agent(
            owner,
            {
                "name": "General Agent",
                "instructions": f"Updated instructions {idx}",
                "tools": [],
                "model": "",
            },
            "general",
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        skill_rels = list(pool.map(_pub_skill, range(4)))
        agent_vers = list(pool.map(_edit_agent, range(4)))

    assert sorted(int(r["version"]) for r in skill_rels) == [1, 2, 3, 4]
    assert sorted(int(a["version"]) for a in agent_vers) == [2, 3, 4, 5]

    # 4) SQLite importer preserves `'null'::jsonb` write results AND multi-turn chronological answered_interrupt_id
    sq_file = tmp_path / "review_edge.sqlite3"
    with closing(sqlite3.connect(sq_file)) as sq:
        sq.executescript(
            """
            CREATE TABLE workspaces (id TEXT PRIMARY KEY);
            CREATE TABLE users (id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT NOT NULL, password TEXT NOT NULL, locale TEXT);
            CREATE TABLE routers (id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents (id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT);
            CREATE TABLE versions (agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY (agent, version));
            CREATE TABLE tasks (id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, router_id TEXT NOT NULL, ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL);
            CREATE TABLE runs (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL);
            CREATE TABLE run_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL, created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE pending_tool_writes (task TEXT NOT NULL, call_key TEXT NOT NULL, run TEXT NOT NULL, tool TEXT NOT NULL, idempotency_key TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT, updated_at REAL NOT NULL, args_hash TEXT, PRIMARY KEY (task, call_key));
            INSERT INTO workspaces VALUES ('workspace');
            INSERT INTO users VALUES ('owner', 'workspace', 'owner', '00:00', 'en');
            INSERT INTO routers VALUES ('main', 'workspace', 'owner');
            INSERT INTO agents VALUES ('general', 'workspace', 'owner', 'General');
            INSERT INTO versions VALUES ('general', 1, 'General', 'Help', '[]', 'glm-5.4');
            INSERT INTO tasks VALUES ('t1', 'th1', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Title', 'completed', NULL, 100.0);
            INSERT INTO runs (seq, id, task, ws, author, request_id, input, state) VALUES
                (1, 'r1', 't1', 'workspace', 'owner', 'req1', 'hi', 'waiting'),
                (2, 'r2', 't1', 'workspace', 'owner', 'req2', 'ans0', 'waiting'),
                (3, 'r3', 't1', 'workspace', 'owner', 'req3', 'ans2', 'completed');
            INSERT INTO run_events (seq, run, created, kind, data) VALUES
                (1, 'r1', 101.0, 'queued', '{}'),
                (2, 'r1', 102.0, 'waiting', '{"question_id":"q0","pending_questions":[{"question_id":"q0","interrupt_id":"intr-0","text":"Q0?"}]}'),
                (3, 'r2', 103.0, 'queued', '{"question_id":"q0"}'),
                (4, 'r2', 104.0, 'waiting', '{"question_id":"q1","pending_questions":[{"question_id":"q1","interrupt_id":"intr-1","text":"Q1?"},{"question_id":"q2","interrupt_id":"intr-2","text":"Q2?"}]}'),
                (5, 'r3', 105.0, 'queued', '{"question_id":"q2"}'),
                (6, 'r3', 106.0, 'completed', '{}');
            INSERT INTO pending_tool_writes VALUES ('t1', 'ck1', 'r3', 'tool_a', 'idem1', 'completed', 'null', 106.0, 'h1');
            """
        )
        sq.commit()

    imp_store = Store(Settings(pg_dsn_factory(), password="other"))
    import_sqlite_workspace(imp_store, sq_file)
    # Second run confirms idempotency on `'null'::jsonb` comparison too!
    import_sqlite_workspace(imp_store, sq_file)

    with imp_store.connection() as db:
        r2 = db.execute("SELECT answered_interrupt_id FROM runs WHERE id = 'r2'").fetchone()
        r3 = db.execute("SELECT answered_interrupt_id FROM runs WHERE id = 'r3'").fetchone()
        ptw = db.execute(
            "SELECT state, result_json, (result_json IS NOT NULL) AS has_res FROM pending_tool_writes WHERE task = 't1' AND call_key = 'ck1'"
        ).fetchone()
        assert r2 is not None and r2["answered_interrupt_id"] == "intr-0"
        assert r3 is not None and r3["answered_interrupt_id"] == "intr-2"
        assert ptw is not None and ptw["state"] == "completed" and ptw["has_res"] is True and ptw["result_json"] is None


async def test_external_review_p1_p2_lease_race_checkpoint_integrity_idempotency_and_partition_rollback(
    tmp_path: Path, pg_dsn_factory: Any, demo_tools: None
) -> None:
    del demo_tools
    from agentos.execution_log import record

    dsn = pg_dsn_factory()
    store = Store(Settings(dsn, password="testing-secret"))
    store.initialize()
    _, owner = store.login("owner", "testing-secret", "en")

    # ------------------------------------------------------------------
    # P1-1a: Old Worker blocked inside `store.tool_call` while lease expires
    # and New Worker takes over MUST NOT write `completed` or enter grading receipts!
    # ------------------------------------------------------------------
    task_race = store.enqueue(owner, "Lease race check", "req-lease-race", agent="general")
    claimed_old = store.claim()
    assert claimed_old is not None
    short_expiry = time.time() + 0.45
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET lease_until = %s WHERE id = %s",
            (short_expiry, claimed_old["id"]),
        )

    blocker_ready = asyncio.Event()

    def _run_blocked_old_tool_call() -> tuple[bool, dict[str, Any] | None]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            with psycopg.connect(dsn) as blocker, blocker.transaction():
                blocker.execute(
                    "SELECT id FROM runs WHERE id = %s FOR UPDATE",
                    (claimed_old["id"],),
                )
                # Old Worker calls tool_call BEFORE lease_until expires, blocking on row lock
                old_fut = pool.submit(
                    store.tool_call,
                    claimed_old,
                    "weather",
                    {"city": "Paris"},
                    {"temp_c": 19},
                    "completed",
                    "turn-race-1",
                    "call-race-1",
                )
                time.sleep(0.55)  # Crosses short_expiry while old_fut waits on lock
            # Blocker transaction committed & released row lock!
            new_claimed = store.claim()
            old_accepted = old_fut.result(timeout=10.0)
            if new_claimed is None:
                new_claimed = store.claim()
            return old_accepted, new_claimed

    del blocker_ready
    old_accepted, claimed_new = await asyncio.to_thread(_run_blocked_old_tool_call)
    assert old_accepted is False
    assert claimed_new is not None
    assert claimed_new["lease"] != claimed_old["lease"]
    # Grading / business evidence MUST NOT include Old Worker's late tool result!
    assert store.task_business_receipts(str(task_race["id"])) == []
    with store.connection() as db:
        (audit_row,) = db.execute(
            "SELECT status FROM tool_calls WHERE run = %s AND call_id = 'call-race-1'",
            (claimed_old["id"],),
        ).fetchall()
        assert audit_row["status"] == "superseded"

    # Also verify P1-1a under `LOCK TABLE tool_calls IN SHARE MODE` where New Worker
    # reclaims the run (`store.claim()`) BEFORE the `tool_calls` table lock is released!
    short_expiry_tbl = time.time() + 0.35
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET lease_until = %s WHERE id = %s",
            (short_expiry_tbl, claimed_new["id"]),
        )

    def _run_table_locked_old_tool_call() -> tuple[bool, dict[str, Any] | None]:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(dsn) as blocker, blocker.transaction():
                blocker.execute("LOCK TABLE tool_calls IN SHARE MODE")
                old_fut = pool.submit(
                    store.tool_call,
                    claimed_new,
                    "weather",
                    {"city": "Rome"},
                    {"temp_c": 22},
                    "completed",
                    "turn-race-2",
                    "call-race-2",
                )
                time.sleep(0.45)  # Crosses short_expiry_tbl while tool_calls insert is blocked
                reclaimed_during_block = store.claim()
                assert reclaimed_during_block is not None
            # Blocker releases `LOCK TABLE tool_calls` AFTER New Worker already took over!
            return old_fut.result(timeout=10.0), reclaimed_during_block

    old_tbl_accepted, claimed_after_tbl = await asyncio.to_thread(_run_table_locked_old_tool_call)
    assert old_tbl_accepted is False
    assert claimed_after_tbl is not None
    assert claimed_after_tbl["lease"] != claimed_new["lease"]
    assert store.task_business_receipts(str(task_race["id"])) == []
    claimed_new = claimed_after_tbl

    # ------------------------------------------------------------------
    # P1-1b: `store.renew` starting before expiry but blocked on row lock past
    # `lease_until` MUST re-check wall-clock post-lock and refuse renewal!
    # ------------------------------------------------------------------
    renew_expiry = time.time() + 0.40
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET lease_until = %s WHERE id = %s",
            (renew_expiry, claimed_new["id"]),
        )

    def _run_blocked_renew() -> bool:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(dsn) as blocker, blocker.transaction():
                blocker.execute(
                    "SELECT id FROM runs WHERE id = %s FOR UPDATE",
                    (claimed_new["id"],),
                )
                renew_fut = pool.submit(store.renew, claimed_new)
                time.sleep(0.55)  # Crosses renew_expiry while waiting on FOR UPDATE
            return renew_fut.result(timeout=10.0)

    assert await asyncio.to_thread(_run_blocked_renew) is False
    with store.connection() as db:
        lu_row = db.execute(
            "SELECT lease_until FROM runs WHERE id = %s", (claimed_new["id"],)
        ).fetchone()
        assert lu_row is not None and float(lu_row["lease_until"]) == pytest.approx(renew_expiry)

    # After 3 expired attempts (claimed_old, claimed_new, claimed_after_tbl), a 4th claim
    # exhausts `attempts >= 3` and transitions `task_race` cleanly to `failed` for P2-1 rerun!
    assert store.claim() is None
    assert store.thread(owner, task_race["thread_id"])["status"] == "failed"

    # ------------------------------------------------------------------
    # P2-1: Concurrent identical `enqueue` (200/200, never 200/500) and
    # concurrent identical `rerun` (200/200, never 200/409)!
    # ------------------------------------------------------------------
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post(
            "/api/login", json={"username": "owner", "password": "testing-secret"}
        ).raise_for_status()
        cookies = dict(api.cookies)

    def _post_same_task(_idx: int) -> tuple[int, str]:
        with TestClient(
            create_app(store), headers={"X-Workspace-Request": "1"}, cookies=cookies
        ) as c:
            res = c.post(
                "/api/tasks",
                json={
                    "text": "Idempotent concurrent create",
                    "request_id": "idem-create-req-1",
                    "agent_id": "general",
                },
            )
            return res.status_code, str(res.json().get("id", res.text))

    def _post_same_rerun(_idx: int) -> tuple[int, str]:
        with TestClient(
            create_app(store), headers={"X-Workspace-Request": "1"}, cookies=cookies
        ) as c:
            res = c.post(
                f"/api/tasks/{task_race['id']}/rerun",
                json={"request_id": "idem-rerun-req-1"},
            )
            return res.status_code, str(res.json().get("id", res.text))

    with ThreadPoolExecutor(max_workers=6) as pool:
        create_results = list(pool.map(_post_same_task, range(6)))
        rerun_results = list(pool.map(_post_same_rerun, range(6)))

    assert all(code == 200 for code, _ in create_results), create_results
    assert len({tid for _, tid in create_results}) == 1
    assert all(code == 200 for code, _ in rerun_results), rerun_results
    assert {tid for _, tid in rerun_results} == {str(task_race["id"])}

    # ------------------------------------------------------------------
    # P2-2: Partition created inside a rolled-back transaction MUST NOT stay
    # cached in `store.db.provisioned_months` and break subsequent retries!
    # ------------------------------------------------------------------
    fut_y, fut_m = shift_utc_month(*utc_month_for_timestamp(time.time()), 9)
    fut_ts = utc_month_bounds(fut_y, fut_m)[0] + 3600.0
    fut_part = partition_name_for_month(fut_y, fut_m)
    assert (fut_y, fut_m) not in store.db.provisioned_months

    with pytest.raises(RuntimeError, match="abort after partition create"), store.connection(True) as db:
        record(db, str(claimed_old["id"]), "custom_probe", {"step": 1}, created=fut_ts)
        raise RuntimeError("abort after partition create")

    assert (fut_y, fut_m) not in store.db.provisioned_months
    with store.connection() as db:
        gone = db.execute(
            """SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = current_schema() AND c.relname = %s""",
            (fut_part,),
        ).fetchone()
        assert gone is None

    # Immediate retry succeeds cleanly and promotes `(fut_y, fut_m)` on commit!
    with store.connection(True) as db:
        record(db, str(claimed_old["id"]), "custom_probe", {"step": 2}, created=fut_ts)
    assert (fut_y, fut_m) in store.db.provisioned_months

    # ------------------------------------------------------------------
    # P1-2a & P1-2b: Importer rejects existing `.sqlite3` checkpoint file missing
    # the referenced `checkpoint_id`, and rejects target DB with altered same-ID checkpoint!
    # ------------------------------------------------------------------
    cp_src = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    cp_src.initialize()
    cp_owner = {"id": "owner", "ws": "workspace"}
    cp_task = cp_src.enqueue(cp_owner, "Pause for checkpoint test", "cp-int-1", agent="general")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: reply(instruction("ask_user", {"text": "Confirm?"}, "ask-cp-int"))
        )
    ) as http:
        assert await Worker(cp_src, ChatModel(http), None).once()

    with cp_src.connection() as db:
        tc = db.execute(
            "SELECT checkpoint_ref FROM thread_checkpoints WHERE task = %s",
            (cp_task["id"],),
        ).fetchone()
        assert tc is not None
        cp_lease = str(tc["checkpoint_ref"]["lease"])
        cp_id = str(tc["checkpoint_ref"]["checkpoint_id"])

    exp_dir = tmp_path / "cp_integrity"
    exp_dir.mkdir()
    exp_sq = exp_dir / "workspace.sqlite3"
    _export_pg_store_to_legacy_sqlite(cp_src, exp_sq)
    cp_src.close()

    # P1-2a: File exists on disk and has OTHER checkpoints (or bogus ID), but lacks `cp_id`!
    missing_id_dir = tmp_path / "cp_missing_id"
    shutil.copytree(exp_dir, missing_id_dir)
    ck_file = (
        missing_id_dir
        / "workspace.sqlite3.checkpoints"
        / cp_task["thread_id"]
        / f"{cp_lease}.sqlite3"
    )
    assert ck_file.is_file()
    with closing(sqlite3.connect(ck_file)) as ck_sq:
        ck_sq.execute(
            "UPDATE checkpoints SET checkpoint_id = 'different-cp-id' WHERE checkpoint_id = ?",
            (cp_id,),
        )
        ck_sq.commit()

    bad_id_target = Store(Settings(pg_dsn_factory(), password="other"))
    with pytest.raises(ImportPreFlightError, match=cp_id):
        import_sqlite_workspace(bad_id_target, missing_id_dir / "workspace.sqlite3")
    with bad_id_target.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"] == 0  # type: ignore[index]

    # P1-2a(ii): File exists on disk with matching `checkpoint_id`, but wrong `thread_id`!
    wrong_tid_dir = tmp_path / "cp_wrong_thread"
    shutil.copytree(exp_dir, wrong_tid_dir)
    wrong_ck_file = (
        wrong_tid_dir
        / "workspace.sqlite3.checkpoints"
        / cp_task["thread_id"]
        / f"{cp_lease}.sqlite3"
    )
    with closing(sqlite3.connect(wrong_ck_file)) as ck_sq:
        ck_sq.execute("UPDATE checkpoints SET thread_id = 'wrong-thread-id'")
        ck_sq.commit()
    wrong_tid_target = Store(Settings(pg_dsn_factory(), password="other"))
    with pytest.raises(ImportPreFlightError, match="Unexpected checkpoint thread"):
        import_sqlite_workspace(wrong_tid_target, wrong_tid_dir / "workspace.sqlite3")
    with wrong_tid_target.connection() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"] == 0  # type: ignore[index]

    # P1-3 (tool_calls.result = 'null' in SQLite): inject a legacy tool_calls row returning None (`'null'`)
    with closing(sqlite3.connect(exp_sq)) as main_sq:
        run_for_tc = main_sq.execute("SELECT id FROM runs LIMIT 1").fetchone()[0]
        main_sq.execute(
            """INSERT INTO tool_calls (run, name, args, result, status, model_turn, call_id, framework)
               VALUES (?, 'null_returning_tool', '{}', 'null', 'completed', 'mt-null', 'cid-null', 0)""",
            (run_for_tc,),
        )
        main_sq.commit()

    # P1-2b: Valid import succeeds (including `tool_calls.result = 'null'`) & is idempotent,
    # then mutating same-ID checkpoint in PG triggers ImportConflictError!
    good_target = Store(Settings(pg_dsn_factory(), password="other"))
    first_imp = import_sqlite_workspace(good_target, exp_sq)
    assert first_imp["imported_checkpoints"] >= 1
    second_imp = import_sqlite_workspace(good_target, exp_sq)
    assert second_imp["imported_checkpoints"] == 0

    with good_target.connection() as db:
        null_tc = db.execute(
            """SELECT result, (result IS NOT NULL) AS not_null
               FROM tool_calls WHERE name = 'null_returning_tool'"""
        ).fetchone()
        assert null_tc is not None
        assert null_tc["not_null"] is True
        assert null_tc["result"] is None
    assert any(
        r["tool"] == "null_returning_tool" and r["result"] is None
        for r in good_target.task_business_receipts(str(cp_task["id"]))
    )

    branch_tid = f"{cp_task['thread_id']}:{cp_lease}"
    with good_target.connection(True) as db:
        db.execute(
            "UPDATE checkpoints SET metadata = metadata || '{\"tampered\": true}'::jsonb "
            "WHERE thread_id = %s AND checkpoint_id = %s",
            (branch_tid, cp_id),
        )
    with pytest.raises(ImportConflictError, match="Checkpoint content conflict"):
        import_sqlite_workspace(good_target, exp_sq)


def test_peer_wait_storage_upgrade(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(user, "Wait", "initial", agent="general")
    with store.connection() as db:
        row = db.execute(
            "SELECT id, origin_run_id, budget_owner FROM runs WHERE task = %s", (task["id"],)
        ).fetchone()
        assert row["origin_run_id"] == row["budget_owner"] == row["id"]
        for table in ("peer_barriers", "peer_batches", "barrier_requests"):
            assert (
                db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchone()
                is None
            )

    first = store.claim()
    store.finish(first, "failed", "model_http_503")
    store.rerun(user, task["id"], "retry")
    with store.connection(True) as db:
        # Recreate a missing migration marker as well as nullable ancestry.
        db.execute("ALTER TABLE runs RENAME COLUMN active_seconds TO legacy_elapsed")
        db.execute(
            "UPDATE runs SET origin_run_id=NULL, budget_owner=NULL WHERE task=%s", (task["id"],)
        )
    store.initialize()
    store.initialize()
    with store.connection() as db:
        rows = db.execute("SELECT * FROM runs WHERE task=%s ORDER BY seq", (task["id"],)).fetchall()
        assert len(rows) == 2
        assert all(r["origin_run_id"] == first["id"] and r["budget_owner"] == r["id"] for r in rows)
        constraints = db.execute(
            """SELECT conrelid::regclass::text AS src, confrelid::regclass::text AS dst
               FROM pg_constraint WHERE conrelid IN ('barrier_requests'::regclass,'peer_barriers'::regclass,
                                                     'peer_batches'::regclass) AND contype='f'"""
        )
        assert {
            ("barrier_requests", "messages"),
            ("peer_barriers", "runs"),
            ("peer_batches", "peer_barriers"),
        } <= {(c["src"], c["dst"]) for c in constraints}


def test_peer_receipts_survive_postgres_copy_and_reinitialization(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace", "username": "owner"}
    task = store.enqueue(user, "Review", "copy", agent="general")
    peer = store.save_agent(user, {"name": "Reviewer", "instructions": "Review", "tools": []})
    store.invite_thread_agent(user, task["thread_id"], peer["id"])
    run = store.claim()
    assert run
    store.finish(
        run,
        "awaiting_children",
        "City?",
        interrupt_id="city",
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": "cp"},
        cancel_checkpoint={"lease": "cancel", "checkpoint_id": "cancel"},
        pending_questions=[{"question_id": "question", "text": "City?", "interrupt_id": "city"}],
        peer_calls=[
            {
                "call_id": "ask",
                "interrupt_id": "wait",
                "model_turn": "turn",
                "mode": "parallel",
                "agent_ids": [peer["id"]],
                "prompt": "Review",
            }
        ],
    )
    store.enqueue(user, "Shanghai", "receipt", thread=task["thread_id"], question="question")
    with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
        # A backup must include both new edges and the member's replay receipt.
        backups = {}
        for table in ("peer_barriers", "peer_batches", "barrier_requests"):
            with cur.copy(
                sql.SQL("COPY {} TO STDOUT (FORMAT BINARY)").format(sql.Identifier(table))
            ) as cp:
                backups[table] = b"".join(cp)
        cur.execute("DELETE FROM peer_barriers")
        for table, data in backups.items():
            with cur.copy(
                sql.SQL("COPY {} FROM STDIN (FORMAT BINARY)").format(sql.Identifier(table))
            ) as cp:
                cp.write(data)
    store.initialize()
    store.enqueue(user, "Shanghai", "receipt", thread=task["thread_id"], question="question")
    reviewer = store.claim()
    assert reviewer and reviewer["agent_id"] == peer["id"]
    store.finish(reviewer, "completed", "SEC-41")
    resumed = store.claim()
    assert resumed and set(resumed["resume_payload"]) == {"city", "wait"}
    assert resumed["resume_payload"]["wait"]["results"][0]["answer"] == "SEC-41"
    with store.connection() as db:
        answer = db.execute("""SELECT run,consumed_by_run FROM messages m
                              JOIN barrier_requests br ON br.message_seq=m.seq""").fetchall()
        assert len(answer) == 1 and answer[0]["run"] == answer[0]["consumed_by_run"] == run["id"]
    store.finish(resumed, "completed", "Summary")
    assert not store.claim()


def test_sqlite_import_retains_only_pinned_task_and_repeated_channel_has_no_pin(
    pg_dsn_factory, tmp_path, monkeypatch
):
    from legacy_delegation import historical_task

    from agentos.channels import ensure_channel_thread, load_channel_map

    source = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    source.initialize()
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    parent = source.save_agent(
        owner, {"name": "Project Assistant", "instructions": "Plan", "tools": []}
    )
    notes = source.save_agent(owner, {"name": "Notes", "instructions": "v1", "tools": []})
    pinned = source.enqueue(owner, "Original", "pinned", agent=parent["id"])
    historical_task(source, pinned, parent, [notes])
    source.enqueue(owner, "Unpinned", "without-pin", agent=parent["id"])
    source.save_agent(owner, {"name": "Notes", "instructions": "v2", "tools": []}, notes["id"])
    snapshot = tmp_path / "legacy.db"
    _export_pg_store_to_legacy_sqlite(source, snapshot)
    source.close()
    store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    for _ in range(2):
        import_sqlite_workspace(store, snapshot)
        store.initialize()
    old = store.claim()
    assert old["task"] == pinned["id"]
    (delegate,) = store.delegate_candidates(old)
    assert delegate["version"] == 1 and delegate["instructions"] == "v1"
    store.finish(old, "completed", "Ready")
    fresh = store.claim()
    assert not store.delegate_candidates(fresh)
    store.finish(fresh, "completed", "Ready")

    mapping = tmp_path / "channel-map.yaml"
    mapping.write_text(
        "users:\n  owner: author\nrepositories:\n  demo/billing:\n    developers: [owner]\n"
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(mapping))
    for n in range(2):
        with store.connection(True) as db:
            task_id, _ = ensure_channel_thread(
                db,
                store,
                ws="workspace",
                repo="demo/billing",
                item={"number": 17, "title": "Review callback", "user": {"login": "author"}},
                snap=load_channel_map(),
                agent_id=parent["id"],
            )
            store.enqueue_channel_run(
                db,
                ws="workspace",
                task_id=task_id,
                author_id="owner",
                request_id=f"event-{n}",
                prompt="Review",
            )
            assert not db.execute(
                "SELECT 1 FROM task_delegate_versions WHERE task=%s", (task_id,)
            ).fetchone()
        channel = store.claim()
        assert not store.delegate_candidates(channel)
        assert not store.thread(owner, channel["thread_id"])["mcp_servers"]
        store.finish(channel, "completed", "Reviewed")
