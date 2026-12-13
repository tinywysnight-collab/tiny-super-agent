"""Workspace-scoped saved configurations. Catalog operations never enqueue work."""

import json
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .store import Problem, Row, Store, one, uid

if TYPE_CHECKING:
    from .workflow_routing import Handler

Validator = Callable[[Row], tuple[Row, set[str]]]
CURRENT = """
    SELECT d.id, d.active, r.revision, r.name, r.description, r.type, r.configuration
    FROM workflow_definitions d JOIN workflow_definition_revisions r
      ON r.definition=d.id AND r.revision=d.current_revision
    WHERE d.ws=?
"""


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(max_length=180)
    description: str = Field(min_length=1, max_length=1000)
    type: str = Field(min_length=1, max_length=180)
    configuration: Row


class ExpectedRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(strict=True, gt=0)


class WorkflowEdit(WorkflowDefinition, ExpectedRevision):
    """Replace one current revision without changing the definition's identity."""


def name_key(name: str) -> str:
    value = unicodedata.normalize("NFKC", name).casefold()
    if not value.strip() or any(c in '/@"' or unicodedata.category(c).startswith("C") for c in value):
        raise Problem(422, "invalid_workflow_name")
    return " ".join(value.split())


def current_revision(db: sqlite3.Connection, ws: str, identity: str, revision: int) -> Row:
    # A BEGIN IMMEDIATE transaction serializes this check with the revision append.
    row = one(db, CURRENT + " AND d.id=?", (ws, identity))
    if not row["active"] or row["revision"] != revision:
        raise Problem(409, "workflow_unavailable")
    return row


def append_revision(db: sqlite3.Connection, identity: str, revision: int, author: str,
                    name: str, description: str, kind: str, configuration: str) -> None:
    db.execute(
        """INSERT INTO workflow_definition_revisions
           (definition,revision,name,description,type,configuration,author,created)
           VALUES (?,?,?,?,?,?,?,?)""",
        (identity, revision, name, description, kind, configuration, author, time.time()),
    )


def workspace_agents(db: sqlite3.Connection, ws: str) -> set[str]:
    return {
        row[0] for row in db.execute(
            """SELECT a.id FROM agents a WHERE a.ws=?
               AND EXISTS (SELECT 1 FROM versions v WHERE v.agent=a.id)""",
            (ws,),
        )
    }


def describe(row: sqlite3.Row, handlers: dict[str, "Handler"], agents: set[str],
             db: sqlite3.Connection, user: Row, *, details: bool = False) -> Row | None:
    handler = handlers.get(row["type"])
    if not handler or not row["active"]:
        return None
    try:
        config, referenced = handler.validate(json.loads(row["configuration"]))
    except (ValidationError, json.JSONDecodeError):
        return None
    if not referenced <= agents or (handler.eligible and not handler.eligible(db, user, config)):
        return None
    result = {k: row[k] for k in ("id", "revision", "name", "description", "type")}
    result.update(active=True, required_inputs=["text"])
    if details:
        result["configuration"] = config
    return result


def mount(app: FastAPI, store: Store, auth: Callable[..., Row],
          handlers: dict[str, "Handler"]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["plugin_admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/workflows/definitions")
    def catalog(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        with store.connection() as db:
            agents = workspace_agents(db, user["ws"])
            rows = db.execute(CURRENT + " AND d.active=1 ORDER BY d.name_key", (user["ws"],))
            return [summary for row in rows if (summary := describe(row, handlers, agents, db, user))]

    @app.get("/api/workflows/definitions/{definition}")
    def detail(definition: str, user: Annotated[Row, Depends(admin)]) -> Row:
        with store.connection() as db:
            row = db.execute(CURRENT + " AND d.id=?", (user["ws"], definition)).fetchone()
            if row:
                result = describe(row, handlers, workspace_agents(db, user["ws"]), db, user, details=True)
                if result:
                    return result
            raise Problem(404, "not_found")

    def save(body: WorkflowDefinition, user: Row, definition: str | None = None) -> Row:
        key = name_key(body.name)
        handler = handlers.get(body.type)
        if not handler:
            raise Problem(422, "invalid_workflow_type")
        try:
            config, referenced = handler.validate(body.configuration)
        except ValidationError:
            raise Problem(422, "invalid_workflow_configuration") from None
        ws = user["ws"]
        with store.connection(True) as db:
            revision = 1
            if definition is not None:
                assert isinstance(body, WorkflowEdit)
                current = current_revision(db, ws, definition, body.revision)
                if current["type"] != body.type:
                    raise Problem(422, "invalid_workflow_type")
                revision = body.revision + 1
            agents = workspace_agents(db, ws)
            if not referenced <= agents:
                raise Problem(422, "invalid_workflow_configuration")
            old = db.execute(CURRENT + " AND d.name_key=?", (ws, key)).fetchone()
            if old and old["id"] != definition:
                # An exact retry is safe. Never replace or reactivate a saved definition.
                prior = describe(old, handlers, agents, db, user, details=True)
                requested = body.model_dump() | {"configuration": config}
                if definition is None and prior and all(prior[k] == v for k, v in requested.items()):
                    return prior
                raise Problem(409, "workflow_name_taken")
            identity = definition or uid()
            if definition is None:
                db.execute(
                    "INSERT INTO workflow_definitions(id,ws,name_key,current_revision) VALUES (?,?,?,1)",
                    (identity, ws, key),
                )
            else:
                db.execute(
                    "UPDATE workflow_definitions SET name_key=?,current_revision=? WHERE ws=? AND id=?",
                    (key, revision, ws, identity),
                )
            append_revision(db, identity, revision, user["id"], body.name, body.description,
                            body.type, json.dumps(config))
            return body.model_dump() | {
                "id": identity, "revision": revision, "active": True,
                "required_inputs": ["text"], "configuration": config,
            }

    @app.post("/api/workflows/definitions")
    def create(body: WorkflowDefinition, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(body, user)

    @app.put("/api/workflows/definitions/{definition}")
    def edit(definition: str, body: WorkflowEdit, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(body, user, definition)

    @app.post("/api/workflows/definitions/{definition}/disable")
    def disable(definition: str, body: ExpectedRevision, user: Annotated[Row, Depends(admin)]) -> Row:
        with store.connection(True) as db:
            current = current_revision(db, user["ws"], definition, body.revision)
            revision = body.revision + 1
            append_revision(db, definition, revision, user["id"], current["name"],
                            current["description"], current["type"], current["configuration"])
            db.execute(
                "UPDATE workflow_definitions SET active=0,current_revision=? WHERE ws=? AND id=?",
                (revision, user["ws"], definition),
            )
            return {"id": definition, "active": False, "revision": revision}
