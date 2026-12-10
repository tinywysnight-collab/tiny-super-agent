"""Model attempts from the execution log and USD estimates from provider receipts."""

import sqlite3

from pydantic import BaseModel

# Integer nanodollars per token: $1.40, $0.26 and $4.40 per million.
RATES = {"glm-5.4": (1400, 260, 4400)}


class ModelUsage(BaseModel):
    model: str
    requests: int
    calls: int
    input: int | None
    output: int | None
    cached_input: int
    priced_calls: int
    estimated_usd: float | None


class Usage(BaseModel):
    model_requests: int
    requests_complete: bool
    model_calls: int
    tool_calls: int
    total: int | None
    partial: bool
    priced_calls: int
    estimated_usd: float | None
    models: list[ModelUsage]
    pricing_basis: str = "zai-list-usd-2026-12-08"


def measure(
    db: sqlite3.Connection,
    *,
    workspace_member: tuple[str, str] | None = None,
    task: str | None = None,
    include_children: bool = False,
) -> Usage:
    if (workspace_member is None) == (task is None):
        raise ValueError("Exactly one usage scope is required")
    if workspace_member is not None:
        scope = "r.ws=? AND r.task IN (SELECT task FROM effective_task_members WHERE member=?)"
        args: tuple[str | None, ...] = workspace_member
    elif include_children:
        scope = "(r.task=? OR r.task IN (SELECT child_task FROM delegation_links WHERE parent_task=?))"
        args = (task, task)
    else:
        scope = "r.task=?"
        args = (task,)
    rows = db.execute(
        f"""WITH scoped_runs AS (SELECT r.id FROM runs r WHERE {scope}),
        observations AS (
            SELECT m.model, 1 AS receipt, 0 AS request, m.input, m.output, m.cached_input
            FROM model_calls m JOIN scoped_runs r ON r.id=m.run
            UNION ALL
            SELECT json_extract(e.data,'$.model'), 0, 1, NULL, NULL, NULL
            FROM run_events e JOIN scoped_runs r ON r.id=e.run WHERE e.kind='model_request'
        )
        SELECT model,SUM(receipt) AS calls,SUM(request) AS requests,SUM(input) AS inp,SUM(output) AS out,
        SUM(COALESCE(cached_input,0)) AS cached,
        COUNT(CASE WHEN input IS NOT NULL AND output IS NOT NULL THEN 1 END) AS known,
        SUM(CASE WHEN output IS NOT NULL THEN input END) AS priced_input,
        SUM(CASE WHEN input IS NOT NULL THEN output END) AS priced_output,
        SUM(CASE WHEN input IS NOT NULL AND output IS NOT NULL THEN MIN(input,COALESCE(cached_input,0)) END) AS priced_cached
        FROM observations GROUP BY model ORDER BY model""",
        args,
    )
    models = []
    cost = 0
    partial = False
    for row in rows:
        rate = RATES.get(row["model"].lower())
        priced = row["known"] if rate else 0
        value = None
        if rate and priced:
            cached = row["priced_cached"]
            value = (
                (row["priced_input"] - cached) * rate[0]
                + cached * rate[1]
                + row["priced_output"] * rate[2]
            )
            cost += value
        partial |= row["known"] < row["calls"]
        models.append(
            ModelUsage(
                model=row["model"],
                requests=row["requests"],
                calls=row["calls"],
                input=row["inp"],
                output=row["out"],
                cached_input=row["cached"],
                priced_calls=priced,
                estimated_usd=None if value is None else value / 1e9,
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
        estimated_usd=cost / 1e9
        if known_calls or (requests_complete and not requests and not calls)
        else None,
        models=models,
    )
