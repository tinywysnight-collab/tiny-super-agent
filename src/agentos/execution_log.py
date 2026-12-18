"""Durable partitioned run events and execution-log assembly."""

from __future__ import annotations

import time
from typing import Any

import psycopg

from .db import TxConn, ensure_run_events_partitions_on_conn, jsonb, utc_month_for_timestamp
from .telemetry import run_trace_id

Data = dict[str, Any]


def record(
    db: TxConn,
    run: str,
    kind: str,
    data: Data,
    *,
    created: float | None = None,
) -> None:
    ts = created if created is not None else time.time()
    cache = db.database.provisioned_months if db.database is not None else None
    ensure_run_events_partitions_on_conn(db, (ts,), cache=cache)
    try:
        with db._conn.transaction():
            db.execute(
                "INSERT INTO run_events (run, created, kind, data) VALUES (%s, %s, %s, %s)",
                (run, ts, kind, jsonb(data)),
            )
    except psycopg.errors.CheckViolation:
        ym = utc_month_for_timestamp(ts)
        if cache is not None:
            cache.discard(ym)
        db._staged_partitions.discard(ym)
        ensure_run_events_partitions_on_conn(db, (ts,), cache=cache)
        db.execute(
            "INSERT INTO run_events (run, created, kind, data) VALUES (%s, %s, %s, %s)",
            (run, ts, kind, jsonb(data)),
        )


def execution_log(db: TxConn, task: str) -> list[Data]:
    runs: list[Data] = []
    for run in db.execute(
        "SELECT id, state, requests_logged, trace_id FROM runs WHERE task = %s ORDER BY seq",
        (task,),
    ):
        key = (run["id"],)
        events = [
            {"created": e["created"], "kind": e["kind"], "data": e["data"]}
            for e in db.execute(
                "SELECT created, kind, data FROM run_events WHERE run = %s ORDER BY seq",
                key,
            )
        ]
        legacy = not bool(run["requests_logged"]) and (
            not events or events[0]["kind"] != "queued"
        )
        receipts: list[Data] = []
        if legacy:
            receipts = [
                dict(r)
                for r in db.execute(
                    "SELECT id, model, input, output FROM model_calls WHERE run = %s ORDER BY seq",
                    key,
                )
            ]
        terminal = db.execute(
            "SELECT text FROM messages WHERE run = %s AND role = 'assistant' ORDER BY seq DESC LIMIT 1",
            key,
        ).fetchone()
        runs.append(
            {
                "run": run["id"],
                "trace_id": str(run["trace_id"] or run_trace_id(str(run["id"]))),
                "state": run["state"],
                "legacy": legacy,
                "events": events,
                "model_receipts": receipts,
                "error": terminal["text"] if terminal and run["state"] == "failed" else None,
            }
        )
    return runs
