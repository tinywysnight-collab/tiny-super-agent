"""Shared tool lifecycle context, `ToolProblem`, owning `AIMessage` lookup, and standalone test fallback."""

import asyncio
import contextvars
import json
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from .deep_model import FatalRunError
from .store import Problem, Row, Store


def locate_owning_ai(
    state: Any,
    call_id: str,
) -> tuple[AIMessage | None, str | None]:
    if not isinstance(state, Mapping):
        return None, None
    msgs = state.get("messages", ())
    if isinstance(msgs, Sequence):
        for m in reversed(msgs):
            if isinstance(m, AIMessage) and (
                not call_id or any(c.get("id") == call_id for c in m.tool_calls)
            ):
                return m, (m.id or None)
        if call_id:
            for m in reversed(msgs):
                if isinstance(m, AIMessage) and m.id:
                    return m, m.id
    return None, None


def locate_owning_ai_id(state: Any, call_id: str) -> str | None:
    _, mid = locate_owning_ai(state, call_id)
    return mid


class ToolProblem(Exception):
    """Structured recoverable tool failure converted to `ToolMessage(status='error')` by `ToolErrorMiddleware`."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        payload: Mapping[str, Any] | None = None,
        receipt: Mapping[str, Any] | None = None,
        server_name: str | None = None,
        remote_name: str | None = None,
        span_error: Mapping[str, Any] | None = None,
        error_detail: Mapping[str, Any] | None = None,
        recovery_events: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        super().__init__(message or code)
        self.code = code
        self.user_message = message
        self.extra_payload = dict(payload) if payload is not None else None
        self.receipt = dict(receipt) if receipt is not None else {"error": code}
        self.server_name = server_name
        self.remote_name = remote_name
        self.span_error = dict(span_error) if span_error is not None else None
        self.error_detail = dict(error_detail) if error_detail is not None else None
        self.recovery_events = (
            [dict(item) for item in recovery_events] if recovery_events else None
        )

    def render_json(self) -> str:
        if self.extra_payload is not None:
            body: dict[str, Any] = {"error": self.code, **self.extra_payload}
            if self.user_message is not None and "message" not in body:
                body["message"] = self.user_message
            return json.dumps(body, ensure_ascii=False)
        if self.user_message is not None:
            return json.dumps(
                {"error": self.code, "message": self.user_message},
                ensure_ascii=False,
            )
        return json.dumps({"error": self.code}, ensure_ascii=False)


@dataclass
class ToolLifecycleState:
    owning_ai: AIMessage | None
    owning_ai_id: str | None
    call_id: str
    already_receipted: bool = False
    receipt_args: Row | None = None
    receipt_result: object | None = None
    has_receipt_result: bool = False
    server_name: str | None = None
    remote_name: str | None = None


_ACTIVE_TOOL_LIFECYCLE: contextvars.ContextVar[ToolLifecycleState | None] = contextvars.ContextVar(
    "agentos_active_tool_lifecycle",
    default=None,
)


def current_tool_lifecycle() -> ToolLifecycleState | None:
    return _ACTIVE_TOOL_LIFECYCLE.get()


@contextmanager
def bind_tool_lifecycle(state: ToolLifecycleState) -> Iterator[ToolLifecycleState]:
    token = _ACTIVE_TOOL_LIFECYCLE.set(state)
    try:
        yield state
    finally:
        _ACTIVE_TOOL_LIFECYCLE.reset(token)


def set_tool_receipt_meta(
    *,
    args: Row | None = None,
    result: object = ...,
    server_name: str | None = None,
    remote_name: str | None = None,
    already_receipted: bool | None = None,
) -> None:
    st = _ACTIVE_TOOL_LIFECYCLE.get()
    if st is None:
        return
    if args is not None:
        st.receipt_args = dict(args)
    if result is not ...:
        st.receipt_result = result
        st.has_receipt_result = True
    if server_name is not None:
        st.server_name = server_name
    if remote_name is not None:
        st.remote_name = remote_name
    if already_receipted is not None:
        st.already_receipted = already_receipted


def extract_tool_outcome(
    result: Any,
    st: ToolLifecycleState,
) -> tuple[bool, object]:
    """Return `(is_error, receipt_payload)` for a `ToolMessage`, `Command`, or JSON/string return value."""
    is_error = False
    extracted_msg: ToolMessage | None = None
    if isinstance(result, ToolMessage):
        extracted_msg = result
        is_error = result.status == "error"
    elif isinstance(result, Command) and isinstance(result.update, Mapping):
        msgs = result.update.get("messages")
        if isinstance(msgs, Sequence) and msgs and isinstance(msgs[-1], ToolMessage):
            extracted_msg = msgs[-1]
            is_error = extracted_msg.status == "error"

    if st.has_receipt_result:
        return is_error, st.receipt_result

    raw_text: Any = extracted_msg.content if extracted_msg is not None else result
    if isinstance(raw_text, str):
        try:
            parsed = json.loads(raw_text)
            if is_error and isinstance(parsed, Mapping) and "error" in parsed:
                return True, {"error": parsed["error"]}
            return is_error, parsed
        except ValueError:
            if is_error:
                return True, {"error": "invalid_arguments"}
            return False, {"text": raw_text[:240]}
    return is_error, ({"error": "tool_error"} if is_error else raw_text)


def wrap_standalone_lifecycle(
    *,
    store: Store,
    run: Row,
    tool_name: str,
    framework: bool = True,
    self_receipted: bool = False,
    fn: Callable[..., Awaitable[Any]],
) -> Callable[..., Awaitable[Any]]:
    """Run centralized lifecycle if a tool coroutine is invoked directly in a unit test outside `ToolNode`."""

    async def _wrapped(runtime: Any, *args: Any, **kwargs: Any) -> Any:
        if _ACTIVE_TOOL_LIFECYCLE.get() is not None:
            return await fn(runtime, *args, **kwargs)

        call_id = str(getattr(runtime, "tool_call_id", "") or "")
        raw_state = getattr(runtime, "state", None)
        owning_ai, model_id = locate_owning_ai(raw_state, call_id)
        if not await asyncio.to_thread(store.renew, run):
            raise FatalRunError("superseded")
        st = ToolLifecycleState(
            owning_ai=owning_ai,
            owning_ai_id=model_id,
            call_id=call_id,
            receipt_args=dict(kwargs),
        )
        with bind_tool_lifecycle(st):
            try:
                out = await fn(runtime, *args, **kwargs)
            except FatalRunError:
                raise
            except Problem as exc:
                if exc.code == "superseded":
                    raise FatalRunError("superseded") from exc
                raise
            except ToolProblem as exc:
                tp = exc
                if tp.code == "superseded":
                    raise FatalRunError("superseded") from exc
                rec_args = st.receipt_args if st.receipt_args is not None else dict(kwargs)
                if not await asyncio.to_thread(
                    store.tool_call,
                    run,
                    tool_name,
                    rec_args,
                    tp.receipt,
                    "failed",
                    model_id,
                    call_id or None,
                    framework=framework,
                    server_name=tp.server_name or st.server_name,
                    remote_name=tp.remote_name or st.remote_name,
                ):
                    raise FatalRunError("superseded") from exc
                return ToolMessage(
                    content=tp.render_json(),
                    tool_call_id=call_id,
                    name=tool_name,
                    status="error",
                )

            is_err, rec_payload = extract_tool_outcome(out, st)
            if not st.already_receipted and not (self_receipted and not is_err):
                rec_args = st.receipt_args if st.receipt_args is not None else dict(kwargs)
                if not await asyncio.to_thread(
                    store.tool_call,
                    run,
                    tool_name,
                    rec_args,
                    rec_payload,
                    "failed" if is_err else "completed",
                    model_id,
                    call_id or None,
                    framework=framework,
                    server_name=st.server_name,
                    remote_name=st.remote_name,
                ):
                    raise FatalRunError("superseded")
            return out

    return _wrapped
