"""Shared upload and assignment checks. The Agent version owns grants, the turn owns media."""

import time
from collections.abc import Iterable, Sequence
from typing import Literal

from pydantic import BaseModel, Field

from .db import TxConn
from .model_connections import normalize_input_media, resolve
from .store import CURRENT_AGENTS, Problem, Row, Store, one


class UploadCheck(BaseModel):
    agent_id: str | None = Field(default=None, max_length=180)
    agent_ids: list[str] = Field(default_factory=list, max_length=20)
    thread_id: str | None = Field(default=None, max_length=180)
    attachment_ids: list[str] = Field(default_factory=list, max_length=2)
    media: list[Literal["image", "pdf"]] = Field(default_factory=list, max_length=2)


class MediaProblem(Problem):
    def __init__(
        self,
        code: str,
        kinds: Sequence[str],
        model: str = "",
        media: str = "",
        *,
        agent_id: str | None = None,
        agent_name: str | None = None,
        handle: str | None = None,
    ) -> None:
        super().__init__(422, code)
        self.details: dict[str, object] = {
            "model": model,
            "media": media,
            "file_indices": [
                i for i, kind in enumerate(kinds) if kind and (not media or media == kind)
            ],
        }
        if agent_id is not None:
            self.details["agent_id"] = agent_id
        if agent_name is not None:
            self.details["agent_name"] = agent_name
        if handle is not None:
            self.details["handle"] = handle


def media_types(mimes: Iterable[str]) -> list[str]:
    """Preserve request order and positions, including unrestricted text files."""
    return [
        "image" if mime.startswith("image/") else "pdf" if mime == "application/pdf" else ""
        for mime in mimes
    ]


def staged_media(db: TxConn, user: Row, ids: Sequence[str]) -> list[str]:
    if not ids:
        return []
    rows = db.execute(
        """SELECT id, mime_type, task, expires_at FROM thread_files
           WHERE id = ANY(%s) AND ws = %s AND creator = %s AND role = 'upload'""",
        (list(ids), user["ws"], user["id"]),
    ).fetchall()
    if len(rows) != len(ids):
        raise Problem(404, "upload_not_found")
    for row in rows:
        if row["task"] is not None:
            raise Problem(409, "upload_already_bound")
        if row["expires_at"] is not None and row["expires_at"] <= time.time():
            raise Problem(422, "upload_expired")
    by_id = {row["id"]: row["mime_type"] for row in rows}
    return media_types(by_id[fid] for fid in ids)


def pending_media(db: TxConn, task: str, *, message_seq: int | None = None) -> list[str]:
    if message_seq is not None:
        rows = db.execute(
            """SELECT DISTINCT mime_type FROM thread_files
               WHERE task = %s AND role = 'upload' AND message_seq = %s""",
            (task, message_seq),
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT DISTINCT mime_type FROM thread_files
               WHERE task = %s AND role = 'upload'""",
            (task,),
        ).fetchall()
    return media_types(row["mime_type"] for row in rows)


def missing(kinds: Sequence[str], flags: object) -> str:
    allowed = normalize_input_media(flags)
    if "image" in kinds and "image" not in allowed:
        return "image"
    if "pdf" in kinds and not {"pdf", "pdf_text"}.intersection(allowed):
        return "pdf"
    return ""


def require_destination(
    db: TxConn,
    kinds: Sequence[str],
    agent: str,
    version: int,
    setting: Row,
    *,
    agent_name: str | None = None,
    handle: str | None = None,
) -> None:
    if not any(kinds):
        return
    grants = one(
        db, "SELECT system_tools FROM versions WHERE agent = %s AND version = %s", (agent, version)
    )["system_tools"]
    if grants is not None and "read_file" not in grants:
        raise MediaProblem(
            "attachment_read_disabled",
            kinds,
            setting["model"],
            agent_id=agent,
            agent_name=agent_name,
            handle=handle,
        )
    revision = setting.get("revision")
    flags = (
        one(
            db,
            "SELECT input_media FROM model_connection_revisions WHERE revision = %s",
            (revision,),
        )["input_media"]
        if revision is not None
        else []
    )
    if kind := missing(kinds, flags):
        raise MediaProblem(
            f"{kind}_upload_disabled",
            kinds,
            setting["model"],
            kind,
            agent_id=agent,
            agent_name=agent_name,
            handle=handle,
        )


def eligible(
    db: TxConn, ws: str, candidates: list[Row], kinds: Sequence[str], *, pending: Sequence[str] = ()
) -> list[Row]:
    required = [*kinds, *pending]
    if not any(required):
        return candidates
    rev_media_cache: dict[int, object] = {}
    allowed: set[str] = set()
    for c in candidates:
        cid = str(c.get("agent_id") or c["id"])
        cver = int(c["version"]) if c.get("version") is not None else None
        setting = resolve(db, ws, "", cid, version=cver)
        rev = setting.get("revision")
        if rev is not None:
            rev_int = int(rev)
            if rev_int not in rev_media_cache:
                rev_row = db.execute(
                    "SELECT input_media FROM model_connection_revisions WHERE revision = %s",
                    (rev_int,),
                ).fetchone()
                rev_media_cache[rev_int] = rev_row["input_media"] if rev_row else []
            flags = rev_media_cache[rev_int]
        else:
            flags = []
        if not missing(required, flags):
            allowed.add(cid)
    result = [
        c
        for c in candidates
        if str(c.get("agent_id") or c["id"]) in allowed
        and (c.get("system_tools") is None or "read_file" in c["system_tools"])
    ]
    if not result:
        raise MediaProblem("no_compatible_agent", kinds)
    return result


def eligible_pending(db: TxConn, run: Row, kinds: Sequence[str]) -> list[Row]:
    candidates = list(run["candidates"])
    route_scope = str(run.get("route_scope") or "task_assign")
    if route_scope == "thread_turn":
        active_ids = {
            str(r["agent_id"])
            for r in db.execute(
                "SELECT agent_id FROM task_agents WHERE task = %s AND active = TRUE",
                (run["task"],),
            ).fetchall()
        }
        candidates = [c for c in candidates if str(c["id"]) in active_ids]
        if not candidates:
            raise MediaProblem("no_compatible_agent", kinds)
        if not any(kinds):
            return candidates
        return eligible(db, run["ws"], candidates, kinds)
    if not any(kinds):
        return candidates
    # A reply can narrow the persisted selection while the Router is running.
    saved_row = db.execute(
        """SELECT candidates FROM pending_routes
           WHERE run = %s OR (task = %s AND route_scope = 'task_assign')
           ORDER BY (run = %s) DESC LIMIT 1""",
        (run["id"], run["task"], run["id"]),
    ).fetchone()
    if saved_row is None:
        raise Problem(404, "not_found")
    saved = saved_row["candidates"]
    remaining = {(c["id"], c["version"]) for c in saved}
    retained = [c for c in candidates if (c["id"], c["version"]) in remaining]
    return eligible(db, run["ws"], retained, kinds)


def check_selection(
    db: TxConn, store: Store, user: Row, selection: UploadCheck, mime: str = ""
) -> None:
    if (selection.agent_id or selection.agent_ids) and selection.thread_id and not selection.agent_ids:
        raise Problem(422, "invalid_input")
    if len(selection.attachment_ids) + len(selection.media) + bool(mime) > 2:
        raise Problem(422, "too_many_attachments")
    kinds = staged_media(db, user, selection.attachment_ids)
    kinds.extend(selection.media)
    if mime:
        kinds.extend(media_types([mime]))
    if not any(kinds):
        return
    ws = user["ws"]
    if selection.thread_id:
        task = one(
            db,
            """SELECT t.id, t.owner, t.agent_id, t.version, p.candidates
               FROM tasks t
               LEFT JOIN pending_routes p ON p.task = t.id AND p.route_scope = 'task_assign'
               WHERE t.ws = %s AND t.thread_id = %s""",
            (ws, selection.thread_id),
        )
        if not store._can_access_task_row(db, user, task["id"], ws, task["owner"]):
            raise Problem(404, "not_found")
        if task["candidates"] is not None:
            eligible(db, ws, task["candidates"], kinds, pending=pending_media(db, task["id"]))
            return
        roster = store._task_roster_rows(db, str(task["id"]), ws, active_only=True)
        if selection.agent_ids:
            by_id = {str(r["agent_id"]): r for r in roster}
            for target_id in selection.agent_ids:
                entry = by_id.get(target_id)
                if entry is None:
                    raise Problem(422, "agent_not_in_thread")
                require_destination(
                    db,
                    kinds,
                    target_id,
                    int(entry["version"]),
                    resolve(db, ws, store.cfg.default_model, target_id, version=int(entry["version"])),
                    agent_name=str(entry["name"]),
                    handle=str(entry["handle"]),
                )
            return
        if len(roster) >= 2:
            eligible(db, ws, roster, kinds)
            return
        agent = str(roster[0]["agent_id"]) if roster else str(task["agent_id"])
        version = int(roster[0]["version"]) if roster else int(task["version"])
    elif selection.agent_ids:
        for target_id in selection.agent_ids:
            ag_row = one(
                db,
                "SELECT id, display_name FROM agents WHERE ws = %s AND id = %s",
                (ws, target_id),
            )
            eff_v = _effective_media_check_version(db, ws, target_id)
            require_destination(
                db,
                kinds,
                target_id,
                eff_v,
                resolve(db, ws, store.cfg.default_model, target_id, version=eff_v),
                agent_name=str(ag_row["display_name"]),
            )
        return
    elif selection.agent_id:
        agent = selection.agent_id
        one(db, "SELECT id FROM agents WHERE ws = %s AND id = %s", (ws, agent))
        version = _effective_media_check_version(db, ws, agent)
    else:
        from .store import AGENT_BY_EXACT_VERSION

        roster_rows: list[Row] = []
        for raw_row in db.execute(CURRENT_AGENTS, (ws,)).fetchall():
            r_dict = dict(raw_row)
            eff_v = _effective_media_check_version(db, ws, str(r_dict["id"]))
            if eff_v != int(r_dict["version"]):
                cand_row = db.execute(
                    AGENT_BY_EXACT_VERSION,
                    (ws, r_dict["id"], eff_v),
                ).fetchone()
                if cand_row is not None:
                    r_dict = dict(cand_row)
            roster_rows.append(r_dict)
        eligible(db, ws, roster_rows, kinds)
        return
    require_destination(
        db,
        kinds,
        agent,
        version,
        resolve(db, ws, store.cfg.default_model, agent, version=version),
    )


def _effective_media_check_version(db: TxConn, ws: str, agent_id: str) -> int:
    from .store import _table_exists_in_current_schema, resolve_rollout_version

    if _table_exists_in_current_schema(db, "agent_rollouts"):
        ro_row = db.execute(
            """SELECT r.stable_version, r.candidate_version, r.canary_bps
               FROM agent_rollouts r
               WHERE r.ws = %s AND r.agent = %s""",
            (ws, agent_id),
        ).fetchone()
        if ro_row is not None:
            cand_v = ro_row["candidate_version"]
            if cand_v is not None and int(ro_row["canary_bps"] or 0) >= 10000:
                exists = db.execute(
                    "SELECT 1 FROM versions WHERE agent = %s AND version = %s",
                    (agent_id, int(cand_v)),
                ).fetchone()
                if exists is not None:
                    return int(cand_v)
            stable_v = int(ro_row["stable_version"])
            exists_st = db.execute(
                "SELECT 1 FROM versions WHERE agent = %s AND version = %s",
                (agent_id, stable_v),
            ).fetchone()
            if exists_st is not None:
                return stable_v
    return resolve_rollout_version(db, ws, agent_id)
