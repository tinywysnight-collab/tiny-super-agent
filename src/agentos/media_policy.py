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
    thread_id: str | None = Field(default=None, max_length=180)
    attachment_ids: list[str] = Field(default_factory=list, max_length=2)
    media: list[Literal["image", "pdf"]] = Field(default_factory=list, max_length=2)


class MediaProblem(Problem):
    def __init__(self, code: str, kinds: Sequence[str], model: str = "", media: str = "") -> None:
        super().__init__(422, code)
        self.details = {
            "model": model,
            "media": media,
            "file_indices": [
                i for i, kind in enumerate(kinds) if kind and (not media or media == kind)
            ],
        }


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


def pending_media(db: TxConn, task: str) -> list[str]:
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
    db: TxConn, kinds: Sequence[str], agent: str, version: int, setting: Row
) -> None:
    if not any(kinds):
        return
    grants = one(
        db, "SELECT system_tools FROM versions WHERE agent = %s AND version = %s", (agent, version)
    )["system_tools"]
    if grants is not None and "read_file" not in grants:
        raise MediaProblem("attachment_read_disabled", kinds, setting["model"])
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
        raise MediaProblem(f"{kind}_upload_disabled", kinds, setting["model"], kind)


def eligible(
    db: TxConn, ws: str, candidates: list[Row], kinds: Sequence[str], *, pending: Sequence[str] = ()
) -> list[Row]:
    required = [*kinds, *pending]
    if not any(required):
        return candidates
    # A pending route retains the versions' grants, but a newly assigned turn
    # uses each Agent's current effective connection, including inheritance.
    rows = db.execute(
        """SELECT DISTINCT ON (a.id) a.id, r.input_media
           FROM agents a JOIN versions v ON v.agent = a.id
           LEFT JOIN version_model_connections m ON m.agent = a.id AND m.version = v.version
           LEFT JOIN workspace_model_defaults d ON d.ws = a.ws
           LEFT JOIN model_connections c ON c.ws = a.ws AND c.id =
             COALESCE(m.connection, CASE WHEN COALESCE(v.model, '') = '' THEN d.connection END)
           LEFT JOIN model_connection_revisions r ON r.revision = c.current_revision
           WHERE a.ws = %s ORDER BY a.id, v.version DESC""",
        (ws,),
    ).fetchall()
    allowed = {row["id"] for row in rows if not missing(required, row["input_media"])}
    result = [
        c
        for c in candidates
        if c["id"] in allowed
        and (c.get("system_tools") is None or "read_file" in c["system_tools"])
    ]
    if not result:
        raise MediaProblem("no_compatible_agent", kinds)
    return result


def eligible_pending(db: TxConn, run: Row, kinds: Sequence[str]) -> list[Row]:
    candidates = list(run["candidates"])
    if not any(kinds):
        return candidates
    # A reply can narrow the persisted selection while the Router is running.
    saved = one(db, "SELECT candidates FROM pending_routes WHERE task = %s", (run["task"],))[
        "candidates"
    ]
    remaining = {(c["id"], c["version"]) for c in saved}
    retained = [c for c in candidates if (c["id"], c["version"]) in remaining]
    return eligible(db, run["ws"], retained, kinds)


def check_selection(
    db: TxConn, store: Store, user: Row, selection: UploadCheck, mime: str = ""
) -> None:
    if selection.agent_id and selection.thread_id:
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
                          FROM tasks t LEFT JOIN pending_routes p ON p.task=t.id
                          WHERE t.ws=%s AND t.thread_id=%s""",
            (ws, selection.thread_id),
        )
        if not store._can_access_task_row(db, user, task["id"], ws, task["owner"]):
            raise Problem(404, "not_found")
        if task["candidates"] is not None:
            eligible(db, ws, task["candidates"], kinds, pending=pending_media(db, task["id"]))
            return
        agent, version = task["agent_id"], task["version"]
    elif selection.agent_id:
        agent = selection.agent_id
        version = one(
            db,
            """SELECT v.version FROM versions v JOIN agents a ON v.agent=a.id
                              WHERE a.ws=%s AND a.id=%s ORDER BY v.version DESC LIMIT 1""",
            (ws, agent),
        )["version"]
    else:
        eligible(db, ws, [dict(row) for row in db.execute(CURRENT_AGENTS, (ws,))], kinds)
        return
    require_destination(db, kinds, agent, version, resolve(db, ws, store.cfg.default_model, agent))
