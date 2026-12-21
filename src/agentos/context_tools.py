"""Context discovery, plan/history inspection, manual compaction, progress updates, bounded sleep, and confirmed thread rename."""

import asyncio
import base64
import contextvars
import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from deepagents.middleware.skills import disclosed_skill_tool_names
from deepagents.middleware.summarization import (
    SUMMARIZATION_EVENT_KEY,
    SummarizationToolMiddleware,
)
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.errors import GraphBubbleUp
from langgraph.types import Command, interrupt

from .db import TxConn
from .deep_model import BusinessToolError, RunBudget, wire_tokens
from .general_tools import (
    MCP_RESOURCE_GRANT_PREFIX,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    external_wire_name,
    parse_mcp_resource_grant,
)
from .skill_backend import operation_slug
from .store import Problem, Row, Store, _load_message_attachments_map

MAX_SEARCH_PAGE_SIZE = 20
MAX_HISTORY_EXCERPT_CHARS = 240
MAX_PROGRESS_UPDATE_CHARS = 1000
MAX_SLEEP_CALL_SECONDS = 5
MAX_SLEEP_RUN_SECONDS = 15
MAX_THREAD_TITLE_CHARS = 120

_ACTIVE_PARENT_TASK_CALL: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "agentos_active_parent_task_call",
    default=None,
)


@contextmanager
def bind_parent_task_call(parent_model_turn: str, parent_call_id: str) -> Iterator[None]:
    token = _ACTIVE_PARENT_TASK_CALL.set((parent_model_turn, parent_call_id))
    try:
        yield
    finally:
        _ACTIVE_PARENT_TASK_CALL.reset(token)


def current_parent_task_call() -> tuple[str, str] | None:
    return _ACTIVE_PARENT_TASK_CALL.get()


SYSTEM_TOOL_DESCRIPTIONS: dict[str, str] = {
    "ls": "List files and folders visible in this conversation.",
    "read_file": "Read a thread file, attachment or selected skill. Images and PDFs need a compatible model.",
    "write_file": "Create a virtual text file. Replacing an existing file also requires Edit.",
    "edit_file": "Replace matching text in an existing writable thread file.",
    "delete": "Remove a writable file or directory and its contents from this conversation.",
    "glob": "Find files by name or path pattern, such as **/*.csv.",
    "grep": "Find literal text inside readable virtual files.",
    "task": "Run the built-in general-purpose helper with the permitted tools and shared budget.",
    "write_todos": "Create or update this Agent's task checklist.",
    "ask_user": "Ask a required question and pause until a member answers.",
    "web_search": "Send a public search query for source excerpts, current weather or local time.",
    "web_fetch": "Open one public link and read its text without signing in.",
    "apply_patch": "Change several thread files together. Each edit needs its matching file permission.",
    "export_file": "Share a downloadable copy of a permitted file with this thread's members.",
    "current_time": "Read the current time in UTC or a named time zone without network access.",
    "tool_search": "Find permitted tools, plugins, skills and delegates for this Agent.",
    "context_info": "Check the active model, accessible folders, delegates and remaining budget.",
    "read_todos": "Review progress on this Agent's checklist.",
    "compact_conversation": "Summarize older context using model budget. The visible conversation stays intact.",
    "search_history": "Search published messages in this thread only.",
    "send_update": "Post progress or an optional question here while work continues.",
    "sleep": "Wait up to five seconds while the current run's time limit continues.",
    "rename_thread": "Change this conversation's title after its creator confirms.",
}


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


def _encode_scoped_cursor(secret_seed: str, payload: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{b64}.{sig}"


def _decode_scoped_cursor(
    secret_seed: str,
    cursor: str,
    *,
    expected_fields: Mapping[str, Any],
) -> int:
    if not isinstance(cursor, str) or "." not in cursor or len(cursor) > 512:
        raise Problem(422, "invalid_cursor")
    b64_part, sig_part = cursor.rsplit(".", 1)
    pad = "=" * ((4 - (len(b64_part) % 4)) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64_part + pad).encode("ascii"))
        expected_sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
        if not hmac.compare_digest(sig_part, expected_sig):
            raise Problem(422, "invalid_cursor")
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise Problem(422, "invalid_cursor") from exc
    if not isinstance(parsed, Mapping):
        raise Problem(422, "invalid_cursor")
    for k, exp_v in expected_fields.items():
        if parsed.get(k) != exp_v:
            raise Problem(422, "invalid_cursor")
    offset = parsed.get("offset")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise Problem(422, "invalid_cursor")
    return offset


def build_tool_search_tool(
    *,
    store: Store,
    run: Row,
    scope_name: str,
    allowed_system_tools: Collection[str],
    enabled_external_tools: Sequence[str],
    plugins: Mapping[str, Row],
    bound_skills: Sequence[Row],
    delegates: Sequence[Mapping[str, Any]],
    lazy_mcp_active: bool,
    mention_agent_enabled: bool = False,
) -> BaseTool:
    sys_set = frozenset(allowed_system_tools)
    read_ok = "read_file" in sys_set
    task_ok = "task" in sys_set
    cursor_seed = f"tool_search:{run['task']}:{scope_name}"

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Optional substring filter over authorized names, sources and descriptions. Empty lists all.",
            },
            "kind": {
                "type": "string",
                "enum": [
                    "all",
                    "system",
                    "mcp",
                    "mcp_resource",
                    "plugin",
                    "skill",
                    "delegate",
                ],
                "description": "Optional category filter.",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque pagination cursor returned by a previous tool_search call in this scope.",
            },
        },
        "additionalProperties": False,
    }

    async def invoke_tool_search(
        runtime: ToolRuntime[None, Any],
        query: str = "",
        kind: str | None = None,
        cursor: str | None = None,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args: dict[str, Any] = {"query": query}
        if kind is not None:
            raw_args["kind"] = kind
        if cursor is not None:
            raw_args["cursor"] = cursor

        if not isinstance(query, str) or len(query) > 256:
            err = {"error": "invalid_query"}
            await asyncio.to_thread(
                store.tool_call,
                run,
                "tool_search",
                raw_args,
                err,
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {"error": "invalid_query", "message": "query must be a string up to 256 chars."},
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="tool_search",
                status="error",
            )

        norm_q = query.strip().lower()
        norm_kind = (kind or "all").strip().lower()
        if norm_kind not in {
            "all",
            "system",
            "mcp",
            "mcp_resource",
            "plugin",
            "skill",
            "delegate",
        }:
            err = {"error": "invalid_kind"}
            await asyncio.to_thread(
                store.tool_call,
                run,
                "tool_search",
                raw_args,
                err,
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps({"error": "invalid_kind"}, ensure_ascii=False),
                tool_call_id=call_id,
                name="tool_search",
                status="error",
            )

        offset = 0
        if cursor:
            try:
                offset = _decode_scoped_cursor(
                    cursor_seed,
                    cursor,
                    expected_fields={
                        "task": str(run["task"]),
                        "scope": scope_name,
                        "q": norm_q,
                        "kind": norm_kind,
                    },
                )
            except Problem as exc:
                await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "tool_search",
                    raw_args,
                    {"error": exc.code},
                    "failed",
                    model_id,
                    call_id,
                    framework=True,
                )
                return ToolMessage(
                    content=json.dumps(
                        {"error": exc.code, "message": "Invalid or foreign pagination cursor."},
                        ensure_ascii=False,
                    ),
                    tool_call_id=call_id,
                    name="tool_search",
                    status="error",
                )

        disclosed_wires = (
            set(disclosed_skill_tool_names(runtime.state))
            if isinstance(runtime.state, Mapping)
            else set()
        )
        entries: list[tuple[int, str, dict[str, Any]]] = []

        # 1. System tools
        for sname in SYSTEM_TOOL_NAMES:
            if sname not in sys_set:
                continue
            smeta = SYSTEM_TOOL_DEFINITIONS[sname]
            sdesc = SYSTEM_TOOL_DESCRIPTIONS.get(sname, sname)
            entries.append(
                (
                    1,
                    sname,
                    {
                        "id": sname,
                        "name": sname,
                        "wire_name": sname,
                        "kind": "system",
                        "source": smeta["source"],
                        "description": sdesc,
                        "read_only": bool(smeta["read_only"]),
                        "callable_now": True,
                        "discovery_path": None,
                    },
                )
            )
        if mention_agent_enabled and scope_name == "main" and sys_set:
            entries.append(
                (
                    1,
                    "mention_agent",
                    {
                        "id": "mention_agent",
                        "name": "mention_agent",
                        "wire_name": "mention_agent",
                        "kind": "system",
                        "source": "AgentOS",
                        "description": (
                            "Hand off or request peer input from one or more active participating "
                            "Agents after completion, or use wait=true for ordered results before continuing "
                            "(sequential or parallel), bounded by max_hops."
                        ),
                        "read_only": False,
                        "callable_now": True,
                        "discovery_path": None,
                    },
                )
            )

        # 2–4. External MCP tools, MCP resource grants, and plugin wheels
        for ext_id in enabled_external_tools:
            if ext_id.startswith(MCP_RESOURCE_GRANT_PREFIX):
                pdef = plugins.get(ext_id, {})
                parsed_g = parse_mcp_resource_grant(ext_id)
                srv_id = parsed_g[0] if parsed_g else str(pdef.get("server") or ext_id)
                srv_name = str(pdef.get("server_name") or srv_id)
                auth_mode = str(pdef.get("auth") or "none")
                rdesc = str(
                    pdef.get("description")
                    or f"List resources, list URI templates and read authorized text resources from MCP server {srv_name}."
                )
                entries.append(
                    (
                        3,
                        ext_id,
                        {
                            "id": ext_id,
                            "name": f"{srv_name} resources",
                            "wire_names": [
                                "list_mcp_resources",
                                "list_mcp_resource_templates",
                                "read_mcp_resource",
                            ],
                            "kind": "mcp_resource",
                            "source": f"MCP ({srv_name}, auth={auth_mode})",
                            "server_id": srv_id,
                            "description": rdesc,
                            "read_only": True,
                            "callable_now": True,
                            "discovery_path": None,
                        },
                    )
                )
                continue

            pdef_opt = plugins.get(ext_id)
            if pdef_opt is None:
                continue
            pdef = pdef_opt
            wname = external_wire_name(ext_id)
            if "server" in pdef:
                srv_name = str(pdef.get("server_name") or pdef["server"])
                op_name = str(pdef.get("remote_name") or pdef.get("name") or ext_id)
                disc_path = (
                    f"/mcp-tools/{scope_name}/{operation_slug(wname)}/SKILL.md"
                    if (lazy_mcp_active and read_ok)
                    else None
                )
                is_ready = (not lazy_mcp_active) or (not read_ok) or (wname in disclosed_wires)
                entries.append(
                    (
                        2,
                        ext_id,
                        {
                            "id": ext_id,
                            "name": op_name,
                            "wire_name": wname,
                            "kind": "mcp",
                            "source": f"MCP ({srv_name})",
                            "description": str(pdef.get("description") or ""),
                            "read_only": bool(pdef.get("read_only", False)),
                            "callable_now": is_ready,
                            "discovery_path": disc_path,
                        },
                    )
                )
            else:
                pkg = str(pdef.get("package") or "plugin")
                ver = str(pdef.get("version") or "")
                src_label = f"Plugin ({pkg} {ver})".strip() if ver else f"Plugin ({pkg})"
                entries.append(
                    (
                        4,
                        ext_id,
                        {
                            "id": ext_id,
                            "name": str(pdef.get("name") or ext_id),
                            "wire_name": wname,
                            "kind": "plugin",
                            "source": src_label,
                            "description": str(pdef.get("description") or ""),
                            "read_only": bool(pdef.get("read_only", False)),
                            "callable_now": True,
                            "discovery_path": None,
                        },
                    )
                )

        # 5. Bound skills (only when read_file is enabled in this scope)
        if read_ok:
            for sk in bound_skills:
                sk_name = str(sk["name"])
                sk_ver = int(sk.get("version") or 1)
                entries.append(
                    (
                        5,
                        sk_name,
                        {
                            "id": f"skill:{sk_name}",
                            "name": sk_name,
                            "version": sk_ver,
                            "kind": "skill",
                            "source": f"Skill ({sk_name} v{sk_ver})",
                            "description": str(sk.get("description") or ""),
                            "callable_now": False,
                            "discovery_path": f"/skills/{scope_name}/{sk_name}/SKILL.md",
                        },
                    )
                )

        # 6. Reachable delegates (only when task is enabled in this scope)
        if task_ok:
            for dlg in delegates:
                sub_t = str(dlg["subagent_type"])
                entries.append(
                    (
                        6,
                        sub_t,
                        {
                            "id": f"delegate:{sub_t}",
                            "name": str(dlg["name"]),
                            "subagent_type": sub_t,
                            "kind": "delegate",
                            "source": "Workspace Delegate",
                            "model": str(dlg["model"]),
                            "description": str(dlg.get("description") or ""),
                            "callable_now": True,
                            "discovery_path": None,
                        },
                    )
                )

        entries.sort(key=lambda item: (item[0], item[1]))
        matched: list[dict[str, Any]] = []
        for _ord, _key, record_obj in entries:
            if norm_kind != "all" and record_obj["kind"] != norm_kind:
                continue
            if norm_q:
                haystack = " ".join(
                    str(record_obj.get(fld) or "")
                    for fld in ("id", "name", "wire_name", "subagent_type", "source", "description")
                ).lower()
                if norm_q not in haystack:
                    continue
            matched.append(record_obj)

        total = len(matched)
        page = matched[offset : offset + MAX_SEARCH_PAGE_SIZE]
        next_cur: str | None = None
        if offset + MAX_SEARCH_PAGE_SIZE < total:
            next_cur = _encode_scoped_cursor(
                cursor_seed,
                {
                    "task": str(run["task"]),
                    "scope": scope_name,
                    "q": norm_q,
                    "kind": norm_kind,
                    "offset": offset + MAX_SEARCH_PAGE_SIZE,
                },
            )
        out = {
            "scope": scope_name,
            "total": total,
            "items": page,
            "next_cursor": next_cur,
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "tool_search",
            raw_args,
            {"total": total, "returned": len(page), "has_next": next_cur is not None},
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_tool_search,
        name="tool_search",
        description=SYSTEM_TOOL_DESCRIPTIONS["tool_search"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def build_context_info_tool(
    *,
    store: Store,
    run: Row,
    scope_name: str,
    agent_id: str,
    agent_name: str,
    agent_version: int,
    is_child: bool,
    model_name: str,
    connection_name: str | None,
    model_inherited: bool,
    context_window: int,
    input_media: Sequence[str],
    virtual_roots: Sequence[str],
    delegates: Sequence[Mapping[str, Any]],
    allowed_system_tools: Collection[str],
    budget: RunBudget,
    peer_agents: Sequence[Mapping[str, Any]] = (),
    hop_index: int = 0,
    max_hops: int = 3,
) -> BaseTool:
    sys_set = frozenset(allowed_system_tools)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }

    async def invoke_context_info(runtime: ToolRuntime[None, Any]) -> str:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        sleep_used = await asyncio.to_thread(store.get_sleep_seconds_reserved, str(run["id"]))
        rem_calls, rem_tokens, rem_secs = budget.snapshot()
        state_msgs = (
            runtime.state.get("messages", ()) if isinstance(runtime.state, Mapping) else ()
        )
        est_used_ctx = wire_tokens([getattr(m, "content", "") for m in state_msgs])
        free_ctx = max(0, int(context_window) - est_used_ctx)
        visible_delegates = (
            [dict(d) for d in delegates] if (not is_child and "task" in sys_set) else []
        )
        visible_peers = (
            [
                {
                    "agent_id": str(p["agent_id"]),
                    "name": str(p["name"]),
                    "handle": str(p["handle"]),
                }
                for p in peer_agents
                if str(p.get("agent_id") or "") != agent_id
            ]
            if not is_child
            else []
        )
        payload: dict[str, Any] = {
            "agent": {
                "id": agent_id,
                "name": agent_name,
                "version": agent_version,
                "scope": scope_name,
                "is_delegate": is_child,
            },
            "model": {
                "name": model_name,
                "connection_name": connection_name,
                "inherited": model_inherited,
                "context_window_tokens": int(context_window),
                "input_media": list(input_media),
            },
            "virtual_roots": sorted(set(virtual_roots)),
            "delegates": visible_delegates,
            "thread_peers": visible_peers,
            "handoff": {
                "hop_index": int(hop_index),
                "max_hops": int(max_hops),
                "remaining_hops": max(0, int(max_hops) - int(hop_index)),
            },
            "budget": {
                "remaining_model_calls": rem_calls,
                "max_model_calls": budget.max_model_calls,
                "remaining_input_tokens_estimate": rem_tokens,
                "max_input_tokens": budget.max_input_tokens,
                "context_window_tokens_available_estimate": free_ctx,
                "remaining_seconds_estimate": round(rem_secs, 1),
                "max_run_seconds": budget.max_run_seconds,
                "sleep_seconds_remaining": max(0, MAX_SLEEP_RUN_SECONDS - sleep_used),
                "is_estimate": True,
            },
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "context_info",
            {},
            {
                "scope": scope_name,
                "delegate_count": len(visible_delegates),
                "remaining_model_calls": rem_calls,
            },
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(payload, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_context_info,
        name="context_info",
        description=SYSTEM_TOOL_DESCRIPTIONS["context_info"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def build_read_todos_tool(*, store: Store, run: Row) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }

    async def invoke_read_todos(runtime: ToolRuntime[None, Any]) -> str:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_todos = runtime.state.get("todos") if isinstance(runtime.state, Mapping) else None
        todos_list = (
            [dict(item) if isinstance(item, Mapping) else item for item in raw_todos]
            if isinstance(raw_todos, list)
            else []
        )
        out = {"todos": todos_list, "count": len(todos_list)}
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "read_todos",
            {},
            {"count": len(todos_list)},
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_read_todos,
        name="read_todos",
        description=SYSTEM_TOOL_DESCRIPTIONS["read_todos"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _build_history_excerpt(text: str, needle_lower: str) -> str:
    compact = " ".join(text.split())
    if len(compact) <= MAX_HISTORY_EXCERPT_CHARS:
        return compact
    pos = compact.lower().find(needle_lower)
    if pos < 0:
        return compact[: MAX_HISTORY_EXCERPT_CHARS - 1] + "…"
    half = max(20, (MAX_HISTORY_EXCERPT_CHARS - len(needle_lower) - 4) // 2)
    start = max(0, pos - half)
    end = min(len(compact), pos + len(needle_lower) + half)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(compact) else ""
    sliced = prefix + compact[start:end] + suffix
    return sliced[:MAX_HISTORY_EXCERPT_CHARS]


def build_search_history_tool(
    *, store: Store, run: Row, read_file_enabled: bool = False
) -> BaseTool:
    cursor_seed = f"search_history:{run['task']}"
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Literal search phrase (1–256 characters) to match in this thread's published messages.",
            },
            "cursor": {
                "type": "string",
                "description": "Opaque pagination cursor returned by a previous search_history call in this thread.",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    }

    async def invoke_search_history(
        runtime: ToolRuntime[None, Any],
        query: str = "",
        cursor: str | None = None,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args: dict[str, Any] = {"query": query}
        if cursor is not None:
            raw_args["cursor"] = cursor

        trimmed = query.strip() if isinstance(query, str) else ""
        if not trimmed or len(trimmed) > 256:
            await asyncio.to_thread(
                store.tool_call,
                run,
                "search_history",
                raw_args,
                {"error": "invalid_query"},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "invalid_query",
                        "message": "query must be a non-empty string up to 256 characters.",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="search_history",
                status="error",
            )

        needle_low = trimmed.lower()
        snap_seq: int | None = (
            int(run["snapshot_msg_seq"]) if run.get("snapshot_msg_seq") is not None else None
        )
        eff_agent_id = str(run["agent_id"]) if run.get("agent_id") else None
        run_id_str = str(run["id"])
        batch_id_str = str(run["batch_id"]) if run.get("batch_id") else None
        offset = 0
        if cursor:
            try:
                offset = _decode_scoped_cursor(
                    cursor_seed,
                    cursor,
                    expected_fields={
                        "task": str(run["task"]),
                        "q": needle_low,
                        "snap": snap_seq,
                    },
                )
            except Problem as exc:
                await asyncio.to_thread(
                    store.tool_call,
                    run,
                    "search_history",
                    raw_args,
                    {"error": exc.code},
                    "failed",
                    model_id,
                    call_id,
                    framework=True,
                )
                return ToolMessage(
                    content=json.dumps(
                        {"error": exc.code, "message": "Invalid or foreign pagination cursor."},
                        ensure_ascii=False,
                    ),
                    tool_call_id=call_id,
                    name="search_history",
                    status="error",
                )

        def _query_db() -> tuple[list[dict[str, Any]], bool]:
            with store.connection() as db:
                rows = db.execute(
                    """SELECT m.seq, m.role, COALESCE(m.kind, 'message') AS kind,
                              m.text, m.created, m.speaker_agent, m.speaker_user,
                              u.username AS speaker_username,
                              a.display_name AS speaker_agent_name,
                              ta.handle AS speaker_agent_handle
                       FROM messages m
                       JOIN runs r ON r.id = m.run
                       LEFT JOIN users u ON m.role = 'user' AND u.id = COALESCE(m.speaker_user, r.author)
                       LEFT JOIN agents a ON m.role = 'assistant' AND a.id = m.speaker_agent
                       LEFT JOIN task_agents ta
                           ON m.role = 'assistant' AND ta.task = m.task AND ta.agent_id = m.speaker_agent
                       WHERE m.task = %s
                         AND m.role IN ('user', 'assistant')
                         AND COALESCE(m.visibility_scope, 'public') = 'public'
                         AND NOT COALESCE(m.unverified, FALSE)
                         AND strpos(lower(m.text), %s) > 0
                         AND (
                             (
                                 m.role = 'assistant'
                                 AND (
                                     %s::bigint IS NULL
                                     OR m.seq <= %s
                                     OR (%s::text IS NOT NULL AND m.speaker_agent = %s)
                                 )
                             )
                             OR (
                                 m.role = 'user'
                                 AND (
                                     m.run = %s
                                     OR (%s::text IS NOT NULL AND m.run = %s)
                                     OR r.included_in_run = %s
                                     OR (
                                         (%s::bigint IS NULL OR m.seq <= %s)
                                         AND (r.state IN ('completed','failed','waiting','included','awaiting_children','continued')
                                              OR (r.state='cancelled' AND m.consumed_by_run IS NOT NULL))
                                     )
                                 )
                             )
                         )
                       ORDER BY m.seq DESC
                       LIMIT %s OFFSET %s""",
                    (
                        run["task"],
                        needle_low,
                        snap_seq,
                        snap_seq,
                        eff_agent_id,
                        eff_agent_id,
                        run_id_str,
                        batch_id_str,
                        batch_id_str,
                        run_id_str,
                        snap_seq,
                        snap_seq,
                        MAX_SEARCH_PAGE_SIZE + 1,
                        offset,
                    ),
                ).fetchall()
                visible = [int(r["seq"]) for r in rows[:MAX_SEARCH_PAGE_SIZE] if r["role"] == "user"]
                attachments = (
                    _load_message_attachments_map(db, str(run["task"]), visible)
                    if read_file_enabled and visible
                    else {}
                )
            has_more = len(rows) > MAX_SEARCH_PAGE_SIZE
            items: list[dict[str, Any]] = []
            for r in rows[:MAX_SEARCH_PAGE_SIZE]:
                role_str = str(r["role"])
                if role_str == "user":
                    speaker_label = str(r.get("speaker_username") or "member")
                else:
                    speaker_label = str(
                        r.get("speaker_agent_name") or r.get("speaker_agent") or "Agent"
                    )
                item_dict: dict[str, Any] = {
                    "message_seq": int(r["seq"]),
                    "reference": f"message:{r['seq']}",
                    "role": role_str,
                    "speaker": speaker_label,
                    "kind": str(r["kind"]),
                    "created": float(r["created"]),
                    "excerpt": _build_history_excerpt(str(r["text"]), needle_low),
                }
                if files := attachments.get(int(r["seq"])):
                    item_dict["attachments"] = [
                        {"id": f["id"], "display_name": f["display_name"]} for f in files
                    ]
                if role_str == "assistant" and r.get("speaker_agent"):
                    item_dict["speaker_agent"] = str(r["speaker_agent"])
                    if r.get("speaker_agent_handle"):
                        item_dict["speaker_handle"] = str(r["speaker_agent_handle"])
                items.append(item_dict)
            return items, has_more

        matches, has_more = await asyncio.to_thread(_query_db)
        next_cur: str | None = None
        if has_more:
            next_cur = _encode_scoped_cursor(
                cursor_seed,
                {
                    "task": str(run["task"]),
                    "q": needle_low,
                    "snap": snap_seq,
                    "offset": offset + MAX_SEARCH_PAGE_SIZE,
                },
            )
        out = {
            "query": trimmed,
            "matches": matches,
            "next_cursor": next_cur,
        }
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "search_history",
            raw_args,
            {"match_count": len(matches), "has_next": has_more},
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(out, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_search_history,
        name="search_history",
        description=SYSTEM_TOOL_DESCRIPTIONS["search_history"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


class AgentOSCompactMiddleware(SummarizationToolMiddleware):
    """Wrap `SummarizationToolMiddleware` to record framework receipts and bubble hard budget/lease limits."""

    def __init__(
        self,
        summarization: Any,
        *,
        store: Store,
        run: Row,
    ) -> None:
        super().__init__(summarization, system_prompt=None)
        self._store = store
        self._run = run

    def _is_compaction_clause_met(
        self,
        clause: Mapping[str, float],
        messages: list[AnyMessage],
    ) -> bool:
        if super()._is_compaction_clause_met(clause, messages):
            return True
        last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        if last_ai is not None and getattr(last_ai, "usage_metadata", None) is not None:
            return False
        lc = self._summarization._lc_helper
        est_tokens = wire_tokens([getattr(m, "content", "") for m in messages])
        for kind, value in clause.items():
            if kind == "messages" and len(messages) < self._compact_threshold(value):
                return False
            if kind == "tokens" and est_tokens < self._compact_threshold(value):
                return False
            if kind == "fraction":
                max_in = lc._get_profile_limits()
                if max_in is None or est_tokens < self._compact_threshold(max_in * value):
                    return False
        return True

    async def _arun_compact(self, runtime: ToolRuntime[Any, Any]) -> Command[Any]:
        tool_call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, tool_call_id)
        if not await asyncio.to_thread(self._store.renew, self._run):
            raise BusinessToolError("superseded")

        s = self._summarization
        messages = runtime.state.get("messages", [])
        event = runtime.state.get(SUMMARIZATION_EVENT_KEY)
        effective = s._apply_event_to_messages(messages, event)

        if not self._is_eligible_for_compaction(effective):
            if not await asyncio.to_thread(
                self._store.tool_call,
                self._run,
                "compact_conversation",
                {},
                {"compacted": False, "reason": "below_threshold"},
                "completed",
                model_id,
                tool_call_id,
                framework=True,
            ):
                raise BusinessToolError("superseded")
            return self._nothing_to_compact(tool_call_id)

        cutoff = s._determine_cutoff_index(effective)
        if cutoff == 0:
            if not await asyncio.to_thread(
                self._store.tool_call,
                self._run,
                "compact_conversation",
                {},
                {"compacted": False, "reason": "cutoff_zero"},
                "completed",
                model_id,
                tool_call_id,
                framework=True,
            ):
                raise BusinessToolError("superseded")
            return self._nothing_to_compact(tool_call_id)

        session_id = s._get_session_id(runtime.state)
        try:
            to_summarize, _ = s._partition_messages(effective, cutoff)
            summary = await s._acreate_summary(to_summarize)
            file_path = await s._aoffload_to_backend(s._backend, to_summarize, session_id)
        except GraphBubbleUp:
            raise
        except Exception as exc:  # noqa: BLE001
            await asyncio.to_thread(
                self._store.tool_call,
                self._run,
                "compact_conversation",
                {},
                {"error": "compaction_failed"},
                "failed",
                model_id,
                tool_call_id,
                framework=True,
            )
            return self._compact_error(tool_call_id, exc)

        if not await asyncio.to_thread(
            self._store.tool_call,
            self._run,
            "compact_conversation",
            {},
            {"compacted": True, "summarized_messages": len(to_summarize)},
            "completed",
            model_id,
            tool_call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return self._build_compact_result(
            runtime, to_summarize, summary, file_path, event, cutoff, session_id
        )


def build_send_update_tool(
    *,
    store: Store,
    run: Row,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "Progress update or optional non-blocking question (1–1,000 characters).",
            }
        },
        "required": ["text"],
        "additionalProperties": False,
    }

    async def invoke_send_update(
        runtime: ToolRuntime[None, Any],
        text: str = "",
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args = {"text": text}
        cleaned = text.strip() if isinstance(text, str) else ""
        if not cleaned or len(cleaned) > MAX_PROGRESS_UPDATE_CHARS:
            await asyncio.to_thread(
                store.tool_call,
                run,
                "send_update",
                raw_args,
                {"error": "invalid_update_text"},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "invalid_update_text",
                        "message": f"send_update text must be 1–{MAX_PROGRESS_UPDATE_CHARS} characters.",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="send_update",
                status="error",
            )

        active_ref = await get_active_checkpoint_ref()
        effect_key = f"send_update:main:{model_id or 'turn'}:{call_id or 'call'}"

        def _insert_progress(db: TxConn) -> dict[str, Any]:
            from .execution_log import record

            m_row = db.execute(
                """INSERT INTO messages (task, run, role, kind, text)
                   VALUES (%s, %s, 'assistant', 'progress', %s)
                   RETURNING seq, created""",
                (run["task"], run["id"], cleaned),
            ).fetchone()
            assert m_row is not None
            m_seq = int(m_row["seq"])
            record(
                db,
                str(run["id"]),
                "progress_update",
                {"message_seq": m_seq, "text_chars": len(cleaned)},
            )
            return {
                "published": True,
                "message_seq": m_seq,
                "kind": "progress",
                "text_chars": len(cleaned),
            }

        try:
            committed, _dedup = await asyncio.to_thread(
                store.record_local_tool_effect,
                run,
                effect_key=effect_key,
                tool_name="send_update",
                scope="main",
                model_turn=model_id,
                call_id=call_id or None,
                args=raw_args,
                active_checkpoint_ref=active_ref,
                mutate_fn=_insert_progress,
            )
        except Problem as exc:
            if exc.code == "superseded":
                raise BusinessToolError("superseded") from exc
            raise
        return json.dumps(committed, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_send_update,
        name="send_update",
        description=SYSTEM_TOOL_DESCRIPTIONS["send_update"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True},
    )


def _resolve_subagent_sleep_ordinal(state: Any, call_id: str) -> int | None:
    if not call_id or not isinstance(state, Mapping):
        return None
    msgs = state.get("messages")
    if not isinstance(msgs, Sequence):
        return None
    owning_idx: int | None = None
    pos_in_turn = 0
    for idx in range(len(msgs) - 1, -1, -1):
        msg = msgs[idx]
        if isinstance(msg, AIMessage) and msg.tool_calls:
            cur_pos = 0
            matched_pos: int | None = None
            for tc in msg.tool_calls:
                if tc.get("name") == "sleep":
                    cur_pos += 1
                    if str(tc.get("id") or "") == call_id and matched_pos is None:
                        matched_pos = cur_pos
            if matched_pos is not None:
                owning_idx = idx
                pos_in_turn = matched_pos
                break
    if owning_idx is None:
        return None
    prior_sleeps = 0
    for msg in msgs[:owning_idx]:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                if tc.get("name") == "sleep":
                    prior_sleeps += 1
    return prior_sleeps + pos_in_turn


def _state_delivered_input_seqs(
    state: Any,
    tracker: Collection[int] | None,
) -> set[int]:
    seqs: set[int] = {int(s) for s in (tracker or ())}
    if isinstance(state, Mapping):
        msgs = state.get("messages")
        if isinstance(msgs, Sequence):
            for msg in msgs:
                mid = getattr(msg, "id", None)
                if (
                    isinstance(mid, str)
                    and mid.startswith("input-")
                    and mid.removeprefix("input-").isdigit()
                ):
                    seqs.add(int(mid.removeprefix("input-")))
    return seqs


def build_sleep_tool(
    *,
    store: Store,
    run: Row,
    scope_name: str,
    budget: RunBudget,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
    is_child: bool | None = None,
    delivered_input_seqs: Collection[int] | None = None,
) -> BaseTool:
    eff_is_child = (scope_name != "main") if is_child is None else bool(is_child)
    sub_ordinals_by_parent: dict[tuple[str, str], int] = {}
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "seconds": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_SLEEP_CALL_SECONDS,
                "description": "Whole seconds to wait (1–5). At most 15 seconds may be requested per run.",
            }
        },
        "required": ["seconds"],
        "additionalProperties": False,
    }

    async def invoke_sleep(
        runtime: ToolRuntime[None, Any],
        seconds: int = 1,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args = {"seconds": seconds}

        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int)
            or seconds < 1
            or seconds > MAX_SLEEP_CALL_SECONDS
        ):
            await asyncio.to_thread(
                store.tool_call,
                run,
                "sleep",
                raw_args,
                {"error": "invalid_sleep_duration", "max_seconds": MAX_SLEEP_CALL_SECONDS},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "invalid_sleep_duration",
                        "message": f"seconds must be an integer between 1 and {MAX_SLEEP_CALL_SECONDS}.",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="sleep",
                status="error",
            )

        rem_deadline = budget.deadline - time.monotonic()
        if rem_deadline <= 0:
            raise BusinessToolError("run_deadline")
        if float(seconds) > rem_deadline:
            await asyncio.to_thread(
                store.tool_call,
                run,
                "sleep",
                raw_args,
                {"error": "sleep_exceeds_deadline"},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "sleep_exceeds_deadline",
                        "message": f"Requested {seconds}s exceeds remaining run time ({rem_deadline:.1f}s).",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="sleep",
                status="error",
            )

        if not eff_is_child:
            effect_key = f"sleep:main:{model_id or 'turn'}:{call_id or 'call'}"
        else:
            parent_pair = current_parent_task_call()
            p_turn = parent_pair[0] if parent_pair is not None else "parent_turn"
            p_call = parent_pair[1] if parent_pair is not None else scope_name
            state_ord = _resolve_subagent_sleep_ordinal(runtime.state, call_id)
            if state_ord is not None:
                sub_ord = state_ord
                sub_ordinals_by_parent[(p_turn, p_call)] = max(
                    sub_ordinals_by_parent.get((p_turn, p_call), 0), sub_ord
                )
            else:
                sub_ord = sub_ordinals_by_parent.get((p_turn, p_call), 0) + 1
                sub_ordinals_by_parent[(p_turn, p_call)] = sub_ord
            effect_key = f"sleep:sub:{p_turn}:{p_call}:{sub_ord}"

        seen_input_seqs = _state_delivered_input_seqs(runtime.state, delivered_input_seqs)
        active_ref = await get_active_checkpoint_ref()

        def _reserve_sleep(db: TxConn) -> dict[str, Any]:
            r_row = db.execute(
                "SELECT sleep_seconds_reserved FROM runs WHERE id = %s FOR UPDATE",
                (run.get("budget_owner") or run["id"],),
            ).fetchone()
            cur_used = int(r_row["sleep_seconds_reserved"] or 0) if r_row is not None else 0
            if cur_used + seconds > MAX_SLEEP_RUN_SECONDS:
                raise Problem(429, "sleep_budget_exceeded")
            new_used = cur_used + seconds
            wake_ts = time.time() + float(seconds)
            _, _, baseline_q_seq = store._inspect_sleep_queued_runs_on_conn(
                db,
                run,
                delivered_input_seqs=seen_input_seqs,
            )
            db.execute(
                "UPDATE runs SET sleep_seconds_reserved = %s WHERE id = %s",
                (new_used, run.get("budget_owner") or run["id"]),
            )
            return {
                "requested_seconds": seconds,
                "reserved_total_seconds": new_used,
                "remaining_sleep_budget": MAX_SLEEP_RUN_SECONDS - new_used,
                "_wake_at": wake_ts,
                "_baseline_queued_seq": baseline_q_seq,
            }

        try:
            reservation, _dedup = await asyncio.to_thread(
                store.record_local_tool_effect,
                run,
                effect_key=effect_key,
                tool_name="sleep",
                scope="sub:general-purpose" if (eff_is_child and scope_name == "main") else scope_name,
                model_turn=model_id,
                call_id=call_id or None,
                args=raw_args,
                active_checkpoint_ref=active_ref,
                mutate_fn=_reserve_sleep,
            )
        except Problem as exc:
            if exc.code == "superseded":
                raise BusinessToolError("superseded") from exc
            await asyncio.to_thread(
                store.tool_call,
                run,
                "sleep",
                raw_args,
                {"error": exc.code, "max_seconds": MAX_SLEEP_RUN_SECONDS},
                "failed",
                model_id,
                call_id or None,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": exc.code,
                        "message": f"Sleep quota exceeded (max {MAX_SLEEP_RUN_SECONDS}s per run).",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="sleep",
                status="error",
            )

        wake_at = float(reservation.get("_wake_at") or (time.time() + float(seconds)))
        raw_base_seq = reservation.get("_baseline_queued_seq")
        baseline_seq: int | None = int(raw_base_seq) if isinstance(raw_base_seq, int) else None
        wait_started = time.monotonic()
        interrupted_by_msg = False

        while True:
            now_wall = time.time()
            rem_sleep = wake_at - now_wall
            if rem_sleep <= 0:
                break
            rem_run = budget.deadline - time.monotonic()
            if rem_run <= 0:
                raise BusinessToolError("run_deadline")
            lease_ok, has_queued_msg = await asyncio.to_thread(
                store.check_sleep_wake_state,
                run,
                delivered_input_seqs=seen_input_seqs,
                baseline_queued_seq=baseline_seq,
            )
            if not lease_ok:
                raise BusinessToolError("superseded")
            if has_queued_msg:
                interrupted_by_msg = True
                break
            step = min(0.12, rem_sleep, rem_run)
            await asyncio.sleep(step)

        lease_ok_end, has_msg_end = await asyncio.to_thread(
            store.check_sleep_wake_state,
            run,
            delivered_input_seqs=seen_input_seqs,
            baseline_queued_seq=baseline_seq,
        )
        if not lease_ok_end:
            raise BusinessToolError("superseded")
        if has_msg_end:
            interrupted_by_msg = True
        if budget.deadline - time.monotonic() <= 0:
            raise BusinessToolError("run_deadline")

        elapsed_s = max(0.0, round(time.monotonic() - wait_started, 3))
        result_payload = {
            "requested_seconds": seconds,
            "slept_seconds": elapsed_s,
            "interrupted_by_message": interrupted_by_msg,
            "reserved_total_seconds": reservation["reserved_total_seconds"],
            "remaining_sleep_budget": reservation["remaining_sleep_budget"],
        }
        return json.dumps(result_payload, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_sleep,
        name="sleep",
        description=SYSTEM_TOOL_DESCRIPTIONS["sleep"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True},
    )


def build_rename_thread_tool(*, store: Store, run: Row) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Proposed single-line thread title (1–120 characters). Requires creator confirmation.",
            }
        },
        "required": ["title"],
        "additionalProperties": False,
    }

    async def invoke_rename_thread(
        runtime: ToolRuntime[None, Any],
        title: str = "",
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args = {"title": title}

        if not isinstance(title, str):
            trimmed = ""
        else:
            trimmed = title.strip()
        if (
            not trimmed
            or len(trimmed) > MAX_THREAD_TITLE_CHARS
            or "\n" in trimmed
            or "\r" in trimmed
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in trimmed)
        ):
            await asyncio.to_thread(
                store.tool_call,
                run,
                "rename_thread",
                raw_args,
                {"error": "invalid_thread_title"},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "invalid_thread_title",
                        "message": f"title must be a single line of 1–{MAX_THREAD_TITLE_CHARS} characters.",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="rename_thread",
                status="error",
            )

        elig = await asyncio.to_thread(store.check_rename_thread_eligibility, run)
        if not elig["eligible"]:
            reason_code = str(elig.get("reason") or "rename_not_authorized")
            await asyncio.to_thread(
                store.tool_call,
                run,
                "rename_thread",
                raw_args,
                {"error": reason_code},
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": reason_code,
                        "message": "Only the creator's own turn on an ordinary top-level thread can propose a rename.",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="rename_thread",
                status="error",
            )

        resumed = interrupt(
            {
                "kind": "rename_thread",
                "text": f"Rename conversation to \"{trimmed}\"?",
                "proposed_title": trimmed,
                "task": str(run["task"]),
                "owner": str(elig["owner"]),
                "title_revision": int(elig["title_revision"]),
            }
        )
        decision_obj: dict[str, Any]
        if isinstance(resumed, Mapping):
            decision_obj = dict(resumed)
        elif isinstance(resumed, str):
            try:
                parsed = json.loads(resumed)
                decision_obj = dict(parsed) if isinstance(parsed, Mapping) else {"confirmed": False}
            except ValueError:
                decision_obj = {"confirmed": False}
        else:
            decision_obj = {"confirmed": False}

        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "rename_thread",
            raw_args,
            decision_obj,
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(decision_obj, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_rename_thread,
        name="rename_thread",
        description=SYSTEM_TOOL_DESCRIPTIONS["rename_thread"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True},
    )


def team_max_hops() -> int:
    import os

    raw = os.getenv("AGENTOS_TEAM_MAX_HOPS", "3").strip()
    try:
        return max(0, min(20, int(raw)))
    except ValueError:
        return 3


def build_mention_agent_tool(
    *,
    store: Store,
    run: Row,
    staged_handoffs: list[dict[str, Any]],
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "handles": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": {"type": "string"},
                "description": "Ordered list of active peer @handles (without @) to hand off to.",
            },
            "prompt": {
                "type": "string",
                "minLength": 1,
                "maxLength": 4000,
                "description": "Focused instruction or question for the target peer Agent(s).",
            },
            "wait": {
                "type": "boolean",
                "default": False,
                "description": "Wait for ordered peer results before continuing this turn.",
            },
            "mode": {
                "type": "string",
                "enum": ["sequential", "parallel"],
                "description": "Execute target peers sequentially (default) or in parallel.",
            },
        },
        "required": ["handles", "prompt"],
        "additionalProperties": False,
    }

    async def invoke_mention_agent(
        runtime: ToolRuntime[None, Any],
        handles: list[str] | None = None,
        prompt: str = "",
        mode: str = "sequential",
        wait: bool = False,
        **unknown: Any,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _locate_owning_ai_id(runtime.state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")

        raw_handles = (
            [h.strip().lstrip("@") for h in handles if isinstance(h, str)]
            if isinstance(handles, list)
            else []
        )
        clean_prompt = prompt.strip() if isinstance(prompt, str) else ""
        raw_args: dict[str, Any] = {
            "handles": raw_handles[:10],
            "mode": mode,
            "wait": wait,
        }

        async def _fail(code: str, msg: str, extra: Mapping[str, Any] | None = None) -> ToolMessage:
            detail: dict[str, Any] = {"error": code, "message": msg, **(dict(extra) if extra else {})}
            await asyncio.to_thread(
                store.tool_call,
                run,
                "mention_agent",
                raw_args,
                detail,
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(detail, ensure_ascii=False),
                tool_call_id=call_id,
                name="mention_agent",
                status="error",
            )

        if (
            unknown
            or not isinstance(wait, bool)
            or mode not in ("sequential", "parallel")
            or not isinstance(handles, list)
            or len(raw_handles) != len(handles)
            or not 1 <= len(raw_handles) <= 10
            or not all(raw_handles)
            or not clean_prompt
            or len(prompt) > 4000
        ):
            return await _fail(
                "invalid_input",
                "Use 1–10 active peers, a nonblank prompt up to 4000 characters, "
                "sequential or parallel mode and a boolean wait.",
            )

        # A resumed tool must receive its frozen result even after roster changes.
        accepted = run.get("peer_calls") or {}
        if wait and call_id in accepted and accepted[call_id] == model_id:
            return json.dumps(interrupt({"kind": "peer_wait"}), ensure_ascii=False)
        max_h = team_max_hops()
        cur_hop = int(run.get("hop_index") or 0)
        if cur_hop >= max_h:
            return await _fail(
                "hop_limit_reached",
                f"Autonomous Agent-to-Agent handoff limit reached (hop_index={cur_hop}, max_hops={max_h}). Ask the user to continue.",
                {"hop_index": cur_hop, "max_hops": max_h},
            )

        self_aid = str(run.get("agent_id") or "")
        self_handle = str(run.get("agent_handle") or "").lower()

        def _validate_targets() -> tuple[list[str], list[str], str | None]:
            with store.connection() as db:
                active = db.execute(
                    """SELECT ta.agent_id, ta.handle, a.display_name
                       FROM task_agents ta
                       JOIN agents a ON a.id = ta.agent_id
                       WHERE ta.task = %s AND ta.active = TRUE""",
                    (run["task"],),
                ).fetchall()
            by_handle = {str(r["handle"]).lower(): r for r in active}
            by_id = {str(r["agent_id"]): r for r in active}
            resolved_ids: list[str] = []
            resolved_handles: list[str] = []
            seen: set[str] = set()
            for raw_h in raw_handles:
                low = raw_h.lower()
                if low == self_handle or raw_h == self_aid:
                    return [], [], "self_mention_not_allowed"
                match = by_handle.get(low) or by_id.get(raw_h)
                if match is None:
                    return [], [], "agent_not_in_thread"
                aid = str(match["agent_id"])
                if aid == self_aid:
                    return [], [], "self_mention_not_allowed"
                if aid not in seen:
                    seen.add(aid)
                    resolved_ids.append(aid)
                    resolved_handles.append(str(match["handle"]))
            return resolved_ids, resolved_handles, None

        target_ids, target_handles, err_code = await asyncio.to_thread(_validate_targets)
        if err_code == "self_mention_not_allowed":
            return await _fail(
                "self_mention_not_allowed",
                "An Agent cannot hand off to itself via mention_agent.",
            )
        if err_code is not None or not target_ids:
            return await _fail(
                "agent_not_in_thread",
                "One or more target handles are not active Agents in this thread.",
            )

        if wait:
            outcome = interrupt(
                {
                    "kind": "peer_wait",
                    "call_id": call_id,
                    "model_turn": model_id,
                    "agent_ids": target_ids,
                    "handles": target_handles,
                    "prompt": clean_prompt,
                    "mode": mode,
                }
            )
            return json.dumps(outcome, ensure_ascii=False)
        active_ref = await get_active_checkpoint_ref()
        effect_key = f"mention_agent:{model_id or 'turn'}:{call_id or ','.join(target_ids)}"
        handoff_spec: dict[str, Any] = {
            "agent_ids": target_ids,
            "handles": target_handles,
            "prompt": clean_prompt,
            "mode": mode,
            "next_hop_index": cur_hop + 1,
            "max_hops": max_h,
            "queued_on_finish": True,
        }

        try:
            committed, _dedup = await asyncio.to_thread(
                store.record_local_tool_effect,
                run,
                effect_key=effect_key,
                tool_name="mention_agent",
                scope="main",
                model_turn=model_id or None,
                call_id=call_id or None,
                args=raw_args,
                active_checkpoint_ref=active_ref,
                mutate_fn=lambda _db: handoff_spec,
            )
        except Problem as exc:
            if exc.code == "superseded":
                raise BusinessToolError("superseded") from exc
            return await _fail(exc.code, f"mention_agent failed ({exc.code}).")

        if not any(
            existing.get("_effect_key") == effect_key for existing in staged_handoffs
        ):
            staged_handoffs.append({**dict(committed), "_effect_key": effect_key})
        return json.dumps(committed, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_mention_agent,
        name="mention_agent",
        description=(
            "Ask active thread peers sequentially or in parallel. By default, hand off after "
            "successful completion. Set wait=true to receive ordered results before continuing. "
            "Raw @handle prose does not trigger Agents."
        ),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True},
    )
