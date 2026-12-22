"""PostgreSQL storage pool, schema, partitioning, concurrency, and migration tests."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pg_harness
import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from psycopg import sql
from test_deep_worker import instruction, reply

from agentos.api import create_app
from agentos.channels import ChannelPoller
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
from agentos.runtime import ChatModel, Worker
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

    # Confirm `agentos import-sqlite` CLI subcommand is retired (SL-04)
    old_argv = sys.argv
    try:
        sys.argv = ["agentos", "import-sqlite", "/tmp/retired.sqlite3"]
        with pytest.raises(SystemExit) as exc_cli:
            cli_main()
        assert exc_cli.value.code == 2
    finally:
        sys.argv = old_argv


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
    complete_write(store, claimed, "ck-null", None)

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
    del tmp_path
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO tool_calls (run, name, args, result, status, model_turn, call_id, framework)
               VALUES (%s, 'null_returning_tool', '{}'::jsonb, 'null'::jsonb, 'completed', 'mt-null', 'cid-null', FALSE)""",
            (claimed["id"],),
        )
    assert any(
        r["tool"] == "null_returning_tool" and r["result"] is None
        for r in store.task_business_receipts(str(claimed["task"]))
    )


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
    del tmp_path
    with store.connection(True) as db:
        record(db, str(claimed_old["id"]), "custom_probe", {"step": 2}, created=fut_ts)
    assert (fut_y, fut_m) in store.db.provisioned_months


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


def test_reinitialize_retains_only_pinned_task_and_repeated_channel_has_no_pin(
    pg_dsn_factory, tmp_path, monkeypatch
):
    from legacy_delegation import historical_task

    from agentos.channels import ensure_channel_thread, load_channel_map

    store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    parent = store.save_agent(
        owner, {"name": "Project Assistant", "instructions": "Plan", "tools": []}
    )
    notes = store.save_agent(owner, {"name": "Notes", "instructions": "v1", "tools": []})
    pinned = store.enqueue(owner, "Original", "pinned", agent=parent["id"])
    historical_task(store, pinned, parent, [notes])
    store.enqueue(owner, "Unpinned", "without-pin", agent=parent["id"])
    store.save_agent(owner, {"name": "Notes", "instructions": "v2", "tools": []}, notes["id"])
    for _ in range(2):
        store.initialize()
    old = store.claim()
    assert old["task"] == pinned["id"]
    with store.connection() as db:
        hist_pin = db.execute(
            "SELECT version FROM task_delegate_versions WHERE task=%s AND delegate=%s",
            (pinned["id"], notes["id"]),
        ).fetchone()
        assert hist_pin is not None and hist_pin["version"] == 1
        assert not db.execute(
            "SELECT 1 FROM task_delegate_versions WHERE task != %s",
            (pinned["id"],),
        ).fetchone()
    store.finish(old, "completed", "Ready")
    fresh = store.claim()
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
        assert not store.thread(owner, channel["thread_id"])["mcp_servers"]
        store.finish(channel, "completed", "Reviewed")
