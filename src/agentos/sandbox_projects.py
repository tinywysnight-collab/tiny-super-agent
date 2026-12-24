"""Authenticated project management. No provider calls occur inside these transactions."""

import hashlib
import ipaddress
import os
import re
import time
from collections.abc import Callable, Sequence
from typing import Annotated, Literal

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from .channels import is_workspace_admin
from .db import TxConn, jsonb
from .deployment import sandbox_enabled
from .store import Problem, Row, Store, one, uid


def capable_worker() -> bool:
    return sandbox_enabled() and all(
        os.getenv("AGENTOS_SANDBOX_" + key)
        for key in (
            "ENDPOINT",
            "API_KEY",
            "IMAGE",
            "CACHE_IP",
            "CERT_SHA256",
            "INVENTORY",
            "INVENTORY_KEY",
        )
    )


def operator_profile() -> tuple[str, str, str]:
    image = os.getenv("AGENTOS_SANDBOX_IMAGE", "")
    cert = os.getenv("AGENTOS_SANDBOX_CERT_SHA256", "")
    try:
        address = ipaddress.IPv4Address(os.getenv("AGENTOS_SANDBOX_CACHE_IP", ""))
    except ValueError as exc:
        raise Problem(422, "sandbox_unavailable") from exc
    if (
        not sandbox_enabled()
        or not re.fullmatch(r"[\w./:-]+@sha256:[0-9a-f]{64}", image)
        or not re.fullmatch("[0-9a-f]{64}", cert)
    ):
        raise Problem(422, "sandbox_unavailable")
    return image, str(address), cert


def validate_grant(
    db: TxConn, user: Row, data: Row, current: Row | None, groups: Sequence[str]
) -> str | None:
    old = current.get("sandbox_profile") if current else None
    grant = data.get("sandbox_profile", old)
    if data.get("expected_version") is not None and (
        not current or current["version"] != data["expected_version"]
    ):
        raise Problem(409, "sandbox_stale")
    if old != grant and not is_workspace_admin(user):
        raise Problem(403, "access_denied")
    if grant is None:
        return None
    if not {"files_read", "files_write"}.issubset(groups):
        raise Problem(422, "sandbox_files_required")
    if (grant != old or "sandbox_profile" in data) and (
        not sandbox_enabled()
        or not db.execute(
            "SELECT 1 FROM sandbox_profiles WHERE id=%s AND ws=%s AND enabled AND NOT revoked",
            (grant, user["ws"]),
        ).fetchone()
    ):
        raise Problem(422, "sandbox_unavailable")
    return str(grant)


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    network: Literal["packages", "approved_https"] = "packages"
    action: Literal["create", "pause", "resume", "revoke"] = "create"
    profile: str | None = None


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["assign", "recycle", "delete", "acknowledge", "inspect", "capture", "seed"]
    request_id: str = Field(min_length=1, max_length=180)
    expected_revision: int = Field(ge=0)
    project: str | None = None
    agent: str | None = None
    mode: Literal["none", "dedicated", "shared"] = "none"
    confirmed: bool = False
    incident: str | None = None
    inspection: str | None = None
    paths: list[str] = Field(default_factory=list, max_length=64)
    source_revision: str | None = None
    baseline: bool = False


def profile_change(db: TxConn, user: Row, data: ProfileInput) -> Row:
    if not is_workspace_admin(user):
        raise Problem(403, "access_denied")
    ws = user["ws"]
    one(db, "SELECT id FROM workspaces WHERE id=%s FOR UPDATE", (ws,))
    if data.action == "create":
        image, ip, cert = operator_profile()
        if data.network == "approved_https" and not os.getenv("AGENTOS_SANDBOX_HTTPS_PROXY"):
            raise Problem(422, "sandbox_unavailable")
        current = one(
            db, "SELECT COALESCE(max(revision),0) AS n FROM sandbox_profiles WHERE ws=%s", (ws,)
        )
        if current["n"] != data.expected_revision:
            raise Problem(409, "sandbox_stale")
        return one(
            db,
            """INSERT INTO sandbox_profiles(id,ws,revision,network,image,cache_ip,certificate,created)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,revision,network,enabled,revoked""",
            (uid(), ws, current["n"] + 1, data.network, image, ip, cert, time.time()),
        )
    row = one(
        db,
        "SELECT *,host(cache_ip) ip FROM sandbox_profiles WHERE ws=%s AND id=%s FOR UPDATE",
        (ws, data.profile),
    )
    if row["revision"] != data.expected_revision or row["revoked"]:
        raise Problem(409, "sandbox_stale")
    if data.action == "resume" and operator_profile() != (
        row["image"],
        row["ip"],
        row["certificate"],
    ):
        raise Problem(422, "sandbox_unavailable")
    if data.action != "resume":
        db.execute(
            """UPDATE sandbox_workspaces SET fence=fence+1,revision=revision+1,
          state=CASE WHEN state IN ('live','creating') THEN 'stopping' ELSE state END
          WHERE profile=%s AND state NOT IN ('deleted','deleting')""",
            (data.profile,),
        )
    return one(
        db,
        """UPDATE sandbox_profiles SET enabled=%s,revoked=%s WHERE id=%s
             RETURNING id,revision,network,enabled,revoked""",
        (data.action == "resume", data.action == "revoke", data.profile),
    )


def detach(db: TxConn, task: str, agent: str) -> None:
    row = db.execute(
        "DELETE FROM sandbox_assignments WHERE task=%s AND agent=%s RETURNING project",
        (task, agent),
    ).fetchone()
    if row:
        db.execute(
            """UPDATE sandbox_workspaces SET revision=revision+1,fence=fence+1,
            state=CASE WHEN state IN ('live','creating') THEN 'stopping' ELSE state END
            WHERE id=%s""",
            (row["project"],),
        )
        db.execute("UPDATE tasks SET sandbox_revision=sandbox_revision+1 WHERE id=%s", (task,))


def common_access(
    db: TxConn, ws: str, project: str, sources: list[Row], *, joining: tuple[str, int] | None = None
) -> bool:
    """Require each pinned participant to be able to read every staged source."""
    from .model_connections import resolve

    if not sources:
        return True
    members = {
        r["agent"]: r["version"]
        for r in db.execute(
            "SELECT agent,version FROM sandbox_assignments WHERE project=%s AND ws=%s",
            (project, ws),
        ).fetchall()
    }
    if joining:
        members[joining[0]] = joining[1]
    for agent, version in members.items():
        grants = one(
            db, "SELECT system_tools FROM versions WHERE agent=%s AND version=%s", (agent, version)
        )["system_tools"]
        if grants is not None and "read_file" not in grants:
            return False
        revision = resolve(db, ws, "", agent, version)["revision"]
        flags = (
            one(
                db,
                "SELECT input_media FROM model_connection_revisions WHERE revision=%s",
                (revision,),
            )["input_media"]
            if revision
            else []
        )
        for source in sources:
            if "kind" not in source:
                # Preserve the original audience for legacy receipts without provenance.
                if agent not in source.get("agents", []):
                    return False
                continue
            if source.get("modality") and source["modality"] not in (flags or []):
                return False
            if source["kind"] == "generated" and source.get("scope") not in (
                "main",
                "main-" + agent,
            ):
                return False
    return bool(members)


def assign(
    db: TxConn, task: Row, agent: str, mode: str, confirmed: bool, existing: str | None = None
) -> None:
    key = task["id"]
    av = one(
        db,
        """SELECT v.version,v.sandbox_profile AS profile,p.enabled,p.revoked,
            COALESCE((SELECT jsonb_agg(release ORDER BY release) FROM version_skills
             WHERE agent=v.agent AND version=v.version),'[]') AS skills
            FROM sandbox_roster ta JOIN versions v ON (v.agent,v.version)=(ta.agent_id,ta.version)
            JOIN agents a ON a.id=ta.agent_id AND a.ws=%s
            LEFT JOIN sandbox_profiles p ON p.id=v.sandbox_profile AND p.ws=a.ws
            WHERE ta.task=%s AND ta.agent_id=%s""",
        (task["ws"], key, agent),
    )
    if mode == "none":
        detach(db, key, agent)
        return
    if mode not in ("shared", "dedicated") or (mode == "shared" and not confirmed):
        raise Problem(422, "sandbox_confirmation")
    if not sandbox_enabled() or not av["enabled"] or av["revoked"]:
        raise Problem(422, "sandbox_unavailable")
    shared = db.execute(
        """SELECT DISTINCT s.id FROM sandbox_workspaces s JOIN sandbox_assignments a ON s.id=a.project
         WHERE s.task=%s AND s.dedicated_agent IS NULL""",
        (key,),
    ).fetchone()
    if mode == "shared" and shared:
        if existing and existing != shared["id"]:
            raise Problem(422, "sandbox_incompatible")
        existing = shared["id"]
    dedicated = agent if mode == "dedicated" else None
    if existing:
        s = one(
            db,
            "SELECT * FROM sandbox_workspaces WHERE task=%s AND id=%s FOR UPDATE",
            (key, existing),
        )
        if (
            s["dedicated_agent"] != dedicated
            or s["profile"] != av["profile"]
            or s["skills"] != av["skills"]
            or s["state"] not in ("idle", "live")
            or s["holder"]
        ):
            raise Problem(422, "sandbox_incompatible")
        if not common_access(
            db, task["ws"], existing, s["sources"], joining=(agent, av["version"])
        ):
            raise Problem(422, "sandbox_incompatible")
        project = existing
    else:
        project = uid()
        db.execute(
            """INSERT INTO sandbox_workspaces(id,ws,task,profile,dedicated_agent,prefix,skills,created)
           VALUES(%s,%s,%s,%s,%s,'/workspace',%s,%s)""",
            (project, task["ws"], key, av["profile"], dedicated, jsonb(av["skills"]), time.time()),
        )
    detach(db, key, agent)
    db.execute(
        """INSERT INTO sandbox_assignments(ws,task,agent,version,project)
        VALUES (%s,%s,%s,%s,%s)""",
        (task["ws"], key, agent, av["version"], project),
    )
    db.execute("UPDATE tasks SET sandbox_revision=sandbox_revision+1 WHERE id=%s", (key,))
    if existing:
        db.execute("UPDATE sandbox_workspaces SET revision=revision+1 WHERE id=%s", (existing,))


def initial_assignments(
    db: TxConn, task: Row, targets: Sequence[str], choices: dict[str, str], confirmed: bool
) -> None:
    if not choices and not sandbox_enabled():
        return
    if not choices.keys() <= set(targets):
        raise Problem(422, "sandbox_incompatible")
    for a in targets:
        eligible = (
            sandbox_enabled()
            and db.execute(
                """SELECT 1 FROM task_agents ta
           JOIN versions v ON (v.agent,v.version)=(ta.agent_id,ta.version)
           JOIN sandbox_profiles p ON p.id=v.sandbox_profile
           WHERE ta.task=%s AND ta.agent_id=%s AND p.enabled AND NOT p.revoked""",
                (task["id"], a),
            ).fetchone()
        )
        mode = choices.get(a, "dedicated" if eligible else "none")
        if mode != "none":
            assign(db, task, a, mode, confirmed)


def authorize(store: Store, db: TxConn, user: Row, task_id: str, *, owner: bool = False) -> Row:
    task = one(db, "SELECT * FROM tasks WHERE id=%s AND ws=%s FOR UPDATE", (task_id, user["ws"]))
    if not store.can_access_task(user["ws"], user["id"], task_id, db=db):
        raise Problem(404, "not_found")
    if owner and task["owner"] != user["id"]:
        raise Problem(403, "access_denied")
    return task


def inventory(db: TxConn, task: str) -> list[Row]:
    return [
        dict(row)
        for row in db.execute(
            """SELECT s.id,s.profile,s.revision,s.state,
        CASE WHEN s.dedicated_agent IS NULL THEN 'shared' ELSE 'dedicated' END mode,
        s.generation,s.reset_at,s.expires,s.failure,t.sandbox_revision,
        (SELECT revision FROM sandbox_profiles WHERE id=s.profile) AS profile_revision,
        (SELECT baseline FROM sandbox_seeds WHERE project=s.id) AS baseline,
        ARRAY(SELECT id FROM sandbox_captures WHERE project=s.id AND status='ready' ORDER BY created) captures,
        (SELECT id FROM sandbox_operations WHERE project=s.id AND state='unknown' LIMIT 1) incident,
        ARRAY(SELECT a.agent FROM sandbox_assignments a WHERE a.project=s.id ORDER BY a.agent) agents
        FROM sandbox_workspaces s JOIN tasks t ON t.id=s.task WHERE s.task=%s AND s.state!='deleted'
        ORDER BY s.created,s.id""",
            (task,),
        )
    ]


def control(store: Store, db: TxConn, user: Row, key: str, data: Control) -> Row:
    task = authorize(store, db, user, key, owner=True)
    digest = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    old = db.execute(
        "SELECT * FROM sandbox_controls WHERE task=%s AND actor=%s AND request_id=%s",
        (key, user["id"], data.request_id),
    ).fetchone()
    if old:
        if old["digest"] != digest:
            raise Problem(409, "request_conflict")
        return dict(old["result"])
    result: Row = {}
    if data.action == "assign":
        if not data.agent or task["sandbox_revision"] != data.expected_revision:
            raise Problem(409, "sandbox_stale")
        assign(db, task, data.agent, data.mode, data.confirmed, data.project)
    else:
        project = one(
            db,
            "SELECT * FROM sandbox_workspaces WHERE id=%s AND task=%s FOR UPDATE",
            (data.project, key),
        )
        if project["revision"] != data.expected_revision or project["state"] in (
            "deleting",
            "deleted",
        ):
            raise Problem(409, "sandbox_stale")
        if data.action in ("inspect", "acknowledge"):
            from .sandbox_journal import inspect_incident

            if data.action == "acknowledge" and not data.confirmed:
                raise Problem(409, "sandbox_confirmation")
            result = inspect_incident(
                db, project, user, data.incident, data.inspection, ack=data.action == "acknowledge"
            )
        elif data.action == "capture":
            from .sandbox_snapshot import capture

            result = capture(db, project, user, data)
        elif data.action == "seed":
            from .sandbox_snapshot import seed

            seed(store, db, project, user, data)
        elif data.action in ("delete", "recycle"):
            deleting = data.action == "delete"
            if deleting and not data.confirmed:
                raise Problem(422, "sandbox_confirmation")
            if (
                project["holder"]
                or project["state"] in ("creating", "stopping")
                or (
                    project["state"] == "quarantined"
                    and (
                        not deleting
                        or project["reaper"]
                        or db.execute(
                            "SELECT 1 FROM sandbox_instances WHERE project=%s AND state!='stopped'",
                            (project["id"],),
                        ).fetchone()
                    )
                )
            ):
                raise Problem(409, "sandbox_busy")
            state = (
                "deleting"
                if deleting
                else ("stopping" if project["state"] == "live" else project["state"])
            )
            db.execute(
                """UPDATE sandbox_workspaces SET revision=revision+1, fence=fence+1,
                state=%s WHERE id=%s""",
                (state, data.project),
            )
            if deleting:
                db.execute("DELETE FROM sandbox_assignments WHERE project=%s", (data.project,))
                db.execute(
                    "UPDATE tasks SET sandbox_revision=sandbox_revision+1 WHERE id=%s", (key,)
                )
        else:
            raise Problem(422, "sandbox_unavailable")
    result["projects"] = inventory(db, key)
    db.execute(
        "INSERT INTO sandbox_controls VALUES(%s,%s,%s,%s,%s)",
        (key, user["id"], data.request_id, digest, jsonb(result)),
    )
    return result


def mount_projects(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    @app.get("/api/sandbox/profiles")
    def profiles(user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection() as db:
            rows = db.execute(
                """SELECT id,revision,network,enabled,revoked FROM sandbox_profiles
                WHERE ws=%s ORDER BY revision DESC""",
                (user["ws"],),
            ).fetchall()
            return {"enabled": sandbox_enabled(), "profiles": rows}

    @app.post("/api/sandbox/profiles")
    def change_profile(data: ProfileInput, user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection(True) as db:
            return profile_change(db, user, data)

    @app.get("/api/tasks/{task_id}/sandboxes")
    def projects(task_id: str, user: Annotated[Row, Depends(auth)]) -> list[Row]:
        with store.connection() as db:
            authorize(store, db, user, task_id)
            return inventory(db, task_id)

    @app.get("/api/tasks/{task_id}/sandboxes/{project}")
    def detail(task_id: str, project: str, user: Annotated[Row, Depends(auth)]) -> Row:
        for item in projects(task_id, user):
            if item["id"] == project:
                return item
        raise Problem(404, "not_found")

    @app.post("/api/tasks/{task_id}/sandboxes")
    def action(task_id: str, data: Control, user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection(True) as db:
            return control(store, db, user, task_id, data)
