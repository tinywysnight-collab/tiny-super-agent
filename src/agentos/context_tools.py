"""Context discovery, plan/history inspection, manual compaction, progress updates, bounded sleep, and confirmed thread rename."""

import asyncio
import contextvars
import json
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from deepagents.middleware.skills import disclosed_skill_tool_names
from deepagents.middleware.summarization import SummarizationToolMiddleware
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command, interrupt

from .cursor import decode_cursor, encode_cursor
from .db import TxConn
from .deep_model import BusinessToolError, FatalRunError, RunBudget, wire_tokens
from .general_tools import (
    MCP_RESOURCE_GRANT_PREFIX,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    external_wire_name,
    parse_mcp_resource_grant,
)
from .skill_backend import operation_slug
from .store import Problem, Row, Store, _load_message_attachments_map
from .tool_lifecycle import (
    ToolProblem,
    locate_owning_ai_id,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)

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
    "web_search": "Send a public search query for source excerpts or current weather.",
    "web_fetch": "Read public web pages and JSON without signing in.",
    "apply_patch": "Change several thread files together. Each edit needs its matching file permission.",
    "export_file": "Share a downloadable copy of a permitted file with this thread's members.",
    "current_time": "Read the current time in UTC or a named time zone without network access.",
    "tool_search": "Find permitted tools, plugins, skills, the built-in helper and thread peers for this Agent.",
    "context_info": "Check the active model, accessible folders, built-in helper, thread peers and remaining budget.",
    "compact_conversation": "Summarize older context using model budget. The visible conversation stays intact.",
    "search_history": "Search thread messages or memories.",
    "send_update": "Post progress or an optional question here while work continues.",
    "sleep": "Wait up to five seconds while the current run's time limit continues.",
    "rename_thread": "Change this conversation's title after its creator confirms.",
}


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
    lazy_mcp_active: bool = False,
    mention_agent_enabled: bool = False,
    generate_image_enabled: bool = False,
    is_child: bool = False,
) -> BaseTool:
    sys_set = frozenset(allowed_system_tools)
    read_ok = "read_file" in sys_set
    task_ok = "task" in sys_set
    eff_scope = "sub:general-purpose" if (is_child and scope_name == "main") else scope_name
    cursor_seed = f"tool_search:{run['task']}:{eff_scope}"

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
        raw_args: dict[str, Any] = {"query": query}
        if kind is not None:
            raw_args["kind"] = kind
        if cursor is not None:
            raw_args["cursor"] = cursor
        set_tool_receipt_meta(args=raw_args)

        if not isinstance(query, str) or len(query) > 256:
            raise ToolProblem("invalid_query", "query must be a string up to 256 chars.")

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
            raise ToolProblem("invalid_kind")

        offset = 0
        if cursor:
            try:
                offset = decode_cursor(
                    cursor_seed,
                    cursor,
                    expected={
                        "task": str(run["task"]),
                        "scope": eff_scope,
                        "q": norm_q,
                        "kind": norm_kind,
                    },
                )
            except Problem as exc:
                raise ToolProblem(exc.code, "Invalid or foreign pagination cursor.") from exc

        disclosed_wires = (
            set(disclosed_skill_tool_names(runtime.state))
            if isinstance(runtime.state, Mapping)
            else set()
        )
        pre_unlocked_set = {
            str(w) for w in (run.get("pre_unlocked_mcp_wires") or ()) if w
        }
        entries: list[tuple[int, str, dict[str, Any]]] = []

        from .sandbox_tools import discovery

        sandbox = await discovery(store, run)
        if sandbox.get("shell_root") and {"read_file", "write_file"} <= sys_set:
            entries.append(
                (
                    1,
                    "execute",
                    {
                        "id": "execute",
                        "name": "execute",
                        "wire_name": "execute",
                        "kind": "system",
                        "source": "AgentOS",
                        "read_only": False,
                        "description": "Execute commands or stage inputs in the assigned sandbox.",
                        "callable_now": True,
                        "discovery_path": None,
                    },
                )
            )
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
        if generate_image_enabled:
            entries.append(
                (
                    1,
                    "generate_image",
                    {
                        "id": "generate_image",
                        "name": "generate_image",
                        "wire_name": "generate_image",
                        "kind": "system",
                        "source": "AgentOS",
                        "description": (
                            "Generate a new PNG or JPEG image from a text prompt, or edit 1–4 "
                            "authorized thread PNG/JPEG images via the bound Gemini image model."
                        ),
                        "read_only": False,
                        "callable_now": True,
                        "discovery_path": None,
                    },
                )
            )
        if mention_agent_enabled and scope_name == "main" and "task" in sys_set:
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
                is_pre_unlocked = wname in pre_unlocked_set
                disc_path = (
                    f"/mcp-tools/{scope_name}/{operation_slug(wname)}/SKILL.md"
                    if (lazy_mcp_active and read_ok and not is_pre_unlocked)
                    else None
                )
                is_ready = (
                    (not lazy_mcp_active)
                    or (not read_ok)
                    or is_pre_unlocked
                    or (wname in disclosed_wires)
                )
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
                            "source": "Deep Agents",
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
            next_cur = encode_cursor(
                cursor_seed,
                {
                    "task": str(run["task"]),
                    "scope": eff_scope,
                    "q": norm_q,
                    "kind": norm_kind,
                    "offset": offset + MAX_SEARCH_PAGE_SIZE,
                },
            )
        out = {
            "scope": eff_scope,
            "total": total,
            "items": page,
            "next_cursor": next_cur,
        }
        set_tool_receipt_meta(
            result={"total": total, "returned": len(page), "has_next": next_cur is not None}
        )
        return json.dumps(out, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="tool_search",
            framework=True,
            fn=invoke_tool_search,
        ),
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
    image_binding: Mapping[str, Any] | None = None,
    max_image_calls: int = 8,
    generated_root: str = "/generated",
    main_gen_scope: str = "main",
) -> BaseTool:
    sys_set = frozenset(allowed_system_tools)
    eff_info_scope = "sub:general-purpose" if (is_child and scope_name == "main") else scope_name
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }

    async def invoke_context_info(runtime: ToolRuntime[None, Any]) -> str:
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
        has_img_gen = bool(image_binding and image_binding.get("revision") is not None)
        img_info: dict[str, Any] = {"enabled": False}
        rem_img_calls: int | None = None
        if has_img_gen and image_binding is not None:
            from .image_generation import get_image_calls_reserved

            img_used = await asyncio.to_thread(get_image_calls_reserved, store, run)
            eff_max_img = max(1, min(32, int(max_image_calls or 8)))
            rem_img_calls = max(0, eff_max_img - img_used)
            gen_clean = generated_root.rstrip("/") or "/generated"
            vis_ok = ("read_file" in sys_set) and ("image" in set(input_media))
            img_info = {
                "enabled": True,
                "model": str(image_binding["model"]),
                "connection_name": (
                    str(image_binding["connection_name"])
                    if image_binding.get("connection_name")
                    else None
                ),
                "input_media": list(image_binding.get("input_media") or ()),
                "visual_check_available": vis_ok,
                "generated_root": f"{gen_clean}/{main_gen_scope}/",
                "remaining_image_calls": rem_img_calls,
                "max_image_calls": eff_max_img,
            }

        budget_info: dict[str, Any] = {
            "remaining_model_calls": rem_calls,
            "max_model_calls": budget.max_model_calls,
            "remaining_input_tokens_estimate": rem_tokens,
            "max_input_tokens": budget.max_input_tokens,
            "context_window_tokens_available_estimate": free_ctx,
            "remaining_seconds_estimate": round(rem_secs, 1),
            "max_run_seconds": budget.max_run_seconds,
            "sleep_seconds_remaining": max(0, MAX_SLEEP_RUN_SECONDS - sleep_used),
            "is_estimate": True,
        }
        if rem_img_calls is not None:
            budget_info["remaining_image_calls"] = rem_img_calls
            budget_info["max_image_calls"] = img_info["max_image_calls"]

        from . import memory as agentos_memory

        def _load_mem_status() -> dict[str, Any]:
            ws_id = str(run.get("ws") or "workspace")
            with store.connection() as db:
                return agentos_memory.describe_workspace_embedding_status(db, ws_id)

        emb_meta = await asyncio.to_thread(_load_mem_status)
        allow_user_mem = bool(run.get("allow_user_memory"))
        mem_root_visible = "/memory/" in set(virtual_roots)
        memory_info: dict[str, Any] = {
            "root": "/memory/" if mem_root_visible else None,
            "scopes": ["user", "agent", "workspace"] if allow_user_mem else ["agent", "workspace"],
            "user_memory_isolated": not allow_user_mem,
            "retrieval_mode": emb_meta["retrieval_mode"],
            "embedding_active": emb_meta["embedding_active"],
            "embedding_source": emb_meta["source"],
            "embedding_model": emb_meta["model"],
        }

        payload: dict[str, Any] = {
            "agent": {
                "id": agent_id,
                "name": agent_name,
                "version": agent_version,
                "scope": eff_info_scope,
                "is_delegate": is_child,
            },
            "model": {
                "name": model_name,
                "connection_name": connection_name,
                "inherited": model_inherited,
                "context_window_tokens": int(context_window),
                "input_media": list(input_media),
            },
            "image_generation": img_info,
            "memory": memory_info,
            "virtual_roots": sorted(set(virtual_roots)),
            "delegates": visible_delegates,
            "thread_peers": visible_peers,
            "handoff": {
                "hop_index": int(hop_index),
                "max_hops": int(max_hops),
                "remaining_hops": max(0, int(max_hops) - int(hop_index)),
            },
            "budget": budget_info,
        }
        from .sandbox_tools import discovery

        sandbox = await discovery(store, run)
        if sandbox:
            payload["sandbox"] = sandbox
            if sandbox.get("root"):
                payload["virtual_roots"].append(sandbox["root"] + "/")
            if sandbox.get("read_only_baseline"):
                payload["virtual_roots"].append(sandbox["read_only_baseline"] + "/")
        set_tool_receipt_meta(
            args={},
            result={
                "scope": eff_info_scope,
                "delegate_count": len(visible_delegates),
                "remaining_model_calls": rem_calls,
            },
        )
        return json.dumps(payload, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="context_info",
            framework=True,
            fn=invoke_context_info,
        ),
        name="context_info",
        description=SYSTEM_TOOL_DESCRIPTIONS["context_info"],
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
    *,
    store: Store,
    run: Row,
    read_file_enabled: bool = False,
    http: Any = None,
    budget: RunBudget | None = None,
    telemetry: Any = None,
) -> BaseTool:
    cursor_seed = f"search_history:{run['task']}"
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search phrase (1–256 chars).",
            },
            "scope": {
                "type": "string",
                "enum": ["thread", "memories", "my_threads", "all"],
            },
            "cursor": {
                "type": "string",
                "description": "Pagination cursor.",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    }

    async def invoke_search_history(
        runtime: ToolRuntime[None, Any],
        query: str = "",
        scope: str = "thread",
        cursor: str | None = None,
    ) -> str | ToolMessage:
        del runtime
        eff_scope = str(scope or "thread").strip().lower()
        raw_args: dict[str, Any] = {"query": query}
        if scope != "thread":
            raw_args["scope"] = eff_scope
        if cursor is not None:
            raw_args["cursor"] = cursor
        set_tool_receipt_meta(args=raw_args)

        trimmed = query.strip() if isinstance(query, str) else ""
        if not trimmed or len(trimmed) > 256:
            raise ToolProblem(
                "invalid_query",
                "query must be a non-empty string up to 256 characters.",
            )
        if eff_scope not in ("thread", "memories", "my_threads", "all"):
            raise ToolProblem(
                "invalid_scope",
                "scope must be one of: thread, memories, my_threads, all.",
            )

        needle_low = trimmed.lower()
        snap_seq: int | None = (
            int(run["snapshot_msg_seq"]) if run.get("snapshot_msg_seq") is not None else None
        )
        eff_agent_id = str(run["agent_id"]) if run.get("agent_id") else None
        run_id_str = str(run["id"])
        batch_id_str = str(run["batch_id"]) if run.get("batch_id") else None

        if eff_scope != "thread":
            from . import memory as agentos_memory

            offset_h = 0
            if cursor:
                try:
                    offset_h = decode_cursor(
                        cursor_seed,
                        cursor,
                        expected={
                            "task": str(run["task"]),
                            "q": needle_low,
                            "scope": eff_scope,
                            "snap": snap_seq,
                        },
                    )
                except Problem as exc:
                    raise ToolProblem(exc.code, "Invalid or foreign pagination cursor.") from exc

            ws_id = str(run.get("ws") or "workspace")
            init_uid = str(run.get("initiating_user") or run.get("author") or "")
            author_uid = str(run.get("author") or init_uid)
            task_id_str = str(run["task"])

            def _resolve_live_privacy_and_principals() -> tuple[bool, list[str]]:
                if bool(run.get("is_eval")):
                    return False, []
                principals = {u for u in (init_uid, author_uid) if u}
                if not init_uid or author_uid != init_uid:
                    with store.connection() as db:
                        eff_rows = db.execute(
                            "SELECT DISTINCT member FROM effective_task_members WHERE task = %s",
                            (task_id_str,),
                        ).fetchall()
                        principals |= {str(er["member"]) for er in eff_rows if er["member"]}
                    return False, sorted(principals)
                with store.connection() as db:
                    still_priv = bool(run.get("allow_user_memory")) and (
                        agentos_memory.is_private_single_user_thread(db, task_id_str, init_uid)
                    )
                    eff_rows = db.execute(
                        "SELECT DISTINCT member FROM effective_task_members WHERE task = %s",
                        (task_id_str,),
                    ).fetchall()
                    principals |= {str(er["member"]) for er in eff_rows if er["member"]}
                return still_priv, sorted(principals)

            allow_user_mem, required_principals = await asyncio.to_thread(
                _resolve_live_privacy_and_principals
            )
            if not allow_user_mem:
                run["allow_user_memory"] = False
            eff_user_id = init_uid
            allowed_mem_scopes: list[tuple[agentos_memory.MemoryScope, str]] = []
            if allow_user_mem and eff_user_id:
                allowed_mem_scopes.append(("user", eff_user_id))
            allowed_mem_scopes.append(("agent", eff_agent_id or "general"))
            allowed_mem_scopes.append(("workspace", "*"))

            max_win = agentos_memory.MAX_HYBRID_OFFSET_WINDOW
            if offset_h >= max_win:
                out_empty: dict[str, Any] = {
                    "query": trimmed,
                    "scope": eff_scope,
                    "retrieval_mode": "lexical",
                    "match_count": 0,
                    "has_more": False,
                    "next_cursor": None,
                    "matches": [],
                }
                set_tool_receipt_meta(
                    result={
                        "scope": eff_scope,
                        "retrieval_mode": "lexical",
                        "match_count": 0,
                        "has_more": False,
                    }
                )
                return json.dumps(out_empty, ensure_ascii=False)

            fetch_limit = min(max_win + 1, offset_h + MAX_SEARCH_PAGE_SIZE + 1)
            combined_matches: list[dict[str, Any]] = []
            retrieval_mode = "lexical"

            if eff_scope in ("memories", "all"):
                mem_res = await agentos_memory.search_memories_hybrid(
                    store,
                    http,
                    ws=ws_id,
                    query=trimmed,
                    allowed_scopes=allowed_mem_scopes,
                    limit=fetch_limit,
                    run=run,
                    budget=budget,
                    telemetry=telemetry,
                )
                if mem_res.get("retrieval_mode") == "hybrid":
                    retrieval_mode = "hybrid"
                combined_matches.extend(mem_res.get("matches", ()))

            if eff_scope in ("my_threads", "all") and not bool(run.get("is_eval")):
                thr_res = await agentos_memory.search_accessible_threads_hybrid(
                    store,
                    http,
                    ws=ws_id,
                    user_id=eff_user_id,
                    current_task_id=task_id_str,
                    current_snapshot_seq=snap_seq,
                    query=trimmed,
                    limit=fetch_limit,
                    required_user_ids=required_principals,
                    run=run,
                    budget=budget,
                    telemetry=telemetry,
                )
                if thr_res.get("retrieval_mode") == "hybrid":
                    retrieval_mode = "hybrid"
                combined_matches.extend(thr_res.get("matches", ()))

            if eff_scope == "all":
                combined_matches.sort(
                    key=lambda it: (
                        -float(it.get("score") or 0.0),
                        -float(it.get("updated") or it.get("created") or 0.0),
                        str(it.get("reference") or ""),
                    )
                )

            capped_matches = combined_matches[:max_win]
            page_slice = capped_matches[offset_h : offset_h + MAX_SEARCH_PAGE_SIZE]
            has_more_h = len(capped_matches) > offset_h + MAX_SEARCH_PAGE_SIZE
            next_cur_h: str | None = None
            if has_more_h:
                next_cur_h = encode_cursor(
                    cursor_seed,
                    {
                        "task": str(run["task"]),
                        "q": needle_low,
                        "scope": eff_scope,
                        "snap": snap_seq,
                        "offset": offset_h + MAX_SEARCH_PAGE_SIZE,
                    },
                )
            out_h: dict[str, Any] = {
                "query": trimmed,
                "scope": eff_scope,
                "retrieval_mode": retrieval_mode,
                "match_count": len(page_slice),
                "has_more": has_more_h,
                "next_cursor": next_cur_h,
                "matches": page_slice,
            }
            set_tool_receipt_meta(
                result={
                    "scope": eff_scope,
                    "retrieval_mode": retrieval_mode,
                    "match_count": len(page_slice),
                    "has_more": has_more_h,
                }
            )
            return json.dumps(out_h, ensure_ascii=False)

        offset = 0
        if cursor:
            try:
                offset = decode_cursor(
                    cursor_seed,
                    cursor,
                    expected={
                        "task": str(run["task"]),
                        "q": needle_low,
                        "snap": snap_seq,
                    },
                )
            except Problem as exc:
                raise ToolProblem(exc.code, "Invalid or foreign pagination cursor.") from exc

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
            next_cur = encode_cursor(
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
        set_tool_receipt_meta(result={"match_count": len(matches), "has_next": has_more})
        return json.dumps(out, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="search_history",
            framework=True,
            fn=invoke_search_history,
        ),
        name="search_history",
        description=SYSTEM_TOOL_DESCRIPTIONS["search_history"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


class AgentOSCompactMiddleware(SummarizationToolMiddleware):
    """Delegate `compact_conversation` to upstream `SummarizationToolMiddleware` with `wire_tokens` fallback and `FatalRunError` propagation."""

    def __init__(
        self,
        summarization: Any,
        *,
        store: Store | None = None,
        run: Row | None = None,
    ) -> None:
        super().__init__(summarization, system_prompt=None)
        self._store = store
        self._run = run
        for t in self.tools:
            t.metadata = dict(t.metadata or {}) | {"read_only": False, "framework": True}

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

    @staticmethod
    def _compact_error(tool_call_id: str, exc: BaseException) -> Command[Any]:
        if isinstance(exc, FatalRunError):
            raise exc
        return SummarizationToolMiddleware._compact_error(tool_call_id, exc)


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
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args = {"text": text}
        set_tool_receipt_meta(args=raw_args)

        cleaned = text.strip() if isinstance(text, str) else ""
        if not cleaned or len(cleaned) > MAX_PROGRESS_UPDATE_CHARS:
            raise ToolProblem(
                "invalid_update_text",
                f"send_update text must be 1–{MAX_PROGRESS_UPDATE_CHARS} characters.",
            )

        active_ref = await get_active_checkpoint_ref()
        effect_key = f"send_update:main:{model_id or 'turn'}:{call_id or 'call'}"

        def _insert_progress(db: TxConn) -> dict[str, Any]:
            from .execution_log import record

            m_row = db.execute(
                """INSERT INTO messages (task, run, role, kind, text, speaker_agent)
                   VALUES (%s, %s, 'assistant', 'progress', %s, %s)
                   RETURNING seq, created""",
                (run["task"], run["id"], cleaned, run.get("agent_id")),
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
        set_tool_receipt_meta(already_receipted=True)
        return json.dumps(committed, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="send_update",
            framework=True,
            self_receipted=True,
            fn=invoke_send_update,
        ),
        name="send_update",
        description=SYSTEM_TOOL_DESCRIPTIONS["send_update"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True, "self_receipted": True},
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
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args = {"seconds": seconds}
        set_tool_receipt_meta(args=raw_args)

        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int)
            or seconds < 1
            or seconds > MAX_SLEEP_CALL_SECONDS
        ):
            raise ToolProblem(
                "invalid_sleep_duration",
                f"seconds must be an integer between 1 and {MAX_SLEEP_CALL_SECONDS}.",
                receipt={"error": "invalid_sleep_duration", "max_seconds": MAX_SLEEP_CALL_SECONDS},
            )

        rem_deadline = budget.deadline - time.monotonic()
        if rem_deadline <= 0:
            raise BusinessToolError("run_deadline")
        if float(seconds) > rem_deadline:
            raise ToolProblem(
                "sleep_exceeds_deadline",
                f"Requested {seconds}s exceeds remaining run time ({rem_deadline:.1f}s).",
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
            raise ToolProblem(
                exc.code,
                f"Sleep quota exceeded (max {MAX_SLEEP_RUN_SECONDS}s per run).",
                receipt={"error": exc.code, "max_seconds": MAX_SLEEP_RUN_SECONDS},
            ) from exc

        set_tool_receipt_meta(already_receipted=True)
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
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="sleep",
            framework=True,
            self_receipted=True,
            fn=invoke_sleep,
        ),
        name="sleep",
        description=SYSTEM_TOOL_DESCRIPTIONS["sleep"],
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True, "self_receipted": True},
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
        del runtime
        set_tool_receipt_meta(args={"title": title})

        trimmed = title.strip() if isinstance(title, str) else ""
        if (
            not trimmed
            or len(trimmed) > MAX_THREAD_TITLE_CHARS
            or "\n" in trimmed
            or "\r" in trimmed
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in trimmed)
        ):
            raise ToolProblem(
                "invalid_thread_title",
                f"title must be a single line of 1–{MAX_THREAD_TITLE_CHARS} characters.",
            )

        elig = await asyncio.to_thread(store.check_rename_thread_eligibility, run)
        if not elig["eligible"]:
            reason_code = str(elig.get("reason") or "rename_not_authorized")
            raise ToolProblem(
                reason_code,
                "Only the creator's own turn on an ordinary top-level thread can propose a rename.",
            )

        resumed = interrupt(
            {
                "kind": "rename_thread",
                "text": f'Rename conversation to "{trimmed}"?',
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

        set_tool_receipt_meta(result=decision_obj)
        return json.dumps(decision_obj, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="rename_thread",
            framework=True,
            fn=invoke_rename_thread,
        ),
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
        model_id = locate_owning_ai_id(runtime.state, call_id)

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
        set_tool_receipt_meta(args=raw_args)

        def _raise_mention_err(
            code: str, msg: str, extra: Mapping[str, Any] | None = None
        ) -> ToolProblem:
            detail: dict[str, Any] = {
                "error": code,
                "message": msg,
                **(dict(extra) if extra else {}),
            }
            return ToolProblem(code, msg, payload=detail, receipt=detail)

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
            raise _raise_mention_err(
                "invalid_input",
                "Use 1–10 active peers, a nonblank prompt up to 4000 characters, "
                "sequential or parallel mode and a boolean wait.",
            )

        # A resumed tool must receive its frozen result even after roster changes.
        accepted = run.get("peer_calls") or {}
        if wait and call_id in accepted and accepted[call_id] == model_id:
            set_tool_receipt_meta(already_receipted=True)
            return json.dumps(interrupt({"kind": "peer_wait"}), ensure_ascii=False)

        max_h = team_max_hops()
        cur_hop = int(run.get("hop_index") or 0)
        if cur_hop >= max_h:
            raise _raise_mention_err(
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
            raise _raise_mention_err(
                "self_mention_not_allowed",
                "An Agent cannot hand off to itself via mention_agent.",
            )
        if err_code is not None or not target_ids:
            raise _raise_mention_err(
                "agent_not_in_thread",
                "One or more target handles are not active Agents in this thread.",
            )

        if wait:
            set_tool_receipt_meta(already_receipted=True)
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
            raise _raise_mention_err(exc.code, f"mention_agent failed ({exc.code}).") from exc

        set_tool_receipt_meta(already_receipted=True)
        if not any(
            existing.get("_effect_key") == effect_key for existing in staged_handoffs
        ):
            staged_handoffs.append({**dict(committed), "_effect_key": effect_key})
        return json.dumps(committed, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="mention_agent",
            framework=True,
            self_receipted=True,
            fn=invoke_mention_agent,
        ),
        name="mention_agent",
        description=(
            "Ask active thread peers sequentially or in parallel. By default, hand off after "
            "successful completion. Set wait=true to receive ordered results before continuing. "
            "Raw @handle prose does not trigger Agents."
        ),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": False, "framework": True, "self_receipted": True},
    )
