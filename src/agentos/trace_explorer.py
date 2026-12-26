"""Read-only trace metadata and task comparisons. Never load diagnostic payloads."""

import time
from collections import defaultdict
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, Field

from .db import TxConn
from .metering import measure, run_measurements
from .redaction import redact_text, redact_value
from .store import Problem, Row, Store
from .telemetry import run_trace_id
from .watchdog import aggregate_task_watchdog_summary

PAGE_SIZE = 10
TaskState = Literal["", "queued", "running", "completed", "failed", "waiting", "awaiting_children"]
WatchdogFilter = Literal["", "intervened", "paused", "observed"]


class RunSelection(BaseModel):
    tasks: list[Annotated[str, Field(min_length=1, max_length=180)]] = Field(
        min_length=1, max_length=20
    )


class Selection(BaseModel):
    tasks: list[Annotated[str, Field(min_length=1, max_length=180)]] = Field(
        min_length=2, max_length=20
    )


def _runs(
    db: TxConn,
    user: Row,
    *,
    tasks: list[str] | None = None,
    q: str = "",
    state: str = "",
    days: int = 0,
    watchdog: str = "",
    before: int | None = None,
) -> dict[str, list[Row]]:
    # A channel grant replaces ordinary membership, including for a delegated task.
    admin, repos = Store._authorized_channel_scope(user)
    filters = ["r.ws = %s", "r.mode <> 'channel_ingest'"]
    args: list[object] = [user["ws"], user["ws"], user["id"], admin, user["id"], list(repos)]
    filters.append("""(
        (ct.task IS NULL AND EXISTS (
            SELECT 1 FROM effective_task_members m WHERE m.task=t.id AND m.member=%s
        )) OR (ct.task IS NOT NULL AND (%s OR t.owner=%s OR ct.repo=ANY(%s::text[])))
    )""")
    if tasks:
        filters.append("t.id=ANY(%s::text[])")
        args.append(tasks)
    if state:
        filters.append("t.status=%s")
        args.append(state)
    if days:
        filters.append("COALESCE(r.queued_at,t.created)>=%s")
        args.append(time.time() - days * 86400)
    if watchdog == "intervened":
        filters.append("COALESCE((r.watchdog_summary->>'action_count')::integer, 0) > 0")
    elif watchdog == "paused":
        filters.append("COALESCE((r.watchdog_summary->>'paused')::boolean, FALSE)")
    elif watchdog == "observed":
        filters.append(
            """(
                COALESCE((r.watchdog_summary->>'observed_count')::integer, 0) > 0
                AND NOT EXISTS (
                    SELECT 1 FROM runs r2
                    WHERE r2.task = r.task
                      AND r2.mode <> 'channel_ingest'
                      AND COALESCE((r2.watchdog_summary->>'action_count')::integer, 0) > 0
                )
            )"""
        )
    if q:
        filters.append("""(strpos(lower(concat_ws(' ', t.title, COALESCE(a.display_name, 'Router'), t.model,
                         t.id, t.thread_id, r.trace_id)),lower(%s))>0 OR r.id=%s
                     OR EXISTS (SELECT 1 FROM model_calls mc WHERE mc.run=r.id
                                AND strpos(lower(mc.model),lower(%s))>0))""")
        args.extend([q, q, q])
    # Filter the group, not individual runs, so older runs cannot reappear on later pages.
    cursor = "HAVING max(r.seq) < %s" if before else ""
    if before:
        args.append(before)
    args.append(None if tasks else PAGE_SIZE + 1)
    hits = "array_agg(r.seq)" if (q or days or watchdog) else "NULL::bigint[]"
    # Apply access and pagination before reading complete run histories and their metrics.
    rows = db.execute(
        f"""WITH attr AS (
            SELECT r.*,
                   CASE
                       WHEN r.agent_id IS NOT NULL THEN r.agent_id
                       WHEN r.mode NOT IN ('stage_plan', 'channel_ingest')
                        AND NOT EXISTS (SELECT 1 FROM pending_routes pr WHERE pr.run = r.id)
                        AND (
                            EXISTS (
                                SELECT 1 FROM run_model_bindings b
                                WHERE b.run = r.id AND b.stage = 'agent'
                            )
                            OR NOT EXISTS (
                                SELECT 1 FROM run_model_bindings b
                                WHERE b.run = r.id
                            )
                        )
                       THEN t.agent_id
                       ELSE NULL
                   END AS eff_agent_id
            FROM runs r
            JOIN tasks t ON t.id = r.task AND t.ws = r.ws
            WHERE r.ws = %s AND r.mode <> 'channel_ingest' AND NOT COALESCE(t.is_eval, FALSE)
        ), matched AS MATERIALIZED (
            SELECT r.task, max(r.seq) AS latest, {hits} AS hits,
                   max(ct.github_state) AS github_state, max(ct.provider) AS channel_provider,
                   max(ct.item_kind) AS channel_item_kind
            FROM attr r JOIN tasks t ON t.id=r.task AND t.ws=r.ws
            LEFT JOIN agents a ON a.id=r.eff_agent_id AND a.ws=t.ws
            LEFT JOIN delegation_links l ON l.child_task=t.id
            LEFT JOIN channel_threads ct ON ct.task=COALESCE(l.parent_task,t.id)
            WHERE {" AND ".join(filters)}
            GROUP BY r.task {cursor}
            ORDER BY latest DESC LIMIT %s
        ), page AS (
            SELECT g.latest, g.github_state, g.channel_provider, g.channel_item_kind,
                   (g.hits IS NULL OR r.seq=ANY(g.hits)) AS matched,
                   r.seq, r.id AS run_id, r.mode AS run_mode, r.trace_id, r.state, r.task AS task_id,
                   t.thread_id, t.title, t.status AS task_status,
                   r.eff_agent_id AS agent_id,
                   CASE
                       WHEN r.eff_agent_id IS NULL OR r.mode = 'stage_plan' THEN 'router'
                       ELSE 'agent'
                   END AS executor_kind,
                   CASE
                       WHEN r.eff_agent_id IS NULL OR r.mode = 'stage_plan' THEN 'Router'
                       ELSE COALESCE(a.display_name, r.eff_agent_id)
                   END AS agent,
                   t.model, COALESCE(r.queued_at,t.created) AS queued_at, r.first_started_at,
                   r.watchdog_summary,
                   COALESCE(r.committed_lease,r.lease) AS lease
            FROM matched g JOIN tasks t ON t.id=g.task
            JOIN attr r ON r.task=t.id AND r.ws=t.ws
            LEFT JOIN agents a ON a.id=r.eff_agent_id AND a.ws=t.ws
        )
        SELECT p.*, s.spans, s.turns, s.duration_ms, m.receipts, m.tokens,
               m.models, e.finished,
               (COALESCE(m.incomplete,FALSE) OR m.receipts < COALESCE(
                  (SELECT sum(q.count) FROM run_model_requests q WHERE q.run=p.run_id),0)
               ) AS incomplete
        FROM page p
        CROSS JOIN LATERAL (
            SELECT count(*) AS spans,
                   count(*) FILTER (WHERE operation='chat') AS turns,
                   max(duration_ms) FILTER (WHERE stage='run' AND parent_span_id IS NULL)
                       AS duration_ms
            FROM trace_spans
            WHERE run=p.run_id AND task=p.task_id AND status <> 'superseded'
              AND lease=COALESCE(p.lease, (
                  SELECT x.lease FROM trace_spans x WHERE x.run=p.run_id
                  ORDER BY x.attempt DESC, x.lease DESC LIMIT 1
              ))
        ) s
        CROSS JOIN LATERAL (
            SELECT count(*) AS receipts, array_agg(DISTINCT model ORDER BY model) AS models,
                   sum(COALESCE(input,0)+COALESCE(output,0))
                       FILTER (WHERE input IS NOT NULL OR output IS NOT NULL) AS tokens,
                   bool_or(input IS NULL OR output IS NULL) AS incomplete
            FROM model_calls WHERE run=p.run_id
        ) m
        LEFT JOIN LATERAL (
            SELECT max(created) AS finished FROM run_events
            WHERE run=p.run_id AND kind=p.state AND s.spans=0
              AND p.state IN ('completed','failed','waiting','awaiting_children','continued','cancelled')
        ) e ON TRUE
        ORDER BY p.latest DESC, p.seq ASC""",
        args,
    )
    result: dict[str, list[Row]] = defaultdict(list)
    for record in rows:
        row = dict(record)
        row.pop("lease")
        run_id = row["run_id"]
        row["trace_id"] = row["trace_id"] or run_trace_id(run_id)
        row["title"] = redact_text(row["title"])
        row["agent"] = redact_text(row["agent"])
        row["model"] = redact_text(", ".join(row.pop("models") or [row["model"]]))
        receipts = row.pop("receipts")
        started = row.pop("first_started_at")
        finished = row.pop("finished")
        row["estimated"] = False
        if not row["spans"]:
            row["turns"] = receipts or None
            if started is not None and finished is not None and finished >= started:
                row["duration_ms"] = round((finished - started) * 1000)
            row["estimated"] = bool(receipts or row["duration_ms"] is not None)
        wd_raw = row.pop("watchdog_summary", None)
        if isinstance(wd_raw, dict) and wd_raw.get("coverage"):
            clean_wd = redact_value(dict(wd_raw))
            assert isinstance(clean_wd, dict)
            row["watchdog"] = {**clean_wd, "trace_id": row["trace_id"]}
        else:
            row["watchdog"] = {
                "coverage": "unavailable",
                "observed_count": 0,
                "action_count": 0,
                "highest_action": None,
                "primary_reason": None,
                "outcome": None,
                "decision_id": None,
                "trace_id": row["trace_id"],
                "paused": False,
            }
        result[row["task_id"]].append(row)
    for task_runs in result.values():
        for idx_r, r_item in enumerate(task_runs):
            wd_obj = r_item["watchdog"]
            if (
                wd_obj.get("paused")
                and wd_obj.get("outcome") in (None, "waiting")
                and idx_r < len(task_runs) - 1
            ):
                wd_obj["outcome"] = "resumed"
    return result


def _task_summary(runs: list[Row]) -> Row:
    def total(key: str) -> int | None:
        values = [r[key] for r in runs]
        return None if None in values else sum(values)

    latest = runs[-1]
    tokens = [r["tokens"] for r in runs if r["tokens"] is not None]
    exec_agents = list(dict.fromkeys(r["agent"] for r in runs if r.get("executor_kind") != "router"))
    task_agent_label = ", ".join(exec_agents) if exec_agents else latest["agent"]
    return {
        **{
            k: latest[k]
            for k in (
                "task_id",
                "thread_id",
                "title",
                "task_status",
                "github_state",
                "channel_provider",
                "channel_item_kind",
                "trace_id",
                "queued_at",
            )
        },
        "agent": task_agent_label,
        "model": ", ".join(dict.fromkeys(r["model"] for r in runs)),
        "runs": len(runs),
        "turns": total("turns"),
        "duration_ms": total("duration_ms"),
        "estimated": any(r["estimated"] for r in runs),
        "tokens": sum(tokens) if tokens else None,
        "incomplete": any(r["incomplete"] for r in runs),
        "watchdog": aggregate_task_watchdog_summary([r["watchdog"] for r in runs]),
    }


def _task_row(runs: list[Row]) -> Row:
    fields = (
        "trace_id",
        "state",
        "agent",
        "agent_id",
        "executor_kind",
        "model",
        "queued_at",
        "matched",
        "spans",
        "turns",
        "tokens",
        "incomplete",
        "duration_ms",
        "estimated",
        "watchdog",
    )
    return {
        **_task_summary(runs),
        "traces": [{key: r[key] for key in fields} for r in runs],
    }


def _compare(db: TxConn, task_id: str, runs: list[Row]) -> Row:
    usage = measure(db, task=task_id, exclude_ingest=True)
    failures = db.execute(
        """SELECT count(*) AS n FROM tool_calls c JOIN runs r ON r.id=c.run
           WHERE r.task=%s AND r.mode <> 'channel_ingest' AND c.status='failed'""",
        (task_id,),
    ).fetchone()
    assert failures is not None

    def reported(key: str) -> int | None:
        values = [getattr(m, key) for m in usage.models if m.calls]
        return (
            sum(v for v in values if v is not None) if any(v is not None for v in values) else None
        )

    return {
        **_task_summary(runs),
        "partial": usage.partial,
        "input": reported("input"),
        "output": reported("output"),
        "cached_input": usage.cached_input,
        "uncached_input": usage.uncached_input,
        "cache_partial": usage.cache_partial,
        "tool_calls": usage.tool_calls,
        "tool_failures": failures["n"],
        "estimated_usd": usage.estimated_usd,
        "price_partial": usage.priced_calls < usage.model_calls or usage.partial,
    }


def mount_trace_explorer(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    @app.get("/api/observability/traces")
    def search(
        user: Annotated[Row, Depends(auth)],
        q: Annotated[str, Query(max_length=200)] = "",
        state: TaskState = "",
        days: Annotated[int, Query(ge=0, le=3650)] = 0,
        watchdog: WatchdogFilter = "",
        before: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    ) -> Row:
        if "\x00" in q:
            raise Problem(422, "invalid_input")
        with store.connection() as db:
            grouped = _runs(
                db,
                user,
                q=q.strip(),
                state=state,
                days=days,
                watchdog=watchdog,
                before=before,
            )
        groups = list(grouped.values())
        cursor = groups[PAGE_SIZE - 1][0]["latest"] if len(groups) > PAGE_SIZE else None
        return {"items": [_task_row(runs) for runs in groups[:PAGE_SIZE]], "next": cursor}

    @app.post("/api/observability/traces/runs")
    def executions(body: RunSelection, user: Annotated[Row, Depends(auth)]) -> Row:
        ids = list(dict.fromkeys(body.tasks))
        if any("\x00" in key for key in ids):
            raise Problem(422, "invalid_input")
        with store.connection() as db:
            grouped = _runs(db, user, tasks=ids)
            if len(grouped) != len(ids):
                raise Problem(404, "not_found")
            metrics = run_measurements(
                db, [r["run_id"] for runs in grouped.values() for r in runs]
            )
        rows = []
        for key in ids:
            runs = grouped[key]
            task = _task_row(runs)
            for i, (run, trace) in enumerate(zip(runs, task["traces"], strict=True)):
                rows.append({
                    **trace,
                    **metrics[run["run_id"]],
                    "number": i + 1,
                    "latest_run": i == len(runs) - 1,
                    "task_id": key,
                    "task_status": task["task_status"],
                    "github_state": task["github_state"],
                    "channel_provider": task["channel_provider"],
                    "channel_item_kind": task["channel_item_kind"],
                    "title": task["title"],
                    "thread_id": task["thread_id"],
                    "agent": run["agent"],
                    "agent_id": run["agent_id"],
                    "executor_kind": run["executor_kind"],
                })
        return {"items": rows}

    @app.post("/api/observability/traces/compare")
    def compare(body: Selection, user: Annotated[Row, Depends(auth)]) -> Row:
        ids = list(dict.fromkeys(body.tasks))
        if len(ids) < 2 or any("\x00" in key for key in ids):
            raise Problem(422, "invalid_input")
        with store.connection() as db:
            grouped = _runs(db, user, tasks=ids)
            if len(grouped) != len(ids):
                raise Problem(404, "not_found")
            return {"items": [_compare(db, key, grouped[key]) for key in ids]}
