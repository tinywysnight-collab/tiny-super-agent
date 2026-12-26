"""Endpoint-identity-bound MCP resource tools (`list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`)."""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import AnyUrl
from uritemplate import URITemplate

from . import mcp_connections as mcp
from .cursor import decode_cursor as _decode_cursor
from .cursor import encode_cursor as _encode_cursor
from .deep_model import BusinessToolError, RunBudget
from .general_tools import parse_mcp_resource_grant
from .store import Problem, Row, Store, mcp_execution_member
from .tool_lifecycle import (
    ToolProblem,
    locate_owning_ai_id,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)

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

_SCALAR_VALUE_RE = re.compile(r"^[A-Za-z0-9._~-]{1,256}$")
_VALID_RFC6570_OPERATORS: frozenset[str] = frozenset({"", "+", "#", ".", "/", ";", "?", "&"})
_VALID_VARNAME_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$")


@dataclass
class _ScopedResourceCache:
    uris: set[str] = field(default_factory=set)
    templates: set[str] = field(default_factory=set)
    resource_items: list[dict[str, Any]] | None = None
    template_items: list[dict[str, Any]] | None = None


def _principal_tag(
    task_id: str,
    scope_name: str,
    server_id: str,
    identity_gen: int,
    principal: str,
) -> str:
    raw = f"{task_id}:{scope_name}:{server_id}:{identity_gen}:{principal}".encode()
    return hashlib.sha256(raw).hexdigest()[:16]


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


def _validate_scalar_template_value(raw_val: Any) -> str:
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
    return s_val


def _parse_safe_rfc6570_template(template: str) -> tuple[URITemplate, str, str]:
    if not template or any(ord(ch) < 32 or ord(ch) == 127 for ch in template):
        raise Problem(422, "invalid_resource_template")
    scheme_sep = template.find("://")
    if scheme_sep <= 0:
        raise Problem(422, "invalid_resource_template")
    scheme_part = template[:scheme_sep]
    if "{" in scheme_part or "}" in scheme_part or scheme_part.lower() == "file":
        raise Problem(422, "invalid_resource_template")
    after_scheme = template[scheme_sep + 3 :]
    boundary_candidates = [
        idx for idx in (after_scheme.find("/"), after_scheme.find("?"), after_scheme.find("#")) if idx >= 0
    ]
    cut_idx = min(boundary_candidates) if boundary_candidates else -1
    authority_part = after_scheme if cut_idx < 0 else after_scheme[:cut_idx]
    if "{" in authority_part or "}" in authority_part:
        raise Problem(422, "invalid_resource_template")

    tpl_obj = URITemplate(template)
    if not tpl_obj.variables:
        raise Problem(422, "invalid_resource_template")
    remainder = template
    for var in tpl_obj.variables:
        token = "{" + var.original + "}"
        op_val = str(var.operator.value)
        if (
            op_val not in _VALID_RFC6570_OPERATORS
            or not var.variable_names
            or any(not _VALID_VARNAME_RE.fullmatch(vn) for vn in var.variable_names)
            or any(t.get("explode") or t.get("prefix") for _, t in var.variables)
        ):
            raise Problem(422, "invalid_resource_template")
        remainder = remainder.replace(token, "", 1)
    if "{" in remainder or "}" in remainder:
        raise Problem(422, "invalid_resource_template")
    return tpl_obj, scheme_part, authority_part


def _validate_and_expand_rfc6570_scalar(
    template: str,
    arguments: Mapping[str, Any],
) -> str:
    tpl_obj, scheme_part, authority_part = _parse_safe_rfc6570_template(template)
    known_names = set(tpl_obj.variable_names)
    if any(k not in known_names for k in arguments):
        raise Problem(422, "invalid_resource_template_args")

    clean_args: dict[str, Any] = {}
    for var in tpl_obj.variables:
        is_optional_query = str(var.operator.value) in ("?", "&", "#")
        for vname in var.variable_names:
            if vname not in arguments or arguments[vname] is None:
                if is_optional_query:
                    continue
                raise Problem(422, "invalid_resource_template_args")
            clean_args[vname] = _validate_scalar_template_value(arguments[vname])

    expanded = tpl_obj.expand(clean_args)
    parsed_exp = urlsplit(expanded)
    if (
        parsed_exp.scheme.lower() != scheme_part.lower()
        or parsed_exp.netloc != authority_part
        or parsed_exp.scheme.lower() == "file"
        or ".." in parsed_exp.path.split("/")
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
    uri_base = urlunsplit((parsed_u.scheme, parsed_u.netloc, parsed_u.path, "", ""))
    query_pairs = parse_qsl(parsed_u.query, keep_blank_values=True, strict_parsing=False)
    if parsed_u.query and not query_pairs:
        return False

    for tpl in templates:
        try:
            tpl_obj, scheme_part, authority_part = _parse_safe_rfc6570_template(tpl)
        except Problem:
            continue
        if parsed_u.scheme.lower() != scheme_part.lower() or parsed_u.netloc != authority_part:
            continue

        # Build anchored regex over non-query expressions and extract candidate scalar values
        path_tpl = tpl
        query_vars: set[str] = set()
        for var in tpl_obj.variables:
            if str(var.operator.value) in ("?", "&"):
                path_tpl = path_tpl.replace("{" + var.original + "}", "", 1)
                query_vars.update(var.variable_names)

        cursor_pos = 0
        regex_pieces: list[str] = ["^"]
        seen_groups: set[str] = set()
        for var in tpl_obj.variables:
            op_val = str(var.operator.value)
            if op_val in ("?", "&"):
                continue
            token = "{" + var.original + "}"
            idx = path_tpl.find(token, cursor_pos)
            if idx < 0:
                break
            regex_pieces.append(re.escape(path_tpl[cursor_pos:idx]))
            cursor_pos = idx + len(token)
            if op_val == "/" and len(var.variable_names) == 1:
                vn = var.variable_names[0]
                grp = f"(?P<{vn}>(?!\\.\\.?$)[A-Za-z0-9._~-]{{1,256}})" if vn not in seen_groups else f"(?P={vn})"
                seen_groups.add(vn)
                regex_pieces.append(f"(?:/{grp})?")
            elif len(var.variable_names) == 1 and op_val in ("", "+", ".", ";", "#"):
                vn = var.variable_names[0]
                prefix = {"": "", "+": "", ".": r"\.", ";": f";{re.escape(vn)}=", "#": "#"}[op_val]
                grp = f"(?P<{vn}>(?!\\.\\.?$)[A-Za-z0-9._~-]{{1,256}})" if vn not in seen_groups else f"(?P={vn})"
                seen_groups.add(vn)
                regex_pieces.append(f"{prefix}{grp}")
            else:
                regex_pieces = []
                break
        if not regex_pieces:
            continue
        regex_pieces.append(re.escape(path_tpl[cursor_pos:]))
        regex_pieces.append("$")
        target_for_path = uri if "#" in path_tpl else uri_base
        m = re.fullmatch("".join(regex_pieces), target_for_path)
        if m is None:
            continue
        candidate_args: dict[str, str] = {
            k: v for k, v in m.groupdict().items() if isinstance(v, str) and v
        }
        valid_q = True
        for qk, qv in query_pairs:
            if qk not in query_vars or qk in candidate_args:
                valid_q = False
                break
            candidate_args[qk] = qv
        if not valid_q:
            continue
        try:
            if _validate_and_expand_rfc6570_scalar(tpl, candidate_args) == uri:
                return True
        except Problem:
            continue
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
    is_child: bool = False,
) -> list[BaseTool]:
    eff_scope = "sub:general-purpose" if (is_child and scope_name == "main") else scope_name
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
    cursor_seed = f"mcp_res:{run['task']}:{eff_scope}"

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
                if bool(run.get("is_eval")):
                    raise Problem(403, "mcp_personal_execution_required", definite=True)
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
            def _revoked_channel_member() -> bool:
                eff_member = str(mcp_execution_member(run) or run.get("author") or "")
                with store.connection() as db:
                    if run.get("mode") != "channel" and store._channel_thread_repo(db, str(run["task"])) is None:
                        return False
                    return not store.can_access_task(run["ws"], eff_member, run["task"], db=db)

            if await asyncio.to_thread(_revoked_channel_member):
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

    async def _fail_fatal_shared(
        tool_name: str,
        raw_args: Row,
        code: str,
        model_id: str | None,
        call_id: str,
        server_name: str,
        exc: Problem,
    ) -> None:
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            tool_name,
            raw_args,
            {"error": code},
            "failed",
            model_id,
            call_id or None,
            framework=False,
            server_name=server_name,
            remote_name=tool_name,
        ):
            raise BusinessToolError("superseded") from exc
        set_tool_receipt_meta(already_receipted=True)
        raise BusinessToolError(code) from exc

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
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if cursor is not None:
            raw_args["cursor"] = cursor
        set_tool_receipt_meta(
            args=raw_args,
            server_name=server_names_by_id.get(server or ""),
            remote_name="list_mcp_resources",
        )
        if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
            run.get("eval_tool_interceptor")
        ):
            rec_ok, rec_payload = run["eval_tool_interceptor"]("list_mcp_resources", None, raw_args)
            if not rec_ok:
                raise ToolProblem(
                    str(rec_payload),
                    f"Recorded MCP resource fixture not found ({rec_payload}).",
                    server_name=server_names_by_id.get(server or ""),
                    remote_name="list_mcp_resources",
                )
            set_tool_receipt_meta(result=rec_payload)
            return (
                rec_payload
                if isinstance(rec_payload, str)
                else json.dumps(rec_payload, ensure_ascii=False)
            )

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            raise ToolProblem(
                exc.code,
                f"Cannot access MCP resources ({exc.code}).",
                server_name=server_names_by_id.get(server or ""),
                remote_name="list_mcp_resources",
            ) from exc

        srv_name = str(srv["name"])
        set_tool_receipt_meta(server_name=srv_name)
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
                        "scope": eff_scope,
                        "server": srv_id,
                        "gen": grant_gen,
                        "principal": principal,
                    },
                )
            except Problem as exc:
                raise ToolProblem(
                    exc.code,
                    "Invalid or stale pagination cursor.",
                    server_name=srv_name,
                    remote_name="list_mcp_resources",
                ) from exc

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
                    set_tool_receipt_meta(result=out_dec)
                    return json.dumps(out_dec, ensure_ascii=False)
                cache.resource_items = list(fetched)
                for item in cache.resource_items:
                    cache.uris.add(str(item["uri"]))
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await _fail_fatal_shared(
                    "list_mcp_resources", raw_args, exc.code, model_id, call_id, srv_name, exc
                )
            raise ToolProblem(
                exc.code,
                f"MCP list_resources failed ({exc.code}).",
                server_name=srv_name,
                remote_name="list_mcp_resources",
            ) from exc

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
                    "scope": eff_scope,
                    "server": srv_id,
                    "gen": grant_gen,
                    "principal": principal,
                    "offset": offset + MAX_RESOURCE_PAGE_SIZE,
                },
            )
        ptag = _principal_tag(str(run["task"]), eff_scope, srv_id, grant_gen, principal)
        out = {
            "server": srv_id,
            "server_name": srv_name,
            "principal_tag": ptag,
            "total": len(all_items),
            "resources": slice_page,
            "next_cursor": next_cur,
        }
        set_tool_receipt_meta(result=out)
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
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if cursor is not None:
            raw_args["cursor"] = cursor
        set_tool_receipt_meta(
            args=raw_args,
            server_name=server_names_by_id.get(server or ""),
            remote_name="list_mcp_resource_templates",
        )

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            raise ToolProblem(
                exc.code,
                f"Cannot access MCP resource templates ({exc.code}).",
                server_name=server_names_by_id.get(server or ""),
                remote_name="list_mcp_resource_templates",
            ) from exc

        srv_name = str(srv["name"])
        set_tool_receipt_meta(server_name=srv_name)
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
                        "scope": eff_scope,
                        "server": srv_id,
                        "gen": grant_gen,
                        "principal": principal,
                    },
                )
            except Problem as exc:
                raise ToolProblem(
                    exc.code,
                    "Invalid or stale pagination cursor.",
                    server_name=srv_name,
                    remote_name="list_mcp_resource_templates",
                ) from exc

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
            if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
                run.get("eval_tool_interceptor")
            ):
                rec_ok, rec_payload = run["eval_tool_interceptor"](
                    "list_mcp_resource_templates", None, raw_args
                )
                if not rec_ok:
                    raise ToolProblem(
                        str(rec_payload),
                        f"Recorded MCP template fixture not found ({rec_payload}).",
                        server_name=srv_name,
                        remote_name="list_mcp_resource_templates",
                    )
                set_tool_receipt_meta(result=rec_payload)
                return (
                    rec_payload
                    if isinstance(rec_payload, str)
                    else json.dumps(rec_payload, ensure_ascii=False)
                )
            if cache.template_items is None:
                _, fetched = await _with_authorized_session(srv, _fetch_all_templates)
                if isinstance(fetched, Mapping) and fetched.get("__declined__"):
                    out_dec = {"status": "declined", "server": srv_id, "server_name": srv["name"]}
                    set_tool_receipt_meta(result=out_dec)
                    return json.dumps(out_dec, ensure_ascii=False)
                cache.template_items = list(fetched)
                for item in cache.template_items:
                    cache.templates.add(str(item["uri_template"]))
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await _fail_fatal_shared(
                    "list_mcp_resource_templates",
                    raw_args,
                    exc.code,
                    model_id,
                    call_id,
                    srv_name,
                    exc,
                )
            raise ToolProblem(
                exc.code,
                f"MCP list_resource_templates failed ({exc.code}).",
                server_name=srv_name,
                remote_name="list_mcp_resource_templates",
            ) from exc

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
                    "scope": eff_scope,
                    "server": srv_id,
                    "gen": grant_gen,
                    "principal": principal,
                    "offset": offset + MAX_RESOURCE_PAGE_SIZE,
                },
            )
        ptag = _principal_tag(str(run["task"]), eff_scope, srv_id, grant_gen, principal)
        out = {
            "server": srv_id,
            "server_name": srv_name,
            "principal_tag": ptag,
            "total": len(all_tpls),
            "templates": slice_page,
            "next_cursor": next_cur,
        }
        set_tool_receipt_meta(result=out)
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
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args: dict[str, Any] = {}
        if server is not None:
            raw_args["server"] = server
        if uri is not None:
            raw_args["uri"] = uri
        if template is not None:
            raw_args["template"] = template
        if arguments is not None:
            raw_args["arguments"] = arguments
        set_tool_receipt_meta(
            args=raw_args,
            server_name=server_names_by_id.get(server or ""),
            remote_name="read_mcp_resource",
        )
        if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
            run.get("eval_tool_interceptor")
        ):
            rec_ok, rec_payload = run["eval_tool_interceptor"]("read_mcp_resource", None, raw_args)
            if not rec_ok:
                raise ToolProblem(
                    str(rec_payload),
                    f"Recorded MCP resource read fixture not found ({rec_payload}).",
                    server_name=server_names_by_id.get(server or ""),
                    remote_name="read_mcp_resource",
                )
            set_tool_receipt_meta(result=rec_payload)
            return (
                rec_payload
                if isinstance(rec_payload, str)
                else json.dumps(rec_payload, ensure_ascii=False)
            )

        try:
            srv_id, grant_gen = _resolve_requested_server(server)
            srv = await asyncio.to_thread(
                _live_resource_server, store, str(run["ws"]), srv_id, grant_gen
            )
        except Problem as exc:
            raise ToolProblem(
                exc.code,
                f"Cannot read MCP resource ({exc.code}).",
                server_name=server_names_by_id.get(server or ""),
                remote_name="read_mcp_resource",
            ) from exc

        srv_name = str(srv["name"])
        set_tool_receipt_meta(server_name=srv_name)
        member = mcp_execution_member(run)
        principal = "__workspace__" if srv["auth"] in ("anonymous", "workspace_bearer") else member
        ptag = _principal_tag(str(run["task"]), eff_scope, srv_id, grant_gen, principal)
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
            raise ToolProblem(
                exc.code,
                f"Resource URI rejected before read ({exc.code}).",
                server_name=srv_name,
                remote_name="read_mcp_resource",
            ) from exc

        async def _read_remote(client: Any) -> Any:
            return await client.read_resource(AnyUrl(target_uri))

        try:
            _, read_res = await _with_authorized_session(srv, _read_remote)
            if isinstance(read_res, Mapping) and read_res.get("__declined__"):
                out_dec = {"status": "declined", "server": srv_id, "server_name": srv["name"]}
                set_tool_receipt_meta(result=out_dec)
                return json.dumps(out_dec, ensure_ascii=False)
        except Problem as exc:
            if exc.code in _FATAL_SHARED_CODES:
                await _fail_fatal_shared(
                    "read_mcp_resource", raw_args, exc.code, model_id, call_id, srv_name, exc
                )
            raise ToolProblem(
                exc.code,
                f"MCP read_resource failed ({exc.code}).",
                server_name=srv_name,
                remote_name="read_mcp_resource",
            ) from exc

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
            raise ToolProblem(
                "mcp_resource_binary_not_supported",
                "Binary MCP resources are not supported; only text resources can be read.",
                server_name=srv_name,
                remote_name="read_mcp_resource",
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
            "server_name": srv_name,
            "uri": resolved_uri,
            "mime_type": mime_type,
            "text": bounded_text,
            "truncated": truncated,
            "size_bytes": len(bounded_text.encode("utf-8")),
        }
        set_tool_receipt_meta(args=raw_args | {"uri": target_uri}, result=out)
        return json.dumps(out, ensure_ascii=False)

    return [
        StructuredTool.from_function(
            coroutine=wrap_standalone_lifecycle(
                store=store,
                run=run,
                tool_name="list_mcp_resources",
                framework=False,
                fn=invoke_list_resources,
            ),
            name="list_mcp_resources",
            description="List paginated resources advertised by an authorized MCP server (up to 20 items per page).",
            args_schema=list_schema,
            infer_schema=False,
            metadata={"read_only": True, "framework": False, "remote_name": "list_mcp_resources"},
        ),
        StructuredTool.from_function(
            coroutine=wrap_standalone_lifecycle(
                store=store,
                run=run,
                tool_name="list_mcp_resource_templates",
                framework=False,
                fn=invoke_list_templates,
            ),
            name="list_mcp_resource_templates",
            description="List paginated RFC 6570 resource URI templates advertised by an authorized MCP server.",
            args_schema=tpl_schema,
            infer_schema=False,
            metadata={
                "read_only": True,
                "framework": False,
                "remote_name": "list_mcp_resource_templates",
            },
        ),
        StructuredTool.from_function(
            coroutine=wrap_standalone_lifecycle(
                store=store,
                run=run,
                tool_name="read_mcp_resource",
                framework=False,
                fn=invoke_read_resource,
            ),
            name="read_mcp_resource",
            description="Read bounded text (up to 64 KiB) from an advertised URI or expanded scalar template on an authorized MCP server.",
            args_schema=read_schema,
            infer_schema=False,
            metadata={"read_only": True, "framework": False, "remote_name": "read_mcp_resource"},
        ),
    ]
