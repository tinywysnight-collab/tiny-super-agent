"""In-flight write reservations, idempotency keys, and 3-way tool failure classification."""

import hashlib
import json
import sqlite3
import time

from .deep_model import BusinessToolError
from .execution_log import record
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


def write_keys(run: Row, tool_name: str, call_id: str, model_turn: str | None, args: Row) -> tuple[str, str]:
    del model_turn
    encoded = json.dumps(
        [run["id"], call_id, tool_name, args],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    call_key = hashlib.sha256(encoded.encode()).hexdigest()
    return call_key, f"superagent-{call_key[:32]}"


def has_uncertain_writes(db: sqlite3.Connection, task_id: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM pending_tool_writes WHERE task=? AND state IN ('pending','uncertain') LIMIT 1",
            (task_id,),
        ).fetchone()
        is not None
    )


def fail_orphaned_writes(store: Store, run: Row) -> bool:
    """Promote leftover pending reservations and block takeover if this run already has uncertain writes."""
    now = time.time()
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            raise BusinessToolError("superseded")
        promoted = db.execute(
            """UPDATE pending_tool_writes SET state='uncertain', updated_at=?
               WHERE task=? AND state='pending'""",
            (now, run["task"]),
        ).rowcount
        run_uncertain = (
            db.execute(
                """SELECT 1 FROM pending_tool_writes
                   WHERE task=? AND run=? AND state='uncertain' LIMIT 1""",
                (run["task"], run["id"]),
            ).fetchone()
            is not None
        )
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
               WHERE task=? AND run=? AND state='completed'""",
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


def check_existing_write(
    store: Store, run: Row, call_key: str
) -> tuple[bool, object | None]:
    now = time.time()
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            raise BusinessToolError("superseded")
        existing = db.execute(
            "SELECT state,result_json FROM pending_tool_writes WHERE task=? AND call_key=?",
            (run["task"], call_key),
        ).fetchone()
        if existing is None:
            return False, None
        if existing["state"] == "completed" and existing["result_json"] is not None:
            return True, json.loads(existing["result_json"])
        db.execute(
            "UPDATE pending_tool_writes SET state='uncertain', updated_at=? WHERE task=? AND call_key=?",
            (now, run["task"], call_key),
        )
        raise BusinessToolError("tool_outcome_unknown")


def reserve_write(
    store: Store,
    run: Row,
    call_key: str,
    tool_name: str,
    idempotency_key: str,
    args_hash: str | None = None,
) -> tuple[bool, object | None]:
    now = time.time()
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            raise BusinessToolError("superseded")
        existing = db.execute(
            "SELECT state,result_json FROM pending_tool_writes WHERE task=? AND call_key=?",
            (run["task"], call_key),
        ).fetchone()
        if existing is not None:
            if existing["state"] == "completed" and existing["result_json"] is not None:
                return False, json.loads(existing["result_json"])
            db.execute(
                "UPDATE pending_tool_writes SET state='uncertain', updated_at=? WHERE task=? AND call_key=?",
                (now, run["task"], call_key),
            )
            raise BusinessToolError("tool_outcome_unknown")
        db.execute(
            """INSERT INTO pending_tool_writes(
                   task,call_key,run,tool,idempotency_key,state,result_json,updated_at,args_hash
               ) VALUES (?,?,?,?,?,'pending',NULL,?,?)""",
            (run["task"], call_key, run["id"], tool_name, idempotency_key, now, args_hash),
        )
    return True, None


def complete_write(store: Store, task_id: str, call_key: str, result: object) -> None:
    with store.connection(True) as db:
        db.execute(
            """UPDATE pending_tool_writes SET state='completed', result_json=?, updated_at=?
               WHERE task=? AND call_key=?""",
            (json.dumps(result, ensure_ascii=False), time.time(), task_id, call_key),
        )


def release_write(store: Store, task_id: str, call_key: str) -> None:
    with store.connection(True) as db:
        db.execute(
            "DELETE FROM pending_tool_writes WHERE task=? AND call_key=? AND state='pending'",
            (task_id, call_key),
        )


def mark_uncertain(store: Store, task_id: str, call_key: str) -> None:
    with store.connection(True) as db:
        db.execute(
            """UPDATE pending_tool_writes SET state='uncertain', updated_at=?
               WHERE task=? AND call_key=?""",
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
        if not store._holds_lease(db, run):
            raise BusinessToolError("superseded")
        completed = db.execute(
            """SELECT 1 FROM tool_calls
               WHERE run=? AND name=? AND call_id=? AND status='completed' LIMIT 1""",
            (run["id"], tool_name, call_id),
        ).fetchone()
        if completed is not None:
            return
        superseded = db.execute(
            """SELECT seq FROM tool_calls
               WHERE run=? AND name=? AND call_id=? AND status='superseded'
               ORDER BY seq DESC LIMIT 1""",
            (run["id"], tool_name, call_id),
        ).fetchone()
        srv_name, rem_name = store._tool_snapshot_names(db, run["id"], tool_name)
        if superseded is not None:
            db.execute(
                """UPDATE tool_calls
                   SET status='completed',
                       model_turn=COALESCE(?, model_turn),
                       server_name=COALESCE(server_name, ?),
                       remote_name=COALESCE(remote_name, ?)
                   WHERE seq=?""",
                (model_turn, srv_name, rem_name, superseded["seq"]),
            )
            record(
                db,
                run["id"],
                "tool_result",
                {"name": tool_name, "status": "completed", "receipt": superseded["seq"], "reused": True},
            )
            return
        cursor = db.execute(
            """INSERT INTO tool_calls(
                   run,name,args,result,status,model_turn,call_id,framework,
                   server_name,remote_name
               ) VALUES (?,?,?,?,?,?,?,0,?,?)""",
            (
                run["id"],
                tool_name,
                json.dumps(args, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False),
                "completed",
                model_turn,
                call_id,
                srv_name,
                rem_name,
            ),
        )
        record(
            db,
            run["id"],
            "tool_result",
            {"name": tool_name, "status": "completed", "receipt": cursor.lastrowid, "reused": True},
        )
