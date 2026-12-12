"""Build the Deep Agents graph for one authorized execution version."""

import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.backends.utils import sanitize_tool_call_id
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware.filesystem import FilesystemPermission, FsToolName
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT, SubAgent
from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.tools import StructuredTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from .delegation_graph import IsolatedContexts, WorkspaceDelegation
from .store import Row
from .tool_batch import ToolBatch, substep

EVIDENCE_INLINE_LIMIT = 6000

BusinessCall = Callable[[str, Row, str, str], Awaitable[object]]
FrameworkReceipt = Callable[[str, str, str, str, Row], Awaitable[None]]
SavedResult = Callable[[str, str, int], Awaitable[None]]
_FILE_TOOLS: list[FsToolName] = [
    "ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"
]
_FRAMEWORK_TOOLS = {
    *_FILE_TOOLS, "task", "track_pull_request", "query_saved_result", "read_child_evidence",
}
_RESERVED = {
    *_FRAMEWORK_TOOLS,
    "read_skill",
    "execute",
    "write_todos",
    "ask_user",
    "delegate_to_agents",
    "delegate_contexts",
}


class ConversationMiddleware(PatchToolCallsMiddleware):
    @property
    def name(self) -> str:
        # Install in the existing conversation-history slot on both parent and child.
        return "PatchToolCallsMiddleware"

    def __init__(self, supplements: tuple[HumanMessage, ...]):
        self.supplements = supplements

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        # Wait for the interrupted tool batch to finish so every provider tool call
        # stays adjacent to its results. The checkpoint keeps the user messages.
        if self.supplements and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            return {"messages": [msg for msg in self.supplements if msg.id not in seen]}
        return None


class TranscriptHistoryMiddleware(AgentMiddleware[Any, Any, Any]):
    """Occupy Deep Agents' summarization slot so deterministic model_history owns compaction."""

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"


class ForwardedQuestions(AgentMiddleware[Any, Any, Any]):
    """Present questions already requested by the parent before invoking the child model."""

    def __init__(self, questions: list[ToolCall]) -> None:
        self.questions = questions

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> AIMessage | ModelResponse[Any]:
        if self.questions:
            questions, self.questions = self.questions, []
            return AIMessage(content="", tool_calls=questions)
        return await handler(request)


class MeteredFilesystemMiddleware(FilesystemMiddleware[Any, Any]):
    # Deep Agents shares this default slot (matched by name) with its delegated agent.
    @property
    def name(self) -> str:
        return "FilesystemMiddleware"

    def __init__(
        self, backend: StateBackend, receipt: FrameworkReceipt, saved: SavedResult | None,
        batches: ToolBatch | None = None,
    ) -> None:
        # The framework also uses this value to bound a read_file response.
        super().__init__(
            backend=backend, tools=_FILE_TOOLS, tool_token_limit_before_evict=6000,
            permissions=[FilesystemPermission(operations=["write"], paths=["/large_tool_results/**"],
                                              mode="deny")],
        )
        self.batches = batches
        self.receipt = receipt
        self.saved = saved

    async def _aprocess_large_message(
        self, message: ToolMessage, resolved_backend: BackendProtocol,
    ) -> tuple[ToolMessage, bool]:
        if isinstance(message.content, str) and len(message.content) > EVIDENCE_INLINE_LIMIT:
            path = f"{self._large_tool_results_prefix}/{sanitize_tool_call_id(message.tool_call_id)}"
            files = evidence_files(path, message.content)
            for file_path, content in files.items():
                written = await resolved_backend.awrite(file_path, content)
                if written.error:
                    break
                if self.saved:
                    await self.saved(message.tool_call_id, file_path, content.count("\n") + 1)
            else:
                content = files[path]
                directory, name = path.rsplit("/", 1)
                idx_path = f"{directory}/index/{name}"
                idx_text = files.get(idx_path)
                manifest_path = f"{directory}/manifest/{name}.json"
                manifest_text = files.get(manifest_path)
                manifest_summary = ""
                manifest_count = 0
                if manifest_text is not None:
                    try:
                        parsed_manifest = json.loads(manifest_text)
                        manifest_count = int(parsed_manifest.get("count", 0))
                        entries = parsed_manifest.get("items", [])[:15]
                        lines_m = [
                            f"- [{e['index']}] {e['path']} ({e['lines']} lines) {e['summary']}".strip()
                            for e in entries
                        ]
                        if manifest_count > len(entries):
                            lines_m.append(f"... (+{manifest_count - len(entries)} more in {manifest_path})")
                        manifest_summary = "\n".join(lines_m)
                    except ValueError:
                        manifest_path = ""
                text = evidence_preview(
                    path,
                    content,
                    has_raw=f"{directory}/raw/{name}" in files,
                    index_path=idx_path if idx_text is not None else None,
                    item_count=manifest_count or (idx_text.count("\n") + 1 if idx_text is not None else 0),
                    manifest_path=manifest_path if manifest_summary else None,
                    manifest_summary=manifest_summary,
                )
                return message.model_copy(update={"content": text, "additional_kwargs":
                    {**message.additional_kwargs, "evidence_path": path,
                     "manifest_preview": bool(manifest_summary)}}), True
        return message, False

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        # Deep Agents installs this middleware in its outer filesystem slot. Enter the
        # batch before either a local short-circuit or a forwarded call can record a receipt.
        message = request.state["messages"][-1]
        call_id = request.tool_call["id"]
        if self.batches is not None and isinstance(message, AIMessage) and call_id:
            position = sum(isinstance(item, AIMessage) for item in request.state["messages"])
            async with self.batches.slot(message, call_id, position):
                return await self._metered_call(request, handler)
        return await self._metered_call(request, handler)

    async def _metered_call(
        self, request: ToolCallRequest,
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
            name in {"read_file", "grep", "query_saved_result"}
            and isinstance(path, str)
            and path.startswith(self._large_tool_results_prefix + "/")
        ):
            evidence = {"path": path}
            if name == "read_file":
                evidence.update({
                    key: args[key] for key in ("offset", "limit") if isinstance(args.get(key), int)
                })
        if name == "read_file" and isinstance(path, str) and path.startswith("/run_history/"):
            from .model_history import read_transcript
            value = read_transcript(request.state["messages"], path.removeprefix("/run_history/"),
                                    max(0, int(args.get("offset", 0))), max(1, int(args.get("limit", 100))))
            await self.receipt(name, "completed", message.id, call_id, {"path": path})
            return ToolMessage(content=value, tool_call_id=call_id, name=name)
        try:
            result = await super().awrap_tool_call(request, handler)
        except GraphBubbleUp:
            # A child asking for input suspends the parent delegation until resume.
            raise
        except Exception:
            await self.receipt(name, "failed", message.id, call_id, evidence)
            raise
        # Successful delegations return a state update. A refused delegation returns
        # a tool message, even when the underlying framework labels it a success.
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


def evidence_preview(
    path: str,
    text: str,
    *,
    has_raw: bool = False,
    index_path: str | None = None,
    item_count: int = 0,
    manifest_path: str | None = None,
    manifest_summary: str = "",
) -> str:
    if len(text) <= EVIDENCE_INLINE_LIMIT:
        return text
    total = text.count("\n") + 1
    directory, name = path.rsplit("/", 1)
    index_note = f"Index ({item_count} items): {index_path}. " if index_path and item_count else ""
    source = f"Raw JSON (only if needed): {directory}/raw/{name}. " if has_raw else ""
    if manifest_path and manifest_summary:
        return (
            f"Saved evidence: {path} ({total} lines, {item_count} items). "
            f"Manifest: {manifest_path}. {index_note}"
            f'Use query_saved_result(path="{path}", key=..., filter_expr=...) or read_file on '
            f"individual item paths below instead of paging raw offsets. {source}\n"
            f"{manifest_summary}"
        )
    preview = text[:480]
    offset = preview.count("\n")
    return (
        f"Saved evidence: {path} ({total} lines). {index_note}Continue with read_file offset={offset} "
        f"(use large windows like limit=300 or batch multiple read_file calls in one turn) "
        f"or search with grep. {source}\n{preview}"
    )


def _short_scalars(record: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, val in record.items():
        if isinstance(val, (bool, int, float)) or (
            isinstance(val, str) and 0 < len(val) <= 120 and "\n" not in val
        ):
            parts.append(f"{key}={json.dumps(val, ensure_ascii=False)}")
            if len(parts) == 4:
                break
    return " ".join(parts)


def _append_record_lines(lines: list[str], record: dict[str, Any]) -> None:
    for key, val in record.items():
        if isinstance(val, str) and "\n" in val:
            lines.append(f"{key}:")
            lines.extend(val.splitlines())
        elif isinstance(val, (dict, list)):
            dumped = json.dumps(val, ensure_ascii=False, indent=2).splitlines()
            if len(dumped) <= 1:
                lines.append(f"{key}: {dumped[0] if dumped else 'null'}")
            else:
                lines.append(f"{key}:")
                lines.extend("  " + row for row in dumped)
        else:
            lines.append(f"{key}: {json.dumps(val, ensure_ascii=False)}")


def _safe_item_key(record: dict[str, Any], index: int) -> str:
    for val in record.values():
        if isinstance(val, str) and 0 < len(val.strip()) <= 120 and "\n" not in val:
            cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", val.strip()).strip("._-")
            if cleaned:
                return f"{index:03d}_{cleaned[:48]}"
    return f"{index:03d}"


def _traverse_key(obj: Any, key: str) -> Any:
    current = obj
    for part in (p for p in re.split(r"\.|\[|\]", key) if p):
        if isinstance(current, list):
            try:
                idx = int(part)
            except ValueError as exc:
                raise KeyError(part) from exc
            if idx < 0 or idx >= len(current):
                raise KeyError(part)
            current = current[idx]
        elif isinstance(current, dict):
            if part not in current:
                raise KeyError(part)
            current = current[part]
        else:
            raise KeyError(part)
    return current


def _matches_filter(record: dict[str, Any], filter_expr: str) -> bool:
    for clause in (c.strip() for c in filter_expr.split(",") if c.strip()):
        if "~" in clause:
            field, needle = clause.split("~", 1)
            val = record.get(field.strip())
            if val is None or needle.strip().lower() not in str(val).lower():
                return False
        elif "=" in clause:
            field, expected = clause.split("=", 1)
            val = record.get(field.strip())
            if val is None or str(val).lower() != expected.strip().lower():
                return False
    return True


class _LookupMiss(ValueError):
    """A structured query completed without a usable result."""


def query_saved_evidence(
    files: Row, path: str, key: str = "", filter_expr: str = "", limit: int = 20
) -> str:
    try:
        return _lookup(files, path, key, filter_expr, limit)
    except _LookupMiss as exc:
        return str(exc)


def _lookup(
    files: Row, path: str, key: str = "", filter_expr: str = "", limit: int = 20
) -> str:
    """Query a saved structured tool result by manifest, key path, or filter expression."""
    bound_limit = max(1, min(limit, 100))
    directory, _, name = path.rpartition("/")
    raw_path = f"{directory}/raw/{name}" if directory else ""
    manifest_path = f"{directory}/manifest/{name}.json" if directory else ""
    if not key.strip() and not filter_expr.strip() and manifest_path in files:
        manifest_entry = files[manifest_path]
        content = manifest_entry.get("content", "") if isinstance(manifest_entry, dict) else ""
        if isinstance(content, str):
            try:
                manifest = json.loads(content)
                entries = manifest.get("items", [])[:bound_limit]
                rows = [
                    f"[{e['index']}] {e['path']} offset={e.get('offset', 0)} "
                    f"({e['lines']} lines) {e['summary']}".strip()
                    for e in entries
                ]
                return f"Manifest ({manifest.get('count', len(entries))} items):\n" + "\n".join(rows)
            except ValueError:
                pass
    target = raw_path if raw_path in files else path
    entry = files.get(target)
    raw = entry.get("content", "") if isinstance(entry, dict) else ""
    if not isinstance(raw, str) or not raw:
        raise _LookupMiss(f"Saved result not found: {path}")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise _LookupMiss(f"Saved result is not JSON ({target}); use read_file or grep.")
    result: Any = parsed
    if key.strip():
        try:
            result = _traverse_key(parsed, key.strip())
        except KeyError:
            raise _LookupMiss(f"Key not found: {key}")
    if filter_expr.strip():
        items: list[Any] | None = None
        if isinstance(result, list):
            items = result
        elif isinstance(result, dict):
            lists = [v for v in result.values() if isinstance(v, list)]
            if len(lists) == 1:
                items = lists[0]
        if items is None:
            raise _LookupMiss(f"Filter requires a list target: {filter_expr}")
        matched = [
            item for item in items if isinstance(item, dict) and _matches_filter(item, filter_expr)
        ]
        result = matched[:bound_limit]
        if not result:
            raise _LookupMiss(f"No items matched filter: {filter_expr}")
    if isinstance(result, str):
        rendered = result
    else:
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if len(rendered) > EVIDENCE_INLINE_LIMIT:
        return rendered[:EVIDENCE_INLINE_LIMIT] + "\n...[truncated; narrow key or filter_expr]"
    return rendered


def evidence_files(path: str, content: str) -> dict[str, str]:
    """Keep original structured blocks available alongside a line-oriented source view."""
    if len(content) <= EVIDENCE_INLINE_LIMIT or not content.startswith(("[", "{")):
        return {path: content}
    try:
        blocks = json.loads(content)
    except ValueError:
        return {path: content}
    directory, name = path.rsplit("/", 1)
    raw_path = f"{directory}/raw/{name}"
    if isinstance(blocks, dict) and len(blocks) == 1:
        # Structured MCP output can wrap an entire document in a single string.
        value = next(iter(blocks.values()))
        if isinstance(value, str) and "\n" in value:
            return {raw_path: content, path: value}
    if isinstance(blocks, list):
        lines: list[str] = []
        resource_view = False
        mcp_keys = {"type", "text", "resource", "annotations", "_meta"}
        for block in blocks:
            if not isinstance(block, dict) or not set(block).issubset(mcp_keys):
                break
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                lines.append(block["text"])
            elif block.get("type") == "resource" and isinstance(block.get("resource"), dict):
                resource = block["resource"]
                if not isinstance(resource.get("text"), str):
                    break
                resource_view = True
                lines.extend([str(resource.get("uri", "")), resource["text"]])
            else:
                break
        else:
            if lines:
                if resource_view:
                    lines.insert(0, f"Original MCP blocks: {raw_path}")
                return {raw_path: content, path: "\n".join(lines)}
    records: list[dict[str, Any]] | None = None
    meta: dict[str, Any] = {}
    if isinstance(blocks, list) and len(blocks) >= 2 and all(isinstance(x, dict) for x in blocks):
        records = blocks
    elif isinstance(blocks, dict):
        list_fields = [
            k
            for k, v in blocks.items()
            if isinstance(v, list) and len(v) >= 2 and all(isinstance(x, dict) for x in v)
        ]
        if len(list_fields) == 1 and all(
            v is None or isinstance(v, (str, int, float, bool))
            for k, v in blocks.items()
            if k != list_fields[0]
        ):
            records = blocks[list_fields[0]]
            meta = {k: v for k, v in blocks.items() if k != list_fields[0]}
    if records is not None:
        out_lines: list[str] = []
        if meta:
            _append_record_lines(out_lines, meta)
        index_lines: list[str] = []
        manifest_items: list[dict[str, Any]] = []
        item_views: dict[str, str] = {}
        total_items = len(records)
        for idx, item in enumerate(records, 1):
            start = len(out_lines)
            summary = _short_scalars(item)
            header = f"=== [{idx}/{total_items}] {summary} ===" if summary else f"=== [{idx}/{total_items}] ==="
            out_lines.append(header)
            _append_record_lines(out_lines, item)
            span = len(out_lines) - start
            index_lines.append(
                f"{idx}: offset={start} lines={span}" + (f" | {summary}" if summary else "")
            )
            safe_key = _safe_item_key(item, idx)
            item_path = f"{directory}/items/{name}/{safe_key}.txt"
            if idx <= 200:
                item_text = "\n".join(out_lines[start:])
                item_views[item_path] = item_text
                chars = len(item_text)
            else:
                chars = sum(len(ln) + 1 for ln in out_lines[start:])
            manifest_items.append(
                {
                    "index": idx,
                    "key": safe_key,
                    "path": item_path if idx <= 200 else path,
                    "offset": 0 if idx <= 200 else start,
                    "source_offset": start,
                    "lines": span,
                    "chars": chars,
                    "summary": summary,
                }
            )
        views = {raw_path: content, path: "\n".join(out_lines), **item_views}
        views[f"{directory}/manifest/{name}.json"] = json.dumps(
            {"path": path, "raw": raw_path, "count": total_items, "meta": meta, "items": manifest_items},
            ensure_ascii=False,
            indent=2,
        )
        if total_items >= 8:
            views[f"{directory}/index/{name}"] = "\n".join(index_lines)
        return views
    if isinstance(blocks, dict) and any(isinstance(v, str) and "\n" in v for v in blocks.values()):
        single_lines: list[str] = []
        _append_record_lines(single_lines, blocks)
        return {raw_path: content, path: "\n".join(single_lines)}
    if "\n" not in content and isinstance(blocks, (list, dict)):
        return {raw_path: content, path: json.dumps(blocks, ensure_ascii=False, indent=2)}
    return {path: content}


def tool_evidence(definition: Row, value: object) -> str:
    if isinstance(value, str):
        return value
    if "server" in definition and isinstance(value, list) and value and all(
        isinstance(block, dict) and block.keys() == {"type", "text"}
        and block["type"] == "text" and isinstance(block["text"], str) for block in value
    ):
        return "\n".join(block["text"] for block in value)
    return json.dumps(value, ensure_ascii=False)


def _business_tool(
    name: str, definition: Row, call: BusinessCall, subagent_write_lock: asyncio.Lock
) -> StructuredTool:
    # Framework arguments are injected by the tool node. The original AI message
    # retains all wheel arguments, including a user-defined parameter named runtime.
    async def invoke(runtime: ToolRuntime[Any, Row], **kwargs: Any) -> str:
        message = runtime.state["messages"][-1]
        if not isinstance(message, AIMessage) or not message.id or not runtime.tool_call_id:
            raise ValueError("invalid_tool_call")
        request = next(c for c in message.tool_calls if c["id"] == runtime.tool_call_id)
        position = sum(isinstance(item, AIMessage) for item in runtime.state["messages"])
        lock = None if definition.get("read_only") else subagent_write_lock
        async with substep(message, runtime.tool_call_id, position, lock):
            value = await call(name, request["args"], runtime.tool_call_id, message.id)
        return tool_evidence(definition, value)

    from .pending_writes import KEY_NAMES

    schema = definition["parameters"]
    properties = schema.get("properties", {})
    if not definition.get("read_only") and KEY_NAMES.intersection(properties):
        schema = schema | {"properties": {k: v for k, v in properties.items() if k not in KEY_NAMES}}
        if "required" in schema:
            schema["required"] = [k for k in schema["required"] if k not in KEY_NAMES]
    return StructuredTool.from_function(
        coroutine=invoke,
        name=wire_name(name),
        description=definition["description"],
        args_schema=schema,
    )


def build_graph(
    model: BaseChatModel,
    instructions: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    checkpointer: BaseCheckpointSaver[Any],
    framework_receipt: FrameworkReceipt,
    conversation: ConversationMiddleware | None = None,
    delegation: WorkspaceDelegation | None = None,
    forwarded_questions: list[ToolCall] | None = None,
    track_pr: Callable[..., Awaitable[Row]] | None = None,
    saved_result: SavedResult | None = None,
    serial_resume: bool = False,
    contexts: IsolatedContexts | None = None,
    execution_harness: AgentMiddleware[Any, Any, Any] | None = None,
    skill_reader: Callable[[str, str, str, str], Awaitable[str]] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    from .runtime import TOOL_PARAMS

    @tool
    async def track_pull_request(
        pr_url: str | None = None, interval_minutes: int | None = None,
    ) -> str:
        """Start or update ongoing GitHub PR tracking when explicitly requested by the user.

        For a new subscription supply the full GitHub pull request URL. For an interval
        change in a thread tracking one PR, omit its URL. Supply a positive interval in
        minutes only if the user specified it. Otherwise omit it to keep the current
        schedule (one minute for new tracking). For a one-time read use a read tool.
        A pause in the result means no polling until the user connects a Sync account.
        """
        if track_pr is None:
            raise ValueError("tracking_unavailable")
        return json.dumps(await track_pr(pr_url=pr_url, interval_minutes=interval_minutes))

    @tool
    def query_saved_result(
        path: str,
        runtime: ToolRuntime[Any, Row],
        key: str = "",
        filter_expr: str = "",
        limit: int = 20,
    ) -> ToolMessage:
        """Query a saved structured tool result under /large_tool_results/ by manifest, dot-path key, or filter.

        Leave key and filter_expr empty to view the manifest. Use key like "0.patch" or "meta.id"
        for direct field access, or filter_expr like "status=modified,filename~store.py" to filter records.
        """
        try:
            value = _lookup(runtime.state.get("files", {}), path, key, filter_expr, limit)
        except _LookupMiss as exc:
            return ToolMessage(content=str(exc), tool_call_id=runtime.tool_call_id, status="error")
        return ToolMessage(content=value, tool_call_id=runtime.tool_call_id)

    tools = [ask_user, track_pull_request, query_saved_result]
    if skill_reader is not None:
        reader = skill_reader

        @tool
        async def read_skill(name: str, runtime: ToolRuntime[Any, Row], path: str = "SKILL.md") -> str:
            """Read a selected skill's instructions or one of its packaged reference files."""
            message = runtime.state["messages"][-1]
            if not isinstance(message, AIMessage) or not message.id or not runtime.tool_call_id:
                raise ValueError("invalid_tool_call")
            return await reader(name, path, message.id, runtime.tool_call_id)

        tools.append(read_skill)
    subagent_write_lock = asyncio.Lock()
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
        tools.append(_business_tool(name, definition, call, subagent_write_lock))

    backend = StateBackend()
    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        MeteredFilesystemMiddleware(
            backend, framework_receipt, saved_result,
            batches=ToolBatch(
                {"read_file", "grep", "ls", "glob", "read_skill", "read_child_evidence", "query_saved_result"}
                | {wire_name(n) for n, p in plugins.items() if p.get("read_only")},
                serial_resume,
            ),
        ),
        TranscriptHistoryMiddleware(),
        conversation or ConversationMiddleware(()),
    ]
    if contexts is not None:
        middleware.append(contexts)
    if execution_harness is not None:
        middleware.append(execution_harness)
    if delegation is not None:
        middleware.append(delegation)
    if forwarded_questions:
        middleware.append(ForwardedQuestions(forwarded_questions))
    subagents: list[SubAgent] | None = None
    if execution_harness is not None and hasattr(execution_harness, "for_subagent"):
        sub_mw: list[Any] = [
            MeteredFilesystemMiddleware(backend, framework_receipt, saved_result),
            TranscriptHistoryMiddleware(),
            conversation or ConversationMiddleware(()),
            execution_harness.for_subagent(),
        ]
        subagents = [
            {
                **GENERAL_PURPOSE_SUBAGENT,
                "model": model,
                "tools": tools,
                "middleware": sub_mw,
            }
        ]
    return create_deep_agent(
        model=model,
        system_prompt=instructions,
        tools=tools,
        subagents=subagents,
        checkpointer=checkpointer,
        backend=backend,
        middleware=middleware,
    ).with_config(max_concurrency=1 if serial_resume else 8)
