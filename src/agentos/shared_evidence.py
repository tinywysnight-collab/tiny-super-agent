"""Explicit reads of accepted MCP observations within a single isolated batch."""

import json
import sqlite3
from collections.abc import Callable
from functools import partial

from .evidence_access import current_grant
from .store import Row, Store, mcp_execution_member

Reader = Callable[[int | None, int, int], Row | None]


def _eligible(db: sqlite3.Connection, run: Row) -> bool:
    """A configured delegation can also have a budget, but never shares snapshots."""
    if not (run.get("native_harness") and run.get("budget_child") and run.get("budget_batch")):
        return False
    return (
        Store._holds_lease(db, run)
        and db.execute(
            """SELECT 1 FROM runs r JOIN tasks t ON t.id=r.task
           JOIN delegated_tasks d ON d.child_task=t.id AND d.outcome_run IS NULL
           JOIN context_batches b ON b.batch=d.batch
           JOIN runs p ON p.id=b.batch JOIN tasks parent ON parent.id=p.task
           WHERE r.id=? AND t.id=? AND t.agent_id=? AND t.version=? AND b.batch=?
             AND t.ws=? AND parent.ws=t.ws AND parent.agent_id=t.agent_id
             AND parent.version=t.version AND r.author=? AND p.author=r.author""",
            (
                run["id"],
                run["task"],
                run["agent_id"],
                run["version"],
                run["budget_batch"],
                run["ws"],
                mcp_execution_member(run),
            ),
        ).fetchone()
        is not None
    )


def reader_for(store: Store, run: Row) -> Reader | None:
    with store.connection() as db:
        return partial(read, store, run) if _eligible(db, run) else None


def read(
    store: Store, run: Row, receipt_id: int | None = None, offset: int = 0, limit: int = 2000
) -> Row | None:
    """Omit arguments, credentials and bodies from the index. Never refresh grants."""
    if not 0 <= offset < 2**63 - 1 or (receipt_id is not None and not 0 < receipt_id < 2**63):
        return None
    member = mcp_execution_member(run)
    with store.connection() as db:
        if not _eligible(db, run):
            return None
        # A peer may receive unrelated turns after its original assignment is complete.
        rows = db.execute(
            """WITH origins(id) AS (
                 SELECT :batch
                 UNION ALL SELECT r.id FROM delegated_tasks d JOIN runs r ON r.task=d.child_task
                   LEFT JOIN runs last ON last.id=d.outcome_run
                  WHERE d.batch=:batch AND d.child_task!=:task
                    AND (d.outcome_run IS NULL OR r.seq<=last.seq)
               )
               SELECT c.seq,c.name,length(c.result) AS total,s.auth,s.id AS server,g.revision,
                      CASE WHEN :receipt IS NOT NULL THEN substr(c.result,:offset+1,:size) END AS data
                 FROM origins o JOIN runs r ON r.id=o.id JOIN tasks t ON r.task=t.id
                 JOIN versions v ON v.agent=t.agent_id AND v.version=t.version
                 JOIN tool_calls c ON c.run=r.id JOIN mcp_read_scopes g ON g.receipt=c.seq
                 JOIN mcp_readonly_tools ro ON ro.tool=c.name
                 JOIN mcp_tools m ON m.id=c.name AND m.active
                 JOIN mcp_servers s ON s.id=m.server AND s.ws=t.ws
                WHERE t.ws=:ws AND t.agent_id=:agent AND t.version=:version
                  AND g.member=:member AND r.author=:member
                  AND c.status='completed' AND NOT c.framework
                  AND c.name IN (SELECT value FROM json_each(v.tools))
                  AND c.name IN (SELECT value FROM json_each(:tools))
                  AND (:receipt IS NULL OR c.seq=:receipt)
                ORDER BY c.seq LIMIT 20 OFFSET :skip""",
            {
                "batch": run["budget_batch"],
                "task": run["task"],
                "member": member,
                "agent": run["agent_id"],
                "version": run["version"],
                "ws": run["ws"],
                "tools": json.dumps(run["tools"]),
                "receipt": receipt_id,
                "size": min(4000, max(1, limit)),
                "offset": offset,
                "skip": offset if receipt_id is None else 0,
            },
        ).fetchall()
    observations = []
    grants: dict[str, str | None] = {}
    for row in rows:
        server = row["server"]
        if server not in grants:
            grants[server] = (
                "anonymous" if row["auth"] == "anonymous" else current_grant(store, server, member)
            )
        if grants[server] != row["revision"]:
            continue
        item = {"receipt_id": row["seq"], "tool": row["name"], "total": row["total"]}
        if receipt_id is not None:
            return item | {"offset": offset, "data": row["data"]}
        observations.append(item)
    return {"observations": observations} if receipt_id is None else None
