"""Workspace-scoped remote tool discovery and personal execution credentials."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .pr_tracking import _cipher
from .store import Problem, Row, Store, mcp_execution_member, one, uid


def endpoint(value: str) -> str:
    try:
        url = urlsplit(value)
        valid = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost")
        )
        if valid and url.hostname and not url.username and not url.password and not url.fragment:
            return value
    except ValueError:
        pass
    raise Problem(422, "invalid_mcp_url")


@asynccontextmanager
async def session(url: str, token: str | None) -> AsyncIterator[tuple[ClientSession, str | None]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with (
            httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=False) as http,
            streamable_http_client(url, http_client=http) as (read, write, _),
            ClientSession(read, write) as client,
        ):
            initialized = await client.initialize()
            yield client, initialized.instructions
    except Exception as exc:
        pending: list[BaseException] = [exc]
        while pending:
            error = pending.pop()
            if isinstance(error, Problem):
                raise error
            if isinstance(error, BaseExceptionGroup):
                pending.extend(error.exceptions)
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 403:
                raise Problem(403, "mcp_access_denied") from exc
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
                raise Problem(409, "mcp_connection_required") from exc
        raise Problem(502, "mcp_request_failed") from exc


async def discover(url: str, token: str | None) -> tuple[list[Row], str | None]:
    entries: list[Row] = []
    async with session(url, token) as (client, guidance):
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            entries.extend(tool.model_dump() for tool in page.tools)
            cursor = page.nextCursor
            if not cursor:
                return entries, guidance


def server(store: Store, ws: str, server_id: str) -> Row:
    with store.connection() as db:
        return one(
            db,
            """SELECT s.*,o.issuer,o.scope FROM mcp_servers s LEFT JOIN mcp_oauth_settings o
                   ON s.id=o.server WHERE s.ws=? AND s.id=?""",
            (ws, server_id),
        )


def list_servers(store: Store, user: Row) -> list[Row]:
    with store.connection() as db:
        return [
            dict(r)
            for r in db.execute(
                """SELECT s.id,s.name,s.auth,s.github,s.url,
            (SELECT login FROM mcp_accounts a WHERE a.server=s.id AND a.member=?) AS account,
            EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.server=s.id AND c.member=?) AS has_token,
            (SELECT COUNT(*) FROM mcp_tools t WHERE t.server=s.id AND t.active) AS tool_count
            FROM mcp_servers s WHERE ws=? ORDER BY s.name""",
                (user["id"], user["id"], user["ws"]),
            )
        ]


def catalog(store: Store, ws: str, *, include_removed: bool = False) -> list[Row]:
    with store.connection() as db:
        rows = db.execute(
            """SELECT t.*,s.name AS server_name,s.url,s.auth,s.github,g.instructions
            FROM mcp_tools t JOIN mcp_servers s ON s.id=t.server
            LEFT JOIN mcp_server_guidance g ON g.server=s.id
            WHERE s.ws=? AND (t.active OR ?) ORDER BY s.name,t.name""",
            (ws, include_removed),
        )
        definitions = []
        for row in rows:
            label = f"{row['server_name']} · {row['name']}"
            description = row["description"]
            if row["instructions"]:
                description += f"\nUsage for {label}: {row['instructions']}"
            definitions.append(dict(row) | {
                "label": label,
                "description": description,
                "parameters": json.loads(row["schema"]),
            })
        return definitions


def replace_catalog(
    store: Store, server_id: str, tools: list[Row], guidance: str | None = None
) -> None:
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_catalog_revision VALUES(1,1) ON CONFLICT(id) DO UPDATE SET revision=revision+1"""
        )
        db.execute("DELETE FROM mcp_server_guidance WHERE server=?", (server_id,))
        if guidance:
            db.execute("INSERT INTO mcp_server_guidance VALUES (?,?)", (server_id, guidance))
        db.execute("UPDATE mcp_tools SET active=0 WHERE server=?", (server_id,))
        for tool in tools:
            db.execute(
                """INSERT INTO mcp_tools VALUES (?,?,?,?,?,1)
                ON CONFLICT(server,name) DO UPDATE SET description=excluded.description,
                schema=excluded.schema,active=1""",
                (
                    "mcp_" + uid(),
                    server_id,
                    tool["name"],
                    tool.get("description") or tool["name"],
                    json.dumps(tool["inputSchema"]),
                ),
            )


def set_credential(store: Store, server_id: str, member: str, grant: Row) -> None:
    encrypted = _cipher().encrypt(json.dumps(grant).encode())
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_credentials VALUES (?,?,?,?) ON CONFLICT(server,member)
                   DO UPDATE SET secret=excluded.secret,revision=excluded.revision""",
            (server_id, member, encrypted, uid()),
        )


def forget(store: Store, server_id: str, member: str) -> None:
    with store.connection(True) as db:
        db.execute("DELETE FROM mcp_credentials WHERE server=? AND member=?", (server_id, member))
        db.execute("DELETE FROM mcp_consents WHERE server=? AND member=?", (server_id, member))


def stored_grant(store: Store, server_id: str, member: str) -> tuple[Row, str]:
    with store.connection() as db:
        row = db.execute(
            "SELECT secret,revision FROM mcp_credentials WHERE server=? AND member=?",
            (server_id, member),
        ).fetchone()
    if row:
        try:
            return json.loads(_cipher().decrypt(row["secret"])), row["revision"]
        except InvalidToken:
            pass
    raise Problem(409, "mcp_connection_required")


def invalidate(
    store: Store,
    server_id: str,
    member: str,
    *,
    revision: str | None = None,
    token: str | None = None,
) -> None:
    with store.connection(True) as db:
        row = db.execute(
            "SELECT secret,revision FROM mcp_credentials WHERE server=? AND member=?",
            (server_id, member),
        ).fetchone()
        if row and (
            revision == row["revision"]
            or (
                token is not None
                and json.loads(_cipher().decrypt(row["secret"])).get("access_token") == token
            )
        ):
            db.execute(
                "DELETE FROM mcp_credentials WHERE server=? AND member=?", (server_id, member)
            )


async def token_for(store: Store, srv: Row, member: str) -> str | None:
    if srv["auth"] == "anonymous":
        return None
    grant, revision = await asyncio.to_thread(stored_grant, store, srv["id"], member)
    if grant.get("expires_at", float("inf")) <= time.time() + 15:
        from .mcp_oauth import refresh

        try:
            grant = await refresh(store, srv, member, grant, revision)
        except Problem as exc:
            if exc.code == "mcp_connection_required":
                await asyncio.to_thread(invalidate, store, srv["id"], member, revision=revision)
            raise
    return str(grant["access_token"])


async def invoke(store: Store, run: Row, entry: Row, args: Row) -> object:
    if entry["id"] not in run["tools"] or not entry["active"]:
        raise Problem(403, "invalid_tool")
    srv = await asyncio.to_thread(server, store, run["ws"], entry["server"])
    member = mcp_execution_member(run)
    token = await token_for(store, srv, member)
    try:
        async with session(srv["url"], token) as (client, _):
            if run.get("approval_scope") and entry["name"] in {"add_issue_comment", "post_comment"}:

                def reserve() -> None:
                    with store.connection(True) as db:
                        if (
                            not store._holds_lease(db, run)
                            or not db.execute(
                                "INSERT OR IGNORE INTO pr_publications VALUES (?)",
                                (run["approval_scope"]["message"],),
                            ).rowcount
                        ):
                            raise Problem(409, "action_already_handled")

                await asyncio.to_thread(reserve)
            reply = await client.call_tool(entry["name"], args)
    except Problem as exc:
        if exc.code == "mcp_connection_required":
            await asyncio.to_thread(invalidate, store, srv["id"], member, token=token)
        raise
    if reply.isError:
        if any(
            item.type == "text"
            and any(
                term in item.text.lower()
                for term in (
                    "access denied",
                    "forbidden",
                    "permission denied",
                    "resource not accessible",
                )
            )
            for item in reply.content
        ):
            raise Problem(403, "mcp_access_denied")
        raise Problem(422, "mcp_tool_failed")
    return (
        reply.structuredContent
        if reply.structuredContent is not None
        else [item.model_dump(mode="json", exclude_none=True) for item in reply.content]
    )
