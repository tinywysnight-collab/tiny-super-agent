"""Run a bound Agent version on a lease-private branch of its thread checkpoint."""

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from deepagents.middleware.rubric import RubricEvaluation
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command, interrupt
from pydantic import SecretStr

from . import mcp_connections as mcp
from . import skills, web_search
from .deep_graph import (
    BusinessCall,
    ConversationMiddleware,
    SpecialistDefinition,
    build_graph,
    specialist_subagent_names,
)
from .deep_model import BusinessToolError, MeteredChatModel, RunBudget
from .model_connections import provider
from .pending_writes import (
    RecoverableToolError,
    args_digest,
    check_existing_write,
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
from .skill_backend import SkillBackend
from .store import Problem, Row, Store, uid
from .telemetry import RunTelemetry, bind_span_context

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


def clone_checkpoint_branch(store: Store, run: Row) -> str:
    """Clone prior lease's checkpoint branch into this lease's isolated PostgreSQL branch."""
    dst_tid = f"{run['thread_id']}:{run['lease']}"
    previous = run.get("checkpoint_ref")
    if not previous or not isinstance(previous, dict) or not previous.get("lease"):
        return dst_tid
    src_tid = f"{run['thread_id']}:{previous['lease']}"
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


def seed_messages(history: list[Row]) -> list[BaseMessage]:
    messages: list[BaseMessage] = []
    for event in history:
        if event["role"] == "user":
            messages.append(HumanMessage(content=event["text"]))
        elif event["role"] == "assistant":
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


def graph_input(run: Row) -> dict[str, Any] | Command[str]:
    rubric_field: dict[str, Any] = {"rubric": run["rubric"]} if run.get("rubric") else {}
    if not run["checkpoint_ref"]:
        return {"messages": seed_messages(run["history"]), **rubric_field}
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
        return Command(resume={pending_by_qid[answer["question_id"]]: answer["text"]})
    return {
        "messages": [
            HumanMessage(content=item["text"], id=f"input-{item['seq']}") for item in inputs
        ],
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

    candidates = await asyncio.to_thread(store.delegate_candidates, run)
    all_selected_tools = set(run["tools"]).union(*(c["tools"] for c in candidates))
    catalog = await asyncio.to_thread(mcp.catalog, store, run["ws"], include_removed=True)
    remote = {entry["id"]: entry for entry in catalog if entry["id"] in all_selected_tools}
    enabled = [name for name in run["tools"] if name not in remote or remote[name]["active"]]
    plugins = chat.plugins | remote
    if store.web_search_id in all_selected_tools:
        plugins[store.web_search_id] = web_search.DEFINITION | {"id": store.web_search_id}

    def make_business_call(allowed_tools: set[str]) -> BusinessCall:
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
                if cached:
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
                    if run.get("declined_mcp_server") == remote[name]["server"]:
                        return {"status": "declined"}
                    async def call_mcp() -> object:
                        params = inspect.signature(mcp.invoke).parameters
                        if "idempotency_key" in params:
                            return await mcp.invoke(
                                store,
                                scoped_run,
                                remote[name],
                                args,
                                idempotency_key=idempotency_key,
                                before_call=reserve_before_send,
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

    branch_tid = f"{run['thread_id']}:{run['lease']}"
    config: RunnableConfig = {"configurable": {"thread_id": branch_tid}}
    telemetry = RunTelemetry.from_run(store, run)
    if telemetry.watchdog is not None:
        await asyncio.to_thread(
            store.update_watchdog_summary, run, telemetry.watchdog.summary()
        )
    model = MeteredChatModel(
        http=chat.http,
        base_url=chat.base,
        api_key=SecretStr(chat.key) if chat.key else None,
        model_name=run["model"],
        store=store,
        run=run,
        budget=budget,
        telemetry=telemetry,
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
        )

    def on_rubric_eval(evaluation: RubricEvaluation) -> None:
        ev = dict(evaluation)
        rubric_evaluations.append(ev)
        store.trace(run, "rubric_evaluation", ev)

    supplements = tuple(
        HumanMessage(content=item["text"], id=f"input-{item['seq']}")
        for item in run["engine_inputs"]
        if run["interrupt_id"] and item["question_id"] is None
    )
    conversation = ConversationMiddleware(supplements)
    instructions = execution_instructions(run["instructions"])
    selected_skills = await asyncio.to_thread(skills.bound, store, run)
    skill_mount = SkillBackend(store, run, selected_skills) if selected_skills else None

    subagent_names = specialist_subagent_names(candidates)
    specialists: list[SpecialistDefinition] = []
    for candidate in candidates:
        cid = str(candidate["id"])
        cver = int(candidate["version"])
        sub_bind = candidate["model_binding"]
        if sub_bind.get("revision") is not None:
            sub_base, sub_key = await asyncio.to_thread(provider, store, sub_bind["revision"])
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
            "connection_id": sub_bind.get("connection_id"),
            "connection_name": sub_bind.get("connection_name"),
            "api_compatibility": candidate["api_compatibility"],
            "reasoning_enabled": candidate["reasoning_enabled"],
            "default_reasoning_effort": candidate["reasoning_effort"],
            "fallback_model_connection": candidate["fallback_model_connection"],
        }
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
        )
        sub_skills = await asyncio.to_thread(skills.bound, store, sub_run)
        sub_skill_mount = SkillBackend(store, sub_run, sub_skills) if sub_skills else None
        sub_enabled = [
            name for name in candidate["tools"] if name not in remote or remote[name]["active"]
        ]
        summary = str(candidate["instructions"]).strip().splitlines()[0][:240]
        specialists.append(
            SpecialistDefinition(
                agent_id=cid,
                subagent_name=subagent_names[cid],
                display_name=str(candidate["name"]),
                description=(
                    f"{candidate['name']}: {summary}" if summary else str(candidate["name"])
                ),
                instructions=execution_instructions(str(candidate["instructions"])),
                model=sub_model,
                enabled=sub_enabled,
                call=make_business_call(set(sub_enabled)),
                skill_mount=sub_skill_mount,
                watchdog_mode=str(candidate.get("watchdog_mode") or "inherit"),
            )
        )
    if specialists:
        listed = ", ".join(f"{s.display_name} (`{s.subagent_name}`)" for s in specialists)
        instructions += (
            f"\nConfigured workspace specialists (delegate via `task` with `subagent_type`, "
            f"dispatching independent work in parallel when helpful): {listed}."
        )

    failed_ref: Row | None = None
    candidate_draft: str | None = None
    try:
        inputs: dict[str, Any] | Command[str] | None = (
            None if run.get("rerun_from_checkpoint") else graph_input(run)
        )
        await asyncio.to_thread(clone_checkpoint_branch, store, run)
        async with mcp.run_sessions(), store.db.async_checkpointer_pool() as pg_pool:
            saver = AsyncPostgresSaver(pg_pool)
            graph = build_graph(
                model,
                instructions,
                enabled,
                plugins,
                make_business_call(set(enabled)),
                saver,
                framework_receipt=framework_receipt,
                saved_result=saved_result,
                skill_mount=skill_mount,
                specialists=specialists,
                budget=budget,
                conversation=conversation,
                grader_model=grader_model,
                tool_receipts_loader=lambda: store.task_business_receipts(run["task"]),
                on_rubric_evaluation=on_rubric_eval if grader_model is not None else None,
                completed_calls=prior_completed_calls,
                telemetry=telemetry,
                is_rerun=bool(run.get("rerun_from_checkpoint")),
            )
            prior_state = await graph.aget_state(config)
            prior_snap = await saver.aget_tuple(config)
            prior_completed_calls.update(
                await _checkpoint_finished_calls(
                    prior_state, prior_snap, saver, branch_tid
                )
            )
            prior_count = len(prior_state.values.get("messages", ()))
            if inputs is None and not prior_state.next:
                inputs = graph_input(run)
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
                        }
                    candidate_draft = _extract_candidate_draft(
                        list(st.values.get("messages", ())),
                        prior_count,
                    )
                raise

            checkpoint = await saver.aget_tuple(config)
            if checkpoint is None:
                raise RuntimeError("Deep Agents did not persist the executed thread")
            ref = {"lease": run["lease"], "checkpoint_id": checkpoint.checkpoint["id"]}
            pending = result.get("__interrupt__", ())
            input_seq = None
            delivered = {item.id for item in result["messages"]}
            if pending and any(m.id not in delivered for m in supplements):
                input_seq = run["checkpoint_input_seq"]

            prior_qids = {
                q["interrupt_id"]: q["question_id"]
                for q in run.get("pending_questions", ())
                if q.get("interrupt_id") and q.get("question_id")
            }
            questions: list[Row] = []
            for item in pending:
                val = item.value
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
                questions.append(q_entry)

            rubric_summary: Row | None = None
            if questions:
                first = questions[0]
                state = "waiting"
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
