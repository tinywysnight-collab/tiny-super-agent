"""Fenced project operations. No provider requests under a database lock."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass

from .db import TxConn, jsonb
from .deployment import sandbox_enabled
from .store import Problem, Row, Store, one, uid


@dataclass(frozen=True)
class Slot:
    scope: str
    turn: str
    call: str
    child: str = "-"


@dataclass(frozen=True)
class Ticket:
    id: str
    fence: int
    project: str
    generation: int
    replay: Row | None = None
    call_id: str = ""


def retained_access(db: TxConn, row: Row) -> bool:
    from .sandbox_projects import common_access

    # The durable manifest is committed only on completion. Include an
    # in-flight batch so a permission change also fences the following command.
    sources = row["sources"]
    if row["holder"]:
        pending = db.execute(
            """SELECT outcome->'sources' AS sources FROM sandbox_operations
               WHERE id=%s AND project=%s AND state='dispatched'""",
            (row["holder"], row["id"]),
        ).fetchone()
        if pending and pending["sources"]:
            sources = sources + pending["sources"]
    return common_access(db, row["ws"], row["id"], sources)


def unavailable(db: TxConn, row: Row, target: str | None) -> str | None:
    if row["state"] == "quarantined":
        return "sandbox_quarantined"
    if row["state"] == "missing":
        return "sandbox_volume_missing"
    if not row["enabled"] or not sandbox_enabled() or row["id"] != target:
        return "sandbox_unavailable"
    if row["state"] in ("stopping", "deleting", "deleted") or not retained_access(db, row):
        return "sandbox_unavailable"
    return None


class Project:
    def __init__(self, store: Store, run: Row, *, checkpoint: Row | None = None):
        self.checkpoint = checkpoint
        self.store = store
        self.run = run
        self.origin = run.get("origin_run_id") or run["id"]

    def binding(self, db: TxConn) -> Row | None:
        run = self.run
        if not self.store.can_access_task(
            run["ws"], run.get("initiating_user") or run["author"], run["task"], db=db
        ):
            raise Problem(403, "channel_access_revoked")
        return db.execute(
            """SELECT s.*,a.prefix AS alias,p.enabled,p.image,p.network,
             host(p.cache_ip) AS ip,p.certificate,
             (SELECT baseline FROM sandbox_seeds WHERE project=s.id) AS baseline
             FROM sandbox_assignments a JOIN sandbox_workspaces s ON a.project=s.id
             JOIN sandbox_profiles p ON p.id=s.profile
             JOIN sandbox_roster ta ON ta.task=a.task AND ta.agent_id=a.agent
             JOIN versions v ON (v.agent,v.version)=(a.agent,a.version)
             WHERE a.ws=%s AND a.task=%s AND a.agent=%s AND a.version=%s AND ta.version=a.version
               AND NOT p.revoked AND v.sandbox_profile=p.id FOR UPDATE OF s""",
            (run["ws"], run["task"], run["agent_id"], run["version"]),
        ).fetchone()

    def context(self, paths: set[str] | None = None) -> Row:
        if bool(self.run.get("is_eval")):
            return {}
        if not self.run.get("sandbox_target") and not self.run.get("sandbox_profile"):
            return {}
        with self.store.connection(True) as db:
            one(db, "SELECT id FROM tasks WHERE id=%s FOR UPDATE", (self.run["task"],))
            s = self.binding(db)
            if not s:
                return {}
            root = s["alias"]
            if not root:
                root = "/workspace"
                while paths and any(p == root or p.startswith(root + "/") for p in paths):
                    root = "/agentos-workspace-" + uid()[:12]
                db.execute(
                    "UPDATE sandbox_assignments SET prefix=%s WHERE project=%s AND agent=%s",
                    (root, s["id"], self.run["agent_id"]),
                )
            reason = unavailable(db, s, self.run.get("sandbox_target"))
            status: Row = {"mode": "dedicated" if s["dedicated_agent"] else "shared", "root": root}
            if s["baseline"]:
                status["read_only_baseline"] = "/baseline"
            if reason:
                return status | {"reason": reason}
            return status | {
                "shell_root": "/workspace",
                "generation": s["generation"],
                "reset": bool(s["reset_at"]),
            }

    def checked(self, db: TxConn, ticket: Ticket | None = None) -> Row:
        if not self.store._lock_and_check_lease(db, self.run)[0]:
            raise Problem(409, "superseded")
        s = self.binding(db)
        if not s:
            raise Problem(403, "access_denied")
        reason = unavailable(db, s, self.run.get("sandbox_target"))
        if reason:
            raise Problem(409, reason)
        if ticket and (
            s["id"] != ticket.project
            or s["holder"] != ticket.id
            or s["fence"] != ticket.fence
            or s["generation"] != ticket.generation
            or (s["deadline"] or 0) <= time.time()
        ):
            raise Problem(409, "superseded")
        return s

    def acquire(self, slot: Slot, request: Row) -> Ticket:
        if not slot.turn or not slot.call:
            raise Problem(422, "sandbox_missing_identity")
        digest = hashlib.sha256(
            json.dumps([self.run["sandbox_target"], request], sort_keys=True).encode()
        ).hexdigest()
        with self.store.connection(True) as db:
            s = self.checked(db)
            if self.checkpoint:
                # Reserve the slot and its resumable root checkpoint atomically.
                # A replacement Worker must be able to replay the existing call ID.
                db.execute(
                    """UPDATE runs SET active_checkpoint_ref=%s
                   WHERE id=%s AND lease=%s AND state='running'""",
                    (jsonb(self.checkpoint), self.run["id"], self.run["lease"]),
                )
            keys = (self.origin, self.run["agent_id"], slot.scope, slot.turn, slot.call, slot.child)
            old = db.execute(
                """SELECT * FROM sandbox_operations
                WHERE (origin,agent,scope,turn,call,child)=(%s,%s,%s,%s,%s,%s) FOR UPDATE""",
                keys,
            ).fetchone()
            if old:
                if old["digest"] != digest:
                    raise Problem(409, "request_conflict")
                if old["state"] in ("completed", "failed"):
                    replay = dict(old["outcome"])
                    replay.pop("_effect", None)
                    return Ticket(
                        old["id"], old["fence"], s["id"], old["generation"], replay, slot.call
                    )
                if old["state"] != "reserved":
                    raise Problem(409, "tool_outcome_unknown")
            now = time.time()
            if s["holder"]:
                raise Problem(409, "sandbox_busy")
            op = old["id"] if old else uid()
            generation = s["generation"] + int(s["state"] == "idle")
            fence = s["fence"] + 1
            if s["state"] == "idle":
                db.execute(
                    """INSERT INTO sandbox_instances(project,generation,correlation,state)
                    VALUES (%s,%s,%s,'reserved')""",
                    (s["id"], generation, uid()),
                )
            db.execute(
                """UPDATE sandbox_workspaces SET holder=%s,deadline=%s,fence=%s,
                 generation=%s,state=CASE WHEN state='idle' THEN 'creating' ELSE state END WHERE id=%s""",
                (op, now + 30, fence, generation, s["id"]),
            )
            db.execute(
                """INSERT INTO sandbox_operations(id,ws,task,project,run,
                 origin,agent,scope,turn,call,child,digest,generation,fence,attempt,state,created)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'reserved',%s)
                 ON CONFLICT (id) DO UPDATE SET run=excluded.run,attempt=excluded.attempt,
                 generation=excluded.generation,fence=excluded.fence""",
                (
                    op,
                    self.run["ws"],
                    self.run["task"],
                    s["id"],
                    self.run["id"],
                    *keys,
                    digest,
                    generation,
                    fence,
                    self.run["attempts"],
                    now,
                ),
            )
            return Ticket(op, fence, s["id"], generation, None, slot.call)

    def record_phase(self, db: TxConn, ticket: Ticket, phase: str) -> None:
        from .execution_log import record

        record(
            db,
            str(self.run["id"]),
            "sandbox_phase",
            {
                "attempt": int(self.run["attempts"]),
                "project": ticket.project,
                "operation": ticket.id,
                "call_id": ticket.call_id,
                "generation": int(ticket.generation),
                "phase": phase,
            },
        )

    def renew(self, ticket: Ticket, *, phase: str | None = None) -> None:
        with self.store.connection(True) as db:
            self.checked(db, ticket)
            db.execute(
                "UPDATE sandbox_workspaces SET deadline=%s WHERE id=%s",
                (time.time() + 30, ticket.project),
            )
            if phase is not None:
                self.record_phase(db, ticket, phase)

    def dispatched(
        self, ticket: Ticket, *, sources: list[Row] | None = None, phase: str | None = None
    ) -> None:
        with self.store.connection(True) as db:
            s = self.checked(db, ticket)
            if sources:
                from .sandbox_projects import common_access

                if not common_access(db, s["ws"], ticket.project, sources):
                    raise Problem(403, "sandbox_input_denied")
            if (
                db.execute(
                    """UPDATE sandbox_operations SET state='dispatched',outcome=%s
                        WHERE id=%s AND state='reserved'""",
                    (jsonb({"sources": sources}) if sources else None, ticket.id),
                ).rowcount
                != 1
            ):
                raise Problem(409, "tool_outcome_unknown")
            if phase is not None:
                self.record_phase(db, ticket, phase)

    def finish(
        self,
        ticket: Ticket,
        result: Row,
        *,
        failed: bool = False,
        sources: list[Row] | None = None,
        export: Row | None = None,
    ) -> None:
        with self.store.connection(True) as db:
            self.checked(db, ticket)
            if export is not None:
                from .sandbox_files import publish

                publish(db, self.run, export, result["file_id"])
            db.execute(
                """UPDATE sandbox_operations SET state=%s,
                   outcome=%s || jsonb_build_object('_effect', (state='dispatched' AND %s) OR %s)
                   WHERE id=%s""",
                (
                    "failed" if failed else "completed",
                    jsonb(result),
                    not failed,
                    export is not None or bool(sources),
                    ticket.id,
                ),
            )
            db.execute(
                """UPDATE sandbox_workspaces SET holder=NULL,deadline=NULL,expires=%s,
               revision=revision+1,sources=sources || %s WHERE id=%s""",
                (time.time() + 900, jsonb(sources or []), ticket.project),
            )

    def lost(self, ticket: Ticket, cause: str = "response_lost") -> None:
        with self.store.connection(True) as db:
            one(db, "SELECT id FROM tasks WHERE id=%s FOR UPDATE", (self.run["task"],))
            row = one(
                db, "SELECT * FROM sandbox_workspaces WHERE id=%s FOR UPDATE", (ticket.project,)
            )
            if row["holder"] == ticket.id and row["fence"] == ticket.fence:
                abandon(db, row, cause)


def abandon(db: TxConn, row: Row, cause: str = "lease_lost") -> None:
    unknown = db.execute(
        """UPDATE sandbox_operations SET state='unknown',outcome=coalesce(outcome,'{}') || %s
        WHERE id=%s AND state='dispatched' RETURNING outcome->'sources' AS sources""",
        (jsonb({"cause": cause}), row["holder"]),
    ).fetchone()
    if not unknown and row["state"] == "live" and cause == "sandbox_inventory_unavailable":
        # A failed preflight grants no access and does not extend the current instance's TTL.
        db.execute(
            """UPDATE sandbox_workspaces SET holder=NULL,deadline=NULL,fence=fence+1,
            revision=revision+1 WHERE id=%s""",
            (row["id"],),
        )
        return
    if (
        not unknown
        and row["state"] == "creating"
        and cause
        in (
            "timeout",
            "response_lost",
            "cancelled",
            "lease_lost",
            "authorization_or_lease_lost",
            "sandbox_inventory_unavailable",
        )
    ):
        # No user operation dispatched. Keep the correlation and volume intents
        # for a bounded retry even when discovery is temporarily offline.
        db.execute(
            """UPDATE sandbox_workspaces SET holder=NULL,deadline=NULL,fence=fence+1,
            revision=revision+1,expires=coalesce(expires,%s) WHERE id=%s""",
            (time.time() + 900, row["id"]),
        )
        return
    if unknown and unknown["sources"]:
        # A lost staging response can leave files visible after owner recovery.
        db.execute(
            "UPDATE sandbox_workspaces SET sources=sources || %s WHERE id=%s",
            (jsonb(unknown["sources"]), row["id"]),
        )
    if cause == "sandbox_invalid_seed":
        db.execute("UPDATE sandbox_workspaces SET failure=%s WHERE id=%s", (cause, row["id"]))
    db.execute(
        """UPDATE sandbox_workspaces SET holder=NULL,deadline=NULL,fence=fence+1,
          revision=revision+1,reap_until=NULL,state=%s WHERE id=%s""",
        ("quarantined" if unknown else "stopping", row["id"]),
    )


def fence_revoked(db: TxConn, task: str, member: str) -> None:
    """Under the task lock, retire projects used by the revoked initiator."""
    projects = db.execute(
        """SELECT s.* FROM sandbox_workspaces s WHERE task=%s
        AND state IN ('live','creating') AND EXISTS (
            SELECT 1 FROM runs r WHERE r.task=s.task AND r.sandbox_target=s.id
            AND coalesce(r.initiating_user,r.author)=%s)
        ORDER BY s.id FOR UPDATE""",
        (task, member),
    ).fetchall()
    for project in projects:
        abandon(db, project, "channel_access_revoked")


def inspect_incident(
    db: TxConn, project: Row, user: Row, incident: str | None, inspection: str | None, *, ack: bool
) -> Row:
    if (
        project["state"] != "quarantined"
        or db.execute(
            """SELECT 1 FROM sandbox_instances
        WHERE project=%s AND state NOT IN ('reserved','stopped')""",
            (project["id"],),
        ).fetchone()
    ):
        raise Problem(409, "sandbox_busy")
    item = one(
        db,
        """SELECT id,run,generation,created,outcome->>'cause' AS cause FROM sandbox_operations
        WHERE project=%s AND id=%s AND state='unknown' FOR UPDATE""",
        (project["id"], incident),
    )
    identity = {
        "incident": incident,
        "fence": project["fence"],
        "generation": project["generation"],
    }
    if not ack:
        key = uid()
        db.execute(
            """INSERT INTO sandbox_revisions VALUES(%s,%s,%s,%s,%s,%s)""",
            (key, project["id"], project["revision"], user["id"], jsonb(identity), time.time()),
        )
        return {"inspection": key, "evidence": item}
    if not db.execute(
        """SELECT 1 FROM sandbox_revisions WHERE id=%s AND project=%s
        AND revision=%s AND author=%s AND manifest=%s""",
        (inspection, project["id"], project["revision"], user["id"], jsonb(identity)),
    ).fetchone():
        raise Problem(409, "sandbox_stale")
    db.execute(
        """UPDATE sandbox_operations SET state='acknowledged',acknowledged_at=%s,
        acknowledged_by=%s WHERE id=%s""",
        (time.time(), user["id"], incident),
    )
    db.execute(
        "UPDATE sandbox_instances SET state='stopped' WHERE project=%s AND state='reserved'",
        (project["id"],),
    )
    db.execute(
        """UPDATE sandbox_workspaces SET state='idle',revision=revision+1 WHERE id=%s
        AND NOT EXISTS(SELECT 1 FROM sandbox_operations WHERE project=%s AND state='unknown')""",
        (project["id"], project["id"]),
    )
    return {}
