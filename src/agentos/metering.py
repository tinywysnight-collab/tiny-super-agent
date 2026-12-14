"""Model attempts from the execution log and USD estimates from provider receipts."""

import sqlite3

from pydantic import BaseModel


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


def measure(
    db: sqlite3.Connection,
    *,
    workspace_member: tuple[str, str] | None = None,
    channel_scope: tuple[bool, tuple[str, ...]] | None = None,
    task: str | None = None,
    include_children: bool = False,
) -> Usage:
    if (workspace_member is None) == (task is None):
        raise ValueError("Exactly one usage scope is required")
    if workspace_member is not None:
        ws_id, member_id = workspace_member
        if channel_scope is None:
            scope = "r.ws=? AND r.task IN (SELECT task FROM effective_task_members WHERE member=?)"
            args: tuple[object, ...] = (ws_id, member_id)
        else:
            is_admin, allowed_repos = channel_scope
            if allowed_repos:
                placeholders = ",".join("?" for _ in allowed_repos)
                repo_pred = f"ct.repo IN ({placeholders})"
                repo_args: tuple[object, ...] = allowed_repos
            else:
                repo_pred = "0"
                repo_args = ()
            admin_flag = 1 if is_admin else 0
            scope = (
                "r.ws=? AND ("
                "(r.task IN (SELECT task FROM effective_task_members WHERE member=?) "
                "AND r.task NOT IN (SELECT task FROM channel_threads) "
                "AND r.task NOT IN ("
                "SELECT l.child_task FROM delegation_links l "
                "JOIN channel_threads ct ON ct.task=l.parent_task"
                ")) "
                "OR r.task IN ("
                "SELECT t.id FROM tasks t JOIN channel_threads ct ON ct.task=t.id "
                f"WHERE t.ws=? AND (? OR t.owner=? OR {repo_pred})"
                ") "
                "OR r.task IN ("
                "SELECT l.child_task FROM delegation_links l "
                "JOIN tasks t ON t.id=l.parent_task "
                "JOIN channel_threads ct ON ct.task=t.id "
                f"WHERE t.ws=? AND (? OR t.owner=? OR {repo_pred})"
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
            "(r.task=? OR r.task IN (SELECT child_task FROM delegation_links WHERE parent_task=?))"
        )
        args = (task, task)
    else:
        scope = "r.task=?"
        args = (task,)
    rows = db.execute(
        f"""WITH scoped_runs AS (SELECT r.id FROM runs r WHERE {scope}),
        receipts AS (
            SELECT m.*, MIN(m.input, m.cached_input) AS hits,
                   m.input - COALESCE(MIN(m.input,m.cached_input),0) AS ordinary,
                   p.input_rate,p.cached_rate,p.output_rate
            FROM model_calls m JOIN scoped_runs r ON r.id=m.run
            LEFT JOIN model_revision_prices p ON p.revision=m.price_revision
        ), observations AS (
            SELECT model, 1 AS receipt, 0 AS request, input, output, hits,
                   input-hits AS misses,
                   CASE WHEN price_revision IS NOT NULL AND input IS NOT NULL AND output IS NOT NULL THEN
                       (CASE WHEN ordinary=0 THEN 0 ELSE ordinary*input_rate END
                       + CASE WHEN COALESCE(hits,0)=0 THEN 0 ELSE hits*cached_rate END
                       + CASE WHEN output=0 THEN 0 ELSE output*output_rate END) / 1000000.0
                   END AS estimate
            FROM receipts
            UNION ALL
            SELECT json_extract(e.data,'$.model'), 0, 1, NULL, NULL, NULL, NULL, NULL
            FROM run_events e JOIN scoped_runs r ON r.id=e.run WHERE e.kind='model_request'
        )
        SELECT model,SUM(receipt) AS calls,SUM(request) AS requests,SUM(input) AS inp,SUM(output) AS out,
        SUM(hits) AS cached,SUM(misses) AS uncached,COUNT(hits) AS cache_reports,
        COUNT(estimate) AS priced,SUM(estimate) AS cost,
        COUNT(CASE WHEN input IS NOT NULL AND output IS NOT NULL THEN 1 END) AS known
        FROM observations GROUP BY model ORDER BY model""",
        args,
    )
    models = []
    partial = False
    for row in rows:
        partial |= row["known"] < row["calls"]
        models.append(
            ModelUsage(
                model=row["model"],
                requests=row["requests"],
                calls=row["calls"],
                input=row["inp"],
                output=row["out"],
                cached_input=row["cached"],
                uncached_input=row["uncached"],
                cache_partial=0 < row["cache_reports"] < row["calls"],
                priced_calls=row["priced"],
                estimated_usd=row["cost"],
            )
        )
    requests = sum(m.requests for m in models)
    # Receipts can report a different model name. Match their counts to requests within each run.
    coverage = db.execute(
        f"""WITH per_run AS (
            SELECT EXISTS(SELECT 1 FROM run_events WHERE run=r.id AND kind='queued') AS logged,
                   (SELECT COUNT(*) FROM run_events WHERE run=r.id AND kind='model_request') AS attempts,
                   (SELECT COUNT(*) FROM model_calls WHERE run=r.id) AS receipts
            FROM runs r WHERE {scope}
        )
        SELECT COUNT(*) FILTER (WHERE NOT logged) AS untracked_runs,
               COUNT(*) FILTER (WHERE attempts > receipts) AS missing_receipt_runs
        FROM per_run""",
        args,
    ).fetchone()
    requests_complete = coverage["untracked_runs"] == 0
    calls = sum(m.calls for m in models)
    known_calls = sum(m.priced_calls for m in models)
    known_tokens = any(m.input is not None or m.output is not None for m in models)
    tool_count = db.execute(
        f"SELECT COUNT(*) FROM tool_calls c JOIN runs r ON r.id=c.run WHERE {scope}", args
    ).fetchone()[0]
    return Usage(
        model_requests=requests,
        requests_complete=requests_complete,
        model_calls=calls,
        tool_calls=tool_count,
        total=sum((m.input or 0) + (m.output or 0) for m in models) if known_tokens else None,
        partial=known_tokens and (partial or coverage["missing_receipt_runs"] > 0),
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
            or coverage["missing_receipt_runs"] > 0
        ),
        estimated_usd=sum(m.estimated_usd or 0 for m in models)
        if known_calls or (requests_complete and not requests and not calls)
        else None,
        models=models,
    )
