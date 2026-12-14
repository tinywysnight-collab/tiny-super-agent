"""Workspace model connections and immutable provider bindings for execution."""

import sqlite3
from collections.abc import Callable
from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field, SecretStr

from .store import Problem, Row, Store, one

DEFAULT_CONTEXT_WINDOW = 128000


class ConnectionInput(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    base_url: str
    model: str = Field(min_length=1, max_length=180)
    api_key: SecretStr | None = None
    context_window: int | None = Field(default=None, ge=128, le=10_000_000)
    default: bool = False
    input_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    cached_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)


def catalog(db: sqlite3.Connection, ws: str) -> list[Row]:
    return [
        dict(row)
        for row in db.execute(
            """
        SELECT c.id,v.name,v.base_url,v.model,COALESCE(v.context_window,128000) AS context_window,
               p.input_rate,p.cached_rate,p.output_rate,v.secret IS NOT NULL AS configured,
               EXISTS(SELECT 1 FROM workspace_model_defaults d WHERE d.ws=c.ws
                      AND d.connection=c.id) AS is_default
        FROM model_connections c JOIN model_connection_revisions v ON v.revision=c.current_revision
        LEFT JOIN model_revision_prices p ON p.revision=v.revision
        WHERE c.ws=? ORDER BY v.name,c.id""",
            (ws,),
        )
    ]


def resolve(
    db: sqlite3.Connection,
    ws: str,
    default: str,
    agent: str | None = None,
    version: int | None = None,
) -> Row:
    choice = (
        db.execute(
            """
        SELECT v.model,m.connection FROM versions v JOIN agents a ON a.id=v.agent
        LEFT JOIN version_model_connections m USING(agent,version)
        WHERE v.agent=? AND a.ws=? AND (? IS NULL OR v.version=?)
        ORDER BY v.version DESC LIMIT 1""",
            (agent, ws, version, version),
        ).fetchone()
        if agent is not None
        else None
    )
    conn = choice["connection"] if choice else None
    if choice and choice["model"] and not conn:
        return {"model": choice["model"], "revision": None, "context_window": DEFAULT_CONTEXT_WINDOW}
    row = db.execute(
        """SELECT v.model,v.revision,COALESCE(v.context_window,128000) AS context_window
        FROM model_connections c
        JOIN model_connection_revisions v ON v.revision=c.current_revision
        WHERE c.ws=? AND c.id=COALESCE(?,(SELECT connection FROM workspace_model_defaults WHERE ws=?))""",
        (ws, conn, ws),
    ).fetchone()
    return (
        dict(row)
        if row
        else {"model": default, "revision": None, "context_window": DEFAULT_CONTEXT_WINDOW}
    )


def bind(
    db: sqlite3.Connection,
    run: str,
    stage: str,
    setting: Row,
    agent: str | None = None,
    version: int | None = None,
) -> None:
    db.execute(
        "INSERT OR REPLACE INTO run_model_bindings VALUES (?,?,?,?)",
        (run, stage, setting["revision"], setting["model"]),
    )
    fallback_stage = (
        "fallback"
        if stage == "agent"
        else f"sub_fallback:{stage.removeprefix('sub:')}"
        if stage.startswith("sub:")
        else None
    )
    if fallback_stage is not None:
        db.execute(
            """INSERT OR REPLACE INTO run_model_bindings(run,stage,revision,model)
               SELECT ?,?,v.revision,v.model
               FROM runs r JOIN tasks t ON t.id=r.task
               JOIN version_reasoning_policy p
                 ON p.agent=COALESCE(?,t.agent_id)
                AND p.version=COALESCE(
                    ?,
                    (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent=COALESCE(?,t.agent_id))
                )
               JOIN model_connections c ON c.id=p.fallback_connection AND c.ws=t.ws
               JOIN model_connection_revisions v ON v.revision=c.current_revision
               WHERE r.id=? AND v.revision IS NOT ?""",
            (run, fallback_stage, agent, version, agent, run, setting["revision"]),
        )


def binding(db: sqlite3.Connection, run: str, stage: str) -> Row:
    row = db.execute(
        """SELECT b.model,b.revision,COALESCE(v.context_window,128000) AS context_window,
                  v.name AS connection_name,v.connection AS connection_id
        FROM run_model_bindings b LEFT JOIN model_connection_revisions v USING(revision)
        WHERE b.run=? AND b.stage=?""",
        (run, stage),
    ).fetchone()
    return dict(row) if row else {}


def provider(store: Store, revision: int) -> tuple[str, str | None]:
    from .crypto import cipher as _cipher

    with store.connection() as db:
        row = one(
            db,
            "SELECT base_url,secret FROM model_connection_revisions WHERE revision=?",
            (revision,),
        )
    try:
        key = _cipher().decrypt(row["secret"]).decode() if row["secret"] else None
    except InvalidToken:
        raise Problem(503, "credential_key_invalid") from None
    return row["base_url"], key


def mount(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/model-connections")
    @app.get("/api/models")
    def choices(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        with store.connection() as db:
            return catalog(db, user["ws"])

    def save(user: Row, body: ConnectionInput, cid: str | None) -> Row:
        from .crypto import cipher as _cipher

        window = body.context_window if body.context_window is not None else DEFAULT_CONTEXT_WINDOW
        base = body.base_url.rstrip("/")
        try:
            parsed = urlsplit(base)
        except ValueError:
            raise Problem(422, "invalid_model_url") from None
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not (
                parsed.scheme == "https"
                or parsed.scheme == "http"
                and parsed.hostname in ("127.0.0.1", "localhost", "::1")
            )
        ):
            raise Problem(422, "invalid_model_url")
        secret = None
        if body.api_key and body.api_key.get_secret_value():
            secret = _cipher().encrypt(body.api_key.get_secret_value().encode())
        ws = user["ws"]
        with store.connection(True) as db:
            rates = {name: getattr(body, name) for name in ("input_rate", "cached_rate", "output_rate")}
            if cid is None:
                cid = uuid4().hex
                db.execute("INSERT INTO model_connections VALUES (?,?,0)", (cid, ws))
            else:
                old = one(
                    db,
                    """SELECT v.secret,v.base_url,COALESCE(v.context_window,128000) AS context_window,
                              p.input_rate,p.cached_rate,p.output_rate
                    FROM model_connections c
                    JOIN model_connection_revisions v ON v.revision=c.current_revision
                    LEFT JOIN model_revision_prices p ON p.revision=v.revision
                    WHERE c.id=? AND c.ws=?""",
                    (cid, ws),
                )
                if "context_window" not in body.model_fields_set:
                    window = old["context_window"]
                for name in rates.keys() - body.model_fields_set:
                    rates[name] = old[name]
                if body.api_key is None and old["base_url"] == base:
                    secret = old["secret"]
            rev = db.execute(
                """INSERT INTO model_connection_revisions(connection,name,base_url,model,secret,context_window)
                VALUES (?,?,?,?,?,?) RETURNING revision""",
                (cid, body.name, base, body.model, secret, window),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO model_revision_prices VALUES (:revision,:input_rate,:cached_rate,:output_rate)",
                {"revision": rev, **rates},
            )
            db.execute("UPDATE model_connections SET current_revision=? WHERE id=?", (rev, cid))
            if body.default:
                db.execute(
                    "INSERT INTO workspace_model_defaults VALUES (?,?) ON CONFLICT(ws) DO UPDATE SET connection=excluded.connection",
                    (ws, cid),
                )
            else:
                db.execute(
                    "DELETE FROM workspace_model_defaults WHERE ws=? AND connection=?", (ws, cid)
                )
            return next(r for r in catalog(db, ws) if r["id"] == cid)

    @app.post("/api/model-connections")
    def create(body: ConnectionInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(user, body, None)

    @app.put("/api/model-connections/{cid}")
    def edit(cid: str, body: ConnectionInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(user, body, cid)
