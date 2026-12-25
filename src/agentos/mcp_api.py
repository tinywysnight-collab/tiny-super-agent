"""Authenticated workspace endpoints for MCP connections."""

import asyncio
import json
import time
from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import urlsplit

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints

from . import mcp_connections as mcp
from . import mcp_oauth
from .crypto import encrypt_secret
from .store import Problem, Row, Store, one, uid

ServerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Registration(BaseModel):
    name: ServerName
    url: str
    auth: Literal["anonymous", "workspace_bearer", "bearer", "oauth"]
    github: bool = False
    client_id: str = ""
    client_secret: SecretStr | None = None
    shared_token: SecretStr | None = None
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
    url: str | None = None


def _is_valid_oauth_callback(raw_callback: str, request: Request | None = None) -> bool:
    checked = mcp.callback_endpoint(raw_callback)
    parsed = urlsplit(checked)
    if parsed.path != "/api/mcp/callback" or parsed.query or parsed.fragment:
        return False
    if request is not None:
        ext_origin = request.headers.get("origin", "").strip()
        if not ext_origin and request.base_url.hostname != "testserver":
            ext_origin = str(request.base_url).rstrip("/")
        if ext_origin:
            orig_parsed = urlsplit(ext_origin)
            if (parsed.scheme.lower(), parsed.netloc.lower()) != (
                orig_parsed.scheme.lower(),
                orig_parsed.netloc.lower(),
            ):
                return False
    return True


def mount_mcp_routes(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/mcp/callback", response_class=HTMLResponse)
    def callback_page() -> HTMLResponse:
        # A same-origin POST after this top-level navigation carries the Strict
        # workspace cookie without making the OAuth state a login credential.
        return HTMLResponse(
            """<!doctype html><meta name="referrer" content="no-referrer">
            <title>Super Agent</title><p role="status">Connecting…</p>
            <script type="module" src="/assets/mcp-callback.js?v=819ec4502c95"></script>""",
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
        srv = mcp.server(store, user["ws"], server_id, include_deleted=bool(body.question))
        store.thread(user, body.thread)
        with store.connection(True) as db:
            if not srv["deleted"]:
                db.execute(
                    """INSERT INTO mcp_view_choices (member, thread, server)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (member, thread, server) DO NOTHING""",
                    (user["id"], body.thread, server_id),
                )
            if body.question:
                one(
                    db,
                    """SELECT w.question
                       FROM mcp_waits w
                       JOIN tasks t ON t.id = w.task
                       WHERE w.question = %s AND w.server = %s AND w.member = %s AND t.thread_id = %s""",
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
        snapshot = mcp.server_fingerprint(srv)
        await mcp.token_for(store, srv, user["id"], expected=snapshot)
        question = body.question

        def queue() -> Row:
            with store.connection(True) as db:
                mcp.assert_server_unchanged(db, server_id, snapshot)
                row = one(
                    db,
                    """SELECT w.question, w.invalidated
                       FROM mcp_waits w
                       JOIN tasks t ON t.id = w.task
                       WHERE w.question = %s AND w.member = %s AND w.server = %s AND t.thread_id = %s""",
                    (body.question, user["id"], server_id, body.thread),
                )
                if row["invalidated"]:
                    raise Problem(409, "stale_question")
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
        return mcp.list_servers(store, user)

    @app.post("/api/mcp/servers")
    def register(
        request: Request, body: Registration, user: Annotated[Row, Depends(admin)]
    ) -> Row:
        url = mcp.endpoint(body.url)
        if body.auth == "oauth" and (
            not body.client_id or not _is_valid_oauth_callback(body.callback, request)
        ):
            raise Problem(422, "invalid_oauth_client")
        shared_secret: bytes | None = None
        shared_revision: str | None = None
        if body.auth == "workspace_bearer":
            raw_token = (
                body.shared_token.get_secret_value().strip()
                if body.shared_token is not None
                else ""
            )
            if not raw_token:
                raise Problem(422, "invalid_mcp_secret")
            shared_secret = encrypt_secret(
                json.dumps({"access_token": raw_token}), context="mcp_servers"
            )
            shared_revision = uid()
        secret = (
            encrypt_secret(body.client_secret.get_secret_value(), context="mcp_servers")
            if body.auth == "oauth"
            and body.client_secret
            and body.client_secret.get_secret_value()
            else None
        )
        key = uid()
        try:
            with store.connection(True) as db:
                db.execute(
                    """INSERT INTO mcp_servers (
                        id, ws, name, url, auth, github, client_id, client_secret, callback,
                        shared_secret, shared_revision, deleted
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)""",
                    (
                        key,
                        user["ws"],
                        body.name.strip(),
                        url,
                        body.auth,
                        bool(body.github or url.rstrip("/") == "https://api.githubcopilot.com/mcp"),
                        body.client_id if body.auth == "oauth" else "",
                        secret,
                        body.callback if body.auth == "oauth" else "",
                        shared_secret,
                        shared_revision,
                    ),
                )
                if body.auth == "oauth":
                    db.execute(
                        "INSERT INTO mcp_oauth_settings (server, issuer, scope) VALUES (%s, %s, %s)",
                        (key, mcp.endpoint(body.issuer) if body.issuer else "", body.scope.strip()),
                    )
        except psycopg.IntegrityError as exc:
            raise Problem(409, "mcp_name_in_use") from exc
        return {"id": key}

    @app.put("/api/mcp/servers/{server_id}")
    def update_server(
        request: Request,
        server_id: str,
        body: Registration,
        user: Annotated[Row, Depends(admin)],
    ) -> Row:
        url = mcp.endpoint(body.url)
        if body.auth == "oauth" and (
            not body.client_id or not _is_valid_oauth_callback(body.callback, request)
        ):
            raise Problem(422, "invalid_oauth_client")
        new_client_id = body.client_id if body.auth == "oauth" else ""
        new_callback = body.callback if body.auth == "oauth" else ""
        new_issuer = mcp.endpoint(body.issuer) if (body.auth == "oauth" and body.issuer) else ""
        new_scope = body.scope.strip() if body.auth == "oauth" else ""

        supplied_shared = (
            body.shared_token.get_secret_value().strip()
            if body.auth == "workspace_bearer" and body.shared_token is not None
            else ""
        )
        new_shared_secret = (
            encrypt_secret(json.dumps({"access_token": supplied_shared}), context="mcp_servers")
            if supplied_shared
            else None
        )
        new_shared_revision = uid() if supplied_shared else None

        supplied_client_secret = (
            body.client_secret.get_secret_value()
            if body.auth == "oauth" and body.client_secret is not None
            else ""
        )
        client_secret_changed = bool(supplied_client_secret)
        new_client_secret = (
            encrypt_secret(supplied_client_secret, context="mcp_servers")
            if supplied_client_secret
            else None
        )

        try:
            with store.connection(True) as db:
                row = db.execute(
                    """SELECT s.*, o.issuer, o.scope
                       FROM mcp_servers s
                       LEFT JOIN mcp_oauth_settings o ON s.id = o.server
                       WHERE s.ws = %s AND s.id = %s AND NOT s.deleted
                       FOR UPDATE OF s""",
                    (user["ws"], server_id),
                ).fetchone()
                if row is None:
                    raise Problem(404, "not_found")
                current = dict(row)

                url_changed = url != current["url"]
                auth_changed = body.auth != current["auth"]
                oauth_trust_changed = body.auth == "oauth" and (
                    (new_client_id, new_callback, new_issuer, new_scope)
                    != (
                        current["client_id"] or "",
                        current["callback"] or "",
                        current["issuer"] or "",
                        current["scope"] or "",
                    )
                )

                shared_secret: bytes | None = None
                shared_revision: str | None = None
                if body.auth == "workspace_bearer":
                    if new_shared_secret is not None and new_shared_revision is not None:
                        shared_secret = new_shared_secret
                        shared_revision = new_shared_revision
                    elif not url_changed and not auth_changed and current["shared_secret"]:
                        shared_secret = bytes(current["shared_secret"])
                        shared_revision = current["shared_revision"]
                    else:
                        raise Problem(422, "invalid_mcp_secret")

                if body.auth == "oauth":
                    if new_client_secret is not None:
                        client_secret: bytes | None = new_client_secret
                    elif (
                        not url_changed
                        and not auth_changed
                        and new_client_id == (current["client_id"] or "")
                        and new_issuer == (current["issuer"] or "")
                    ):
                        client_secret = (
                            bytes(current["client_secret"])
                            if current["client_secret"] is not None
                            else None
                        )
                    else:
                        client_secret = None
                else:
                    client_secret = None

                db.execute(
                    """UPDATE mcp_servers
                       SET name = %s, url = %s, auth = %s, github = %s,
                           client_id = %s, client_secret = %s, callback = %s,
                           shared_secret = %s, shared_revision = %s
                       WHERE ws = %s AND id = %s AND NOT deleted""",
                    (
                        body.name.strip(),
                        url,
                        body.auth,
                        bool(body.github or url.rstrip("/") == "https://api.githubcopilot.com/mcp"),
                        new_client_id,
                        client_secret,
                        new_callback,
                        shared_secret,
                        shared_revision,
                        user["ws"],
                        server_id,
                    ),
                )
                if body.auth == "oauth":
                    db.execute(
                        """INSERT INTO mcp_oauth_settings (server, issuer, scope)
                           VALUES (%s, %s, %s)
                           ON CONFLICT (server) DO UPDATE
                           SET issuer = EXCLUDED.issuer, scope = EXCLUDED.scope""",
                        (server_id, new_issuer, new_scope),
                    )
                else:
                    db.execute("DELETE FROM mcp_oauth_settings WHERE server = %s", (server_id,))
                identity_changed = bool(
                    url_changed or auth_changed or oauth_trust_changed or client_secret_changed
                )
                if identity_changed:
                    now = time.time()
                    db.execute("DELETE FROM mcp_credentials WHERE server = %s", (server_id,))
                    db.execute(
                        "DELETE FROM mcp_consents WHERE server = %s AND expires <= %s",
                        (server_id, now),
                    )
                    db.execute(
                        "UPDATE mcp_consents SET verifier = %s, token_url = '', resource = '' WHERE server = %s",
                        (b"", server_id),
                    )
                    db.execute("DELETE FROM mcp_view_choices WHERE server = %s", (server_id,))
                    db.execute(
                        "UPDATE mcp_waits SET invalidated = TRUE WHERE server = %s",
                        (server_id,),
                    )
                    db.execute(
                        """UPDATE mcp_servers
                           SET supports_resources = FALSE,
                               resource_identity_gen = COALESCE(resource_identity_gen, 1) + 1
                           WHERE ws = %s AND id = %s AND NOT deleted""",
                        (user["ws"], server_id),
                    )
                    db.execute(
                        "UPDATE mcp_server_resources SET active = FALSE WHERE server = %s",
                        (server_id,),
                    )
                if url_changed or auth_changed:
                    db.execute(
                        "UPDATE mcp_tools SET active = FALSE WHERE server = %s",
                        (server_id,),
                    )
                    db.execute("DELETE FROM mcp_server_guidance WHERE server = %s", (server_id,))
                if identity_changed:
                    db.execute(
                        """INSERT INTO mcp_catalog_revision (id, revision) VALUES (1, 1)
                           ON CONFLICT (id) DO UPDATE
                           SET revision = mcp_catalog_revision.revision + 1"""
                    )
        except psycopg.IntegrityError as exc:
            raise Problem(409, "mcp_name_in_use") from exc
        return {"id": server_id}

    @app.delete("/api/mcp/servers/{server_id}")
    def delete_server(server_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        with store.connection(True) as db:
            updated = db.execute(
                """UPDATE mcp_servers
                   SET deleted = TRUE, supports_resources = FALSE,
                       shared_secret = NULL, shared_revision = NULL, client_secret = NULL
                   WHERE ws = %s AND id = %s AND NOT deleted""",
                (user["ws"], server_id),
            )
            if not updated.rowcount:
                raise Problem(404, "not_found")
            now = time.time()
            db.execute("UPDATE mcp_tools SET active = FALSE WHERE server = %s", (server_id,))
            db.execute(
                "UPDATE mcp_server_resources SET active = FALSE WHERE server = %s",
                (server_id,),
            )
            db.execute("UPDATE mcp_waits SET invalidated = TRUE WHERE server = %s", (server_id,))
            db.execute("DELETE FROM mcp_server_guidance WHERE server = %s", (server_id,))
            db.execute("DELETE FROM mcp_credentials WHERE server = %s", (server_id,))
            db.execute(
                "DELETE FROM mcp_consents WHERE server = %s AND expires <= %s",
                (server_id, now),
            )
            db.execute(
                "UPDATE mcp_consents SET verifier = %s, token_url = '', resource = '' WHERE server = %s",
                (b"", server_id),
            )
            db.execute("DELETE FROM mcp_view_choices WHERE server = %s", (server_id,))
            db.execute(
                """INSERT INTO mcp_catalog_revision (id, revision) VALUES (1, 1)
                   ON CONFLICT (id) DO UPDATE
                   SET revision = mcp_catalog_revision.revision + 1"""
            )
        return {"ok": True}

    @app.put("/api/mcp/servers/{server_id}/credential")
    def credential(server_id: str, body: PersonalToken, user: Annotated[Row, Depends(auth)]) -> Row:
        mcp.set_credential(
            store,
            server_id,
            user["id"],
            {"access_token": body.token.get_secret_value()},
            ws=user["ws"],
            expected_url=body.url,
            require_url=True,
        )
        return {"connected": True}

    @app.delete("/api/mcp/servers/{server_id}/credential")
    def disconnect(server_id: str, user: Annotated[Row, Depends(auth)]) -> Row:
        srv = mcp.server(store, user["ws"], server_id)
        if mcp.credential_scope(srv["auth"]) != "personal":
            raise Problem(422, "invalid_auth_mode")
        mcp.forget(store, server_id, user["id"])
        return {"connected": False}

    @app.post("/api/mcp/servers/{server_id}/refresh")
    async def refresh_tools(server_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        srv = await asyncio.to_thread(mcp.server, store, user["ws"], server_id)
        snapshot = mcp.server_fingerprint(srv)
        entries, guidance, supports_resources = await mcp.discover_server_capabilities(
            store, srv, user["id"], expected=snapshot
        )
        await asyncio.to_thread(
            mcp.replace_catalog,
            store,
            server_id,
            entries,
            guidance,
            expected=snapshot,
            supports_resources=supports_resources,
        )
        return {"tools": len(entries)}
