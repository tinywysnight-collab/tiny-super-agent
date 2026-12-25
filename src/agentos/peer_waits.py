"""Durable peer wait transitions. Callers hold the parent task lock."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

from .db import TxConn, jsonb
from .execution_log import record
from .telemetry import run_trace_id

if TYPE_CHECKING:
    from .store_execution import _StoreExecutionMixin
    from .store_threads import _StoreThreadsMixin

Row = dict[str, Any]


def call_ids(db: TxConn, run: Row) -> dict[str, str]:
    if not run.get("peer_resume"):
        return {}
    return {
        str(r["call_id"]): str(r["model_turn"])
        for r in db.execute(
            """SELECT p.call_id, p.model_turn
               FROM peer_batches p
               LEFT JOIN peer_barriers b ON b.run = p.caller
               WHERE p.caller = %s OR b.successor = %s""",
            (run.get("resumed_from_run"), run.get("id")),
        ).fetchall()
    }


def _would_cycle(db: TxConn, task: str, caller: str, targets: list[str]) -> bool:
    # Each Agent owns at most one open checkpoint. Include queued and later
    # stages, whose owners must wait for the earlier stages in their batch.
    rows = db.execute(
        """SELECT r.agent_id AS src, w.assignee_agent AS dst
           FROM peer_barriers b JOIN runs r ON r.id=b.run
           JOIN peer_batches p ON p.caller=b.run
           JOIN task_work_items w ON w.batch_id=p.batch_id
           WHERE b.task=%s AND b.status='open' AND w.status IN ('pending','queued','running','waiting')
           UNION SELECT w.assignee_agent, prior.assignee_agent
           FROM task_work_items w JOIN task_work_items prior
             ON prior.batch_id=w.batch_id AND prior.stage_index<w.stage_index
           WHERE w.task=%s AND w.status='pending'
             AND prior.status IN ('pending','queued','running','waiting')""",
        (task, task),
    ).fetchall()
    edges: dict[str, set[str]] = {}
    for row in rows:
        edges.setdefault(row["src"], set()).add(row["dst"])
    todo = set(targets)
    visited: set[str] = set()
    while todo:
        node = todo.pop()
        if node == caller:
            return True
        visited.add(node)
        todo.update(edges.get(node, set()) - visited)
    return False


def park(store: _StoreExecutionMixin, db: TxConn, run: Row, ref: Row, calls: list[Row]) -> None:
    from .store import uid

    task = run["task"]
    db.execute(
        "INSERT INTO peer_barriers(run,task,checkpoint_ref,call_order) VALUES (%s,%s,%s,%s)",
        (run["id"], task, jsonb(ref), calls[0].get("call_order") or [c["call_id"] for c in calls]),
    )
    reason = parent_stop_reason(store, db, run)
    if reason:
        cancel(db, run["id"], reason)
        return
    current = db.execute(
        """SELECT t.human_turn_epoch, ta.active FROM tasks t
           JOIN task_agents ta ON ta.task=t.id AND ta.agent_id=%s WHERE t.id=%s""",
        (run["agent_id"], task),
    ).fetchone()
    if (
        not current
        or not current["active"]
        or current["human_turn_epoch"] != run["human_turn_epoch"]
    ):
        cancel(db, run["id"], "preempted_by_user")
        return
    if store._channel_thread_repo(db, task) and not store.can_access_task(
        run["ws"], run.get("initiating_user") or run["author"], task, db=db
    ):
        cancel(db, run["id"], "channel_access_revoked")
        return
    roster = {
        r["agent_id"]: r
        for r in db.execute(
            "SELECT agent_id, version, handle FROM task_agents WHERE task=%s AND active", (task,)
        ).fetchall()
    }
    for call in calls:
        targets = call["agent_ids"]
        batch = uid()
        error = None
        if not all(a in roster for a in targets):
            error = "agent_not_in_thread"
        elif _would_cycle(db, task, run["agent_id"], targets):
            error = "wait_cycle"
        db.execute(
            """INSERT INTO peer_batches
                    (batch_id,caller,interrupt_id,call_id,model_turn,mode,error_code)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (
                batch,
                run["id"],
                call["interrupt_id"],
                call["call_id"],
                call["model_turn"],
                call["mode"],
                error,
            ),
        )
        if not error:
            store._dispatch_peers(
                db,
                run,
                [(a, roster[a]["version"], roster[a]["handle"]) for a in targets],
                call["prompt"],
                call["mode"],
                batch,
                int(run.get("snapshot_msg_seq") or 0),
            )
        meta = {"batch_id": batch, "agent_ids": targets, "mode": call["mode"], "wait": True}
        db.execute(
            """INSERT INTO tool_calls(run,name,args,result,status,model_turn,call_id,framework)
                      VALUES (%s,'mention_agent',%s,%s,%s,%s,%s,TRUE)""",
            (
                run["id"],
                jsonb(meta),
                jsonb({"error": error} if error else {"status": "awaiting_children"}),
                "failed" if error else "waiting",
                call["model_turn"],
                call["call_id"],
            ),
        )
        record(db, run["id"], "peer_wait", meta | {"call_id": call["call_id"], "error": error})


def _freeze(db: TxConn, batch: str) -> list[Row] | None:
    rows = db.execute(
        """SELECT w.id,w.assignee_agent,w.peer_outcome,w.status,w.cancel_reason,w.run_id,
                  ta.handle,r.error_code,m.seq AS message_seq
           FROM task_work_items w
           JOIN task_agents ta ON ta.task=w.task AND ta.agent_id=w.assignee_agent
           LEFT JOIN runs r ON r.id=w.run_id
           LEFT JOIN LATERAL (
               SELECT seq FROM messages WHERE run=w.run_id AND role='assistant'
               AND visibility_scope='public' AND kind='message' AND NOT unverified
               ORDER BY seq DESC LIMIT 1
           ) m ON TRUE WHERE w.batch_id=%s ORDER BY w.ordinal""",
        (batch,),
    ).fetchall()
    results = []
    for w in rows:
        if w["peer_outcome"] is not None:
            results.append(w["peer_outcome"])
            continue
        if w["status"] not in ("failed", "cancelled", "completed"):
            continue
        entry: Row = {"agent_id": w["assignee_agent"], "handle": w["handle"], "status": w["status"]}
        if w["run_id"]:
            entry["run_id"] = w["run_id"]
        if w["status"] == "completed" and w["message_seq"] is not None:
            entry["message_seq"] = w["message_seq"]
        else:
            if w["status"] == "completed":
                entry["status"] = "failed"
            reason = w["cancel_reason"] or w["error_code"] or "answer_unavailable"
            entry["error_code"] = (
                reason if re.fullmatch(r"[a-z][a-z0-9_]{0,79}", reason) else "peer_failed"
            )
        db.execute(
            "UPDATE task_work_items SET peer_outcome=%s WHERE id=%s AND peer_outcome IS NULL",
            (jsonb(entry), w["id"]),
        )
        results.append(entry)
    return results if len(results) == len(rows) and rows else None


def settle(store: _StoreThreadsMixin, db: TxConn, task: str) -> None:
    """Freeze outcomes even when another peer or a real question is outstanding."""
    barriers = db.execute(
        """SELECT b.run,b.answers,r.agent_id,r.human_turn_epoch,r.work_item_id,t.human_turn_epoch AS epoch,
                  cp.pending_questions, ta.active, t.ws, COALESCE(r.initiating_user,r.author) AS member,
                  EXISTS (SELECT 1 FROM channel_threads ct WHERE ct.task=t.id) AS channel
           FROM peer_barriers b JOIN runs r ON r.id=b.run JOIN tasks t ON t.id=b.task
           JOIN task_agents ta ON ta.task=b.task AND ta.agent_id=r.agent_id
           LEFT JOIN thread_checkpoints cp ON cp.task=b.task AND cp.agent_id=r.agent_id
           WHERE b.task=%s AND b.status='open' AND r.state='awaiting_children'
           ORDER BY r.seq DESC FOR UPDATE OF b""",
        (task,),
    ).fetchall()
    for barrier in barriers:
        if barrier["channel"] and not store.can_access_task(
            barrier["ws"], barrier["member"], task, db=db
        ):
            cancel(db, barrier["run"], "channel_access_revoked")
            continue
        if barrier["human_turn_epoch"] != barrier["epoch"] or not barrier["active"]:
            cancel(db, barrier["run"], "preempted_by_user")
            continue
        resume = dict(barrier["answers"])
        ready = not barrier["pending_questions"]
        for batch in db.execute(
            "SELECT * FROM peer_batches WHERE caller=%s", (barrier["run"],)
        ).fetchall():
            iid = batch["interrupt_id"]
            if batch["error_code"]:
                resume[iid] = {"error": batch["error_code"]}
                continue
            outcomes = _freeze(db, batch["batch_id"])
            if outcomes is None:
                ready = False
                continue
            resume[iid] = {"results": outcomes}
        if ready:
            _resume(db, barrier, resume)


def _resume(db: TxConn, barrier: Row, payload: Row) -> None:
    from .store import uid

    successor = uid()
    parent = barrier["run"]
    db.execute(
        """INSERT INTO runs(id, task, ws, author, request_id, input, state, reasoning_effort,
                 execution_mode,rubric,has_rubric,resumed_from_run,trace_id,queued_at,agent_id,version,
                 initiating_user,trigger_kind,triggered_by_agent,parent_run,hop_index,
                 human_turn_epoch,batch_id,stage_index,work_item_id,snapshot_msg_seq,target_agents,
                 resume_payload,peer_resume)
                 SELECT %s,task,ws,author,%s,'','queued',reasoning_effort,
                 COALESCE(execution_mode, 'act'),rubric,has_rubric,
                 id,%s,%s,agent_id,version,initiating_user,trigger_kind,triggered_by_agent,
                 parent_run,hop_index,human_turn_epoch,batch_id,stage_index,work_item_id,
                 snapshot_msg_seq,target_agents,%s,TRUE FROM runs WHERE id=%s""",
        (successor, "peer:" + parent, run_trace_id(successor), time.time(), jsonb(payload), parent),
    )
    db.execute(
        """INSERT INTO run_model_bindings(run,stage,revision,model)
                  SELECT %s,stage,revision,model FROM run_model_bindings WHERE run=%s""",
        (successor, parent),
    )
    db.execute("UPDATE runs SET state='continued' WHERE id=%s", (parent,))
    db.execute(
        "UPDATE peer_barriers SET status='sealed',successor=%s WHERE run=%s", (successor, parent)
    )
    db.execute(
        """UPDATE task_work_items SET run_id=%s,status='queued'
                  WHERE id=%s AND run_id=%s""",
        (successor, barrier["work_item_id"], parent),
    )
    for batch in db.execute("SELECT * FROM peer_batches WHERE caller=%s", (parent,)).fetchall():
        if not batch["error_code"]:
            db.execute(
                """UPDATE tool_calls SET status='completed',result=%s
                        WHERE run=%s AND model_turn=%s AND call_id=%s""",
                (
                    jsonb({**payload[batch["interrupt_id"]], "continuation": successor}),
                    parent,
                    batch["model_turn"],
                    batch["call_id"],
                ),
            )
    record(db, parent, "continued", {"continuation": successor})
    record(db, successor, "queued", {"mode": "peer_resume", "resumed_from_run": parent})


def _ancestor_run_ids(db: TxConn, run_id: str, resumed_from_run: str | None) -> list[str]:
    seeds: list[str] = []
    if resumed_from_run:
        seeds.append(str(resumed_from_run))
    pb_row = db.execute(
        "SELECT run FROM peer_barriers WHERE successor = %s",
        (run_id,),
    ).fetchone()
    if pb_row and pb_row["run"] and str(pb_row["run"]) not in seeds:
        seeds.append(str(pb_row["run"]))
    if not seeds:
        return []
    rows = db.execute(
        """WITH RECURSIVE anc(id, depth) AS (
               SELECT unnest(%s::text[]), 0
               UNION
               SELECT r.resumed_from_run, a.depth + 1
                 FROM runs r
                 JOIN anc a ON r.id = a.id
                WHERE r.resumed_from_run IS NOT NULL
                  AND a.depth < 32
           )
           SELECT id FROM anc""",
        (seeds,),
    ).fetchall()
    return [str(r["id"]) for r in rows if r["id"]]


def materialize(db: TxConn, run: Row) -> Row:
    """Expand only published, still visible answers, never persisted tool metadata."""
    payload: Row = dict(run["resume_payload"])
    ancestor_ids: list[str] | None = None
    for iid, value in list(payload.items()):
        if isinstance(value, dict) and "answer_seq" in value:
            from .store import _load_message_attachments_map, one

            if ancestor_ids is None:
                ancestor_ids = _ancestor_run_ids(
                    db,
                    str(run["id"]),
                    str(run["resumed_from_run"]) if run.get("resumed_from_run") else None,
                )
            message = one(
                db,
                "SELECT text FROM messages WHERE seq=%s AND task=%s AND run = ANY(%s)",
                (value["answer_seq"], run["task"], ancestor_ids),
            )
            files = _load_message_attachments_map(db, run["task"]).get(value["answer_seq"], [])
            by_id = {f["id"]: f for f in files}
            payload[iid] = {
                "member_answer": message["text"],
                "files": [by_id[k] for k in value["attachment_ids"] if k in by_id],
            }
            continue
        if isinstance(value, dict) and "consent" in value:
            payload[iid] = value["consent"]
            if value["consent"] == "Connection declined":
                run["declined_mcp_server"] = value["server"]
                run.setdefault("declined_mcp_servers", []).append(value["server"])
            continue
        if not isinstance(value, dict) or "results" not in value:
            continue
        for entry in value["results"]:
            if entry["status"] != "completed":
                continue
            msg = db.execute(
                """SELECT text FROM messages WHERE task=%s AND seq=%s AND run=%s
                AND role='assistant' AND visibility_scope='public' AND kind='message' AND NOT unverified""",
                (run["task"], entry["message_seq"], entry["run_id"]),
            ).fetchone()
            if not msg:
                entry.update(status="failed", error_code="answer_unavailable")
                continue
            text = str(msg["text"])
            limit = 12000 // max(1, len(value["results"]))
            entry["answer"] = text[:limit]
            if len(text) > limit:
                entry["truncated"] = True
    return payload


def fingerprint(value: object) -> str:
    import hashlib
    import json

    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def request_digest(key: str) -> str:
    return fingerprint(key)


def replay(store: _StoreThreadsMixin, db: TxConn, user: Row, key: str, fingerprint: str) -> Row | None:
    from .store import Problem

    old = db.execute(
        """SELECT t.*,a.fingerprint FROM barrier_requests a
                   JOIN peer_barriers b ON b.run=a.caller JOIN tasks t ON t.id=b.task
                   WHERE a.ws=%s AND a.author=%s AND a.request_digest=%s""",
        (user["ws"], user["id"], request_digest(key)),
    ).fetchone()
    if old is None:
        return None
    if not store._can_access_task_row(db, user, old["id"], old["ws"], old["owner"]):
        raise Problem(404, "not_found")
    if old.pop("fingerprint") != fingerprint:
        raise Problem(409, "request_conflict")
    return dict(old)


def answer(
    store: _StoreThreadsMixin,
    db: TxConn,
    user: Row,
    task: Row,
    agent: str,
    question: str,
    key: str,
    fingerprint: str,
    *,
    text: str = "",
    attachments: list[str] | None = None,
    decisions: Row | None = None,
    consent: bool = False,
) -> Row | None:
    from . import media_policy
    from .store import Problem, one
    from .thread_files import bind_staged_attachments_locked

    origin = db.execute(
        """SELECT r.id,r.version,tc.pending_questions
        FROM peer_barriers b JOIN runs r ON r.id=b.run
        JOIN thread_checkpoints tc ON tc.task=b.task AND tc.agent_id=r.agent_id
        WHERE b.task=%s AND r.agent_id=%s AND b.status='open' FOR UPDATE OF b""",
        (task["id"], agent),
    ).fetchone()
    if not origin:
        return None
    caller = origin["id"]
    pending = origin["pending_questions"] or []
    seq = None
    if decisions is None:
        selected = next((q for q in pending if q["question_id"] == question), None)
        if not selected or bool(selected.get("mcp_server")) != consent:
            raise Problem(409, "stale_question")
        if consent:
            decisions = {
                q["interrupt_id"]: {"consent": text, "server": selected["mcp_server"]}
                for q in pending
                if q.get("mcp_server") == selected["mcp_server"]
            }
            db.execute(
                """UPDATE mcp_waits SET invalidated=TRUE
                          WHERE run=%s AND member=%s AND server=%s""",
                (caller, user["id"], selected["mcp_server"]),
            )
        else:
            seq = one(
                db,
                """INSERT INTO messages(task,run,role,text,speaker_user,consumed_by_run)
                     VALUES (%s,%s,'user',%s,%s,%s) RETURNING seq""",
                (task["id"], caller, text, user["id"], caller),
            )["seq"]
            if attachments:
                files = bind_staged_attachments_locked(
                    db,
                    ws=user["ws"],
                    author_id=user["id"],
                    task_id=task["id"],
                    run_id=caller,
                    message_seq=seq,
                    attachment_ids=attachments,
                    now=time.time(),
                )
                media_policy.require_destination(
                    db,
                    media_policy.media_types(f["mime_type"] for f in files),
                    agent,
                    origin["version"],
                    one(
                        db,
                        "SELECT model,revision FROM run_model_bindings WHERE run=%s AND stage='agent'",
                        (caller,),
                    ),
                )
            decisions = {
                selected["interrupt_id"]: {"answer_seq": seq, "attachment_ids": attachments or []}
            }
        remaining = [q for q in pending if q["interrupt_id"] not in decisions]
        first = remaining[0] if remaining else {}
        db.execute(
            """UPDATE thread_checkpoints SET interrupt_id=%s,question_id=%s,
                       question_options=%s,pending_questions=%s WHERE task=%s AND agent_id=%s""",
            (
                first.get("interrupt_id"),
                first.get("question_id"),
                jsonb(first.get("options")) if remaining else None,
                jsonb(remaining) if remaining else None,
                task["id"],
                agent,
            ),
        )
    db.execute(
        """INSERT INTO barrier_requests(ws,author,request_digest,fingerprint,caller,question,message_seq)
                 VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (user["ws"], user["id"], request_digest(key), fingerprint, caller, question, seq),
    )
    db.execute(
        "UPDATE peer_barriers SET answers=answers || %s WHERE run=%s", (jsonb(decisions), caller)
    )
    record(db, caller, "peer_answer", {"question_id": question, "message_seq": seq})
    settle(store, db, task["id"])
    store._recompute_task_status(db, task["id"])
    return one(db, "SELECT * FROM tasks WHERE id=%s", (task["id"],))


def cancel(db: TxConn, caller: str, reason: str) -> None:
    """Close the chain before resolving any child. Running leases remain fenced."""
    root = db.execute(
        """UPDATE peer_barriers SET status='cancelled'
        WHERE run=%s AND status IN ('open','sealed') RETURNING run,successor""",
        (caller,),
    ).fetchone()
    if not root:
        return
    stop_run(db, root["successor"] or caller, reason)
    db.execute(
        """UPDATE tool_calls SET status='cancelled',result=%s
                  WHERE run=%s AND name='mention_agent' AND status='waiting'""",
        (jsonb({"error_code": reason}), caller),
    )
    children = db.execute(
        """SELECT w.* FROM task_work_items w JOIN peer_batches p ON w.batch_id=p.batch_id
                           WHERE p.caller=%s AND w.status IN ('pending','queued','waiting','running')
                           ORDER BY w.id""",
        (caller,),
    ).fetchall()
    for child in children:
        stop_item(db, child, reason)


def parent_stop_reason(store: _StoreThreadsMixin, db: TxConn, run: Row) -> str | None:
    """Fence new work by an already claimed peer under the task lock."""
    if not run.get("batch_id"):
        return None
    row = db.execute(
        """SELECT b.status, ta.active, t.human_turn_epoch, parent.error_code
           FROM peer_batches p
           JOIN peer_barriers b ON b.run=p.caller
           JOIN runs parent ON parent.id=b.run
           JOIN tasks t ON t.id=b.task
           JOIN task_agents ta ON ta.task=t.id AND ta.agent_id=%s
           WHERE p.batch_id=%s AND t.id=%s""",
        (run["agent_id"], run["batch_id"], run["task"]),
    ).fetchone()
    if row is None:
        return None
    if not row["active"]:
        return "agent_not_in_thread"
    if row["status"] != "open" or row["human_turn_epoch"] != run["human_turn_epoch"]:
        return str(row["error_code"] or "preempted_by_user")
    if store._channel_thread_repo(db, run["task"]) and not store.can_access_task(
        run["ws"], run.get("initiating_user") or run["author"], run["task"], db=db
    ):
        return "channel_access_revoked"
    return None


def stop_run(db: TxConn, run_id: str, reason: str) -> None:
    r = db.execute(
        """UPDATE runs SET state='cancelled',error_code=%s
        WHERE id=%s AND state IN ('waiting','awaiting_children','queued') RETURNING *""",
        (reason, run_id),
    ).fetchone()
    if not r:
        return
    source = run_id
    if (
        r["resumed_from_run"]
        and (r["peer_resume"] or r["question_id"] or r["resume_payload"])
        and not r["cancel_checkpoint"]
    ):
        anc_ids = _ancestor_run_ids(db, str(run_id), str(r["resumed_from_run"]))
        anc_cp = (
            db.execute(
                """SELECT id FROM runs
                    WHERE id = ANY(%s) AND cancel_checkpoint IS NOT NULL
                    ORDER BY seq DESC LIMIT 1""",
                (anc_ids,),
            ).fetchone()
            if anc_ids
            else None
        )
        source = str(anc_cp["id"]) if anc_cp is not None else str(r["resumed_from_run"])
    db.execute(
        """UPDATE thread_checkpoints tc SET checkpoint_ref=r.cancel_checkpoint,
               pending_questions=NULL, question_id=NULL, interrupt_id=NULL, question_options=NULL
               FROM runs r WHERE r.id=%s AND r.cancel_checkpoint IS NOT NULL
               AND tc.task=r.task AND tc.agent_id=r.agent_id
               AND tc.checkpoint_ref->>'lease'=r.committed_lease""",
        (source,),
    )
    db.execute("UPDATE mcp_waits SET invalidated=TRUE WHERE run=%s", (source,))
    if r["work_item_id"]:
        db.execute(
            "UPDATE task_work_items SET status='cancelled',cancel_reason=%s WHERE id=%s AND run_id=%s",
            (reason, r["work_item_id"], run_id),
        )
        skip_downstream(db, r["batch_id"], r["stage_index"])
    record(db, run_id, "cancelled", {"reason": reason})


def skip_downstream(db: TxConn, batch: str, stage: int) -> None:
    db.execute(
        """UPDATE task_work_items SET status='cancelled',cancel_reason='dependency_failed'
        WHERE batch_id=%s AND stage_index>%s AND status='pending'""",
        (batch, stage),
    )


def stop_item(db: TxConn, item: Row, reason: str) -> None:
    if item["run_id"]:
        nested = db.execute(
            """SELECT b.run FROM peer_barriers b JOIN runs r
                       ON r.id=COALESCE(b.successor,b.run)
                       WHERE r.id=%s AND r.state IN ('awaiting_children','queued')
                       AND b.status!='cancelled'""",
            (item["run_id"],),
        ).fetchone()
        if nested:
            cancel(db, nested["run"], reason)
        else:
            stop_run(db, item["run_id"], reason)
    else:
        db.execute(
            """UPDATE task_work_items SET status='cancelled',cancel_reason=%s
                      WHERE id=%s AND status='pending'""",
            (reason, item["id"]),
        )
        skip_downstream(db, item["batch_id"], item["stage_index"])


def invalidate(
    store: _StoreThreadsMixin,
    db: TxConn,
    task: str,
    reason: str,
    *,
    agent: str | None = None,
    member: str | None = None,
) -> None:
    for b in db.execute(
        """SELECT b.run FROM peer_barriers b JOIN runs r ON r.id=COALESCE(b.successor,b.run)
                         WHERE b.task=%s AND b.status!='cancelled' AND r.state IN ('queued','awaiting_children')
                         AND (%s::text IS NULL OR r.agent_id=%s)
                         AND (%s::text IS NULL OR COALESCE(r.initiating_user,r.author)=%s)
                         ORDER BY r.seq""",
        (task, agent, agent, member, member),
    ).fetchall():
        cancel(db, b["run"], reason)
    if agent:
        for item in db.execute(
            """SELECT w.* FROM task_work_items w JOIN peer_batches p ON p.batch_id=w.batch_id
                               WHERE w.task=%s AND w.assignee_agent=%s AND w.status IN ('pending','queued','waiting')""",
            (task, agent),
        ).fetchall():
            stop_item(db, item, reason)
        settle(store, db, task)
