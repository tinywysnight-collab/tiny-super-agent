"""Share input admission across separate graphs in one native delegation."""

import sqlite3
import time

import httpx

from .execution_log import record
from .store import Row, Store

DEFAULT_INPUT = 1_500_000
DEFAULT_TURNS = 64


def attach(db: sqlite3.Connection, run: Row) -> None:
    """Reconstruct from durable queue links, including after Worker replacement."""
    batch = db.execute(
        """SELECT b.dispatch_run, b.parent_task != ? AS child,
                  json_extract(h.limits,'$.input_limit') AS allowance
             FROM delegation_batches b JOIN tasks t ON t.id=b.parent_task
             JOIN run_harness_policy p ON p.run=b.dispatch_run AND p.enabled
             LEFT JOIN agent_harness_limits h ON h.agent=t.agent_id AND h.version=t.version
            WHERE t.ws=? AND (b.synthesis_run=? OR b.dispatch_run=(
                SELECT batch FROM delegated_tasks WHERE child_task=? AND outcome_run IS NULL))""",
        (run["task"], run["ws"], run.get("verification_origin", run["id"]), run["task"]),
    ).fetchone()
    if batch:
        run.update(
            budget_batch=batch["dispatch_run"],
            budget_child=bool(batch["child"]),
            budget_limit=batch["allowance"] or DEFAULT_INPUT,
        )


def input_rejected(exc: BaseException, timing: Row) -> bool:
    """Only the transport can confirm a pre-generation rejection."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 429:
        return False
    if timing.get("received_output"):
        return False
    try:
        body = exc.response.json()
    except ValueError:
        return True  # A plain HTTP rate-limit response.
    # A provider returning usage or generated choices contradicts a clean rejection.
    return not (isinstance(body, dict) and (body.get("usage") or body.get("choices")))


# A receipt without input usage still needs its estimate. Release an estimate
# only for a known unsent or rejected attempt with no receipt or partial output.
_USAGE = """
    SELECT coalesce((SELECT sum(m.input) FROM members JOIN model_calls m
                       ON m.run=members.id),0)
         + coalesce((SELECT sum(json_extract(e.data,'$.estimated_input'))
                       FROM members JOIN run_events e ON e.run=members.id
                       LEFT JOIN model_calls m ON m.run=e.run
                         AND m.id=json_extract(e.data,'$.request_id')
                      WHERE e.kind='model_request' AND m.input IS NULL
                        AND (m.id IS NOT NULL OR NOT EXISTS (
                            SELECT 1 FROM run_events f
                             WHERE f.run=e.run AND f.seq>e.seq AND f.kind='model_attempt_failed'
                               AND json_extract(f.data,'$.request_id')=json_extract(e.data,'$.request_id')
                               AND (json_type(f.data,'$.input_rejected')='true'
                                    OR json_type(f.data,'$.not_sent')='true')
                               AND NOT coalesce(json_extract(f.data,'$.received_output'),0)
                        ))),0)"""


def used_for_run(db: sqlite3.Connection, run: Row) -> int:
    if origin := run.get("verification_origin"):
        # Explicit continuations spend the original allowance, including lost receipts.
        return int(db.execute(
            """WITH members(id) AS (
                 SELECT :origin UNION SELECT e.run FROM run_events e JOIN runs r ON r.id=e.run
                 WHERE r.task=:task AND e.kind='queued' AND json_extract(e.data,'$.verification_origin')=:origin
               )""" + _USAGE, {"task": run["task"], "origin": origin},
        ).fetchone()[0])
    return int(db.execute("WITH members(id) AS (SELECT ?)" + _USAGE, (run["id"],)).fetchone()[0])


def used(db: sqlite3.Connection, run: Row) -> int:
    """Apply the same receipt and reservation accounting to the entire delegation."""
    row = db.execute(
        """WITH members(id) AS (
               SELECT :batch
               UNION SELECT r.id FROM delegated_tasks d JOIN runs r ON r.task=d.child_task
                  WHERE d.batch=:batch
               UNION SELECT synthesis_run FROM delegation_batches WHERE dispatch_run=:batch
               UNION SELECT e.run FROM delegation_batches b JOIN runs r ON r.task=b.parent_task
                  JOIN run_events e ON e.run=r.id AND e.kind='queued'
                  WHERE b.dispatch_run=:batch AND json_extract(e.data,'$.dispatch_run')=:batch
            )"""
        + _USAGE,
        {"batch": run["budget_batch"]},
    ).fetchone()
    return int(row[0])


def ceiling(run: Row, *, final: bool = False, verification: bool = False) -> int:
    """Keep 10% for child wrap-up, 10% for the parent answer, 5% for its checks."""
    if run["budget_child"]:
        percent = 85 if final or verification else 75
    else:
        percent = 100 if verification else 95 if final else 85
    return int(run["budget_limit"]) * percent // 100


def request(
    store: Store,
    run: Row,
    data: Row,
    *,
    final: bool = False,
    followup_tokens: int | None = None,
    deadline: float = float("inf"),
) -> bool:
    return admit(
        store, run, data, final=final, followup_tokens=followup_tokens, deadline=deadline
    ) is None


def admit(
    store: Store,
    run: Row,
    data: Row,
    *,
    final: bool = False,
    followup_tokens: int | None = None,
    deadline: float = float("inf"),
    retry_until: float = float("inf"),
) -> str | None:
    """Admission and the durable request event must commit together before I/O."""
    replacement = bool(data.get("retry_for") or data.get("tool_retry_for"))
    if followup_tokens is not None:
        if data["stage"] != "compaction" or followup_tokens < 0:
            raise ValueError("invalid_compaction_estimate")
        data = data | {"followup_tokens": followup_tokens}
    elif not run.get("budget_batch") and not replacement:
        store.trace(run, "model_request", data)
        return None
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            return "superseded"
        if db.execute(
            """SELECT 1 FROM run_events WHERE run=? AND kind='model_request'
               AND json_extract(data,'$.request_id')=?""",
            (run["id"], data["request_id"]),
        ).fetchone():
            return "superseded"
        policy = run.get("harness_limits") or {}
        if replacement:
            # A replacement decision or transport retry stays inside the same graph call, so the outer
            # middleware will not get another opportunity to check these limits.
            turns = db.execute(
                "SELECT count(*) FROM run_events WHERE run=? AND kind='model_request'",
                (run["id"],),
            ).fetchone()[0]
            if turns >= (policy.get("turn_limit") or DEFAULT_TURNS):
                return "run_turn_limit"
        limits = []
        if run.get("budget_batch"):
            cap = ceiling(run, final=final, verification=data["stage"] == "verification")
            limits.append(("batch_input_budget", used(db, run), cap))
        if followup_tokens is not None or replacement:
            cap = policy.get("input_limit") or DEFAULT_INPUT
            limits.append(("review_input_budget", used_for_run(db, run), cap))
        # Check headroom now, but only reserve the physical request being sent.
        for reason, spent, cap in limits:
            if spent + data["estimated_input"] + (followup_tokens or 0) <= cap:
                continue
            record(
                db,
                run["id"],
                reason,
                {
                    "stage": data["stage"],
                    "input_tokens": spent,
                    "input_limit": cap,
                    "estimated_input": data["estimated_input"],
                    **({"followup_tokens": followup_tokens} if followup_tokens is not None else {}),
                    "final": final,
                },
            )
            return reason
        if time.time() >= deadline:
            return "collection_deadline"
        if time.monotonic() >= retry_until:
            return "model_stream_stalled"
        if run.get("connection_id"):
            data = data | {
                "connection_id": run["connection_id"],
                "connection_name": run["connection_name"],
            }
        record(db, run["id"], "model_request", data)
        return None
