"""In-flight write reservations, idempotency keys, and 3-way tool failure classification."""

from __future__ import annotations

import hashlib
import json
import time
from typing import TYPE_CHECKING

from .db import TxConn, jsonb
from .deep_model import BusinessToolError
from .execution_log import record

if TYPE_CHECKING:
    from .store import Row, Store


class RecoverableToolError(Exception):
    """Tool error safe to return to the model as a ToolMessage without aborting the run."""

    def __init__(self, code: str, message: str, *, details: Row | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def payload(self) -> str:
        return json.dumps(
            {"error": self.code, "message": self.message, **self.details},
            ensure_ascii=False,
        )


def missing_required_fields(schema: object, args: Row) -> list[str]:
    if not isinstance(schema, dict):
        return []
    required = schema.get("required")
    if not isinstance(required, list):
        return []
    return [
        field
        for field in required
        if isinstance(field, str) and (field not in args or args[field] is None)
    ]


def write_keys(
    run: Row,
    tool_name: str,
    call_id: str,
    model_turn: str | None,
    args: Row,
) -> tuple[str, str]:
    del model_turn
    encoded = json.dumps(
        [run["id"], call_id, tool_name, args],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    raw_key = hashlib.sha256(encoded.encode()).hexdigest()
    agent_id = str(run.get("agent_id") or "").strip()
    call_key = f"{agent_id}:{raw_key}" if agent_id else raw_key
    return call_key, f"superagent-{raw_key[:32]}"


def has_uncertain_writes(db: TxConn, task_id: str, *, agent_id: str | None = None) -> bool:
    if agent_id:
        return (
            db.execute(
                """SELECT 1
                   FROM pending_tool_writes ptw
                   LEFT JOIN runs r ON r.id = ptw.run
                   WHERE ptw.task = %s
                     AND ptw.state IN ('pending', 'uncertain')
                     AND (
                         ptw.call_key LIKE %s
                         OR r.agent_id = %s
                         OR (r.agent_id IS NULL AND position(':' in ptw.call_key) = 0)
                     )
                   LIMIT 1""",
                (task_id, f"{agent_id}:%", agent_id),
            ).fetchone()
            is not None
        )
    return (
        db.execute(
            "SELECT 1 FROM pending_tool_writes WHERE task = %s AND state IN ('pending', 'uncertain') LIMIT 1",
            (task_id,),
        ).fetchone()
        is not None
    )


def fail_orphaned_writes(store: Store, run: Row) -> bool:
    """Promote leftover pending reservations for this Agent and block takeover if this run has uncertain writes."""
    agent_id = str(run.get("agent_id") or "").strip()
    with store.connection(True) as db:
        accepted, lease_until = store._lock_and_check_lease(db, run)
        if not accepted or lease_until is None:
            raise BusinessToolError("superseded")
        now = time.time()
        if agent_id:
            promoted = db.execute(
                """UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s
                   WHERE task = %s AND state = 'pending'
                     AND (run = %s OR call_key LIKE %s)""",
                (now, run["task"], run["id"], f"{agent_id}:%"),
            ).rowcount
        else:
            promoted = db.execute(
                """UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s
                   WHERE task = %s AND state = 'pending'""",
                (now, run["task"]),
            ).rowcount
        run_uncertain = (
            db.execute(
                """SELECT 1 FROM pending_tool_writes
                   WHERE task = %s AND run = %s AND state = 'uncertain' LIMIT 1""",
                (run["task"], run["id"]),
            ).fetchone()
            is not None
        )
        if time.time() >= lease_until:
            raise BusinessToolError("superseded")
        return promoted > 0 or run_uncertain


def canonical_write_args(args: Row) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def args_digest(args: Row) -> str:
    return hashlib.sha256(canonical_write_args(args).encode()).hexdigest()


def completed_write_signatures(store: Store, run: Row) -> tuple[set[tuple[str, str]], set[str]]:
    """Return (tool, args_hash) pairs and unhashed legacy tools already completed on this run."""
    with store.connection() as db:
        rows = db.execute(
            """SELECT DISTINCT tool, args_hash FROM pending_tool_writes
               WHERE task = %s AND run = %s AND state = 'completed'""",
            (run["task"], run["id"]),
        ).fetchall()
    hashed: set[tuple[str, str]] = set()
    unhashed_tools: set[str] = set()
    for r in rows:
        if r["args_hash"] is not None:
            hashed.add((str(r["tool"]), str(r["args_hash"])))
        else:
            unhashed_tools.add(str(r["tool"]))
    return hashed, unhashed_tools


TERMINAL_WRITE_ERROR_KEY = "__agentos_terminal_write_error__"


def check_existing_write(
    store: Store, run: Row, call_key: str
) -> tuple[bool, object | None]:
    with store.connection(True) as db:
        accepted, lease_until = store._lock_and_check_lease(db, run)
        if not accepted or lease_until is None:
            raise BusinessToolError("superseded")
        existing = db.execute(
            """SELECT state, result_json, (result_json IS NOT NULL) AS has_result
               FROM pending_tool_writes
               WHERE task = %s AND call_key = %s""",
            (run["task"], call_key),
        ).fetchone()
        if existing is None:
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")
            return False, None
        if existing["state"] == "completed" and existing["has_result"]:
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")
            return True, existing["result_json"]
        db.execute(
            "UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s WHERE task = %s AND call_key = %s",
            (time.time(), run["task"], call_key),
        )
        if time.time() >= lease_until:
            raise BusinessToolError("superseded")
        raise BusinessToolError("tool_outcome_unknown")


def check_existing_write_across_rerun_chain(
    store: Store,
    run: Row,
    tool_name: str,
    call_id: str,
    model_turn: str | None,
    args: Row,
) -> tuple[bool, object | None]:
    """Check `pending_tool_writes` for the active run and, on checkpoint rerun, its ancestor `resumed_from_run` chain."""
    primary_key, _ = write_keys(run, tool_name, call_id, model_turn, args)
    found, res = check_existing_write(store, run, primary_key)
    if found or not run.get("rerun_from_checkpoint") or not run.get("resumed_from_run"):
        return found, res
    with store.connection() as db:
        ancestor_ids: list[str] = []
        cur = str(run["resumed_from_run"])
        seen_runs: set[str] = {str(run["id"])}
        while cur and cur not in seen_runs and len(ancestor_ids) < 16:
            seen_runs.add(cur)
            ancestor_ids.append(cur)
            parent_row = db.execute(
                "SELECT resumed_from_run FROM runs WHERE id = %s AND task = %s",
                (cur, run["task"]),
            ).fetchone()
            cur = (
                str(parent_row["resumed_from_run"])
                if parent_row and parent_row["resumed_from_run"]
                else ""
            )
    for anc_id in ancestor_ids:
        candidate_keys: list[str] = []
        if run.get("agent_id"):
            ak_scoped, _ = write_keys(
                {"id": anc_id, "agent_id": run["agent_id"]}, tool_name, call_id, model_turn, args
            )
            candidate_keys.append(ak_scoped)
        ak_bare, _ = write_keys({"id": anc_id}, tool_name, call_id, model_turn, args)
        if ak_bare not in candidate_keys:
            candidate_keys.append(ak_bare)
        for anc_key in candidate_keys:
            anc_found, anc_res = check_existing_write(store, run, anc_key)
            if anc_found:
                return True, anc_res
    return False, None


def reserve_write(
    store: Store,
    run: Row,
    call_key: str,
    tool_name: str,
    idempotency_key: str,
    args_hash: str | None = None,
) -> tuple[bool, object | None]:
    with store.connection(True) as db:
        accepted, lease_until = store._lock_and_check_lease(db, run)
        if not accepted or lease_until is None:
            raise BusinessToolError("superseded")
        existing = db.execute(
            """SELECT state, result_json, (result_json IS NOT NULL) AS has_result
               FROM pending_tool_writes
               WHERE task = %s AND call_key = %s""",
            (run["task"], call_key),
        ).fetchone()
        if existing is not None:
            if existing["state"] == "completed" and existing["has_result"]:
                if time.time() >= lease_until:
                    raise BusinessToolError("superseded")
                return False, existing["result_json"]
            db.execute(
                "UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s WHERE task = %s AND call_key = %s",
                (time.time(), run["task"], call_key),
            )
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")
            raise BusinessToolError("tool_outcome_unknown")
        db.execute(
            """INSERT INTO pending_tool_writes (
                   task, call_key, run, tool, idempotency_key, state, result_json, updated_at, args_hash
               ) VALUES (%s, %s, %s, %s, %s, 'pending', NULL, %s, %s)""",
            (run["task"], call_key, run["id"], tool_name, idempotency_key, time.time(), args_hash),
        )
        if time.time() >= lease_until:
            raise BusinessToolError("superseded")
    return True, None


def complete_write(store: Store, task_id: str, call_key: str, result: object) -> None:
    with store.connection(True) as db:
        db.execute(
            """UPDATE pending_tool_writes
               SET state = 'completed', result_json = %s, updated_at = %s
               WHERE task = %s AND call_key = %s""",
            (jsonb(result), time.time(), task_id, call_key),
        )


def release_write(store: Store, task_id: str, call_key: str) -> None:
    with store.connection(True) as db:
        db.execute(
            "DELETE FROM pending_tool_writes WHERE task = %s AND call_key = %s AND state = 'pending'",
            (task_id, call_key),
        )


def mark_uncertain(store: Store, task_id: str, call_key: str) -> None:
    with store.connection(True) as db:
        db.execute(
            """UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s
               WHERE task = %s AND call_key = %s""",
            (time.time(), task_id, call_key),
        )


def reconcile_cached_write_receipt(
    store: Store,
    run: Row,
    tool_name: str,
    args: Row,
    result: object,
    call_id: str,
    model_turn: str | None,
) -> None:
    with store.connection(True) as db:
        accepted, lease_until = store._lock_and_check_lease(db, run)
        if not accepted or lease_until is None:
            raise BusinessToolError("superseded")
        completed = db.execute(
            """SELECT 1 FROM tool_calls
               WHERE run = %s AND name = %s AND call_id = %s AND status = 'completed' LIMIT 1""",
            (run["id"], tool_name, call_id),
        ).fetchone()
        if completed is not None:
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")
            return
        superseded = db.execute(
            """SELECT seq FROM tool_calls
               WHERE run = %s AND name = %s AND call_id = %s AND status = 'superseded'
               ORDER BY seq DESC LIMIT 1""",
            (run["id"], tool_name, call_id),
        ).fetchone()
        srv_name, rem_name = store._tool_snapshot_names(db, run["id"], tool_name)
        if superseded is not None:
            db.execute(
                """UPDATE tool_calls
                   SET status = 'completed',
                       model_turn = COALESCE(%s, model_turn),
                       server_name = COALESCE(server_name, %s),
                       remote_name = COALESCE(remote_name, %s)
                   WHERE seq = %s""",
                (model_turn, srv_name, rem_name, superseded["seq"]),
            )
            record(
                db,
                run["id"],
                "tool_result",
                {
                    "name": tool_name,
                    "status": "completed",
                    "receipt": superseded["seq"],
                    "reused": True,
                },
            )
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")
            return
        inserted = db.execute(
            """INSERT INTO tool_calls (
                   run, name, args, result, status, model_turn, call_id, framework,
                   server_name, remote_name
               ) VALUES (%s, %s, %s, %s, 'completed', %s, %s, FALSE, %s, %s)
               RETURNING seq""",
            (
                run["id"],
                tool_name,
                jsonb(args),
                jsonb(result),
                model_turn,
                call_id,
                srv_name,
                rem_name,
            ),
        ).fetchone()
        assert inserted is not None
        record(
            db,
            run["id"],
            "tool_result",
            {
                "name": tool_name,
                "status": "completed",
                "receipt": inserted["seq"],
                "reused": True,
            },
        )
        if time.time() >= lease_until:
            raise BusinessToolError("superseded")
