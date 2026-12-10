"""Authenticated workspace endpoints for MCP connections."""

import asyncio
import sqlite3
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, SecretStr

from . import mcp_connections as mcp
from . import mcp_oauth
from .pr_tracking import _cipher
from .store import Problem, Row, Store, one, uid


class Registration(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str
    auth: Literal["anonymous", "bearer", "oauth"]
    github: bool = False
    client_id: str = ""
    client_secret: SecretStr | None = None
    callback: str = ""
    issuer: str = ""
    scope: str = Field(default="", max_length=1000)


class Consent(BaseModel):
    thread: str = ""
    question: str | None = None


class Callback(BaseModel):
    state: str
    code: str


class PersonalToken(BaseModel):
    token: SecretStr = Field(min_length=1)


def mount_mcp_routes(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["plugin_admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/mcp/callback", response_class=HTMLResponse)
    def callback_page() -> HTMLResponse:
        # A same-origin POST after this top-level navigation carries the Strict
        # workspace cookie without making the OAuth state a login credential.
        return HTMLResponse(
            """<!doctype html><meta name="referrer" content="no-referrer">
            <title>Super Agent</title><p role="status">Connecting…</p>
            <script type="module" src="/assets/mcp-callback.js"></script>""",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/mcp/callback")
    async def callback(body: Callback, user: Annotated[Row, Depends(auth)]) -> Row:
        thread = await mcp_oauth.complete(store, user, body.state, body.code)
        return {"thread": thread}

    @app.post("/api/mcp/servers/{server_id}/authorize")
    async def start_consent(
        server_id: str, body: Consent, user: Annotated[Row, Depends(auth)]
    ) -> Row:
        srv = await asyncio.to_thread(mcp.server, store, user["ws"], server_id)
        return {"url": await mcp_oauth.start(store, srv, user, body.thread, body.question)}

    @app.post("/api/mcp/servers/{server_id}/view")
    def view_only(server_id: str, body: Consent, user: Annotated[Row, Depends(auth)]) -> Row:
        mcp.server(store, user["ws"], server_id)
        store.thread(user, body.thread)
        with store.connection(True) as db:
            db.execute(
                "INSERT OR IGNORE INTO mcp_view_choices VALUES (?,?,?)",
                (user["id"], body.thread, server_id),
            )
            if body.question:
                one(
                    db,
                    """SELECT w.question FROM mcp_waits w JOIN tasks t ON t.id=w.task WHERE
                    w.question=? AND w.server=? AND w.member=? AND t.thread_id=?""",
                    (body.question, server_id, user["id"], body.thread),
                )
                store.enqueue(
                    user,
                    "Connection declined",
                    "decline-" + body.question,
                    thread=body.thread,
                    question=body.question,
                    transaction=db,
                    consent=True,
                )
        return {"ok": True}

    @app.post("/api/mcp/servers/{server_id}/resume")
    async def resume(server_id: str, body: Consent, user: Annotated[Row, Depends(auth)]) -> Row:
        if not body.question:
            raise Problem(409, "stale_question")
        srv = await asyncio.to_thread(mcp.server, store, user["ws"], server_id)
        await mcp.token_for(store, srv, user["id"])
        question = body.question

        def queue() -> Row:
            with store.connection(True) as db:
                one(
                    db,
                    """SELECT w.question FROM mcp_waits w JOIN tasks t ON t.id=w.task
                       WHERE w.question=? AND w.member=? AND w.server=? AND t.thread_id=?""",
                    (body.question, user["id"], server_id, body.thread),
                )
                return store.enqueue(
                    user,
                    "Connection authorized",
                    "resume-" + question,
                    thread=body.thread,
                    question=body.question,
                    transaction=db,
                    consent=True,
                )

        return await asyncio.to_thread(queue)

    @app.get("/api/mcp/servers")
    def listing(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return [
            r | {"connected": bool(r["has_token"] or r["auth"] == "anonymous")}
            for r in mcp.list_servers(store, user)
        ]

    @app.post("/api/mcp/servers")
    def register(body: Registration, user: Annotated[Row, Depends(admin)]) -> Row:
        url = mcp.endpoint(body.url)
        if body.auth == "oauth" and (
            not body.client_id or not mcp.endpoint(body.callback).endswith("/api/mcp/callback")
        ):
            raise Problem(422, "invalid_oauth_client")
        secret = (
            _cipher().encrypt(body.client_secret.get_secret_value().encode())
            if body.client_secret and body.client_secret.get_secret_value()
            else None
        )
        key = uid()
        try:
            with store.connection(True) as db:
                db.execute(
                    "INSERT INTO mcp_servers VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        user["ws"],
                        body.name,
                        url,
                        body.auth,
                        body.github or url.rstrip("/") == "https://api.githubcopilot.com/mcp",
                        body.client_id,
                        secret,
                        body.callback,
                    ),
                )
                if body.auth == "oauth":
                    db.execute(
                        "INSERT INTO mcp_oauth_settings VALUES (?,?,?)",
                        (key, mcp.endpoint(body.issuer) if body.issuer else "", body.scope.strip()),
                    )
        except sqlite3.IntegrityError as exc:
            raise Problem(409, "mcp_name_in_use") from exc
        return {"id": key}

    @app.put("/api/mcp/servers/{server_id}/credential")
    def credential(server_id: str, body: PersonalToken, user: Annotated[Row, Depends(auth)]) -> Row:
        srv = mcp.server(store, user["ws"], server_id)
        if srv["auth"] != "bearer":
            raise Problem(422, "invalid_auth_mode")
        mcp.set_credential(
            store, server_id, user["id"], {"access_token": body.token.get_secret_value()}
        )
        return {"connected": True}

    @app.delete("/api/mcp/servers/{server_id}/credential")
    def disconnect(server_id: str, user: Annotated[Row, Depends(auth)]) -> Row:
        mcp.server(store, user["ws"], server_id)
        mcp.forget(store, server_id, user["id"])
        return {"connected": False}

    @app.post("/api/mcp/servers/{server_id}/refresh")
    async def refresh_tools(server_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        srv = await asyncio.to_thread(mcp.server, store, user["ws"], server_id)
        token = await mcp.token_for(store, srv, user["id"])
        entries, guidance = await mcp.discover(srv["url"], token)
        await asyncio.to_thread(mcp.replace_catalog, store, server_id, entries, guidance)
        return {"tools": len(entries)}
