"""Immutable owner selections, quiesced capture, and independent seeds."""

from __future__ import annotations

import base64
import hashlib
import time
from typing import TYPE_CHECKING

from .db import TxConn, jsonb
from .sandbox_engine import Provider, intent, safe_relative, terminate
from .store import Problem, Row, Store, one, uid

if TYPE_CHECKING:
    from .sandbox_projects import Control


def capture(db: TxConn, project: Row, user: Row, control: Control) -> Row:
    paths = control.paths
    if (
        not paths
        or len(set(paths)) != len(paths)
        or not all(safe_relative(x) for x in paths)
        or project["holder"]
        or project["state"] not in ("idle", "live")
        or not project["generation"]
    ):
        raise Problem(409, "sandbox_invalid_capture")
    key = uid()
    db.execute(
        """UPDATE sandbox_workspaces SET state='stopping',fence=fence+1,
                revision=revision+1,reap_until=NULL WHERE id=%s""",
        (project["id"],),
    )
    db.execute(
        """INSERT INTO sandbox_captures VALUES (%s,%s,%s,%s,%s,'pending',%s)""",
        (key, project["id"], user["id"], jsonb(paths), project["fence"] + 1, time.time()),
    )
    return {"capture": key}


def seed(store: Store, db: TxConn, project: Row, user: Row, control: Control) -> None:
    item = one(
        db,
        """SELECT r.manifest,r.author,s.task,s.id FROM sandbox_revisions r
        JOIN sandbox_workspaces s ON r.project=s.id JOIN sandbox_captures c ON c.id=r.id
        WHERE r.id=%s AND s.ws=%s AND s.state NOT IN ('deleting','deleted') AND c.status='ready'""",
        (control.source_revision, user["ws"]),
    )
    if (
        item["id"] == project["id"]
        or (item["task"] == project["task"] and not control.baseline)
        or item["author"] != user["id"]
        or not store.can_access_task(user["ws"], user["id"], item["task"], db=db)
        or project["generation"]
        or project["state"] != "idle"
        or project["holder"]
        or db.execute("SELECT 1 FROM sandbox_seeds WHERE project=%s", (project["id"],)).fetchone()
    ):
        raise Problem(409, "sandbox_invalid_seed")
    db.execute(
        """INSERT INTO sandbox_seeds(project,source,author,baseline,manifest)
            VALUES(%s,%s,%s,%s,%s)""",
        (
            project["id"],
            control.source_revision,
            user["id"],
            control.baseline,
            jsonb(item["manifest"]),
        ),
    )
    db.execute("UPDATE sandbox_workspaces SET revision=revision+1 WHERE id=%s", (project["id"],))


def prepare_capture(store: Store, row: Row) -> Row | None:
    with store.connection(True) as db:
        one(db, "SELECT id FROM tasks WHERE id=%s FOR UPDATE", (row["task"],))
        s = one(db, "SELECT * FROM sandbox_workspaces WHERE id=%s FOR UPDATE", (row["id"],))
        if s["reaper"] != row["reaper"]:
            raise Problem(409, "superseded")
        db.execute(
            """UPDATE sandbox_volumes SET state='deleted',attachments='[]'
            WHERE project=%s AND purpose='scratch' AND state='cleanup_pending'""",
            (s["id"],),
        )
        request = db.execute(
            "SELECT * FROM sandbox_captures WHERE project=%s AND status='pending' FOR UPDATE",
            (s["id"],),
        ).fetchone()
        if not request:
            return None
        if (
            s["reaper"] != row["reaper"]
            or s["fence"] != request["fence"]
            or not store.can_access_task(row["ws"], request["author"], row["task"], db=db)
        ):
            db.execute("UPDATE sandbox_captures SET status='failed' WHERE id=%s", (request["id"],))
            return None
        v = intent(s, "scratch")
        # A stopped generation may be captured multiple times. Each reader owns a distinct allocation.
        v["generation"] = one(
            db,
            """SELECT coalesce(max(generation),0)+1 AS seq
            FROM sandbox_volumes WHERE project=%s AND purpose='scratch'""",
            (s["id"],),
        )["seq"]
        scratch = one(
            db,
            """INSERT INTO sandbox_volumes(name,namespace,project,generation,purpose,correlation,state)
            VALUES(%s,%s,%s,%s,'scratch',%s,'cleanup_pending')
            RETURNING *""",
            (v["name"], v["namespace"], s["id"], v["generation"], v["correlation"]),
        )
        return {"request": request, "scratch": scratch}


def attached(store: Store, row: Row, session: Row) -> None:
    with store.connection(True) as db:
        one(db, "SELECT id FROM tasks WHERE id=%s FOR UPDATE", (row["task"],))
        one(
            db,
            "SELECT id FROM sandbox_workspaces WHERE id=%s AND reaper=%s AND fence=%s FOR UPDATE",
            (row["id"], row["reaper"], row["fence"]),
        )
        for vol in sorted(session["volumes"], key=lambda v: v["name"]):
            db.execute(
                "UPDATE sandbox_volumes SET uid=%s,attachments=%s WHERE name=%s",
                (vol["uid"], jsonb([session["correlation"]]), vol["name"]),
            )


async def collect(store: Store, provider: Provider, row: Row, job: Row) -> Row:
    import asyncio

    scratch = job["scratch"]
    plan = row["plan"]
    primary = next(v for v in plan["volumes"] if v["purpose"] == "primary")
    if primary["uid"] != await provider.volume(primary, "verify"):
        raise Problem(409, "sandbox_volume_missing")
    scratch["uid"] = await provider.volume(scratch, "verify" if scratch["uid"] else "create")
    session = plan | {
        "volumes": [primary, scratch],
        "snapshot": True,
        "provider_id": None,
        "correlation": scratch["correlation"],
    }
    expected = job["request"]
    await asyncio.to_thread(attached, store, row, session)
    files = {}
    total = 0
    try:
        prior = await provider.find(session)
        if prior:
            await terminate(provider, session)
            return {"failed": True}
        session["provider_id"] = await provider.start(session)
        for path in expected["paths"]:
            answer = await provider.files(session, {"op": "snapshot", "path": path})
            if answer.get("error"):
                return {"failed": True}
            data = base64.b64decode(answer["data"], validate=True)
            total += len(data)
            if (
                len(data) > 5 * 1024 * 1024
                or total > 20 * 1024 * 1024
                or hashlib.sha256(data).hexdigest() != answer["sha256"]
            ):
                return {"failed": True}
            files[path] = {"data": answer["data"], "sha256": answer["sha256"]}
        return {"files": files}
    finally:
        await terminate(provider, session)
        await provider.volume(primary, "detached")
        await provider.volume(scratch, "detached")
        await provider.volume(scratch, "delete")


def save_capture(store: Store, db: TxConn, row: Row, manifest: Row) -> bool:
    job = one(
        db,
        "SELECT * FROM sandbox_captures WHERE project=%s AND status='pending' FOR UPDATE",
        (row["id"],),
    )
    success = (
        not manifest.get("failed")
        and row["fence"] == job["fence"]
        and store.can_access_task(row["ws"], job["author"], row["task"], db=db)
    )
    if success:
        db.execute(
            "INSERT INTO sandbox_revisions VALUES(%s,%s,%s,%s,%s,%s)",
            (job["id"], row["id"], row["revision"], job["author"], jsonb(manifest), time.time()),
        )
    db.execute(
        "UPDATE sandbox_captures SET status=%s WHERE id=%s",
        ("ready" if success else "failed", job["id"]),
    )
    return bool(success)
