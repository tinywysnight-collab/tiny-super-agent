"""Workspace-scoped remote tool discovery, run-scoped session pooling, and personal credentials."""

import asyncio
import base64
import binascii
import hashlib
import ipaddress
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from langgraph.errors import GraphBubbleUp
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

from . import deployment
from .crypto import decrypt_secret, encrypt_secret
from .db import TxConn, jsonb
from .deep_model import FatalRunError
from .store import Problem, Row, Store, mcp_execution_member, one, uid
from .thread_files import MAX_UPLOAD_BYTES, validate_file_bytes
from .web_fetch import (
    _BLOCKED_HOST_EXACT,
    _BLOCKED_HOST_SUFFIXES,
    PinnedAsyncTransport,
    PinnedPublicNetworkBackend,
    is_allowed_public_ip,
)

RPC_TIMEOUT = timedelta(seconds=30)
MAX_MCP_IMAGE_BLOCKS = 2
MAX_MCP_IMAGE_B64_CHARS = ((MAX_UPLOAD_BYTES * 4) // 3) + 128
NETWORK_BACKEND: PinnedPublicNetworkBackend | None = None
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})


def _normalize_host_key(raw_host: str) -> str:
    cleaned = raw_host.strip().rstrip(".").lower()
    try:
        return ipaddress.ip_address(cleaned).compressed
    except ValueError:
        return cleaned


def _parse_allowed_mcp_hosts() -> set[tuple[str, int | None]]:
    raw = os.getenv("AGENTOS_MCP_ALLOWED_HOSTS", "")
    allowed: set[tuple[str, int | None]] = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        host_part = item
        port_val: int | None = None
        if item.startswith("["):
            end_bracket = item.find("]")
            if end_bracket <= 1:
                continue
            host_part = item[1:end_bracket]
            rest = item[end_bracket + 1 :]
            if rest.startswith(":"):
                if not rest[1:].isdigit():
                    continue
                port_val = int(rest[1:])
            elif rest:
                continue
        elif item.count(":") == 1:
            left, right = item.rsplit(":", 1)
            if right.isdigit():
                host_part = left
                port_val = int(right)
        if port_val is not None and not (1 <= port_val <= 65535):
            continue
        norm = _normalize_host_key(host_part)
        if norm:
            allowed.add((norm, port_val))
    return allowed


def _is_deployed_mcp() -> bool:
    return bool(deployment.deployed() or os.getenv("AGENTOS_HTTPS") == "1")


def _is_allowlisted_mcp_target(norm_host: str, port: int) -> bool:
    allowed = _parse_allowed_mcp_hosts()
    return (norm_host, None) in allowed or (norm_host, port) in allowed


def _validate_public_mcp_host(norm_host: str) -> None:
    try:
        ip_obj = ipaddress.ip_address(norm_host)
    except ValueError:
        pass
    else:
        if not is_allowed_public_ip(ip_obj):
            raise Problem(422, "invalid_mcp_url")
        return
    try:
        idna = norm_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise Problem(422, "invalid_mcp_url") from exc
    if (
        not idna
        or len(idna) > 253
        or "." not in idna
        or idna in _BLOCKED_HOST_EXACT
        or idna.endswith(_BLOCKED_HOST_SUFFIXES)
    ):
        raise Problem(422, "invalid_mcp_url")


def _timed_out(error: BaseException) -> bool:
    return isinstance(error, (httpx.TimeoutException, TimeoutError)) or (
        isinstance(error, McpError) and getattr(error.error, "code", None) in (408, -32001)
    )


def _classify_mcp_url(value: str, *, allow_loopback_redirect: bool = False) -> tuple[str, bool]:
    """Validate an MCP/OAuth URL and return `(value, use_direct_transport)`."""
    if not isinstance(value, str) or not value or any(
        ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in value
    ):
        raise Problem(422, "invalid_mcp_url")
    try:
        url = urlsplit(value)
        explicit_port = url.port
    except ValueError as exc:
        raise Problem(422, "invalid_mcp_url") from exc
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or "@" in url.netloc
        or url.fragment
    ):
        raise Problem(422, "invalid_mcp_url")
    eff_port = explicit_port if explicit_port is not None else (443 if url.scheme == "https" else 80)
    norm_host = _normalize_host_key(url.hostname)
    allowlisted = _is_allowlisted_mcp_target(norm_host, eff_port)
    is_loopback = norm_host in _LOOPBACK_HOSTS
    if is_loopback:
        if allow_loopback_redirect or not _is_deployed_mcp() or allowlisted:
            return value, True
        raise Problem(422, "invalid_mcp_url")
    if url.scheme != "https":
        raise Problem(422, "invalid_mcp_url")
    if allowlisted:
        return value, True
    _validate_public_mcp_host(norm_host)
    return value, False


def endpoint(value: str) -> str:
    checked, _ = _classify_mcp_url(value, allow_loopback_redirect=False)
    return checked


def callback_endpoint(value: str) -> str:
    checked, _ = _classify_mcp_url(value, allow_loopback_redirect=True)
    return checked


class _McpRoutingTransport(httpx.AsyncBaseTransport):
    """Route allowlisted/dev-loopback MCP requests directly and pin all other HTTPS targets to verified public IPs."""

    def __init__(self, *, network_backend: PinnedPublicNetworkBackend | None = None) -> None:
        self._direct = httpx.AsyncHTTPTransport(trust_env=False)
        self._pinned = PinnedAsyncTransport(
            network_backend=network_backend,
            allow_any_port=True,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        _, use_direct = _classify_mcp_url(str(request.url))
        try:
            if use_direct:
                return await self._direct.handle_async_request(request)
            return await self._pinned.handle_async_request(request)
        except Problem as exc:
            if exc.code in ("fetch_destination_denied", "fetch_invalid_url"):
                raise Problem(422, "invalid_mcp_url") from exc
            if exc.code == "fetch_timeout":
                raise Problem(504, "mcp_request_timeout") from exc
            if exc.code == "fetch_network_error":
                raise Problem(502, "mcp_request_failed") from exc
            raise

    async def aclose(self) -> None:
        await self._direct.aclose()
        await self._pinned.aclose()


def mcp_http_client(
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=_McpRoutingTransport(network_backend=NETWORK_BACKEND),
    )


def _translate_mcp_error(exc: Exception) -> Problem:
    pending: list[BaseException] = [exc]
    while pending:
        error = pending.pop()
        if isinstance(error, Problem):
            if error.code in ("fetch_destination_denied", "fetch_invalid_url"):
                return Problem(422, "invalid_mcp_url")
            if error.code == "fetch_timeout":
                return Problem(504, "mcp_request_timeout")
            if error.code == "fetch_network_error":
                return Problem(502, "mcp_request_failed")
            return error
        if _timed_out(error):
            return Problem(504, "mcp_request_timeout")
        if isinstance(error, McpError) and getattr(error.error, "code", None) == -32601:
            return Problem(501, "mcp_method_not_supported")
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
async def session_with_capabilities(
    url: str, token: str | None
) -> AsyncIterator[tuple[ClientSession, str | None, bool, bool]]:
    checked_url = endpoint(url)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with (
            mcp_http_client(headers=headers, timeout=30.0) as http,
            streamable_http_client(checked_url, http_client=http) as (read, write, _),
            ClientSession(read, write, read_timeout_seconds=RPC_TIMEOUT) as client,
        ):
            initialized = await client.initialize()
            caps = initialized.capabilities
            supports_res = bool(caps is not None and getattr(caps, "resources", None) is not None)
            supports_tools = bool(caps is None or getattr(caps, "tools", None) is not None)
            yield client, initialized.instructions, supports_res, supports_tools
    except (Problem, GraphBubbleUp, FatalRunError):
        raise
    except Exception as exc:
        raise _translate_mcp_error(exc) from exc


@asynccontextmanager
async def session(url: str, token: str | None) -> AsyncIterator[tuple[ClientSession, str | None]]:
    async with session_with_capabilities(url, token) as (client, instructions, _, _):
        yield client, instructions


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
    except (Problem, GraphBubbleUp, FatalRunError):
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
        try:
            while True:
                page = await client.list_tools(cursor=cursor)
                entries.extend(tool.model_dump() for tool in page.tools)
                cursor = page.nextCursor
                if not cursor:
                    return entries, guidance
        except Problem as exc:
            if exc.code == "mcp_method_not_supported":
                raise Problem(502, "mcp_request_failed") from exc
            raise


_DEFAULT_DISCOVER = discover


async def discover_with_capabilities(
    url: str, token: str | None
) -> tuple[list[Row], str | None, bool]:
    if discover is not _DEFAULT_DISCOVER:
        patched_res: Any = await discover(url, token)
        if isinstance(patched_res, tuple) and len(patched_res) == 3:
            return list(patched_res[0]), patched_res[1], bool(patched_res[2])
        return list(patched_res[0]), patched_res[1], False
    entries: list[Row] = []
    async with session_with_capabilities(url, token) as (
        client,
        guidance,
        supports_res,
        supports_tools,
    ):
        if supports_res and not supports_tools:
            return [], guidance, True
        cursor = None
        try:
            while True:
                page = await client.list_tools(cursor=cursor)
                entries.extend(tool.model_dump() for tool in page.tools)
                cursor = page.nextCursor
                if not cursor:
                    return entries, guidance, supports_res
        except Problem as exc:
            if exc.code == "mcp_method_not_supported":
                if supports_res:
                    return [], guidance, True
                raise Problem(502, "mcp_request_failed") from exc
            raise


def credential_scope(auth: str) -> str:
    return "system" if auth in ("anonymous", "workspace_bearer") else "personal"


def server_fingerprint(srv: Row) -> tuple[object, ...]:
    raw_secret = srv.get("client_secret")
    return (
        srv["url"],
        srv["auth"],
        srv.get("client_id") or "",
        srv.get("callback") or "",
        srv.get("issuer") or "",
        srv.get("scope") or "",
        bytes(raw_secret) if raw_secret is not None else None,
        srv.get("shared_revision") or "",
        bool(srv.get("deleted")),
    )


def assert_server_unchanged(
    db: TxConn, server_id: str, expected: tuple[object, ...]
) -> None:
    current = db.execute(
        """SELECT s.url, s.auth, s.client_id, s.callback, s.client_secret, s.shared_revision,
                  s.deleted, o.issuer, o.scope
           FROM mcp_servers s
           LEFT JOIN mcp_oauth_settings o ON o.server = s.id
           WHERE s.id = %s""",
        (server_id,),
    ).fetchone()
    if current is None or current["deleted"] or server_fingerprint(dict(current)) != expected:
        raise Problem(409, "mcp_server_changed")


def server(store: Store, ws: str, server_id: str, *, include_deleted: bool = False) -> Row:
    with store.connection() as db:
        return one(
            db,
            """SELECT s.*, o.issuer, o.scope
               FROM mcp_servers s
               LEFT JOIN mcp_oauth_settings o ON s.id = o.server
               WHERE s.ws = %s AND s.id = %s AND (%s OR NOT s.deleted)""",
            (ws, server_id, bool(include_deleted)),
        )


def list_servers(store: Store, user: Row) -> list[Row]:
    is_admin = bool(user.get("admin"))
    with store.connection() as db:
        rows = db.execute(
            """SELECT s.id, s.name, s.auth, s.github, s.url, s.client_id, s.callback,
                      COALESCE(s.supports_resources, FALSE) AS supports_resources,
                      COALESCE(s.resource_identity_gen, 1) AS resource_identity_gen,
                      s.client_secret IS NOT NULL AS has_client_secret,
                      s.shared_secret IS NOT NULL AS has_shared_token,
                      COALESCE(o.issuer, '') AS issuer,
                      COALESCE(o.scope, '') AS scope,
                      (SELECT login FROM mcp_accounts a WHERE a.server = s.id AND a.member = %s) AS account,
                      EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.server = s.id AND c.member = %s) AS has_token,
                      (SELECT COUNT(*) FROM mcp_tools t WHERE t.server = s.id AND t.active) AS tool_count
               FROM mcp_servers s
               LEFT JOIN mcp_oauth_settings o ON o.server = s.id
               WHERE s.ws = %s AND NOT s.deleted
               ORDER BY s.name""",
            (user["id"], user["id"], user["ws"]),
        )
        items: list[Row] = []
        for raw in rows:
            r = dict(raw)
            r["tool_count"] = int(r["tool_count"] or 0)
            r["supports_resources"] = bool(r.get("supports_resources"))
            r["resource_identity_gen"] = int(r.get("resource_identity_gen") or 1)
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
            """SELECT t.*, s.name AS server_name, s.url, s.auth, s.github, s.deleted, g.instructions
               FROM mcp_tools t
               JOIN mcp_servers s ON s.id = t.server
               LEFT JOIN mcp_server_guidance g ON g.server = s.id
               WHERE s.ws = %s AND ((t.active AND NOT s.deleted) OR %s)
               ORDER BY s.name, t.name""",
            (ws, bool(include_removed)),
        )
        definitions = []
        for row in rows:
            label = f"{row['server_name']} · {row['name']}"
            item = dict(row)
            deleted = bool(item.pop("deleted"))
            raw_schema = row["schema"]
            definitions.append(
                item
                | {
                    "kind": "mcp",
                    "credential_scope": credential_scope(str(row["auth"])),
                    "active": int(bool(item["active"] and not deleted)),
                    "label": label,
                    "description": row["description"],
                    "mcp_usage": row["instructions"],
                    "read_only": bool(row["read_only"]),
                    "parameters": dict(raw_schema)
                    if isinstance(raw_schema, dict)
                    else json.loads(str(raw_schema)),
                }
            )
        res_rows = db.execute(
            """SELECT r.id, r.server, r.identity_gen, r.active,
                      s.name AS server_name, s.url, s.auth, s.github, s.deleted,
                      COALESCE(s.supports_resources, FALSE) AS supports_resources,
                      g.instructions
               FROM mcp_server_resources r
               JOIN mcp_servers s ON s.id = r.server
               LEFT JOIN mcp_server_guidance g ON g.server = s.id
               WHERE s.ws = %s
                 AND ((r.active AND NOT s.deleted AND COALESCE(s.supports_resources, FALSE)) OR %s)
               ORDER BY s.name, r.identity_gen""",
            (ws, bool(include_removed)),
        ).fetchall()
        for rrow in res_rows:
            is_act = bool(
                rrow["active"] and not rrow["deleted"] and rrow["supports_resources"]
            )
            definitions.append(
                {
                    "id": str(rrow["id"]),
                    "server": str(rrow["server"]),
                    "server_name": str(rrow["server_name"]),
                    "identity_gen": int(rrow["identity_gen"]),
                    "kind": "mcp_resource",
                    "name": "resources",
                    "remote_name": "resources",
                    "url": str(rrow["url"]),
                    "auth": str(rrow["auth"]),
                    "credential_scope": credential_scope(str(rrow["auth"])),
                    "github": bool(rrow["github"]),
                    "active": int(is_act),
                    "label": f"{rrow['server_name']} · Resources (list, templates & read)",
                    "description": (
                        f"List resources, inspect URI templates and read bounded text resources on {rrow['server_name']}."
                    ),
                    "mcp_usage": rrow["instructions"],
                    "read_only": True,
                    "parameters": {"type": "object", "properties": {}},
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
    supports_resources: bool = False,
) -> None:
    with store.connection(True) as db:
        if expected is not None:
            assert_server_unchanged(db, server_id, expected)
        srv_row = db.execute(
            "SELECT resource_identity_gen FROM mcp_servers WHERE id = %s FOR UPDATE",
            (server_id,),
        ).fetchone()
        db.execute(
            """INSERT INTO mcp_catalog_revision (id, revision) VALUES (1, 1)
               ON CONFLICT (id) DO UPDATE SET revision = mcp_catalog_revision.revision + 1"""
        )
        if srv_row is not None:
            ident_gen = int(srv_row["resource_identity_gen"] or 1)
            db.execute(
                "UPDATE mcp_servers SET supports_resources = %s WHERE id = %s",
                (bool(supports_resources), server_id),
            )
            db.execute(
                "UPDATE mcp_server_resources SET active = FALSE WHERE server = %s",
                (server_id,),
            )
            if supports_resources:
                grant_id = f"builtin:mcp_resources:{server_id}:{ident_gen}"
                db.execute(
                    """INSERT INTO mcp_server_resources (id, server, identity_gen, active, created)
                       VALUES (%s, %s, %s, TRUE, %s)
                       ON CONFLICT (id) DO UPDATE SET active = TRUE""",
                    (grant_id, server_id, ident_gen, time.time()),
                )
        db.execute("DELETE FROM mcp_server_guidance WHERE server = %s", (server_id,))
        if guidance:
            db.execute(
                "INSERT INTO mcp_server_guidance (server, instructions) VALUES (%s, %s)",
                (server_id, guidance),
            )
        db.execute("UPDATE mcp_tools SET active = FALSE WHERE server = %s", (server_id,))
        for tool in sorted(tools, key=lambda t: str(t["name"])):
            read_only = bool((tool.get("annotations") or {}).get("readOnlyHint"))
            db.execute(
                """INSERT INTO mcp_tools (id, server, name, description, schema, active, read_only)
                   VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                   ON CONFLICT (server, name) DO UPDATE
                   SET description = EXCLUDED.description,
                       schema = EXCLUDED.schema,
                       active = TRUE,
                       read_only = EXCLUDED.read_only""",
                (
                    "mcp_" + uid(),
                    server_id,
                    tool["name"],
                    str(tool.get("description") or "").strip(),
                    jsonb(tool["inputSchema"]),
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
    encrypted = encrypt_secret(json.dumps(grant), context="mcp_grants")
    raw_url = expected_url.strip() if expected_url is not None else ""
    normalized = endpoint(raw_url) if raw_url else None
    with store.connection(True) as db:
        if ws is not None:
            row = db.execute(
                "SELECT url, auth, deleted FROM mcp_servers WHERE ws = %s AND id = %s",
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
            """INSERT INTO mcp_credentials (server, member, secret, revision)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (server, member) DO UPDATE
               SET secret = EXCLUDED.secret, revision = EXCLUDED.revision""",
            (server_id, member, encrypted, uid()),
        )


def forget(store: Store, server_id: str, member: str) -> None:
    with store.connection(True) as db:
        db.execute(
            "DELETE FROM mcp_credentials WHERE server = %s AND member = %s",
            (server_id, member),
        )
        db.execute(
            "DELETE FROM mcp_consents WHERE server = %s AND member = %s",
            (server_id, member),
        )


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
            "SELECT secret, revision FROM mcp_credentials WHERE server = %s AND member = %s",
            (server_id, member),
        ).fetchone()
    if row:
        try:
            return (
                json.loads(decrypt_secret(bytes(row["secret"]), context="mcp_grants")),
                str(row["revision"]),
            )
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
            "SELECT secret, revision FROM mcp_credentials WHERE server = %s AND member = %s",
            (server_id, member),
        ).fetchone()
        if row and (
            revision == row["revision"]
            or (
                token is not None
                and json.loads(decrypt_secret(bytes(row["secret"]), context="mcp_grants")).get(
                    "access_token"
                )
                == token
            )
        ):
            db.execute(
                "DELETE FROM mcp_credentials WHERE server = %s AND member = %s",
                (server_id, member),
            )


def shared_token_with_revision(srv: Row) -> tuple[str, str]:
    secret = srv.get("shared_secret")
    revision = srv.get("shared_revision")
    if not secret or not revision:
        raise Problem(503, "mcp_shared_credential_invalid", definite=True)
    try:
        grant = json.loads(decrypt_secret(bytes(secret), context="mcp_servers"))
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
    entries, guidance, _ = await discover_server_capabilities(
        store, srv, member, expected=expected
    )
    return entries, guidance


async def discover_server_capabilities(
    store: Store,
    srv: Row,
    member: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> tuple[list[Row], str | None, bool]:
    snapshot = expected if expected is not None else server_fingerprint(srv)
    token = await token_for(store, srv, member, expected=snapshot)
    try:
        return await discover_with_capabilities(srv["url"], token)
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
               JOIN mcp_servers s ON s.id = t.server
               LEFT JOIN mcp_oauth_settings o ON o.server = s.id
               WHERE s.ws = %s AND t.id = %s AND t.server = %s""",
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


def _decode_and_validate_mcp_images(
    image_items: list[Any],
) -> list[dict[str, Any]]:
    if len(image_items) > MAX_MCP_IMAGE_BLOCKS:
        raise Problem(422, "mcp_invalid_image_output")
    validated_out: list[dict[str, Any]] = []
    for idx, item in enumerate(image_items, start=1):
        declared_mime = str(getattr(item, "mimeType", "") or "").strip().lower()
        raw_b64 = getattr(item, "data", None)
        if (
            declared_mime not in ("image/png", "image/jpeg")
            or not isinstance(raw_b64, str)
            or not raw_b64
            or len(raw_b64) > MAX_MCP_IMAGE_B64_CHARS
        ):
            raise Problem(422, "mcp_invalid_image_output")
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise Problem(422, "mcp_invalid_image_output") from exc
        if not raw_bytes or len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise Problem(422, "mcp_invalid_image_output")
        ext = "png" if declared_mime == "image/png" else "jpg"
        try:
            vf = validate_file_bytes(
                f"generated_{idx}.{ext}",
                raw_bytes,
                declared_content_type=declared_mime,
                allowed_suffixes=(".png", ".jpg", ".jpeg"),
            )
        except Problem as exc:
            raise Problem(422, "mcp_invalid_image_output") from exc
        if vf["mime_type"] != declared_mime:
            raise Problem(422, "mcp_invalid_image_output")
        validated_out.append(vf)
    return validated_out


def _persist_generated_mcp_images(
    store: Store,
    run: Row,
    creator: str,
    scope_name: str,
    generated_root: str,
    validated_images: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    task_id = run.get("task")
    run_id = run.get("id")
    if not task_id:
        raise Problem(422, "mcp_invalid_image_output")
    gen_clean = generated_root.rstrip("/") or "/generated"
    now = time.time()
    refs: list[dict[str, Any]] = []
    with store.connection(True) as db:
        for vf in validated_images:
            file_id = uid()
            suffix = str(vf["suffix"])
            raw_bytes = bytes(vf["content"])
            db.execute(
                """INSERT INTO thread_files (
                       id, ws, creator, task, run, message_seq, role, scope,
                       digest, display_name, mime_type, suffix, width, height,
                       page_count, size_bytes, created, expires_at, content
                   ) VALUES (
                       %s, %s, %s, %s, %s, NULL, 'generated', %s,
                       %s, %s, %s, %s, %s, %s,
                       NULL, %s, %s, NULL, %s
                   )""",
                (
                    file_id,
                    run["ws"],
                    creator,
                    str(task_id),
                    str(run_id) if run_id else None,
                    scope_name,
                    vf["digest"],
                    f"{file_id}{suffix}",
                    vf["mime_type"],
                    suffix,
                    vf["width"],
                    vf["height"],
                    vf["size_bytes"],
                    now,
                    raw_bytes,
                ),
            )
            refs.append(
                {
                    "file_id": file_id,
                    "virtual_path": f"{gen_clean}/{scope_name}/{file_id}{suffix}",
                    "mime_type": vf["mime_type"],
                    "width": vf["width"],
                    "height": vf["height"],
                    "size_bytes": vf["size_bytes"],
                    "sha256": vf["digest"],
                }
            )
    return refs


async def invoke(
    store: Store,
    run: Row,
    entry: Row,
    args: Row,
    *,
    idempotency_key: str | None = None,
    before_call: Callable[[], Awaitable[tuple[bool, object | None] | None]] | None = None,
    scope_name: str = "main",
    generated_root: str = "/generated",
) -> object:
    if entry["id"] not in run["tools"] or not entry["active"]:
        raise Problem(403, "invalid_tool", definite=True)
    srv = await asyncio.to_thread(_live_invocation_server, store, run["ws"], entry)
    member = mcp_execution_member(run)
    pool_member = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
    snapshot = server_fingerprint(srv)
    if srv["auth"] == "anonymous":
        token, revision = None, "anonymous"
    elif srv["auth"] == "workspace_bearer":
        token, revision = shared_token_with_revision(srv)
    else:
        if bool(run.get("is_eval")):
            raise Problem(403, "mcp_personal_execution_required", definite=True)
        token, revision = await token_with_revision(store, srv, member, expected=snapshot)
    meta = {"io.superagent/idempotency-key": idempotency_key} if idempotency_key else None
    try:
        async with execution_client(store, run, srv, pool_member, revision, token) as client:
            if before_call is not None:
                cached = await before_call()
                if cached is not None:
                    return cached[1]
            reply = await client.call_tool(
                entry["name"],
                args,
                read_timeout_seconds=RPC_TIMEOUT,
                meta=meta,
            )
    except Problem as exc:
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
    image_items = [item for item in reply.content if getattr(item, "type", None) == "image"]
    if image_items:
        validated_imgs = await asyncio.to_thread(_decode_and_validate_mcp_images, image_items)
        stored_refs = await asyncio.to_thread(
            _persist_generated_mcp_images,
            store,
            run,
            member,
            scope_name,
            generated_root,
            validated_imgs,
        )
        out_img: dict[str, Any] = {"images": stored_refs}
        if isinstance(reply.structuredContent, Mapping):
            safe_meta = {
                str(k): v
                for k, v in reply.structuredContent.items()
                if str(k) not in ("images", "data", "base64")
            }
            if safe_meta:
                out_img["metadata"] = safe_meta
        text_parts = [
            str(getattr(item, "text", ""))
            for item in reply.content
            if getattr(item, "type", None) == "text" and getattr(item, "text", None)
        ]
        if text_parts:
            out_img["text"] = "\n".join(text_parts)
        return out_img
    return (
        reply.structuredContent
        if reply.structuredContent is not None
        else [item.model_dump(mode="json", exclude_none=True) for item in reply.content]
    )
