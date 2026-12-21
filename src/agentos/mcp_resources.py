"""Endpoint-identity-bound MCP resource tools (`list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`)."""

import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import AnyUrl

from . import mcp_connections as mcp
from .deep_model import BusinessToolError, RunBudget
from .general_tools import parse_mcp_resource_grant
from .store import Problem, Row, Store, mcp_execution_member

MAX_RESOURCE_PAGE_SIZE = 20
MAX_RESOURCE_READ_BYTES = 65_536  # 64 KiB

_FATAL_SHARED_CODES: frozenset[str] = frozenset(
    {
        "mcp_shared_credential_invalid",
        "mcp_shared_auth_failed",
        "credential_key_missing",
        "credential_key_invalid",
    }
)

_TEMPLATE_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SCALAR_VALUE_RE = re.compile(r"^[A-Za-z0-9._~-]{1,256}$")


@dataclass
class _ScopedResourceCache:
    uris: set[str] = field(default_factory=set)
    templates: set[str] = field(default_factory=set)
    resource_items: list[dict[str, Any]] | None = None
    template_items: list[dict[str, Any]] | None = None


def _locate_owning_ai_id(state: Any, call_id: str) -> str | None:
    if not isinstance(state, Mapping):
        return None
    msgs = state.get("messages", ())
    if isinstance(msgs, Sequence):
        for m in reversed(msgs):
            if isinstance(m, AIMessage) and (
                not call_id or any(c.get("id") == call_id for c in m.tool_calls)
            ):
                return m.id or None
    return None


def _principal_tag(
    task_id: str,
    scope_name: str,
    server_id: str,
    identity_gen: int,
    principal: str,
) -> str:
    raw = f"{task_id}:{scope_name}:{server_id}:{identity_gen}:{principal}".encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _encode_cursor(secret_seed: str, payload: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{b64}.{sig}"


def _decode_cursor(
    secret_seed: str,
    cursor: str,
    *,
    expected: Mapping[str, Any],
) -> int:
    if not isinstance(cursor, str) or "." not in cursor or len(cursor) > 512:
        raise Problem(422, "invalid_cursor")
    b64_part, sig_part = cursor.rsplit(".", 1)
    pad = "=" * ((4 - (len(b64_part) % 4)) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64_part + pad).encode("ascii"))
        exp_sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
        if not hmac.compare_digest(sig_part, exp_sig):
            raise Problem(422, "invalid_cursor")
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise Problem(422, "invalid_cursor") from exc
    if not isinstance(parsed, Mapping):
        raise Problem(422, "invalid_cursor")
    for k, exp_v in expected.items():
        if parsed.get(k) != exp_v:
            raise Problem(422, "invalid_cursor")
    offset = parsed.get("offset")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise Problem(422, "invalid_cursor")
    return offset


def _hydrate_discovered_from_state(
    state: Any,
    expected_ptag: str,
    cache: _ScopedResourceCache,
) -> None:
    if not isinstance(state, Mapping):
        return
    msgs = state.get("messages", ())
    if not isinstance(msgs, Sequence):
        return
    for msg in msgs:
        if not isinstance(msg, ToolMessage) or not isinstance(msg.content, str):
            continue
        if msg.name not in ("list_mcp_resources", "list_mcp_resource_templates"):
            continue
        try:
            parsed = json.loads(msg.content)
        except ValueError:
            continue
        if not isinstance(parsed, Mapping) or parsed.get("principal_tag") != expected_ptag:
            continue
        res_list = parsed.get("resources")
        if isinstance(res_list, list):
            for item in res_list:
                if isinstance(item, Mapping) and isinstance(item.get("uri"), str):
                    cache.uris.add(item["uri"])
        tpl_list = parsed.get("templates")
        if isinstance(tpl_list, list):
            for item in tpl_list:
                if isinstance(item, Mapping) and isinstance(item.get("uri_template"), str):
                    cache.templates.add(item["uri_template"])


def _validate_and_expand_rfc6570_scalar(
    template: str,
    arguments: Mapping[str, Any],
) -> str:
    if not template or any(ord(ch) < 32 or ord(ch) == 127 for ch in template):
        raise Problem(422, "invalid_resource_template")
    # Ensure no {var} placeholder appears inside scheme or authority
    scheme_sep = template.find("://")
    if scheme_sep <= 0:
        raise Problem(422, "invalid_resource_template")
    scheme_part = template[:scheme_sep]
    if "{" in scheme_part or "}" in scheme_part or scheme_part.lower() == "file":
        raise Problem(422, "invalid_resource_template")
    after_scheme = template[scheme_sep + 3 :]
    slash_idx = after_scheme.find("/")
    authority_part = after_scheme if slash_idx < 0 else after_scheme[:slash_idx]
    if "{" in authority_part or "}" in authority_part:
        raise Problem(422, "invalid_resource_template")

    # Reject unsupported RFC 6570 operators like {/var}, {+var}, {?var}, {#var}, {*var}
    stripped = _TEMPLATE_VAR_RE.sub("", template)
    if "{" in stripped or "}" in stripped:
        raise Problem(422, "invalid_resource_template")

    var_names = _TEMPLATE_VAR_RE.findall(template)
    if not var_names:
        raise Problem(422, "invalid_resource_template")

    def _replace(match: re.Match[str]) -> str:
        vname = match.group(1)
        if vname not in arguments or arguments[vname] is None:
            raise Problem(422, "invalid_resource_template_args")
        raw_val = arguments[vname]
        if isinstance(raw_val, bool) or not isinstance(raw_val, (str, int)):
            raise Problem(422, "invalid_resource_template_args")
        s_val = str(raw_val)
        if (
            not s_val
            or s_val in (".", "..")
            or ".." in s_val
            or not _SCALAR_VALUE_RE.fullmatch(s_val)
        ):
            raise Problem(422, "invalid_resource_template_args")
        return quote(s_val, safe="-._~")

    expanded = _TEMPLATE_VAR_RE.sub(_replace, template)
    parsed_exp = urlsplit(expanded)
    if (
        parsed_exp.scheme.lower() != scheme_part.lower()
        or parsed_exp.netloc != authority_part
        or parsed_exp.scheme.lower() == "file"
    ):
        raise Problem(422, "invalid_resource_template_args")
    return expanded


def _uri_matches_advertised_template(uri: str, templates: Collection[str]) -> bool:
    if not uri or any(ord(ch) < 32 or ord(ch) == 127 for ch in uri):
        return False
    parsed_u = urlsplit(uri)
    if not parsed_u.scheme or parsed_u.scheme.lower() == "file":
        return False
    if ".." in parsed_u.path.split("/"):
        return False
    for tpl in templates:
        scheme_sep = tpl.find("://")
        if scheme_sep <= 0:
            continue
        after_scheme = tpl[scheme_sep + 3 :]
        slash_idx = after_scheme.find("/")
        authority_part = after_scheme if slash_idx < 0 else after_scheme[:slash_idx]
        if "{" in tpl[:scheme_sep] or "{" in authority_part:
            continue
        stripped = _TEMPLATE_VAR_RE.sub("", tpl)
        if "{" in stripped or "}" in stripped:
            continue
        parts = _TEMPLATE_VAR_RE.split(tpl)
        # parts alternates literal, var_name, literal, ...
        regex_pieces: list[str] = ["^"]
        for idx, piece in enumerate(parts):
            if idx % 2 == 0:
                regex_pieces.append(re.escape(piece))
            else:
                regex_pieces.append(r"(?!\.\.?$)[A-Za-z0-9._~-]{1,256}")
        regex_pieces.append("$")
        if re.fullmatch("".join(regex_pieces), uri):
            return True
    return False


def _live_resource_server(store: Store, ws: str, server_id: str, grant_gen: int) -> Row:
    with store.connection() as db:
        row = db.execute(
            """SELECT s.*, o.issuer, o.scope,
                      r.active AS grant_active
               FROM mcp_servers s
               LEFT JOIN mcp_oauth_settings o ON o.server = s.id
               LEFT JOIN mcp_server_resources r
                      ON r.server = s.id AND r.identity_gen = %s
               WHERE s.ws = %s AND s.id = %s""",
            (grant_gen, ws, server_id),
        ).fetchone()
    if row is None or row["deleted"]:
        raise Problem(404, "mcp_server_removed")
    srv = dict(row)
    grant_active = bool(srv.pop("grant_active"))
    live_gen = int(srv.get("resource_identity_gen") or 1)
    if live_gen != grant_gen or not bool(srv.get("supports_resources")) or not grant_active:
        raise Problem(409, "mcp_server_changed")
    return srv


def extract_version_resource_grants(version_tools: Sequence[str]) -> dict[str, int]:
    """Return `{server_id: grant_identity_gen}` for all `builtin:mcp_resources:*` entries on a scope."""
    grants: dict[str, int] = {}
    for item in version_tools:
        parsed = parse_mcp_resource_grant(str(item))
        if parsed is not None:
            grants[parsed[0]] = parsed[1]
    return grants


def build_mcp_resource_tools(
    *,
    store: Store,
    run: Row,
    scope_name: str,
    version_tools: Sequence[str],
    catalog_map: Mapping[str, Row],
    budget: RunBudget,
) -> list[BaseTool]:
    granted_by_server = extract_version_resource_grants(version_tools)
    if not granted_by_server:
        return []

    server_names_by_id: dict[str, str] = {}
    for srv_id, gen in granted_by_server.items():
        gid = f"builtin:mcp_resources:{srv_id}:{gen}"
        entry = catalog_map.get(gid)
        if entry and entry.get("server_name"):
            server_names_by_id[srv_id] = str(entry["server_name"])

    caches: dict[tuple[str, int, str], _ScopedResourceCache] = {}
    cursor_seed = f"mcp_res:{run['task']}:{scope_name}"

    def _resolve_requested_server(server_arg: str | None) -> tuple[str, int]:
        cleaned = (server_arg or "").strip()
        if not cleaned:
            if len(granted_by_server) == 1:
                only_id = next(iter(granted_by_server))
                return only_id, granted_by_server[only_id]
            raise Problem(422, "missing_server")
        if cleaned in granted_by_server:
            return cleaned, granted_by_server[cleaned]
        by_name = [
            sid
            for sid, sname in server_names_by_id.items()
            if sname.lower() == cleaned.lower()
        ]
        if len(by_name) == 1:
            sid = by_name[0]
            return sid, granted_by_server[sid]
        raise Problem(403, "mcp_resource_server_not_authorized")

    async def _with_authorized_session(
        srv: Row,
        op_fn: Any,
    ) -> tuple[str, Any]:
        if budget.deadline - time.monotonic() <= 0:
            raise BusinessToolError("run_deadline")
        member = mcp_execution_member(run)
        pool_member = (
            "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
        )
        if run.get("declined_mcp_server") == srv["id"] or srv["id"] in run.get(
            "declined_mcp_servers", ()
        ):
            return pool_member, {"__declined__": True}

        async def _attempt() -> Any:
            snapshot = mcp.server_fingerprint(srv)
            if srv["auth"] == "anonymous":
                token, revision = None, "anonymous"
            elif srv["auth"] == "workspace_bearer":
                token, revision = mcp.shared_token_with_revision(srv)
            else:
                token, revision = await mcp.token_with_revision(
                    store, srv, member, expected=snapshot
                )
            try:
                async with mcp.execution_client(
                    store, run, srv, pool_member, revision, token
                ) as client:
                    return await op_fn(client)
            except Problem as exc:
                if exc.code == "mcp_connection_required":
                    if srv["auth"] == "workspace_bearer":
                        raise Problem(502, "mcp_shared_auth_failed", definite=True) from exc
                    await asyncio.to_thread(
                        mcp.invalidate, store, srv["id"], member, token=token
                    )
                raise

        try:
            res = await _attempt()
            return pool_member, res
        except Problem as exc:
            if exc.code != "mcp_connection_required":
                raise
            if run.get("mode") == "channel" and not await asyncio.to_thread(
                store.can_access_task, run["ws"], run["author"], run["task"]
            ):
                raise BusinessToolError("mcp_connection_required") from exc
            answer = interrupt(
                {
                    "text": f"Personal connection required: {srv['name']}",
                    "mcp_server": srv["id"],
                }
            )
            if answer != "Connection authorized":
                return pool_member, {"__declined__": True}
            live_after = await asyncio.to_thread(
                _live_resource_server,
                store,
                str(run["ws"]),
                str(srv["id"]),
                int(srv.get("resource_identity_gen") or 1),
            )
            res = await _attempt()
            del live_after
            return pool_member, res

    async def _error_tool_msg(
        tool_name: str,
        raw_args: Row,
        code: str,
        message: str,
        model_id: str | None,
        call_id: str,
        server_name: str | None = None,
    ) -> ToolMessage:
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            tool_name,
            raw_args,
            {"error": code},
            "failed",
            model_id,
            call_id,
            framework=False,
            server_name=server_name,
            remote_name=tool_name,
        ):
            raise BusinessToolError("superseded")
        return ToolMessage(
            content=json.dumps({"error": code, "message": message}, ensure_ascii=False),
            tool_call_id=call_id,
            name=tool_name,
            status="error",
        )

    list_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "server": {
                "type": "string",
                "description": "Authorized MCP server ID or name (optional when only one resource server is granted).",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque pagination cursor returned by a previous list_mcp_resources call in this scope.",
            },
        },
        "additionalProperties": False,
    }

    async def invoke_list_resources(
        runtime: ToolRuntime[None, Any],
        server: str | None = None,
        cursor: str | None = None,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if cursor is not None:
            raw_args["cursor"] = cursor

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            return await _error_tool_msg(
                "list_mcp_resources",
                raw_args,
                exc.code,
                f"Cannot access MCP resources ({exc.code}).",
                model_id,
                call_id,
                server_names_by_id.get(server or ""),
            )

        member = mcp_execution_member(run)
        principal = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
        offset = 0
        if cursor:
            try:
                offset = _decode_cursor(
                    cursor_seed,
                    cursor,
                    expected={
                        "op": "list_resources",
                        "task": str(run["task"]),
                        "scope": scope_name,
                        "server": srv_id,
                        "gen": grant_gen,
                        "principal": principal,
                    },
                )
            except Problem as exc:
                return await _error_tool_msg(
                    "list_mcp_resources",
                    raw_args,
                    exc.code,
                    "Invalid or stale pagination cursor.",
                    model_id,
                    call_id,
                    str(srv["name"]),
                )

        cache = caches.setdefault((srv_id, grant_gen, principal), _ScopedResourceCache())

        async def _fetch_all_resources(client: Any) -> list[dict[str, Any]]:
            collected: list[dict[str, Any]] = []
            rem_cur: str | None = None
            for _ in range(25):
                page = await client.list_resources(cursor=rem_cur)
                for r in page.resources:
                    u_str = str(r.uri)
                    collected.append(
                        {
                            "uri": u_str,
                            "name": str(r.name or u_str),
                            "description": str(r.description or ""),
                            "mime_type": str(r.mimeType or "text/plain"),
                        }
                    )
                rem_cur = page.nextCursor
                if not rem_cur or len(collected) >= 500:
                    break
            return collected

        try:
            if cache.resource_items is None:
                _, fetched = await _with_authorized_session(srv, _fetch_all_resources)
                if isinstance(fetched, Mapping) and fetched.get("__declined__"):
                    out_dec = {"status": "declined", "server": srv_id, "server_name": srv["name"]}
                    if not await asyncio.to_thread(
                        store.tool_call,
                        run,
                        "list_mcp_resources",
                        raw_args,
                        out_dec,
                        "completed",
                        model_id,
                        call_id,
                        framework=False,
                        server_name=str(srv["name"]),
                        remote_name="list_mcp_resources",
                    ):
                        raise BusinessToolError("superseded")
                    return json.dumps(out_dec, ensure_ascii=False)
                cache.resource_items = list(fetched)
                for item in cache.resource_items:
                    cache.uris.add(str(item["uri"]))
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "list_mcp_resources",
                    raw_args,
                    {"error": exc.code},
                    "failed",
                    model_id,
                    call_id,
                    framework=False,
                    server_name=str(srv["name"]),
                    remote_name="list_mcp_resources",
                )
                raise BusinessToolError(exc.code) from exc
            return await _error_tool_msg(
                "list_mcp_resources",
                raw_args,
                exc.code,
                f"MCP list_resources failed ({exc.code}).",
                model_id,
                call_id,
                str(srv["name"]),
            )

        all_items = cache.resource_items or []
        slice_page = all_items[offset : offset + MAX_RESOURCE_PAGE_SIZE]
        for item in slice_page:
            cache.uris.add(str(item["uri"]))
        next_cur: str | None = None
        if offset + MAX_RESOURCE_PAGE_SIZE < len(all_items):
            next_cur = _encode_cursor(
                cursor_seed,
                {
                    "op": "list_resources",
                    "task": str(run["task"]),
                    "scope": scope_name,
                    "server": srv_id,
                    "gen": grant_gen,
                    "principal": principal,
                    "offset": offset + MAX_RESOURCE_PAGE_SIZE,
                },
            )
        ptag = _principal_tag(str(run["task"]), scope_name, srv_id, grant_gen, principal)
        out = {
            "server": srv_id,
            "server_name": str(srv["name"]),
            "principal_tag": ptag,
            "total": len(all_items),
            "resources": slice_page,
            "next_cursor": next_cur,
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "list_mcp_resources",
            raw_args,
            out,
            "completed",
            model_id,
            call_id,
            framework=False,
            server_name=str(srv["name"]),
            remote_name="list_mcp_resources",
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    tpl_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "server": {
                "type": "string",
                "description": "Authorized MCP server ID or name (optional when only one resource server is granted).",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque pagination cursor returned by a previous list_mcp_resource_templates call.",
            },
        },
        "additionalProperties": False,
    }

    async def invoke_list_templates(
        runtime: ToolRuntime[None, Any],
        server: str | None = None,
        cursor: str | None = None,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if cursor is not None:
            raw_args["cursor"] = cursor

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            return await _error_tool_msg(
                "list_mcp_resource_templates",
                raw_args,
                exc.code,
                f"Cannot access MCP resource templates ({exc.code}).",
                model_id,
                call_id,
                server_names_by_id.get(server or ""),
            )

        member = mcp_execution_member(run)
        principal = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
        offset = 0
        if cursor:
            try:
                offset = _decode_cursor(
                    cursor_seed,
                    cursor,
                    expected={
                        "op": "list_templates",
                        "task": str(run["task"]),
                        "scope": scope_name,
                        "server": srv_id,
                        "gen": grant_gen,
                        "principal": principal,
                    },
                )
            except Problem as exc:
                return await _error_tool_msg(
                    "list_mcp_resource_templates",
                    raw_args,
                    exc.code,
                    "Invalid or stale pagination cursor.",
                    model_id,
                    call_id,
                    str(srv["name"]),
                )

        cache = caches.setdefault((srv_id, grant_gen, principal), _ScopedResourceCache())

        async def _fetch_all_templates(client: Any) -> list[dict[str, Any]]:
            collected: list[dict[str, Any]] = []
            rem_cur: str | None = None
            for _ in range(25):
                page = await client.list_resource_templates(cursor=rem_cur)
                for t in page.resourceTemplates:
                    ut = str(t.uriTemplate)
                    collected.append(
                        {
                            "uri_template": ut,
                            "name": str(t.name or ut),
                            "description": str(t.description or ""),
                            "mime_type": str(t.mimeType or "text/plain"),
                        }
                    )
                rem_cur = page.nextCursor
                if not rem_cur or len(collected) >= 500:
                    break
            return collected

        try:
            if cache.template_items is None:
                _, fetched = await _with_authorized_session(srv, _fetch_all_templates)
                if isinstance(fetched, Mapping) and fetched.get("__declined__"):
                    out_dec = {"status": "declined", "server": srv_id, "server_name": srv["name"]}
                    if not await asyncio.to_thread(
                        store.tool_call,
                        run,
                        "list_mcp_resource_templates",
                        raw_args,
                        out_dec,
                        "completed",
                        model_id,
                        call_id,
                        framework=False,
                        server_name=str(srv["name"]),
                        remote_name="list_mcp_resource_templates",
                    ):
                        raise BusinessToolError("superseded")
                    return json.dumps(out_dec, ensure_ascii=False)
                cache.template_items = list(fetched)
                for item in cache.template_items:
                    cache.templates.add(str(item["uri_template"]))
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "list_mcp_resource_templates",
                    raw_args,
                    {"error": exc.code},
                    "failed",
                    model_id,
                    call_id,
                    framework=False,
                    server_name=str(srv["name"]),
                    remote_name="list_mcp_resource_templates",
                )
                raise BusinessToolError(exc.code) from exc
            return await _error_tool_msg(
                "list_mcp_resource_templates",
                raw_args,
                exc.code,
                f"MCP list_resource_templates failed ({exc.code}).",
                model_id,
                call_id,
                str(srv["name"]),
            )

        all_tpls = cache.template_items or []
        slice_page = all_tpls[offset : offset + MAX_RESOURCE_PAGE_SIZE]
        for item in slice_page:
            cache.templates.add(str(item["uri_template"]))
        next_cur: str | None = None
        if offset + MAX_RESOURCE_PAGE_SIZE < len(all_tpls):
            next_cur = _encode_cursor(
                cursor_seed,
                {
                    "op": "list_templates",
                    "task": str(run["task"]),
                    "scope": scope_name,
                    "server": srv_id,
                    "gen": grant_gen,
                    "principal": principal,
                    "offset": offset + MAX_RESOURCE_PAGE_SIZE,
                },
            )
        ptag = _principal_tag(str(run["task"]), scope_name, srv_id, grant_gen, principal)
        out = {
            "server": srv_id,
            "server_name": str(srv["name"]),
            "principal_tag": ptag,
            "total": len(all_tpls),
            "templates": slice_page,
            "next_cursor": next_cur,
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "list_mcp_resource_templates",
            raw_args,
            out,
            "completed",
            model_id,
            call_id,
            framework=False,
            server_name=str(srv["name"]),
            remote_name="list_mcp_resource_templates",
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    read_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "server": {
                "type": "string",
                "description": "Authorized MCP server ID or name.",
            },
            "uri": {
                "type": "string",
                "description": "Concrete resource URI previously advertised by list_mcp_resources (or matching an advertised template).",
            },
            "template": {
                "type": "string",
                "description": "Optional advertised RFC 6570 URI template from list_mcp_resource_templates.",
            },
            "arguments": {
                "type": "object",
                "description": "Scalar variable values (string or integer) to expand `template`.",
            },
        },
        "additionalProperties": False,
    }

    async def invoke_read_resource(
        runtime: ToolRuntime[None, Any],
        server: str | None = None,
        uri: str | None = None,
        template: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if uri is not None:
            raw_args["uri"] = uri
        if template is not None:
            raw_args["template"] = template
        if arguments is not None:
            raw_args["arguments"] = arguments

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            return await _error_tool_msg(
                "read_mcp_resource",
                raw_args,
                exc.code,
                f"Cannot read MCP resource ({exc.code}).",
                model_id,
                call_id,
                server_names_by_id.get(server or ""),
            )

        member = mcp_execution_member(run)
        principal = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
        ptag = _principal_tag(str(run["task"]), scope_name, srv_id, grant_gen, principal)
        cache = caches.setdefault((srv_id, grant_gen, principal), _ScopedResourceCache())
        _hydrate_discovered_from_state(runtime.state, ptag, cache)

        target_uri = ""
        try:
            if template is not None:
                if template not in cache.templates:
                    raise Problem(403, "mcp_resource_not_listed")
                target_uri = _validate_and_expand_rfc6570_scalar(template, arguments or {})
            elif isinstance(uri, str) and uri.strip():
                candidate = uri.strip()
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
                    raise Problem(422, "invalid_resource_uri")
                parsed_c = urlsplit(candidate)
                if not parsed_c.scheme or parsed_c.scheme.lower() == "file":
                    raise Problem(403, "mcp_resource_not_listed")
                if candidate not in cache.uris and not _uri_matches_advertised_template(
                    candidate, cache.templates
                ):
                    raise Problem(403, "mcp_resource_not_listed")
                target_uri = candidate
            else:
                raise Problem(422, "missing_resource_uri")
        except Problem as exc:
            return await _error_tool_msg(
                "read_mcp_resource",
                raw_args,
                exc.code,
                f"Resource URI rejected before read ({exc.code}).",
                model_id,
                call_id,
                str(srv["name"]),
            )

        async def _read_remote(client: Any) -> Any:
            return await client.read_resource(AnyUrl(target_uri))

        try:
            _, read_res = await _with_authorized_session(srv, _read_remote)
            if isinstance(read_res, Mapping) and read_res.get("__declined__"):
                out_dec = {"status": "declined", "server": srv_id, "server_name": srv["name"]}
                if not await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "read_mcp_resource",
                    raw_args,
                    out_dec,
                    "completed",
                    model_id,
                    call_id,
                    framework=False,
                    server_name=str(srv["name"]),
                    remote_name="read_mcp_resource",
                ):
                    raise BusinessToolError("superseded")
                return json.dumps(out_dec, ensure_ascii=False)
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "read_mcp_resource",
                    raw_args,
                    {"error": exc.code},
                    "failed",
                    model_id,
                    call_id,
                    framework=False,
                    server_name=str(srv["name"]),
                    remote_name="read_mcp_resource",
                )
                raise BusinessToolError(exc.code) from exc
            return await _error_tool_msg(
                "read_mcp_resource",
                raw_args,
                exc.code,
                f"MCP read_resource failed ({exc.code}).",
                model_id,
                call_id,
                str(srv["name"]),
            )

        contents = getattr(read_res, "contents", ()) or ()
        text_parts: list[str] = []
        mime_type = "text/plain"
        resolved_uri = target_uri
        saw_blob = False
        for item in contents:
            if getattr(item, "mimeType", None):
                mime_type = str(item.mimeType)
            if getattr(item, "uri", None):
                resolved_uri = str(item.uri)
            txt = getattr(item, "text", None)
            if isinstance(txt, str):
                text_parts.append(txt)
            elif getattr(item, "blob", None) is not None:
                saw_blob = True

        if not text_parts and saw_blob:
            return await _error_tool_msg(
                "read_mcp_resource",
                raw_args,
                "mcp_resource_binary_not_supported",
                "Binary MCP resources are not supported; only text resources can be read.",
                model_id,
                call_id,
                str(srv["name"]),
            )

        combined = "\n".join(text_parts)
        encoded = combined.encode("utf-8")
        truncated = len(encoded) > MAX_RESOURCE_READ_BYTES
        bounded_text = (
            encoded[:MAX_RESOURCE_READ_BYTES].decode("utf-8", errors="ignore")
            if truncated
            else combined
        )
        out = {
            "server": srv_id,
            "server_name": str(srv["name"]),
            "uri": resolved_uri,
            "mime_type": mime_type,
            "text": bounded_text,
            "truncated": truncated,
            "size_bytes": len(bounded_text.encode("utf-8")),
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "read_mcp_resource",
            raw_args | {"uri": target_uri},
            out,
            "completed",
            model_id,
            call_id,
            framework=False,
            server_name=str(srv["name"]),
            remote_name="read_mcp_resource",
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    return [
        StructuredTool.from_function(
            coroutine=invoke_list_resources,
            name="list_mcp_resources",
            description="List paginated resources advertised by an authorized MCP server (up to 20 items per page).",
            args_schema=list_schema,
            infer_schema=False,
            metadata={"read_only": True},
        ),
        StructuredTool.from_function(
            coroutine=invoke_list_templates,
            name="list_mcp_resource_templates",
            description="List paginated RFC 6570 resource URI templates advertised by an authorized MCP server.",
            args_schema=tpl_schema,
            infer_schema=False,
            metadata={"read_only": True},
        ),
        StructuredTool.from_function(
            coroutine=invoke_read_resource,
            name="read_mcp_resource",
            description="Read bounded text (up to 64 KiB) from an advertised URI or expanded scalar template on an authorized MCP server.",
            args_schema=read_schema,
            infer_schema=False,
            metadata={"read_only": True},
        ),
    ]
