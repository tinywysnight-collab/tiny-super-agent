"""Build the stock Deep Agents graph for one authorized execution version."""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.backends.utils import create_file_data, sanitize_tool_call_id
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware.filesystem import FilesystemPermission, FilesystemState, FsToolName
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from deepagents.middleware.rubric import (
    GRADER_SYSTEM_PROMPT,
    RubricEvaluation,
    RubricMiddleware,
    RubricState,
)
from deepagents.middleware.skills import SkillsMiddleware, disclosed_skill_tool_names
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT, SubAgent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
    TodoListMiddleware,
)
from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from .deep_model import BusinessToolError, FatalRunError, RunBudget, wire_tokens
from .model_connections import DEFAULT_CONTEXT_WINDOW
from .pending_writes import RecoverableToolError
from .skill_backend import OperationIndex, operation_slug
from .store import Row
from .telemetry import (
    RunTelemetry,
    SpanContext,
    bind_span_context,
    current_span_context,
    extract_virtual_fs_attributes,
    new_span_id,
)

LAZY_MCP_THRESHOLD = 8
TOOL_RESULT_EVICT_TOKENS = 4000
_GRADER_FS_HINT = (
    "\n\nFull untruncated evidence is mounted in your read-only virtual filesystem: "
    "`/final_answer.md` (the complete latest candidate reply), `/tool_receipts/index.json` "
    "and `/tool_receipts/<seq>_<tool>.json` (all recorded business tool receipts, including "
    "early turns older than 30 messages and specialist subagent calls), plus any saved "
    "`/large_tool_results/` or `/conversation_history/` files. Use `read_file`, `grep`, `ls`, "
    "or `glob` whenever `<transcript>` is truncated."
)
BusinessCall = Callable[[str, Row, str, str], Awaitable[object]]
FrameworkReceipt = Callable[[str, str, str, str, Row], Awaitable[None]]
SavedResult = Callable[[str, str, int], Awaitable[None]]
_FILE_TOOLS: list[FsToolName] = [
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
]
_FRAMEWORK_TOOLS = {*_FILE_TOOLS, "task", "write_todos"}
_RESERVED = {
    *_FRAMEWORK_TOOLS,
    "read_skill",
    "execute",
    "ask_user",
    "delegate_to_agents",
}


@dataclass(frozen=True)
class SpecialistDefinition:
    agent_id: str
    subagent_name: str
    display_name: str
    description: str
    instructions: str
    model: BaseChatModel
    enabled: list[str]
    call: BusinessCall
    skill_mount: BackendProtocol | None = None


def specialist_subagent_names(candidates: list[Row]) -> dict[str, str]:
    pinned: dict[str, str] = {}
    used: set[str] = set()
    for c in candidates:
        existing = c.get("subagent_name")
        if isinstance(existing, str) and existing.strip():
            pinned[str(c["id"])] = existing
            used.add(existing)
    unpinned = [c for c in candidates if str(c["id"]) not in pinned]
    raw_slugs = {
        str(c["id"]): (
            re.sub(r"[^a-z0-9]+", "-", str(c["name"]).lower()).strip("-") or "specialist"
        )
        for c in unpinned
    }
    counts: dict[str, int] = {}
    for slug in raw_slugs.values():
        counts[slug] = counts.get(slug, 0) + 1
    names: dict[str, str] = dict(pinned)
    for cid, slug in raw_slugs.items():
        if slug == "general-purpose" or counts[slug] > 1 or slug in used:
            suffix = re.sub(r"[^a-z0-9]+", "", cid.lower())[:6] or "sub"
            names[cid] = f"{slug}-{suffix}"
        else:
            names[cid] = slug
        used.add(names[cid])
    return names


class ConversationMiddleware(PatchToolCallsMiddleware):
    @property
    def name(self) -> str:
        return "PatchToolCallsMiddleware"

    def __init__(self, supplements: tuple[HumanMessage, ...]) -> None:
        self.supplements = supplements

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        if self.supplements and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            return {"messages": [msg for msg in self.supplements if msg.id not in seen]}
        return None


class OperationDiscovery(SkillsMiddleware[Any]):
    """Keep disclosed MCP tools bound even after SummarizationMiddleware compacts turns."""

    def __init__(
        self,
        *,
        backend: BackendProtocol,
        sources: list[str | tuple[str, str]],
        tools: list[BaseTool],
        deferred_paths: dict[str, str] | None = None,
    ) -> None:
        super().__init__(backend=backend, sources=sources, tools=tools)
        self._deferred_paths = deferred_paths or {}

    @property
    def name(self) -> str:
        return "SkillsMiddleware"

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool is None:
            name = request.tool_call["name"]
            if name in self._deferred_paths and name not in disclosed_skill_tool_names(request.state):
                return ToolMessage(
                    content=json.dumps(
                        {
                            "error": "tool_not_enabled",
                            "message": (
                                f"Tool '{name}' is authorized but not unlocked yet. "
                                f"Read '{self._deferred_paths[name]}' with read_file first, "
                                "then call this tool on the next turn."
                            ),
                        },
                        ensure_ascii=False,
                    ),
                    tool_call_id=request.tool_call["id"],
                    name=name,
                    status="error",
                )
        return await super().awrap_tool_call(request, handler)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        if not any(
            m.additional_kwargs.get("lc_source") == "summarization" for m in request.messages
        ):
            return await super().awrap_model_call(request, handler)

        async def send(view: ModelRequest[Any]) -> ModelResponse[Any]:
            return await handler(view.override(messages=request.messages))

        transcript = list(request.state["messages"])
        turn = 0
        for index, msg in enumerate(transcript):
            if isinstance(msg, AIMessage) and msg.tool_calls:
                turn = index
                calls = [
                    {**call, "id": f"{turn}:{call['id']}"} if call["id"] else call
                    for call in msg.tool_calls
                ]
                transcript[index] = msg.model_copy(update={"tool_calls": calls})
            elif isinstance(msg, ToolMessage):
                transcript[index] = msg.model_copy(
                    update={"tool_call_id": f"{turn}:{msg.tool_call_id}"}
                )
        return await super().awrap_model_call(request.override(messages=transcript), send)


class BudgetNoticeMiddleware(AgentMiddleware[Any, Any, Any]):
    """Inject remaining budget and single-request context window space onto the tail copy only."""

    def __init__(self, budget: RunBudget | None = None) -> None:
        self.budget = budget

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        budget = self.budget or getattr(request.model, "budget", None)
        if not isinstance(budget, RunBudget) or not request.messages:
            return await handler(request)
        rem_calls, rem_tokens, rem_secs = budget.snapshot()
        profile = getattr(request.model, "profile", None)
        ctx_limit = int((profile or {}).get("max_input_tokens") or DEFAULT_CONTEXT_WINDOW)
        est_turn = wire_tokens(
            [
                request.system_message.content if request.system_message else "",
                *(m.content for m in request.messages),
            ]
        )
        free_ctx = max(0, ctx_limit - est_turn)
        notice = (
            f"\n\n[Remaining budget: {rem_calls} model calls | "
            f"~{rem_tokens:,} input tokens | "
            f"~{free_ctx:,} context window tokens available | "
            f"{int(rem_secs)}s]"
        )
        if (
            rem_calls <= 5
            or rem_calls <= budget.max_model_calls * 0.25
            or rem_tokens <= budget.max_input_tokens * 0.25
            or free_ctx <= ctx_limit * 0.25
            or rem_secs <= budget.max_run_seconds * 0.25
        ):
            notice += (
                " Budget or context space is running low: prioritize essential evidence "
                "and synthesize your final answer promptly."
            )
        tail = request.messages[-1]
        if isinstance(tail.content, str):
            updated = tail.model_copy(update={"content": tail.content + notice})
        elif isinstance(tail.content, list):
            updated = tail.model_copy(
                update={"content": [*tail.content, {"type": "text", "text": notice}]}
            )
        else:
            return await handler(request)
        return await handler(request.override(messages=[*request.messages[:-1], updated]))


class TelemetryToolMiddleware(AgentMiddleware[Any, Any, Any]):
    """Record hierarchical `execute_tool` and `SubAgent` `invoke_agent` spans with `ContextVar` isolation."""

    def __init__(
        self,
        telemetry: RunTelemetry,
        *,
        stage: str,
        wire_to_logical: dict[str, tuple[str, str | None]],
        subagent_map: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.wire_to_logical = wire_to_logical
        self.subagent_map = subagent_map or {}

    def _resolve_parent_span_id(self, request: ToolCallRequest) -> str:
        call_id = str(request.tool_call.get("id") or "")
        messages = request.state.get("messages", ()) if isinstance(request.state, dict) else ()
        owning_msg: AIMessage | None = None
        if call_id:
            owning_msg = next(
                (
                    m
                    for m in reversed(messages)
                    if isinstance(m, AIMessage)
                    and any(c.get("id") == call_id for c in m.tool_calls)
                ),
                None,
            )
        if owning_msg is None:
            owning_msg = next(
                (m for m in reversed(messages) if isinstance(m, AIMessage)),
                None,
            )
        msg_id = owning_msg.id if owning_msg is not None else None
        from_turn = self.telemetry.turn_span_for_message(msg_id)
        if from_turn is not None:
            return from_turn
        ctx = current_span_context()
        if ctx is not None:
            return ctx.span_id
        return self.telemetry.root_span_id

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        raw_name = str(request.tool_call.get("name") or "tool")
        call_id = str(request.tool_call.get("id") or "")
        raw_args = request.tool_call.get("args")
        args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, dict) else {}
        parent_span_id = self._resolve_parent_span_id(request)
        logical_name, mcp_server_name = self.wire_to_logical.get(raw_name, (raw_name, None))
        tool_span_id = new_span_id()
        started_at = time.time()

        self.telemetry.schedule_live(
            "tool_start",
            span_id=tool_span_id,
            parent_span_id=parent_span_id,
            stage=self.stage,
            tool=logical_name,
            call_id=call_id,
        )

        if raw_name == "task":
            sub_type = str(args.get("subagent_type") or "general-purpose")
            sub_agent_id, sub_display = self.subagent_map.get(sub_type, (sub_type, sub_type))
            sub_stage = f"sub:{sub_agent_id}"
            sub_span_id = new_span_id()
            sub_ctx = SpanContext(
                trace_id=self.telemetry.trace_id,
                span_id=sub_span_id,
                run_id=str(self.telemetry.run["id"]),
                task_id=str(self.telemetry.run["task"]),
                ws=str(self.telemetry.run.get("ws") or "workspace"),
                attempt=self.telemetry.attempt,
                lease=self.telemetry.lease,
                stage_scope=sub_stage,
            )
            status = "ok"
            err_code: str | None = None
            sub_result_text: str | None = None
            try:
                with bind_span_context(sub_ctx):
                    result = await handler(request)
                if isinstance(result, ToolMessage):
                    status = "error"
                    err_code = "subagent_error"
                    sub_result_text = str(result.content)
                elif isinstance(result, Command) and isinstance(result.update, dict):
                    msgs_out = result.update.get("messages")
                    if isinstance(msgs_out, (list, tuple)) and msgs_out:
                        last_m = msgs_out[-1]
                        if isinstance(last_m, ToolMessage):
                            sub_result_text = str(last_m.content)
                            if last_m.status == "error":
                                status = "error"
                                err_code = "subagent_error"
                return result
            except FatalRunError as exc:
                status = "superseded" if exc.code == "superseded" else "error"
                err_code = None if exc.code == "superseded" else exc.code
                raise
            except GraphBubbleUp:
                status = "interrupted"
                err_code = None
                raise
            except Exception as exc:
                status = "error"
                err_code = str(getattr(exc, "code", None) or type(exc).__name__)
                raise
            finally:
                end_ts = time.time()
                dur_ms = max(0, round((end_ts - started_at) * 1000))
                await asyncio.to_thread(
                    self.telemetry.store.record_trace_span,
                    self.telemetry.run,
                    span_id=sub_span_id,
                    parent_span_id=tool_span_id,
                    operation="invoke_agent",
                    stage=sub_stage,
                    name=f"invoke_agent {sub_display}",
                    status=status,
                    error_code=err_code,
                    started_at=started_at,
                    ended_at=end_ts,
                    duration_ms=dur_ms,
                    attributes={
                        "gen_ai.operation.name": "invoke_agent",
                        "gen_ai.agent.id": sub_agent_id,
                        "gen_ai.agent.name": sub_display,
                        "agentos.subagent.type": sub_type,
                    },
                    payload={
                        "content": sub_result_text,
                        "tool_args": args,
                    },
                )
                await asyncio.to_thread(
                    self.telemetry.store.record_trace_span,
                    self.telemetry.run,
                    span_id=tool_span_id,
                    parent_span_id=parent_span_id,
                    operation="execute_tool",
                    stage=self.stage,
                    name="task",
                    status=status,
                    error_code=err_code,
                    started_at=started_at,
                    ended_at=end_ts,
                    duration_ms=dur_ms,
                    attributes={
                        "gen_ai.tool.name": "task",
                        "gen_ai.tool.call.id": call_id or None,
                        "agentos.tool.framework": True,
                        "agentos.subagent.type": sub_type,
                        "agentos.subagent.id": sub_agent_id,
                    },
                    payload={
                        "tool_args": args,
                        "tool_result": sub_result_text,
                    },
                )
                self.telemetry.schedule_live(
                    "tool_end",
                    span_id=tool_span_id,
                    parent_span_id=parent_span_id,
                    stage=self.stage,
                    tool="task",
                    call_id=call_id,
                    status=status,
                )
                await self.telemetry.flush_live()

        status = "ok"
        err_code = None
        result_text: str | None = None
        try:
            result = await handler(request)
            if isinstance(result, ToolMessage):
                result_text = str(result.content)
                if result.status == "error":
                    status = "error"
                    try:
                        parsed_err = json.loads(result_text)
                        if isinstance(parsed_err, dict) and parsed_err.get("error"):
                            err_code = str(parsed_err["error"])
                    except ValueError:
                        pass
                    if err_code is None:
                        err_code = "tool_error"
            elif isinstance(result, Command):
                result_text = "command_update"
            else:
                result_text = (
                    result
                    if isinstance(result, str)
                    else json.dumps(result, ensure_ascii=False, default=str)
                )
            return result
        except FatalRunError as exc:
            status = "superseded" if exc.code == "superseded" else "error"
            err_code = None if exc.code == "superseded" else exc.code
            raise
        except GraphBubbleUp:
            status = "interrupted"
            err_code = None
            raise
        except Exception as exc:
            status = "error"
            err_code = str(getattr(exc, "code", None) or type(exc).__name__)
            raise
        finally:
            end_ts = time.time()
            dur_ms = max(0, round((end_ts - started_at) * 1000))
            attrs: dict[str, Any] = {
                "gen_ai.tool.name": logical_name,
                "gen_ai.tool.call.id": call_id or None,
                "agentos.tool.wire_name": raw_name,
                "agentos.tool.framework": bool(
                    raw_name in _FRAMEWORK_TOOLS or raw_name == "ask_user"
                ),
            }
            if mcp_server_name:
                attrs["agentos.mcp.server"] = mcp_server_name
            if raw_name in _FILE_TOOLS:
                attrs.update(extract_virtual_fs_attributes(raw_name, args, result_text))
            await asyncio.to_thread(
                self.telemetry.store.record_trace_span,
                self.telemetry.run,
                span_id=tool_span_id,
                parent_span_id=parent_span_id,
                operation="execute_tool",
                stage=self.stage,
                name=logical_name,
                status=status,
                error_code=err_code,
                started_at=started_at,
                ended_at=end_ts,
                duration_ms=dur_ms,
                attributes=attrs,
                payload={
                    "tool_args": args,
                    "tool_result": result_text,
                },
            )
            self.telemetry.schedule_live(
                "tool_end",
                span_id=tool_span_id,
                parent_span_id=parent_span_id,
                stage=self.stage,
                tool=logical_name,
                call_id=call_id,
                status=status,
            )
            await self.telemetry.flush_live()


class MeteredFilesystemMiddleware(FilesystemMiddleware[Any, Any]):
    @property
    def name(self) -> str:
        return "FilesystemMiddleware"

    def __init__(
        self,
        backend: BackendProtocol,
        receipt: FrameworkReceipt,
        saved: SavedResult | None,
    ) -> None:
        super().__init__(
            backend=backend,
            tools=_FILE_TOOLS,
            tool_token_limit_before_evict=TOOL_RESULT_EVICT_TOKENS,
        )
        self.receipt = receipt
        self.saved = saved

    async def _aprocess_large_message(
        self,
        message: ToolMessage,
        resolved_backend: BackendProtocol,
    ) -> tuple[ToolMessage, bool]:
        preview, saved = await super()._aprocess_large_message(message, resolved_backend)
        if saved and isinstance(message.content, str):
            path = f"{self._large_tool_results_prefix}/{sanitize_tool_call_id(message.tool_call_id)}"
            if self.saved:
                await self.saved(message.tool_call_id, path, message.content.count("\n") + 1)
            if isinstance(preview.content, str):
                preview.content = (
                    "Search the saved result with grep or read a page with read_file "
                    "before fetching the same data again.\n" + preview.content
                )
        return preview, saved

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        name = request.tool_call["name"]
        if name not in _FRAMEWORK_TOOLS:
            return await super().awrap_tool_call(request, handler)
        message = request.state["messages"][-1]
        call_id = request.tool_call["id"]
        if not isinstance(message, AIMessage) or not message.id or not call_id:
            raise ValueError("invalid_tool_call")
        args = request.tool_call["args"]
        evidence: Row = {}
        path = args.get("file_path" if name == "read_file" else "path")
        if (
            name in {"read_file", "grep"}
            and isinstance(path, str)
            and path.startswith((self._large_tool_results_prefix + "/", "/skills/", "/mcp-tools/"))
        ):
            evidence = {"path": path}
            if name == "read_file":
                evidence.update(
                    {
                        key: args[key]
                        for key in ("offset", "limit")
                        if isinstance(args.get(key), int)
                    }
                )
        try:
            result = await super().awrap_tool_call(request, handler)
        except GraphBubbleUp:
            raise
        except Exception:
            await self.receipt(name, "failed", message.id, call_id, evidence)
            raise
        failed = isinstance(result, ToolMessage) and (result.status == "error" or name == "task")
        await self.receipt(name, "failed" if failed else "completed", message.id, call_id, evidence)
        return result


def wire_name(name: str) -> str:
    """Keep provider-compatible business names distinct from framework capabilities."""
    if (
        name in _RESERVED
        or name.startswith("agentos_wheel_")
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
    ):
        return "agentos_wheel_" + hashlib.sha256(name.encode()).hexdigest()[:48]
    return name


@tool
def ask_user(text: str, options: list[str] | None = None) -> str:
    """Ask a question and wait for the user's answer.

    Supply the question in text. When specific choices help, put their labels in
    options in display order. The user can select a label or type a different answer.
    """
    return str(interrupt({"text": text, "options": options} if options else text))


def _business_tool(
    name: str,
    definition: Row,
    call: BusinessCall,
    batch_events: dict[tuple[str, str], asyncio.Event] | None = None,
    business_wires: set[str] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    budget: RunBudget | None = None,
) -> StructuredTool:
    wire = wire_name(name)

    async def invoke(runtime: ToolRuntime[Any, Row], **kwargs: Any) -> str | ToolMessage:
        if not runtime.tool_call_id:
            raise ValueError("invalid_tool_call")
        messages = runtime.state["messages"]
        msg_idx, message = next(
            (
                (idx, m)
                for idx in range(len(messages) - 1, -1, -1)
                if isinstance((m := messages[idx]), AIMessage)
                and any(c.get("id") == runtime.tool_call_id for c in m.tool_calls)
            ),
            (-1, None),
        )
        if message is None or not message.id:
            raise ValueError("invalid_tool_call")
        cur_key = (message.id, runtime.tool_call_id)
        if batch_events is not None and business_wires is not None:
            done_ids = {
                m.tool_call_id
                for m in messages[msg_idx + 1 :]
                if isinstance(m, ToolMessage) and m.tool_call_id
            }
            if completed_calls:
                done_ids |= {cid for turn, cid in completed_calls if turn == message.id}
            batch_ids = [
                str(c["id"])
                for c in message.tool_calls
                if c.get("id")
                and c.get("name") in business_wires
                and str(c["id"]) not in done_ids
            ]
            pos = batch_ids.index(runtime.tool_call_id) if runtime.tool_call_id in batch_ids else 0
            if pos > 0:
                prev_ev = batch_events.setdefault((message.id, batch_ids[pos - 1]), asyncio.Event())
                if budget is not None:
                    remaining = budget.deadline - time.monotonic()
                    if remaining <= 0:
                        raise BusinessToolError("run_deadline")
                    try:
                        async with asyncio.timeout(remaining):
                            await prev_ev.wait()
                    except TimeoutError as exc:
                        raise BusinessToolError("run_deadline") from exc
                else:
                    await prev_ev.wait()
        try:
            request = next(c for c in message.tool_calls if c["id"] == runtime.tool_call_id)
            try:
                value = await call(name, request["args"], runtime.tool_call_id, message.id)
            except RecoverableToolError as exc:
                return ToolMessage(
                    content=exc.payload(),
                    tool_call_id=runtime.tool_call_id,
                    name=wire,
                    status="error",
                )
            if isinstance(value, str):
                return value
            if (
                "server" in definition
                and isinstance(value, list)
                and value
                and all(
                    isinstance(block, dict)
                    and block.keys() == {"type", "text"}
                    and block["type"] == "text"
                    and isinstance(block["text"], str)
                    for block in value
                )
            ):
                return "\n".join(block["text"] for block in value)
            return json.dumps(value, ensure_ascii=False)
        finally:
            if batch_events is not None:
                batch_events.setdefault(cur_key, asyncio.Event()).set()

    metadata: Row = {"read_only": bool(definition.get("read_only"))}
    if "server" in definition:
        metadata.update(
            mcp_server=definition["server"],
            server_name=definition.get("server_name", definition["server"]),
            mcp_usage=definition.get("mcp_usage"),
        )
    return StructuredTool.from_function(
        coroutine=invoke,
        name=wire,
        description=definition["description"],
        args_schema=definition["parameters"],
        metadata=metadata,
    )


def configure_agent_scope(
    *,
    scope: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    base_tools: list[BaseTool],
    routes: dict[str, BackendProtocol],
    skill_mount: BackendProtocol | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    budget: RunBudget | None = None,
) -> tuple[
    list[BaseTool],
    list[FilesystemPermission],
    list[str | tuple[str, str]],
    list[BaseTool],
]:
    from .runtime import TOOL_PARAMS

    eager_tools: list[BaseTool] = list(base_tools)
    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    business_wires = {wire_name(name) for name in enabled}
    mcp_defs: list[tuple[str, Row]] = []
    for name in enabled:
        if name in plugins:
            definition = plugins[name]
        else:
            arg, description = TOOL_PARAMS[name]
            definition = {
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {arg: {"type": "string"}},
                    "required": [arg],
                },
            }
        if "server" in definition:
            mcp_defs.append((name, definition))
        else:
            eager_tools.append(
                _business_tool(
                    name, definition, call, batch_events, business_wires, completed_calls, budget
                )
            )

    deferred_mcp: list[BaseTool] = []
    if len(mcp_defs) < LAZY_MCP_THRESHOLD:
        for name, definition in mcp_defs:
            eager_tools.append(
                _business_tool(
                    name, definition, call, batch_events, business_wires, completed_calls, budget
                )
            )
    else:
        deferred_mcp = [
            _business_tool(
                name, definition, call, batch_events, business_wires, completed_calls, budget
            )
            for name, definition in mcp_defs
        ]
        routes[f"/mcp-tools/{scope}/"] = OperationIndex(
            {
                wire_name(name): f"{definition.get('label', name)} — {definition['description']}"
                for name, definition in mcp_defs
            }
        )

    sources: list[str | tuple[str, str]] = []
    allow_rules: list[FilesystemPermission] = []
    if skill_mount is not None:
        skill_prefix = f"/skills/{scope}"
        routes[f"{skill_prefix}/"] = skill_mount
        sources.append((f"{skill_prefix}/", "Bound"))
        allow_rules.append(
            FilesystemPermission(
                operations=["read"],
                paths=[skill_prefix, f"{skill_prefix}/**"],
                mode="allow",
            )
        )
    if deferred_mcp:
        mcp_prefix = f"/mcp-tools/{scope}"
        sources.append((f"{mcp_prefix}/", "MCP Operation"))
        allow_rules.append(
            FilesystemPermission(
                operations=["read"],
                paths=[mcp_prefix, f"{mcp_prefix}/**"],
                mode="allow",
            )
        )

    permissions: list[FilesystemPermission] = [
        *allow_rules,
        FilesystemPermission(
            operations=["read", "write"],
            paths=["/skills", "/skills/**", "/mcp-tools", "/mcp-tools/**"],
            mode="deny",
        ),
        FilesystemPermission(
            operations=["write"],
            paths=[
                "/large_tool_results",
                "/large_tool_results/**",
                "/conversation_history",
                "/conversation_history/**",
            ],
            mode="deny",
        ),
    ]
    return eager_tools, permissions, sources, deferred_mcp


def build_graph(
    model: BaseChatModel,
    instructions: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    checkpointer: BaseCheckpointSaver[Any],
    framework_receipt: FrameworkReceipt,
    conversation: ConversationMiddleware | None = None,
    saved_result: SavedResult | None = None,
    skill_mount: BackendProtocol | None = None,
    extra_routes: dict[str, BackendProtocol] | None = None,
    specialists: list[SpecialistDefinition] | None = None,
    subagents: list[SubAgent] | None = None,
    budget: RunBudget | None = None,
    grader_model: BaseChatModel | None = None,
    tool_receipts_loader: Callable[[], list[Row]] | None = None,
    on_rubric_evaluation: Callable[[RubricEvaluation], None] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    telemetry: RunTelemetry | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    routes: dict[str, BackendProtocol] = dict(extra_routes or {})
    tools, permissions, sources, deferred_mcp = configure_agent_scope(
        scope="main",
        enabled=enabled,
        plugins=plugins,
        call=call,
        base_tools=[ask_user],
        routes=routes,
        skill_mount=skill_mount,
        completed_calls=completed_calls,
        budget=budget,
    )
    prepared_specialists: list[
        tuple[
            SpecialistDefinition,
            list[BaseTool],
            list[FilesystemPermission],
            list[str | tuple[str, str]],
            list[BaseTool],
        ]
    ] = []
    for spec in specialists or ():
        sub_tools, sub_perms, sub_sources, sub_deferred = configure_agent_scope(
            scope=f"sub-{spec.agent_id}",
            enabled=spec.enabled,
            plugins=plugins,
            call=spec.call,
            base_tools=[ask_user],
            routes=routes,
            skill_mount=spec.skill_mount,
            completed_calls=completed_calls,
            budget=budget,
        )
        prepared_specialists.append((spec, sub_tools, sub_perms, sub_sources, sub_deferred))

    backend: BackendProtocol = (
        CompositeBackend(default=StateBackend(), routes=routes) if routes else StateBackend()
    )
    wire_to_logical: dict[str, tuple[str, str | None]] = {}
    for tool_id, tool_def in plugins.items():
        disp = str(tool_def.get("remote_name") or tool_def.get("name") or tool_id)
        srv_disp = str(tool_def["server_name"]) if tool_def.get("server_name") else None
        wire_to_logical[wire_name(tool_id)] = (disp, srv_disp)
        wire_to_logical[tool_id] = (disp, srv_disp)
    subagent_map: dict[str, tuple[str, str]] = {
        "general-purpose": ("general-purpose", "general-purpose"),
        **{spec.subagent_name: (spec.agent_id, spec.display_name) for spec in (specialists or ())},
    }
    budget_notice = BudgetNoticeMiddleware(budget)
    conv = conversation or ConversationMiddleware(())
    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        *(
            [
                TelemetryToolMiddleware(
                    telemetry,
                    stage="agent",
                    wire_to_logical=wire_to_logical,
                    subagent_map=subagent_map,
                )
            ]
            if telemetry is not None
            else []
        ),
        MeteredFilesystemMiddleware(backend, framework_receipt, saved_result),
        conv,
        TodoListMiddleware(),
        budget_notice,
    ]
    if sources:
        deferred_paths = {
            t.name: f"/mcp-tools/main/{operation_slug(t.name)}/SKILL.md" for t in deferred_mcp
        }
        middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=deferred_paths,
            )
        )
    if grader_model is not None:
        readonly_fs_tools = [
            t
            for t in FilesystemMiddleware(backend=StateBackend()).tools
            if t.name in {"ls", "read_file", "grep", "glob"}
        ]

        def build_grader_state(state: RubricState, iteration: int) -> dict[str, Any]:
            raw_files = state.get("files")
            files: dict[str, Any] = {
                k: v
                for k, v in (raw_files.items() if isinstance(raw_files, dict) else ())
                if not k.startswith(("/skills/", "/mcp-tools/"))
            }
            latest_answer = next(
                (
                    m.text
                    for m in reversed(state.get("messages", ()))
                    if isinstance(m, AIMessage) and not m.tool_calls
                ),
                "",
            )
            files["/final_answer.md"] = create_file_data(latest_answer)
            receipts = tool_receipts_loader() if tool_receipts_loader is not None else []
            index_entries: list[Row] = []
            for idx, rec in enumerate(receipts, start=1):
                seq_num = int(rec.get("seq") or idx)
                safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(rec.get("tool") or "tool"))[:48]
                file_path = f"/tool_receipts/{seq_num:04d}_{safe}.json"
                index_entries.append(
                    {
                        "seq": seq_num,
                        "tool": rec.get("tool"),
                        "status": rec.get("status"),
                        "path": file_path,
                    }
                )
                files[file_path] = create_file_data(
                    json.dumps(rec, ensure_ascii=False, indent=2)
                )
            files["/tool_receipts/index.json"] = create_file_data(
                json.dumps(index_entries, ensure_ascii=False, indent=2)
            )
            return {"files": files}

        grader_mw: list[AgentMiddleware[Any, Any, Any]] = [
            *(
                [
                    TelemetryToolMiddleware(
                        telemetry,
                        stage="grader",
                        wire_to_logical=wire_to_logical,
                    )
                ]
                if telemetry is not None
                else []
            ),
            budget_notice,
        ]
        middleware.append(
            RubricMiddleware(
                model=grader_model,
                system_prompt=GRADER_SYSTEM_PROMPT + _GRADER_FS_HINT,
                max_iterations=2,
                tools=readonly_fs_tools,
                grader_middleware=grader_mw,
                grader_state_schema=FilesystemState,
                build_grader_state=build_grader_state,
                on_evaluation=on_rubric_evaluation,
            )
        )

    gp_middleware: list[AgentMiddleware[Any, Any, Any]] = [
        *(
            [
                TelemetryToolMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    wire_to_logical=wire_to_logical,
                    subagent_map=subagent_map,
                )
            ]
            if telemetry is not None
            else []
        ),
        MeteredFilesystemMiddleware(backend, framework_receipt, saved_result),
        conv,
        TodoListMiddleware(),
        budget_notice,
    ]
    if sources:
        deferred_paths = {
            t.name: f"/mcp-tools/main/{operation_slug(t.name)}/SKILL.md" for t in deferred_mcp
        }
        gp_middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=deferred_paths,
            )
        )
    all_subagents: list[SubAgent] = [
        {**GENERAL_PURPOSE_SUBAGENT, "middleware": gp_middleware},
        *(subagents or []),
    ]
    for spec, sub_tools, sub_perms, sub_sources, sub_deferred in prepared_specialists:
        sub_mw: list[AgentMiddleware[Any, Any, Any]] = [
            *(
                [
                    TelemetryToolMiddleware(
                        telemetry,
                        stage=f"sub:{spec.agent_id}",
                        wire_to_logical=wire_to_logical,
                        subagent_map=subagent_map,
                    )
                ]
                if telemetry is not None
                else []
            ),
            MeteredFilesystemMiddleware(backend, framework_receipt, saved_result),
            conv,
            TodoListMiddleware(),
            budget_notice,
        ]
        if sub_sources:
            sub_deferred_paths = {
                t.name: f"/mcp-tools/sub-{spec.agent_id}/{operation_slug(t.name)}/SKILL.md"
                for t in sub_deferred
            }
            sub_mw.append(
                OperationDiscovery(
                    backend=backend,
                    sources=sub_sources,
                    tools=sub_deferred,
                    deferred_paths=sub_deferred_paths,
                )
            )
        all_subagents.append(
            {
                "name": spec.subagent_name,
                "description": spec.description,
                "system_prompt": spec.instructions,
                "model": spec.model,
                "tools": sub_tools,
                "permissions": sub_perms,
                "middleware": sub_mw,
            }
        )
    return create_deep_agent(
        model=model,
        system_prompt=instructions,
        tools=tools,
        subagents=all_subagents,
        permissions=permissions,
        checkpointer=checkpointer,
        backend=backend,
        middleware=middleware,
    )
