"""Allow independent reads to overlap while committing results in declaration order."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from langchain_core.messages import AIMessage
from langgraph.errors import GraphInterrupt

_predecessors: ContextVar[tuple[asyncio.Event, ...]] = ContextVar("prior_tools", default=())
_step: ContextVar[str] = ContextVar("dispatch_step", default="")
_slot_turn: ContextVar[str] = ContextVar("slot_turn", default="")


async def before_receipt() -> None:
    for previous in _predecessors.get():
        await previous.wait()


def dispatch_step() -> str:
    return _step.get()


def dispatch_turn() -> str:
    return _slot_turn.get()


@asynccontextmanager
async def substep(
    message: AIMessage, call_id: str, position: int, write_lock: asyncio.Lock | None = None
) -> AsyncIterator[None]:
    """Derive a distinct deterministic step inside in-process subagents outside the parent batch."""
    if str(message.id) == _slot_turn.get():
        yield
        return
    ordinal = next(i for i, call in enumerate(message.tool_calls) if call["id"] == call_id)
    base = _step.get() or "sub"
    step_tok = _step.set(f"{base}/sub-{position}/{ordinal}")
    prev_tok = _predecessors.set(())
    try:
        if write_lock is not None:
            async with write_lock:
                yield
        else:
            yield
    finally:
        _predecessors.reset(prev_tok)
        _step.reset(step_tok)


class ToolBatch:
    def __init__(
        self, readonly: set[str], serial: bool, *, parallel_children: bool = False, child: bool = False
    ) -> None:
        self.readonly = readonly
        self.serial = serial
        self.parallel_children = parallel_children
        self.child = child
        self.turns: dict[str, list[asyncio.Event]] = {}
        self.interrupted: dict[str, set[int]] = {}

    @asynccontextmanager
    async def slot(self, message: AIMessage, call_id: str, position: int) -> AsyncIterator[None]:
        calls = message.tool_calls
        ordinal = next(i for i, call in enumerate(calls) if call["id"] == call_id)
        # Each local child gets its own queue, even if its provider reuses a turn ID.
        # Nested receipts wait only on their own siblings. The enclosing task still
        # waits for preceding tasks when it returns to the parent's queue.
        parent = _step.get() if self.child else ""
        turn = f"{parent}/{message.id}" if parent else str(message.id)
        prefix = f"{parent}/sub" if parent else "turn"
        step = _step.set(f"{prefix}-{position}/{ordinal}")
        turn_tok = _slot_turn.set(str(message.id))
        if self.serial or len(calls) == 1:
            prior = _predecessors.set(())
            try:
                yield
            finally:
                _predecessors.reset(prior)
                _slot_turn.reset(turn_tok)
                _step.reset(step)
            return
        if turn not in self.turns:
            self.turns[turn] = [asyncio.Event() for _ in calls]
            # On in-graph resume LangGraph schedules only interrupted tools.
            # Siblings restored from the checkpoint will never enter this new batch.
            pending = self.interrupted.pop(turn, None)
            if pending:
                for index, event in enumerate(self.turns[turn]):
                    if index not in pending:
                        event.set()
        events = self.turns[turn]
        previous = _predecessors.set(tuple(events[:ordinal]))
        try:
            child_pair = self.parallel_children and all(call["name"] == "task" for call in calls)
            if not child_pair and not all(call["name"] in self.readonly for call in calls):
                await before_receipt()
            yield
            await before_receipt()
        except GraphInterrupt:
            self.interrupted.setdefault(turn, set()).add(ordinal)
            raise
        finally:
            # Cancellation releases this call immediately. Later calls still wait for
            # every unfinished predecessor, including those before the cancelled slot.
            events[ordinal].set()
            if all(event.is_set() for event in events):
                self.turns.pop(turn)
            _predecessors.reset(previous)
            _slot_turn.reset(turn_tok)
            _step.reset(step)
