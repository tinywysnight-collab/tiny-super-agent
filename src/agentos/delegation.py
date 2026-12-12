"""Commit configured child tasks and resume their parent from accepted outcomes."""

import asyncio
import json
import sqlite3
import time

import httpx

from .execution_log import record
from .store import Problem, Row, Store, mcp_execution_member, uid


class AssignmentUnavailable(Problem):
    """Return the batch to the parent while its checkpoint and evidence are available."""

    def __init__(self, reason: str) -> None:
        super().__init__(409, reason)


def required_servers(
    db: sqlite3.Connection, run: Row, assignments: list[Row], candidates: list[Row],
) -> set[str]:
    from .pr_actions import approved_tool

    by_id = {entry["id"]: entry for entry in candidates}
    if not assignments or any(
        part.get("agent_id") not in by_id or not isinstance(part.get("brief"), str)
        or not part["brief"].strip() for part in assignments
    ):
        raise Problem(422, "invalid_delegation")
    servers: set[str] = set()
    for part in assignments:
        if "/large_tool_results/" in part["brief"]:
            raise AssignmentUnavailable("delegation_parent_file")
        required = part.get("required_tools")
        if not isinstance(required, list) or not all(isinstance(t, str) for t in required):
            raise AssignmentUnavailable("delegation_requirements_missing")
        if not set(required).issubset(by_id[part["agent_id"]]["tools"]):
            raise AssignmentUnavailable("delegation_tool_unavailable")
        for tool in set(required):
            remote = db.execute(
                """SELECT t.active,t.name,s.id,s.github,s.auth,
                          EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.server=s.id AND c.member=?) AS connected
                   FROM mcp_tools t JOIN mcp_servers s ON s.id=t.server WHERE t.id=? AND s.ws=?""",
                (mcp_execution_member(run), tool, run["ws"]),
            ).fetchone()
            scope = run.get("approval_scope")
            if scope and not approved_tool(scope, dict(remote) if remote else None,
                                           {"repo": scope["repo"], "number": scope["number"]}):
                raise AssignmentUnavailable("delegation_tool_unavailable")
            if remote:
                if not remote["active"]:
                    raise AssignmentUnavailable("delegation_tool_unavailable")
                if remote["auth"] != "anonymous":
                    if not remote["connected"]:
                        raise AssignmentUnavailable("delegation_connection_required")
                    servers.add(remote["id"])
    return servers


async def prepare_assignment(store: Store, run: Row, assignments: list[Row]) -> None:
    from . import mcp_connections as mcp

    def check() -> set[str]:
        with store.connection() as db:
            return required_servers(db, run, assignments, store._delegate_candidates(db, run))

    for server_id in await asyncio.to_thread(check):
        srv = await asyncio.to_thread(mcp.server, store, run["ws"], server_id)
        try:
            await mcp.token_for(store, srv, mcp_execution_member(run))
        except (Problem, httpx.HTTPError) as exc:
            raise AssignmentUnavailable("delegation_connection_required") from exc


def create_children(
    db: sqlite3.Connection, run: Row, assignments: list[Row], candidates: list[Row], default_model: str, *, isolated: bool = False
) -> None:
    from .model_connections import bind, resolve

    required_servers(db, run, assignments, candidates)
    by_id = {entry["id"]: entry for entry in candidates}
    batch = run["id"]
    parent = run["task"]
    db.execute("INSERT INTO delegation_batches(dispatch_run,parent_task) VALUES (?,?)", (batch, parent))
    if isolated:
        ceiling = run.get("harness_limits", {}).get("child_limit", 4)
        db.execute("INSERT INTO context_batches VALUES (?,?)", (batch, ceiling))
    children = []
    for position, part in enumerate(assignments):
        target = by_id[part["agent_id"]]
        setting = {"model": run["model"]} if isolated else resolve(db, run["ws"], default_model, target["id"])
        brief = part["brief"].strip()
        child, thread, child_run = uid(), uid(), uid()
        db.execute(
            """INSERT INTO tasks(id,thread_id,router_id,ws,owner,agent_id,version,model,title,status,created)
               SELECT ?,?,t.router_id,t.ws,t.owner,?,?,?,?,'queued',? FROM tasks t WHERE t.id=?""",
            (child, thread, target["id"], target["version"], setting["model"],
             brief[:90], time.time(), parent),
        )
        db.execute(
            "INSERT INTO delegated_tasks(child_task,batch,position) VALUES (?,?,?)",
            (child, batch, position),
        )
        db.execute(
            """INSERT INTO runs(id,task,ws,author,request_id,input,state)
               VALUES (?,?,?,?,?,?,'queued')""",
            (child_run, child, run["ws"], run["author"], uid(), brief),
        )
        if isolated:
            db.execute("INSERT INTO run_model_bindings SELECT ?,stage,revision,model FROM run_model_bindings WHERE run=?",
                       (child_run, batch))
        else:
            bind(db, child_run, "agent", setting)
        db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (?,?,'user',?)", (child, child_run, brief),
        )
        db.execute("INSERT INTO pr_approval_runs SELECT ?,action FROM pr_approval_runs WHERE run=?", (child_run,run["id"]))
        record(db, child_run, "queued", {
            "mode": "delegated", "agent_id": target["id"], "agent": target["name"],
            "version": target["version"], "parent_task": parent,
            **({"questions": part["questions"]} if part.get("questions") else {}),
        })
        children.append(child)
    event: Row = {"count": len(children), "children": children}
    if isolated:
        event.update(child_limit=ceiling, pending=children[ceiling:])
    record(db, batch, "delegated", event)


def publish_batch_question(db: sqlite3.Connection, batch: str) -> None:
    question = db.execute(
        """SELECT q.*,r.task FROM delegation_questions q JOIN runs r ON r.id=q.batch
           WHERE q.batch=? AND q.reply_run IS NULL ORDER BY q.position LIMIT 1""", (batch,),
    ).fetchone()
    if question:
        db.execute("UPDATE tasks SET status='waiting',question_id=? WHERE id=?",
                   (question["question_id"], question["task"]))
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (?,?,'assistant',?)",
                   (question["task"], batch, question["prompt"]))
        record(db, batch, "waiting", {"question_id": question["question_id"],
                                       "question_options": json.loads(question["options"])})


def synthesis_question(db: sqlite3.Connection, task: str, question: str) -> sqlite3.Row | None:
    """Attach a pending synthesis interrupt to the batch when accepting its answer."""
    batch: sqlite3.Row | None = db.execute(
        """INSERT INTO delegation_questions(question_id,batch,interrupt_id,position,prompt,options)
           SELECT ?,b.dispatch_run,c.interrupt_id,
                  (SELECT COALESCE(MAX(q.position)+1,0) FROM delegation_questions q WHERE q.batch=b.dispatch_run),
                  (SELECT text FROM messages WHERE run=s.id AND role='assistant' ORDER BY seq DESC LIMIT 1),
                  COALESCE(json_extract(e.data,'$.question_options'),'[]')
           FROM delegation_batches b JOIN runs s ON s.id=b.synthesis_run
           JOIN thread_checkpoints c ON c.task=b.parent_task JOIN run_events e ON e.run=s.id
           WHERE b.parent_task=? AND s.state='waiting' AND e.kind='waiting'
             AND json_extract(e.data,'$.question_id')=? RETURNING batch""",
        (question, task, question),
    ).fetchone()
    return batch


def child_finished(db: sqlite3.Connection, child: Row) -> None:
    assignment = db.execute(
        """UPDATE delegated_tasks SET outcome_run=? WHERE child_task=? AND outcome_run IS NULL
           RETURNING batch""",
        (child["id"], child["task"]),
    ).fetchone()
    if assignment is None:
        return
    # The last accepted terminal write creates the synthesis in this transaction.
    # A restarted or late Worker cannot create a second continuation.
    batch = assignment["batch"]
    dispatch = db.execute(
        """SELECT r.*,t.agent_id,t.version,a.display_name AS name FROM runs r
           JOIN tasks t ON t.id=r.task JOIN agents a ON a.id=t.agent_id
           WHERE r.id=? AND NOT EXISTS (
               SELECT 1 FROM delegated_tasks WHERE batch=r.id AND outcome_run IS NULL)""",
        (batch,),
    ).fetchone()
    if dispatch is None:
        return
    synthesis = uid()
    db.execute(
        """INSERT INTO runs(id,task,ws,author,request_id,input,state)
           VALUES (?,?,?,?,?,?,'queued')""",
        (synthesis, dispatch["task"], dispatch["ws"], dispatch["author"], uid(), dispatch["input"]),
    )
    db.execute("""INSERT INTO run_model_bindings SELECT ?,stage,revision,model
        FROM run_model_bindings WHERE run=? AND stage IN ('agent','fallback') """,(synthesis,batch))
    db.execute("INSERT INTO pr_approval_runs SELECT ?,action FROM pr_approval_runs WHERE run=?", (synthesis,batch))
    db.execute("UPDATE delegation_batches SET synthesis_run=? WHERE dispatch_run=?", (synthesis, batch))
    db.execute("UPDATE tasks SET status='queued' WHERE id=? AND question_id IS NULL", (dispatch["task"],))
    record(db, synthesis, "queued", {
        "mode": "synthesis", "dispatch_run": batch, "agent_id": dispatch["agent_id"],
        "agent": dispatch["name"], "version": dispatch["version"],
    })


def assignment_evidence(db: sqlite3.Connection, task: str, through: int) -> list[Row]:
    receipts = db.execute(
        """SELECT c.seq,c.run,c.name,c.args,c.result,f.finding,
                  CASE WHEN EXISTS(SELECT 1 FROM run_events e WHERE e.run=r.id AND e.kind='queued'
                       AND json_extract(e.data,'$.question_id') IS NOT NULL) THEN r.input ELSE '' END AS member_reply
           FROM tool_calls c JOIN runs r ON r.id=c.run
           LEFT JOIN delegated_readme_findings f ON f.receipt=c.seq
           WHERE r.task=? AND r.seq<=? AND c.status='completed' AND NOT c.framework ORDER BY c.seq""",
        (task, through),
    )
    return [
        {"receipt_id": row["seq"], "name": row["name"],
         "args": json.loads(row["args"]), "result": json.loads(row["result"]),
         **({"member_reply": row["member_reply"], "run_id": row["run"]} if row["name"] == "weather" else {}),
         **({"finding": row["finding"]} if row["finding"] is not None else {})}
        for row in receipts
    ]


def accepted_results(db: sqlite3.Connection, dispatch_run: str) -> list[Row]:
    children = db.execute(
        """SELECT t.id,t.thread_id,t.agent_id,a.display_name,t.version,r.id AS outcome,r.seq,r.state,
                  (SELECT input FROM runs WHERE task=t.id ORDER BY seq LIMIT 1) AS assignment
           FROM delegated_tasks d JOIN tasks t ON t.id=d.child_task
           JOIN runs r ON r.id=d.outcome_run JOIN agents a ON a.id=t.agent_id
           WHERE d.batch=? ORDER BY d.position""",
        (dispatch_run,),
    )
    results = []
    for child in children:
        texts = [m["text"] for m in db.execute(
            "SELECT text FROM messages WHERE run=? AND role='assistant' ORDER BY seq",
            (child["outcome"],),
        )]
        error = texts.pop() if child["state"] == "failed" else None
        results.append({
            "agent_id": child["agent_id"], "name": child["display_name"], "version": child["version"],
            "thread_id": child["thread_id"], "status": child["state"],
            "answer": "\n\n".join(texts), "error": error, "assignment": child["assignment"],
            "evidence": assignment_evidence(db, child["id"], child["seq"]),
        })
    return results


def repository_history(db: sqlite3.Connection, task: str, through: int) -> list[Row] | None:
    origin = db.execute(
        """SELECT r.task,r.seq FROM delegated_tasks d JOIN runs r ON r.id=d.batch
           WHERE d.child_task=?""", (task,),
    ).fetchone()
    if origin is None:
        return None
    # Only actual member messages may provide repository authority. The stored
    # initial user-role message of a child is its model-authored assignment brief.
    return [dict(row) for row in db.execute(
        """SELECT m.role,m.text FROM messages m JOIN runs r ON r.id=m.run
           WHERE m.role='user' AND (
              (r.task=? AND r.seq<=?) OR
              (r.task=? AND r.seq<=? AND r.seq>(SELECT MIN(seq) FROM runs WHERE task=?)))
           ORDER BY m.seq""",
        (origin["task"], origin["seq"], task, through, task),
    )]
