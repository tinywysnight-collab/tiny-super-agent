"""Durable model-request counts and NULL-safe USD estimates from provider receipts."""

from __future__ import annotations

from pydantic import BaseModel

from .db import TxConn


class CacheUsage(BaseModel):
    cached_input: int | None
    uncached_input: int | None
    cache_partial: bool


class ModelUsage(CacheUsage):
    model: str
    requests: int
    calls: int
    input: int | None
    output: int | None
    priced_calls: int
    estimated_usd: float | None


class Usage(CacheUsage):
    model_requests: int
    requests_complete: bool
    model_calls: int
    tool_calls: int
    total: int | None
    partial: bool
    priced_calls: int
    estimated_usd: float | None
    models: list[ModelUsage]
    pricing_basis: str = "connection-rates-usd-per-million"


# Keep billing rates and cache semantics identical for task and execution reports.
_OBSERVATIONS = """
        receipts AS (
            SELECT m.*,
                   CASE
                       WHEN m.input IS NOT NULL AND m.cached_input IS NOT NULL
                       THEN LEAST(m.input, m.cached_input)
                   END AS hits,
                   m.input - COALESCE(
                       CASE
                           WHEN m.input IS NOT NULL AND m.cached_input IS NOT NULL
                           THEN LEAST(m.input, m.cached_input)
                       END,
                       0
                   ) AS ordinary,
                   p.input_rate, p.cached_rate, p.output_rate
            FROM model_calls m
            JOIN scoped_runs r ON r.id = m.run
            LEFT JOIN model_revision_prices p ON p.revision = m.price_revision
        ), observations AS (
            SELECT run, model,
                   1 AS receipt,
                   0 AS request,
                   input,
                   output,
                   hits,
                   input - hits AS misses,
                   CASE
                       WHEN price_revision IS NOT NULL AND input IS NOT NULL AND output IS NOT NULL THEN
                           (CASE WHEN ordinary = 0 THEN 0 ELSE ordinary * input_rate END
                          + CASE WHEN COALESCE(hits, 0) = 0 THEN 0 ELSE hits * cached_rate END
                          + CASE WHEN output = 0 THEN 0 ELSE output * output_rate END) / 1000000.0
                   END AS estimate
            FROM receipts
            UNION ALL
            SELECT q.run, q.model,
                   0 AS receipt,
                   q.count AS request,
                   NULL::integer AS input,
                   NULL::integer AS output,
                   NULL::integer AS hits,
                   NULL::integer AS misses,
                   NULL::double precision AS estimate
            FROM run_model_requests q
            JOIN scoped_runs r ON r.id = q.run
            WHERE q.count > 0
        )
"""


def run_measurements(db: TxConn, ids: list[str]) -> dict[str, dict[str, object]]:
    """Batch read only authorized runs selected by the trace explorer."""
    rows = db.execute(
        f"""WITH scoped_runs AS (
            SELECT id, requests_logged, reasoning_effort FROM runs WHERE id=ANY(%s)
        ), {_OBSERVATIONS},
        usage AS (
            SELECT run, sum(input) AS input, sum(output) AS output, sum(hits) AS cached_input,
                   sum(misses) AS uncached_input, sum(receipt) AS model_calls,
                   sum(request) AS model_requests, sum(estimate) AS estimated_usd,
                   count(estimate)<sum(receipt) AS price_partial,
                   count(hits)<sum(receipt) AS cache_partial
            FROM observations GROUP BY run
        ), tools AS (
            SELECT run, count(*) AS calls, count(*) FILTER (WHERE status='failed') AS failures
            FROM tool_calls WHERE run IN (SELECT id FROM scoped_runs) GROUP BY run
        )
        SELECT r.id, u.input, u.output, u.cached_input, u.uncached_input, u.estimated_usd,
               u.price_partial, u.cache_partial, COALESCE(u.model_calls,0) AS model_calls,
               CASE WHEN r.requests_logged OR u.model_requests>0
                    THEN COALESCE(u.model_requests,0) END AS model_requests,
               r.requests_logged AS requests_complete,
               COALESCE(t.calls,0) AS tool_calls, COALESCE(t.failures,0) AS tool_failures,
               (SELECT count(*) FROM delegated_tasks WHERE batch=r.id) AS children,
               COALESCE((SELECT string_agg(DISTINCT e.data->>'reasoning_effort', ', ')
                         FROM run_events e WHERE e.run=r.id AND e.kind='model_request'
                         AND e.data->>'reasoning_effort' IN ('low','medium','high','max')),
                        r.reasoning_effort) AS effort
        FROM scoped_runs r LEFT JOIN usage u ON r.id=u.run LEFT JOIN tools t ON r.id=t.run""",
        (ids,),
    )
    result = {}
    for row in rows:
        values = dict(row)
        result[str(values.pop("id"))] = values
    return result


def measure(
    db: TxConn,
    *,
    workspace_member: tuple[str, str] | None = None,
    channel_scope: tuple[bool, tuple[str, ...]] | None = None,
    task: str | None = None,
    include_children: bool = False,
    exclude_ingest: bool = False,
) -> Usage:
    if (workspace_member is None) == (task is None):
        raise ValueError("Exactly one usage scope is required")
    if workspace_member is not None:
        ws_id, member_id = workspace_member
        if channel_scope is None:
            scope = "r.ws = %s AND r.task IN (SELECT task FROM effective_task_members WHERE member = %s)"
            args: tuple[object, ...] = (ws_id, member_id)
        else:
            is_admin, allowed_repos = channel_scope
            if allowed_repos:
                placeholders = ",".join("%s" for _ in allowed_repos)
                repo_pred = f"ct.repo IN ({placeholders})"
                repo_args: tuple[object, ...] = allowed_repos
            else:
                repo_pred = "FALSE"
                repo_args = ()
            admin_flag = bool(is_admin)
            scope = (
                "r.ws = %s AND ("
                "(r.task IN (SELECT task FROM effective_task_members WHERE member = %s) "
                "AND r.task NOT IN (SELECT task FROM channel_threads) "
                "AND r.task NOT IN ("
                "SELECT l.child_task FROM delegation_links l "
                "JOIN channel_threads ct ON ct.task = l.parent_task"
                ")) "
                "OR r.task IN ("
                "SELECT t.id FROM tasks t JOIN channel_threads ct ON ct.task = t.id "
                f"WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})"
                ") "
                "OR r.task IN ("
                "SELECT l.child_task FROM delegation_links l "
                "JOIN tasks t ON t.id = l.parent_task "
                "JOIN channel_threads ct ON ct.task = t.id "
                f"WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})"
                ")"
                ")"
            )
            args = (
                ws_id,
                member_id,
                ws_id,
                admin_flag,
                member_id,
                *repo_args,
                ws_id,
                admin_flag,
                member_id,
                *repo_args,
            )
    elif include_children:
        scope = (
            "(r.task = %s OR r.task IN (SELECT child_task FROM delegation_links WHERE parent_task = %s))"
        )
        args = (task, task)
    else:
        scope = "r.task = %s"
        args = (task,)

    if exclude_ingest:
        scope = f"({scope}) AND r.mode <> 'channel_ingest'"

    rows = db.execute(
        f"""WITH scoped_runs AS (
            SELECT r.id
            FROM runs r
            JOIN tasks _mt ON _mt.id = r.task
            WHERE NOT COALESCE(_mt.is_eval, FALSE) AND ({scope})
        ),
        {_OBSERVATIONS}
        SELECT model,
               SUM(receipt) AS calls,
               SUM(request) AS requests,
               SUM(input) AS inp,
               SUM(output) AS out,
               SUM(hits) AS cached,
               SUM(misses) AS uncached,
               COUNT(hits) AS cache_reports,
               COUNT(estimate) AS priced,
               SUM(estimate) AS cost,
               COUNT(CASE WHEN input IS NOT NULL AND output IS NOT NULL THEN 1 END) AS known
        FROM observations
        GROUP BY model
        ORDER BY model""",
        args,
    )
    models: list[ModelUsage] = []
    partial = False
    for row in rows:
        calls_cnt = int(row["calls"] or 0)
        known_cnt = int(row["known"] or 0)
        cache_reports_cnt = int(row["cache_reports"] or 0)
        partial |= known_cnt < calls_cnt
        models.append(
            ModelUsage(
                model=str(row["model"]),
                requests=int(row["requests"] or 0),
                calls=calls_cnt,
                input=int(row["inp"]) if row["inp"] is not None else None,
                output=int(row["out"]) if row["out"] is not None else None,
                cached_input=int(row["cached"]) if row["cached"] is not None else None,
                uncached_input=int(row["uncached"]) if row["uncached"] is not None else None,
                cache_partial=0 < cache_reports_cnt < calls_cnt,
                priced_calls=int(row["priced"] or 0),
                estimated_usd=float(row["cost"]) if row["cost"] is not None else None,
            )
        )
    requests = sum(m.requests for m in models)
    coverage = db.execute(
        f"""WITH per_run AS (
            SELECT r.requests_logged AS logged,
                   COALESCE((SELECT SUM(q.count) FROM run_model_requests q WHERE q.run = r.id), 0) AS attempts,
                   (SELECT COUNT(*) FROM model_calls WHERE run = r.id) AS receipts
            FROM runs r
            JOIN tasks _mt ON _mt.id = r.task
            WHERE NOT COALESCE(_mt.is_eval, FALSE) AND ({scope})
        )
        SELECT COUNT(*) FILTER (WHERE NOT logged) AS untracked_runs,
               COUNT(*) FILTER (WHERE attempts > receipts) AS missing_receipt_runs
        FROM per_run""",
        args,
    ).fetchone()
    assert coverage is not None
    untracked_runs = int(coverage["untracked_runs"] or 0)
    missing_receipt_runs = int(coverage["missing_receipt_runs"] or 0)
    requests_complete = untracked_runs == 0
    calls = sum(m.calls for m in models)
    known_calls = sum(m.priced_calls for m in models)
    known_tokens = any(m.input is not None or m.output is not None for m in models)
    tool_row = db.execute(
        f"SELECT COUNT(*) AS cnt FROM tool_calls c JOIN runs r ON r.id = c.run WHERE {scope}",
        args,
    ).fetchone()
    tool_count = int(tool_row["cnt"]) if tool_row is not None else 0
    return Usage(
        model_requests=requests,
        requests_complete=requests_complete,
        model_calls=calls,
        tool_calls=tool_count,
        total=sum((m.input or 0) + (m.output or 0) for m in models) if known_tokens else None,
        partial=known_tokens and (partial or missing_receipt_runs > 0),
        priced_calls=known_calls,
        cached_input=sum(m.cached_input or 0 for m in models)
        if any(m.cached_input is not None for m in models)
        else None,
        uncached_input=sum(m.uncached_input or 0 for m in models)
        if any(m.uncached_input is not None for m in models)
        else None,
        cache_partial=any(m.cached_input is not None for m in models)
        and (
            any(m.cache_partial or (m.calls and m.cached_input is None) for m in models)
            or missing_receipt_runs > 0
        ),
        estimated_usd=sum(m.estimated_usd or 0 for m in models)
        if known_calls or (requests_complete and not requests and not calls)
        else None,
        models=models,
    )
