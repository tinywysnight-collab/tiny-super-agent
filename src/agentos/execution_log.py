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


def peer_links(db: TxConn, task: str) -> dict[str, Data]:
    """Safe task-scoped references for both execution logs and authorized traces."""
    links: dict[str, Data] = {}
    for row in db.execute(
        """SELECT b.run, b.successor, p.batch_id, p.call_id, p.model_turn, p.mode,
                  p.error_code, COALESCE(jsonb_agg(jsonb_build_object(
                      'item_id', w.id, 'agent_id', w.assignee_agent, 'run_id', w.run_id,
                      'status', w.status, 'message_seq', w.peer_outcome->'message_seq',
                      'error_code', w.peer_outcome->'error_code'
                  ) ORDER BY w.ordinal) FILTER (WHERE w.id IS NOT NULL), '[]') AS items
           FROM peer_barriers b JOIN peer_batches p ON p.caller = b.run
           LEFT JOIN task_work_items w ON w.task = b.task AND w.batch_id = p.batch_id
           WHERE b.task = %s GROUP BY b.run, b.successor, p.batch_id
           ORDER BY b.run, array_position(b.call_order, p.call_id), p.call_id""",
        (task,),
    ):
        call = dict(row)
        caller = call.pop("run")
        link = links.setdefault(caller, {"peer_calls": []})
        link["continuation"] = call.pop("successor")
        link["peer_calls"].append(call)
    return links


def execution_log(db: TxConn, task: str) -> list[Data]:
    links = peer_links(db, task)
    runs: list[Data] = []
    for run in db.execute(
        """WITH attr AS (
               SELECT r.id, r.seq, r.state, r.mode, r.requests_logged, r.trace_id,
                      r.origin_run_id, r.resumed_from_run, r.peer_resume,
                      CASE
                          WHEN r.agent_id IS NOT NULL THEN r.agent_id
                          WHEN r.mode NOT IN ('stage_plan', 'channel_ingest')
                           AND NOT EXISTS (SELECT 1 FROM pending_routes pr WHERE pr.run = r.id)
                           AND (
                               EXISTS (SELECT 1 FROM run_model_bindings b WHERE b.run = r.id AND b.stage = 'agent')
                               OR NOT EXISTS (SELECT 1 FROM run_model_bindings b WHERE b.run = r.id)
                           )
                          THEN t.agent_id
                          ELSE NULL
                      END AS eff_agent_id,
                      r.task
               FROM runs r
               JOIN tasks t ON t.id = r.task
               WHERE r.task = %s
           )
           SELECT attr.id, attr.state, attr.mode, attr.requests_logged, attr.trace_id,
                  attr.origin_run_id, attr.resumed_from_run, attr.peer_resume, attr.eff_agent_id,
                  a.display_name AS agent_name,
                  ta.handle AS agent_handle
           FROM attr
           LEFT JOIN agents a ON a.id = attr.eff_agent_id
           LEFT JOIN task_agents ta ON ta.task = attr.task AND ta.agent_id = attr.eff_agent_id
           ORDER BY attr.seq""",
        (task,),
    ):
        key = (run["id"],)
        eff_agent_id = str(run["eff_agent_id"]) if run.get("eff_agent_id") else None
        run_mode = str(run.get("mode") or "normal")
        is_router = eff_agent_id is None or run_mode == "stage_plan"
        events = [
            {"seq": int(e["seq"]), "created": e["created"], "kind": e["kind"], "data": e["data"]}
            for e in db.execute(
                "SELECT seq, created, kind, data FROM run_events WHERE run = %s ORDER BY seq",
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
        historical_agent_name: str | None = None
        if not is_router:
            for ev in events:
                if ev.get("kind") in ("assigned", "queued"):
                    ev_data = ev.get("data")
                    if isinstance(ev_data, dict):
                        ev_ag = ev_data.get("agent")
                        if isinstance(ev_ag, str) and ev_ag and ev_ag != "Router":
                            historical_agent_name = ev_ag
                            if ev.get("kind") == "assigned":
                                break
        runs.append(
            {
                "run": run["id"],
                "origin_run_id": run["origin_run_id"],
                "resumed_from_run": run["resumed_from_run"],
                "peer_resume": run["peer_resume"],
                **links.get(run["id"], {}),
                "trace_id": str(run["trace_id"] or run_trace_id(str(run["id"]))),
                "state": run["state"],
                "mode": run_mode,
                "executor_kind": "router" if is_router else "agent",
                "agent_id": None if is_router else eff_agent_id,
                "agent": (
                    "Router"
                    if is_router
                    else str(historical_agent_name or run["agent_name"] or eff_agent_id)
                ),
                "agent_handle": (
                    None
                    if is_router
                    else (str(run["agent_handle"]) if run.get("agent_handle") else None)
                ),
                "legacy": legacy,
                "events": events,
                "model_receipts": receipts,
                "error": terminal["text"] if terminal and run["state"] == "failed" else None,
            }
        )
    return runs
