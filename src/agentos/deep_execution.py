"""Run a bound Agent version on a lease-private branch of its thread checkpoint."""

import asyncio
import inspect
import json
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any

import httpx
from deepagents.middleware.rubric import RubricEvaluation
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command, interrupt
from pydantic import SecretStr

from . import mcp_connections as mcp
from . import skills, web_fetch, web_search
from .apply_patch_tool import (
    ScopeFileCoordinator,
    build_apply_patch_tool,
    build_export_file_tool,
    rehydrate_turn_overlay_from_pending_writes,
)
from .context_tools import (
    build_context_info_tool,
    build_mention_agent_tool,
    build_read_todos_tool,
    build_rename_thread_tool,
    build_search_history_tool,
    build_send_update_tool,
    build_sleep_tool,
    build_tool_search_tool,
    team_max_hops,
)
from .deep_graph import (
    LAZY_MCP_THRESHOLD,
    BusinessCall,
    ConversationMiddleware,
    SpecialistDefinition,
    build_graph,
    specialist_subagent_names,
)
from .deep_model import BusinessToolError, MeteredChatModel, RunBudget
from .general_tools import SYSTEM_TOOL_NAMES, current_time_lookup, effective_scope_system_tools
from .mcp_resources import build_mcp_resource_tools
from .model_connections import DEFAULT_CONTEXT_WINDOW, provider
from .pending_writes import (
    TERMINAL_WRITE_ERROR_KEY,
    RecoverableToolError,
    args_digest,
    check_existing_write,
    check_existing_write_across_rerun_chain,
    complete_write,
    completed_write_signatures,
    fail_orphaned_writes,
    mark_uncertain,
    missing_required_fields,
    reconcile_cached_write_receipt,
    release_write,
    reserve_write,
    write_keys,
)
from .runtime import (
    TOOL_PARAMS,
    ChatModel,
    database_busy,
    execution_instructions,
    run_failure_code,
)
from .shared_store import SharedThreadBackend, resolve_shared_mount_prefix
from .skill_backend import SkillBackend
from .store import Problem, Row, Store, uid
from .telemetry import RunTelemetry, bind_span_context
from .thread_files import (
    ThreadAttachmentsBackend,
    ThreadGeneratedBackend,
    format_attachment_manifest,
    resolve_task_mount_prefixes,
)

_FATAL_SHARED_MCP_CODES = {
    "invalid_tool",
    "mcp_server_changed",
    "mcp_shared_credential_invalid",
    "mcp_shared_auth_failed",
    "mcp_personal_execution_required",
    "credential_key_missing",
    "credential_key_invalid",
}
_DEFINITE_REJECTION_CODES = {
    "mcp_connection_required",
    "mcp_access_denied",
    "mcp_http_400",
    "mcp_http_422",
    "invalid_tool",
    "action_already_handled",
    "invalid_mcp_url",
    *_FATAL_SHARED_MCP_CODES,
}
_DEFINITE_HTTP_REJECTIONS = {400, 401, 403, 404, 409, 422}


def _branch_thread_id(run: Row) -> str:
    agent_id = run.get("agent_id")
    roster = run.get("active_roster") or ()
    previous = run.get("checkpoint_ref")
    prev_btid = previous.get("branch_thread_id") if isinstance(previous, Mapping) else None
    is_per_agent_prev = isinstance(prev_btid, str) and prev_btid.count(":") >= 2
    if agent_id and (len(roster) >= 2 or is_per_agent_prev):
        return f"{run['thread_id']}:{agent_id}:{run['lease']}"
    return f"{run['thread_id']}:{run['lease']}"


def clone_checkpoint_branch(store: Store, run: Row) -> str:
    """Clone prior lease's checkpoint branch into this lease's isolated PostgreSQL branch."""
    dst_tid = _branch_thread_id(run)
    previous = run.get("checkpoint_ref")
    if not previous or not isinstance(previous, dict) or not previous.get("lease"):
        return dst_tid
    prev_btid = previous.get("branch_thread_id")
    src_tid = (
        str(prev_btid)
        if isinstance(prev_btid, str) and prev_btid
        else f"{run['thread_id']}:{previous['lease']}"
    )
    if src_tid == dst_tid:
        return dst_tid
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO checkpoints (
                   thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                   type, checkpoint, metadata
               )
               SELECT %s, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                      type, checkpoint, metadata
               FROM checkpoints
               WHERE thread_id = %s
               ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id) DO NOTHING""",
            (dst_tid, src_tid),
        )
        db.execute(
            """INSERT INTO checkpoint_blobs (
                   thread_id, checkpoint_ns, channel, version, type, blob
               )
               SELECT %s, checkpoint_ns, channel, version, type, blob
               FROM checkpoint_blobs
               WHERE thread_id = %s
               ON CONFLICT (thread_id, checkpoint_ns, channel, version) DO NOTHING""",
            (dst_tid, src_tid),
        )
        db.execute(
            """INSERT INTO checkpoint_writes (
                   thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
                   channel, type, blob, task_path
               )
               SELECT %s, checkpoint_ns, checkpoint_id, task_id, idx,
                      channel, type, blob, task_path
               FROM checkpoint_writes
               WHERE thread_id = %s
               ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING""",
            (dst_tid, src_tid),
        )
    return dst_tid


def _peer_update_message(
    item: Mapping[str, Any], root: str = "/attachments", read_ok: bool = False
) -> HumanMessage:
    role = str(item.get("role") or "assistant")
    text = str(item.get("text") or "")
    seq = item.get("seq")
    msg_id = f"peer-{seq}" if seq is not None else None
    if role == "assistant":
        name = str(item.get("speaker_name") or item.get("speaker_agent") or "Agent")
        handle = item.get("speaker_handle")
        prefix = f"[Agent {name} (@{handle})]: " if handle else f"[Agent {name}]: "
        return HumanMessage(content=prefix + text, id=msg_id)
    text += format_attachment_manifest(
        item.get("attachments", ()), attachments_root=root, read_file_enabled=read_ok
    )
    uname = str(item.get("speaker_username") or item.get("speaker_user") or "member")
    return HumanMessage(content=f"[Member {uname}]: {text}", id=msg_id)


def _format_handoff_text(item: Mapping[str, Any]) -> str:
    text = str(item.get("text") or "")
    if item.get("trigger_kind") == "agent_handoff" and item.get("triggered_by_agent"):
        name = str(item.get("triggered_by_name") or item["triggered_by_agent"])
        handle = item.get("triggered_by_handle")
        prefix = f"[Handoff from Agent {name} (@{handle})]: " if handle else f"[Handoff from Agent {name}]: "
        return prefix + text
    return text


def seed_messages(
    history: list[Row],
    *,
    current_agent_id: str | None = None,
    attachments_root: str = "/attachments",
    read_file_enabled: bool = True,
) -> list[BaseMessage]:
    messages: list[BaseMessage] = []
    for event in history:
        if event["role"] == "user":
            manifest = format_attachment_manifest(
                event.get("attachments", ()),
                attachments_root=attachments_root,
                read_file_enabled=read_file_enabled,
            )
            messages.append(HumanMessage(content=str(event["text"]) + manifest))
        elif event["role"] == "assistant":
            sp_agent = event.get("speaker_agent")
            if current_agent_id and sp_agent and str(sp_agent) != str(current_agent_id):
                messages.append(_peer_update_message(event))
            else:
                messages.append(AIMessage(content=event["text"]))
        else:
            results = event["results"] if event["role"] == "tool_batch" else [event]
            messages.append(
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": item["name"], "args": item["args"], "id": item["id"]}
                        for item in results
                    ],
                )
            )
            messages.extend(
                ToolMessage(content=item["text"], tool_call_id=item["id"], name=item["name"])
                for item in results
            )
    return messages


def graph_input(
    run: Row,
    *,
    attachments_root: str = "/attachments",
    main_read_file: bool = True,
    interrupt_read_file_by_id: Mapping[str, bool] | None = None,
) -> dict[str, Any] | Command[str]:
    rubric_field: dict[str, Any] = {"rubric": run["rubric"]} if run.get("rubric") else {}
    if not run["checkpoint_ref"]:
        seeded = seed_messages(
            run["history"],
            current_agent_id=str(run["agent_id"]) if run.get("agent_id") else None,
            attachments_root=attachments_root,
            read_file_enabled=main_read_file,
        )
        if run.get("trigger_kind") == "agent_handoff":
            for item in run.get("engine_inputs", ()):
                if item.get("from_work_item"):
                    manifest = format_attachment_manifest(
                        item.get("attachments", ()),
                        attachments_root=attachments_root,
                        read_file_enabled=main_read_file,
                    )
                    seeded.append(
                        HumanMessage(
                            content=_format_handoff_text(item) + manifest,
                            id=f"handoff-{run['id']}",
                        )
                    )
        return {
            "messages": seeded,
            **rubric_field,
        }
    resume_map = run.get("resume_payload")
    if isinstance(resume_map, Mapping) and resume_map:
        resolved = dict(resume_map)
        for iid, value in resume_map.items():
            if isinstance(value, dict) and "member_answer" in value:
                read_ok = (interrupt_read_file_by_id or {}).get(iid, main_read_file)
                resolved[iid] = value["member_answer"] + format_attachment_manifest(
                    value["files"], attachments_root=attachments_root, read_file_enabled=read_ok
                )
        return Command(resume=resolved)
    inputs = run["engine_inputs"]
    if run["interrupt_id"]:
        pending_by_qid = {
            q["question_id"]: q["interrupt_id"]
            for q in run.get("pending_questions", ())
            if q.get("question_id") and q.get("interrupt_id")
        }
        if not pending_by_qid and run.get("question_id") and run.get("answered_interrupt_id"):
            pending_by_qid[run["question_id"]] = run["answered_interrupt_id"]
        if not pending_by_qid and run.get("checkpoint_question_id"):
            pending_by_qid[run["checkpoint_question_id"]] = run["interrupt_id"]
        answer = next(
            (item for item in inputs if item["question_id"] in pending_by_qid),
            None,
        )
        if answer is None:
            raise BusinessToolError("checkpoint_answer_missing")
        target_iid = str(pending_by_qid[answer["question_id"]])
        matched_pq = next(
            (
                q
                for q in run.get("pending_questions", ())
                if q.get("question_id") == answer["question_id"]
            ),
            None,
        )
        target_mcp_srv = matched_pq.get("mcp_server") if isinstance(matched_pq, Mapping) else None
        if target_mcp_srv:
            resume_all_srv = {
                str(q["interrupt_id"]): str(answer["text"])
                for q in run.get("pending_questions", ())
                if q.get("mcp_server") == target_mcp_srv and q.get("interrupt_id")
            }
            if resume_all_srv:
                return Command(resume=resume_all_srv)
        scope_read_ok = (
            interrupt_read_file_by_id.get(target_iid, main_read_file)
            if interrupt_read_file_by_id is not None
            else main_read_file
        )
        manifest = format_attachment_manifest(
            answer.get("attachments", ()),
            attachments_root=attachments_root,
            read_file_enabled=scope_read_ok,
        )
        return Command(resume={target_iid: str(answer["text"]) + manifest})
    peer_msgs: list[BaseMessage] = [
        _peer_update_message(u, attachments_root, main_read_file)
        for u in run.get("peer_updates", ())
    ]
    input_msgs: list[BaseMessage] = []
    for item in inputs:
        msg_id = (
            f"handoff-{run['id']}"
            if item.get("from_work_item") and item.get("trigger_kind") == "agent_handoff"
            else f"input-{item['seq']}"
        )
        input_msgs.append(
            HumanMessage(
                content=_format_handoff_text(item)
                + format_attachment_manifest(
                    item.get("attachments", ()),
                    attachments_root=attachments_root,
                    read_file_enabled=main_read_file,
                ),
                id=msg_id,
            )
        )
    return {
        "messages": [*peer_msgs, *input_msgs],
        **rubric_field,
    }


def _tool_definition(name: str, plugins: dict[str, Row]) -> Row | None:
    if name in plugins:
        return plugins[name]
    if name in TOOL_PARAMS:
        arg, description = TOOL_PARAMS[name]
        return {
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {arg: {"type": "string"}},
                "required": [arg],
            },
        }
    return None


def _extract_candidate_draft(messages: list[Any], start_index: int) -> str | None:
    for msg in reversed(messages[start_index:]):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            text = msg.text.strip()
            if text:
                return text
    return None


def _extract_tool_messages(obj: Any) -> list[ToolMessage]:
    found: list[ToolMessage] = []
    if isinstance(obj, ToolMessage):
        found.append(obj)
    elif isinstance(obj, dict):
        if "messages" in obj:
            found.extend(_extract_tool_messages(obj["messages"]))
        else:
            for val in obj.values():
                found.extend(_extract_tool_messages(val))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found.extend(_extract_tool_messages(item))
    elif isinstance(obj, Command) and obj.update is not None:
        found.extend(_extract_tool_messages(obj.update))
    return found


async def _checkpoint_finished_calls(
    prior_state: Any,
    snap: Any,
    saver: AsyncPostgresSaver,
    thread_id: str,
) -> set[tuple[str, str]]:
    call_to_turn: dict[str, str] = {}
    finished_ids: set[str] = set()

    def scan_messages(messages: Any) -> None:
        for msg in messages or ():
            if isinstance(msg, AIMessage) and msg.id:
                for call in msg.tool_calls:
                    if call.get("id"):
                        call_to_turn[str(call["id"])] = msg.id
            elif isinstance(msg, ToolMessage) and msg.tool_call_id:
                finished_ids.add(msg.tool_call_id)

    def scan_pending(pending_writes: Any) -> None:
        for _, channel, value in pending_writes or ():
            if channel == "messages" or isinstance(
                value, (ToolMessage, Command, dict, list, tuple)
            ):
                for tm in _extract_tool_messages(value):
                    if tm.tool_call_id:
                        finished_ids.add(tm.tool_call_id)

    values = getattr(prior_state, "values", None)
    if isinstance(values, dict):
        scan_messages(values.get("messages", ()))
    for task in getattr(prior_state, "tasks", ()) or ():
        for tm in _extract_tool_messages(getattr(task, "result", None)):
            if tm.tool_call_id:
                finished_ids.add(tm.tool_call_id)
    if snap is not None:
        scan_pending(getattr(snap, "pending_writes", ()))

    seen_ns: set[str] = set()
    async for tup in saver.alist({"configurable": {"thread_id": thread_id}}):
        ns = str(tup.config.get("configurable", {}).get("checkpoint_ns", ""))
        if ns in seen_ns:
            continue
        seen_ns.add(ns)
        chan_vals = tup.checkpoint.get("channel_values") if isinstance(tup.checkpoint, dict) else None
        if isinstance(chan_vals, dict):
            scan_messages(chan_vals.get("messages", ()))
        scan_pending(tup.pending_writes)

    return {(call_to_turn[cid], cid) for cid in finished_ids if cid in call_to_turn}


def _owning_ai_id(runtime: ToolRuntime[None, Any]) -> str | None:
    msgs = runtime.state.get("messages", ()) if isinstance(runtime.state, dict) else ()
    for msg in reversed(msgs):
        if isinstance(msg, AIMessage) and msg.id:
            return str(msg.id)
    return None


def _build_builtin_web_search_tool(store: Store, run: Row) -> BaseTool:
    schema = dict(web_search.DEFINITION["parameters"])

    async def invoke_web_search(
        runtime: ToolRuntime[None, Any],
        **kwargs: Any,
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _owning_ai_id(runtime)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        missing = missing_required_fields(schema, kwargs)
        if missing:
            err = {"error": "missing_required_arguments", "missing": missing}
            await asyncio.to_thread(
                store.tool_call, run, "web_search", kwargs, err, "failed", model_id, call_id, framework=True
            )
            return ToolMessage(
                content=json.dumps(err, ensure_ascii=False),
                tool_call_id=call_id,
                name="web_search",
                status="error",
            )
        try:
            result = await web_search.search(kwargs)
        except (httpx.HTTPError, ValueError, KeyError, Problem) as exc:
            code = (
                f"tool_http_{exc.response.status_code}"
                if isinstance(exc, httpx.HTTPStatusError)
                else exc.code if isinstance(exc, Problem) else "search_unavailable"
            )
            err_body = {"error": code}
            await asyncio.to_thread(
                store.tool_call, run, "web_search", kwargs, err_body, "failed", model_id, call_id, framework=True
            )
            return ToolMessage(
                content=json.dumps({"error": code, "message": str(exc)}, ensure_ascii=False),
                tool_call_id=call_id,
                name="web_search",
                status="error",
            )
        if not await asyncio.to_thread(
            store.tool_call, run, "web_search", kwargs, result, "completed", model_id, call_id, framework=True
        ):
            raise BusinessToolError("superseded")
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_web_search,
        name="web_search",
        description=str(web_search.DEFINITION["description"]),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _build_current_time_tool(store: Store, run: Row) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "zone": {
                "type": "string",
                "description": "IANA time zone identifier such as 'UTC', 'Asia/Shanghai' or 'America/New_York'. Defaults to 'UTC'.",
            }
        },
        "additionalProperties": False,
    }

    async def invoke_current_time(
        runtime: ToolRuntime[None, Any],
        zone: str = "UTC",
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _owning_ai_id(runtime)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        raw_args = {"zone": zone}
        try:
            result = await current_time_lookup(zone)
        except (ValueError, TypeError):
            err = {"error": "invalid_timezone", "zone": str(zone)[:128]}
            await asyncio.to_thread(
                store.tool_call, run, "current_time", raw_args, err, "failed", model_id, call_id, framework=True
            )
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "invalid_timezone",
                        "message": f"Invalid IANA time zone: {str(zone)[:128]}",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="current_time",
                status="error",
            )
        if not await asyncio.to_thread(
            store.tool_call, run, "current_time", raw_args, result, "completed", model_id, call_id, framework=True
        ):
            raise BusinessToolError("superseded")
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_current_time,
        name="current_time",
        description="Read the current time in UTC or a named IANA time zone using the local Worker clock without network access.",
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _build_web_fetch_tool(store: Store, run: Row, budget: RunBudget) -> BaseTool:
    schema = dict(web_fetch.DEFINITION["parameters"])

    async def invoke_web_fetch(
        runtime: ToolRuntime[None, Any],
        url: str = "",
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        model_id = _owning_ai_id(runtime)
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        remaining = budget.deadline - time.monotonic()
        if remaining <= 0:
            raise BusinessToolError("run_deadline")
        raw_args = {"url": url}
        try:
            page = await web_fetch.fetch_public_page(
                url,
                remaining_budget_seconds=remaining,
            )
        except Problem as exc:
            err_body = {"error": exc.code}
            await asyncio.to_thread(
                store.tool_call,
                run,
                "web_fetch",
                raw_args,
                err_body,
                "failed",
                model_id,
                call_id,
                framework=True,
            )
            return ToolMessage(
                content=json.dumps(
                    {"error": exc.code, "message": f"Web fetch rejected ({exc.code})."},
                    ensure_ascii=False,
                ),
                tool_call_id=call_id,
                name="web_fetch",
                status="error",
            )
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "web_fetch",
            raw_args,
            page,
            "completed",
            model_id,
            call_id,
            framework=True,
        ):
            raise BusinessToolError("superseded")
        return json.dumps(page, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke_web_fetch,
        name="web_fetch",
        description=str(web_fetch.DEFINITION["description"]),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _compute_scope_virtual_roots(
    *,
    scope_name: str,
    allowed_system_tools: Collection[str],
    has_skills: bool,
    lazy_mcp_active: bool,
    attachments_root: str,
    generated_root: str,
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
) -> list[str]:
    roots = ["/", "/large_tool_results/", "/conversation_history/"]
    allowed_set = set(allowed_system_tools)
    if allowed_set & {"read_file", "ls", "glob", "grep"}:
        shared_clean = shared_root.rstrip("/") or "/shared"
        roots.append(f"{shared_clean}/")
    if "read_file" in allowed_set:
        att_clean = attachments_root.rstrip("/") or "/attachments"
        gen_clean = generated_root.rstrip("/") or "/generated"
        roots.append(f"{att_clean}/")
        eff_gen_sc = main_gen_scope if scope_name == "main" else scope_name
        roots.append(f"{gen_clean}/{eff_gen_sc}/")
        if has_skills:
            roots.append(f"/skills/{scope_name}/")
        if lazy_mcp_active:
            roots.append(f"/mcp-tools/{scope_name}/")
    return sorted(set(roots))


def _build_scope_extra_system_tools(
    store: Store,
    run: Row,
    system_tools: Sequence[str],
    *,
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
    enabled_external_tools: Sequence[str],
    plugins: Mapping[str, Row],
    bound_skills: Sequence[Row],
    delegates: Sequence[Mapping[str, Any]],
    budget: RunBudget,
    coordinator: ScopeFileCoordinator,
    attachments_root: str,
    generated_root: str,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
    is_main: bool = False,
    completed_calls: Collection[tuple[str, str]] = (),
    raw_version_tools: Sequence[str] = (),
    delivered_input_seqs: Collection[int] | None = None,
    shared_backend: SharedThreadBackend | None = None,
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
    mention_agent_enabled: bool = False,
    peer_agents: Sequence[Mapping[str, Any]] = (),
    hop_index: int = 0,
    max_hops: int = 3,
    staged_handoffs: list[dict[str, Any]] | None = None,
) -> list[BaseTool]:
    chosen = set(system_tools)
    mcp_tool_count = sum(
        1
        for tid in enabled_external_tools
        if tid in plugins
        and "server" in plugins[tid]
        and not tid.startswith("builtin:mcp_resources:")
    )
    lazy_mcp_active = ("read_file" in chosen) and (mcp_tool_count >= LAZY_MCP_THRESHOLD)
    v_roots = _compute_scope_virtual_roots(
        scope_name=scope_name,
        allowed_system_tools=chosen,
        has_skills=bool(bound_skills),
        lazy_mcp_active=lazy_mcp_active,
        attachments_root=attachments_root,
        generated_root=generated_root,
        shared_root=shared_root,
        main_gen_scope=main_gen_scope,
    )
    built: list[BaseTool] = []
    if "web_search" in chosen:
        built.append(_build_builtin_web_search_tool(store, run))
    if "web_fetch" in chosen:
        built.append(_build_web_fetch_tool(store, run, budget))
    if "current_time" in chosen:
        built.append(_build_current_time_tool(store, run))
    if "apply_patch" in chosen:
        built.append(
            build_apply_patch_tool(
                store=store,
                run=run,
                allowed_system_tools=chosen,
                coordinator=coordinator,
                attachments_root=attachments_root,
                generated_root=generated_root,
                shared_backend=shared_backend,
                shared_root=shared_root,
                get_active_checkpoint_ref=get_active_checkpoint_ref,
            )
        )
    if "tool_search" in chosen:
        built.append(
            build_tool_search_tool(
                store=store,
                run=run,
                scope_name=scope_name,
                allowed_system_tools=chosen,
                enabled_external_tools=enabled_external_tools,
                plugins=plugins,
                bound_skills=bound_skills,
                delegates=delegates if not is_child else (),
                lazy_mcp_active=lazy_mcp_active,
                mention_agent_enabled=bool(is_main and mention_agent_enabled),
            )
        )
    if "context_info" in chosen:
        built.append(
            build_context_info_tool(
                store=store,
                run=run,
                scope_name=scope_name,
                agent_id=agent_id,
                agent_name=agent_name,
                agent_version=agent_version,
                is_child=is_child,
                model_name=model_name,
                connection_name=connection_name,
                model_inherited=model_inherited,
                context_window=context_window,
                input_media=input_media,
                virtual_roots=v_roots,
                delegates=delegates,
                allowed_system_tools=chosen,
                budget=budget,
                peer_agents=peer_agents,
                hop_index=hop_index,
                max_hops=max_hops,
            )
        )
    if "read_todos" in chosen:
        built.append(build_read_todos_tool(store=store, run=run))
    if "sleep" in chosen:
        built.append(
            build_sleep_tool(
                store=store,
                run=run,
                scope_name=scope_name,
                budget=budget,
                get_active_checkpoint_ref=get_active_checkpoint_ref,
                is_child=is_child,
                delivered_input_seqs=delivered_input_seqs,
            )
        )
    if is_main:
        if "export_file" in chosen:
            built.append(
                build_export_file_tool(
                    store=store,
                    run=run,
                    allowed_system_tools=chosen,
                    coordinator=coordinator,
                    get_active_checkpoint_ref=get_active_checkpoint_ref,
                    completed_calls=completed_calls,
                    budget=budget,
                    attachments_root=attachments_root,
                    generated_root=generated_root,
                    shared_backend=shared_backend,
                    shared_root=shared_root,
                    main_gen_scope=main_gen_scope,
                )
            )
        if "search_history" in chosen:
            built.append(
                build_search_history_tool(
                    store=store, run=run, read_file_enabled="read_file" in chosen
                )
            )
        if "send_update" in chosen:
            built.append(
                build_send_update_tool(
                    store=store,
                    run=run,
                    get_active_checkpoint_ref=get_active_checkpoint_ref,
                )
            )
        if "rename_thread" in chosen:
            built.append(build_rename_thread_tool(store=store, run=run))
        if (mention_agent_enabled or run.get("peer_calls")) and staged_handoffs is not None:
            built.append(
                build_mention_agent_tool(
                    store=store,
                    run=run,
                    staged_handoffs=staged_handoffs,
                    get_active_checkpoint_ref=get_active_checkpoint_ref,
                )
            )
    built.extend(
        build_mcp_resource_tools(
            store=store,
            run=run,
            scope_name=scope_name,
            version_tools=raw_version_tools or enabled_external_tools,
            catalog_map=plugins,
            budget=budget,
        )
    )
    return built


def _resolve_interrupt_read_file_map(
    prior_state: Any,
    *,
    main_read_ok: bool,
    subagent_read_ok: Mapping[str, bool],
) -> dict[str, bool]:
    out: dict[str, bool] = {}
    values = getattr(prior_state, "values", None)
    last_ai: AIMessage | None = None
    if isinstance(values, Mapping):
        for m in reversed(values.get("messages", ())):
            if isinstance(m, AIMessage) and m.tool_calls:
                last_ai = m
                break
    all_tool_calls = list(last_ai.tool_calls) if last_ai is not None else []

    tasks_list = getattr(prior_state, "tasks", ()) or ()
    for fallback_idx, p_task in enumerate(tasks_list):
        interrupts = getattr(p_task, "interrupts", ()) or ()
        if not interrupts:
            continue
        t_name = str(getattr(p_task, "name", "") or "")
        t_path = getattr(p_task, "path", ())
        call_idx: int | None = None
        if (
            isinstance(t_path, tuple)
            and len(t_path) >= 2
            and t_path[0] == "__pregel_push"
            and isinstance(t_path[1], int)
            and not isinstance(t_path[1], bool)
        ):
            call_idx = t_path[1]
        elif t_name == "tools" and len(tasks_list) == len(all_tool_calls):
            call_idx = fallback_idx
        scope_ok = main_read_ok
        if call_idx is not None and 0 <= call_idx < len(all_tool_calls):
            tc = all_tool_calls[call_idx]
            if tc.get("name") == "task" and isinstance(tc.get("args"), Mapping):
                chosen_sub = str(tc["args"].get("subagent_type") or "general-purpose")
                scope_ok = subagent_read_ok.get(chosen_sub, main_read_ok)
        for intr in interrupts:
            iid = getattr(intr, "id", None)
            if isinstance(iid, str) and iid:
                out[iid] = scope_ok
    return out


async def execute_graph(
    store: Store,
    run: Row,
    chat: ChatModel,
    tool: Callable[[str, Row], Awaitable[object]] | None,
) -> None:
    if await asyncio.to_thread(fail_orphaned_writes, store, run):
        await asyncio.to_thread(store.finish, run, "failed", "tool_outcome_unknown")
        return
    prior_writes, prior_unhashed_tools = await asyncio.to_thread(
        completed_write_signatures, store, run
    )
    prior_completed_calls = await asyncio.to_thread(store.task_completed_tool_calls, run["task"])
    budget = await asyncio.to_thread(RunBudget.from_run, run, store)

    async def saved_result(call_id: str, path: str, lines: int) -> None:
        await asyncio.to_thread(store.saved_tool_result, run, call_id, path, lines)

    async def framework_receipt(
        name: str, status: str, model_id: str, call_id: str, evidence: Row
    ) -> None:
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            name,
            {},
            {},
            status,
            model_id,
            call_id,
            framework=True,
            file_evidence=evidence,
        ):
            raise BusinessToolError("superseded")

    main_system_tools = list(run.get("system_tools", SYSTEM_TOOL_NAMES))
    main_system_tools_raw = run.get("system_tools_raw", SYSTEM_TOOL_NAMES)
    candidates = (
        await asyncio.to_thread(store.delegate_candidates, run)
        if "task" in main_system_tools
        else []
    )
    all_selected_tools = set(run["tools"]).union(*(c["tools"] for c in candidates))
    catalog = await asyncio.to_thread(mcp.catalog, store, run["ws"], include_removed=True)
    remote = {entry["id"]: entry for entry in catalog if entry["id"] in all_selected_tools}
    enabled = [name for name in run["tools"] if name not in remote or remote[name]["active"]]
    plugins = chat.plugins | remote

    def make_business_call(
        allowed_tools: set[str],
        *,
        scope_name: str = "main",
        gen_root_fn: Callable[[], str] | None = None,
    ) -> BusinessCall:
        scoped_run = run | {"tools": list(allowed_tools)}

        async def business_call(
            name: str, args: Row, call_id: str, model_id: str | None
        ) -> object:
            if name not in allowed_tools:
                raise BusinessToolError("invalid_tool")
            definition = _tool_definition(name, plugins)
            if definition is None:
                raise BusinessToolError("invalid_tool")
            if not await asyncio.to_thread(store.renew, run):
                raise BusinessToolError("superseded")

            missing = missing_required_fields(definition.get("parameters"), args)
            if missing:
                err = {"error": "missing_required_arguments", "missing": missing}
                await asyncio.to_thread(
                    store.tool_call, run, name, args, err, "failed", model_id, call_id
                )
                raise RecoverableToolError(
                    "missing_required_arguments",
                    "Missing required arguments: " + ", ".join(missing),
                    details={"missing": missing},
                )

            read_only = bool(definition.get("read_only"))
            call_key: str | None = None
            idempotency_key: str | None = None
            args_hash: str | None = None
            if not read_only:
                call_key, idempotency_key = write_keys(run, name, call_id, model_id, args)
                args_hash = args_digest(args)
                cached, cached_result = await asyncio.to_thread(
                    check_existing_write, store, run, call_key
                )
                if not cached and run.get("resumed_from_run"):
                    cached, cached_result = await asyncio.to_thread(
                        check_existing_write_across_rerun_chain,
                        store,
                        run,
                        name,
                        call_id,
                        model_id,
                        args,
                    )
                if cached:
                    if isinstance(cached_result, Mapping) and cached_result.get(
                        TERMINAL_WRITE_ERROR_KEY
                    ):
                        term_err = str(cached_result[TERMINAL_WRITE_ERROR_KEY])
                        await asyncio.to_thread(
                            store.tool_call,
                            run,
                            name,
                            args,
                            {"error": term_err},
                            "failed",
                            model_id,
                            call_id,
                        )
                        raise BusinessToolError(term_err)
                    await asyncio.to_thread(
                        reconcile_cached_write_receipt,
                        store,
                        run,
                        name,
                        args,
                        cached_result,
                        call_id,
                        model_id,
                    )
                    return cached_result
                if (name, args_hash) in prior_writes or name in prior_unhashed_tools:
                    await asyncio.to_thread(
                        store.tool_call,
                        run,
                        name,
                        args,
                        {"error": "write_replay_ambiguous"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("write_replay_ambiguous")

            remaining = budget.deadline - time.monotonic()
            if remaining <= 0:
                raise BusinessToolError("run_deadline")

            await asyncio.to_thread(store.trace, run, "tool_request", {"name": name, "id": call_id})
            reserved = False
            cached_hit = False

            async def reserve_before_send() -> tuple[bool, object | None] | None:
                nonlocal reserved, cached_hit
                if budget.deadline - time.monotonic() <= 0:
                    raise BusinessToolError("run_deadline")
                if call_key is not None and idempotency_key is not None and not reserved:
                    is_new, existing_val = await asyncio.to_thread(
                        reserve_write, store, run, call_key, name, idempotency_key, args_hash
                    )
                    if not is_new:
                        cached_hit = True
                        return True, existing_val
                    reserved = True
                    if budget.deadline - time.monotonic() <= 0:
                        await asyncio.to_thread(release_write, store, run["task"], call_key)
                        reserved = False
                        raise BusinessToolError("run_deadline")
                return None

            try:
                result: object
                if name in remote:
                    if run.get("declined_mcp_server") == remote[name]["server"] or remote[name][
                        "server"
                    ] in run.get("declined_mcp_servers", ()):
                        return {"status": "declined"}
                    async def call_mcp() -> object:
                        params = inspect.signature(mcp.invoke).parameters
                        cur_gen_root = gen_root_fn() if gen_root_fn is not None else "/generated"
                        if "idempotency_key" in params:
                            extra_kw: dict[str, Any] = {}
                            if "scope_name" in params:
                                extra_kw["scope_name"] = scope_name
                            if "generated_root" in params:
                                extra_kw["generated_root"] = cur_gen_root
                            return await mcp.invoke(
                                store,
                                scoped_run,
                                remote[name],
                                args,
                                idempotency_key=idempotency_key,
                                before_call=reserve_before_send,
                                **extra_kw,
                            )
                        cached_res = await reserve_before_send()
                        if cached_res is not None:
                            return cached_res[1]
                        return await mcp.invoke(store, scoped_run, remote[name], args)

                    try:
                        result = await call_mcp()
                    except Problem as exc:
                        if exc.code != "mcp_connection_required":
                            raise
                        if reserved and call_key is not None:
                            await asyncio.to_thread(release_write, store, run["task"], call_key)
                            reserved = False
                        if run.get("mode") == "channel" and not await asyncio.to_thread(
                            store.can_access_task, run["ws"], run["author"], run["task"]
                        ):
                            raise BusinessToolError("mcp_connection_required") from exc
                        answer = interrupt(
                            {
                                "text": "Personal connection required: "
                                + remote[name]["server_name"],
                                "mcp_server": remote[name]["server"],
                            }
                        )
                        if answer != "Connection authorized":
                            return {"status": "declined"}
                        result = await call_mcp()
                else:
                    if tool is None:
                        raise ValueError("invalid_tool")
                    cached_res = await reserve_before_send()
                    if cached_res is not None:
                        return cached_res[1]
                    result = await tool(name, args)
                if cached_hit:
                    if isinstance(result, Mapping) and result.get(TERMINAL_WRITE_ERROR_KEY):
                        term_err_c = str(result[TERMINAL_WRITE_ERROR_KEY])
                        await asyncio.to_thread(
                            store.tool_call,
                            run,
                            name,
                            args,
                            {"error": term_err_c},
                            "failed",
                            model_id,
                            call_id,
                        )
                        raise BusinessToolError(term_err_c)
                    await asyncio.to_thread(
                        reconcile_cached_write_receipt,
                        store,
                        run,
                        name,
                        args,
                        result,
                        call_id,
                        model_id,
                    )
                    return result
                if call_key is not None:
                    await asyncio.to_thread(complete_write, store, run["task"], call_key, result)
            except (httpx.HTTPError, ValueError, KeyError, Problem) as exc:
                code = (
                    f"tool_http_{exc.response.status_code}"
                    if isinstance(exc, httpx.HTTPStatusError)
                    else exc.code if isinstance(exc, Problem) else "tool_failed"
                )
                if code == "mcp_invalid_image_output":
                    if reserved and call_key is not None:
                        await asyncio.to_thread(
                            complete_write,
                            store,
                            run["task"],
                            call_key,
                            {
                                TERMINAL_WRITE_ERROR_KEY: "mcp_invalid_image_output",
                                "error": "mcp_invalid_image_output",
                            },
                        )
                        reserved = False
                    await asyncio.to_thread(
                        store.tool_call,
                        run,
                        name,
                        args,
                        {"error": "mcp_invalid_image_output"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("mcp_invalid_image_output") from exc
                if read_only and code not in _FATAL_SHARED_MCP_CODES:
                    await asyncio.to_thread(
                        store.tool_call,
                        run,
                        name,
                        args,
                        {"error": code},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise RecoverableToolError(code, str(exc)) from exc
                definite = (
                    (
                        isinstance(exc, Problem)
                        and exc.definite
                        and exc.code in _DEFINITE_REJECTION_CODES
                    )
                    or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code in _DEFINITE_HTTP_REJECTIONS
                    )
                )
                if reserved and call_key is not None and not definite:
                    await asyncio.to_thread(mark_uncertain, store, run["task"], call_key)
                    await asyncio.to_thread(
                        store.tool_call,
                        run,
                        name,
                        args,
                        {"error": "tool_outcome_unknown"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("tool_outcome_unknown") from exc
                if reserved and call_key is not None:
                    await asyncio.to_thread(release_write, store, run["task"], call_key)
                await asyncio.to_thread(
                    store.tool_call, run, name, args, {"error": code}, "failed", model_id, call_id
                )
                raise BusinessToolError(code) from exc

            if not await asyncio.to_thread(
                store.tool_call, run, name, args, result, "completed", model_id, call_id
            ):
                raise BusinessToolError("superseded")
            return result

        return business_call

    branch_tid = _branch_thread_id(run)
    config: RunnableConfig = {"configurable": {"thread_id": branch_tid}}
    telemetry = RunTelemetry.from_run(store, run)
    if telemetry.watchdog is not None:
        await asyncio.to_thread(
            store.update_watchdog_summary, run, telemetry.watchdog.summary()
        )
    main_ctx_win = int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW)
    model = MeteredChatModel(
        http=chat.http,
        base_url=chat.base,
        api_key=SecretStr(chat.key) if chat.key else None,
        model_name=run["model"],
        store=store,
        run=run,
        budget=budget,
        telemetry=telemetry,
        profile={"max_input_tokens": main_ctx_win},
    )
    grader_model: MeteredChatModel | None = None
    rubric_evaluations: list[Row] = []
    if run.get("rubric"):
        grader_model = MeteredChatModel(
            http=chat.http,
            base_url=chat.base,
            api_key=SecretStr(chat.key) if chat.key else None,
            model_name=run["model"],
            store=store,
            run=run,
            budget=budget,
            telemetry=telemetry,
            stage="grader",
            fallback_stage="fallback",
            profile={"max_input_tokens": main_ctx_win},
        )

    def on_rubric_eval(evaluation: RubricEvaluation) -> None:
        ev = dict(evaluation)
        rubric_evaluations.append(ev)
        store.trace(run, "rubric_evaluation", ev)

    main_read_ok = "read_file" in main_system_tools
    instructions = execution_instructions(run["instructions"])
    selected_skills = await asyncio.to_thread(skills.bound, store, run)
    skill_mount = SkillBackend(store, run, selected_skills) if selected_skills else None
    subagent_names = specialist_subagent_names(candidates)
    if candidates and "task" in main_system_tools:
        listed = ", ".join(
            f"{c['name']} (`{subagent_names[str(c['id'])]}`)" for c in candidates
        )
        instructions += (
            f"\nConfigured workspace specialists (delegate via `task` with `subagent_type`, "
            f"dispatching independent work in parallel when helpful): {listed}."
        )

    main_sys_raw_seq: Sequence[str] | None = (
        None
        if main_system_tools_raw is None
        else [str(x) for x in main_system_tools_raw]
    )
    legacy_checkpoint_ai_ids: set[str] = set()
    is_checkpoint_resume = bool(
        run.get("rerun_from_checkpoint") or run.get("takeover_active_checkpoint")
    )

    failed_ref: Row | None = None
    candidate_draft: str | None = None
    try:
        await asyncio.to_thread(clone_checkpoint_branch, store, run)
        async with mcp.run_sessions(), store.db.async_checkpointer_pool() as pg_pool:
            saver = AsyncPostgresSaver(pg_pool)
            initial_snap = await saver.aget_tuple(config)
            existing_state_paths: set[str] = set()
            if initial_snap is not None:
                ch_vals = initial_snap.checkpoint.get("channel_values")
                if isinstance(ch_vals, Mapping) and isinstance(ch_vals.get("files"), Mapping):
                    existing_state_paths = {
                        str(k) for k, v in ch_vals["files"].items() if v is not None
                    }
            attachments_root, generated_root = await asyncio.to_thread(
                resolve_task_mount_prefixes,
                store,
                str(run["task"]),
                existing_state_paths=existing_state_paths,
            )
            shared_root = await asyncio.to_thread(
                resolve_shared_mount_prefix,
                store,
                str(run["task"]),
                existing_state_paths=existing_state_paths,
            )
            shared_backend = SharedThreadBackend(
                store=store,
                run=run,
                mount_prefix=shared_root,
            )
            active_roster = list(run.get("active_roster") or ())
            is_multi_agent = len(active_roster) >= 2
            main_gen_scope = (
                f"main-{run['agent_id']}"
                if (is_multi_agent and run.get("agent_id"))
                else "main"
            )
            mention_agent_enabled = bool(is_multi_agent and main_system_tools)
            max_hops = team_max_hops()
            hop_index = int(run.get("hop_index") or 0)
            staged_handoffs: list[dict[str, Any]] = []
            if is_multi_agent:
                peer_desc = ", ".join(
                    f"{p.get('name', p.get('agent_id'))} (@{p['handle']})"
                    for p in active_roster
                    if str(p.get("agent_id") or p.get("id")) != str(run.get("agent_id") or "")
                )
                instructions += (
                    f"\nShared thread roster peers: {peer_desc}. "
                    f"Thread-shared files live under `{shared_root}/`. "
                    + (
                        f"Use `mention_agent` (remaining hops: {max(0, max_hops - hop_index)}/{max_hops}) "
                        "with wait=true to get peer results before continuing, or omit wait to hand off "
                        "on success. Writing `@handle` in plain reply prose "
                        "does not trigger another Agent."
                        if mention_agent_enabled
                        else "Writing `@handle` in plain reply prose does not trigger another Agent."
                    )
                )

            async def get_active_checkpoint_ref() -> dict[str, Any] | None:
                cur_snap = await saver.aget_tuple(config)
                if cur_snap is None:
                    return None
                cp_id = cur_snap.checkpoint.get("id")
                if not cp_id:
                    return None
                ref_out: dict[str, Any] = {
                    "lease": str(run["lease"]),
                    "checkpoint_id": str(cp_id),
                    "branch_thread_id": branch_tid,
                }
                if shared_backend.last_seen_revisions:
                    ref_out["shared_revisions"] = dict(shared_backend.last_seen_revisions)
                return ref_out

            peer_supplements = (
                tuple(
                    _peer_update_message(u, attachments_root, main_read_ok)
                    for u in run.get("peer_updates", ())
                )
                if (run["interrupt_id"] or run.get("resume_payload")) and not run.get("peer_resume")
                else ()
            )
            supplements = peer_supplements + tuple(
                HumanMessage(
                    content=str(item["text"])
                    + format_attachment_manifest(
                        item.get("attachments", ()),
                        attachments_root=attachments_root,
                        read_file_enabled=main_read_ok,
                    ),
                    id=f"input-{item['seq']}",
                )
                for item in run["engine_inputs"]
                if (run["interrupt_id"] or run.get("resume_payload")) and item["question_id"] is None
            )

            live_delivered_seqs: set[int] = {
                int(item["seq"])
                for item in run.get("engine_inputs", ())
                if not (run["interrupt_id"] or run.get("resume_payload"))
                or item.get("question_id") is not None
            }

            async def poll_live_supplements() -> list[HumanMessage]:
                rows = await asyncio.to_thread(store.peek_eligible_live_supplements, run)
                for r in rows:
                    live_delivered_seqs.add(int(r["seq"]))
                return [
                    HumanMessage(
                        content=str(r["text"])
                        + format_attachment_manifest(
                            r.get("attachments", ()),
                            attachments_root=attachments_root,
                            read_file_enabled=main_read_ok,
                        ),
                        id=f"input-{r['seq']}",
                    )
                    for r in rows
                ]

            conversation = ConversationMiddleware(supplements)
            if hasattr(conversation, "poll_live_supplements"):
                conversation.poll_live_supplements = poll_live_supplements

            main_file_coordinator = ScopeFileCoordinator()
            gp_file_coordinator = ScopeFileCoordinator()
            gp_sys_tools = effective_scope_system_tools(main_system_tools, is_child=True)
            subagent_read_ok: dict[str, bool] = {
                "general-purpose": ("read_file" in gp_sys_tools)
            }
            delegate_descriptors: list[dict[str, Any]] = [
                {
                    "subagent_type": "general-purpose",
                    "name": "general-purpose",
                    "model": str(run["model"]),
                    "model_inherited": True,
                    "description": "Built-in general-purpose subagent inheriting parent non-main tools.",
                }
            ]
            for cand_meta in candidates:
                c_id_m = str(cand_meta["id"])
                c_bind_m = cand_meta["model_binding"]
                c_summary_m = str(cand_meta["instructions"]).strip().splitlines()[0][:240]
                delegate_descriptors.append(
                    {
                        "subagent_type": subagent_names[c_id_m],
                        "name": str(cand_meta["name"]),
                        "model": str(c_bind_m["model"]),
                        "model_inherited": not bool(
                            cand_meta.get("model") or cand_meta.get("model_connection")
                        ),
                        "description": c_summary_m,
                    }
                )

            specialists: list[SpecialistDefinition] = []
            for candidate in candidates:
                cid = str(candidate["id"])
                cver = int(candidate["version"])
                sub_bind = candidate["model_binding"]
                if sub_bind.get("revision") is not None:
                    sub_base, sub_key = await asyncio.to_thread(
                        provider, store, sub_bind["revision"]
                    )
                else:
                    sub_base, sub_key = chat.default_base, chat.default_key
                sub_run = {
                    **run,
                    "agent_id": cid,
                    "version": cver,
                    "tools": list(candidate["tools"]),
                    "model": sub_bind["model"],
                    "revision": sub_bind.get("revision"),
                    "context_window": sub_bind.get("context_window"),
                    "input_media": sub_bind.get("input_media", []),
                    "connection_id": sub_bind.get("connection_id"),
                    "connection_name": sub_bind.get("connection_name"),
                    "api_compatibility": candidate["api_compatibility"],
                    "reasoning_enabled": candidate["reasoning_enabled"],
                    "default_reasoning_effort": candidate["reasoning_effort"],
                    "fallback_model_connection": candidate["fallback_model_connection"],
                }
                sub_ctx_win = int(sub_bind.get("context_window") or DEFAULT_CONTEXT_WINDOW)
                sub_model = MeteredChatModel(
                    http=chat.http,
                    base_url=sub_base,
                    api_key=SecretStr(sub_key) if sub_key else None,
                    model_name=sub_bind["model"],
                    store=store,
                    run=sub_run,
                    budget=budget,
                    telemetry=telemetry,
                    stage=f"sub:{cid}",
                    fallback_stage=f"sub_fallback:{cid}",
                    profile={"max_input_tokens": sub_ctx_win},
                )
                sub_skills = await asyncio.to_thread(skills.bound, store, sub_run)
                sub_skill_mount = (
                    SkillBackend(store, sub_run, sub_skills) if sub_skills else None
                )
                sub_enabled = [
                    name
                    for name in candidate["tools"]
                    if name not in remote or remote[name]["active"]
                ]
                sub_sys_tools = tuple(
                    str(x) for x in candidate.get("system_tools", SYSTEM_TOOL_NAMES)
                )
                eff_sub_sys = effective_scope_system_tools(list(sub_sys_tools), is_child=True)
                subagent_read_ok[subagent_names[cid]] = "read_file" in eff_sub_sys
                raw_sub_sys = candidate.get("system_tools_raw", SYSTEM_TOOL_NAMES)
                sub_sys_raw_tuple = (
                    None if raw_sub_sys is None else tuple(str(x) for x in raw_sub_sys)
                )
                sub_coord = ScopeFileCoordinator()
                sub_extra_sys = tuple(
                    _build_scope_extra_system_tools(
                        store,
                        sub_run,
                        eff_sub_sys,
                        scope_name=f"sub-{cid}",
                        agent_id=cid,
                        agent_name=str(candidate["name"]),
                        agent_version=cver,
                        is_child=True,
                        model_name=str(sub_bind["model"]),
                        connection_name=(
                            str(sub_bind["connection_name"])
                            if sub_bind.get("connection_name")
                            else None
                        ),
                        model_inherited=not bool(
                            candidate.get("model") or candidate.get("model_connection")
                        ),
                        context_window=int(
                            sub_bind.get("context_window") or DEFAULT_CONTEXT_WINDOW
                        ),
                        input_media=list(sub_bind.get("input_media") or ()),
                        enabled_external_tools=sub_enabled,
                        plugins=plugins,
                        bound_skills=sub_skills,
                        delegates=(),
                        budget=budget,
                        coordinator=sub_coord,
                        attachments_root=attachments_root,
                        generated_root=generated_root,
                        get_active_checkpoint_ref=get_active_checkpoint_ref,
                        is_main=False,
                        raw_version_tools=list(candidate["tools"]),
                        delivered_input_seqs=live_delivered_seqs,
                        shared_backend=shared_backend,
                        shared_root=shared_root,
                        main_gen_scope=main_gen_scope,
                        mention_agent_enabled=False,
                        peer_agents=active_roster,
                        hop_index=hop_index,
                        max_hops=max_hops,
                    )
                )
                summary = str(candidate["instructions"]).strip().splitlines()[0][:240]
                specialists.append(
                    SpecialistDefinition(
                        agent_id=cid,
                        subagent_name=subagent_names[cid],
                        display_name=str(candidate["name"]),
                        description=(
                            f"{candidate['name']}: {summary}"
                            if summary
                            else str(candidate["name"])
                        ),
                        instructions=execution_instructions(str(candidate["instructions"])),
                        model=sub_model,
                        enabled=sub_enabled,
                        call=make_business_call(
                            set(sub_enabled),
                            scope_name=f"sub-{cid}",
                            gen_root_fn=lambda: generated_root,
                        ),
                        skill_mount=sub_skill_mount,
                        watchdog_mode=str(candidate.get("watchdog_mode") or "inherit"),
                        system_tools=sub_sys_tools,
                        system_tools_raw=sub_sys_raw_tuple,
                        extra_base_tools=sub_extra_sys,
                        file_coordinator=sub_coord,
                        compact_context=(store, sub_run),
                    )
                )

            main_agent_name = str(run.get("agent_name") or run.get("agent_id") or "Agent")
            main_extra_sys = _build_scope_extra_system_tools(
                store,
                run,
                main_system_tools,
                scope_name="main",
                agent_id=str(run.get("agent_id") or "general"),
                agent_name=main_agent_name,
                agent_version=int(run.get("version") or 1),
                is_child=False,
                model_name=str(run["model"]),
                connection_name=(
                    str(run["connection_name"]) if run.get("connection_name") else None
                ),
                model_inherited=(run.get("revision") is None),
                context_window=int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW),
                input_media=list(run.get("input_media") or ()),
                enabled_external_tools=enabled,
                plugins=plugins,
                bound_skills=selected_skills,
                delegates=delegate_descriptors if "task" in main_system_tools else (),
                budget=budget,
                coordinator=main_file_coordinator,
                attachments_root=attachments_root,
                generated_root=generated_root,
                get_active_checkpoint_ref=get_active_checkpoint_ref,
                is_main=True,
                completed_calls=prior_completed_calls,
                raw_version_tools=list(run["tools"]),
                delivered_input_seqs=live_delivered_seqs,
                shared_backend=shared_backend,
                shared_root=shared_root,
                main_gen_scope=main_gen_scope,
                mention_agent_enabled=mention_agent_enabled,
                peer_agents=active_roster,
                hop_index=hop_index,
                max_hops=max_hops,
                staged_handoffs=staged_handoffs,
            )
            gp_extra_sys = _build_scope_extra_system_tools(
                store,
                run,
                gp_sys_tools,
                scope_name="main",
                agent_id="general-purpose",
                agent_name="general-purpose",
                agent_version=int(run.get("version") or 1),
                is_child=True,
                model_name=str(run["model"]),
                connection_name=(
                    str(run["connection_name"]) if run.get("connection_name") else None
                ),
                model_inherited=True,
                context_window=int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW),
                input_media=list(run.get("input_media") or ()),
                enabled_external_tools=enabled,
                plugins=plugins,
                bound_skills=selected_skills,
                delegates=(),
                budget=budget,
                coordinator=gp_file_coordinator,
                attachments_root=attachments_root,
                generated_root=generated_root,
                get_active_checkpoint_ref=get_active_checkpoint_ref,
                is_main=False,
                raw_version_tools=list(run["tools"]),
                delivered_input_seqs=live_delivered_seqs,
                shared_backend=shared_backend,
                shared_root=shared_root,
                main_gen_scope=main_gen_scope,
                mention_agent_enabled=False,
                peer_agents=active_roster,
                hop_index=hop_index,
                max_hops=max_hops,
            )
            extra_routes = {
                f"{attachments_root}/": ThreadAttachmentsBackend(
                    store, str(run["task"]), attachments_root
                ),
                f"{generated_root}/": ThreadGeneratedBackend(
                    store, str(run["task"]), generated_root
                ),
                f"{shared_root}/": shared_backend,
            }
            graph = build_graph(
                model,
                instructions,
                enabled,
                plugins,
                make_business_call(
                    set(enabled),
                    scope_name=main_gen_scope,
                    gen_root_fn=lambda: generated_root,
                ),
                saver,
                framework_receipt=framework_receipt,
                saved_result=saved_result,
                skill_mount=skill_mount,
                extra_routes=extra_routes,
                specialists=specialists,
                budget=budget,
                conversation=conversation,
                grader_model=grader_model,
                tool_receipts_loader=lambda: store.task_business_receipts(run["task"]),
                on_rubric_evaluation=on_rubric_eval if grader_model is not None else None,
                completed_calls=prior_completed_calls,
                telemetry=telemetry,
                is_rerun=is_checkpoint_resume,
                system_tools=main_system_tools,
                system_tools_raw=main_sys_raw_seq,
                extra_system_tools=main_extra_sys,
                replay_only=frozenset() if mention_agent_enabled else frozenset({"mention_agent"}),
                gp_extra_system_tools=gp_extra_sys,
                attachments_root=attachments_root,
                generated_root=generated_root,
                shared_root=shared_root,
                main_gen_scope=main_gen_scope,
                legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
                main_file_coordinator=main_file_coordinator,
                gp_file_coordinator=gp_file_coordinator,
                compact_context=(store, run),
                get_active_checkpoint_ref=get_active_checkpoint_ref,
            )
            prior_state = await graph.aget_state(config)
            last_prior_ai_id: str | None = None
            for p_msg in prior_state.values.get("messages", ()):
                if isinstance(p_msg, AIMessage) and p_msg.id:
                    legacy_checkpoint_ai_ids.add(str(p_msg.id))
                    last_prior_ai_id = str(p_msg.id)
            prior_snap = await saver.aget_tuple(config)
            if is_checkpoint_resume and prior_snap is not None:
                rehydrate_turn_overlay_from_pending_writes(
                    main_file_coordinator,
                    getattr(prior_snap, "pending_writes", None),
                    owning_turn_id=last_prior_ai_id,
                )
            prior_completed_calls.update(
                await _checkpoint_finished_calls(
                    prior_state, prior_snap, saver, branch_tid
                )
            )
            interrupt_read_map = _resolve_interrupt_read_file_map(
                prior_state,
                main_read_ok=main_read_ok,
                subagent_read_ok=subagent_read_ok,
            )
            inputs: dict[str, Any] | Command[str] | None = (
                None
                if is_checkpoint_resume
                else graph_input(
                    run,
                    attachments_root=attachments_root,
                    main_read_file=main_read_ok,
                    interrupt_read_file_by_id=interrupt_read_map,
                )
            )
            prior_count = len(prior_state.values.get("messages", ()))
            if inputs is None and not prior_state.next:
                inputs = graph_input(
                    run,
                    attachments_root=attachments_root,
                    main_read_file=main_read_ok,
                    interrupt_read_file_by_id=interrupt_read_map,
                )
            if isinstance(inputs, dict) and prior_count == 0:
                prior_count = len(inputs.get("messages", ()))

            try:
                with bind_span_context(telemetry.root_context()):
                    result = await graph.ainvoke(inputs, config, durability="sync")
            except Exception as inner_exc:
                if not (isinstance(inner_exc, BusinessToolError) and str(inner_exc) == "superseded"):
                    snap = await saver.aget_tuple(config)
                    st = await graph.aget_state(config)
                    if snap is not None and st.next:
                        failed_ref = {
                            "lease": run["lease"],
                            "checkpoint_id": snap.checkpoint["id"],
                            "branch_thread_id": branch_tid,
                            **(
                                {"shared_revisions": dict(shared_backend.last_seen_revisions)}
                                if shared_backend.last_seen_revisions
                                else {}
                            ),
                        }
                    candidate_draft = _extract_candidate_draft(
                        list(st.values.get("messages", ())),
                        prior_count,
                    )
                raise

            checkpoint = await saver.aget_tuple(config)
            if checkpoint is None:
                raise RuntimeError("Deep Agents did not persist the executed thread")
            ref = {
                "lease": run["lease"],
                "checkpoint_id": checkpoint.checkpoint["id"],
                "branch_thread_id": branch_tid,
                **(
                    {"shared_revisions": dict(shared_backend.last_seen_revisions)}
                    if shared_backend.last_seen_revisions
                    else {}
                ),
            }
            pending = result.get("__interrupt__", ())
            cancel_ref = None
            if pending and (
                run.get("trigger_kind") == "agent_handoff"
                or any(
                    isinstance(it.value, dict) and it.value.get("kind") == "peer_wait"
                    for it in pending
                )
            ):
                from langgraph.checkpoint.base import empty_checkpoint

                # Materialize completed parallel siblings but schedule no graph nodes.
                snapshot = await graph.aget_state(config)
                clean = empty_checkpoint()
                values = dict(snapshot.values)
                history = list(values.get("messages", ()))
                last_ai = next((m for m in reversed(history) if isinstance(m, AIMessage)), None)
                if last_ai:
                    finished = {
                        m.tool_call_id
                        for m in history[history.index(last_ai) + 1 :]
                        if isinstance(m, ToolMessage)
                    }
                    for call in last_ai.tool_calls:
                        if call["id"] not in finished:
                            history.append(
                                ToolMessage(
                                    content="Cancelled",
                                    tool_call_id=str(call["id"]),
                                    name=call["name"],
                                )
                            )
                values["messages"] = history
                clean["channel_values"] = values
                clean["channel_versions"] = {
                    key: saver.get_next_version(None, None) for key in values
                }
                cancellation_lease = uid()
                cancellation_tid = f"{run['thread_id']}:{run['agent_id']}:{cancellation_lease}"
                await saver.aput(
                    {"configurable": {"thread_id": cancellation_tid, "checkpoint_ns": ""}},
                    clean,
                    {"source": "update", "step": 0, "parents": {}},
                    clean["channel_versions"],
                )
                cancel_ref = {
                    **ref,
                    "lease": cancellation_lease,
                    "branch_thread_id": cancellation_tid,
                    "checkpoint_id": clean["id"],
                }
            input_seq = None
            delivered = {item.id for item in result["messages"]}
            delivered_seqs: set[int] = {
                int(mid.removeprefix("input-"))
                for mid in delivered
                if isinstance(mid, str)
                and mid.startswith("input-")
                and mid.removeprefix("input-").isdigit()
            }
            for item in run.get("engine_inputs", ()):
                iseq = int(item["seq"])
                if not pending or item.get("question_id") is not None or f"input-{iseq}" in delivered:
                    delivered_seqs.add(iseq)
            if pending and any(m.id not in delivered for m in supplements):
                input_seq = run["checkpoint_input_seq"]

            prior_qids = {
                q["interrupt_id"]: q["question_id"]
                for q in run.get("pending_questions", ())
                if q.get("interrupt_id") and q.get("question_id")
            }
            questions: list[Row] = []
            peer_calls: list[Row] = []
            for item in pending:
                val = item.value
                if isinstance(val, dict) and val.get("kind") == "peer_wait":
                    # Preserve model order even if parallel sibling receipts finish out of order.
                    order = next(
                        (
                            [str(c["id"]) for c in msg.tool_calls]
                            for msg in reversed(result["messages"])
                            if isinstance(msg, AIMessage) and msg.id == val.get("model_turn")
                        ),
                        [],
                    )
                    peer_calls.append({**val, "interrupt_id": item.id, "call_order": order})
                    continue
                q_text = val["text"] if isinstance(val, dict) else str(val)
                q_opts = val.get("options") if isinstance(val, dict) else None
                q_srv = val.get("mcp_server") if isinstance(val, dict) else None
                q_entry: Row = {
                    "question_id": prior_qids.get(item.id) or uid(),
                    "interrupt_id": item.id,
                    "text": q_text,
                    "options": list(q_opts) if isinstance(q_opts, list) else [],
                    "mcp_server": q_srv,
                }
                if isinstance(val, dict) and val.get("kind") == "watchdog":
                    q_entry["kind"] = "watchdog"
                    if isinstance(val.get("option_defs"), list):
                        q_entry["option_defs"] = list(val["option_defs"])
                    if isinstance(val.get("watchdog"), dict):
                        q_entry["watchdog"] = dict(val["watchdog"])
                elif isinstance(val, dict) and val.get("kind") == "rename_thread":
                    q_entry["kind"] = "rename_thread"
                    q_entry["proposed_title"] = val.get("proposed_title")
                    q_entry["title_revision"] = val.get("title_revision")
                    q_entry["owner"] = val.get("owner")
                questions.append(q_entry)

            rubric_summary: Row | None = None
            if peer_calls and not questions:
                state, text, options, interrupt_id = "awaiting_children", "", None, None
            elif questions:
                first = questions[0]
                state = "awaiting_children" if peer_calls else "waiting"
                text = str(first["text"])
                options = first["options"] or None
                interrupt_id = str(first["interrupt_id"])
                if first.get("kind") == "watchdog" and telemetry.watchdog is not None:
                    wd_q = (
                        dict(first["watchdog"])
                        if isinstance(first.get("watchdog"), dict)
                        else {}
                    )
                    telemetry.watchdog.record_confirmed_action(
                        decision_id=str(wd_q.get("decision_id") or uid()),
                        action="pause",
                        reason=str(wd_q.get("reason") or "repeat_error"),
                        stage="agent",
                        outcome="waiting",
                    )
            else:
                state = "completed"
                text = result["messages"][-1].text
                options = None
                interrupt_id = None
                if rubric_evaluations:
                    last_eval = rubric_evaluations[-1]
                    res_code = last_eval.get("result")
                    unverified = bool(
                        last_eval.get("unverified")
                        or res_code in {"grader_error", "max_iterations_reached", "failed"}
                    )
                    rubric_summary = {
                        "rubric_result": res_code,
                        **({"unverified": True} if unverified else {}),
                    }

        suppress_msg = bool(run.get("mode") == "rename_confirm" and state == "waiting")
        await asyncio.to_thread(
            store.finish,
            run,
            state,
            text,
            checkpoint_ref=ref,
            checkpoint_input_seq=input_seq,
            interrupt_id=interrupt_id,
            question_options=options,
            pending_questions=questions or None,
            rubric_summary=rubric_summary,
            watchdog_summary=telemetry.watchdog.summary()
            if telemetry.watchdog is not None
            else None,
            delivered_input_seqs=delivered_seqs,
            suppress_message=suppress_msg or bool(peer_calls and not questions),
            peer_calls=peer_calls,
            cancel_checkpoint=cancel_ref,
            staged_handoffs=staged_handoffs if state == "completed" else None,
        )
    except Exception as exc:
        if isinstance(exc, BusinessToolError):
            code = str(exc)
            if code == "superseded":
                return
            partial = exc.partial_text or candidate_draft
        elif isinstance(exc, GraphRecursionError):
            code = "step_limit"
            partial = candidate_draft
        elif not database_busy(exc):
            code = run_failure_code(exc)
            partial = candidate_draft
        else:
            raise
        await asyncio.to_thread(
            store.finish,
            run,
            "failed",
            code,
            partial_text=partial,
            failed_checkpoint_ref=failed_ref,
            watchdog_summary=telemetry.watchdog.summary()
            if telemetry.watchdog is not None
            else None,
        )
