"""Tests for OpenTelemetry-aligned observability, streaming redaction, partitions, live notify, and metrics."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pg_harness
import pytest
from cryptography.fernet import Fernet

from agentos.db import (
    Database,
    ensure_table_partitions_on_conn,
    shift_utc_month,
    table_partition_name_for_month,
    utc_month_bounds,
    utc_month_for_timestamp,
)
from agentos.redaction import (
    REDACTED,
    StreamRedactor,
    redact_text,
    redact_value,
    slice_utf8_frames,
)
from agentos.store import Settings, Store
from agentos.telemetry import (
    SpanContext,
    bind_span_context,
    compute_input_delta,
    current_span_context,
    emit_otlp_log,
    emit_otlp_span,
    new_span_id,
    root_run_span_id,
    run_trace_id,
)


def test_redaction_cjk_boundaries_quoted_headers_dict_keys_and_token_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cred_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", cred_key)
    monkeypatch.setenv("AGENTOS_METRICS_TOKEN", "obs-metrics-scrape-token-123")
    monkeypatch.setenv("AGENTOS_WORKER_TOKEN", "standalone-worker-tok-99")
    monkeypatch.setenv(
        "AGENTOS_WORKER_TOKENS",
        '{"vm-a":"qa-worker-token-a","vm-b":"qa-worker-token-b"}',
    )

    sample = (
        "核查前缀中文ghp_splitsecret123456后缀中文\n"
        "Bearer gho_adjtoken789012紧邻汉字\n"
        "Cookie: sess=tok999; theme=light\n"
        "中文正常保留\n"
        '日志 {"Cookie": "sid=secretcookie1; theme=dark", "ok": "中文保留2"}\n'
        "密钥sk-livekey987654321结束 与 github_pat_11ABCDEF0123456789_xyz紧接中文\n"
        f"主密钥{cred_key}后缀 以及 qa-worker-token-a 和 obs-metrics-scrape-token-123\n"
        "Checking bearer token, bearer auth, and bearer connection."
    )
    scrubbed = redact_text(sample)
    for leaked in (
        "splitsecret123456",
        "adjtoken789012",
        "tok999",
        "secretcookie1",
        "livekey987654321",
        "11ABCDEF0123456789",
        cred_key,
        "qa-worker-token-a",
        "obs-metrics-scrape-token-123",
    ):
        assert leaked not in scrubbed, f"Secret {leaked!r} leaked in {scrubbed!r}"

    for preserved in (
        "核查前缀中文",
        "后缀中文",
        "紧邻汉字",
        "中文正常保留",
        '"ok": "中文保留2"',
        "密钥",
        "结束",
        "紧接中文",
        "Checking bearer token, bearer auth, and bearer connection.",
    ):
        assert preserved in scrubbed, f"Expected non-secret text {preserved!r} in {scrubbed!r}"

    payload = {
        "input_tokens": 1240,
        "output_tokens": 380,
        "cached_input_tokens": 900,
        "Authorization": "Bearer super-secret-hdr",
        "cookie": "a=1; b=2",
        "pat": "custom_pat_val",
        "nested": {"api_key": "k-12345", "note": "普通中文sk-abcdefghijklmnop后缀"},
    }
    clean_obj = redact_value(payload)
    assert clean_obj["input_tokens"] == 1240
    assert clean_obj["output_tokens"] == 380
    assert clean_obj["cached_input_tokens"] == 900
    assert clean_obj["Authorization"] == REDACTED
    assert clean_obj["cookie"] == REDACTED
    assert clean_obj["pat"] == REDACTED
    assert clean_obj["nested"]["api_key"] == REDACTED
    assert "abcdefghijklmnop" not in clean_obj["nested"]["note"]
    assert "普通中文" in clean_obj["nested"]["note"]


def test_stream_redactor_split_chunks_single_char_overflow_abort_and_utf8_slicing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_METRICS_TOKEN", "obs-metrics-scrape-token-123")

    chunks = [
        "核查前缀中文ghp_",
        "splitsecret123456后缀中文\nBearer gho_",
        "adjtoken789012紧邻汉字\nCookie: sess=",
        "tok999; theme=light\n中文正常保留\n",
        '{"Authorization": "Bea',
        'rer split_json_tok_987654"}尾声',
    ]
    sr = StreamRedactor()
    emitted_parts: list[str] = []
    for ch in chunks:
        piece = sr.push(ch)
        for secret in ("splitsecret", "adjtoken", "tok999", "split_json_tok"):
            assert secret not in piece
        if piece:
            emitted_parts.append(piece)
    tail = sr.finish()
    if tail:
        emitted_parts.append(tail)
    reassembled = "".join(emitted_parts)
    for secret in ("splitsecret123456", "adjtoken789012", "tok999", "split_json_tok_987654"):
        assert secret not in reassembled
    for keep in ("核查前缀中文", "后缀中文", "紧邻汉字", "中文正常保留", "尾声"):
        assert keep in reassembled

    # Character-by-character adversarial streaming (every possible 1-char boundary!)
    full_input = (
        "前缀ghp_charbychar987654321中段"
        "obs-metrics-scrape-token-123后段"
        "Checking bearer connection. 结束"
    )
    sr_char = StreamRedactor()
    char_out: list[str] = []
    for ch in full_input:
        out = sr_char.push(ch)
        assert "charbychar" not in out
        assert "obs-metrics-scrape" not in out
        char_out.append(out)
    char_out.append(sr_char.finish())
    joined_char = "".join(char_out)
    assert "charbychar987654321" not in joined_char
    assert "obs-metrics-scrape-token-123" not in joined_char
    assert "前缀" in joined_char and "中段" in joined_char and "后段" in joined_char
    assert "Checking bearer connection. 结束" in joined_char

    # Overflow > 512 chars on a single unbroken token MUST NOT leak head OR subsequent tail chunks!
    sr_over = StreamRedactor()
    giant_secret = "ghp_" + ("A" * 600) + ("B" * 300)
    over_out = [
        sr_over.push("前置中文" + giant_secret[:300]),
        sr_over.push(giant_secret[300:650]),
        sr_over.push(giant_secret[650:] + "后置中文"),
        sr_over.finish(),
    ]
    joined_over = "".join(over_out)
    assert "AAAA" not in joined_over
    assert "BBBB" not in joined_over
    assert REDACTED in joined_over
    assert "前置中文" in joined_over and "后置中文" in joined_over

    # Stream abort mid-candidate MUST redact the unfinished candidate instead of flushing raw prefix
    sr_abort = StreamRedactor()
    ab1 = sr_abort.push("正常推理文本中文ghp_partialsec")
    assert "partialsec" not in ab1
    ab2 = sr_abort.abort()
    joined_abort = ab1 + ab2
    assert "partialsec" not in joined_abort
    assert "ghp_" not in joined_abort
    assert "正常推理文本中文" in joined_abort
    assert REDACTED in joined_abort

    # UTF-8 byte frame slicing preserves multi-byte CJK codepoints across >12 KB bursts
    burst = ("推理步骤：检查虚拟盘路径与缓存命中率。" * 300) + REDACTED
    frames = slice_utf8_frames(burst, max_bytes=3200)
    assert len(frames) >= 5
    assert all(len(f.encode("utf-8")) <= 3200 for f in frames)
    assert "".join(frames) == burst


def test_in_place_schema_upgrade_and_whole_month_30d_90d_trace_partition_pruning() -> None:
    ref_now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp()
    cur_y, cur_m = utc_month_for_timestamp(ref_now)
    m5_y, m5_m = shift_utc_month(cur_y, cur_m, -5)  # 2026-07: bound_end 2026-08-01 (>90d)
    m3_y, m3_m = shift_utc_month(cur_y, cur_m, -3)  # 2026-09: bound_end 2026-10-01 (31..89d)
    m2_y, m2_m = shift_utc_month(cur_y, cur_m, -2)  # 2026-10: bound_end 2026-11-01 (>30d, active wait)
    m1_y, m1_m = shift_utc_month(cur_y, cur_m, -1)  # 2026-11: bound_end 2026-12-01 (<30d, straddling)

    ts_m5 = utc_month_bounds(m5_y, m5_m)[0] + 3600.0
    ts_m3 = utc_month_bounds(m3_y, m3_m)[0] + 3600.0
    ts_m2 = utc_month_bounds(m2_y, m2_m)[0] + 3600.0
    ts_m1 = utc_month_bounds(m1_y, m1_m)[0] + 3600.0

    with pg_harness.temporary_test_schema() as (_schema, dsn):
        # 1. Simulate a pre-observability schema that has `pending_tool_writes` but lacks
        # trace_spans, trace_payloads, worker_heartbeats, observability_secrets, and new columns!
        raw_db = Database(dsn, min_size=1, max_size=4)
        try:
            with raw_db.connection(True) as db:
                db.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY)")
                db.execute(
                    "CREATE TABLE users (seq BIGSERIAL UNIQUE NOT NULL, id TEXT PRIMARY KEY, "
                    "ws TEXT NOT NULL REFERENCES workspaces(id), username TEXT UNIQUE NOT NULL, "
                    "password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en')"
                )
                db.execute(
                    "CREATE TABLE routers (id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces(id), "
                    "owner TEXT NOT NULL REFERENCES users(id))"
                )
                db.execute(
                    "CREATE TABLE agents (seq BIGSERIAL UNIQUE NOT NULL, id TEXT PRIMARY KEY, "
                    "ws TEXT NOT NULL REFERENCES workspaces(id), owner TEXT NOT NULL REFERENCES users(id), "
                    "display_name TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE versions (agent TEXT NOT NULL REFERENCES agents(id), version INTEGER NOT NULL, "
                    "name TEXT NOT NULL, instructions TEXT NOT NULL, tools JSONB NOT NULL DEFAULT '[]'::jsonb, "
                    "model TEXT NOT NULL, PRIMARY KEY (agent, version))"
                )
                db.execute(
                    "CREATE TABLE tasks (id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, "
                    "router_id TEXT NOT NULL REFERENCES routers(id), ws TEXT NOT NULL REFERENCES workspaces(id), "
                    "owner TEXT NOT NULL REFERENCES users(id), agent_id TEXT NOT NULL, version INTEGER NOT NULL, "
                    "model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, "
                    "created DOUBLE PRECISION NOT NULL, rubric TEXT, "
                    "FOREIGN KEY (agent_id, version) REFERENCES versions(agent, version))"
                )
                db.execute(
                    "CREATE TABLE runs (seq BIGSERIAL PRIMARY KEY, id TEXT UNIQUE NOT NULL, "
                    "task TEXT NOT NULL REFERENCES tasks(id), ws TEXT NOT NULL REFERENCES workspaces(id), "
                    "author TEXT NOT NULL REFERENCES users(id), request_id TEXT NOT NULL, input TEXT NOT NULL, "
                    "state TEXT NOT NULL, lease TEXT, lease_until DOUBLE PRECISION, reasoning_effort TEXT, "
                    "mode TEXT NOT NULL DEFAULT 'normal', attempts INTEGER NOT NULL DEFAULT 0, "
                    "first_started_at DOUBLE PRECISION, question_id TEXT, answered_interrupt_id TEXT, "
                    "rubric TEXT, has_rubric BOOLEAN NOT NULL DEFAULT FALSE, error_code TEXT, "
                    "failed_checkpoint_ref JSONB, resumed_from_run TEXT REFERENCES runs(id), "
                    "requests_logged BOOLEAN NOT NULL DEFAULT TRUE, UNIQUE (author, request_id))"
                )
                db.execute(
                    "CREATE TABLE model_cooldowns (scope TEXT PRIMARY KEY, reason TEXT NOT NULL, "
                    "until DOUBLE PRECISION NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE pending_tool_writes (task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, "
                    "call_key TEXT NOT NULL, run TEXT NOT NULL REFERENCES runs(id), tool TEXT NOT NULL, "
                    "idempotency_key TEXT NOT NULL, state TEXT NOT NULL, result_json JSONB, "
                    "updated_at DOUBLE PRECISION NOT NULL, args_hash TEXT, PRIMARY KEY (task, call_key))"
                )
                db.execute("INSERT INTO workspaces (id) VALUES ('workspace')")
                db.execute(
                    "INSERT INTO users (id, ws, username, password) VALUES ('owner', 'workspace', 'owner', 'pw')"
                )
                db.execute("INSERT INTO routers (id, ws, owner) VALUES ('main', 'workspace', 'owner')")
                db.execute(
                    "INSERT INTO agents (id, ws, owner, display_name) VALUES ('general', 'workspace', 'owner', 'General')"
                )
                db.execute(
                    "INSERT INTO versions (agent, version, name, instructions, tools, model) "
                    "VALUES ('general', 1, 'General', 'Help.', '[]'::jsonb, 'glm')"
                )
                db.execute(
                    "INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, created) "
                    "VALUES ('t_leg', 'th_leg', 'main', 'workspace', 'owner', 'general', 1, 'glm', 'Legacy', 'completed', %s)",
                    (ts_m5,),
                )
                db.execute(
                    "INSERT INTO runs (id, task, ws, author, request_id, input, state, first_started_at) "
                    "VALUES ('r_leg', 't_leg', 'workspace', 'owner', 'req_leg', 'hi', 'completed', %s)",
                    (ts_m5,),
                )
        finally:
            raw_db.close()

        # 2. Store.initialize() MUST upgrade the existing schema in place idempotently!
        store = Store(Settings(database=dsn, password="pw"))
        store.initialize()
        store.initialize()

        with store.connection() as db:
            secret_row = db.execute("SELECT fernet_key FROM observability_secrets WHERE id = 1").fetchone()
            assert secret_row is not None and len(bytes(secret_row["fernet_key"])) >= 32
            Fernet(bytes(secret_row["fernet_key"]))

            leg_run = db.execute(
                "SELECT trace_id, committed_lease, queued_at FROM runs WHERE id = 'r_leg'"
            ).fetchone()
            assert leg_run is not None
            assert isinstance(leg_run["trace_id"], str) and len(leg_run["trace_id"]) == 32
            assert leg_run["queued_at"] == pytest.approx(ts_m5)

            # Verify zero DEFAULT partitions across run_events, trace_spans, and trace_payloads
            defaults = db.execute(
                """SELECT p.relname AS parent_name, c.relname AS part_name
                   FROM pg_inherits i
                   JOIN pg_class c ON c.oid = i.inhrelid
                   JOIN pg_class p ON p.oid = i.inhparent
                   JOIN pg_namespace n ON n.oid = p.relnamespace
                   WHERE n.nspname = current_schema()
                     AND p.relname IN ('run_events', 'trace_spans', 'trace_payloads')
                     AND pg_get_expr(c.relpartbound, c.oid) = 'DEFAULT'"""
            ).fetchall()
            assert defaults == []

            # Verify zero tables in public
            pub = db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
            assert pub == []

        # 3. Seed M-5, M-3, M-2 (with an active waiting task), M-1 (straddling 30d cutoff), and current M
        all_ts = [ts_m5, ts_m3, ts_m2, ts_m1, ref_now]
        with store.connection(True) as db:
            for tbl in ("trace_spans", "trace_payloads"):
                ensure_table_partitions_on_conn(
                    db,
                    tbl,
                    all_ts,
                    cache=store.db.provisioned_table_months[tbl],
                )
            for label, ts_val, status, qid in (
                ("m5", ts_m5, "completed", None),
                ("m3", ts_m3, "completed", None),
                ("m2_done", ts_m2, "completed", None),
                ("m2_wait", ts_m2 + 60.0, "waiting", "q_active"),
                ("m1", ts_m1, "completed", None),
            ):
                db.execute(
                    "INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created) "
                    "VALUES (%s, %s, 'main', 'workspace', 'owner', 'general', 1, 'glm', %s, %s, %s, %s)",
                    (f"t_{label}", f"th_{label}", label, status, qid, ts_val),
                )
                r_state = "waiting" if status == "waiting" else "completed"
                db.execute(
                    "INSERT INTO runs (id, task, ws, author, request_id, input, state, trace_id, queued_at) "
                    "VALUES (%s, %s, 'workspace', 'owner', %s, 'hi', %s, %s, %s)",
                    (f"r_{label}", f"t_{label}", f"req_{label}", r_state, "a" * 32, ts_val),
                )
                db.execute(
                    """INSERT INTO trace_spans (
                           created, span_id, trace_id, parent_span_id, task, run, ws,
                           attempt, lease, operation, stage, name, status, started_at, ended_at,
                           duration_ms, has_payload
                       ) VALUES (%s, %s, %s, NULL, %s, %s, 'workspace', 1, 'l1', 'chat', 'agent', 'turn', 'ok', %s, %s, 10, TRUE)""",
                    (ts_val, f"sp_{label}"[:16], "a" * 32, f"t_{label}", f"r_{label}", ts_val, ts_val + 0.01),
                )
                db.execute(
                    """INSERT INTO trace_payloads (
                           created, span_id, run, attempt, lease, reasoning_content
                       ) VALUES (%s, %s, %s, 1, 'l1', 'thought')""",
                    (ts_val, f"sp_{label}"[:16], f"r_{label}"),
                )

        # 4. Run online pruning alongside concurrent current-month trace writes
        def _write_current(idx: int) -> None:
            with store.connection(True) as wdb:
                ensure_table_partitions_on_conn(
                    wdb,
                    "trace_spans",
                    [ref_now],
                    cache=store.db.provisioned_table_months["trace_spans"],
                )
                wdb.execute(
                    """INSERT INTO trace_spans (
                           created, span_id, trace_id, parent_span_id, task, run, ws,
                           attempt, lease, operation, stage, name, status, started_at, has_payload
                       ) VALUES (%s, %s, %s, NULL, 't_m1', 'r_m1', 'workspace', 1, 'l1', 'chat', 'agent', 'live', 'ok', %s, FALSE)""",
                    (ref_now + idx, f"live_{idx:011d}", "a" * 32, ref_now + idx),
                )

        with ThreadPoolExecutor(max_workers=3) as pool:
            fut_prune = pool.submit(
                store.db.prune_trace_partitions,
                span_retention_days=90,
                payload_retention_days=30,
                now=ref_now,
            )
            futs_write = [pool.submit(_write_current, i) for i in range(6)]
            pruned_1 = fut_prune.result()
            for f in futs_write:
                f.result()

        assert pruned_1["trace_spans"] == [table_partition_name_for_month("trace_spans", m5_y, m5_m)]
        assert pruned_1["trace_payloads"] == [
            table_partition_name_for_month("trace_payloads", m5_y, m5_m),
            table_partition_name_for_month("trace_payloads", m3_y, m3_m),
        ]

        # M-3 span still exists with LEFT JOIN payload IS NULL (payload_pruned), M-2 & M-1 intact!
        with store.connection() as db:
            m3_check = db.execute(
                """SELECT s.span_id, s.has_payload, (p.span_id IS NULL) AS payload_missing
                   FROM trace_spans s
                   LEFT JOIN trace_payloads p ON p.created = s.created AND p.span_id = s.span_id
                   WHERE s.run = 'r_m3'"""
            ).fetchone()
            assert m3_check == {
                "span_id": "sp_m3",
                "has_payload": True,
                "payload_missing": True,
            }
            assert (
                db.execute("SELECT COUNT(*) AS c FROM trace_payloads WHERE run = 'r_m2_done'").fetchone()[  # type: ignore[index]
                    "c"
                ]
                == 1
            )
            assert (
                db.execute("SELECT COUNT(*) AS c FROM trace_payloads WHERE run = 'r_m1'").fetchone()["c"]  # type: ignore[index]
                == 1
            )

        # 5. Complete M-2's waiting task; re-running pruning now detaches M-2 trace_payloads while keeping M-2 trace_spans (<90d) and M-1 (<30d)!
        with store.connection(True) as db:
            db.execute("UPDATE tasks SET status = 'completed', question_id = NULL WHERE id = 't_m2_wait'")
        pruned_2 = store.db.prune_trace_partitions(
            span_retention_days=90,
            payload_retention_days=30,
            now=ref_now,
        )
        assert pruned_2["trace_spans"] == []
        assert pruned_2["trace_payloads"] == [
            table_partition_name_for_month("trace_payloads", m2_y, m2_m)
        ]
        with store.connection() as db:
            assert (
                db.execute("SELECT COUNT(*) AS c FROM trace_spans WHERE run = 'r_m2_done'").fetchone()["c"]  # type: ignore[index]
                == 1
            )
            assert (
                db.execute("SELECT COUNT(*) AS c FROM trace_payloads WHERE run = 'r_m1'").fetchone()["c"]  # type: ignore[index]
                == 1
            )


@pytest.mark.asyncio
async def test_telemetry_contextvar_otlp_dual_file_rotation_fault_safety_and_sse_fixture(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    import asyncio
    import json
    from pathlib import Path

    import httpx
    import mcp_fixture

    from agentos.deep_model import (
        AgentOSChatOpenAI,
        AttemptStreamContext,
        bind_attempt_stream_context,
    )

    log_dir = Path(str(tmp_path)) / "otel-logs"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AGENTOS_OTEL_LOG_MAX_BYTES", "2400")
    monkeypatch.setenv("AGENTOS_OTEL_LOG_BACKUPS", "2")

    tid = run_trace_id("run-abc")
    assert len(tid) == 32 and tid == run_trace_id("run-abc")
    root_sid = root_run_span_id("run-abc", "lease-1")
    assert len(root_sid) == 16 and root_sid != root_run_span_id("run-abc", "lease-2")

    # ContextVar isolation across concurrent asyncio branches
    root_ctx = SpanContext(
        trace_id=tid,
        span_id=root_sid,
        run_id="run-abc",
        task_id="task-1",
        ws="workspace",
        attempt=1,
        lease="lease-1",
        stage_scope="main",
    )

    async def _branch(name: str, delay: float) -> tuple[str, str]:
        parent = current_span_context()
        assert parent is not None and parent.span_id == root_sid
        sub_sid = new_span_id()
        sub_ctx = SpanContext(
            trace_id=tid,
            span_id=sub_sid,
            run_id="run-abc",
            task_id="task-1",
            ws="workspace",
            attempt=1,
            lease="lease-1",
            stage_scope=f"sub:{name}",
        )
        with bind_span_context(sub_ctx):
            await asyncio.sleep(delay)
            inner = current_span_context()
            assert inner is not None
            return sub_sid, inner.span_id

    with bind_span_context(root_ctx):
        (s1, obs1), (s2, obs2) = await asyncio.gather(
            _branch("spec", 0.03),
            _branch("sec", 0.01),
        )
        assert s1 == obs1 and s2 == obs2 and s1 != s2
        assert current_span_context() == root_ctx
    assert current_span_context() is None

    # Incremental input_delta + 16 KB cap + pre-truncation redaction
    msgs_t1 = [
        {"role": "system", "content": "System instructions"},
        {"role": "user", "content": "密钥ghp_inputdeltasecret12345"},
    ]
    cnt1, delta1, trunc1 = compute_input_delta(msgs_t1, 0)
    assert cnt1 == 2 and not trunc1
    assert len(delta1) == 2 and "inputdeltasecret12345" not in json.dumps(delta1)

    msgs_t2 = [
        *msgs_t1,
        {"role": "assistant", "content": "Calling grep"},
        {"role": "tool", "content": "X" * 20000},
    ]
    cnt2, delta2, trunc2 = compute_input_delta(msgs_t2, cnt1)
    assert cnt2 == 4 and len(delta2) == 2 and trunc2

    # Emit multiple OTLP spans and logs to trigger size rotation <= 2 backups and check secret scrubbing
    for idx in range(10):
        sid = new_span_id()
        emit_otlp_span(
            trace_id=tid,
            span_id=sid,
            parent_span_id=root_sid,
            name=f"chat glm-primary #{idx}",
            started_at=1700000000.0 + idx,
            ended_at=1700000000.5 + idx,
            status="ok",
            error_code=None,
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.usage.input_tokens": 120 + idx,
                "note": f"前缀中文ghp_jsonlsecret999{idx:04d}后缀 " + ("载荷" * 120),
            },
        )
        emit_otlp_log(
            event_name="gen_ai.choice",
            severity="INFO",
            body={"reasoning": f"Cookie: sid=secretcookie{idx}; theme=dark\n保留中文 " + ("推" * 120)},
            attributes={"gen_ai.system": "openai"},
            trace_id=tid,
            span_id=sid,
            timestamp=1700000000.5 + idx,
        )
    emit_otlp_log(
        event_name="agentos.worker.lifecycle",
        severity="INFO",
        body="Worker started",
        attributes={"worker_id": "standalone"},
        trace_id=None,
        span_id=None,
    )

    trace_files = sorted(p.name for p in log_dir.glob("traces.jsonl*"))
    log_files = sorted(p.name for p in log_dir.glob("logs.jsonl*"))
    assert "traces.jsonl" in trace_files and len(trace_files) <= 3  # active + <= 2 backups
    assert "logs.jsonl" in log_files and len(log_files) <= 3

    for p in log_dir.glob("traces.jsonl*"):
        if p.name.endswith(".lock"):
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            obj = json.loads(line)
            assert "resourceSpans" in obj
            span0 = obj["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
            assert span0["traceId"] == tid
            assert "jsonlsecret999" not in line

    daemon_seen = False
    correlated_seen = False
    for p in log_dir.glob("logs.jsonl*"):
        if p.name.endswith(".lock"):
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            obj = json.loads(line)
            assert "resourceLogs" in obj
            rec0 = obj["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
            assert "secretcookie" not in line
            if rec0["eventName"] == "agentos.worker.lifecycle":
                assert rec0["traceId"] == "" and rec0["spanId"] == ""
                daemon_seen = True
            else:
                assert rec0["traceId"] == tid and len(rec0["spanId"]) == 16
                correlated_seen = True
    assert correlated_seen
    assert daemon_seen or len(log_files) >= 2

    # Fault isolation: read-only directory/files MUST NOT raise!
    for f in log_dir.iterdir():
        f.chmod(0o400)
    log_dir.chmod(0o500)
    try:
        emit_otlp_span(
            trace_id=tid,
            span_id=new_span_id(),
            parent_span_id=None,
            name="fault_safe",
            started_at=1700000100.0,
            ended_at=1700000101.0,
            status="ok",
        )
        emit_otlp_log(event_name="fault_safe_log", severity="WARN", body="still alive")
    finally:
        log_dir.chmod(0o700)
        for f in log_dir.iterdir():
            f.chmod(0o600)

    # Atomic root Run span creation in Store._start, takeover superseding, and finalization in Store.finish
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    owner = store.login("owner", "pw", None)[1]
    dispatched = store.enqueue(owner, "Test root span lifecycle", "req-root-1")
    claimed_a = store.claim()
    assert claimed_a is not None
    assert len(claimed_a["trace_id"]) == 32

    # Record a Turn 1 span on Worker A, then expire Worker A's lease and let Worker B reclaim!
    t1_sid = new_span_id()
    assert store.record_trace_span(
        claimed_a,
        span_id=t1_sid,
        parent_span_id=claimed_a["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat glm",
        status="ok",
        started_at=1700000001.0,
        ended_at=1700000001.2,
        attributes={"gen_ai.usage.input_tokens": 50},
        payload={"reasoning_content": "Worker A thought ghp_workerasecret12345"},
    )
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (claimed_a["id"],))

    claimed_b = store.claim()
    assert claimed_b is not None
    assert claimed_b["id"] == claimed_a["id"]
    assert claimed_b["trace_id"] == claimed_a["trace_id"]
    assert claimed_b["attempts"] == 2
    assert claimed_b["lease"] != claimed_a["lease"]

    # Late write from Worker A is isolated as `superseded` under attempt 1!
    late_ok = store.record_trace_span(
        claimed_a,
        span_id=new_span_id(),
        parent_span_id=claimed_a["root_span_id"],
        operation="execute_tool",
        stage="agent",
        name="late_tool",
        status="ok",
        started_at=1700000002.0,
        ended_at=1700000002.1,
    )
    assert late_ok is False

    # Worker B finishes the run cleanly -> Attempt 2 root span transitions to `ok` and `runs.committed_lease == claimed_b["lease"]`
    store.finish(claimed_b, "completed", "Done by B")
    with store.connection() as db:
        run_row = db.execute(
            "SELECT state, lease, committed_lease, trace_id FROM runs WHERE id = %s",
            (claimed_b["id"],),
        ).fetchone()
        assert run_row is not None
        assert run_row["state"] == "completed"
        assert run_row["lease"] is None
        assert run_row["committed_lease"] == claimed_b["lease"]

        spans_a = db.execute(
            "SELECT status FROM trace_spans WHERE run = %s AND lease = %s",
            (claimed_b["id"], claimed_a["lease"]),
        ).fetchall()
        assert len(spans_a) == 3  # root A + turn 1 A + late tool A
        assert all(r["status"] == "superseded" for r in spans_a)

        root_b = db.execute(
            "SELECT status, duration_ms FROM trace_spans WHERE run = %s AND span_id = %s",
            (claimed_b["id"], claimed_b["root_span_id"]),
        ).fetchone()
        assert root_b is not None and root_b["status"] == "ok" and root_b["duration_ms"] >= 0
        assert dispatched["id"] == claimed_b["task"]

    # Verify tests/mcp_fixture.py controllable SSE reasoning/content chunks + scripted tool_calls
    transport = httpx.ASGITransport(app=mcp_fixture.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fixture.local") as client:
        await client.post(
            "/fixture/model/state",
            json={
                "reset_counts": True,
                "primary": {
                    "script": [
                        {
                            "stream": True,
                            "reasoning_chunks": ["思考第一段", "思考第二段"],
                            "content_chunks": [""],
                            "tool_calls": [
                                {"id": "call_1", "name": "grep", "args": {"path": "src/a.py", "pattern": "401"}}
                            ],
                            "chunk_delay_ms": 5,
                            "usage": {
                                "prompt_tokens": 100,
                                "completion_tokens": 30,
                                "prompt_tokens_details": {"cached_tokens": 60},
                            },
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["汇总结论"],
                            "content_chunks": ["最终", "答复"],
                        },
                    ]
                },
            },
        )
        llm = AgentOSChatOpenAI.create(
            http=client, base_url="http://fixture.local/v1/primary",
            api_key=None, model_name="glm-primary",
        )
        with bind_attempt_stream_context(AttemptStreamContext()) as first:
            msg1 = await llm.ainvoke("hi")
        assert msg1.additional_kwargs["reasoning_content"] == "思考第一段思考第二段"
        assert msg1.tool_calls[0]["name"] == "grep"
        assert msg1.usage_metadata["input_token_details"]["cache_read"] == 60
        assert isinstance(first.timing.get("first_reasoning_ms"), int)

        msg2 = await llm.ainvoke("next")
        assert msg2.additional_kwargs["reasoning_content"] == "汇总结论"
        assert msg2.content == "最终答复"


@pytest.mark.asyncio
async def test_hierarchical_genai_spans_parallel_subagents_vfs_empty_result_ask_user_and_cooldowns(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    import json
    from pathlib import Path

    import httpx
    import mcp_fixture
    from fastapi.testclient import TestClient

    from agentos.api import create_app
    from agentos.channels import ChannelPoller
    from agentos.runtime import ChatModel, Worker

    log_dir = Path(str(tmp_path)) / "otel-run-logs"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(log_dir))
    cred_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", cred_key)

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    owner_tok, owner_raw = store.login("owner", "pw", None)
    owner = owner_raw | {"admin": True, "plugin_admin": False}

    api_client = TestClient(create_app(store))
    api_client.cookies.set("agentos_session", owner_tok)
    conn_resp = api_client.post(
        "/api/model-connections",
        headers={"x-workspace-request": "1"},
        json={
            "name": "Fixture Primary",
            "base_url": "http://127.0.0.1:5190/v1/primary",
            "model": "glm-primary",
            "api_key": "sk-primaryfixturekey123456",
            "default": True,
        },
    )
    assert conn_resp.status_code == 200
    conn_primary = conn_resp.json()
    conn_sec_resp = api_client.post(
        "/api/model-connections",
        headers={"x-workspace-request": "1"},
        json={
            "name": "Fixture Secondary",
            "base_url": "http://127.0.0.1:5190/v1/fallback",
            "model": "glm-fallback",
            "api_key": "sk-secondaryfixturekey123456",
            "default": False,
        },
    )
    assert conn_sec_resp.status_code == 200
    conn_secondary = conn_sec_resp.json()

    from agentos import runtime as rt_mod
    from agentos import store as store_mod

    read_pr_tool = "read_pr"
    monkeypatch.setattr(store_mod, "TOOL_NAMES", (*store_mod.TOOL_NAMES, read_pr_tool))
    monkeypatch.setitem(rt_mod.TOOL_PARAMS, read_pr_tool, ("repo", "Read pull request summary"))
    plugin_defs: dict[str, dict[str, object]] = {
        read_pr_tool: {
            "description": "Read pull request summary",
            "read_only": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "number": {"type": "integer"},
                    "body": {"type": "string"},
                },
                "required": ["repo", "number"],
            },
        }
    }

    async def _tool_exec(name: str, args: dict[str, object]) -> object:
        assert name == read_pr_tool
        return {"title": "Update documentation", "number": args.get("number")}

    mcp_fixture.reset()
    mcp_fixture.install_default_model_route()
    transport = httpx.ASGITransport(app=mcp_fixture.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:5190") as http:

        spec_agent = store.save_agent(
            owner,
            {
                "name": "SpecReviewer",
                "instructions": "Verify specification details.",
                "tools": [read_pr_tool],
                "model_connection": conn_primary["id"],
                "reasoning_enabled": True,
            },
        )
        sec_agent = store.save_agent(
            owner,
            {
                "name": "SecReviewer",
                "instructions": "Verify security details.",
                "tools": [],
                "model_connection": conn_secondary["id"],
                "reasoning_enabled": True,
            },
        )
        lead_agent = store.save_agent(
            owner,
            {
                "name": "LeadReviewer",
                "instructions": "Coordinate repository review.",
                "tools": [read_pr_tool],
                "model_connection": conn_primary["id"],
                "reasoning_enabled": True,
            },
        )

        # Script multi-turn SSE execution:
        # 1. Lead Turn 1: SSE reasoning with split CJK-adjacent secrets + VFS grep (empty) + MCP read_pr
        # 2. Lead Turn 2: two parallel `task` calls to built-in `general-purpose`
        # 3. Subagent 1 Turn 1: calls MCP read_pr
        # 4. Subagent 2 Turn 1: finishes directly
        # 5. Subagent 1 Turn 2: finishes after read_pr
        # 6. Lead Turn 3: synthesizes final answer
        # 7. Rubric Grader Turn: returns PASS JSON
        await http.post(
            "/fixture/model/state",
            json={
                "reset_counts": True,
                "primary": {
                    "script": [
                        {
                            "stream": True,
                            "reasoning_chunks": [
                                "核查前缀中文ghp_",
                                "splitsecret123456后缀中文\nBearer gho_",
                                "adjtoken789012紧邻汉字\nCookie: sess=",
                                "tok999; theme=light\n中文正常保留",
                            ],
                            "content_chunks": [""],
                            "tool_calls": [
                                {
                                    "id": "call_grep_1",
                                    "name": "grep",
                                    "args": {"path": "src/auth.py", "pattern": "401"},
                                },
                                {
                                    "id": "call_mcp_1",
                                    "name": read_pr_tool,
                                    "args": {
                                        "repo": "demo/billing",
                                        "number": 18,
                                        "body": "密钥sk-livekey987654321结束",
                                    },
                                },
                            ],
                            "chunk_delay_ms": 5,
                            "usage": {
                                "prompt_tokens": 180,
                                "completion_tokens": 45,
                                "prompt_tokens_details": {"cached_tokens": 90},
                            },
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["并行派发两个子代理"],
                            "content_chunks": [""],
                            "tool_calls": [
                                {
                                    "id": "call_sub_spec",
                                    "name": "task",
                                    "args": {
                                        "description": "Check PR 18 spec",
                                        "subagent_type": "general-purpose",
                                    },
                                },
                                {
                                    "id": "call_sub_sec",
                                    "name": "task",
                                    "args": {
                                        "description": "Check PR 18 security",
                                        "subagent_type": "general-purpose",
                                    },
                                },
                            ],
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["子代理一读取PR"],
                            "content_chunks": [""],
                            "tool_calls": [
                                {
                                    "id": "call_sub_mcp",
                                    "name": read_pr_tool,
                                    "args": {"repo": "demo/billing", "number": 18},
                                }
                            ],
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["子代理二完成安全检查"],
                            "content_chunks": ["Security check passed."],
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["子代理一汇总PR结果"],
                            "content_chunks": ["Spec check passed for Update documentation."],
                        },
                        {
                            "stream": True,
                            "reasoning_chunks": ["主代理汇总最终报告"],
                            "content_chunks": ["Complete review: Update documentation verified."],
                        },
                        {
                            "stream": False,
                            "reply": json.dumps(
                                {"passed": True, "feedback": "All evidence verified."}
                            ),
                        },
                    ]
                },
            },
        )

        task = store.enqueue(
            owner,
            "Inspect authentication error handling and summarize repository findings.\n/verify Check evidence completeness",
            "req-obs-tree-1",
            agent=lead_agent["id"],
        )
        worker = Worker(store, ChatModel(http, plugin_defs), _tool_exec)
        assert await worker.once() is True

        with store.connection() as db:
            t_row = db.execute("SELECT status FROM tasks WHERE id = %s", (task["id"],)).fetchone()
            assert t_row is not None and t_row["status"] == "completed"
            spans = [
                dict(r)
                for r in db.execute(
                    """SELECT s.*, p.prior_message_count, p.input_delta, p.reasoning_content,
                              p.content, p.tool_args, p.tool_result
                       FROM trace_spans s
                       LEFT JOIN trace_payloads p ON p.created = s.created AND p.span_id = s.span_id
                       WHERE s.task = %s
                       ORDER BY s.started_at ASC, s.span_id ASC""",
                    (task["id"],),
                ).fetchall()
            ]

        assert len(spans) >= 10
        trace_ids = {s["trace_id"] for s in spans}
        assert len(trace_ids) == 1  # Single stable W3C trace_id across the entire Run!
        by_id = {s["span_id"]: s for s in spans}

        root_spans = [s for s in spans if s["parent_span_id"] is None]
        assert len(root_spans) == 1
        root_sp = root_spans[0]
        assert root_sp["operation"] == "invoke_agent" and root_sp["stage"] == "run"
        assert root_sp["status"] == "ok"

        # Virtual-FS grep span recorded sanitized path, pattern, and empty_result: True without polluting business receipts
        grep_spans = [s for s in spans if s["operation"] == "execute_tool" and s["name"] == "grep"]
        assert len(grep_spans) == 1
        g_attrs = grep_spans[0]["attributes"]
        assert g_attrs["agentos.vfs.path"] == "src/auth.py"
        assert g_attrs["agentos.vfs.pattern"] == "401"
        assert g_attrs["agentos.vfs.empty_result"] is True
        assert store.task_business_receipts(task["id"]) != []
        assert all(r["tool"] != "grep" for r in store.task_business_receipts(task["id"]))

        # Parallel SubAgent invoke_agent subtrees strictly isolate their own chat & tool spans
        sub_invokes = [
            s for s in spans if s["operation"] == "invoke_agent" and s["stage"].startswith("sub:")
        ]
        assert len(sub_invokes) == 2
        for sub_sp in sub_invokes:
            parent_task_tool = by_id[sub_sp["parent_span_id"]]
            assert parent_task_tool["operation"] == "execute_tool"
            assert parent_task_tool["name"] == "task"
            sub_children = [s for s in spans if s["parent_span_id"] == sub_sp["span_id"]]
            assert sub_children and all(c["operation"] == "chat" for c in sub_children)
            for sc in sub_children:
                assert sc["stage"] == sub_sp["stage"]

        # Rubric grader chat span attaches to root span
        grader_spans = [s for s in spans if s["operation"] == "chat" and s["stage"] == "grader"]
        assert len(grader_spans) >= 1
        assert grader_spans[0]["parent_span_id"] == root_sp["span_id"]

        # Incremental input_delta on Turn 2 excludes Turn 1's initial system+user messages
        main_chats = [s for s in spans if s["operation"] == "chat" and s["stage"] == "agent"]
        assert len(main_chats) == 3
        assert main_chats[0]["prior_message_count"] == 0
        assert main_chats[1]["prior_message_count"] > 0
        assert len(main_chats[1]["input_delta"]) < main_chats[1]["prior_message_count"] + len(
            main_chats[1]["input_delta"]
        )
        assert main_chats[0]["attributes"]["gen_ai.usage.input_tokens"] == 180
        assert main_chats[0]["attributes"]["gen_ai.usage.cache_read_input_tokens"] == 90
        assert isinstance(main_chats[0]["attributes"]["agentos.timing.first_data_ms"], int)

        # Zero leaked secrets across DB spans/payloads and OTLP JSONL files
        dumped_db = json.dumps(spans, ensure_ascii=False, default=str)
        for sec in (
            "splitsecret123456",
            "adjtoken789012",
            "tok999",
            "livekey987654321",
            "primaryfixturekey123456",
            cred_key,
        ):
            assert sec not in dumped_db
        for keep_cjk in ("核查前缀中文", "后缀中文", "紧邻汉字", "中文正常保留"):
            assert keep_cjk in (main_chats[0]["reasoning_content"] or "")

        # Test ask_user -> `execute_tool` span status == 'interrupted' and root span status == 'interrupted'
        await http.post(
            "/fixture/model/state",
            json={
                "primary": {
                    "script": [
                        {
                            "stream": True,
                            "reasoning_chunks": ["需要向用户确认环境"],
                            "content_chunks": [""],
                            "tool_calls": [
                                {
                                    "id": "call_ask_1",
                                    "name": "ask_user",
                                    "args": {"text": "Which environment should I inspect?"},
                                }
                            ],
                        }
                    ]
                }
            },
        )
        wait_task = store.enqueue(owner, "Check deployment", "req-obs-ask-1", agent=spec_agent["id"])
        assert await worker.once() is True
        with store.connection() as db:
            ask_spans = [
                dict(r)
                for r in db.execute(
                    "SELECT operation, stage, name, status FROM trace_spans WHERE task = %s",
                    (wait_task["id"],),
                ).fetchall()
            ]
        assert any(
            s["operation"] == "execute_tool" and s["name"] == "ask_user" and s["status"] == "interrupted"
            for s in ask_spans
        )
        assert any(
            s["operation"] == "invoke_agent" and s["stage"] == "run" and s["status"] == "interrupted"
            for s in ask_spans
        )

        # Test quota 429 cooldown populates non-sensitive workspace/connection metadata on model_cooldowns
        await http.post(
            "/fixture/model/state",
            json={
                "primary": {
                    "script": [
                        {
                            "status": 402,
                            "body": {"error": {"message": "insufficient balance"}},
                        }
                    ]
                }
            },
        )
        fail_task = store.enqueue(owner, "Trigger quota", "req-obs-cool-1", agent=spec_agent["id"])
        assert await worker.once() is True
        with store.connection() as db:
            ft_row = db.execute("SELECT status FROM tasks WHERE id = %s", (fail_task["id"],)).fetchone()
            assert ft_row is not None and ft_row["status"] == "failed"
            cd_rows = [
                dict(r)
                for r in db.execute(
                    "SELECT ws, revision, connection_id, connection_name, model, reason FROM model_cooldowns"
                ).fetchall()
            ]
        assert len(cd_rows) == 1
        assert cd_rows[0]["ws"] == "workspace"
        assert cd_rows[0]["connection_id"] == conn_primary["id"]
        assert cd_rows[0]["connection_name"] == "Fixture Primary"
        assert cd_rows[0]["model"] == "glm-primary"
        assert cd_rows[0]["reason"] == "model_quota_credit"

        # Test Channel poll 401 records operational OTLP log without leaking PAT
        monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5190")
        from agentos.crypto import cipher as fernet_cipher

        with store.connection(True) as db:
            db.execute(
                """INSERT INTO event_channels (
                       id, ws, provider, name, agent_id, trigger_handle, events, repositories,
                       secret, secret_revision, interval_seconds, enabled, next_due, created
                   ) VALUES ('ch_obs', 'workspace', 'github', 'ObsChannel', %s, 'agent', '["pr_mention"]'::jsonb,
                             '["demo/billing"]'::jsonb, %s, 'rev1', 60, TRUE, 0, 1700000000.0)""",
                (sec_agent["id"], fernet_cipher().encrypt(b"ghp_channelpatsecret9999")),
            )
        await http.post("/fixture/channel/state", json={"force_status": 401})
        poller = ChannelPoller(store, http)
        assert await poller.once() is True
        all_logs_raw = "\n".join(
            p.read_text(encoding="utf-8")
            for p in log_dir.glob("logs.jsonl*")
            if not p.name.endswith(".lock")
        )
        assert "agentos.channel.error" in all_logs_raw
        assert "channelpatsecret9999" not in all_logs_raw


@pytest.mark.asyncio
async def test_schema_isolated_live_websocket_streaming_revocation_logout_and_takeover_purge(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn_factory: object,
) -> None:
    import asyncio
    from collections.abc import Callable
    from pathlib import Path

    import httpx
    import mcp_fixture
    from fastapi.testclient import TestClient

    from agentos.api import create_app
    from agentos.runtime import ChatModel, Worker
    from agentos.workspace_events import ClientSubscription, WorkspaceEvents

    make_dsn: Callable[[], str] = pg_dsn_factory  # type: ignore[assignment]
    dsn_a = make_dsn()
    dsn_b = make_dsn()

    cred_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", cred_key)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", "http://127.0.0.1:5190")

    cmap_path = Path(str(tmp_path)) / "channel-map.yaml"
    cmap_path.write_text(
        "users:\n"
        "  owner: gh-owner\n"
        "  alice: gh-alice\n"
        "  bob: gh-bob\n"
        "repositories:\n"
        "  demo/billing:\n"
        "    developers: [alice, bob]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap_path))

    store_a = Store(Settings(database=dsn_a, password="pw"))
    store_a.initialize()
    store_a.add_member("alice", "pw-alice")
    store_a.add_member("bob", "pw-bob")

    store_b = Store(Settings(database=dsn_b, password="pw"))
    store_b.initialize()

    # 1. Cross-schema isolation: encrypted frame from schema A MUST be rejected by schema B
    key_a = store_a.observability_fernet_key()
    key_b = store_b.observability_fernet_key()
    assert key_a is not None and key_b is not None and key_a != key_b

    events_b = WorkspaceEvents(store_b)
    b_tok, b_user = store_b.login("owner", "pw", None)
    sub_b = ClientSubscription(
        token_digest=store_b.digest(b_tok),
        ws=str(b_user["ws"]),
        want_live_trace=True,
    )
    events_b.clients.add(sub_b)
    from agentos.telemetry import encrypt_live_frame

    forged_or_cross_token = encrypt_live_frame(
        key_a,
        {
            "schema": store_a.db.schema,
            "kind": "reasoning_delta",
            "ws": "workspace",
            "task": "t1",
            "thread_id": "th1",
            "run": "r1",
            "trace_id": "a" * 32,
            "attempt": 1,
            "lease": "l1",
            "seq": 1,
            "delta": "cross-schema secret reasoning",
        },
    )
    await events_b.handle_raw_notification(forged_or_cross_token)
    assert sub_b.live_queue.empty()

    # 2. Live PostgreSQL LISTEN/NOTIFY over FastAPI WebSocket `/api/events?live_trace=1` with >12 KB CJK burst,
    # zero per-chunk DB writes mid-stream, invitation access control, and `/api/threads/{thread}/traces`
    owner_tok, owner_user = store_a.login("owner", "pw", None)
    alice_tok, _alice_user = store_a.login("alice", "pw-alice", None)
    bob_tok, _bob_user = store_a.login("bob", "pw-bob", None)

    ordinary_task = store_a.enqueue(owner_user, "Stream 12KB CJK reasoning", "req-live-cjk-1")
    store_a.invite(owner_user, ordinary_task["thread_id"], "alice")  # bob stays uninvited!

    mid_stream_gate = asyncio.Event()
    release_stream_gate = asyncio.Event()
    mid_stream_chat_span_count: list[int] = []

    mcp_fixture.reset()
    mcp_fixture.install_default_model_route()

    # Custom streaming transport that pauses mid-SSE so we can verify 0 chat rows in trace_spans!
    cjk_chunk = "推理核查虚拟盘路径与缓存命中率指标分析。" * 30  # ~1.6 KB UTF-8 per chunk * 9 = ~14.5 KB

    async def _gated_model_handler(request: httpx.Request) -> httpx.Response:
        class _GatedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"id":"cmpl-1","object":"chat.completion.chunk","model":"glm-5.4","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}\n\n'
                for i in range(9):
                    payload = {
                        "id": "cmpl-1",
                        "object": "chat.completion.chunk",
                        "model": "glm-5.4",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"reasoning_content": f"[{i}]{cjk_chunk}"},
                                "finish_reason": None,
                            }
                        ],
                    }
                    import json as _json

                    yield f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n".encode()
                    if i == 4:
                        mid_stream_gate.set()
                        await release_stream_gate.wait()
                done_chunk = {
                    "id": "cmpl-1",
                    "object": "chat.completion.chunk",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "Final streamed answer."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                }
                import json as _json

                yield f"data: {_json.dumps(done_chunk, ensure_ascii=False)}\n\n".encode()
                yield b"data: [DONE]\n\n"

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_GatedStream(),
        )

    app_a = create_app(store_a)
    with (
        TestClient(app_a, headers={"X-Workspace-Request": "1"}) as api_a,
        api_a.websocket_connect(
            "/api/events?live_trace=1",
            headers={"Origin": "http://testserver", "Cookie": f"agentos_session={owner_tok}"},
        ) as ws_owner,
        api_a.websocket_connect(
            "/api/events?live_trace=1",
            headers={"Origin": "http://testserver", "Cookie": f"agentos_session={alice_tok}"},
        ) as ws_alice,
        api_a.websocket_connect(
            "/api/events?live_trace=1",
            headers={"Origin": "http://testserver", "Cookie": f"agentos_session={bob_tok}"},
        ) as ws_bob,
    ):
        # Initial revision message on each socket
        assert "revision" in ws_owner.receive_json()
        assert "revision" in ws_alice.receive_json()
        assert "revision" in ws_bob.receive_json()

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_gated_model_handler),
            base_url="https://api.z.ai/api/coding/paas/v4",
        ) as gated_http:
            worker = Worker(store_a, ChatModel(gated_http), None)
            run_task = asyncio.create_task(worker.once())
            await asyncio.wait_for(mid_stream_gate.wait(), timeout=5.0)
            await asyncio.sleep(0.25)  # allow throttled pg_notify frames to flush

            # Mid-stream: ZERO `chat` spans written to trace_spans yet!
            with store_a.connection() as db:
                cnt_row = db.execute(
                    "SELECT COUNT(*) AS c FROM trace_spans WHERE task = %s AND operation = 'chat'",
                    (ordinary_task["id"],),
                ).fetchone()
                assert cnt_row is not None
                mid_stream_chat_span_count.append(int(cnt_row["c"]))

            release_stream_gate.set()
            assert await asyncio.wait_for(run_task, timeout=5.0) is True

        await asyncio.sleep(0.25)
        assert mid_stream_chat_span_count == [0]

        # Drain live_trace frames received by owner and alice
        def _drain_live(sock: object, expected_run_end: bool = True) -> list[dict[str, object]]:
            collected: list[dict[str, object]] = []
            for _ in range(40):
                msg = sock.receive_json()  # type: ignore[attr-defined]
                if "live_trace" in msg:
                    lf = msg["live_trace"]
                    collected.append(lf)
                    if expected_run_end and lf.get("kind") == "run_end":
                        break
            return collected

        owner_frames = await asyncio.to_thread(_drain_live, ws_owner)
        alice_frames = await asyncio.to_thread(_drain_live, ws_alice)

        owner_reasoning = "".join(
            str(f.get("delta") or "")
            for f in owner_frames
            if f.get("kind") == "reasoning_delta"
        )
        alice_reasoning = "".join(
            str(f.get("delta") or "")
            for f in alice_frames
            if f.get("kind") == "reasoning_delta"
        )
        assert len(owner_reasoning.encode("utf-8")) > 12_000
        assert owner_reasoning == alice_reasoning
        assert "[0]" in owner_reasoning and "[8]" in owner_reasoning

        # Uninvited bob returns 404 on GET /api/threads/{thread}/traces, while owner & alice get 200
        bob_tr = api_a.get(
            f"/api/threads/{ordinary_task['thread_id']}/traces",
            headers={"Cookie": f"agentos_session={bob_tok}"},
        )
        assert bob_tr.status_code == 404

        alice_tr = api_a.get(
            f"/api/threads/{ordinary_task['thread_id']}/traces",
            headers={"Cookie": f"agentos_session={alice_tok}"},
        )
        assert alice_tr.status_code == 200
        tr_body = alice_tr.json()
        assert tr_body["thread_id"] == ordinary_task["thread_id"]
        assert len(tr_body["runs"]) == 1
        cur_att = tr_body["runs"][0]["current_attempt"]
        assert cur_att["attempt"] == 1
        assert any(s["operation"] == "invoke_agent" and s["status"] == "ok" for s in cur_att["spans"])
        assert any(s["operation"] == "chat" and s["status"] == "ok" for s in cur_att["spans"])

    # 3. Immediate buffered-queue purge on (a) AGENTOS_CHANNEL_MAP revocation, (b) logout, and (c) lease takeover!
    from agentos.channels import ensure_channel_thread, load_channel_map

    with store_a.connection(True) as db:
        ch_task_id, _ = ensure_channel_thread(
            db,
            store_a,
            ws="workspace",
            repo="demo/billing",
            item={
                "number": 42,
                "title": "Billing PR 42",
                "body": "Initial PR",
                "user": {"login": "gh-alice"},
                "created_at": "2026-12-16T00:00:00Z",
                "html_url": "https://github.com/demo/billing/pull/42",
                "pull_request": {"url": "https://api.github.com/repos/demo/billing/pulls/42"},
            },
            snap=load_channel_map(),
            agent_id="general",
        )
        store_a.enqueue_channel_run(
            db,
            ws="workspace",
            task_id=ch_task_id,
            author_id="owner",
            request_id="req-ch-42-1",
            prompt="Check race conditions on PR 42",
        )

    claimed_ch_a = store_a.claim()
    assert claimed_ch_a is not None

    events_a = WorkspaceEvents(store_a)
    sub_owner = ClientSubscription(
        token_digest=store_a.digest(owner_tok), ws="workspace", want_live_trace=True
    )
    sub_alice = ClientSubscription(
        token_digest=store_a.digest(alice_tok), ws="workspace", want_live_trace=True
    )
    sub_bob = ClientSubscription(
        token_digest=store_a.digest(bob_tok), ws="workspace", want_live_trace=True
    )
    events_a.clients.update({sub_owner, sub_alice, sub_bob})

    # Buffer 3 Attempt-1 frames into all 3 subscribers' queues BEFORE reading/sending!
    for seq_i in (1, 2, 3):
        tok_f = encrypt_live_frame(
            key_a,
            {
                "schema": store_a.db.schema,
                "kind": "reasoning_delta",
                "ws": "workspace",
                "task": claimed_ch_a["task"],
                "thread_id": claimed_ch_a["thread_id"],
                "run": claimed_ch_a["id"],
                "trace_id": claimed_ch_a["trace_id"],
                "attempt": 1,
                "lease": claimed_ch_a["lease"],
                "seq": seq_i,
                "delta": f"buffered-chunk-{seq_i}",
            },
        )
        await events_a.handle_raw_notification(tok_f)
    assert sub_bob.live_queue.qsize() == 3
    assert sub_alice.live_queue.qsize() == 3

    # (a) Revoke bob from demo/billing in channel-map.yaml BEFORE sub_bob dequeues -> 0 frames delivered & queue purged!
    cmap_path.write_text(
        "users:\n"
        "  owner: gh-owner\n"
        "  alice: gh-alice\n"
        "  bob: gh-bob\n"
        "repositories:\n"
        "  demo/billing:\n"
        "    developers: [alice]\n",
        encoding="utf-8",
    )
    bob_next = await events_a.dequeue_authorized_live_frame(sub_bob)
    assert bob_next == ("purged", None)
    assert sub_bob.live_queue.empty()

    # (b) Log out alice BEFORE sub_alice dequeues -> session_invalid, 0 frames delivered, queue cleared!
    store_a.logout(alice_tok)
    alice_next = await events_a.dequeue_authorized_live_frame(sub_alice)
    assert alice_next == ("close_1008", None)
    assert sub_alice.live_queue.empty()

    # Meanwhile owner is still valid and authorized -> receives Attempt 1 frame 1 while lease A is active
    owner_f1_status, owner_f1 = await events_a.dequeue_authorized_live_frame(sub_owner)
    assert owner_f1_status == "deliver" and owner_f1 is not None and owner_f1["delta"] == "buffered-chunk-1"
    assert sub_owner.live_queue.qsize() == 2  # frames 2 and 3 of Attempt 1 still buffered in slow client!

    # (c) Expire Worker A's lease and let Worker B reclaim as Attempt 2!
    store_a.record_trace_span(
        claimed_ch_a,
        span_id=new_span_id(),
        parent_span_id=claimed_ch_a["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat attempt 1",
        status="ok",
        started_at=1700000300.0,
        ended_at=1700000301.0,
    )
    with store_a.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (claimed_ch_a["id"],))
    claimed_ch_b = store_a.claim()
    assert claimed_ch_b is not None and claimed_ch_b["attempts"] == 2

    # Attempt-2 reset arrives while slow client sub_owner STILL had buffered-chunk-2 and buffered-chunk-3!
    reset_tok = encrypt_live_frame(
        key_a,
        {
            "schema": store_a.db.schema,
            "kind": "attempt_reset",
            "ws": "workspace",
            "task": claimed_ch_b["task"],
            "thread_id": claimed_ch_b["thread_id"],
            "run": claimed_ch_b["id"],
            "trace_id": claimed_ch_b["trace_id"],
            "attempt": 2,
            "lease": claimed_ch_b["lease"],
            "seq": 1,
        },
    )
    await events_a.handle_raw_notification(reset_tok)

    # Late frame from Worker A arriving AFTER takeover is also queued to test dequeue-time lease fencing!
    late_a_tok = encrypt_live_frame(
        key_a,
        {
            "schema": store_a.db.schema,
            "kind": "reasoning_delta",
            "ws": "workspace",
            "task": claimed_ch_a["task"],
            "thread_id": claimed_ch_a["thread_id"],
            "run": claimed_ch_a["id"],
            "trace_id": claimed_ch_a["trace_id"],
            "attempt": 1,
            "lease": claimed_ch_a["lease"],
            "seq": 99,
            "delta": "STALE-WORKER-A-TEXT",
        },
    )
    await events_a.handle_raw_notification(late_a_tok)

    b_tok_frame = encrypt_live_frame(
        key_a,
        {
            "schema": store_a.db.schema,
            "kind": "reasoning_delta",
            "ws": "workspace",
            "task": claimed_ch_b["task"],
            "thread_id": claimed_ch_b["thread_id"],
            "run": claimed_ch_b["id"],
            "trace_id": claimed_ch_b["trace_id"],
            "attempt": 2,
            "lease": claimed_ch_b["lease"],
            "seq": 2,
            "delta": "FRESH-WORKER-B-TEXT",
        },
    )
    await events_a.handle_raw_notification(b_tok_frame)

    delivered_after_takeover: list[dict[str, object]] = []
    while not sub_owner.live_queue.empty():
        st_code, payload_f = await events_a.dequeue_authorized_live_frame(sub_owner)
        if st_code == "deliver" and payload_f is not None:
            delivered_after_takeover.append(payload_f)

    assert [f["kind"] for f in delivered_after_takeover] == ["attempt_reset", "reasoning_delta"]
    assert delivered_after_takeover[1]["delta"] == "FRESH-WORKER-B-TEXT"
    assert all(
        f.get("delta") not in ("buffered-chunk-2", "buffered-chunk-3", "STALE-WORKER-A-TEXT")
        for f in delivered_after_takeover
    )

    # Finish Attempt 2 and verify GET /api/threads/{thread}/traces returns Attempt 2 as current_attempt + Attempt 1 in superseded_attempts
    store_a.record_trace_span(
        claimed_ch_b,
        span_id=new_span_id(),
        parent_span_id=claimed_ch_b["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat attempt 2",
        status="ok",
        started_at=1700000305.0,
        ended_at=1700000306.0,
    )
    store_a.finish(claimed_ch_b, "completed", "Resolved by Worker B")
    traces_res = store_a.thread_traces(owner_user | {"admin": True}, claimed_ch_b["thread_id"])
    target_run_tr = next(r for r in traces_res["runs"] if r["run_id"] == claimed_ch_b["id"])
    assert target_run_tr["current_attempt"]["attempt"] == 2
    assert any(
        s["operation"] == "invoke_agent" and s["stage"] == "run" and s["status"] == "ok"
        for s in target_run_tr["current_attempt"]["spans"]
    )
    assert len(target_run_tr["superseded_attempts"]) == 1
    assert target_run_tr["superseded_attempts"][0]["attempt"] == 1
    assert all(s["status"] == "superseded" for s in target_run_tr["superseded_attempts"][0]["spans"])


@pytest.mark.asyncio
async def test_worker_heartbeats_observability_privacy_gauges_and_negotiated_metrics(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    import asyncio
    import time
    from pathlib import Path

    from fastapi.testclient import TestClient

    from agentos import model_recovery
    from agentos.api import create_app
    from agentos.crypto import cipher as fernet_cipher
    from agentos.runtime import WorkerHeartbeatDaemon

    cred_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", cred_key)
    monkeypatch.setenv("AGENTOS_METRICS_TOKEN", "obs-metrics-scrape-token-123")

    cmap_path = Path(str(tmp_path)) / "obs-channels.yaml"
    cmap_path.write_text(
        "users:\n"
        "  owner: gh-owner\n"
        "  alice: gh-alice\n"
        "  bob: gh-bob\n"
        "repositories:\n"
        "  demo/billing:\n"
        "    developers: [alice, bob]\n"
        "  demo/secret-repo:\n"
        "    developers: [alice]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap_path))

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    store.add_member("alice", "pw-alice")
    store.add_member("bob", "pw-bob")

    owner_tok, owner_raw = store.login("owner", "pw", None)
    alice_tok, _alice_raw = store.login("alice", "pw-alice", None)
    bob_tok, bob_raw = store.login("bob", "pw-bob", None)
    owner = owner_raw | {"admin": True, "plugin_admin": False}

    app = create_app(store)
    with TestClient(app, headers={"X-Workspace-Request": "1"}) as client:
        # Empty queue baseline on GET /metrics
        m_empty = client.get(
            "/metrics",
            headers={"Authorization": "Bearer obs-metrics-scrape-token-123"},
        )
        assert m_empty.status_code == 200
        assert "agentos_runs_queued 0" in m_empty.text
        assert "agentos_queue_oldest_age_seconds 0" in m_empty.text

        # 1. Historical answered waiting run on a completed thread vs live waiting task
        t_hist = store.enqueue(owner, "Historical wait thread", "req-hist-w1")
        r_hist_1 = store.claim()
        assert r_hist_1 is not None
        store.finish(r_hist_1, "waiting", "Need input?")
        with store.connection() as db:
            q_row = db.execute("SELECT question_id FROM tasks WHERE id = %s", (t_hist["id"],)).fetchone()
            assert q_row is not None
        store.enqueue(
            owner,
            "Here is input",
            "req-hist-w2",
            thread=t_hist["thread_id"],
            question=str(q_row["question_id"]),
        )
        r_hist_2 = store.claim()
        assert r_hist_2 is not None
        store.finish(r_hist_2, "completed", "All done")
        # Confirm historical runs.state == 'waiting' still exists while task is completed
        with store.connection() as db:
            hist_w_cnt = db.execute(
                "SELECT COUNT(*) AS c FROM runs WHERE task = %s AND state = 'waiting'",
                (t_hist["id"],),
            ).fetchone()
            assert hist_w_cnt is not None and int(hist_w_cnt["c"]) == 1

        # Create 1 genuinely waiting task
        store.enqueue(owner, "Live waiting thread", "req-live-w1")
        r_live_w = store.claim()
        assert r_live_w is not None
        store.finish(r_live_w, "waiting", "Still waiting?")

        # 2. Old completed thread (created 600s ago) gets a newly queued reply (queued 5s ago)
        now_ts = time.time()
        with store.connection(True) as db:
            db.execute("UPDATE tasks SET created = %s WHERE id = %s", (now_ts - 600.0, t_hist["id"]))
        store.enqueue(owner, "Follow-up on 10m old thread", "req-followup-q1", thread=t_hist["thread_id"])
        with store.connection(True) as db:
            db.execute(
                "UPDATE runs SET queued_at = %s WHERE request_id = 'req-followup-q1'",
                (now_ts - 5.0,),
            )

        # 3. Cooldowns: quoted/backslash connection edited to newer revision, env default, and ws_other
        conn_create = client.post(
            "/api/model-connections",
            headers={"Cookie": f"agentos_session={owner_tok}"},
            json={
                "name": 'Primary "Quoted" \\ Conn',
                "base_url": "http://127.0.0.1:5190/v1/primary",
                "model": "glm-primary",
                "api_key": "sk-quotedsecretkey123456",
            },
        )
        assert conn_create.status_code == 200
        conn_q = conn_create.json()
        with store.connection() as db:
            rev_row = db.execute(
                "SELECT current_revision FROM model_connections WHERE id = %s", (conn_q["id"],)
            ).fetchone()
            assert rev_row is not None
            orig_rev = int(rev_row["current_revision"])

        import httpx

        quota_resp = httpx.Response(
            402,
            json={"error": {"message": "insufficient credit"}},
            request=httpx.Request("POST", "http://127.0.0.1:5190/v1/primary/chat/completions"),
        )
        quota_exc = httpx.HTTPStatusError("402", request=quota_resp.request, response=quota_resp)
        run_primary_meta = {
            "ws": "workspace",
            "revision": orig_rev,
            "connection_id": conn_q["id"],
            "connection_name": 'Primary "Quoted" \\ Conn',
            "model": "glm-primary",
        }
        scope_primary = model_recovery.binding_scope(
            run_primary_meta, "http://127.0.0.1:5190/v1/primary", "sk-quotedsecretkey123456"
        )
        model_recovery.open_cooldown(store, scope_primary, quota_exc, run=run_primary_meta)

        # Edit connection name to create a newer revision -> cooldown keeps original revision's snapshot name!
        conn_edit = client.put(
            f"/api/model-connections/{conn_q['id']}",
            headers={"Cookie": f"agentos_session={owner_tok}"},
            json={
                "name": "Renamed Primary v2",
                "base_url": "http://127.0.0.1:5190/v1/primary",
                "model": "glm-primary-v2",
            },
        )
        assert conn_edit.status_code == 200

        # Environment default cooldown + second workspace cooldown
        run_env_meta = {"ws": "workspace", "revision": None, "model": "glm-env-default"}
        scope_env = model_recovery.binding_scope(run_env_meta, "https://env.example/v1", "env-k")
        model_recovery.open_cooldown(store, scope_env, quota_exc, run=run_env_meta)

        with store.connection(True) as db:
            db.execute("INSERT INTO workspaces (id) VALUES ('ws_other')")
            db.execute(
                "INSERT INTO users (id, ws, username, password) VALUES ('u_other', 'ws_other', 'other_u', 'pw')"
            )
            db.execute("INSERT INTO routers (id, ws, owner) VALUES ('r_other', 'ws_other', 'u_other')")
            db.execute(
                "INSERT INTO agents (id, ws, owner, display_name) VALUES ('ag_other', 'ws_other', 'u_other', 'OtherAg')"
            )
            db.execute(
                "INSERT INTO versions (agent, version, name, instructions, tools, model) "
                "VALUES ('ag_other', 1, 'OtherAg', 'Help.', '[]'::jsonb, 'glm')"
            )
            db.execute(
                "INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, created) "
                "VALUES ('t_other', 'th_other', 'r_other', 'ws_other', 'u_other', 'ag_other', 1, 'glm', 'OtherT', 'running', %s)",
                (now_ts,),
            )
            db.execute(
                "INSERT INTO runs (id, task, ws, author, request_id, input, state, lease, lease_until, trace_id, queued_at) "
                "VALUES ('run_ws_other_secret', 't_other', 'ws_other', 'u_other', 'req_o1', 'hi', 'running', 'lo1', %s, %s, %s)",
                (now_ts + 120.0, "b" * 32, now_ts),
            )
            # Two channels: demo/billing (visible to bob) and demo/secret-repo (hidden from bob)
            for ch_id, ch_name, repo_name in (
                ("ch_1", "BillingChannel", "demo/billing"),
                ("ch_2", "SecretChannel", "demo/secret-repo"),
            ):
                db.execute(
                    """INSERT INTO event_channels (
                           id, ws, provider, name, agent_id, trigger_handle, events, repositories,
                           secret, secret_revision, interval_seconds, enabled, next_due, last_sync, created
                       ) VALUES (%s, 'workspace', 'github', %s, 'general', 'agent', '["pr_mention"]'::jsonb,
                                 %s::jsonb, %s, 'rev1', 60, TRUE, %s, %s, %s)""",
                    (
                        ch_id,
                        ch_name,
                        f'["{repo_name}"]',
                        fernet_cipher().encrypt(b"ghp_chpat_hidden_123456"),
                        now_ts + 60.0,
                        now_ts - 12.0,
                        now_ts - 100.0,
                    ),
                )

        run_other_meta = {"ws": "ws_other", "revision": None, "model": "glm-other-ws"}
        scope_other = model_recovery.binding_scope(run_other_meta, "https://o.example/v1", "ok")
        model_recovery.open_cooldown(store, scope_other, quota_exc, run=run_other_meta)

        # 4. Bob creates a private ordinary task (uninvited owner!) + WorkerHeartbeatDaemon lifecycle + dead stale rows
        bob_private_task = store.enqueue(bob_raw, "Bob private salary review", "req-bob-priv-1")
        with store.connection(True) as db:
            bob_run_row = db.execute(
                "SELECT id FROM runs WHERE task = %s", (bob_private_task["id"],)
            ).fetchone()
            assert bob_run_row is not None
            bob_run_id = str(bob_run_row["id"])
            db.execute(
                "UPDATE runs SET state = 'running', lease = 'l_bob', lease_until = %s WHERE id = %s",
                (now_ts + 120.0, bob_run_id),
            )
            db.execute("UPDATE tasks SET status = 'running' WHERE id = %s", (bob_private_task["id"],))
            # Seed 1 stale worker (60s old) and 1 dead worker (25h = 90000s old), plus 1 worker running ws_other's run
            db.execute(
                """INSERT INTO worker_heartbeats (
                       worker_id, instance, hostname, pid, managed, state, active_run, started_at, last_seen
                   ) VALUES
                   ('crashed-60s', 'i1', 'host-a', 1111, FALSE, 'busy', NULL, %s, %s),
                   ('dead-25h', 'i2', 'host-b', 2222, FALSE, 'idle', NULL, %s, %s),
                   ('other-ws-worker', 'i3', 'host-c', 3333, TRUE, 'busy', 'run_ws_other_secret', %s, %s)""",
                (
                    now_ts - 120.0,
                    now_ts - 60.0,
                    now_ts - 95000.0,
                    now_ts - 90000.0,
                    now_ts - 30.0,
                    now_ts,
                ),
            )

        stop_ev = asyncio.Event()
        hb_daemon = WorkerHeartbeatDaemon(
            store,
            worker_id="vm-a",
            instance="inst-live-1",
            managed=True,
            interval_seconds=0.2,
        )
        hb_task = asyncio.create_task(hb_daemon.serve(stop_ev))
        await asyncio.sleep(0.05)
        await asyncio.to_thread(hb_daemon.set_busy, bob_run_id)

        # Trigger housekeeping -> prunes 25h dead worker while keeping 60s stale worker
        hk = store.run_observability_housekeeping(now=now_ts)
        assert hk["pruned_heartbeats"] == 1

        # Inspect GET /api/observability as uninvited owner (admin=true) and as bob (admin=false)!
        obs_owner_before = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={owner_tok}"}
        )
        assert obs_owner_before.status_code == 200
        data_owner_1 = obs_owner_before.json()
        assert data_owner_1["queue"]["waiting_tasks"] == 1  # ONLY t_live_wait, NOT t_hist!
        assert data_owner_1["queue"]["queued"] == 1
        assert 4.0 <= data_owner_1["queue"]["oldest_queued_seconds"] <= 15.0  # ~5s, NOT 600s!
        # Cooldowns scoped to `workspace` only (no `ws_other`, no API keys!)
        cd_names = {(c["connection_name"], c["model"]) for c in data_owner_1["cooldowns"]}
        assert ('Primary "Quoted" \\ Conn', "glm-primary") in cd_names
        assert ("Environment default", "glm-env-default") in cd_names
        assert all(c["model"] != "glm-other-ws" for c in data_owner_1["cooldowns"])
        assert "quotedsecretkey123456" not in obs_owner_before.text
        assert "chpat_hidden_123456" not in obs_owner_before.text

        # Privacy check BEFORE invitation: NEITHER uninvited owner (admin=true) NOR bob (admin=false) sees bob_run_id or run_ws_other_secret!
        w_by_id_owner1 = {w["worker_id"]: w for w in data_owner_1["workers"]["items"]}
        assert "dead-25h" not in w_by_id_owner1
        assert w_by_id_owner1["crashed-60s"]["state"] == "stale"
        assert w_by_id_owner1["vm-a"]["state"] == "busy"
        assert w_by_id_owner1["vm-a"]["has_active_run"] is True
        assert w_by_id_owner1["vm-a"]["active_run"] is None
        assert w_by_id_owner1["other-ws-worker"]["active_run"] is None

        obs_bob = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={bob_tok}"}
        )
        assert obs_bob.status_code == 200
        data_bob = obs_bob.json()
        w_by_id_bob = {w["worker_id"]: w for w in data_bob["workers"]["items"]}
        assert w_by_id_bob["vm-a"]["active_run"] is None
        # Channel filtering: owner sees both BillingChannel & SecretChannel; bob sees ONLY BillingChannel!
        assert {c["name"] for c in data_owner_1["channels"]} == {"BillingChannel", "SecretChannel"}
        assert {c["name"] for c in data_bob["channels"]} == {"BillingChannel"}

        # Now bob invites owner via POST /api/threads/{thread}/members -> owner (admin + invited member) sees active_run, while uninvited alice (admin=false) does NOT!
        inv_res = client.post(
            f"/api/threads/{bob_private_task['thread_id']}/members",
            headers={"Cookie": f"agentos_session={bob_tok}"},
            json={"username": "owner"},
        )
        assert inv_res.status_code == 200
        obs_owner_after = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={owner_tok}"}
        ).json()
        w_owner_after = {w["worker_id"]: w for w in obs_owner_after["workers"]["items"]}
        assert w_owner_after["vm-a"]["active_run"] == bob_run_id
        assert w_owner_after["other-ws-worker"]["active_run"] is None

        obs_alice = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={alice_tok}"}
        ).json()
        w_alice = {w["worker_id"]: w for w in obs_alice["workers"]["items"]}
        assert w_alice["vm-a"]["active_run"] is None

        # Graceful SIGTERM draining transition -> clean exit deletes heartbeat row!
        hb_daemon.begin_drain()
        obs_draining = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={owner_tok}"}
        ).json()
        w_draining = {w["worker_id"]: w for w in obs_draining["workers"]["items"]}
        assert w_draining["vm-a"]["state"] == "draining"

        stop_ev.set()
        await asyncio.wait_for(hb_task, timeout=3.0)
        obs_exited = client.get(
            "/api/observability", headers={"Cookie": f"agentos_session={owner_tok}"}
        ).json()
        assert "vm-a" not in {w["worker_id"] for w in obs_exited["workers"]["items"]}

        # 5. GET /metrics auth & content negotiation (Prometheus 0.0.4 vs OpenMetrics 1.0.0)
        assert client.get("/metrics").status_code == 401
        assert (
            client.get("/metrics", headers={"Authorization": "Bearer wrong-tok"}).status_code
            == 401
        )
        assert (
            client.get("/metrics", headers={"Cookie": f"agentos_session={bob_tok}"}).status_code
            == 403
        )
        m_admin = client.get("/metrics", headers={"Cookie": f"agentos_session={owner_tok}"})
        assert m_admin.status_code == 200
        assert m_admin.headers["content-type"].startswith("text/plain; version=0.0.4")
        assert not m_admin.text.endswith("# EOF\n")

        m_prom = client.get(
            "/metrics",
            headers={"Authorization": "Bearer obs-metrics-scrape-token-123"},
        )
        assert m_prom.status_code == 200
        assert m_prom.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
        assert "agentos_runs_queued 1" in m_prom.text
        assert "agentos_tasks_waiting 1" in m_prom.text
        assert 'connection="Primary \\"Quoted\\" \\\\ Conn"' in m_prom.text
        assert bob_run_id not in m_prom.text
        assert "crashed-60s" not in m_prom.text

        m_open = client.get(
            "/metrics",
            headers={
                "Authorization": "Bearer obs-metrics-scrape-token-123",
                "Accept": "application/openmetrics-text; version=1.0.0",
            },
        )
        assert m_open.status_code == 200
        assert (
            m_open.headers["content-type"]
            == "application/openmetrics-text; version=1.0.0; charset=utf-8"
        )
        assert m_open.text.endswith("# EOF\n")


@pytest.mark.asyncio
async def test_code_review_regressions_obs_c1_through_c8(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    import asyncio
    import json
    import time
    from pathlib import Path
    from typing import Any

    import httpx
    import mcp_fixture
    from fastapi.testclient import TestClient
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.messages.utils import convert_to_openai_messages

    from agentos import model_recovery
    from agentos.api import create_app
    from agentos.observability_api import render_metrics_exposition
    from agentos.runtime import ChatModel, Worker
    from agentos.telemetry import (
        LIVE_FRAME_MAX_BYTES,
        RunTelemetry,
        TurnLiveBuffer,
        encrypt_live_frame,
    )
    from agentos.workspace_events import ClientSubscription, WorkspaceEvents

    log_dir = Path(str(tmp_path)) / "otel-c1-c8"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())

    # --- OBS-C1: Exhaustive 2- and 3-chunk splits of quoted, escaped, and unquoted JSON/HTTP headers ---
    c1_samples = [
        '{"Cookie": "sid=c1secretcookie999"}',
        '{"X-API-Key": "c1secretapikey888"}',
        '{"Authorization": "Basic dXNlcjpjMXNlY3JldHB3"}',
        'Cookie: "sid=c1quotedhdr777"',
        '{"Cookie": "sid=\\"c1escapedquote666\\""}',
        '\\"Cookie\\": \\"sid=c1stringified555\\"',
    ]
    c1_secrets = (
        "c1secretcookie999",
        "c1secretapikey888",
        "dXNlcjpjMXNlY3JldHB3",
        "c1quotedhdr777",
        "c1escapedquote666",
        "c1stringified555",
    )
    for sample in c1_samples:
        for i in range(1, len(sample)):
            for j in (i, len(sample) - 1, len(sample)):
                if j < i or j > len(sample):
                    continue
                sr = StreamRedactor()
                pieces = [sr.push(sample[:i]), sr.push(sample[i:j]), sr.push(sample[j:]), sr.finish()]
                for piece in pieces:
                    for sec in c1_secrets:
                        assert sec not in piece, (
                            f"OBS-C1 leaked {sec!r} in chunk {piece!r} for splits={(i, j)} of {sample!r}"
                        )

    # --- OBS-C2: JSON-serialized tool_calls arguments and ToolMessage content in convert_to_openai_messages ---
    lc_msgs = [
        HumanMessage(content="Sign in to deployment service"),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call_login_1",
                    "name": "service_login",
                    "args": {
                        "username": "alice",
                        "password": "PlaintextPassword!C2_987",
                        "token": "opaque_custom_token_C2_654",
                    },
                }
            ],
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "ok": True,
                    "access_token": "opaque_access_C2_321",
                    "client_secret": "opaque_client_sec_C2_111",
                    "input_tokens": 77,
                }
            ),
            tool_call_id="call_login_1",
        ),
    ]
    openai_history = convert_to_openai_messages(lc_msgs)
    _cnt, c2_delta, _trunc = compute_input_delta(openai_history, 0)
    c2_dumped = json.dumps(c2_delta, ensure_ascii=False)
    for leaked_c2 in (
        "PlaintextPassword!C2_987",
        "opaque_custom_token_C2_654",
        "opaque_access_C2_321",
        "opaque_client_sec_C2_111",
    ):
        assert leaked_c2 not in c2_dumped, f"OBS-C2 leaked {leaked_c2!r} in {c2_dumped}"
    assert "alice" in c2_dumped
    assert "77" in c2_dumped

    # --- OBS-C7: >16 KB truncated input_delta retains list structure and preview text after Store.record_trace_span ---
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    _owner_tok, owner_raw = store.login("owner", "pw", None)
    owner = owner_raw | {"admin": True, "plugin_admin": False}
    t_c7 = store.enqueue(owner, "Oversized prompt test", "req-c7-1")
    r_c7 = store.claim()
    assert r_c7 is not None
    huge_msgs = [{"role": "user", "content": "预览前缀_" + ("文" * 20000)}]
    _c7_cnt, c7_delta, c7_trunc = compute_input_delta(huge_msgs, 0)
    assert c7_trunc is True
    c7_sid = new_span_id()
    assert store.record_trace_span(
        r_c7,
        span_id=c7_sid,
        parent_span_id=r_c7["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat glm-c7",
        status="ok",
        started_at=time.time() - 0.2,
        ended_at=time.time() - 0.1,
        payload={"prior_message_count": 0, "input_delta": c7_delta, "truncated": c7_trunc},
    )
    store.finish(r_c7, "completed", "Done C7")
    tr_c7 = store.thread_traces(owner, t_c7["thread_id"])
    sp_c7 = next(
        s for s in tr_c7["runs"][0]["current_attempt"]["spans"] if s["span_id"] == c7_sid
    )
    assert sp_c7["payload"]["truncated"] is True
    assert isinstance(sp_c7["payload"]["input_delta"], list), (
        f"OBS-C7 expected list input_delta, got {type(sp_c7['payload']['input_delta'])}"
    )
    assert sp_c7["payload"]["input_delta"][0]["content"].startswith("预览前缀_")

    # --- OBS-C4: Strict FIFO ordering of live chunks under variable thread-pool execution latency ---
    store.enqueue(owner, "Ordering test", "req-c4-1")
    r_c4 = store.claim()
    assert r_c4 is not None
    delivered_c4: list[dict[str, Any]] = []
    orig_notify = store.notify_live_trace

    def _delayed_notify(frame: dict[str, Any]) -> None:
        # Force earlier sequence numbers to sleep LONGER on worker threads if run concurrently!
        seq_no = int(frame.get("seq") or 0)
        if seq_no == 1:
            time.sleep(0.05)
        elif seq_no == 2:
            time.sleep(0.03)
        elif seq_no == 3:
            time.sleep(0.002)
        delivered_c4.append(dict(frame))

    monkeypatch.setattr(store, "notify_live_trace", _delayed_notify)
    try:
        tel_c4 = RunTelemetry.from_run(store, r_c4)
        buf_c4 = TurnLiveBuffer(
            tel_c4,
            span_id=new_span_id(),
            parent_span_id=tel_c4.root_span_id,
            stage="agent",
            model="glm-c4",
        )
        buf_c4.start()
        # Push > LIVE_FRAME_MAX_BYTES bursts so multiple frames schedule back-to-back
        buf_c4.on_delta("reasoning_content", "第一段_" + ("甲" * (LIVE_FRAME_MAX_BYTES // 2)))
        buf_c4.on_delta("reasoning_content", "第二段_" + ("乙" * (LIVE_FRAME_MAX_BYTES // 2)))
        buf_c4.on_delta("reasoning_content", "第三段_结尾")
        await buf_c4.finish_and_drain(status="ok")
    finally:
        monkeypatch.setattr(store, "notify_live_trace", orig_notify)
    store.finish(r_c4, "completed", "Done C4")

    seqs_c4 = [int(f["seq"]) for f in delivered_c4]
    assert seqs_c4 == sorted(seqs_c4), f"OBS-C4 out-of-order seqs: {seqs_c4}"
    assert delivered_c4[0]["kind"] == "turn_start"
    assert delivered_c4[-1]["kind"] == "turn_end"
    joined_c4 = "".join(
        str(f.get("delta") or "") for f in delivered_c4 if f["kind"] == "reasoning_delta"
    )
    assert joined_c4.index("第一段_") < joined_c4.index("第二段_") < joined_c4.index("第三段_结尾")

    # --- OBS-C3: Permission/lease check MUST hold under send_lock so logout/takeover during lock wait cannot leak ---
    events = WorkspaceEvents(store)
    c3_tok, c3_user = store.login("owner", "pw", None)
    t_c3 = store.enqueue(owner, "Lock race test", "req-c3-1")
    r_c3 = store.claim()
    assert r_c3 is not None
    sub_c3 = ClientSubscription(
        token_digest=store.digest(c3_tok),
        ws=str(c3_user["ws"]),
        want_live_trace=True,
        live_thread_id=str(t_c3["thread_id"]),
    )
    sent_ws_messages: list[dict[str, Any]] = []
    closed_codes: list[int] = []

    class _FakeWebSocket:
        async def send_json(self, data: dict[str, Any]) -> None:
            sent_ws_messages.append(data)

        async def close(self, code: int = 1000) -> None:
            closed_codes.append(code)

    send_lock = asyncio.Lock()
    live_enabled = asyncio.Event()
    live_enabled.set()
    sub_c3.live_queue.put_nowait(
        (
            {
                "ws": "workspace",
                "task": str(t_c3["id"]),
                "thread_id": str(t_c3["thread_id"]),
                "run": str(r_c3["id"]),
                "lease": str(r_c3["lease"]),
            },
            {"kind": "reasoning_delta", "delta": "MUST_NOT_LEAK_AFTER_LOCK_WAIT"},
        )
    )
    # Hold send_lock BEFORE starting send_live_traces, let it dequeue, then logout BEFORE releasing send_lock!
    await send_lock.acquire()
    sender_task = asyncio.create_task(
        events.send_live_traces(_FakeWebSocket(), sub_c3, send_lock, live_enabled)  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.05)
    store.logout(c3_tok)
    send_lock.release()
    await asyncio.wait_for(sender_task, timeout=2.0)
    assert sent_ws_messages == [], f"OBS-C3 sent frame after logout during lock wait: {sent_ws_messages}"
    assert closed_codes == [1008]
    store.finish(r_c3, "completed", "Done C3")

    # --- OBS-C8: Unsubscribed (#router) and other-thread windows MUST trigger 0 DB permission checks ---
    c8_tok, _ = store.login("owner", "pw", None)
    t_c8_a = store.enqueue(owner, "Thread A", "req-c8-a")
    t_c8_b = store.enqueue(owner, "Thread B", "req-c8-b")
    r_c8_b = store.claim()
    if r_c8_b is not None and r_c8_b["task"] == t_c8_a["id"]:
        store.finish(r_c8_b, "completed", "Done A")
        r_c8_b = store.claim()
    assert r_c8_b is not None and r_c8_b["task"] == t_c8_b["id"]

    sub_router = ClientSubscription(
        token_digest=store.digest(c8_tok),
        ws="workspace",
        want_live_trace=False,
        live_thread_id=None,
    )
    sub_thread_a = ClientSubscription(
        token_digest=store.digest(c8_tok),
        ws="workspace",
        want_live_trace=True,
        live_thread_id=str(t_c8_a["thread_id"]),
    )
    sub_thread_b = ClientSubscription(
        token_digest=store.digest(c8_tok),
        ws="workspace",
        want_live_trace=True,
        live_thread_id=str(t_c8_b["thread_id"]),
    )
    events.clients.clear()
    events.clients.update({sub_router, sub_thread_a, sub_thread_b})
    fkey = store.observability_fernet_key()
    assert fkey is not None
    raw_b = encrypt_live_frame(
        fkey,
        {
            "schema": store.db.schema,
            "kind": "reasoning_delta",
            "ws": "workspace",
            "task": str(t_c8_b["id"]),
            "thread_id": str(t_c8_b["thread_id"]),
            "run": str(r_c8_b["id"]),
            "trace_id": str(r_c8_b["trace_id"]),
            "attempt": 1,
            "lease": str(r_c8_b["lease"]),
            "span_id": new_span_id(),
            "delta": "Only Thread B viewer wants this",
        },
    )
    await events.handle_raw_notification(raw_b)
    assert sub_router.live_queue.qsize() == 0
    assert sub_thread_a.live_queue.qsize() == 0
    assert sub_thread_b.live_queue.qsize() == 1
    store.finish(r_c8_b, "completed", "Done B")

    # --- OBS-C5: Rubric Grader ScopeModel(stage="grader") has independent prior_message_count ---
    api_c5 = TestClient(create_app(store))
    c5_login_tok, _ = store.login("owner", "pw", None)
    api_c5.cookies.set("agentos_session", c5_login_tok)
    mc_c5_resp = api_c5.post(
        "/api/model-connections",
        headers={"x-workspace-request": "1"},
        json={
            "name": "C5Conn",
            "base_url": "http://127.0.0.1:5190/v1/primary",
            "model": "glm-c5",
            "api_key": "sk-c5fixturekey123456",
            "default": True,
        },
    )
    assert mc_c5_resp.status_code == 200
    mc_c5 = mc_c5_resp.json()
    with store.connection() as db:
        rev1_row = db.execute(
            "SELECT current_revision FROM model_connections WHERE id = %s", (mc_c5["id"],)
        ).fetchone()
        assert rev1_row is not None
        rev1_no = int(rev1_row["current_revision"])

    mcp_fixture.reset()
    mcp_fixture.install_default_model_route()
    transport = httpx.ASGITransport(app=mcp_fixture.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:5190") as http:
        await http.post(
            "/fixture/model/state",
            json={
                "reset_counts": True,
                "primary": {
                    "script": [
                        {
                            "stream": False,
                            "reply": "Draft report for verification.",
                        },
                        {
                            "stream": False,
                            "tool_calls": [
                                {
                                    "id": "g_read_1",
                                    "name": "read_file",
                                    "args": {"file_path": "/final_answer.md"},
                                }
                            ],
                        },
                        {
                            "stream": False,
                            "reply": json.dumps({"passed": True, "feedback": "Verified."}),
                        },
                    ]
                },
            },
        )
        t_c5 = store.enqueue(
            owner,
            "Write a short summary.\n/verify Must contain summary",
            "req-c5-1",
        )
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once() is True
        tr_c5 = store.thread_traces(owner, t_c5["thread_id"])
        grader_spans_c5 = [
            s
            for s in tr_c5["runs"][0]["current_attempt"]["spans"]
            if s["operation"] == "chat" and s["stage"] == "grader"
        ]
        assert len(grader_spans_c5) == 2
        assert grader_spans_c5[0]["payload"]["prior_message_count"] == 0
        assert len(grader_spans_c5[0]["payload"]["input_delta"]) >= 1
        assert grader_spans_c5[1]["payload"]["prior_message_count"] > 0

    # --- OBS-C6: Multiple revisions of the same connection+model+reason MUST deduplicate in /metrics ---
    q_resp = httpx.Response(
        402,
        json={"error": {"message": "insufficient credit"}},
        request=httpx.Request("POST", "http://127.0.0.1:5190/v1/primary/chat/completions"),
    )
    q_exc = httpx.HTTPStatusError("402", request=q_resp.request, response=q_resp)
    mc_c5_upd = api_c5.put(
        f"/api/model-connections/{mc_c5['id']}",
        headers={"x-workspace-request": "1"},
        json={
            "name": "C5Conn",
            "base_url": "http://127.0.0.1:5190/v1/primary",
            "model": "glm-c5",
            "context_window": 64000,
            "default": True,
        },
    )
    assert mc_c5_upd.status_code == 200
    with store.connection() as db:
        rev2_row = db.execute(
            "SELECT current_revision FROM model_connections WHERE id = %s", (mc_c5["id"],)
        ).fetchone()
        assert rev2_row is not None
        rev2_no = int(rev2_row["current_revision"])
    assert rev2_no != rev1_no
    for rev_no in (rev1_no, rev2_no):
        r_meta = {
            "ws": "workspace",
            "revision": rev_no,
            "connection_id": mc_c5["id"],
            "connection_name": "C5Conn",
            "model": "glm-c5",
        }
        sc = model_recovery.binding_scope(r_meta, "http://127.0.0.1:5190/v1/primary", f"k-{rev_no}")
        model_recovery.open_cooldown(store, sc, q_exc, run=r_meta)

    prom_body = render_metrics_exposition(store, openmetrics=True)
    matching_lines = [
        ln
        for ln in prom_body.splitlines()
        if ln.startswith("agentos_model_cooldown_remaining_seconds{")
        and 'connection="C5Conn"' in ln
        and 'model="glm-c5"' in ln
    ]
    assert len(matching_lines) == 1, f"OBS-C6 emitted duplicate metric series: {matching_lines}"


def test_med_group1_diagnostic_redaction_extraction_and_error_detail_pruning(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    import json
    from datetime import UTC, datetime
    from pathlib import Path

    import httpx
    from google.genai import errors as genai_errors

    from agentos import model_recovery
    from agentos.model_stream import StreamFailure
    from agentos.redaction import scrub_diagnostic_detail, scrub_diagnostic_text

    log_dir = Path(str(tmp_path)) / "otel-med-g1"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())

    endpoints = (
        "http://10.24.1.8:8443/openai/v1",
        "https://internal-llm-gw.corp.local:9443/anthropic",
    )
    raw_leak_msg = (
        "Upstream POST https://internal-llm-gw.corp.local:9443/anthropic/v1/messages"
        "?api_key=AIzaSyLeakTest1234567890123456&key=querysecret999 failed on 10.24.1.8:8443: "
        "上游网关鉴权失败sk-liveleak9876543210987654请检查配置. "
        'Request body: {"messages":[{"role":"user","content":"CONFIDENTIAL_PROMPT_ECHO_PAYLOAD"}]}'
    )
    scrubbed_msg = scrub_diagnostic_text(raw_leak_msg, endpoint_urls=endpoints, max_chars=512)
    for forbidden in (
        "internal-llm-gw.corp.local",
        "10.24.1.8",
        "AIzaSyLeakTest1234567890123456",
        "querysecret999",
        "sk-liveleak9876543210987654",
        "CONFIDENTIAL_PROMPT_ECHO_PAYLOAD",
    ):
        assert forbidden not in scrubbed_msg, f"Leaked {forbidden!r} in {scrubbed_msg!r}"
    assert "[endpoint]" in scrubbed_msg
    assert "上游网关鉴权失败" in scrubbed_msg
    assert "请检查配置" in scrubbed_msg
    assert len(scrubbed_msg) <= 512

    huge_detail = {
        "error": {
            "type": "invalid_request_error",
            "code": "context_length_exceeded",
            "message": raw_leak_msg,
            "param": "messages",
            "api_key": "sk-dictkeysecret1234567890",
            "messages": [{"role": "user", "content": "ECHOED_MESSAGES_LIST_SECRET"}],
            "details": [{"note": "x" * 6000}],
        }
    }
    scrubbed_det = scrub_diagnostic_detail(huge_detail, endpoint_urls=endpoints, max_bytes=4096)
    assert scrubbed_det is not None
    det_bytes = json.dumps(scrubbed_det, ensure_ascii=False).encode("utf-8")
    assert len(det_bytes) <= 4096
    det_str = det_bytes.decode("utf-8")
    for forbidden in (
        "internal-llm-gw.corp.local",
        "10.24.1.8",
        "AIzaSyLeakTest1234567890123456",
        "sk-liveleak9876543210987654",
        "sk-dictkeysecret1234567890",
        "CONFIDENTIAL_PROMPT_ECHO_PAYLOAD",
        "ECHOED_MESSAGES_LIST_SECRET",
    ):
        assert forbidden not in det_str

    # 1.2 Protocol & transport extraction across OpenAI, Anthropic, Gemini, ConnectError, and StreamFailure
    oai_req = httpx.Request(
        "POST",
        "http://10.24.1.8:8443/openai/v1/chat/completions",
        headers={"Authorization": "Bearer sk-request-header-must-not-leak-999999"},
    )
    oai_resp = httpx.Response(
        400,
        headers={
            "x-request-id": "req_oai_med_01",
            "set-cookie": " session=resp_cookie_secret_123",
        },
        json={
            "error": {
                "type": "invalid_request_error",
                "code": "context_length_exceeded",
                "message": "Maximum context length is 128000 tokens, requested 134210.",
                "param": "messages",
            }
        },
        request=oai_req,
    )
    oai_exc = httpx.HTTPStatusError("400 Bad Request", request=oai_req, response=oai_resp)
    d_oai = model_recovery.extract_error_diagnostic(
        oai_exc, received_output=False, endpoint_urls=endpoints
    )
    assert (d_oai.failure_class, d_oai.error_code, d_oai.retryable) == model_recovery.classify(
        oai_exc, False
    )
    assert d_oai.http_status == 400
    assert d_oai.provider_type == "invalid_request_error"
    assert d_oai.provider_code == "context_length_exceeded"
    assert d_oai.request_id == "req_oai_med_01"
    assert d_oai.phase == "first_byte"
    assert "128000 tokens" in d_oai.summary
    assert "sk-request-header-must-not-leak-999999" not in json.dumps(d_oai.to_span_error_attr())
    assert "resp_cookie_secret_123" not in json.dumps(d_oai.detail)

    ant_req = httpx.Request("POST", "https://internal-llm-gw.corp.local:9443/anthropic/v1/messages")
    ant_resp = httpx.Response(
        400,
        headers={"anthropic-request-id": "req_ant_med_02"},
        json={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "messages.1.content.0: thinking signature invalid",
            },
        },
        request=ant_req,
    )
    ant_exc = httpx.HTTPStatusError("400", request=ant_req, response=ant_resp)
    d_ant = model_recovery.extract_error_diagnostic(
        ant_exc, received_output=False, endpoint_urls=endpoints
    )
    assert d_ant.http_status == 400
    assert d_ant.provider_type == "invalid_request_error"
    assert d_ant.request_id == "req_ant_med_02"
    assert "thinking signature invalid" in d_ant.summary

    gem_err = genai_errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "Quota exceeded for metric rpm.",
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {
                        "fieldViolations": [
                            {"field": "generation_config.thinking_config", "description": "limit 0"}
                        ]
                    }
                ],
            }
        },
    )
    d_gem = model_recovery.extract_error_diagnostic(
        gem_err, received_output=False, endpoint_urls=endpoints
    )
    assert d_gem.http_status == 429
    assert d_gem.provider_code == "RESOURCE_EXHAUSTED"
    assert "Quota exceeded" in d_gem.summary

    conn_exc = httpx.ConnectError("Destination address is not permitted", request=oai_req)
    d_conn = model_recovery.extract_error_diagnostic(
        conn_exc, received_output=False, endpoint_urls=endpoints
    )
    assert d_conn.phase == "connect"
    assert d_conn.exception_type == "ConnectError"
    assert "Destination address is not permitted" in d_conn.summary

    proto_cause = httpx.RemoteProtocolError("peer closed connection without complete message body")
    stream_exc = StreamFailure("model_stream_interrupted", retryable=False)
    stream_exc.__cause__ = proto_cause
    d_stream = model_recovery.extract_error_diagnostic(
        stream_exc, received_output=True, endpoint_urls=endpoints
    )
    assert d_stream.phase == "mid_stream"
    assert d_stream.exception_type == "RemoteProtocolError"
    assert "peer closed connection" in d_stream.summary

    # 1.3 Storage, OTLP JSONL export, and 30d error_detail pruning while 90d agentos.error survives
    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    _tok, owner_raw = store.login("owner", "pw", None)
    owner = owner_raw | {"admin": True, "plugin_admin": False}

    ref_now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp()
    m3_ts = datetime(2026, 9, 15, 10, 0, tzinfo=UTC).timestamp()  # >30d and <90d before ref_now
    task_m3 = store.enqueue(owner, "Error detail 30d pruning check", "req-med-prune-1")
    run_m3 = store.claim()
    assert run_m3 is not None
    sid_m3 = new_span_id()
    assert store.record_trace_span(
        run_m3,
        span_id=sid_m3,
        parent_span_id=run_m3["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat glm-med",
        status="error",
        error_code=d_oai.error_code,
        started_at=m3_ts,
        ended_at=m3_ts + 0.4,
        duration_ms=400,
        attributes={
            "error.type": d_oai.exception_type,
            "http.response.status_code": d_oai.http_status,
            "agentos.error": d_oai.to_span_error_attr(),
            "agentos.retries": [
                d_conn.to_retry_entry(
                    attempt=1,
                    model="glm-med",
                    will_retry=True,
                    wait_seconds=0.5,
                    recovery_action="retry",
                )
            ],
        },
        payload={"error_detail": d_oai.detail},
    )
    store.finish(run_m3, "failed", d_oai.error_code)

    before_prune = store.thread_traces(owner, task_m3["thread_id"])
    sp_before = next(
        s for s in before_prune["runs"][0]["current_attempt"]["spans"] if s["span_id"] == sid_m3
    )
    assert sp_before["has_payload"] is True
    assert sp_before["payload_pruned"] is False
    assert sp_before["payload"]["error_detail"]["error"]["code"] == "context_length_exceeded"
    assert sp_before["attributes"]["agentos.error"]["request_id"] == "req_oai_med_01"

    traces_jsonl = (log_dir / "traces.jsonl").read_text(encoding="utf-8")
    logs_jsonl = (log_dir / "logs.jsonl").read_text(encoding="utf-8")
    assert "req_oai_med_01" in traces_jsonl
    assert "context_length_exceeded" in logs_jsonl

    store.run_observability_housekeeping(now=ref_now)
    after_prune = store.thread_traces(owner, task_m3["thread_id"])
    sp_after = next(
        s for s in after_prune["runs"][0]["current_attempt"]["spans"] if s["span_id"] == sid_m3
    )
    assert sp_after["payload_pruned"] is True
    assert sp_after["payload"] is None
    assert sp_after["attributes"]["agentos.error"]["provider_code"] == "context_length_exceeded"
    assert "128000 tokens" in sp_after["attributes"]["agentos.error"]["summary"]

