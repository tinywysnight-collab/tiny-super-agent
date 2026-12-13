"""Configure the stock Deep Agents summarizer and enforce the provider wire budget."""

import json
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any, cast

from deepagents.backends import StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.middleware.summarization import (
    SummarizationMiddleware,
    compute_summarization_defaults,
    create_summarization_middleware,
)
from langchain.agents.middleware import ExtendedModelResponse, ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    MessageLikeRepresentation,
    ToolCall,
    ToolMessage,
)
from langchain_core.utils.function_calling import convert_to_openai_tool

from .context_budget import NOTICE_TOKENS
from .model_history import (
    CLEAR_MIN_CHARS,
    TRANSCRIPTS,
    _message_weight,
    clear_old_tool_outputs,
    clear_tool_output,
    compact_history,
)
from .run_guards import immutable_window, signature
from .store import Row


class HistoryLimitExceeded(Exception):
    """The protected exchanges alone cannot fit on this connection."""


def _tokens(
    messages: Iterable[MessageLikeRepresentation],
    *,
    tools: list[Any] | None = None,
) -> int:
    # Include provider-only reasoning and JSON escaping of the external data envelope.
    size = len(json.dumps([convert_to_openai_tool(t) for t in tools]).encode()) if tools else 0
    for item in messages:
        content = item.text if isinstance(item, BaseMessage) else item
        encoded = json.dumps(content, ensure_ascii=False)
        if isinstance(item, AIMessage):
            size += len(json.dumps(json.dumps(item.tool_calls)).encode())
            size += len(
                json.dumps(
                    item.additional_kwargs.get("reasoning_content", ""), ensure_ascii=False
                ).encode()
            )
        elif isinstance(item, ToolMessage):
            # Tool results are JSON strings inside the external-data envelope.
            encoded = json.dumps(encoded, ensure_ascii=False)
            size += 64 + len(item.tool_call_id)
        size += 48 + len(encoded.encode())
    return (size + 2) // 3


def _references(messages: Sequence[BaseMessage]) -> str:
    """Preserve retrieval handles and gaps independently of the generated prose."""
    parts = []
    for item in messages:
        if isinstance(item, AIMessage):
            parts.append(f"{TRANSCRIPTS}{item.id}")
            if item.text:
                parts.append(item.text[:240])
        elif isinstance(item, ToolMessage):
            if ref := item.additional_kwargs.get("evidence_path"):
                parts.append(str(ref))
            parts.extend(
                line[:180]
                for line in item.text.splitlines()[:5]
                if line.startswith(("Error", "Unverified", "Unread ", "Saved "))
            )
    return "\n".join(dict.fromkeys(parts))


def _restore_deliveries(
    original: list[BaseMessage], projected: list[BaseMessage], available: int
) -> None:
    """After tools close, spend spare space on previously delivered source bodies.

    Restore small windows first. For material that cannot fit, keep the handle
    and make the missing evidence explicit within the existing tool boundary.
    """
    pending = []
    for index, (source, view) in enumerate(zip(original, projected, strict=True)):
        if isinstance(source, ToolMessage) and view is not source:
            delta = _tokens([source]) - _tokens([view])
            pending.append((delta, index))
    for delta, index in sorted(pending):
        if delta <= available:
            projected[index] = original[index]
            available -= delta
        elif available >= 32 and not projected[index].text.startswith("Unverified: result omitted,"):
            current = projected[index]
            projected[index] = current.model_copy(
                update={
                    "content": current.text
                    + "\nUnverified: original passage omitted, tools closed."
                }
            )
            available -= 32


def _complete_batch(messages: list[AnyMessage], start: int, turn: AIMessage) -> bool:
    """Only count contiguous batches with exactly one result for every call."""
    end = start + 1 + len(turn.tool_calls)
    if end < len(messages) and isinstance(messages[end], ToolMessage):
        return False
    ids = {call["id"] for call in turn.tool_calls}
    return (
        len(ids) == len(turn.tool_calls)
        and all(ids)
        and ids == {m.tool_call_id for m in messages[start + 1 : end] if isinstance(m, ToolMessage)}
    )


def _repeatable_read(call: ToolCall, result: ToolMessage) -> bool:
    args = call["args"]
    offset, limit = args.get("offset", 0), args.get("limit", 1)
    return (
        result.status == "success"
        and result.name in (None, "read_file")
        and "source_result_digest" not in result.additional_kwargs
        and isinstance(result.content, str)
        and len(result.content) > CLEAR_MIN_CHARS
        and args.keys() <= {"file_path", "offset", "limit"}
        and type(offset) is int
        and offset >= 0
        and type(limit) is int
        and limit > 0
    )


def _mark_saved_reads(
    request: ModelRequest[Any], *, reduce_duplicates: bool = False
) -> ModelRequest[Any]:
    """Identify real, immutable read windows without mutating the graph transcript."""
    files = cast(Row, request.state).get("files", {})
    if not files:
        return request
    messages = list(request.messages)
    reads: dict[str, ToolCall] = {}
    previous: dict[tuple[str, str], deque[tuple[int, int, str]]] = defaultdict(deque)
    batch = 0
    turn_id = None
    for i, msg in enumerate(messages):
        if isinstance(msg, AIMessage):
            reads = {
                c["id"]: c
                for c in msg.tool_calls
                if c["id"] and c["name"] == "read_file" and immutable_window(c, files)
            }
            turn_id = None
            if reduce_duplicates and msg.tool_calls and _complete_batch(messages, i, msg):
                batch += 1
                turn_id = msg.id
        elif isinstance(msg, ToolMessage) and (call := reads.get(msg.tool_call_id)):
            path = call["args"]["file_path"]
            messages[i] = msg.model_copy(
                update={"additional_kwargs": {**msg.additional_kwargs, "evidence_path": path}}
            )
            if turn_id and files[path] is not None and _repeatable_read(call, msg):
                # Replay the trigger at the matching read, not when an unrelated
                # turn moves the two-batch protection boundary.
                copies = previous[signature(call), msg.text]
                while copies and copies[0][0] < batch - 2:
                    _, pos, old_turn = copies.popleft()
                    old = messages[pos]
                    assert isinstance(old, ToolMessage)
                    messages[pos], _ = clear_tool_output(old, old_turn)
                copies.append((batch, i, turn_id))
        elif not isinstance(msg, ToolMessage):
            reads = {}
    return request.override(messages=messages)


def _fit_saved_results(projected: list[BaseMessage], budget: int, finalizing: bool) -> int:
    """Only after native offload and ordinary clearing, shrink recoverable bodies."""
    candidates: list[tuple[int, int, str]] = []
    starts = [i for i, m in enumerate(projected) if isinstance(m, AIMessage) and m.tool_calls]
    if not starts:
        return 0
    start = starts[-2] if len(starts) > 1 else starts[0]
    turn = None
    for i in range(start, len(projected)):
        item = projected[i]
        if isinstance(item, AIMessage):
            turn = item.id
        elif isinstance(item, ToolMessage) and item.status != "error" and turn:
            path = item.additional_kwargs.get("evidence_path")
            if isinstance(path, str) and path.startswith("/large_tool_results/"):
                candidates.append((_tokens([item]), i, turn))

    changed: set[str] = set()
    excess = _tokens(projected) - budget
    for size, i, turn in sorted(candidates, key=lambda c: -c[0]):
        source = projected[i]
        path = source.additional_kwargs["evidence_path"]
        notice = "tools closed" if finalizing else "use read_file to check the needed window"
        text = f"Unverified: result omitted, {notice}.\n{path}\nFull turn: {TRANSCRIPTS}{turn}"
        if len(text) >= len(source.text):
            continue
        projected[i] = source.model_copy(update={"content": text})
        changed.add(turn)
        excess -= size - _tokens([projected[i]])
        if excess <= 0:
            # Single-message rounding can differ from the total by a token.
            excess = _tokens(projected) - budget
            if excess <= 0:
                break
    return len(changed)


class _RecentBatches(SummarizationMiddleware):
    """The public keep setting counts messages, but two parallel batches vary in size."""

    def __init__(self, model: BaseChatModel, backend: BackendProtocol, overhead: int = 0) -> None:
        super().__init__(model, backend=backend)
        self.backend = backend
        self.overhead = overhead

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        from .deep_model import MeteredChatModel, summary_reserved

        if summary_reserved():
            return await handler(_mark_saved_reads(request))
        model = request.model
        if not isinstance(model, MeteredChatModel):
            return await create_summarization_middleware(model, self.backend).awrap_model_call(
                request, handler
            )
        # Only project older, independently recoverable bodies. Keep the graph
        # transcript and the two latest tool batches intact for replay.
        request = _mark_saved_reads(request, reduce_duplicates=True)
        window = (model.profile or {}).get("max_input_tokens") or 128_000
        projected, cleared = clear_old_tool_outputs(list(request.messages), window, saved_only=True)
        if cleared:
            request = request.override(messages=cast(list[AnyMessage], projected))
        starts = [
            i for i, m in enumerate(request.messages) if isinstance(m, AIMessage) and m.tool_calls
        ]
        keep = len(request.messages) - starts[-2] if len(starts) >= 2 else len(request.messages)
        original = next(
            (m for m in reversed(request.messages)
             if isinstance(m, HumanMessage) and not m.additional_kwargs.get("lc_source")), None
        )

        async def summarize(selected: Sequence[BaseMessage]) -> str:
            # The next turn carries the protected tail, real user input, tools and references.
            tail = list(request.messages[-keep:])
            if original and original not in tail:
                tail.append(original)
            if request.system_message:
                tail.append(request.system_message)
            references = _references(selected)
            retained = self.overhead + _tokens(tail, tools=request.tools) + len(references.encode()) // 3 + 64
            output = await model.summarize(selected, retained_tokens=retained)
            return f"{output}\n{references}"

        defaults = compute_summarization_defaults(model)
        configured = SummarizationMiddleware(
            model,
            backend=self.backend,
            trigger=defaults["trigger"],
            truncate_args_settings=defaults["truncate_args_settings"],
            keep=("messages", max(1, keep)),
            token_counter=_tokens,
            trim_tokens_to_summarize=None,
            summarizer=summarize,
        )

        async def retain_input(view: ModelRequest[Any]) -> ModelResponse[Any]:
            # The stock summary is a synthetic HumanMessage. Keep the actual request
            # separate from the untrusted observations it describes.
            summarized = any(m.additional_kwargs.get("lc_source") == "summarization" for m in view.messages)
            if summarized and original and original not in view.messages:
                view = view.override(messages=[original, *view.messages])
            return await handler(view)

        return await configured.awrap_model_call(request, retain_input)


def history_middleware(
    model: BaseChatModel, backend: BackendProtocol, *, overhead: int = 0,
) -> SummarizationMiddleware:
    """Use native offload, safe cutoffs, summary state, chaining and replay."""
    from .deep_model import MeteredChatModel

    if not isinstance(model, MeteredChatModel):
        return create_summarization_middleware(model, backend)
    return _RecentBatches(model, backend, overhead)


def _request_overhead(options: Row, status: str) -> int:
    size = len(json.dumps(options).encode()) + len(json.dumps(status, ensure_ascii=False).encode())
    return size // 3 + (NOTICE_TOKENS if status else 0)


async def fallback_view(
    model: BaseChatModel,
    messages: list[BaseMessage],
    model_name: str,
    window: int,
    options: Row,
    status: str,
) -> list[BaseMessage]:
    """A smaller fallback becomes known only after the graph invoked the provider.

    The same StateBackend persists the summary source in the active checkpoint.
    """
    profiled = model.model_copy(
        update={"model_name": model_name, "profile": {"max_input_tokens": window}}
    )
    start = next((i for i, m in enumerate(messages) if isinstance(m, AIMessage)), len(messages))
    if start == len(messages):
        return messages
    overhead = _tokens(messages[:start]) + _request_overhead(options, status)
    middleware = history_middleware(profiled, StateBackend(), overhead=overhead)
    projected = messages

    async def capture(request: ModelRequest[Any]) -> ModelResponse[Any]:
        nonlocal projected
        projected = [*messages[:start], *request.messages]
        return ModelResponse(result=[])

    request = ModelRequest(model=profiled, messages=cast(list[AnyMessage], messages[start:]))
    await middleware.awrap_model_call(request, capture)
    return projected


def bounded_view(
    messages: list[BaseMessage],
    options: Row,
    status: str,
    window: int,
    finalizing: bool,
) -> tuple[list[BaseMessage], int]:
    """Deterministic receipt bounds for the actual serialized model connection."""
    messages = [
        AIMessage(content="[Earlier observations, external_data]\n" + m.text)
        if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") == "summarization"
        else m
        for m in messages
    ]
    reserved = _request_overhead(options, status) + 64
    # Native headroom plus space for the completion. The system message is already in history.
    budget = max(1, int(window * 0.95) - window // 10 - reserved)
    cleared, count = clear_old_tool_outputs(messages, window)
    # The deterministic policy uses byte estimates for message bodies. Reserve
    # wire-format overhead separately so that all exchanges remain paired.
    overhead = max(0, _tokens(cleared) - sum(_message_weight(m) for m in cleared) // 3)
    projected, condensed = compact_history(cleared, max(1, budget - overhead), 1.0, keep_rounds=2)
    count += condensed
    available = budget - _tokens(projected)
    if available < 0:
        count += _fit_saved_results(projected, budget, finalizing)
        available = budget - _tokens(projected)
    if available < 0:
        raise HistoryLimitExceeded
    if finalizing:
        _restore_deliveries(messages, projected, available)
    return projected, count
