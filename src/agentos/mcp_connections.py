"""Workspace-scoped remote tool discovery and personal execution credentials."""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from . import pending_writes
from .pr_tracking import _cipher
from .store import Problem, Row, Store, mcp_execution_member, one, uid

# HTTP 202 can finish the HTTP exchange while the associated RPC is still pending.
RPC_TIMEOUT = timedelta(seconds=60)


def _timed_out(error: BaseException) -> bool:
    return isinstance(error, httpx.TimeoutException) or (
        isinstance(error, McpError) and error.error.code == 408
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
        pending: list[BaseException] = [exc]
        while pending:
            error = pending.pop()
            if isinstance(error, Problem):
                raise error
            if _timed_out(error):
                raise Problem(504, "mcp_request_timeout") from exc
            if isinstance(error, BaseExceptionGroup):
                pending.extend(error.exceptions)
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 403:
                raise Problem(403, "mcp_access_denied") from exc
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
                raise Problem(409, "mcp_connection_required") from exc
        raise Problem(502, "mcp_request_failed") from exc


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
        async with self.lock:
            previous = self.opened.get(server_id)
            if previous and previous.identity == identity and not previous.owner.done():
                previous.in_flight += 1
                item = previous
                init_ms = None
            else:
                if previous:
                    self.opened.pop(server_id, None)
                    previous.retired = True
                    if previous.in_flight == 0:
                        to_close = previous
                ready: asyncio.Future[ClientSession] = asyncio.get_running_loop().create_future()
                stop = asyncio.Event()

                async def own() -> None:
                    # MCP opens AnyIO task groups. Enter and exit them in the same task.
                    try:
                        async with session(url, token) as (client, _):
                            ready.set_result(client)
                            await stop.wait()
                    except Exception as exc:
                        if not ready.done():
                            ready.set_exception(exc)
                        else:
                            raise

                started = time.monotonic()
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

    async def client(
        self, server_id: str, url: str, member: str, revision: str, token: str | None
    ) -> tuple[ClientSession, int | None]:
        item, client, init_ms = await self.acquire(server_id, url, member, revision, token)
        await self.release(server_id, item)
        return client, init_ms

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
async def execution_client(store: Store, run: Row, srv: Row, member: str, revision: str,
                           token: str | None) -> AsyncIterator[ClientSession]:
    pool = _active_sessions.get()
    if pool is None:
        async with session(srv["url"], token) as (client, _):
            yield client
        return
    handle, client, init_ms = await pool.acquire(srv["id"], srv["url"], member, revision, token)
    if init_ms is not None:
        await asyncio.to_thread(store.trace, run, "mcp_initialize",
                                {"server": srv["id"], "duration_ms": init_ms})
    started = time.monotonic()
    failed = False
    try:
        yield client
    except Problem:
        raise
    except Exception as exc:
        failed = True
        if _timed_out(exc):
            raise Problem(504, "mcp_request_timeout") from exc
        if isinstance(exc, httpx.HTTPStatusError):
            if exc.response.status_code == 401:
                raise Problem(409, "mcp_connection_required") from exc
            if exc.response.status_code == 403:
                raise Problem(403, "mcp_access_denied") from exc
        raise Problem(502, "mcp_request_failed") from exc
    finally:
        await pool.release(srv["id"], handle, failed=failed)
        await asyncio.to_thread(store.trace, run, "mcp_operation",
                                {"server": srv["id"], "duration_ms": round((time.monotonic()-started)*1000)})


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


def _publication_tool(github: object, name: str) -> bool:
    # These adapter operations have durable publication effects even if discovery
    # or a legacy catalog claims they are read-only.
    return bool(github) and name in {"add_issue_comment", "post_comment"}


def catalog(store: Store, ws: str, *, include_removed: bool = False) -> list[Row]:
    with store.connection() as db:
        rows = db.execute(
            """SELECT t.*,s.name AS server_name,s.url,s.auth,s.github,g.instructions,
            EXISTS(SELECT 1 FROM mcp_readonly_tools ro WHERE ro.tool=t.id) AS read_only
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
            parameters = json.loads(row["schema"])
            definitions.append(dict(row) | {
                "read_only": 0 if _publication_tool(row["github"], row["name"]) else row["read_only"],
                "label": label,
                "description": description,
                "parameters": parameters,
            })
        return definitions


def declared_readonly(tool: Row) -> bool:
    # An explicit negative or malformed declaration takes precedence over a
    # conflicting hint. Some clients include unset optional fields as null.
    hints = [
        value
        for source in (tool, tool.get("annotations"), tool.get("_meta"), tool.get("meta"))
        if isinstance(source, dict)
        for key in ("readOnlyHint", "read_only_hint")
        if (value := source.get(key)) is not None
    ]
    return bool(hints) and all(value is True for value in hints)


def replace_catalog(
    store: Store, server_id: str, tools: list[Row], guidance: str | None = None
) -> None:
    with store.connection(True) as db:
        github = one(db, "SELECT github FROM mcp_servers WHERE id=?", (server_id,))["github"]
        db.execute(
            """INSERT INTO mcp_catalog_revision VALUES(1,1) ON CONFLICT(id) DO UPDATE SET revision=revision+1"""
        )
        db.execute("DELETE FROM mcp_server_guidance WHERE server=?", (server_id,))
        if guidance:
            db.execute("INSERT INTO mcp_server_guidance VALUES (?,?)", (server_id, guidance))
        db.execute("UPDATE mcp_tools SET active=0 WHERE server=?", (server_id,))
        db.execute("DELETE FROM mcp_readonly_tools WHERE tool IN (SELECT id FROM mcp_tools WHERE server=?)",
                   (server_id,))
        db.execute("INSERT OR IGNORE INTO mcp_annotation_sync VALUES (?)", (server_id,))
        for tool in tools:
            row = db.execute(
                """INSERT INTO mcp_tools VALUES (?,?,?,?,?,1)
                ON CONFLICT(server,name) DO UPDATE SET description=excluded.description,
                schema=excluded.schema,active=1 RETURNING id""",
                (
                    "mcp_" + uid(),
                    server_id,
                    tool["name"],
                    tool.get("description") or tool["name"],
                    json.dumps(tool["inputSchema"]),
                ),
            ).fetchone()
            if declared_readonly(tool) and not _publication_tool(github, tool["name"]):
                db.execute("INSERT INTO mcp_readonly_tools VALUES (?)", (row[0],))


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
    original: Row | None = None,
) -> None:
    with store.connection(True) as db:
        row = db.execute(
            "SELECT secret,revision FROM mcp_credentials WHERE server=? AND member=?",
            (server_id, member),
        ).fetchone()
        if row and (
            (revision is None or revision == row["revision"])
            and token is not None
            and (saved := json.loads(_cipher().decrypt(row["secret"]))).get("access_token") == token
            and (original is None or original == saved)
        ):
            db.execute(
                "DELETE FROM mcp_credentials WHERE server=? AND member=?", (server_id, member)
            )


async def execution_grant(store: Store, srv: Row, member: str) -> tuple[str | None, str]:
    if srv["auth"] == "anonymous":
        return None, "anonymous"
    grant, revision = await asyncio.to_thread(stored_grant, store, srv["id"], member)
    if grant.get("expires_at", float("inf")) <= time.time() + 15:
        from .mcp_oauth import refresh

        try:
            await refresh(store, srv, member, grant, revision)
        except Problem as exc:
            if exc.code != "mcp_connection_required":
                raise
            # A competing Worker may have already used a rotating refresh token.
            # Discard only the stale grant and recheck the winner's revision below.
            await asyncio.to_thread(
                invalidate, store, srv["id"], member, revision=revision,
                token=grant["access_token"], original=grant,
            )
        grant, current = await asyncio.to_thread(stored_grant, store, srv["id"], member)
        if current != revision or grant.get("expires_at", float("inf")) <= time.time():
            raise Problem(409, "mcp_connection_required")
    return str(grant["access_token"]), revision


async def token_for(store: Store, srv: Row, member: str) -> str | None:
    token, _ = await execution_grant(store, srv, member)
    return token


async def backfill_readonly_catalog(store: Store, run: Row, remote: dict[str, Row]) -> None:
    """Hydrate readOnlyHint annotations once for pre-existing catalogs before tool dispatch."""
    servers = sorted({entry["server"] for entry in remote.values() if entry.get("active")})
    if not servers:
        return

    def unsynced_servers() -> list[str]:
        with store.connection() as db:
            synced = {r[0] for r in db.execute("SELECT server FROM mcp_annotation_sync")}
            return [sid for sid in servers if sid not in synced]

    pending_ids = await asyncio.to_thread(unsynced_servers)
    if not pending_ids:
        return
    member = mcp_execution_member(run)
    for server_id in pending_ids:
        try:
            srv = await asyncio.to_thread(server, store, run["ws"], server_id)
            token, revision = await execution_grant(store, srv, member)
            readonly_names: set[str] = set()
            async with execution_client(store, run, srv, member, revision, token) as client:
                list_fn = getattr(client, "list_tools", None)
                if not callable(list_fn):
                    continue
                cursor = None
                while True:
                    page = await client.list_tools(cursor=cursor)
                    for item in page.tools:
                        if declared_readonly(item.model_dump()) and not _publication_tool(srv["github"], item.name):
                            readonly_names.add(item.name)
                    cursor = page.nextCursor
                    if not cursor:
                        break
        except (Problem, httpx.HTTPError):
            continue

        def save_annotations(sid: str = server_id, names: set[str] = readonly_names) -> set[str]:
            with store.connection(True) as db:
                db.execute(
                    "DELETE FROM mcp_readonly_tools WHERE tool IN (SELECT id FROM mcp_tools WHERE server=?)",
                    (sid,),
                )
                matched: set[str] = set()
                for tool_id, tool_name in db.execute(
                    "SELECT id,name FROM mcp_tools WHERE server=?", (sid,)
                ):
                    if tool_name in names:
                        db.execute("INSERT OR IGNORE INTO mcp_readonly_tools VALUES (?)", (tool_id,))
                        matched.add(tool_id)
                db.execute("INSERT OR IGNORE INTO mcp_annotation_sync VALUES (?)", (sid,))
                return matched

        matched_ids = await asyncio.to_thread(save_annotations)
        for entry in remote.values():
            if entry["server"] == server_id:
                entry["read_only"] = int(entry["id"] in matched_ids)


def _require_current_access(store: Store, run: Row, entry: Row, revision: str) -> None:
    """Reject retired, downgraded or disconnected capabilities before dispatch."""
    with store.connection() as db:
        row = db.execute(
            """SELECT s.github,s.auth,c.revision,ro.tool AS readonly
               FROM mcp_tools t JOIN mcp_servers s ON t.server=s.id
               LEFT JOIN mcp_readonly_tools ro ON ro.tool=t.id
               LEFT JOIN mcp_credentials c ON c.server=s.id AND c.member=?
               WHERE s.ws=? AND s.id=? AND t.id=? AND t.name=? AND t.active""",
            (mcp_execution_member(run), run["ws"], entry["server"], entry["id"], entry["name"]),
        ).fetchone()
    if not row or (entry.get("read_only") and (
        not row["readonly"] or _publication_tool(row["github"], entry["name"])
    )):
        raise Problem(403, "mcp_access_denied")
    if revision != ("anonymous" if row["auth"] == "anonymous" else row["revision"]):
        raise Problem(409, "mcp_connection_required")


def missing_required(entry: Row, args: Row) -> list[str]:
    """Check top-level JSON Schema presence only. Writes get dispatch keys from the platform."""
    required = entry["parameters"].get("required")
    if not isinstance(required, list):
        return []
    return [
        key for key in required
        if isinstance(key, str) and key not in args
        and (entry.get("read_only") or key not in pending_writes.KEY_NAMES)
    ]


def safe_input_label(value: str) -> bool:
    """Limit feedback to short non-sensitive identifiers, never arbitrary schema prose."""
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)) and not re.search(
        r"auth(?!or$)|bearer|token|secret|pass(word|wd|phrase|code)|pwd|credential|cookie|"
        r"session|(api|access|private|signing|ssh|idempotency)key|signature|^(pat|jwt|pin|pass)$",
        value.lower().replace("_", "").replace("-", ""),
    )


async def invoke(store: Store, run: Row, entry: Row, args: Row) -> object:
    if entry["id"] not in run["tools"] or not entry["active"]:
        raise Problem(403, "invalid_tool")
    srv = await asyncio.to_thread(server, store, run["ws"], entry["server"])
    from .pr_actions import approved_tool

    if run.get("approval_scope") and not approved_tool(run["approval_scope"], entry, args):
        raise Problem(403, "action_outside_approval")
    if missing_required(entry, args):
        raise Problem(422, "mcp_missing_required")
    member = mcp_execution_member(run)
    token, revision = await execution_grant(store, srv, member)
    publication = _publication_tool(srv["github"], entry["name"]) and isinstance(args.get("body"), str)
    dispatch = None
    key = ""
    if publication or not entry.get("read_only"):
        dispatch, args = pending_writes.Dispatch.prepare(run, entry, args, revision)
        key = dispatch.key
        if key:
            prior = await asyncio.to_thread(dispatch.replay, store, run)
            if prior is not None:
                return prior["result"]
    marker, repo, number = "", "", 0
    if publication and dispatch is not None:
        from . import pr_publications

        repo = str(args.get("repo", "")).lower()
        if args.get("owner"):
            repo = str(args["owner"]).lower() + "/" + repo
        number = int(args.get("issue_number") or args.get("number") or 0)
        if not number or repo.count("/") != 1:
            raise Problem(422, "invalid_tool")
        body = args["body"]
        marker, fresh, prior = await asyncio.to_thread(pr_publications.reserve, store, run, entry, repo, number, body, dispatch)
        if prior is not None:
            return prior["result"]
        publication_dispatch = dispatch

        async def reconcile() -> Row:
            found = await pr_publications.reconcile(store, run, entry, repo, number, marker, body,
                                                   lambda reader, query: invoke(store, run, reader | {"read_only": True}, query))
            await asyncio.to_thread(publication_dispatch.confirm, store, run["task"], found, None, marker)
            return found
        if not fresh:
            return await reconcile()
        args = args | {"body": args["body"] + "\n\n" + marker}
    reservation = None
    submitted = False
    try:
        async with execution_client(store, run, srv, member, revision, token) as client:
            if run.get("native_harness"):
                await asyncio.to_thread(_require_current_access, store, run, entry, revision)
                if entry.get("read_only") and not publication:
                    # The Worker gives each physical call a private bound run.
                    run["read_grant_revision"] = revision
            if not publication and dispatch is not None:
                reservation, prior = await asyncio.to_thread(dispatch.reserve, store, run, entry["id"])
                if prior is not None:
                    return prior["result"]
            submitted = True
            if key:
                reply = await client.call_tool(entry["name"], args, meta={"io.superagent/idempotency-key": key})
            else:
                reply = await client.call_tool(entry["name"], args)
    except Problem as exc:
        if reservation:
            if exc.code in {"mcp_connection_required", "mcp_access_denied"}:
                await asyncio.to_thread(pending_writes.release, store, reservation)
            else:
                raise Problem(409, "tool_outcome_unknown") from exc
        if marker and (not submitted or exc.code in {"mcp_access_denied", "mcp_connection_required"}):
            await asyncio.to_thread(pr_publications.release_unsent, store, marker)
        elif marker and exc.code in {"mcp_request_failed", "mcp_request_timeout"}:
            return await reconcile()
        if exc.code == "mcp_connection_required":
            await asyncio.to_thread(invalidate, store, srv["id"], member, revision=revision, token=token)
        raise
    if reply.isError:
        if reservation:
            await asyncio.to_thread(pending_writes.release, store, reservation)
        if marker:
            await asyncio.to_thread(pr_publications.release_unsent, store, marker)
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
    result = (
        reply.structuredContent
        if reply.structuredContent is not None
        else [item.model_dump(mode="json", exclude_none=True) for item in reply.content]
    )
    if dispatch is not None:
        await asyncio.to_thread(dispatch.confirm, store, run["task"], result, reservation, marker)
    return result
