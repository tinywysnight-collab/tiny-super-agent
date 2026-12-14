"""Workspace-scoped remote tool discovery, run-scoped session pooling, and personal credentials."""

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from langgraph.errors import GraphBubbleUp
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

from .pr_tracking import _cipher
from .store import Problem, Row, Store, mcp_execution_member, one, uid

RPC_TIMEOUT = timedelta(seconds=30)


def _timed_out(error: BaseException) -> bool:
    return isinstance(error, (httpx.TimeoutException, TimeoutError)) or (
        isinstance(error, McpError) and getattr(error.error, "code", None) in (408, -32001)
    )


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


def _translate_mcp_error(exc: Exception) -> Problem:
    pending: list[BaseException] = [exc]
    while pending:
        error = pending.pop()
        if isinstance(error, Problem):
            return error
        if _timed_out(error):
            return Problem(504, "mcp_request_timeout")
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
        if isinstance(error, httpx.HTTPStatusError):
            status = error.response.status_code
            if status == 401:
                return Problem(409, "mcp_connection_required")
            if status == 403:
                return Problem(403, "mcp_access_denied")
            if status in (400, 422):
                return Problem(status, f"mcp_http_{status}")
    return Problem(502, "mcp_request_failed")


@asynccontextmanager
async def session(url: str, token: str | None) -> AsyncIterator[tuple[ClientSession, str | None]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with (
            httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=False) as http,
            streamable_http_client(url, http_client=http) as (read, write, _),
            ClientSession(read, write, read_timeout_seconds=RPC_TIMEOUT) as client,
        ):
            initialized = await client.initialize()
            yield client, initialized.instructions
    except Exception as exc:
        raise _translate_mcp_error(exc) from exc


@dataclass
class OpenSession:
    identity: tuple[str, str, str, bytes]
    ready: asyncio.Future[ClientSession]
    stop: asyncio.Event
    owner: asyncio.Task[None]
    in_flight: int = 0
    retired: bool = False


class RunSessions:
    def __init__(self) -> None:
        self.opened: dict[str, OpenSession] = {}
        self.lock = asyncio.Lock()

    async def _close(self, item: OpenSession) -> None:
        item.stop.set()
        try:
            await item.owner
        except Exception:
            logging.getLogger(__name__).debug("MCP session teardown failed", exc_info=True)

    async def acquire(
        self, server_id: str, url: str, member: str, revision: str, token: str | None
    ) -> tuple[OpenSession, ClientSession, int | None]:
        identity = (url, member, revision, hashlib.sha256((token or "").encode()).digest())
        to_close: OpenSession | None = None
        started = time.monotonic()
        async with self.lock:
            previous = self.opened.get(server_id)
            if previous and previous.identity == identity and not previous.owner.done():
                previous.in_flight += 1
                item = previous
                init_ms: int | None = None
            else:
                if previous:
                    self.opened.pop(server_id, None)
                    previous.retired = True
                    if previous.in_flight == 0:
                        to_close = previous
                ready: asyncio.Future[ClientSession] = asyncio.get_running_loop().create_future()
                stop = asyncio.Event()

                async def own() -> None:
                    try:
                        async with session(url, token) as (client, _):
                            ready.set_result(client)
                            await stop.wait()
                    except Exception as exc:
                        if not ready.done():
                            ready.set_exception(exc)
                        else:
                            raise

                item = OpenSession(identity, ready, stop, asyncio.create_task(own()), in_flight=1)
                self.opened[server_id] = item
                init_ms = 0
        if to_close is not None:
            await self._close(to_close)
        try:
            client = await asyncio.shield(item.ready)
        except (Exception, asyncio.CancelledError):
            await self.release(server_id, item, failed=True)
            raise
        if init_ms is not None:
            init_ms = round((time.monotonic() - started) * 1000)
        return item, client, init_ms

    async def release(self, server_id: str, item: OpenSession, *, failed: bool = False) -> None:
        should_close = False
        async with self.lock:
            item.in_flight = max(0, item.in_flight - 1)
            if failed:
                item.retired = True
                if self.opened.get(server_id) is item:
                    self.opened.pop(server_id, None)
            if item.retired and item.in_flight == 0:
                should_close = True
        if should_close:
            await self._close(item)

    async def close_server(self, server_id: str) -> None:
        to_close: OpenSession | None = None
        async with self.lock:
            item = self.opened.pop(server_id, None)
            if item:
                item.retired = True
                if item.in_flight == 0:
                    to_close = item
        if to_close is not None:
            await self._close(to_close)


_active_sessions: ContextVar[RunSessions | None] = ContextVar("run_mcp_sessions", default=None)


@asynccontextmanager
async def run_sessions() -> AsyncIterator[RunSessions]:
    pool = RunSessions()
    reset = _active_sessions.set(pool)
    try:
        yield pool
    finally:
        _active_sessions.reset(reset)
        for server_id in list(pool.opened):
            await pool.close_server(server_id)


@asynccontextmanager
async def execution_client(
    store: Store, run: Row, srv: Row, member: str, revision: str, token: str | None
) -> AsyncIterator[ClientSession]:
    pool = _active_sessions.get()
    if pool is None:
        async with session(srv["url"], token) as (client, _):
            yield client
        return
    handle, client, init_ms = await pool.acquire(srv["id"], srv["url"], member, revision, token)
    if init_ms is not None:
        await asyncio.to_thread(
            store.trace, run, "mcp_initialize", {"server": srv["id"], "duration_ms": init_ms}
        )
    started = time.monotonic()
    failed = False
    try:
        yield client
    except (Problem, GraphBubbleUp):
        raise
    except Exception as exc:
        failed = True
        raise _translate_mcp_error(exc) from exc
    finally:
        await pool.release(srv["id"], handle, failed=failed)
        await asyncio.to_thread(
            store.trace,
            run,
            "mcp_operation",
            {"server": srv["id"], "duration_ms": round((time.monotonic() - started) * 1000)},
        )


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


def credential_scope(auth: str) -> str:
    return "system" if auth in ("anonymous", "workspace_bearer") else "personal"


def server_fingerprint(srv: Row) -> tuple[object, ...]:
    return (
        srv["url"],
        srv["auth"],
        srv.get("client_id") or "",
        srv.get("callback") or "",
        srv.get("issuer") or "",
        srv.get("scope") or "",
        srv.get("client_secret"),
        srv.get("shared_revision") or "",
        bool(srv.get("deleted")),
    )


def assert_server_unchanged(
    db: sqlite3.Connection, server_id: str, expected: tuple[object, ...]
) -> None:
    current = db.execute(
        """SELECT s.url,s.auth,s.client_id,s.callback,s.client_secret,s.shared_revision,
                  s.deleted,o.issuer,o.scope
           FROM mcp_servers s LEFT JOIN mcp_oauth_settings o ON o.server=s.id
           WHERE s.id=?""",
        (server_id,),
    ).fetchone()
    if current is None or current["deleted"] or server_fingerprint(dict(current)) != expected:
        raise Problem(409, "mcp_server_changed")


def server(store: Store, ws: str, server_id: str, *, include_deleted: bool = False) -> Row:
    with store.connection() as db:
        return one(
            db,
            """SELECT s.*,o.issuer,o.scope FROM mcp_servers s LEFT JOIN mcp_oauth_settings o
                   ON s.id=o.server WHERE s.ws=? AND s.id=? AND (? OR NOT s.deleted)""",
            (ws, server_id, include_deleted),
        )


def list_servers(store: Store, user: Row) -> list[Row]:
    is_admin = bool(user.get("admin"))
    with store.connection() as db:
        rows = db.execute(
            """SELECT s.id,s.name,s.auth,s.github,s.url,s.client_id,s.callback,
            s.client_secret IS NOT NULL AS has_client_secret,
            s.shared_secret IS NOT NULL AS has_shared_token,
            COALESCE(o.issuer,'') AS issuer,
            COALESCE(o.scope,'') AS scope,
            (SELECT login FROM mcp_accounts a WHERE a.server=s.id AND a.member=?) AS account,
            EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.server=s.id AND c.member=?) AS has_token,
            (SELECT COUNT(*) FROM mcp_tools t WHERE t.server=s.id AND t.active) AS tool_count
            FROM mcp_servers s LEFT JOIN mcp_oauth_settings o ON o.server=s.id
            WHERE s.ws=? AND NOT s.deleted ORDER BY s.name""",
            (user["id"], user["id"], user["ws"]),
        )
        items: list[Row] = []
        for raw in rows:
            r = dict(raw)
            has_shared = bool(r.pop("has_shared_token"))
            has_client_secret = bool(r.pop("has_client_secret"))
            client_id = r.pop("client_id") or ""
            callback = r.pop("callback") or ""
            issuer = r.pop("issuer") or ""
            oauth_scope = r.pop("scope") or ""
            connected = (
                has_shared
                if r["auth"] == "workspace_bearer"
                else bool(r["has_token"] or r["auth"] == "anonymous")
            )
            entry: Row = r | {
                "credential_scope": credential_scope(r["auth"]),
                "connected": connected,
                "configured": has_shared if r["auth"] == "workspace_bearer" else has_client_secret,
            }
            if is_admin:
                entry |= {
                    "client_id": client_id,
                    "callback": callback,
                    "issuer": issuer,
                    "scope": oauth_scope,
                    "has_client_secret": has_client_secret,
                    "has_shared_token": has_shared,
                }
            items.append(entry)
        return items


def catalog(store: Store, ws: str, *, include_removed: bool = False) -> list[Row]:
    with store.connection() as db:
        rows = db.execute(
            """SELECT t.*,s.name AS server_name,s.url,s.auth,s.github,s.deleted,g.instructions
            FROM mcp_tools t JOIN mcp_servers s ON s.id=t.server
            LEFT JOIN mcp_server_guidance g ON g.server=s.id
            WHERE s.ws=? AND ((t.active AND NOT s.deleted) OR ?) ORDER BY s.name,t.name""",
            (ws, include_removed),
        )
        definitions = []
        for row in rows:
            label = f"{row['server_name']} · {row['name']}"
            item = dict(row)
            deleted = bool(item.pop("deleted"))
            definitions.append(
                item
                | {
                    "active": int(bool(item["active"] and not deleted)),
                    "label": label,
                    "description": row["description"],
                    "mcp_usage": row["instructions"],
                    "read_only": bool(row["read_only"]),
                    "parameters": json.loads(row["schema"]),
                }
            )
        return definitions


def replace_catalog(
    store: Store,
    server_id: str,
    tools: list[Row],
    guidance: str | None = None,
    *,
    expected: tuple[object, ...] | None = None,
) -> None:
    with store.connection(True) as db:
        if expected is not None:
            assert_server_unchanged(db, server_id, expected)
        db.execute(
            """INSERT INTO mcp_catalog_revision VALUES(1,1) ON CONFLICT(id) DO UPDATE SET revision=revision+1"""
        )
        db.execute("DELETE FROM mcp_server_guidance WHERE server=?", (server_id,))
        if guidance:
            db.execute("INSERT INTO mcp_server_guidance VALUES (?,?)", (server_id, guidance))
        db.execute("UPDATE mcp_tools SET active=0 WHERE server=?", (server_id,))
        for tool in tools:
            read_only = int(bool((tool.get("annotations") or {}).get("readOnlyHint")))
            db.execute(
                """INSERT INTO mcp_tools(id,server,name,description,schema,active,read_only)
                VALUES (?,?,?,?,?,1,?)
                ON CONFLICT(server,name) DO UPDATE SET description=excluded.description,
                schema=excluded.schema,active=1,read_only=excluded.read_only""",
                (
                    "mcp_" + uid(),
                    server_id,
                    tool["name"],
                    tool.get("description") or tool["name"],
                    json.dumps(tool["inputSchema"]),
                    read_only,
                ),
            )


def set_credential(
    store: Store,
    server_id: str,
    member: str,
    grant: Row,
    *,
    ws: str | None = None,
    expected_url: str | None = None,
    require_url: bool = False,
) -> None:
    encrypted = _cipher().encrypt(json.dumps(grant).encode())
    raw_url = expected_url.strip() if expected_url is not None else ""
    normalized = endpoint(raw_url) if raw_url else None
    with store.connection(True) as db:
        if ws is not None:
            row = db.execute(
                "SELECT url,auth,deleted FROM mcp_servers WHERE ws=? AND id=?",
                (ws, server_id),
            ).fetchone()
            if row is None or row["deleted"]:
                raise Problem(404, "not_found")
            if row["auth"] != "bearer":
                raise Problem(422, "invalid_auth_mode")
            if (require_url and normalized is None) or (
                normalized is not None and row["url"] != normalized
            ):
                raise Problem(409, "mcp_server_changed")
        db.execute(
            """INSERT INTO mcp_credentials VALUES (?,?,?,?) ON CONFLICT(server,member)
                   DO UPDATE SET secret=excluded.secret,revision=excluded.revision""",
            (server_id, member, encrypted, uid()),
        )


def forget(store: Store, server_id: str, member: str) -> None:
    with store.connection(True) as db:
        db.execute("DELETE FROM mcp_credentials WHERE server=? AND member=?", (server_id, member))
        db.execute("DELETE FROM mcp_consents WHERE server=? AND member=?", (server_id, member))


def stored_grant(
    store: Store,
    server_id: str,
    member: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> tuple[Row, str]:
    with store.connection() as db:
        if expected is not None:
            assert_server_unchanged(db, server_id, expected)
        row = db.execute(
            "SELECT secret,revision FROM mcp_credentials WHERE server=? AND member=?",
            (server_id, member),
        ).fetchone()
    if row:
        try:
            return json.loads(_cipher().decrypt(row["secret"])), str(row["revision"])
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


def shared_token_with_revision(srv: Row) -> tuple[str, str]:
    secret = srv.get("shared_secret")
    revision = srv.get("shared_revision")
    if not secret or not revision:
        raise Problem(503, "mcp_shared_credential_invalid", definite=True)
    try:
        grant = json.loads(_cipher().decrypt(secret))
        token = str(grant["access_token"])
        if not token:
            raise ValueError("empty_shared_token")
        return token, str(revision)
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise Problem(503, "mcp_shared_credential_invalid", definite=True) from None


async def token_with_revision(
    store: Store,
    srv: Row,
    member: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> tuple[str | None, str]:
    snapshot = expected if expected is not None else server_fingerprint(srv)
    if srv["auth"] == "anonymous":
        if expected is not None:
            def check_anon() -> None:
                with store.connection() as db:
                    assert_server_unchanged(db, srv["id"], snapshot)

            await asyncio.to_thread(check_anon)
        return None, "anonymous"
    if srv["auth"] == "workspace_bearer":
        if expected is not None:
            def check_shared() -> None:
                with store.connection() as db:
                    assert_server_unchanged(db, srv["id"], snapshot)

            await asyncio.to_thread(check_shared)
        return shared_token_with_revision(srv)
    grant, revision = await asyncio.to_thread(
        stored_grant, store, srv["id"], member, expected=snapshot
    )
    if grant.get("expires_at", float("inf")) <= time.time() + 15:
        from .mcp_oauth import refresh

        try:
            grant = await refresh(store, srv, member, grant, revision, expected=snapshot)
            _, revision = await asyncio.to_thread(
                stored_grant, store, srv["id"], member, expected=snapshot
            )
        except Problem as exc:
            if exc.code == "mcp_connection_required":
                await asyncio.to_thread(invalidate, store, srv["id"], member, revision=revision)
            raise
    return str(grant["access_token"]), revision


async def token_for(
    store: Store,
    srv: Row,
    member: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> str | None:
    token, _ = await token_with_revision(store, srv, member, expected=expected)
    return token


async def discover_for_server(
    store: Store,
    srv: Row,
    member: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> tuple[list[Row], str | None]:
    snapshot = expected if expected is not None else server_fingerprint(srv)
    token = await token_for(store, srv, member, expected=snapshot)
    try:
        return await discover(srv["url"], token)
    except Problem as exc:
        if srv["auth"] == "workspace_bearer" and exc.code == "mcp_connection_required":
            raise Problem(502, "mcp_shared_auth_failed", definite=True) from exc
        raise


def _live_invocation_server(store: Store, ws: str, entry: Row) -> Row:
    with store.connection() as db:
        row = db.execute(
            """SELECT t.active AS tool_active, t.name AS live_tool_name,
                      s.*, o.issuer, o.scope
               FROM mcp_tools t
               JOIN mcp_servers s ON s.id=t.server
               LEFT JOIN mcp_oauth_settings o ON o.server=s.id
               WHERE s.ws=? AND t.id=? AND t.server=?""",
            (ws, entry["id"], entry["server"]),
        ).fetchone()
    if row is None or row["deleted"]:
        raise Problem(403, "invalid_tool", definite=True)
    srv = dict(row)
    expected_url = entry.get("url")
    expected_auth = entry.get("auth")
    if (expected_url is not None and srv["url"] != expected_url) or (
        expected_auth is not None and srv["auth"] != expected_auth
    ):
        raise Problem(409, "mcp_server_changed", definite=True)
    if not srv.pop("tool_active") or srv.pop("live_tool_name") != entry["name"]:
        raise Problem(403, "invalid_tool", definite=True)
    return srv


async def invoke(
    store: Store,
    run: Row,
    entry: Row,
    args: Row,
    *,
    idempotency_key: str | None = None,
    before_call: Callable[[], Awaitable[tuple[bool, object | None] | None]] | None = None,
) -> object:
    if entry["id"] not in run["tools"] or not entry["active"]:
        raise Problem(403, "invalid_tool", definite=True)
    srv = await asyncio.to_thread(_live_invocation_server, store, run["ws"], entry)
    approval = run.get("approval_scope")
    if (
        approval
        and entry["name"] in {"add_issue_comment", "post_comment"}
        and credential_scope(srv["auth"]) != "personal"
    ):
        raise Problem(403, "mcp_personal_execution_required", definite=True)
    member = mcp_execution_member(run)
    pool_member = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
    snapshot = server_fingerprint(srv)
    if srv["auth"] == "anonymous":
        token, revision = None, "anonymous"
    elif srv["auth"] == "workspace_bearer":
        token, revision = shared_token_with_revision(srv)
    else:
        token, revision = await token_with_revision(store, srv, member, expected=snapshot)
    meta = {"io.superagent/idempotency-key": idempotency_key} if idempotency_key else None
    pub_action: int | None = None
    try:
        async with execution_client(store, run, srv, pool_member, revision, token) as client:
            if before_call is not None:
                cached = await before_call()
                if cached is not None:
                    return cached[1]
            if approval and entry["name"] in {"add_issue_comment", "post_comment"}:
                action_id = int(approval["message"])

                def reserve_pub() -> None:
                    with store.connection(True) as db:
                        if (
                            not store._holds_lease(db, run)
                            or not db.execute(
                                "INSERT OR IGNORE INTO pr_publications VALUES (?)",
                                (action_id,),
                            ).rowcount
                        ):
                            raise Problem(409, "action_already_handled")

                await asyncio.to_thread(reserve_pub)
                pub_action = action_id
            reply = await client.call_tool(
                entry["name"],
                args,
                read_timeout_seconds=RPC_TIMEOUT,
                meta=meta,
            )
    except Problem as exc:
        if pub_action is not None and exc.definite and exc.code in {
            "mcp_connection_required",
            "mcp_access_denied",
            "mcp_http_400",
            "mcp_http_422",
        }:
            def release_pub() -> None:
                with store.connection(True) as db:
                    db.execute("DELETE FROM pr_publications WHERE action=?", (pub_action,))

            await asyncio.to_thread(release_pub)
        if exc.code == "mcp_connection_required":
            if srv["auth"] == "workspace_bearer":
                raise Problem(502, "mcp_shared_auth_failed", definite=True) from exc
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
            raise Problem(403, "mcp_access_denied", definite=bool(entry.get("read_only")))
        raise Problem(422, "mcp_tool_failed", definite=False)
    return (
        reply.structuredContent
        if reply.structuredContent is not None
        else [item.model_dump(mode="json", exclude_none=True) for item in reply.content]
    )
