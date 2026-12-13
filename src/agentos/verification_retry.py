"""Transfer a private, failed verification stage to one explicitly requested run."""

import asyncio
import json
import sqlite3
from contextlib import closing

from langchain.agents.middleware.todo import PlanningState
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from . import batch_budget
from .answer_verification import (
    REVISION,
    active_stage,
    prepare_candidate,
    snapshot,
    valid_retry,
    verification_context,
)
from .evidence_access import evidence_available, renew_evidence
from .execution_log import record
from .model_connections import binding
from .pending_writes import require_confirmed_effects
from .store import Problem, Row, Store, _verification_criteria, approval_scope, one, uid

UNAVAILABLE = "verification_retry_unavailable"


def authorized(db: sqlite3.Connection, run: Row, *, recovering: bool = False) -> bool:
    """Recheck the original authority and model, including after a queue wait."""
    origin = run["verification_origin"]
    if not db.execute(
        """SELECT 1 FROM runs r JOIN task_members m ON m.task=r.task AND m.member=r.author
           WHERE r.id=? AND r.task=? AND r.ws=? AND r.author=? AND (r.state='completed' OR (r.state='failed' AND (? OR EXISTS (
               SELECT 1 FROM run_events e WHERE e.kind='queued' AND e.run=?
               AND json_extract(e.data,'$.verification_origin')=r.id
               AND json_extract(e.data,'$.checkpoint_recovery')=1))))
           AND NOT EXISTS (SELECT 1 FROM delegated_tasks WHERE child_task=r.task)
           AND NOT EXISTS (SELECT 1 FROM pending_routes WHERE task=r.task)""",
        (origin, run["task"], run["ws"], run["author"], recovering, run["id"]),
    ).fetchone():
        return False
    scope = approval_scope(db, origin)
    if scope and scope["approver"] != run["author"]:
        return False
    try:
        require_confirmed_effects(db, json.dumps([*run["evidence_runs"], origin]))
    except Problem:
        return False
    original = binding(db, origin, active_stage(db, {"id": origin}))
    current = original if run["id"] == origin else binding(db, run["id"], "agent")
    return bool(original) and all(original[k] == run.get(k) == current.get(k) for k in ("revision", "model"))


def can_publish(store: Store, db: sqlite3.Connection, run: Row) -> bool:
    """Close the gap between the last assessment and the checkpoint commit."""
    if not authorized(db, run):
        return False
    candidate = run["frozen_candidate"]
    context, _ = verification_context(run, candidate)
    expected: str = candidate["_resume"]["digest"]
    return snapshot(store, context).digest(context, candidate["text"]) == expected


def _source(
    db: sqlite3.Connection, user: Row, task: str, failed: str | None, *, recovering: bool = False,
) -> Row:
    source = one(
        db,
        """SELECT r.*,t.thread_id,t.status,v.tools,p.enabled,p.trigger,p.sources,p.candidate,
                  json_extract(q.data,'$.verification_origin') AS origin,
                  json_extract(q.data,'$.checkpoint_recovery') AS checkpoint_recovery,
                  json_extract(h.limits,'$.input_limit') AS allowance
           FROM tasks t JOIN task_members m ON m.task=t.id
           JOIN versions v ON v.agent=t.agent_id AND v.version=t.version
           LEFT JOIN agent_harness_limits h ON h.agent=t.agent_id AND h.version=t.version
           JOIN runs r ON r.task=t.id
           LEFT JOIN run_harness_policy p ON p.run=r.id
           LEFT JOIN run_events q ON q.run=r.id AND q.kind='queued'
           WHERE t.id=? AND t.ws=? AND m.member=? ORDER BY r.seq DESC LIMIT 1""",
        (task, user["ws"], user["id"]),
    )
    if failed is not None and failed != source["id"]:
        raise Problem(409, UNAVAILABLE)
    if source["author"] != user["id"]:
        raise Problem(403, "access_denied")
    if not source["enabled"] or (not recovering and not source["candidate"]):
        raise Problem(409, UNAVAILABLE)
    source.update(
        verification_origin=source["origin"] or source["id"],
        evidence_runs=json.loads(source["sources"]), tools=json.loads(source["tools"]),
    )
    source.update(binding(db, source["id"], active_stage(db, source)))
    if not authorized(db, source, recovering=recovering):
        raise Problem(409, UNAVAILABLE)
    return source


def _eligible(
    store: Store, db: sqlite3.Connection, user: Row, task: str, failed: str | None = None,
) -> tuple[Row, Row]:
    source = _source(db, user, task, failed)
    if source["status"] != "completed" or source["state"] != "completed":
        raise Problem(409, UNAVAILABLE)
    candidate: Row = json.loads(source["candidate"])
    if not valid_retry(candidate.get("_retry")) or candidate.get("state") != "completed":
        raise Problem(409, UNAVAILABLE)
    _check_access(store, db, source)
    return source, candidate


def _check_access(store: Store, db: sqlite3.Connection, source: Row) -> None:
    if not evidence_available(store, source):
        raise Problem(409, "source_unavailable")
    batch_budget.attach(db, source)
    if (batch_budget.used_for_run(db, source) >= (source["allowance"] or batch_budget.DEFAULT_INPUT)
            or (source.get("budget_batch")
                and batch_budget.used(db, source) >= batch_budget.ceiling(source, verification=True))):
        raise Problem(409, UNAVAILABLE)


def action(store: Store, db: sqlite3.Connection, user: Row, task: str) -> Row:
    try:
        source, candidate = _eligible(store, db, user, task)
    except Problem:
        return {}
    return {"verification_retry": {"run_id": source["id"], "stage": candidate["_retry"]["stage"]}}


def enqueue(store: Store, user: Row, task: str, failed: str) -> Row:
    """The write lock serializes clicks against later turns and other retry requests."""
    with store.connection(True) as db:
        source, candidate = _eligible(store, db, user, task, failed)
        return _queue(db, source, candidate)


def _queue(db: sqlite3.Connection, source: Row, candidate: Row) -> Row:
    failed, task = source["id"], source["task"]
    candidate["_resume"] = candidate.pop("_retry")
    stage = candidate["_resume"]["stage"]
    run = uid()
    db.execute(
        "INSERT INTO runs(id,task,ws,author,request_id,input,state) VALUES (?,?,?,?,?,?,'queued')",
        (run, task, source["ws"], source["author"], uid(), source["input"]),
    )
    db.execute("INSERT INTO run_model_bindings VALUES (?,'agent',?,?)",
               (run, source["revision"], source["model"]))
    db.execute("INSERT INTO run_reasoning_overrides SELECT ?,reasoning_effort "
               "FROM run_reasoning_overrides WHERE run=?", (run, failed))
    db.execute(
        "INSERT INTO run_harness_policy(run,enabled,trigger,sources,candidate) VALUES (?,1,?,?,?)",
        (run, source["trigger"], source["sources"], json.dumps(candidate)),
    )
    db.execute("UPDATE run_harness_policy SET candidate=NULL WHERE run=?", (failed,))
    db.execute("UPDATE tasks SET status='queued' WHERE id=?", (task,))
    record(db, run, "queued", {
        "mode": "verification_retry", "retry_of": failed, "stage": stage,
        "verification_origin": source["verification_origin"],
        **({"checkpoint_recovery": True} if source.get("checkpoint_recovery") else {}),
        **({"dispatch_run": source["budget_batch"]} if source.get("budget_batch") else {}),
    })
    return {"run_id": run, "thread_id": source["thread_id"], "stage": stage, "status": "queued"}


def _interrupted(db: sqlite3.Connection, user: Row, task: str, failed: str) -> Row:
    source = _source(db, user, task, failed, recovering=True)
    if (source["state"] != "failed" or source["status"] != "failed"
            or source["candidate"] is not None or source["origin"] or source["evidence_runs"]
            or approval_scope(db, failed) or db.execute(
                """SELECT 1 FROM runs WHERE task=? AND id!=?
                   UNION ALL SELECT 1 FROM thread_checkpoints WHERE task=?
                   UNION ALL SELECT 1 FROM run_events WHERE run=? AND (kind='review_synthesis'
                       OR (kind='tool_request' AND json_extract(data,'$.effect'))
                       OR (kind='model_request' AND json_extract(data,'$.stage')='revision'))""",
                (task, failed, task, failed),
            ).fetchone()):
        raise Problem(409, UNAVAILABLE)
    receipts = [json.loads(r[0]) for r in db.execute(
        """SELECT data FROM run_events WHERE run=? AND kind IN ('answer_verification','failed')
           ORDER BY seq""", (failed,),
    )]
    if len(receipts) != 3:
        raise Problem(409, UNAVAILABLE)
    start, end, failure = receipts
    if (start.get("status") != "checking" or start.get("policy") != REVISION
            or not start.get("required") or start.get("attempts") != 0
            or end.get("status") != "unverified" or end.get("revision_attempted") is not False
            or end.get("reason") != "source_unavailable" or not end.get("attempts")
            or failure.get("error") != "source_unavailable"):
        raise Problem(409, UNAVAILABLE)
    source.update(verification_trigger=source["trigger"], checkpoint_recovery=True,
                  verification_criteria=_verification_criteria(db, task, include_workflow=False),
                  expected_digest=start.get("candidate"))
    return source


def _read_draft(store: Store, thread: str) -> tuple[Row, list[Row] | None]:
    database = store.cfg.database.absolute()
    directory = database.parent / (database.name + ".checkpoints") / thread
    try:
        path, = directory.glob("*.sqlite3")
        if path.is_symlink():
            raise Problem(409, UNAVAILABLE)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            # Let LangGraph materialize delta channels without invoking any graph node.
            graph = StateGraph(PlanningState).add_edge(START, END).compile(checkpointer=SqliteSaver(conn))
            saved = graph.get_state({"configurable": {"thread_id": thread}})
        if saved.next or saved.interrupts or not saved.values:
            raise Problem(409, UNAVAILABLE)
        values = saved.values
        last = values["messages"][-1]
        if (not isinstance(last, AIMessage) or not last.id or not last.text.strip()
                or last.tool_calls or last.invalid_tool_calls):
            raise Problem(409, UNAVAILABLE)
        return {
            "state": "completed", "text": last.text, "_message_id": last.id,
            "checkpoint_ref": {"lease": path.stem, "checkpoint_id": saved.config["configurable"]["checkpoint_id"]},
            "checkpoint_input_seq": None, "partial_text": None,
        }, values.get("todos")
    except (ValueError, KeyError, IndexError, TypeError, OSError, sqlite3.Error) as exc:
        raise Problem(409, UNAVAILABLE) from exc


async def recover_initial(store: Store, user: Row, task: str, failed: str) -> Row:
    """Operator recovery for a lost initial retry record. Never accept a caller-supplied draft."""
    def prepare() -> Row:
        with store.connection() as db:
            return _interrupted(db, user, task, failed)

    def commit(source: Row) -> Row:
        draft, todos = _read_draft(store, source["thread_id"])
        with store.connection(True) as db:
            current = _interrupted(db, user, task, failed)
            _check_access(store, db, current)
            last = db.execute(
                """SELECT json_extract(data,'$.call_id') FROM run_events WHERE run=?
                   AND kind='model_response' AND json_extract(data,'$.stage')='agent'
                   AND json_extract(data,'$.action')='finish'
                   AND NOT coalesce(json_extract(data,'$.subagent'),0) ORDER BY seq DESC LIMIT 1""",
                (failed,),
            ).fetchone()
            candidate = prepare_candidate(db, current, draft, todos)
            context, trigger = verification_context(current, candidate)
            view = snapshot(store, context)
            key = view.digest(context, draft["text"])
            if (not last or last[0] != draft["_message_id"] or view.gap or not view.mcp_receipts
                    or current["thread_id"] != source["thread_id"]
                    or key != current["expected_digest"] or key != source["expected_digest"]):
                raise Problem(409, UNAVAILABLE)
            candidate["_retry"] = {"stage": "grader", "digest": key,
                                   "can_revise": bool(trigger and not current["trigger"])}
            return _queue(db, current, candidate)

    source = await asyncio.to_thread(prepare)
    if not await renew_evidence(store, source):
        raise Problem(409, "source_unavailable")
    return await asyncio.to_thread(commit, source)
