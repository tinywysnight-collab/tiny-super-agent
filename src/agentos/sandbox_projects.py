"""Authenticated project management. No provider calls occur inside these transactions."""

import hashlib
import ipaddress
import os
import re
import time
from collections.abc import Callable, Sequence
from typing import Annotated, Literal, Protocol

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from .channels import is_workspace_admin
from .db import TxConn, jsonb
from .deployment import sandbox_enabled
from .store import Problem, Row, Store, one, uid


class _TaskAccessStore(Protocol):
    def can_access_task(
        self, ws: str, user_id: str, task_id: str, *, db: TxConn | None = None
    ) -> bool: ...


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


def approved_https_available() -> bool:
    return sandbox_enabled() and bool(os.getenv("AGENTOS_SANDBOX_HTTPS_PROXY", "").strip())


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
        if data.network == "approved_https" and not approved_https_available():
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


def _active_operation_for(db: TxConn, row: Row, now: float) -> Row | None:
    holder = row.get("holder")
    if not holder or row["state"] not in ("creating", "live") or (row.get("deadline") or 0) <= now:
        return None
    op = db.execute(
        """SELECT o.id, o.run, o.attempt, o.generation
           FROM sandbox_operations o
           JOIN runs r ON r.id = o.run AND r.ws = o.ws AND r.task = o.task
           WHERE o.id = %s
             AND o.ws = %s
             AND o.task = %s
             AND o.project = %s
             AND o.state IN ('reserved', 'dispatched')
             AND o.generation = %s
             AND o.fence = %s
             AND r.state = 'running'
             AND o.attempt = r.attempts
             AND r.lease_until > %s""",
        (
            holder,
            row["ws"],
            row["task"],
            row["id"],
            row["generation"],
            row["fence"],
            now,
        ),
    ).fetchone()
    if not op:
        return None
    return {
        "id": str(op["id"]),
        "run": str(op["run"]),
        "attempt": int(op["attempt"]),
        "generation": int(op["generation"]),
    }


def _project_meaningful(db: TxConn, row: Row) -> bool:
    if (
        int(row["generation"] or 0) > 0
        or bool(row.get("sources"))
        or row.get("reset_at") is not None
        or row.get("failure") is not None
        or row.get("holder") is not None
        or row.get("reaper") is not None
        or row["state"] != "idle"
    ):
        return True
    pid = row["id"]
    check = db.execute(
        """SELECT (
            EXISTS(SELECT 1 FROM sandbox_volumes WHERE project=%s AND state!='deleted')
            OR EXISTS(SELECT 1 FROM sandbox_instances WHERE project=%s)
            OR EXISTS(SELECT 1 FROM sandbox_seeds WHERE project=%s)
            OR EXISTS(SELECT 1 FROM sandbox_revisions WHERE project=%s)
            OR EXISTS(SELECT 1 FROM sandbox_captures WHERE project=%s)
            OR EXISTS(SELECT 1 FROM sandbox_operations WHERE project=%s)
        ) AS has_evidence""",
        (pid, pid, pid, pid, pid, pid),
    ).fetchone()
    return bool(check and check["has_evidence"])


def _seed_valid(store: _TaskAccessStore | None, db: TxConn, row: Row) -> bool:
    if store is None:
        return True
    from .sandbox_engine import validate_seed

    try:
        validate_seed(store, db, row)
    except Problem:
        return False
    return True


def _recorded_primary_intact(db: TxConn, row: Row) -> bool:
    if int(row["generation"] or 0) <= 0:
        return True
    primary = db.execute(
        """SELECT state FROM sandbox_volumes
           WHERE project=%s AND purpose='primary' AND state!='deleted'""",
        (row["id"],),
    ).fetchone()
    return primary is not None and primary["state"] not in ("missing", "cleanup_pending", "deleted")


def _roster_agent_info(db: TxConn, ws: str, task_id: str, agent: str) -> Row | None:
    row = db.execute(
        """SELECT v.version,v.sandbox_profile AS profile,p.enabled,p.revoked,
            COALESCE((SELECT jsonb_agg(release ORDER BY release) FROM version_skills
             WHERE agent=v.agent AND version=v.version),'[]') AS skills
            FROM sandbox_roster ta JOIN versions v ON (v.agent,v.version)=(ta.agent_id,ta.version)
            JOIN agents a ON a.id=ta.agent_id AND a.ws=%s
            LEFT JOIN sandbox_profiles p ON p.id=v.sandbox_profile AND p.ws=a.ws
            WHERE ta.task=%s AND ta.agent_id=%s""",
        (ws, task_id, agent),
    ).fetchone()
    return dict(row) if row is not None else None


def _recovery_status(
    store: _TaskAccessStore | None,
    db: TxConn,
    row: Row,
    *,
    agents: Sequence[str],
    p_enabled: bool,
    p_revoked: bool,
    incident: str | None,
    has_pending_capture: bool,
    roster_cache: dict[str, Row | None],
) -> str:
    state = str(row["state"])
    if state == "deleting":
        return "deleting"
    if state == "stopping":
        return "stopping"
    if state == "missing":
        return "missing"
    if state == "quarantined" or incident:
        return "inspection"
    if agents:
        if not sandbox_enabled() or not p_enabled or p_revoked:
            return "unavailable"
        return "current"
    # Unassigned retained record
    if row.get("holder") or row.get("reaper") or state == "creating" or has_pending_capture:
        return "busy"
    if not sandbox_enabled() or not p_enabled or p_revoked:
        return "unavailable"
    if not _recorded_primary_intact(db, row):
        return "missing"
    if not _seed_valid(store, db, row):
        return "unavailable"
    dedicated = row.get("dedicated_agent")
    if dedicated is not None:
        if dedicated not in roster_cache:
            roster_cache[dedicated] = _roster_agent_info(db, row["ws"], row["task"], dedicated)
        av = roster_cache[dedicated]
        if (
            av is None
            or row["profile"] != av["profile"]
            or row["skills"] != av["skills"]
            or not common_access(
                db, row["ws"], row["id"], row["sources"], joining=(dedicated, av["version"])
            )
        ):
            return "incompatible"
    if state not in ("idle", "live"):
        return "unavailable"
    return "reusable"


def _classify_dedicated_candidate(
    store: _TaskAccessStore | None,
    db: TxConn,
    row: Row,
    av: Row,
    agent: str,
) -> tuple[bool, bool, str | None]:
    """Return `(meaningful, reusable, block_error_code)` for an unassigned dedicated candidate."""
    meaningful = _project_meaningful(db, row)
    state = str(row["state"])
    if state in ("deleting", "deleted"):
        return meaningful, False, "sandbox_incompatible"
    incident = db.execute(
        "SELECT 1 FROM sandbox_operations WHERE project=%s AND state='unknown' LIMIT 1",
        (row["id"],),
    ).fetchone()
    pending_cap = db.execute(
        "SELECT 1 FROM sandbox_captures WHERE project=%s AND status='pending' LIMIT 1",
        (row["id"],),
    ).fetchone()
    if (
        state not in ("idle", "live")
        or row.get("holder")
        or row.get("reaper")
        or incident
        or pending_cap
    ):
        return True, False, "sandbox_incompatible"
    if not _recorded_primary_intact(db, row):
        return True, False, "sandbox_incompatible"
    if (
        row["dedicated_agent"] != agent
        or row["profile"] != av["profile"]
        or row["skills"] != av["skills"]
    ):
        return meaningful, False, "sandbox_incompatible"
    if not common_access(db, row["ws"], row["id"], row["sources"], joining=(agent, av["version"])):
        return True, False, "sandbox_incompatible"
    if not _seed_valid(store, db, row):
        return True, False, "sandbox_invalid_seed"
    return meaningful, True, None


def assign(
    db: TxConn,
    task: Row,
    agent: str,
    mode: str,
    confirmed: bool,
    existing: str | None = None,
    *,
    store: _TaskAccessStore | None = None,
) -> None:
    key = task["id"]
    ws = task["ws"]
    av = _roster_agent_info(db, ws, key, agent)
    if av is None:
        raise Problem(404, "not_found")
    current_row = db.execute(
        """SELECT a.project,
                  CASE WHEN s.dedicated_agent IS NULL THEN 'shared' ELSE 'dedicated' END AS mode,
                  s.profile, s.skills, s.state, s.sources
           FROM sandbox_assignments a
           JOIN sandbox_workspaces s ON s.id = a.project
           WHERE a.task=%s AND a.agent=%s""",
        (key, agent),
    ).fetchone()
    if mode == "none":
        if existing is not None:
            exists_in_task = db.execute(
                "SELECT 1 FROM sandbox_workspaces WHERE id=%s AND task=%s AND ws=%s",
                (existing, key, ws),
            ).fetchone()
            if not exists_in_task:
                raise Problem(404, "not_found")
        if current_row is None:
            return
        detach(db, key, agent)
        return
    if mode not in ("shared", "dedicated") or (mode == "shared" and not confirmed):
        raise Problem(422, "sandbox_confirmation")
    if existing is not None:
        exists_in_task = db.execute(
            "SELECT 1 FROM sandbox_workspaces WHERE id=%s AND task=%s AND ws=%s",
            (existing, key, ws),
        ).fetchone()
        if not exists_in_task:
            raise Problem(404, "not_found")
    if not sandbox_enabled() or not av["enabled"] or av["revoked"]:
        raise Problem(422, "sandbox_unavailable")

    # Idempotent no-op check BEFORE any detach or holder refusal.
    if (
        current_row is not None
        and current_row["mode"] == mode
        and (existing is None or existing == current_row["project"])
    ):
        if (
            current_row["state"] in ("deleting", "deleted")
            or current_row["profile"] != av["profile"]
            or current_row["skills"] != av["skills"]
            or not common_access(
                db, ws, current_row["project"], current_row["sources"], joining=(agent, av["version"])
            )
        ):
            raise Problem(422, "sandbox_incompatible")
        return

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

    chosen_existing: str | None = existing
    if mode == "dedicated" and chosen_existing is None:
        # Automatic restoration over unassigned nondeleted dedicated records for (ws, task, agent).
        candidates = db.execute(
            """SELECT s.*
               FROM sandbox_workspaces s
               WHERE s.ws=%s AND s.task=%s AND s.dedicated_agent=%s AND s.state!='deleted'
                 AND NOT EXISTS(SELECT 1 FROM sandbox_assignments a WHERE a.project=s.id)
               ORDER BY s.created, s.id""",
            (ws, key, agent),
        ).fetchall()
        rm: list[Row] = []
        bm: list[Row] = []
        re_empty: list[Row] = []
        for cand in candidates:
            meaningful, reusable, _err = _classify_dedicated_candidate(store, db, cand, av, agent)
            if meaningful:
                if reusable:
                    rm.append(cand)
                else:
                    bm.append(cand)
            elif reusable:
                re_empty.append(cand)
        if len(rm) >= 2 or (len(rm) == 1 and len(bm) >= 1):
            raise Problem(409, "sandbox_choice_required")
        if len(rm) == 0 and len(bm) >= 1:
            raise Problem(409, "sandbox_history_unavailable")
        if len(rm) == 1 and len(bm) == 0:
            chosen_existing = str(rm[0]["id"])
        elif len(re_empty) >= 1:
            chosen_existing = str(min(re_empty, key=lambda r: (float(r["created"]), str(r["id"])))["id"])

    if chosen_existing:
        s = one(
            db,
            "SELECT * FROM sandbox_workspaces WHERE task=%s AND id=%s FOR UPDATE",
            (key, chosen_existing),
        )
        incident = db.execute(
            "SELECT 1 FROM sandbox_operations WHERE project=%s AND state='unknown' LIMIT 1",
            (chosen_existing,),
        ).fetchone()
        pending_cap = db.execute(
            "SELECT 1 FROM sandbox_captures WHERE project=%s AND status='pending' LIMIT 1",
            (chosen_existing,),
        ).fetchone()
        if (
            s["dedicated_agent"] != dedicated
            or s["profile"] != av["profile"]
            or s["skills"] != av["skills"]
            or s["state"] not in ("idle", "live")
            or s["holder"]
            or s["reaper"]
            or incident
            or pending_cap
            or not _recorded_primary_intact(db, s)
        ):
            raise Problem(422, "sandbox_incompatible")
        if not common_access(db, ws, chosen_existing, s["sources"], joining=(agent, av["version"])):
            raise Problem(422, "sandbox_incompatible")
        if not _seed_valid(store, db, s):
            raise Problem(409, "sandbox_invalid_seed")
        project = chosen_existing
    else:
        project = uid()
        db.execute(
            """INSERT INTO sandbox_workspaces(id,ws,task,profile,dedicated_agent,prefix,skills,created)
           VALUES(%s,%s,%s,%s,%s,'/workspace',%s,%s)""",
            (project, ws, key, av["profile"], dedicated, jsonb(av["skills"]), time.time()),
        )
    detach(db, key, agent)
    db.execute(
        """INSERT INTO sandbox_assignments(ws,task,agent,version,project)
        VALUES (%s,%s,%s,%s,%s)""",
        (ws, key, agent, av["version"], project),
    )
    db.execute("UPDATE tasks SET sandbox_revision=sandbox_revision+1 WHERE id=%s", (key,))
    if chosen_existing:
        db.execute("UPDATE sandbox_workspaces SET revision=revision+1 WHERE id=%s", (chosen_existing,))


def initial_assignments(
    db: TxConn,
    task: Row,
    targets: Sequence[str],
    choices: dict[str, str],
    confirmed: bool,
    *,
    store: _TaskAccessStore | None = None,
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
            assign(db, task, a, mode, confirmed, store=store)


def authorize(
    store: Store,
    db: TxConn,
    user: Row,
    task_id: str,
    *,
    owner: bool = False,
    lock: bool = True,
) -> Row:
    sql = "SELECT * FROM tasks WHERE id=%s AND ws=%s" + (" FOR UPDATE" if lock else "")
    task = one(db, sql, (task_id, user["ws"]))
    if not store.can_access_task(user["ws"], user["id"], task_id, db=db):
        raise Problem(404, "not_found")
    if owner and task["owner"] != user["id"]:
        raise Problem(403, "access_denied")
    return task


def inventory(
    db: TxConn,
    task: str,
    *,
    store: _TaskAccessStore | None = None,
    is_owner: bool = False,
) -> list[Row]:
    now = time.time()
    sb_enabled = sandbox_enabled()
    rows = db.execute(
        """SELECT s.*, t.sandbox_revision,
        CASE WHEN s.dedicated_agent IS NULL THEN 'shared' ELSE 'dedicated' END AS mode,
        p.revision AS profile_revision, p.enabled AS profile_enabled, p.revoked AS profile_revoked,
        p.network AS profile_network,
        (SELECT baseline FROM sandbox_seeds WHERE project=s.id) AS baseline,
        EXISTS(SELECT 1 FROM sandbox_seeds WHERE project=s.id) AS has_seed,
        EXISTS(SELECT 1 FROM sandbox_captures WHERE project=s.id AND status='pending') AS has_pending_capture,
        ARRAY(SELECT id FROM sandbox_captures WHERE project=s.id AND status='ready' ORDER BY created) AS captures,
        (SELECT id FROM sandbox_operations WHERE project=s.id AND state='unknown' LIMIT 1) AS incident,
        ARRAY(SELECT a.agent FROM sandbox_assignments a WHERE a.project=s.id ORDER BY a.agent) AS agents
        FROM sandbox_workspaces s
        JOIN tasks t ON t.id=s.task
        JOIN sandbox_profiles p ON p.id=s.profile
        WHERE s.task=%s AND s.state!='deleted'
        ORDER BY s.created,s.id""",
        (task,),
    ).fetchall()
    roster_cache: dict[str, Row | None] = {}
    out: list[Row] = []
    for row in rows:
        p_enabled = bool(row["profile_enabled"])
        p_revoked = bool(row["profile_revoked"])
        if not sb_enabled:
            profile_state = "unavailable"
        elif p_revoked:
            profile_state = "revoked"
        elif p_enabled:
            profile_state = "enabled"
        else:
            profile_state = "paused"
        seed_kind = (
            "none"
            if not row["has_seed"]
            else ("baseline" if row["baseline"] else "copy")
        )
        agents_list = list(row["agents"] or [])
        recovery = _recovery_status(
            store,
            db,
            row,
            agents=agents_list,
            p_enabled=p_enabled,
            p_revoked=p_revoked,
            incident=row["incident"],
            has_pending_capture=bool(row["has_pending_capture"]),
            roster_cache=roster_cache,
        )
        item: Row = {
            "id": row["id"],
            "profile": row["profile"],
            "profile_revision": row["profile_revision"],
            "profile_state": profile_state,
            "profile_network": row["profile_network"],
            "revision": row["revision"],
            "state": row["state"],
            "mode": row["mode"],
            "dedicated_agent": row["dedicated_agent"],
            "created": row["created"],
            "generation": row["generation"],
            "reset_at": row["reset_at"],
            "expires": row["expires"],
            "failure": row["failure"],
            "sandbox_revision": row["sandbox_revision"],
            "baseline": row["baseline"],
            "seed_kind": seed_kind,
            "recovery": recovery,
            "active_operation": _active_operation_for(db, row, now),
            "captures": list(row["captures"] or []),
            "incident": row["incident"],
            "agents": agents_list,
        }
        if is_owner:
            item["meaningful"] = _project_meaningful(db, row)
        out.append(item)
    return out


def _discover_assign_lock_targets(
    db: TxConn,
    ws: str,
    task_id: str,
    agent: str | None,
    explicit_project: str | None,
) -> tuple[list[str], list[str]]:
    """Scoped pre-lock discovery of involved task IDs and project IDs for sorted locking."""
    proj_ids: set[str] = set()
    if explicit_project:
        found = db.execute(
            "SELECT id FROM sandbox_workspaces WHERE id=%s AND task=%s AND ws=%s",
            (explicit_project, task_id, ws),
        ).fetchone()
        if found:
            proj_ids.add(str(found["id"]))
    if agent:
        for r in db.execute(
            "SELECT project FROM sandbox_assignments WHERE task=%s AND agent=%s",
            (task_id, agent),
        ).fetchall():
            proj_ids.add(str(r["project"]))
        for r in db.execute(
            """SELECT id FROM sandbox_workspaces
               WHERE ws=%s AND task=%s AND dedicated_agent=%s AND state!='deleted'""",
            (ws, task_id, agent),
        ).fetchall():
            proj_ids.add(str(r["id"]))
    for r in db.execute(
        """SELECT DISTINCT s.id FROM sandbox_workspaces s
           JOIN sandbox_assignments a ON a.project=s.id
           WHERE s.ws=%s AND s.task=%s AND s.dedicated_agent IS NULL""",
        (ws, task_id),
    ).fetchall():
        proj_ids.add(str(r["id"]))

    task_ids: set[str] = {task_id}
    if proj_ids:
        for r in db.execute(
            """SELECT DISTINCT src.task
               FROM sandbox_seeds b
               JOIN sandbox_revisions rev ON rev.id = b.source
               JOIN sandbox_workspaces src ON src.id = rev.project AND src.ws = %s
               WHERE b.project = ANY(%s) AND (NOT b.installed OR b.baseline)""",
            (ws, sorted(proj_ids)),
        ).fetchall():
            if r["task"]:
                task_ids.add(str(r["task"]))
    return sorted(task_ids), sorted(proj_ids)


def control(store: Store, db: TxConn, user: Row, key: str, data: Control) -> Row:
    if data.action == "assign":
        # Pre-discover without locks, then acquire task locks and project locks in ascending ID order.
        for _attempt in range(3):
            pre_tasks, pre_projects = _discover_assign_lock_targets(
                db, user["ws"], key, data.agent, data.project
            )
            try:
                with db._conn.transaction():
                    locked_tasks = db.execute(
                        "SELECT * FROM tasks WHERE ws=%s AND id=ANY(%s) ORDER BY id FOR UPDATE",
                        (user["ws"], pre_tasks),
                    ).fetchall()
                    task_map = {str(r["id"]): dict(r) for r in locked_tasks}
                    if key not in task_map:
                        raise Problem(404, "not_found")
                    task = task_map[key]
                    if not store.can_access_task(user["ws"], user["id"], key, db=db):
                        raise Problem(404, "not_found")
                    if task["owner"] != user["id"]:
                        raise Problem(403, "access_denied")
                    digest = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
                    old = db.execute(
                        "SELECT * FROM sandbox_controls WHERE task=%s AND actor=%s AND request_id=%s",
                        (key, user["id"], data.request_id),
                    ).fetchone()
                    if old:
                        if old["digest"] != digest:
                            raise Problem(409, "request_conflict")
                        return dict(old["result"])
                    if not data.agent or task["sandbox_revision"] != data.expected_revision:
                        raise Problem(409, "sandbox_stale")
                    if pre_projects:
                        db.execute(
                            "SELECT id FROM sandbox_workspaces WHERE task=%s AND id=ANY(%s) ORDER BY id FOR UPDATE",
                            (key, pre_projects),
                        ).fetchall()
                    post_tasks, post_projects = _discover_assign_lock_targets(
                        db, user["ws"], key, data.agent, data.project
                    )
                    if not (set(post_tasks) <= set(pre_tasks) and set(post_projects) <= set(pre_projects)):
                        # Set changed concurrently; roll back savepoint and rediscover.
                        raise _RediscoverRetry
                    assign(db, task, data.agent, data.mode, data.confirmed, data.project, store=store)
                    result: Row = {
                        "projects": inventory(db, key, store=store, is_owner=True),
                    }
                    db.execute(
                        "INSERT INTO sandbox_controls VALUES(%s,%s,%s,%s,%s)",
                        (key, user["id"], data.request_id, digest, jsonb(result)),
                    )
                    return result
            except _RediscoverRetry:
                continue
        raise Problem(409, "sandbox_stale")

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
    result = {}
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
    result["projects"] = inventory(db, key, store=store, is_owner=True)
    db.execute(
        "INSERT INTO sandbox_controls VALUES(%s,%s,%s,%s,%s)",
        (key, user["id"], data.request_id, digest, jsonb(result)),
    )
    return result


class _RediscoverRetry(Exception):
    pass


def mount_projects(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    @app.get("/api/sandbox/profiles")
    def profiles(user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection() as db:
            rows = db.execute(
                """SELECT id,revision,network,enabled,revoked FROM sandbox_profiles
                WHERE ws=%s ORDER BY revision DESC""",
                (user["ws"],),
            ).fetchall()
            return {
                "enabled": sandbox_enabled(),
                "approved_https_available": approved_https_available(),
                "profiles": rows,
            }

    @app.post("/api/sandbox/profiles")
    def change_profile(data: ProfileInput, user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection(True) as db:
            return profile_change(db, user, data)

    @app.get("/api/tasks/{task_id}/sandboxes")
    def projects(task_id: str, user: Annotated[Row, Depends(auth)]) -> list[Row]:
        with store.connection() as db:
            task = authorize(store, db, user, task_id, lock=False)
            return inventory(db, task_id, store=store, is_owner=task["owner"] == user["id"])

    @app.get("/api/tasks/{task_id}/sandboxes/{project}")
    def detail(task_id: str, project: str, user: Annotated[Row, Depends(auth)]) -> Row:
        for item in projects(task_id, user):
            if item["id"] == project:
                return item
        raise Problem(404, "not_found")

    @app.post("/api/tasks/{task_id}/sandboxes")
    def action(task_id: str, data: Control, user: Annotated[Row, Depends(auth)]) -> Row:
        for _ in range(3):
            try:
                with store.connection(True) as db:
                    return control(store, db, user, task_id, data)
            except _RediscoverRetry:
                continue
        raise Problem(409, "sandbox_stale")
