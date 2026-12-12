"""Run a bound Agent version on a lease-private branch of its thread checkpoint."""

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from pathlib import Path

import httpx
from deepagents.backends.utils import create_file_data, sanitize_tool_call_id
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command, interrupt
from pydantic import SecretStr

from . import mcp_connections as mcp
from . import pending_writes, skills
from .deep_graph import (
    EVIDENCE_INLINE_LIMIT,
    build_graph,
    evidence_files,
    evidence_preview,
    tool_evidence,
    wire_name,
)
from .deep_model import BusinessToolError, MeteredChatModel
from .delegation import AssignmentUnavailable, prepare_assignment
from .delegation_evidence import child_answer, grounded_summary
from .delegation_graph import IsolatedContexts, WorkspaceDelegation, synthesis_context
from .evidence_harness import EvidenceHarness
from .pr_actions import approved_tool
from .pr_tracking import track
from .readme import (
    ReadmeClarification,
    ReadmeContinuation,
    ReadmeFollowup,
    ReadmeMiddleware,
    check_repositories,
    ground_delegated_readmes,
    pending_readme,
    requested_readme,
)
from .runtime import (
    ChatModel,
    WeatherLookup,
    database_busy,
    execution_instructions,
    run_failure_code,
    weather_location,
)
from .store import RETIRED_TOOL_NAMES, Problem, Row, Store, WeatherObservation
from .tool_batch import before_receipt, dispatch_step


def branch_file(database: Path, run: Row) -> Path:
    directory = database.parent / (database.name + ".checkpoints") / str(run["thread_id"])
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (str(run["lease"]) + ".sqlite3")
    previous = run["checkpoint_ref"]
    if previous:
        # Keep subgraph checkpoints and pending interrupt writes together. A previous
        # or reclaimed lease can only write to its own file.
        source = directory / (previous["lease"] + ".sqlite3")
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old,
            closing(sqlite3.connect(target)) as new,
        ):
            old.backup(new)
    return target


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


def _parent_work(reason: str) -> str:
    return (f"{reason}: Continue the original task yourself in this thread using your saved "
            "evidence and authorized tools. The children cannot provide this work.")


def graph_input(run: Row, remote: dict[str, Row]) -> Row | Command[str]:
    if run.get("delegation_results") is not None:
        if run["interrupt_id"] in run["dispatch_answers"]:
            return Command(resume={run["interrupt_id"]: run["dispatch_answers"][run["interrupt_id"]]})
        return Command(resume={
            **run["dispatch_answers"], run["interrupt_id"]: synthesis_context(run["delegation_results"]),
        })
    if not run["checkpoint_ref"]:
        messages = seed_messages(run["history"])
        files = {}
        calls = {call["id"]: call for message in messages if isinstance(message, AIMessage)
                 for call in message.tool_calls}
        for idx, msg in enumerate(messages):
            if not isinstance(msg, ToolMessage) or not isinstance(msg.content, str):
                continue
            call = calls[msg.tool_call_id]
            entry = remote.get(call["name"], {})
            if len(msg.content) > EVIDENCE_INLINE_LIMIT:
                try:
                    value = json.loads(msg.content)
                except ValueError:
                    value = msg.content
                if isinstance(value, dict) and value.get("error"):
                    continue
                text = tool_evidence(entry, value)
                if len(text) <= EVIDENCE_INLINE_LIMIT:
                    continue
                path = "/large_tool_results/" + sanitize_tool_call_id(msg.tool_call_id)
                views = evidence_files(path, text)
                files.update({key: create_file_data(content) for key, content in views.items()})
                idx_path = "/large_tool_results/index/" + sanitize_tool_call_id(msg.tool_call_id)
                idx_text = views.get(idx_path)
                messages[idx] = msg.model_copy(
                    update={
                        "content": evidence_preview(
                            path,
                            views[path],
                            has_raw="/large_tool_results/raw/" + sanitize_tool_call_id(msg.tool_call_id)
                            in views,
                            index_path=idx_path if idx_text is not None else None,
                            item_count=idx_text.count("\n") + 1 if idx_text is not None else 0,
                        ),
                        "additional_kwargs": {"evidence_path": path},
                    }
                )
        return {"messages": messages, "files": files}
    inputs = run["engine_inputs"]
    if run["interrupt_id"]:
        question_id = run["checkpoint_question_id"]
        answer = next((item for item in inputs if item["question_id"] == question_id), None)
        if question_id is None or answer is None:
            raise BusinessToolError("checkpoint_answer_missing")
        return Command(resume={run["interrupt_id"]: answer["text"]})
    return {
        "messages": [
            HumanMessage(content=item["text"], id=f"input-{item['seq']}") for item in inputs
        ]
    }


def unresolved_calls(store: Store, run: Row, definitions: dict[str, Row]) -> list[str]:
    """Refer to failed calls without copying tool arguments or provider payloads into chat."""
    with store.connection() as db:
        rows = db.execute(
            """SELECT c.seq,c.name FROM tool_calls c
               WHERE c.run=? AND c.status='failed' AND c.framework=0 AND NOT EXISTS (
                 SELECT 1 FROM tool_calls later WHERE later.run=c.run AND later.name=c.name
                 AND later.args=c.args AND later.seq>c.seq AND later.status='completed'
               ) ORDER BY c.seq""", (run["id"],)
        )
        return [f"{definitions.get(row['name'], {}).get('label', row['name'])} (#{row['seq']})"
                for row in rows]


def observed_weather(query: str, observations: list[WeatherObservation]) -> WeatherObservation | None:
    city, region = weather_location(query.casefold())
    for observation in observations:
        prior_city, prior_region = weather_location(observation.query.casefold())
        result = observation.result
        if city not in (prior_city, str(result.get("city", "")).casefold()):
            continue
        if region == prior_region:
            return observation
        countries = {
            value.casefold()
            for value in (result.get("country"), result.get("country_code"))
            if isinstance(value, str) and value
        }
        # A country can confirm the place an unrestricted search already resolved.
        # A lookup restricted to a region cannot establish the result of a broader search.
        if region in countries and (not prior_region or prior_region in countries):
            return observation
    return None


async def execute_graph(
    store: Store,
    run: Row,
    chat: ChatModel,
    tool: Callable[[str, Row], Awaitable[object]],
    weather_lookup: WeatherLookup | None,
) -> None:
    async def track_pr(pr_url: str | None, interval_minutes: int | None) -> Row:
        if run.get("approval_scope"):
            raise ValueError("invalid_tool")
        try:
            return await asyncio.to_thread(track, store, run, pr_url, interval_minutes)
        except Problem as exc:
            raise ValueError(exc.code) from exc

    async def saved_result(call_id: str, path: str, lines: int) -> None:
        await asyncio.to_thread(store.saved_tool_result, run, call_id, path, lines)

    async def framework_receipt(name: str, status: str, model_id: str, call_id: str, evidence: Row) -> None:
        await before_receipt()
        if not await asyncio.to_thread(
            store.tool_call, run, name, {}, {}, status, model_id, call_id, framework=True, file_evidence=evidence
        ):
            raise BusinessToolError("superseded")

    catalog = await asyncio.to_thread(mcp.catalog, store, run["ws"], include_removed=True)
    remote = {entry["id"]: entry for entry in catalog if entry["id"] in run["tools"]}
    await mcp.backfill_readonly_catalog(store, run, remote)

    enabled = [name for name in run["tools"] if name not in remote or remote[name]["active"]]

    async def business_call(name: str, args: Row, call_id: str, model_id: str | None) -> object:
        if run.get("approval_scope") and not approved_tool(run["approval_scope"], remote.get(name), args):
            raise BusinessToolError("action_outside_approval")
        if name not in run["tools"]:
            raise BusinessToolError("invalid_tool")
        if not await asyncio.to_thread(store.renew, run):
            raise BusinessToolError("superseded")
        bound = run | {"dispatch_step": dispatch_step()}
        definition = remote.get(name) or chat.plugins.get(name)
        mutation_key = None
        local_dispatch = None
        if definition is not None and not definition.get("read_only") and bound["dispatch_step"]:
            if name in remote:
                mutation_key = pending_writes.dispatch_key(run["id"], bound["dispatch_step"], name)
                args = {field: value for field, value in args.items() if field not in pending_writes.KEY_NAMES}
            else:
                local_dispatch, args = pending_writes.Dispatch.prepare(bound, definition, args, "wheel")
                mutation_key = local_dispatch.key
        observations: list[WeatherObservation] = []
        existing = None
        if name == "weather":
            observations = await asyncio.to_thread(store.weather_observations, run["id"])
            existing = observed_weather(str(args.get("city", "")), observations)
        if name == "github_readme":
            question = check_repositories(run, [str(args.get("repo", ""))])
            if question:
                reply = interrupt(question)
                return {"user_clarification": reply}
        await asyncio.to_thread(store.trace, run, "tool_request", {"name": name, "id": call_id})
        try:
            result: object
            reused_receipt = None
            if existing is not None:
                result, reused_receipt = existing.result, existing.receipt
            elif observations and weather_lookup is not None:
                result, reused_receipt = await weather_lookup(str(args["city"]), observations)
            elif name in remote:
                if run.get("declined_mcp_server") == remote[name]["server"]:
                    return {"status": "declined"}
                try:
                    result = await mcp.invoke(store, bound, remote[name], args)
                except Problem as exc:
                    if exc.code != "mcp_connection_required":
                        raise
                    answer = interrupt({"text": "Personal connection required: " + remote[name]["server_name"],
                                        "mcp_server": remote[name]["server"]})
                    if answer != "Connection authorized":
                        return {"status": "declined"}
                    result = await mcp.invoke(store, bound, remote[name], args)
            elif local_dispatch is not None:
                result = await pending_writes.call_plugin(store, bound, name, local_dispatch, args, tool)
            else:
                result = await tool(name, args)
        except (httpx.HTTPError, ValueError, KeyError, Problem) as exc:
            code = (
                f"tool_http_{exc.response.status_code}"
                if isinstance(exc, httpx.HTTPStatusError)
                else exc.code if isinstance(exc, Problem) else "tool_failed"
            )
            await before_receipt()
            accepted = await asyncio.to_thread(
                store.tool_call, run, name, args, {"error": code}, "failed", model_id, call_id, mutation_key=mutation_key
            )
            if not accepted:
                raise BusinessToolError("superseded") from exc
            if name not in remote and name not in chat.plugins:
                # Historical built-in adapters retain their required-result contract.
                raise BusinessToolError(code) from exc
            if code == "mcp_access_denied" and remote.get(name, {}).get("read_only"):
                return {"error": code, "unverified": remote[name]["label"],
                        "instruction": "Identify this unavailable source when reporting findings."}
            if code in {"mcp_tool_failed", "mcp_request_failed", "tool_failed"} or (
                isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (401, 403)
            ):
                return {"error": code, "tool": name, "status": "unavailable"}
            raise BusinessToolError(code) from exc
        await before_receipt()
        if not await asyncio.to_thread(
            store.tool_call, run, name, args, result, "completed", model_id, call_id,
            reused_receipt=reused_receipt, mutation_key=mutation_key,
        ):
            raise BusinessToolError("superseded")
        if results and reused_receipt is None:
            direct.append({"name": name, "result": result})
        return result

    config: RunnableConfig = {"configurable": {"thread_id": run["thread_id"]}}
    model = MeteredChatModel(
        http=chat.http,
        base_url=chat.base,
        api_key=SecretStr(chat.key) if chat.key else None,
        model_name=run["model"],
        store=store,
        run=run,
    )
    supplements = tuple(
        HumanMessage(content=item["text"], id=f"input-{item['seq']}")
        for item in run["engine_inputs"]
        if run["interrupt_id"] and item["question_id"] is None
    )
    workflow = ReadmeMiddleware(run, store, supplements)
    results = run.get("delegation_results")
    direct: list[Row] = list(run.get("dispatch_receipts", ()))
    clarifications = run.get("dispatch_clarifications", ())
    candidates = await asyncio.to_thread(store.delegate_candidates, run) if results is None else []
    for candidate in candidates:
        candidate["remote_tool_names"] = {
            entry["id"]: entry["label"] for entry in catalog
            if entry["active"] and entry["id"] in candidate["tools"]
        }
    delegation = (
        WorkspaceDelegation(candidates, results, run["locale"], direct, model.json_reply,
                            [wire_name(tool) for tool in run["tools"]] if run["dispatch_answers"] else [],
                            clarifications)
        if (candidates or results) and not run.get("isolated_synthesis") else None
    )
    instructions = execution_instructions(run["instructions"])
    policy = EvidenceHarness(
        store, run, {entry["server"] for entry in remote.values()},
        {
            wire_name(name)
            for name in run["tools"]
            if (chat.plugins | remote).get(name, {}).get("read_only") or name in RETIRED_TOOL_NAMES
        },
    )
    if not await asyncio.to_thread(policy.restore):
        return
    selected_skills = await asyncio.to_thread(skills.bound, store, run)
    if selected_skills:
        instructions += "\nSelected skills (pass the exact name to read_skill):\n" + json.dumps(
            [{k: skill[k] for k in ("name", "version", "description")} for skill in selected_skills],
            ensure_ascii=False,
        )

    async def read_skill(name: str, path: str, model_id: str, call_id: str) -> str:
        args = {"name": name, "path": path}
        try:
            content = await asyncio.to_thread(skills.read, store, run, name, path)
        except ValueError:
            await before_receipt()
            await asyncio.to_thread(store.tool_call, run, "read_skill", args, {"error": "skill_file_unavailable"},
                                    "failed", model_id, call_id, framework=True)
            raise
        await before_receipt()
        if not await asyncio.to_thread(store.tool_call, run, "read_skill", args, {"name": name, "path": path},
                                       "completed", model_id, call_id, framework=True):
            raise BusinessToolError("superseded")
        return content

    if candidates:
        instructions += (
            "\nUse delegate_to_agents for work that matches your configured workspace specialists. "
            "Delegate independent parts together; a specialist can ask the user for missing input. "
            "Use the listed Agent IDs. Handle simple requests directly."
        )
    if results:
        instructions += (
            "\nYou have received the accepted results of your delegated work. Answer the original "
            "request in the requested format. Use the supplied results and sources. Identify any "
            "unfinished work that affects the answer."
            + (" Use your own authorized tools for work requiring the new answer; reuse existing receipts."
               if run["dispatch_answers"] else (
                   " Merge and deduplicate the completed slices instead of repeating their work. "
                   "If the delegation result is a saved collection, read each child's answer first "
                   "with query_saved_result on the collection using keys 0.answer, 1.answer and so on. "
                   "Use read_child_evidence to check the cited evidence for the most consequential "
                   "findings. Use your other tools only for a failed slice or a gap a child reported."
               )
               if run.get("isolated_synthesis") else " Do not call tools again.")
        )
    try:
        for child in results or ():
            await ground_delegated_readmes(child, run, store, model.json_reply)
        inputs = graph_input(run, remote)
        # Evidence for a mixed README request can be produced by a configured
        # child. Its business tools stay outside this graph's dispatch grants.
        evidence_tools = sorted(set(run["tools"]).union(*(c["tools"] for c in candidates)))
        followup = await requested_readme(run, business_call, model.json_reply, store, evidence_tools)
        if isinstance(followup, ReadmeClarification):
            await asyncio.to_thread(
                store.finish, run, "waiting", followup.prompt,
                question_options=followup.options, readme_origin=followup.origin,
            )
            return
        if isinstance(followup, ReadmeContinuation) and isinstance(inputs, dict):
            if not followup.complete_scope or followup.answer is None:
                await asyncio.to_thread(
                    store.finish, run, "failed", "incomplete_tool_result", partial_text=followup.answer
                )
                return
            workflow.set_document(
                followup.answer, followup.remaining, followup.required_tools, inputs["messages"],
                followup.weather_cities, followup.original_request,
            )
        elif isinstance(followup, ReadmeFollowup) and isinstance(inputs, dict):
            await workflow.prepare(followup, inputs["messages"], model)
        path = await asyncio.to_thread(branch_file, store.cfg.database.absolute(), run)
        contexts = (
            IsolatedContexts(results)
            if not run.get("delegated_assignment")
            and not run.get("approval_scope")
            and (not results or run.get("isolated_synthesis"))
            else None
        )
        async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
            graph = build_graph(
                model,
                instructions,
                enabled,
                chat.plugins | remote,
                business_call,
                saver,
                framework_receipt=framework_receipt,
                saved_result=saved_result,
                execution_harness=policy,
                serial_resume=bool(run["interrupt_id"]),
                track_pr=track_pr,
                skill_reader=read_skill if selected_skills else None,
                conversation=workflow,
                delegation=delegation,
                contexts=contexts,
                forwarded_questions=run["forwarded_questions"],
            )
            if run["interrupt_id"] and "github_readme" in run["tools"]:
                prior = await graph.aget_state(config)
                workflow.partial = pending_readme(prior.values["messages"])
            while True:
                result = await graph.ainvoke(inputs, config, durability="sync")
                checkpoint = await saver.aget_tuple(config)
                if checkpoint is None:
                    raise RuntimeError("Deep Agents did not persist the executed thread")
                ref = {"lease": run["lease"], "checkpoint_id": checkpoint.checkpoint["id"]}
                pending = result.get("__interrupt__", ())
                input_seq = None
                # Keep the cursor until all supplemental messages reach the checkpoint.
                delivered = {item.id for item in result["messages"]}
                if pending and any(m.id not in delivered for m in supplements):
                    input_seq = run["checkpoint_input_seq"]
                planning = next((p for p in pending if isinstance(p.value, dict)
                                 and p.value.get("type") in {"workspace_delegation", "context_delegation"}), None)
                if planning is None:
                    break
                questions = [
                    {"id": item.id, "text": item.value["text"] if isinstance(item.value, dict) else str(item.value),
                     "options": item.value.get("options", []) if isinstance(item.value, dict) else []}
                    for item in pending if item.id != planning.id
                ]
                try:
                    isolated = planning.value["type"] == "context_delegation"
                    if isolated:
                        assignments = [{"agent_id": run["agent_id"], "brief": brief, "required_tools": []}
                                       for brief in planning.value["briefs"]]
                    else:
                        assignments = planning.value["assignments"]
                        await prepare_assignment(store, run, assignments)
                    await asyncio.to_thread(
                        store.delegate, run, assignments, checkpoint_ref=ref, isolated=isolated,
                        interrupt_id=planning.id, checkpoint_input_seq=input_seq, questions=questions,
                    )
                except AssignmentUnavailable as exc:
                    if isolated and contexts is not None:
                        contexts.keep_with_parent = True
                    elif delegation is not None:
                        delegation.keep_with_parent = True
                    else:
                        raise
                    await asyncio.to_thread(store.trace, run, "delegation_declined", {"reason": exc.code})
                    inputs = Command(resume={planning.id: _parent_work(exc.code)})
                    continue
                except Problem as exc:
                    raise BusinessToolError(exc.code) from exc
                return
            options = None
            if pending:
                prompt = pending[0].value
                text = prompt["text"] if isinstance(prompt, dict) else str(prompt)
                options = prompt.get("options") if isinstance(prompt, dict) else None
                state, interrupt_id = "waiting", pending[0].id
            else:
                state, text, interrupt_id = "completed", result["messages"][-1].text, None
        completion_note = policy.stop_note
        if state == "completed":
            gaps = await asyncio.to_thread(unresolved_calls, store, run, remote)
            if gaps:
                label = "未核验的工具调用" if run["locale"] == "zh-CN" else "Unverified tool calls"
                limitation = label + ": " + ", ".join(gaps)
                if completion_note:
                    completion_note += "\n" + limitation
                else:
                    text += "\n\n" + limitation
        if results:
            input_seq = run["checkpoint_input_seq"]
        if state == "completed" and run["delegated_assignment"] and "github_readme" in run["tools"]:
            evidence = await asyncio.to_thread(store.assignment_evidence, run)
            if any(entry["name"] == "github_readme" for entry in evidence):
                child = {"assignment": run["delegated_assignment"], "evidence": evidence, "answer": text}
                await ground_delegated_readmes(child, run, store, model.json_reply)
                text = child_answer(child)
        partial = completion_note or None
        if results and not run.get("isolated_synthesis") and state == "completed" and any(child["status"] == "failed" for child in results):
            state, partial, text = "failed", text, "child_task_failed"
        await asyncio.to_thread(
            store.finish,
            run,
            state,
            text,
            checkpoint_ref=ref,
            checkpoint_input_seq=input_seq,
            interrupt_id=interrupt_id,
            question_options=options,
            partial_text=partial,
            auth_server=(pending[0].value.get("mcp_server") if pending and isinstance(pending[0].value, dict) else None),
        )
    except Exception as exc:
        if isinstance(exc, BusinessToolError):
            code = str(exc)
        elif isinstance(exc, GraphRecursionError):
            code = "step_limit"
        elif (workflow.partial is not None or results) and not database_busy(exc):
            code = run_failure_code(exc)
        else:
            raise
        partial = exc.partial_text if isinstance(exc, BusinessToolError) else None
        if partial is None:
            partial = (
                grounded_summary(results, run["locale"], direct=direct, clarifications=clarifications) if results
                else workflow.partial.text if workflow.partial is not None else None
            )
        await asyncio.to_thread(store.finish, run, "failed", code, partial_text=partial)
