"""Lossless, conflict-detecting one-time importer from legacy SQLite workspaces into PostgreSQL."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from cryptography.fernet import InvalidToken
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from . import deployment
from .crypto import cipher
from .db import (
    ensure_run_events_partitions_on_conn,
    jsonb,
    shift_utc_month,
    utc_month_bounds,
    utc_month_for_timestamp,
)
from .mentions import allocate_handle
from .store import RETIRED_TOOL_NAMES, Problem, Store


class ImportPreFlightError(RuntimeError):
    """Raised before modifying PostgreSQL when source pre-flight validation fails."""


class ImportConflictError(RuntimeError):
    """Raised and triggers rollback when existing PostgreSQL rows conflict with source rows."""


class _RollbackCheckpointProbe(Exception):
    """Internal savepoint rollback sentinel after computing canonical checkpoint snapshot."""


OWNED_SEQUENCES: tuple[tuple[str, str], ...] = (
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


@dataclass
class _RunBackfill:
    attempts: int = 0
    first_started_at: float | None = None
    question_id: str | None = None
    answered_interrupt_id: str | None = None
    rubric: str | None = None
    has_rubric: bool = False
    error_code: str | None = None
    failed_checkpoint_ref: dict[str, Any] | None = None
    resumed_from_run: str | None = None
    requests_logged: bool = False


@dataclass
class _CheckpointBackfill:
    question_id: str | None = None
    question_options: list[str] | None = None
    pending_questions: list[dict[str, Any]] | None = None


@dataclass
class _MessageBackfill:
    unverified: bool = False
    failure_error: str | None = None
    rubric_result: Any = None


@dataclass
class _ExtractedHistory:
    runs: dict[str, _RunBackfill] = field(default_factory=dict)
    checkpoints: dict[str, _CheckpointBackfill] = field(default_factory=dict)
    messages: dict[int, _MessageBackfill] = field(default_factory=dict)
    model_requests: dict[tuple[str, str], int] = field(default_factory=dict)


def _sqlite_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(r["name"])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _sqlite_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})")}


def _parse_json(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list, int, float, bool)):
        return raw
    text = bytes(raw).decode("utf-8") if isinstance(raw, (bytes, bytearray, memoryview)) else str(raw)
    parsed = json.loads(text)
    return default if parsed is None and default is not None else parsed


def _parse_jsonb_required(raw: Any, default_if_sql_null: Any = None) -> Jsonb:
    """Parse a NOT NULL JSONB column, preserving JSON `null` (`'null'::jsonb`) vs SQL NULL."""
    if raw is None:
        return jsonb(default_if_sql_null)
    return jsonb(_parse_json(raw))


def _parse_jsonb_optional(raw: Any) -> Jsonb | None:
    """Parse a nullable JSONB column, keeping SQL NULL as `None` and JSON `'null'` as `Jsonb(None)`."""
    if raw is None:
        return None
    return jsonb(_parse_json(raw))


def _values_equal(pg_val: Any, expected: Any) -> bool:
    if isinstance(expected, memoryview):
        expected = bytes(expected)
    if isinstance(pg_val, memoryview):
        pg_val = bytes(pg_val)
    if expected is None or pg_val is None:
        return pg_val is None and expected is None
    if isinstance(expected, bool) or isinstance(pg_val, bool):
        return bool(pg_val) is bool(expected)
    if isinstance(expected, (int, float)) and isinstance(pg_val, (int, float)):
        return math.isclose(float(pg_val), float(expected), rel_tol=0.0, abs_tol=1e-9)
    if isinstance(expected, bytes) and isinstance(pg_val, bytes):
        return pg_val == expected
    return bool(pg_val == expected)


def _insert_or_verify_row(
    pg_conn: psycopg.Connection[DictRow],
    table: str,
    pk_cols: Sequence[str],
    row_data: dict[str, Any],
    *,
    json_cols: frozenset[str] = frozenset(),
    skip_compare_cols: frozenset[str] = frozenset(),
) -> bool:
    where_sql = sql.SQL(" AND ").join(
        sql.SQL("{c} = %s").format(c=sql.Identifier(c)) for c in pk_cols
    )
    pk_vals = tuple(row_data[c] for c in pk_cols)
    select_exprs: list[sql.Composable] = [sql.SQL("*")]
    for jc in sorted(json_cols):
        select_exprs.append(
            sql.SQL("({c} IS NOT NULL) AS {alias}").format(
                c=sql.Identifier(jc),
                alias=sql.Identifier(f"__notnull_{jc}"),
            )
        )
    existing = pg_conn.execute(
        sql.SQL("SELECT {sel} FROM {tbl} WHERE ").format(
            sel=sql.SQL(", ").join(select_exprs),
            tbl=sql.Identifier(table),
        )
        + where_sql,
        pk_vals,
    ).fetchone()
    if existing is not None:
        for col, expected in row_data.items():
            if col in skip_compare_cols:
                continue
            if isinstance(expected, Jsonb):
                if not bool(existing.get(f"__notnull_{col}")):
                    raise ImportConflictError(
                        f"Primary-key value conflict on table={table!r} pk={pk_vals!r}: "
                        f"column {col!r} differs between PostgreSQL target and SQLite source"
                    )
                expected_val = expected.obj
            else:
                if col in json_cols and expected is None and bool(existing.get(f"__notnull_{col}")):
                    raise ImportConflictError(
                        f"Primary-key value conflict on table={table!r} pk={pk_vals!r}: "
                        f"column {col!r} differs between PostgreSQL target and SQLite source"
                    )
                expected_val = expected
            if not _values_equal(existing[col], expected_val):
                raise ImportConflictError(
                    f"Primary-key value conflict on table={table!r} pk={pk_vals!r}: "
                    f"column {col!r} differs between PostgreSQL target and SQLite source"
                )
        return False

    cols = list(row_data.keys())
    col_idents = sql.SQL(", ").join(sql.Identifier(c) for c in cols)
    placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in cols)
    bind_vals = [
        row_data[c]
        if isinstance(row_data[c], Jsonb)
        else (jsonb(row_data[c]) if (c in json_cols and row_data[c] is not None) else row_data[c])
        for c in cols
    ]
    pg_conn.execute(
        sql.SQL("INSERT INTO {tbl} ({cols}) VALUES ({vals})").format(
            tbl=sql.Identifier(table),
            cols=col_idents,
            vals=placeholders,
        ),
        bind_vals,
    )
    return True


def _validate_all_ciphertexts(src: sqlite3.Connection, tables: set[str]) -> int:
    specs: list[tuple[str, str, str, str | None]] = [
        ("model_connection_revisions", "CAST(revision AS TEXT)", "secret", None),
        (
            "event_channels",
            "id",
            "secret",
            "COALESCE(error, '') != 'channel_secret_invalid'",
        ),
        ("mcp_servers", "id", "client_secret", None),
        ("mcp_servers", "id", "shared_secret", None),
        ("mcp_credentials", "server || ':' || member", "secret", None),
        ("mcp_consents", "state", "verifier", None),
    ]
    to_verify: list[tuple[str, str, str, bytes]] = []
    for table, pk_expr, col, extra_where in specs:
        if table not in tables:
            continue
        cols = _sqlite_columns(src, table)
        if col not in cols:
            continue
        where_clause = f"WHERE {col} IS NOT NULL"
        if extra_where:
            where_clause += f" AND ({extra_where})"
        rows = src.execute(
            f"SELECT {pk_expr} AS pk_val, {col} AS raw_secret FROM {table} {where_clause}"
        ).fetchall()
        for r in rows:
            raw_bytes = bytes(r["raw_secret"])
            if len(raw_bytes) == 0:
                continue  # Invalidated consent verifier marker X''
            to_verify.append((table, str(r["pk_val"]), col, raw_bytes))

    if not to_verify:
        return 0
    try:
        fernet = cipher()
    except Problem as exc:
        raise ImportPreFlightError(f"credential_key_unavailable: {exc.code}") from None

    for table, pk_val, col, raw_bytes in to_verify:
        try:
            fernet.decrypt(raw_bytes)
        except (InvalidToken, ValueError, TypeError):
            raise ImportPreFlightError(
                f"credential_key_mismatch: failed to decrypt record at "
                f"table={table} pk={pk_val} column={col}"
            ) from None
    return len(to_verify)


def _extract_history(src: sqlite3.Connection, tables: set[str]) -> _ExtractedHistory:
    hist = _ExtractedHistory()
    if "run_events" not in tables or "runs" not in tables:
        return hist
    run_to_task = {
        str(r["id"]): str(r["task"])
        for r in src.execute("SELECT id, task FROM runs")
    }
    for ev in src.execute("SELECT seq, run, created, kind, data FROM run_events ORDER BY seq ASC"):
        run_id = str(ev["run"])
        kind = str(ev["kind"])
        created = float(ev["created"])
        data = _parse_json(ev["data"], {})
        if not isinstance(data, dict):
            data = {}
        rb = hist.runs.setdefault(run_id, _RunBackfill())
        task_id = run_to_task.get(run_id)

        if kind == "queued":
            rb.requests_logged = True
            if isinstance(data.get("question_id"), str):
                rb.question_id = data["question_id"]
                if task_id is not None:
                    active_cb = hist.checkpoints.get(task_id)
                    if active_cb and active_cb.pending_questions:
                        for item in active_cb.pending_questions:
                            if item.get("question_id") == rb.question_id and item.get("interrupt_id"):
                                rb.answered_interrupt_id = str(item["interrupt_id"])
                                break
            if "rubric" in data:
                rb.has_rubric = True
                rb.rubric = data["rubric"] if isinstance(data["rubric"], str) else None
            if isinstance(data.get("resumed_from_run"), str):
                rb.resumed_from_run = data["resumed_from_run"]
        elif kind == "started":
            rb.attempts += 1
            if rb.first_started_at is None or created < rb.first_started_at:
                rb.first_started_at = created
        elif kind == "model_request":
            model_name = data.get("model")
            if isinstance(model_name, str) and model_name:
                key = (run_id, model_name)
                hist.model_requests[key] = hist.model_requests.get(key, 0) + 1
        elif kind == "waiting" and task_id is not None:
            cb = _CheckpointBackfill(
                question_id=str(data["question_id"]) if data.get("question_id") else None,
                question_options=[str(x) for x in data["question_options"]]
                if isinstance(data.get("question_options"), list)
                else None,
                pending_questions=[dict(x) for x in data["pending_questions"] if isinstance(x, dict)]
                if isinstance(data.get("pending_questions"), list)
                else None,
            )
            hist.checkpoints[task_id] = cb
        elif kind == "failed":
            if isinstance(data.get("error"), str):
                rb.error_code = data["error"]
            if isinstance(data.get("failed_checkpoint_ref"), dict):
                rb.failed_checkpoint_ref = dict(data["failed_checkpoint_ref"])
            if data.get("draft_message_seq") is not None:
                mb = hist.messages.setdefault(int(data["draft_message_seq"]), _MessageBackfill())
                mb.unverified = True
                mb.failure_error = rb.error_code
        elif kind == "completed" and data.get("unverified_message_seq") is not None:
            mb = hist.messages.setdefault(
                int(data["unverified_message_seq"]), _MessageBackfill()
            )
            mb.unverified = True
            mb.rubric_result = data.get("rubric_result")

    if "thread_checkpoints" in tables:
        cp_interrupts = {
            str(r["task"]): (str(r["interrupt_id"]) if r["interrupt_id"] else None)
            for r in src.execute("SELECT task, interrupt_id FROM thread_checkpoints")
        }
        for run_id, rb in hist.runs.items():
            if rb.question_id is None or rb.answered_interrupt_id is not None:
                continue
            task_id = run_to_task.get(run_id)
            if task_id is None:
                continue
            cb_entry = hist.checkpoints.get(task_id)
            matched_intr: str | None = None
            if cb_entry and cb_entry.pending_questions:
                for item in cb_entry.pending_questions:
                    if item.get("question_id") == rb.question_id and item.get("interrupt_id"):
                        matched_intr = str(item["interrupt_id"])
                        break
            if matched_intr is None and (
                cb_entry is None or cb_entry.question_id in (None, rb.question_id)
            ):
                matched_intr = cp_interrupts.get(task_id)
            rb.answered_interrupt_id = matched_intr
    return hist


def _register_checkpoint_ref(
    required: dict[tuple[str, str], tuple[str, set[str]]],
    *,
    task_id: str,
    thread_id: str,
    ref: Any,
    context: str,
) -> None:
    if not isinstance(ref, dict) or not isinstance(ref.get("lease"), str) or not ref["lease"].strip():
        raise ImportPreFlightError(
            f"Malformed checkpoint reference in {context} for task={task_id}: {ref!r}"
        )
    lease = ref["lease"].strip()
    key = (thread_id, lease)
    prev_tid, cp_ids = required.get(key, (task_id, set()))
    if "checkpoint_id" in ref and ref["checkpoint_id"] is not None:
        raw_cp_id = ref["checkpoint_id"]
        if not isinstance(raw_cp_id, str) or not raw_cp_id.strip():
            raise ImportPreFlightError(
                f"Invalid checkpoint_id in {context} for task={task_id}: {ref!r}"
            )
        cp_ids.add(raw_cp_id.strip())
    required[key] = (prev_tid, cp_ids)


def _verify_sqlite_checkpoint_file(
    fpath: Path,
    *,
    task_id: str,
    thread_id: str,
    lease: str,
    required_checkpoint_ids: set[str],
) -> None:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    serde = JsonPlusSerializer()
    try:
        with closing(
            sqlite3.connect(f"{fpath.resolve().as_uri()}?mode=ro", uri=True)
        ) as ck_db:
            ck_db.row_factory = sqlite3.Row
            ck_tables = _sqlite_tables(ck_db)
            if "checkpoints" not in ck_tables:
                raise ImportPreFlightError(
                    f"SQLite checkpoint file lacks 'checkpoints' table: "
                    f"(task={task_id}, thread={thread_id}, lease={lease})"
                )
            rows = ck_db.execute(
                "SELECT thread_id, checkpoint_ns, checkpoint_id, type, checkpoint FROM checkpoints"
            ).fetchall()
            if not rows:
                raise ImportPreFlightError(
                    f"SQLite checkpoint file contains zero checkpoints: "
                    f"(task={task_id}, thread={thread_id}, lease={lease})"
                )
            # Worker resumes the root graph. A child with the same ID cannot satisfy a wait.
            root_ids = {r["checkpoint_id"] for r in rows if r["checkpoint_ns"] == ""}
            missing_ids = sorted(required_checkpoint_ids - root_ids)
            if missing_ids or not root_ids:
                raise ImportPreFlightError(
                    f"Missing root checkpoint for referenced checkpoint_id(s) {missing_ids} in "
                    f"(task={task_id}, thread={thread_id}, lease={lease})"
                )
            for r in rows:
                cid = r["checkpoint_id"]
                if r["thread_id"] != thread_id:
                    raise ImportPreFlightError(
                        f"Unexpected checkpoint thread in "
                        f"(task={task_id}, thread={thread_id}, lease={lease}, id={cid})"
                    )
                cp_type = str(r["type"] or "msgpack")
                cp_obj = serde.loads_typed((cp_type, bytes(r["checkpoint"])))
                # PostgresSaver.put takes the destination ID from the serialized payload.
                if not cid or not isinstance(cp_obj, dict) or cp_obj.get("id") != cid:
                    raise ImportPreFlightError(
                        f"Corrupted checkpoint payload in "
                        f"(task={task_id}, thread={thread_id}, lease={lease}, id={cid})"
                    )
    except ImportPreFlightError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError) as exc:
        raise ImportPreFlightError(
            f"Unreadable or corrupted SQLite checkpoint file "
            f"(task={task_id}, thread={thread_id}, lease={lease}): {type(exc).__name__}"
        ) from None


def _discover_and_verify_checkpoints(
    sqlite_path: Path,
    src: sqlite3.Connection,
    tables: set[str],
    hist: _ExtractedHistory,
) -> list[tuple[str, str, str]]:
    if "tasks" not in tables or "runs" not in tables:
        return []
    task_rows = {
        str(r["id"]): (str(r["thread_id"]), str(r["status"]))
        for r in src.execute("SELECT id, thread_id, status FROM tasks")
    }
    run_cols = _sqlite_columns(src, "runs")
    has_mode = "mode" in run_cols
    mode_sql = "SELECT seq, id, task, state, mode FROM runs ORDER BY seq ASC"
    if not has_mode:
        mode_sql = "SELECT seq, id, task, state, 'normal' AS mode FROM runs ORDER BY seq ASC"
    run_rows = [dict(r) for r in src.execute(mode_sql)]
    runs_by_id = {str(r["id"]): r for r in run_rows}
    runs_by_task: dict[str, list[dict[str, Any]]] = {}
    for r in run_rows:
        runs_by_task.setdefault(str(r["task"]), []).append(r)

    required: dict[tuple[str, str], tuple[str, set[str]]] = {}

    # (a) Active thread_checkpoints
    if "thread_checkpoints" in tables:
        for cp in src.execute("SELECT task, checkpoint_ref FROM thread_checkpoints"):
            tid = str(cp["task"])
            if tid not in task_rows:
                raise ImportPreFlightError(
                    f"thread_checkpoints row references missing task={tid}"
                )
            thread_id, _ = task_rows[tid]
            ref = _parse_json(cp["checkpoint_ref"])
            _register_checkpoint_ref(
                required,
                task_id=tid,
                thread_id=thread_id,
                ref=ref,
                context="thread_checkpoints",
            )

    # (b) Tasks currently in status = 'failed'
    for tid, (thread_id, status) in task_rows.items():
        if status != "failed":
            continue
        t_runs = runs_by_task.get(tid, [])
        if not t_runs:
            continue
        latest_id = str(t_runs[-1]["id"])
        rb = hist.runs.get(latest_id)
        if rb and rb.failed_checkpoint_ref is not None:
            _register_checkpoint_ref(
                required,
                task_id=tid,
                thread_id=thread_id,
                ref=rb.failed_checkpoint_ref,
                context=f"failed run {latest_id}",
            )

    # (c) Already-queued mode = 'rerun' runs (PG-02 Round-2 & Round-3)
    for r in run_rows:
        if r["mode"] != "rerun" or r["state"] != "queued":
            continue
        rerun_id = str(r["id"])
        tid = str(r["task"])
        if tid not in task_rows:
            raise ImportPreFlightError(f"Queued rerun {rerun_id} references missing task {tid}")
        thread_id, _ = task_rows[tid]
        rb = hist.runs.setdefault(rerun_id, _RunBackfill(requests_logged=True))
        src_failed: dict[str, Any] | None = None
        if rb.resumed_from_run:
            candidate = runs_by_id.get(rb.resumed_from_run)
            if (
                candidate is not None
                and str(candidate["task"]) == tid
                and candidate["state"] == "failed"
            ):
                src_failed = candidate
        if src_failed is None:
            prior_failed = [
                pr
                for pr in runs_by_task.get(tid, [])
                if int(pr["seq"]) < int(r["seq"]) and pr["state"] == "failed"
            ]
            if prior_failed:
                src_failed = prior_failed[-1]
                rb.resumed_from_run = str(src_failed["id"])
        if src_failed is None:
            raise ImportPreFlightError(
                f"Queued rerun {rerun_id} on task {tid} has no resolvable prior failed source run"
            )
        src_rb = hist.runs.get(str(src_failed["id"]))
        # Pre-graph / router failed reruns legitimately have failed_checkpoint_ref == None!
        if src_rb is not None and src_rb.failed_checkpoint_ref is not None:
            _register_checkpoint_ref(
                required,
                task_id=tid,
                thread_id=thread_id,
                ref=src_rb.failed_checkpoint_ref,
                context=f"queued rerun {rerun_id} (source {src_failed['id']})",
            )

    ckpt_root = sqlite_path.parent / f"{sqlite_path.name}.checkpoints"
    missing: list[tuple[str, str, str]] = []
    to_check: list[tuple[Path, str, str, str, set[str]]] = []
    for (thread_id, lease), (tid, req_ids) in sorted(required.items()):
        fpath = ckpt_root / thread_id / f"{lease}.sqlite3"
        if not fpath.is_file():
            missing.append((tid, thread_id, lease))
        else:
            to_check.append((fpath, tid, thread_id, lease, req_ids))
    if missing:
        formatted = ", ".join(
            f"(task={tid}, thread={th}, lease={ls})" for tid, th, ls in missing
        )
        raise ImportPreFlightError(
            f"Missing reachable SQLite checkpoint file(s): {formatted}"
        )
    resolved: list[tuple[str, str, str]] = []
    for fpath, tid, thread_id, lease, req_ids in to_check:
        _verify_sqlite_checkpoint_file(
            fpath,
            task_id=tid,
            thread_id=thread_id,
            lease=lease,
            required_checkpoint_ids=req_ids,
        )
        resolved.append((tid, thread_id, lease))
    return resolved


def _decode_sqlite_checkpoint_metadata(saver: PostgresSaver, raw_meta: Any) -> CheckpointMetadata:
    if raw_meta is None:
        return {}
    if isinstance(raw_meta, str):
        loaded = json.loads(raw_meta)
        return loaded if isinstance(loaded, dict) else {}  # type: ignore[return-value]
    raw_bytes = bytes(raw_meta)
    if not raw_bytes:
        return {}
    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(loaded, dict):
            return loaded  # type: ignore[return-value]
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    loaded_typed = saver.serde.loads_typed(("msgpack", raw_bytes))
    return loaded_typed if isinstance(loaded_typed, dict) else {}  # type: ignore[return-value]


def _delete_pg_checkpoint_branch(pg_conn: psycopg.Connection[DictRow], branch_tid: str) -> None:
    pg_conn.execute("DELETE FROM checkpoint_writes WHERE thread_id = %s", (branch_tid,))
    pg_conn.execute("DELETE FROM checkpoint_blobs WHERE thread_id = %s", (branch_tid,))
    pg_conn.execute("DELETE FROM checkpoints WHERE thread_id = %s", (branch_tid,))


def _snapshot_pg_checkpoint_branch(
    pg_conn: psycopg.Connection[DictRow], branch_tid: str
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    cp_rows = [
        (
            str(r["checkpoint_ns"]),
            str(r["checkpoint_id"]),
            str(r["parent_checkpoint_id"]) if r["parent_checkpoint_id"] is not None else None,
            str(r["type"]) if r["type"] is not None else None,
            r["checkpoint"],
            r["metadata"],
        )
        for r in pg_conn.execute(
            """SELECT checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata
               FROM checkpoints
               WHERE thread_id = %s
               ORDER BY checkpoint_ns ASC, checkpoint_id ASC""",
            (branch_tid,),
        )
    ]
    blob_rows = [
        (
            str(r["checkpoint_ns"]),
            str(r["channel"]),
            str(r["version"]),
            str(r["type"]),
            bytes(r["blob"]) if r["blob"] is not None else None,
        )
        for r in pg_conn.execute(
            """SELECT checkpoint_ns, channel, version, type, blob
               FROM checkpoint_blobs
               WHERE thread_id = %s
               ORDER BY checkpoint_ns ASC, channel ASC, version ASC""",
            (branch_tid,),
        )
    ]
    write_rows = [
        (
            str(r["checkpoint_ns"]),
            str(r["checkpoint_id"]),
            str(r["task_id"]),
            int(r["idx"]),
            str(r["channel"]),
            str(r["type"]) if r["type"] is not None else None,
            bytes(r["blob"]),
            str(r["task_path"]),
        )
        for r in pg_conn.execute(
            """SELECT checkpoint_ns, checkpoint_id, task_id, idx, channel, type, blob, task_path
               FROM checkpoint_writes
               WHERE thread_id = %s
               ORDER BY checkpoint_ns ASC, checkpoint_id ASC, task_id ASC, idx ASC""",
            (branch_tid,),
        )
    ]
    return cp_rows, blob_rows, write_rows


def _write_checkpoint_file_to_branch(
    pg_conn: psycopg.Connection[DictRow],
    saver: PostgresSaver,
    ckpt_file: Path,
    src_thread_id: str,
    dst_tid: str,
) -> int:
    imported_count = 0
    with closing(
        sqlite3.connect(f"{ckpt_file.resolve().as_uri()}?mode=ro", uri=True)
    ) as ck_db:
        ck_db.row_factory = sqlite3.Row
        ck_tables = _sqlite_tables(ck_db)
        if "checkpoints" not in ck_tables:
            raise ImportPreFlightError(f"Missing 'checkpoints' table in {ckpt_file}")
        for row in ck_db.execute(
            """SELECT checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                      type, checkpoint, metadata
               FROM checkpoints
               WHERE thread_id = ?
               ORDER BY checkpoint_ns ASC, checkpoint_id ASC""",
            (src_thread_id,),
        ):
            ns = str(row["checkpoint_ns"] or "")
            parent_id = str(row["parent_checkpoint_id"]) if row["parent_checkpoint_id"] else None
            cp_type = str(row["type"] or "msgpack")
            cp_obj: Checkpoint = saver.serde.loads_typed((cp_type, bytes(row["checkpoint"])))
            meta_obj = _decode_sqlite_checkpoint_metadata(saver, row["metadata"])
            cfg: RunnableConfig = {
                "configurable": {
                    "thread_id": dst_tid,
                    "checkpoint_ns": ns,
                    **({"checkpoint_id": parent_id} if parent_id else {}),
                }
            }
            channel_versions = cp_obj.get("channel_versions") or {}
            saver.put(cfg, cp_obj, meta_obj, channel_versions)
            imported_count += 1

        if "writes" in ck_tables:
            w_cols = _sqlite_columns(ck_db, "writes")
            has_task_path = "task_path" in w_cols
            for w in ck_db.execute(
                f"""SELECT checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value,
                           {'task_path' if has_task_path else "'' AS task_path"}
                    FROM writes
                    WHERE thread_id = ?
                    ORDER BY checkpoint_ns ASC, checkpoint_id ASC, task_id ASC, idx ASC""",
                (src_thread_id,),
            ):
                pg_conn.execute(
                    """INSERT INTO checkpoint_writes (
                           thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
                           channel, type, blob, task_path
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        dst_tid,
                        str(w["checkpoint_ns"] or ""),
                        str(w["checkpoint_id"]),
                        str(w["task_id"]),
                        int(w["idx"]),
                        str(w["channel"]),
                        str(w["type"]) if w["type"] is not None else None,
                        bytes(w["value"]),
                        str(w["task_path"] or ""),
                    ),
                )
    return imported_count


def _migrate_single_checkpoint_file(
    pg_conn: psycopg.Connection[DictRow],
    saver: PostgresSaver,
    ckpt_file: Path,
    thread_id: str,
    lease: str,
) -> int:
    dst_tid = f"{thread_id}:{lease}"
    existing_snap = _snapshot_pg_checkpoint_branch(pg_conn, dst_tid)
    if existing_snap == ([], [], []):
        return _write_checkpoint_file_to_branch(pg_conn, saver, ckpt_file, thread_id, dst_tid)

    # Target already contains checkpoint data for dst_tid: verify 100% content equality
    # across checkpoints, checkpoint_blobs, and checkpoint_writes via rolled-back savepoint.
    staged_snap: tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]]] = (
        [],
        [],
        [],
    )
    with suppress(_RollbackCheckpointProbe), pg_conn.transaction():
        _delete_pg_checkpoint_branch(pg_conn, dst_tid)
        _write_checkpoint_file_to_branch(pg_conn, saver, ckpt_file, thread_id, dst_tid)
        staged_snap = _snapshot_pg_checkpoint_branch(pg_conn, dst_tid)
        raise _RollbackCheckpointProbe

    if existing_snap != staged_snap:
        raise ImportConflictError(
            f"Checkpoint content conflict on PostgreSQL branch thread_id={dst_tid!r}: "
            f"existing checkpoints/blobs/writes differ from SQLite source"
        )
    return 0


def import_sqlite_workspace(
    store: Store,
    sqlite_path: Path,
    *,
    _after_sequence_hook: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Migrate a complete stopped SQLite workspace and reachable checkpoints into PostgreSQL."""
    resolved_path = sqlite_path.expanduser().resolve()
    if not resolved_path.is_file():
        raise ImportPreFlightError(f"SQLite source file does not exist: {resolved_path}")

    # 1. Schema-only initialization (never seed default owner/general rows — PG-01)
    with store.import_target():
        return _import_prepared(store, resolved_path, _after_sequence_hook)


def _import_prepared(
    store: Store,
    resolved_path: Path,
    _after_sequence_hook: Callable[[str, str], None] | None,
) -> dict[str, Any]:

    # Pre-verify all 12 owned sequences resolve non-null before any mutation (PG-04, PG-09, PG-14)
    seq_names: dict[tuple[str, str], str] = {}
    with store.connection() as db:
        for tbl, col in OWNED_SEQUENCES:
            seq_row = db.execute(
                "SELECT pg_get_serial_sequence(%s, %s) AS seq_name",
                (tbl, col),
            ).fetchone()
            if seq_row is None or not seq_row["seq_name"]:
                raise ImportPreFlightError(
                    f"Missing owned PostgreSQL sequence for {tbl}.{col}"
                )
            seq_names[(tbl, col)] = str(seq_row["seq_name"])

    with closing(
        sqlite3.connect(f"{resolved_path.as_uri()}?mode=ro", uri=True)
    ) as src:
        src.row_factory = sqlite3.Row
        tables = _sqlite_tables(src)
        if "workspaces" not in tables or "users" not in tables:
            raise ImportPreFlightError("Source SQLite database is missing core workspace tables")

        # 2. Pre-flight active-lease checks
        if "runs" in tables:
            live_runs = [
                str(r["id"])
                for r in src.execute("SELECT id FROM runs WHERE state = 'running'")
            ]
            if live_runs:
                raise ImportPreFlightError(
                    f"Refusing import while runs hold active 'running' leases: {live_runs}"
                )
        if "event_channels" in tables and "lease" in _sqlite_columns(src, "event_channels"):
            live_channels = [
                str(r["id"])
                for r in src.execute("SELECT id FROM event_channels WHERE lease IS NOT NULL")
            ]
            if live_channels:
                raise ImportPreFlightError(
                    f"Refusing import while event_channels hold active leases: {live_channels}"
                )

        # 3. Exhaustive active Fernet ciphertext validation (PG-13)
        verified_secrets = _validate_all_ciphertexts(src, tables)

        # 4. Extract durable history backfills and verify reachable checkpoints (PG-02, PG-03, PG-16)
        hist = _extract_history(src, tables)
        reachable_ckpts = _discover_and_verify_checkpoints(resolved_path, src, tables, hist)

        # 5. Pre-provision all historical UTC monthly run_events partitions (PG-06)
        part_timestamps: list[float] = []
        if "run_events" in tables:
            bounds_row = src.execute(
                "SELECT MIN(created) AS min_c, MAX(created) AS max_c FROM run_events"
            ).fetchone()
            if bounds_row and bounds_row["min_c"] is not None and bounds_row["max_c"] is not None:
                start_ym = utc_month_for_timestamp(float(bounds_row["min_c"]))
                end_ym = utc_month_for_timestamp(float(bounds_row["max_c"]))
                cur_y, cur_m = start_ym
                while (cur_y, cur_m) <= end_ym:
                    part_timestamps.append(utc_month_bounds(cur_y, cur_m)[0] + 60.0)
                    cur_y, cur_m = shift_utc_month(cur_y, cur_m, 1)

        inserted_counts: dict[str, int] = {}
        ckpt_root = resolved_path.parent / f"{resolved_path.name}.checkpoints"

        # 6. Single atomic PostgreSQL transaction for rows, checkpoints, and sequence RESTART
        with store.connection(True) as tx_wrap:
            pg_conn = tx_wrap._conn
            pg_conn.execute(
                "SET LOCAL lock_timeout = '30s'; "
                "SET LOCAL statement_timeout = '0'; "
                "SET LOCAL idle_in_transaction_session_timeout = '300s';",
                prepare=False,
            )
            if part_timestamps:
                ensure_run_events_partitions_on_conn(
                    tx_wrap, part_timestamps, cache=store.db.provisioned_months
                )
            src_ws_ids = {str(r["id"]) for r in src.execute("SELECT id FROM workspaces")}
            src_user_ids = {str(r["id"]) for r in src.execute("SELECT id FROM users")}
            src_usernames = {str(r["username"]) for r in src.execute("SELECT username FROM users")}

            extra_ws = [
                str(r["id"])
                for r in pg_conn.execute("SELECT id FROM workspaces")
                if str(r["id"]) not in src_ws_ids
            ]
            if extra_ws:
                raise ImportConflictError(
                    f"Target PostgreSQL database contains unexpected workspace(s): {extra_ws}"
                )
            extra_users = [
                (str(r["id"]), str(r["username"]))
                for r in pg_conn.execute("SELECT id, username FROM users")
                if str(r["id"]) not in src_user_ids or str(r["username"]) not in src_usernames
            ]
            if extra_users:
                raise ImportConflictError(
                    f"Target PostgreSQL database contains conflicting user account(s): {extra_users}"
                )

            def put_row(
                tbl: str,
                pks: Sequence[str],
                data: dict[str, Any],
                *,
                jcols: frozenset[str] = frozenset(),
                skip_cmp: frozenset[str] = frozenset(),
            ) -> None:
                added = _insert_or_verify_row(
                    pg_conn,
                    tbl,
                    pks,
                    data,
                    json_cols=jcols,
                    skip_compare_cols=skip_cmp,
                )
                inserted_counts[tbl] = inserted_counts.get(tbl, 0) + (1 if added else 0)

            for r in src.execute("SELECT id FROM workspaces ORDER BY rowid ASC"):
                put_row("workspaces", ("id",), {"id": str(r["id"])})

            u_cols = _sqlite_columns(src, "users")
            for r in src.execute("SELECT rowid AS _rid, * FROM users ORDER BY rowid ASC"):
                put_row(
                    "users",
                    ("id",),
                    {
                        "seq": int(r["_rid"]),
                        "id": str(r["id"]),
                        "ws": str(r["ws"]),
                        "username": str(r["username"]),
                        "password": str(r["password"]),
                        "locale": str(r["locale"]) if "locale" in u_cols and r["locale"] else "en",
                    },
                    skip_cmp=frozenset({"seq"}),
                )

            if "sessions" in tables:
                for r in src.execute("SELECT * FROM sessions ORDER BY rowid ASC"):
                    put_row(
                        "sessions",
                        ("token",),
                        {
                            "token": str(r["token"]),
                            "user": str(r["user"]),
                            "expires": float(r["expires"]),
                        },
                    )

            if "routers" in tables:
                for r in src.execute("SELECT * FROM routers ORDER BY rowid ASC"):
                    put_row(
                        "routers",
                        ("id",),
                        {"id": str(r["id"]), "ws": str(r["ws"]), "owner": str(r["owner"])},
                    )

            user_ver_row = src.execute("PRAGMA user_version").fetchone()
            sqlite_user_version = int(user_ver_row[0]) if user_ver_row is not None else 0
            latest_version_names: dict[str, str] = {}
            if "versions" in tables:
                for vr in src.execute(
                    "SELECT agent, name FROM versions ORDER BY agent ASC, version ASC"
                ):
                    latest_version_names[str(vr["agent"])] = str(vr["name"])

            if "agents" in tables:
                a_cols = _sqlite_columns(src, "agents")
                for r in src.execute("SELECT rowid AS _rid, * FROM agents ORDER BY rowid ASC"):
                    aid = str(r["id"])
                    disp = (
                        str(r["display_name"])
                        if "display_name" in a_cols and r["display_name"] is not None
                        else latest_version_names.get(aid, aid)
                    )
                    put_row(
                        "agents",
                        ("id",),
                        {
                            "seq": int(r["_rid"]),
                            "id": aid,
                            "ws": str(r["ws"]),
                            "owner": str(r["owner"]),
                            "display_name": disp,
                        },
                        skip_cmp=frozenset({"seq"}),
                    )

            if "agent_catalog_revisions" in tables:
                for r in src.execute("SELECT * FROM agent_catalog_revisions ORDER BY rowid ASC"):
                    put_row(
                        "agent_catalog_revisions",
                        ("ws",),
                        {"ws": str(r["ws"]), "revision": int(r["revision"])},
                    )

            if "versions" in tables:
                legacy_weather_prompt = (
                    "Help the user with their request. For weather ask for the city "
                    "if missing, then query current conditions."
                )
                for r in src.execute("SELECT * FROM versions ORDER BY agent ASC, version ASC"):
                    v_agent = str(r["agent"])
                    v_instr = str(r["instructions"])
                    v_tools = list(_parse_json(r["tools"], []))
                    if sqlite_user_version in (1, 2):
                        v_tools = [t for t in v_tools if t not in RETIRED_TOOL_NAMES]
                        if v_agent == "general" and v_instr == legacy_weather_prompt:
                            v_instr = "Help the user with their request."
                    put_row(
                        "versions",
                        ("agent", "version"),
                        {
                            "agent": v_agent,
                            "version": int(r["version"]),
                            "name": str(r["name"]),
                            "instructions": v_instr,
                            "system_tools": None,
                            "tools": v_tools,
                            "model": str(r["model"]),
                        },
                        jcols=frozenset({"tools", "system_tools"}),
                    )

            if "version_delegates" in tables:
                for r in src.execute(
                    "SELECT * FROM version_delegates ORDER BY agent ASC, version ASC, delegate ASC"
                ):
                    put_row(
                        "version_delegates",
                        ("agent", "version", "delegate"),
                        {
                            "agent": str(r["agent"]),
                            "version": int(r["version"]),
                            "delegate": str(r["delegate"]),
                        },
                    )

            if "model_connections" in tables:
                for r in src.execute("SELECT * FROM model_connections ORDER BY rowid ASC"):
                    put_row(
                        "model_connections",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "ws": str(r["ws"]),
                            "current_revision": int(r["current_revision"]),
                        },
                    )

            if "model_connection_revisions" in tables:
                mcr_cols = _sqlite_columns(src, "model_connection_revisions")
                for r in src.execute(
                    "SELECT * FROM model_connection_revisions ORDER BY revision ASC"
                ):
                    put_row(
                        "model_connection_revisions",
                        ("revision",),
                        {
                            "revision": int(r["revision"]),
                            "connection": str(r["connection"]),
                            "name": str(r["name"]),
                            "base_url": str(r["base_url"]),
                            "model": str(r["model"]),
                            "secret": bytes(r["secret"]) if r["secret"] is not None else None,
                            "context_window": int(r["context_window"])
                            if "context_window" in mcr_cols and r["context_window"] is not None
                            else 128000,
                        },
                    )

            if "workspace_model_defaults" in tables:
                for r in src.execute("SELECT * FROM workspace_model_defaults ORDER BY ws ASC"):
                    put_row(
                        "workspace_model_defaults",
                        ("ws",),
                        {"ws": str(r["ws"]), "connection": str(r["connection"])},
                    )

            if "version_model_connections" in tables:
                for r in src.execute(
                    "SELECT * FROM version_model_connections ORDER BY agent ASC, version ASC"
                ):
                    put_row(
                        "version_model_connections",
                        ("agent", "version"),
                        {
                            "agent": str(r["agent"]),
                            "version": int(r["version"]),
                            "connection": str(r["connection"]),
                        },
                    )

            if "model_revision_prices" in tables:
                for r in src.execute("SELECT * FROM model_revision_prices ORDER BY revision ASC"):
                    put_row(
                        "model_revision_prices",
                        ("revision",),
                        {
                            "revision": int(r["revision"]),
                            "input_rate": float(r["input_rate"])
                            if r["input_rate"] is not None
                            else None,
                            "cached_rate": float(r["cached_rate"])
                            if r["cached_rate"] is not None
                            else None,
                            "output_rate": float(r["output_rate"])
                            if r["output_rate"] is not None
                            else None,
                        },
                    )

            if "version_reasoning_policy" in tables:
                for r in src.execute(
                    "SELECT * FROM version_reasoning_policy ORDER BY agent ASC, version ASC"
                ):
                    put_row(
                        "version_reasoning_policy",
                        ("agent", "version"),
                        {
                            "agent": str(r["agent"]),
                            "version": int(r["version"]),
                            "api_compatibility": str(r["api_compatibility"]),
                            "reasoning_enabled": bool(r["reasoning_enabled"]),
                            "reasoning_effort": str(r["reasoning_effort"]),
                            "fallback_connection": str(r["fallback_connection"])
                            if r["fallback_connection"] is not None
                            else None,
                            "max_input_tokens": int(r["max_input_tokens"]),
                            "max_model_calls": int(r["max_model_calls"]),
                            "max_run_seconds": int(r["max_run_seconds"]),
                        },
                    )

            if "model_cooldowns" in tables:
                for r in src.execute("SELECT * FROM model_cooldowns ORDER BY scope ASC"):
                    put_row(
                        "model_cooldowns",
                        ("scope",),
                        {
                            "scope": str(r["scope"]),
                            "reason": str(r["reason"]),
                            "until": float(r["until"]),
                        },
                    )

            if "skill_releases" in tables:
                for r in src.execute("SELECT * FROM skill_releases ORDER BY rowid ASC"):
                    put_row(
                        "skill_releases",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "ws": str(r["ws"]),
                            "name": str(r["name"]),
                            "version": int(r["version"]),
                            "description": str(r["description"]),
                            "digest": str(r["digest"]),
                            "files": dict(_parse_json(r["files"], {})),
                        },
                        jcols=frozenset({"files"}),
                    )

            if "version_skills" in tables:
                for r in src.execute(
                    "SELECT * FROM version_skills ORDER BY agent ASC, version ASC, release ASC"
                ):
                    put_row(
                        "version_skills",
                        ("agent", "version", "release"),
                        {
                            "agent": str(r["agent"]),
                            "version": int(r["version"]),
                            "release": str(r["release"]),
                        },
                    )

            if "plugin_wheels" in tables:
                for r in src.execute("SELECT rowid AS _rid, * FROM plugin_wheels ORDER BY rowid ASC"):
                    put_row(
                        "plugin_wheels",
                        ("digest",),
                        {
                            "seq": int(r["_rid"]),
                            "digest": str(r["digest"]),
                            "name": str(r["name"]),
                            "version": str(r["version"]),
                            "filename": str(r["filename"]),
                            "content": bytes(r["content"]),
                            "manifest": _parse_jsonb_optional(r["manifest"]),
                            "published": bool(r["published"]),
                        },
                        jcols=frozenset({"manifest"}),
                        skip_cmp=frozenset({"seq"}),
                    )

            if "plugin_workers" in tables:
                for r in src.execute("SELECT * FROM plugin_workers ORDER BY worker_id ASC"):
                    put_row(
                        "plugin_workers",
                        ("worker_id",),
                        {
                            "worker_id": str(r["worker_id"]),
                            "instance": str(r["instance"]),
                            "phase": str(r["phase"]),
                            "last_seen": float(r["last_seen"]),
                        },
                    )

            if "plugin_instances" in tables:
                for r in src.execute(
                    "SELECT * FROM plugin_instances ORDER BY worker_id ASC, instance ASC"
                ):
                    put_row(
                        "plugin_instances",
                        ("worker_id", "instance"),
                        {"worker_id": str(r["worker_id"]), "instance": str(r["instance"])},
                    )

            if "plugin_installs" in tables:
                pi_cols = _sqlite_columns(src, "plugin_installs")
                for r in src.execute("SELECT rowid AS _rid, * FROM plugin_installs ORDER BY rowid ASC"):
                    put_row(
                        "plugin_installs",
                        ("digest", "worker_id", "instance"),
                        {
                            "seq": int(r["_rid"]),
                            "digest": str(r["digest"]),
                            "worker_id": str(r["worker_id"]),
                            "instance": str(r["instance"]),
                            "target": bool(r["target"]),
                            "status": str(r["status"]),
                            "error": str(r["error"]) if r["error"] is not None else None,
                            "attempt": int(r["attempt"])
                            if "attempt" in pi_cols and r["attempt"] is not None
                            else 1,
                        },
                        skip_cmp=frozenset({"seq"}),
                    )

            if "plugin_tools" in tables:
                for r in src.execute("SELECT * FROM plugin_tools ORDER BY id ASC"):
                    put_row(
                        "plugin_tools",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "digest": str(r["digest"]),
                            "definition": dict(_parse_json(r["definition"], {})),
                        },
                        jcols=frozenset({"definition"}),
                    )

            if "mcp_servers" in tables:
                ms_cols = _sqlite_columns(src, "mcp_servers")
                for r in src.execute("SELECT * FROM mcp_servers ORDER BY rowid ASC"):
                    put_row(
                        "mcp_servers",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "ws": str(r["ws"]),
                            "name": str(r["name"]),
                            "url": str(r["url"]),
                            "auth": str(r["auth"]),
                            "github": bool(r["github"]),
                            "client_id": str(r["client_id"])
                            if r["client_id"] is not None
                            else None,
                            "client_secret": bytes(r["client_secret"])
                            if r["client_secret"] is not None
                            else None,
                            "callback": str(r["callback"]) if r["callback"] is not None else None,
                            "shared_secret": bytes(r["shared_secret"])
                            if "shared_secret" in ms_cols and r["shared_secret"] is not None
                            else None,
                            "shared_revision": str(r["shared_revision"])
                            if "shared_revision" in ms_cols and r["shared_revision"] is not None
                            else None,
                            "deleted": bool(r["deleted"]) if "deleted" in ms_cols else False,
                        },
                    )

            if "mcp_server_guidance" in tables:
                for r in src.execute("SELECT * FROM mcp_server_guidance ORDER BY server ASC"):
                    put_row(
                        "mcp_server_guidance",
                        ("server",),
                        {"server": str(r["server"]), "instructions": str(r["instructions"])},
                    )

            if "mcp_oauth_settings" in tables:
                for r in src.execute("SELECT * FROM mcp_oauth_settings ORDER BY server ASC"):
                    put_row(
                        "mcp_oauth_settings",
                        ("server",),
                        {
                            "server": str(r["server"]),
                            "issuer": str(r["issuer"]),
                            "scope": str(r["scope"]),
                        },
                    )

            if "mcp_tools" in tables:
                mt_cols = _sqlite_columns(src, "mcp_tools")
                for r in src.execute("SELECT * FROM mcp_tools ORDER BY id ASC"):
                    put_row(
                        "mcp_tools",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "server": str(r["server"]),
                            "name": str(r["name"]),
                            "description": str(r["description"]),
                            "schema": dict(_parse_json(r["schema"], {})),
                            "active": bool(r["active"]),
                            "read_only": bool(r["read_only"])
                            if "read_only" in mt_cols
                            else False,
                        },
                        jcols=frozenset({"schema"}),
                    )

            if "mcp_credentials" in tables:
                for r in src.execute(
                    "SELECT * FROM mcp_credentials ORDER BY server ASC, member ASC"
                ):
                    put_row(
                        "mcp_credentials",
                        ("server", "member"),
                        {
                            "server": str(r["server"]),
                            "member": str(r["member"]),
                            "secret": bytes(r["secret"]),
                            "revision": str(r["revision"]),
                        },
                    )

            if "mcp_accounts" in tables:
                for r in src.execute("SELECT * FROM mcp_accounts ORDER BY server ASC, member ASC"):
                    put_row(
                        "mcp_accounts",
                        ("server", "member"),
                        {
                            "server": str(r["server"]),
                            "member": str(r["member"]),
                            "login": str(r["login"]),
                        },
                    )

            if "mcp_catalog_revision" in tables:
                for r in src.execute("SELECT * FROM mcp_catalog_revision ORDER BY id ASC"):
                    put_row(
                        "mcp_catalog_revision",
                        ("id",),
                        {"id": int(r["id"]), "revision": int(r["revision"])},
                    )

            pending_route_tasks = (
                {str(pr["task"]) for pr in src.execute("SELECT task FROM pending_routes")}
                if "pending_routes" in tables
                else set()
            )
            pending_route_runs = (
                {str(pr["run"]) for pr in src.execute("SELECT run FROM pending_routes")}
                if "pending_routes" in tables
                else set()
            )
            version_names: dict[tuple[str, int], str] = (
                {
                    (str(vr["agent"]), int(vr["version"])): str(vr["name"])
                    for vr in src.execute("SELECT agent, version, name FROM versions")
                }
                if "versions" in tables
                else {}
            )

            task_meta_by_id: dict[str, tuple[str, float, str, str, int]] = {}
            if "tasks" in tables:
                t_cols = _sqlite_columns(src, "tasks")
                for r in src.execute("SELECT * FROM tasks ORDER BY rowid ASC"):
                    tid = str(r["id"])
                    t_owner = str(r["owner"])
                    t_created = float(r["created"])
                    t_model = str(r["model"])
                    t_agent = str(r["agent_id"])
                    t_ver = int(r["version"])
                    task_meta_by_id[tid] = (t_owner, t_created, t_model, t_agent, t_ver)
                    put_row(
                        "tasks",
                        ("id",),
                        {
                            "id": tid,
                            "thread_id": str(r["thread_id"]),
                            "router_id": str(r["router_id"]),
                            "ws": str(r["ws"]),
                            "owner": t_owner,
                            "agent_id": t_agent,
                            "version": t_ver,
                            "model": t_model,
                            "title": str(r["title"]),
                            "status": str(r["status"]),
                            "question_id": str(r["question_id"])
                            if r["question_id"] is not None
                            else None,
                            "created": t_created,
                            "rubric": str(r["rubric"])
                            if "rubric" in t_cols and r["rubric"] is not None
                            else None,
                        },
                    )
                    if tid not in pending_route_tasks:
                        t_vname = version_names.get((t_agent, t_ver), t_agent)
                        put_row(
                            "task_agents",
                            ("task", "agent_id"),
                            {
                                "task": tid,
                                "agent_id": t_agent,
                                "version": t_ver,
                                "handle": allocate_handle(t_vname, t_agent, ()),
                                "role_in_task": "peer",
                                "active": True,
                                "added_by": t_owner,
                                "created": t_created,
                            },
                        )

            if "task_members" in tables:
                for r in src.execute("SELECT * FROM task_members ORDER BY task ASC, member ASC"):
                    put_row(
                        "task_members",
                        ("member", "task"),
                        {"member": str(r["member"]), "task": str(r["task"])},
                    )
            elif task_meta_by_id:
                for tid, (t_owner, _tc, _tm, _ta, _tv) in sorted(task_meta_by_id.items()):
                    put_row(
                        "task_members",
                        ("member", "task"),
                        {"member": t_owner, "task": tid},
                    )

            if "task_delegate_versions" in tables:
                tdv_cols = _sqlite_columns(src, "task_delegate_versions")
                for r in src.execute(
                    "SELECT * FROM task_delegate_versions ORDER BY task ASC, delegate ASC"
                ):
                    tdv_task = str(r["task"])
                    tdv_parent = (
                        str(r["parent_agent"])
                        if "parent_agent" in tdv_cols and r["parent_agent"] is not None
                        else task_meta_by_id[tdv_task][3]
                    )
                    put_row(
                        "task_delegate_versions",
                        ("task", "parent_agent", "delegate"),
                        {
                            "task": tdv_task,
                            "parent_agent": tdv_parent,
                            "delegate": str(r["delegate"]),
                            "version": int(r["version"]),
                            "subagent_name": str(r["subagent_name"])
                            if "subagent_name" in tdv_cols and r["subagent_name"] is not None
                            else None,
                        },
                    )

            active_runs_for_binding: list[tuple[str, str]] = []
            run_author_by_id: dict[str, str] = {}
            run_agent_by_id: dict[str, str | None] = {}
            run_rows_by_task: dict[str, list[tuple[int, str, str, str | None]]] = {}
            if "runs" in tables:
                r_cols = _sqlite_columns(src, "runs")
                for r in src.execute("SELECT * FROM runs ORDER BY seq ASC"):
                    rid = str(r["id"])
                    rtid = str(r["task"])
                    rstate = str(r["state"])
                    rseq = int(r["seq"])
                    if rstate in ("queued", "running", "awaiting_children"):
                        active_runs_for_binding.append((rid, rtid))
                    rb = hist.runs.get(rid, _RunBackfill())
                    r_author = (
                        str(r["author"])
                        if "author" in r_cols and r["author"] is not None
                        else task_meta_by_id[rtid][0]
                    )
                    run_author_by_id[rid] = r_author
                    r_mode = (
                        str(r["mode"])
                        if "mode" in r_cols and r["mode"] is not None
                        else "normal"
                    )
                    is_unbound_route = rid in pending_route_runs or (
                        rtid in pending_route_tasks and r_mode != "stage_plan"
                    )
                    r_agent_id: str | None = (
                        None
                        if (is_unbound_route or r_mode in ("stage_plan", "channel_ingest"))
                        else task_meta_by_id[rtid][3]
                    )
                    r_version: int | None = (
                        None if r_agent_id is None else task_meta_by_id[rtid][4]
                    )
                    run_agent_by_id[rid] = r_agent_id
                    run_rows_by_task.setdefault(rtid, []).append(
                        (rseq, rid, rstate, rb.question_id)
                    )
                    put_row(
                        "runs",
                        ("seq",),
                        {
                            "seq": rseq,
                            "id": rid,
                            "task": rtid,
                            "ws": str(r["ws"]),
                            "author": r_author,
                            "request_id": str(r["request_id"]),
                            "input": str(r["input"]),
                            "state": rstate,
                            "lease": str(r["lease"]) if r["lease"] is not None else None,
                            "lease_until": float(r["lease_until"])
                            if r["lease_until"] is not None
                            else None,
                            "reasoning_effort": str(r["reasoning_effort"])
                            if "reasoning_effort" in r_cols
                            and r["reasoning_effort"] is not None
                            else None,
                            "mode": r_mode,
                            "attempts": rb.attempts,
                            "first_started_at": rb.first_started_at,
                            "question_id": rb.question_id,
                            "answered_interrupt_id": rb.answered_interrupt_id,
                            "rubric": rb.rubric,
                            "has_rubric": rb.has_rubric,
                            "error_code": rb.error_code,
                            "failed_checkpoint_ref": rb.failed_checkpoint_ref,
                            "resumed_from_run": rb.resumed_from_run,
                            "requests_logged": rb.requests_logged,
                            "agent_id": r_agent_id,
                            "version": r_version,
                            "initiating_user": r_author,
                        },
                        jcols=frozenset({"failed_checkpoint_ref"}),
                    )

            existing_bindings: set[tuple[str, str]] = set()
            if "run_model_bindings" in tables:
                for r in src.execute(
                    "SELECT * FROM run_model_bindings ORDER BY run ASC, stage ASC"
                ):
                    b_run = str(r["run"])
                    b_stage = str(r["stage"])
                    existing_bindings.add((b_run, b_stage))
                    put_row(
                        "run_model_bindings",
                        ("run", "stage"),
                        {
                            "run": b_run,
                            "stage": b_stage,
                            "revision": int(r["revision"])
                            if r["revision"] is not None
                            else None,
                            "model": str(r["model"]),
                        },
                    )
            if sqlite_user_version in (1, 2, 3) and active_runs_for_binding:
                pending_route_tasks = (
                    {str(pr["task"]) for pr in src.execute("SELECT task FROM pending_routes")}
                    if "pending_routes" in tables
                    else set()
                )
                for b_run, b_task in active_runs_for_binding:
                    b_stage = "router" if b_task in pending_route_tasks else "agent"
                    if (b_run, b_stage) not in existing_bindings and b_task in task_meta_by_id:
                        b_model = (
                            store.cfg.default_model
                            if b_stage == "router"
                            else task_meta_by_id[b_task][2]
                        )
                        put_row(
                            "run_model_bindings",
                            ("run", "stage"),
                            {
                                "run": b_run,
                                "stage": b_stage,
                                "revision": None,
                                "model": b_model,
                            },
                        )

            for (run_id, model_name), count in sorted(hist.model_requests.items()):
                put_row(
                    "run_model_requests",
                    ("run", "model"),
                    {"run": run_id, "model": model_name, "count": count},
                )

            first_user_msg_seq_by_run: dict[str, int] = {}
            if "messages" in tables:
                m_cols = _sqlite_columns(src, "messages")
                legacy_ev_ts: dict[tuple[str, str], float] = {}
                if "created" not in m_cols and "run_events" in tables:
                    for er in src.execute("SELECT run, kind, created FROM run_events"):
                        ek = str(er["kind"])
                        er_id = str(er["run"])
                        ets = float(er["created"])
                        if ek == "queued":
                            key = (er_id, "user")
                            legacy_ev_ts[key] = max(legacy_ev_ts.get(key, -math.inf), ets)
                        elif ek in ("waiting", "failed", "completed"):
                            key = (er_id, "assistant")
                            legacy_ev_ts[key] = max(legacy_ev_ts.get(key, -math.inf), ets)
                for r in src.execute("SELECT * FROM messages ORDER BY seq ASC"):
                    m_seq = int(r["seq"])
                    m_task = str(r["task"])
                    m_run = str(r["run"])
                    m_role = str(r["role"])
                    if m_role == "user" and m_run not in first_user_msg_seq_by_run:
                        first_user_msg_seq_by_run[m_run] = m_seq
                    mb = hist.messages.get(m_seq, _MessageBackfill())
                    if "created" in m_cols:
                        m_created = float(r["created"]) if r["created"] is not None else None
                        m_tsrc = (
                            str(r["time_source"])
                            if "time_source" in m_cols and r["time_source"] is not None
                            else "sent"
                        )
                    else:
                        ev_time = legacy_ev_ts.get((m_run, m_role))
                        if ev_time is not None:
                            m_created = ev_time
                            m_tsrc = "event"
                        elif m_task in task_meta_by_id:
                            m_created = task_meta_by_id[m_task][1]
                            m_tsrc = "publication"
                        else:
                            m_created = None
                            m_tsrc = "sent"
                    m_speaker_user = run_author_by_id.get(m_run) if m_role == "user" else None
                    m_speaker_agent = (
                        run_agent_by_id.get(m_run)
                        or (task_meta_by_id[m_task][3] if m_task in task_meta_by_id else None)
                        if m_role == "assistant"
                        else None
                    )
                    put_row(
                        "messages",
                        ("seq",),
                        {
                            "seq": m_seq,
                            "task": m_task,
                            "run": m_run,
                            "role": m_role,
                            "text": str(r["text"]),
                            "created": m_created,
                            "time_source": m_tsrc,
                            "unverified": mb.unverified,
                            "failure_error": mb.failure_error,
                            "rubric_result": mb.rubric_result,
                            "speaker_user": m_speaker_user,
                            "speaker_agent": m_speaker_agent,
                        },
                        jcols=frozenset({"rubric_result"}),
                    )

            if "thread_checkpoints" in tables:
                for r in src.execute("SELECT * FROM thread_checkpoints ORDER BY task ASC"):
                    tid = str(r["task"])
                    intr = str(r["interrupt_id"]) if r["interrupt_id"] is not None else None
                    cb = hist.checkpoints.get(tid) if intr is not None else None
                    put_row(
                        "thread_checkpoints",
                        ("task", "agent_id"),
                        {
                            "task": tid,
                            "agent_id": task_meta_by_id[tid][3],
                            "checkpoint_ref": dict(_parse_json(r["checkpoint_ref"], {})),
                            "interrupt_id": intr,
                            "input_seq": int(r["input_seq"]),
                            "question_id": cb.question_id if cb else None,
                            "question_options": cb.question_options if cb else None,
                            "pending_questions": cb.pending_questions if cb else None,
                        },
                        jcols=frozenset(
                            {"checkpoint_ref", "question_options", "pending_questions"}
                        ),
                    )

            if "tool_calls" in tables:
                tc_cols = _sqlite_columns(src, "tool_calls")
                mcp_snap_by_ws_tool: dict[tuple[str, str], tuple[str, str]] = {}
                if "mcp_tools" in tables and "mcp_servers" in tables:
                    for mr in src.execute(
                        """SELECT s.ws, mt.id AS tool_id, s.name AS srv_name, mt.name AS rem_name
                           FROM mcp_tools mt
                           JOIN mcp_servers s ON s.id = mt.server"""
                    ):
                        mcp_snap_by_ws_tool[(str(mr["ws"]), str(mr["tool_id"]))] = (
                            str(mr["srv_name"]),
                            str(mr["rem_name"]),
                        )
                run_ws_map = (
                    {str(rr["id"]): str(rr["ws"]) for rr in src.execute("SELECT id, ws FROM runs")}
                    if "runs" in tables
                    else {}
                )
                for r in src.execute("SELECT * FROM tool_calls ORDER BY seq ASC"):
                    tc_run = str(r["run"])
                    tc_name = str(r["name"])
                    tc_fw = bool(r["framework"]) if "framework" in tc_cols else False
                    tc_srv = (
                        str(r["server_name"])
                        if "server_name" in tc_cols and r["server_name"] is not None
                        else None
                    )
                    tc_rem = (
                        str(r["remote_name"])
                        if "remote_name" in tc_cols and r["remote_name"] is not None
                        else None
                    )
                    if not tc_fw and (tc_srv is None or tc_rem is None):
                        fb_srv, fb_rem = mcp_snap_by_ws_tool.get(
                            (run_ws_map.get(tc_run, ""), tc_name), (None, None)
                        )
                        if tc_srv is None:
                            tc_srv = fb_srv
                        if tc_rem is None:
                            tc_rem = fb_rem
                    put_row(
                        "tool_calls",
                        ("seq",),
                        {
                            "seq": int(r["seq"]),
                            "run": tc_run,
                            "name": tc_name,
                            "args": _parse_jsonb_required(r["args"], {}),
                            "result": _parse_jsonb_required(r["result"], None),
                            "status": str(r["status"]),
                            "model_turn": str(r["model_turn"])
                            if "model_turn" in tc_cols and r["model_turn"] is not None
                            else None,
                            "call_id": str(r["call_id"])
                            if "call_id" in tc_cols and r["call_id"] is not None
                            else None,
                            "framework": tc_fw,
                            "server_name": tc_srv,
                            "remote_name": tc_rem,
                        },
                        jcols=frozenset({"args", "result"}),
                    )

            if "model_calls" in tables:
                mc_cols = _sqlite_columns(src, "model_calls")
                for r in src.execute("SELECT rowid AS _rid, * FROM model_calls ORDER BY rowid ASC"):
                    put_row(
                        "model_calls",
                        ("run", "id"),
                        {
                            "seq": int(r["_rid"]),
                            "id": str(r["id"]),
                            "run": str(r["run"]),
                            "model": str(r["model"]),
                            "input": int(r["input"]) if r["input"] is not None else None,
                            "output": int(r["output"]) if r["output"] is not None else None,
                            "cached_input": int(r["cached_input"])
                            if "cached_input" in mc_cols and r["cached_input"] is not None
                            else None,
                            "price_revision": int(r["price_revision"])
                            if "price_revision" in mc_cols and r["price_revision"] is not None
                            else None,
                        },
                        skip_cmp=frozenset({"seq"}),
                    )

            if "pending_routes" in tables:
                for r in src.execute("SELECT * FROM pending_routes ORDER BY run ASC"):
                    pr_run = str(r["run"])
                    put_row(
                        "pending_routes",
                        ("run",),
                        {
                            "run": pr_run,
                            "task": str(r["task"]),
                            "candidates": list(_parse_json(r["candidates"], [])),
                            "route_scope": "task_assign",
                            "message_seq": first_user_msg_seq_by_run.get(pr_run),
                        },
                        jcols=frozenset({"candidates"}),
                    )

            if "pending_tool_writes" in tables:
                ptw_cols = _sqlite_columns(src, "pending_tool_writes")
                for r in src.execute(
                    "SELECT * FROM pending_tool_writes ORDER BY task ASC, call_key ASC"
                ):
                    put_row(
                        "pending_tool_writes",
                        ("task", "call_key"),
                        {
                            "task": str(r["task"]),
                            "call_key": str(r["call_key"]),
                            "run": str(r["run"]),
                            "tool": str(r["tool"]),
                            "idempotency_key": str(r["idempotency_key"]),
                            "state": str(r["state"]),
                            "result_json": _parse_jsonb_optional(r["result_json"]),
                            "updated_at": float(r["updated_at"]),
                            "args_hash": str(r["args_hash"])
                            if "args_hash" in ptw_cols and r["args_hash"] is not None
                            else None,
                        },
                        jcols=frozenset({"result_json"}),
                    )

            if "delegation_batches" in tables:
                for r in src.execute("SELECT * FROM delegation_batches ORDER BY dispatch_run ASC"):
                    put_row(
                        "delegation_batches",
                        ("dispatch_run",),
                        {
                            "dispatch_run": str(r["dispatch_run"]),
                            "parent_task": str(r["parent_task"]),
                            "synthesis_run": str(r["synthesis_run"])
                            if r["synthesis_run"] is not None
                            else None,
                        },
                    )

            if "delegation_questions" in tables:
                for r in src.execute(
                    "SELECT * FROM delegation_questions ORDER BY batch ASC, position ASC"
                ):
                    put_row(
                        "delegation_questions",
                        ("question_id",),
                        {
                            "question_id": str(r["question_id"]),
                            "batch": str(r["batch"]),
                            "interrupt_id": str(r["interrupt_id"]),
                            "position": int(r["position"]),
                            "prompt": str(r["prompt"]),
                            "options": list(_parse_json(r["options"], [])),
                            "reply_run": str(r["reply_run"])
                            if r["reply_run"] is not None
                            else None,
                        },
                        jcols=frozenset({"options"}),
                    )

            if "delegated_tasks" in tables:
                for r in src.execute(
                    "SELECT * FROM delegated_tasks ORDER BY batch ASC, position ASC"
                ):
                    put_row(
                        "delegated_tasks",
                        ("child_task",),
                        {
                            "child_task": str(r["child_task"]),
                            "batch": str(r["batch"]),
                            "position": int(r["position"]),
                            "outcome_run": str(r["outcome_run"])
                            if r["outcome_run"] is not None
                            else None,
                        },
                    )

            if "mcp_consents" in tables:
                for r in src.execute("SELECT * FROM mcp_consents ORDER BY state ASC"):
                    put_row(
                        "mcp_consents",
                        ("state",),
                        {
                            "state": str(r["state"]),
                            "server": str(r["server"]),
                            "member": str(r["member"]),
                            "verifier": bytes(r["verifier"]),
                            "token_url": str(r["token_url"]),
                            "resource": str(r["resource"]),
                            "thread": str(r["thread"]),
                            "question": str(r["question"])
                            if r["question"] is not None
                            else None,
                            "expires": float(r["expires"]),
                        },
                    )

            if "mcp_view_choices" in tables:
                for r in src.execute(
                    "SELECT * FROM mcp_view_choices ORDER BY member ASC, thread ASC, server ASC"
                ):
                    put_row(
                        "mcp_view_choices",
                        ("member", "thread", "server"),
                        {
                            "member": str(r["member"]),
                            "thread": str(r["thread"]),
                            "server": str(r["server"]),
                        },
                    )

            if "mcp_waits" in tables:
                mw_cols = _sqlite_columns(src, "mcp_waits")
                for r in src.execute("SELECT rowid AS _rid, * FROM mcp_waits ORDER BY rowid ASC"):
                    mw_task = str(r["task"])
                    mw_q = str(r["question"])
                    mw_agent = (
                        task_meta_by_id[mw_task][3] if mw_task in task_meta_by_id else None
                    )
                    task_runs = run_rows_by_task.get(mw_task, [])
                    matched_run: str | None = None
                    for _rseq, rid, _rstate, rqid in reversed(task_runs):
                        if rqid == mw_q:
                            matched_run = rid
                            break
                    if matched_run is None:
                        for _rseq, rid, rstate, _rqid in reversed(task_runs):
                            if rstate == "waiting":
                                matched_run = rid
                                break
                    put_row(
                        "mcp_waits",
                        ("question",),
                        {
                            "seq": int(r["_rid"]),
                            "question": mw_q,
                            "task": mw_task,
                            "server": str(r["server"]),
                            "member": str(r["member"]),
                            "invalidated": bool(r["invalidated"])
                            if "invalidated" in mw_cols
                            else False,
                            "agent_id": mw_agent,
                            "run": matched_run,
                        },
                        skip_cmp=frozenset({"seq"}),
                    )

            if "event_channels" in tables:
                for r in src.execute("SELECT * FROM event_channels ORDER BY created ASC, id ASC"):
                    put_row(
                        "event_channels",
                        ("id",),
                        {
                            "id": str(r["id"]),
                            "ws": str(r["ws"]),
                            "provider": str(r["provider"]),
                            "name": str(r["name"]),
                            "agent_id": str(r["agent_id"]),
                            "trigger_handle": str(r["trigger_handle"]),
                            "events": list(_parse_json(r["events"], [])),
                            "repositories": list(_parse_json(r["repositories"], [])),
                            "secret": bytes(r["secret"]),
                            "secret_revision": str(r["secret_revision"]),
                            "interval_seconds": int(r["interval_seconds"]),
                            "enabled": bool(r["enabled"]),
                            "error": str(r["error"]) if r["error"] is not None else None,
                            "next_due": float(r["next_due"]),
                            "last_sync": float(r["last_sync"])
                            if r["last_sync"] is not None
                            else None,
                            "lease": None,
                            "lease_until": None,
                            "created": float(r["created"]),
                        },
                        jcols=frozenset({"events", "repositories"}),
                    )

            if "channel_cursors" in tables:
                for r in src.execute(
                    "SELECT * FROM channel_cursors ORDER BY channel ASC, repo ASC, feed ASC"
                ):
                    put_row(
                        "channel_cursors",
                        ("channel", "repo", "feed"),
                        {
                            "channel": str(r["channel"]),
                            "repo": str(r["repo"]),
                            "feed": str(r["feed"]),
                            "baseline_ts": float(r["baseline_ts"]),
                            "cursor_ts": float(r["cursor_ts"]),
                        },
                    )

            if "channel_threads" in tables:
                for r in src.execute(
                    "SELECT * FROM channel_threads ORDER BY ws ASC, provider ASC, repo ASC, item_number ASC"
                ):
                    put_row(
                        "channel_threads",
                        ("ws", "provider", "repo", "item_number"),
                        {
                            "ws": str(r["ws"]),
                            "provider": str(r["provider"]),
                            "repo": str(r["repo"]),
                            "item_number": int(r["item_number"]),
                            "item_kind": str(r["item_kind"]),
                            "task": str(r["task"]),
                            "created": float(r["created"]),
                        },
                    )

            if "channel_events" in tables:
                for r in src.execute(
                    "SELECT rowid AS _rid, * FROM channel_events ORDER BY rowid ASC"
                ):
                    put_row(
                        "channel_events",
                        ("ws", "provider", "repo", "event_key"),
                        {
                            "seq": int(r["_rid"]),
                            "ws": str(r["ws"]),
                            "provider": str(r["provider"]),
                            "repo": str(r["repo"]),
                            "event_key": str(r["event_key"]),
                            "deferred_task": str(r["deferred_task"])
                            if r["deferred_task"] is not None
                            else None,
                            "deferred_author": str(r["deferred_author"])
                            if r["deferred_author"] is not None
                            else None,
                            "deferred_prompt": str(r["deferred_prompt"])
                            if r["deferred_prompt"] is not None
                            else None,
                            "created": float(r["created"]),
                        },
                        skip_cmp=frozenset({"seq"}),
                    )

            if "run_events" in tables:
                for r in src.execute("SELECT * FROM run_events ORDER BY seq ASC"):
                    ev_ts = float(r["created"])
                    ensure_run_events_partitions_on_conn(
                        tx_wrap, (ev_ts,), cache=store.db.provisioned_months
                    )
                    put_row(
                        "run_events",
                        ("created", "seq"),
                        {
                            "seq": int(r["seq"]),
                            "run": str(r["run"]),
                            "created": ev_ts,
                            "kind": str(r["kind"]),
                            "data": _parse_jsonb_required(r["data"], {}),
                        },
                        jcols=frozenset({"data"}),
                    )

            # 7. Transfer all reachable LangGraph checkpoints into PostgresSaver (PG-02)
            expected_branch_tids = {
                f"{thread_id}:{lease}" for _tid, thread_id, lease in reachable_ckpts
            }
            for ck_tbl in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                stray_tids = [
                    str(r["thread_id"])
                    for r in pg_conn.execute(
                        sql.SQL("SELECT DISTINCT thread_id FROM {t}").format(
                            t=sql.Identifier(ck_tbl)
                        )
                    )
                    if str(r["thread_id"]) not in expected_branch_tids
                ]
                if stray_tids:
                    raise ImportConflictError(
                        f"Target PostgreSQL table {ck_tbl!r} contains unexpected checkpoint branch(es): "
                        f"{stray_tids}"
                    )
            saver = PostgresSaver(pg_conn)
            imported_checkpoints = 0
            for _tid, thread_id, lease in reachable_ckpts:
                ckpt_file = ckpt_root / thread_id / f"{lease}.sqlite3"
                imported_checkpoints += _migrate_single_checkpoint_file(
                    pg_conn, saver, ckpt_file, thread_id, lease
                )

            # 8. Transactional sequence watermark sync via ALTER SEQUENCE ... RESTART WITH ... (PG-04, PG-09, PG-14)
            watermarks: dict[str, int] = {}
            for tbl, col in OWNED_SEQUENCES:
                pg_conn.execute(
                    sql.SQL("LOCK TABLE {t} IN EXCLUSIVE MODE").format(t=sql.Identifier(tbl))
                )
                max_row = pg_conn.execute(
                    sql.SQL("SELECT MAX({c}) AS max_v FROM {t}").format(
                        c=sql.Identifier(col), t=sql.Identifier(tbl)
                    )
                ).fetchone()
                if max_row is not None and max_row["max_v"] is not None:
                    max_val = int(max_row["max_v"])
                    raw_seq = seq_names[(tbl, col)]
                    seq_parts = [p.strip('"') for p in raw_seq.split(".")]
                    seq_ident = sql.SQL(".").join(sql.Identifier(p) for p in seq_parts)
                    state_row = pg_conn.execute(
                        sql.SQL("SELECT last_value, is_called FROM {s}").format(s=seq_ident)
                    ).fetchone()
                    assert state_row is not None
                    cur_next = int(state_row["last_value"]) + (
                        1 if bool(state_row["is_called"]) else 0
                    )
                    target_next = max(cur_next, max_val + 1)
                    pg_conn.execute(
                        sql.SQL("ALTER SEQUENCE {s} RESTART WITH {n}").format(
                            s=seq_ident, n=sql.Literal(target_next)
                        )
                    )
                    watermarks[f"{tbl}.{col}"] = target_next
                if _after_sequence_hook is not None:
                    _after_sequence_hook(tbl, col)
            if deployment.deployed():
                deployment.publish_ready(tx_wrap, "import")

    return {
        "inserted_rows": inserted_counts,
        "reachable_checkpoint_branches": len(reachable_ckpts),
        "imported_checkpoints": imported_checkpoints,
        "verified_secrets": verified_secrets,
        "sequence_next_values": watermarks,
    }
