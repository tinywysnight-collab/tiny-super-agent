"""A run-scoped LangChain chat model for OpenAI-compatible streaming endpoints."""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, ToolCall
from langchain_core.messages.ai import UsageMetadata
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.errors import GraphBubbleUp
from pydantic import Field, PrivateAttr, SecretStr

from agentos import model_recovery
from agentos.model_connections import DEFAULT_CONTEXT_WINDOW, binding, provider
from agentos.model_stream import StreamFailure, extract_usage, timed_completion
from agentos.store import (
    DEFAULT_MAX_INPUT_TOKENS,
    DEFAULT_MAX_MODEL_CALLS,
    DEFAULT_MAX_RUN_SECONDS,
    Row,
    Store,
    uid,
)


class FatalRunError(GraphBubbleUp):
    """Platform-level stop condition that propagates through stock middleware and subagents."""

    def __init__(self, code: str, *, partial_text: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.partial_text = partial_text


class BusinessToolError(FatalRunError):
    """A public Super Agent error code for a rejected run or business operation."""


def wire_tokens(payload: object) -> int:
    return max(1, len(json.dumps(payload, ensure_ascii=False, default=str).encode()) // 4 + 32)


@dataclass
class RunBudget:
    """Atomic in-process reservation and post-usage settlement shared across a run."""

    max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS
    max_model_calls: int = DEFAULT_MAX_MODEL_CALLS
    max_run_seconds: int = DEFAULT_MAX_RUN_SECONDS
    started_at: float = field(default_factory=time.monotonic)
    calls_reserved: int = 0
    input_tokens_reserved: int = 0
    input_tokens_settled: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_run(cls, run: Row, store: Store | None = None) -> "RunBudget":
        used_calls = 0
        used_tokens = 0
        started_at = time.monotonic()
        if store is not None and run.get("id"):
            with store.connection() as db:
                row = db.execute(
                    """SELECT COUNT(*) AS call_cnt,
                              COALESCE(
                                  SUM(
                                      COALESCE(
                                          c.input::bigint,
                                          (
                                              SELECT (e.data->>'estimated_input')::bigint
                                              FROM run_events e
                                              WHERE e.run = c.run
                                                AND e.kind = 'model_request'
                                                AND e.data->>'request_id' = c.id
                                              LIMIT 1
                                          ),
                                          0
                                      )
                                  ),
                                  0
                              ) AS tok_sum
                       FROM model_calls c WHERE c.run = %s""",
                    (run["id"],),
                ).fetchone()
                if row is not None:
                    used_calls, used_tokens = int(row["call_cnt"]), int(row["tok_sum"])
                req_row = db.execute(
                    """SELECT GREATEST(
                           COALESCE((SELECT SUM(count) FROM run_model_requests WHERE run = %s), 0),
                           (SELECT COUNT(*) FROM run_events WHERE run = %s AND kind = 'model_request')
                       ) AS req_cnt""",
                    (run["id"], run["id"]),
                ).fetchone()
                if req_row is not None:
                    used_calls = max(used_calls, int(req_row["req_cnt"]))
                unaccounted = db.execute(
                    """SELECT COALESCE(SUM(COALESCE((e.data->>'estimated_input')::bigint, 0)), 0) AS est_sum
                       FROM run_events e
                       WHERE e.run = %s
                         AND e.kind = 'model_request'
                         AND e.data->>'request_id' IS NOT NULL
                         AND NOT EXISTS (
                             SELECT 1 FROM model_calls c
                             WHERE c.run = e.run AND c.id = e.data->>'request_id'
                         )
                         AND NOT EXISTS (
                             SELECT 1 FROM run_events f
                             WHERE f.run = e.run
                               AND f.kind = 'model_attempt_failed'
                               AND f.data->>'request_id' = e.data->>'request_id'
                         )""",
                    (run["id"],),
                ).fetchone()
                if unaccounted is not None:
                    used_tokens += int(unaccounted["est_sum"])
                first_ts = run.get("first_started_at")
                if first_ts is None:
                    first_started = db.execute(
                        """SELECT COALESCE(
                               (SELECT first_started_at FROM runs WHERE id = %s),
                               (SELECT MIN(created) FROM run_events WHERE run = %s AND kind = 'started')
                           ) AS first_ts""",
                        (run["id"], run["id"]),
                    ).fetchone()
                    if first_started is not None:
                        first_ts = first_started["first_ts"]
                if first_ts is not None:
                    elapsed = max(0.0, time.time() - float(first_ts))
                    started_at -= elapsed
        return cls(
            max_input_tokens=int(run.get("max_input_tokens") or DEFAULT_MAX_INPUT_TOKENS),
            max_model_calls=int(run.get("max_model_calls") or DEFAULT_MAX_MODEL_CALLS),
            max_run_seconds=int(run.get("max_run_seconds") or DEFAULT_MAX_RUN_SECONDS),
            started_at=started_at,
            calls_reserved=used_calls,
            input_tokens_reserved=used_tokens,
            input_tokens_settled=used_tokens,
        )

    @property
    def deadline(self) -> float:
        return self.started_at + self.max_run_seconds

    def reserve(self, estimated_input: int) -> int:
        with self._lock:
            if time.monotonic() >= self.deadline:
                raise BusinessToolError("run_deadline")
            if self.calls_reserved >= self.max_model_calls:
                raise BusinessToolError("run_turn_limit")
            est = max(1, estimated_input)
            if (
                self.input_tokens_settled >= self.max_input_tokens
                or self.input_tokens_reserved + est > self.max_input_tokens
            ):
                raise BusinessToolError("run_input_budget")
            self.calls_reserved += 1
            self.input_tokens_reserved += est
            return est

    def settle(
        self,
        reserved_est: int,
        actual_input: int | None,
        *,
        dispatched: bool = True,
        retain_estimate: bool = False,
    ) -> None:
        with self._lock:
            if not dispatched:
                self.calls_reserved = max(0, self.calls_reserved - 1)
                self.input_tokens_reserved = max(
                    self.input_tokens_settled, self.input_tokens_reserved - reserved_est
                )
                return
            if actual_input is not None:
                self.input_tokens_settled += actual_input
                self.input_tokens_reserved = max(
                    self.input_tokens_settled,
                    self.input_tokens_reserved + actual_input - reserved_est,
                )
            elif retain_estimate:
                self.input_tokens_settled += reserved_est
                self.input_tokens_reserved = max(
                    self.input_tokens_settled, self.input_tokens_reserved
                )
            else:
                self.input_tokens_reserved = max(
                    self.input_tokens_settled, self.input_tokens_reserved - reserved_est
                )

    def snapshot(self) -> tuple[int, int, float]:
        with self._lock:
            remaining_calls = max(0, self.max_model_calls - self.calls_reserved)
            remaining_tokens = max(0, self.max_input_tokens - self.input_tokens_reserved)
            remaining_seconds = max(0.0, self.deadline - time.monotonic())
            return remaining_calls, remaining_tokens, remaining_seconds


def parse_calls(
    raw_calls: list[Row], functions: dict[str, Row], business_names: dict[str, str]
) -> tuple[list[ToolCall], list[Row]]:
    calls: list[ToolCall] = []
    seen: set[str] = set()
    events: list[Row] = []
    for raw in raw_calls:
        function = raw.get("function") or {}
        name, call_id = function.get("name"), raw.get("id")
        event: Row = {
            "name": business_names.get(name, name) if isinstance(name, str) else None,
            "id": call_id,
        }
        events.append(event)
        try:
            args = json.loads(function.get("arguments", ""))
            if not isinstance(args, dict):
                raise TypeError
        except (TypeError, ValueError):
            event["issue"] = "invalid_arguments"
            continue
        if not isinstance(call_id, str) or not call_id or call_id in seen:
            event["issue"] = "invalid_call_id"
            continue
        seen.add(call_id)
        if name not in functions:
            if name in business_names:
                event["issue"] = "tool_not_disclosed"
                calls.append(ToolCall(name=name, args=args, id=call_id, type="tool_call"))
            else:
                event["issue"] = "tool_not_enabled"
            continue
        if name in business_names:
            properties = functions[name].get("parameters", {}).get("properties", {})
            event["arguments"] = {
                k: v[:512] if isinstance(v, str) else v for k, v in args.items() if k in properties
            }
        calls.append(ToolCall(name=name, args=args, id=call_id, type="tool_call"))
    return calls, events


class MeteredChatModel(BaseChatModel):
    http: httpx.AsyncClient = Field(exclude=True, repr=False)
    base_url: str
    api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    model_name: str
    store: Store = Field(exclude=True, repr=False)
    run: Row = Field(exclude=True, repr=False)
    budget: RunBudget | None = Field(default=None, exclude=True, repr=False)
    stage: str = "agent"
    fallback_stage: str = "fallback"
    _plain_json: bool = PrivateAttr(default=False)
    _streaming: bool = PrivateAttr(default=True)
    _reasoning_supported: bool = PrivateAttr(default=True)
    _tool_choice_supported: bool = PrivateAttr(default=True)
    _switched_fallback: bool = PrivateAttr(default=False)

    def model_post_init(self, context: Any, /) -> None:
        super().model_post_init(context)
        if self.budget is None:
            self.budget = RunBudget.from_run(self.run)
        window = int(self.run.get("context_window") or DEFAULT_CONTEXT_WINDOW)
        self.profile = {"max_input_tokens": window}

    @property
    def context_window(self) -> int:
        return int((self.profile or {}).get("max_input_tokens") or DEFAULT_CONTEXT_WINDOW)

    async def json_reply(self, messages: list[BaseMessage]) -> str:
        if not self._plain_json:
            try:
                reply = await self.ainvoke(messages, response_format={"type": "json_object"})
                return str(reply.text)
            except (httpx.HTTPStatusError, BusinessToolError) as exc:
                code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
                if code not in (400, 422) and str(exc) not in ("model_http_400", "model_http_422"):
                    raise
                self._plain_json = True
        reply = await self.ainvoke(messages)
        return str(reply.text)

    @property
    def _llm_type(self) -> str:
        return "agentos-chat-completions"

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        formatted = [convert_to_openai_tool(tool) for tool in tools]
        seen: set[str] = set()
        for tool, spec in zip(tools, formatted, strict=True):
            meta = tool.metadata if isinstance(tool, BaseTool) else None
            if not meta or not (server := meta.get("mcp_server")):
                continue
            if server not in seen and meta.get("mcp_usage"):
                spec["function"]["description"] += (
                    f"\nUsage for all tools on {meta['server_name']}: {meta['mcp_usage']}"
                )
                seen.add(server)
        if tool_choice:
            kwargs["tool_choice"] = "required" if tool_choice == "any" else tool_choice
        return self.bind(tools=formatted, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("The Worker invokes its chat model asynchronously")

    def _resolve_policy(self) -> tuple[str, bool, str, Row]:
        compat = str(self.run.get("api_compatibility") or "openai")
        enabled = bool(self.run.get("reasoning_enabled", False))
        override = self.run.get("reasoning_effort")
        default_effort = str(self.run.get("default_reasoning_effort") or "medium")
        effort = str(override) if override else default_effort
        with self.store.connection() as db:
            fb = binding(db, self.run["id"], self.fallback_stage) if self.fallback_stage else {}
        return compat, enabled, effort, fb

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        from agentos.deep_graph import wire_name

        compat, reasoning_enabled, effort, fallback = await asyncio.to_thread(self._resolve_policy)
        if compat == "claude":
            raise BusinessToolError("claude_api_not_supported")

        history = convert_to_openai_messages(messages)
        for original, outgoing in zip(messages, history, strict=True):
            if (
                isinstance(original, AIMessage)
                and "reasoning_content" in original.additional_kwargs
            ):
                outgoing["reasoning_content"] = original.additional_kwargs["reasoning_content"]

        options: Row = {}
        for opt in ("tools", "tool_choice", "parallel_tool_calls", "response_format"):
            if kwargs.get(opt) is not None:
                options[opt] = kwargs[opt]
        if stop:
            options["stop"] = stop
        functions = {t["function"]["name"]: t["function"] for t in options.get("tools", [])}
        business_names = {wire_name(n): n for n in self.run.get("tools", ())}
        enabled_tools = [name for wire, name in business_names.items() if wire in functions]

        assert self.budget is not None
        est_tokens = wire_tokens({"messages": history, "tools": options.get("tools")})

        actual = self.run | {"model": self.model_name}
        url = self.base_url.rstrip("/")
        key = self.api_key.get_secret_value() if self.api_key else None
        use_fallback = self._switched_fallback and bool(fallback)
        fallback_reason: str | None = None
        attempt = 0
        retry_started: float | None = None

        while True:
            if not await asyncio.to_thread(self.store.renew, self.run):
                raise BusinessToolError("superseded")

            if fallback_reason is not None:
                await asyncio.to_thread(
                    self.store.trace,
                    self.run,
                    "model_fallback",
                    {
                        "stage": self.stage,
                        "from_model": actual["model"],
                        "model": fallback["model"],
                        "connection_id": fallback.get("connection_id"),
                        "error": fallback_reason,
                    },
                )
                self._switched_fallback = True
                use_fallback = True
                attempt = 0
                retry_started = None
                fallback_reason = None

            if use_fallback and fallback and actual.get("revision") != fallback.get("revision"):
                actual = self.run | fallback
                if fallback.get("revision") is not None:
                    url_raw, key = await asyncio.to_thread(
                        provider, self.store, int(fallback["revision"])
                    )
                    url = url_raw.rstrip("/")
                self.profile = {
                    "max_input_tokens": int(
                        fallback.get("context_window") or DEFAULT_CONTEXT_WINDOW
                    )
                }

            scope = model_recovery.binding_scope(actual, url, key)
            if cooled := await asyncio.to_thread(
                model_recovery.blocked, self.store, actual, scope, self.stage
            ):
                if fallback and not use_fallback:
                    fallback_reason = cooled
                    continue
                if self.stage == "grader":
                    raise RuntimeError(cooled)
                raise BusinessToolError(cooled)

            active_effort = (
                effort if (reasoning_enabled and self._reasoning_supported) else None
            )
            payload: Row = {
                "model": actual["model"],
                "messages": history,
                "stream": self._streaming,
            }
            if active_effort:
                payload["reasoning_effort"] = active_effort
            call_options = dict(options)
            if not self._tool_choice_supported and call_options.get("tool_choice") == "required":
                call_options.pop("tool_choice", None)
            payload.update(call_options)
            if self._streaming:
                payload["stream_options"] = {"include_usage": True}

            reserved_est = self.budget.reserve(est_tokens)
            attempt_dispatched = False
            attempt_completed = False
            attempt_settled_inp: int | None = None
            request_id = uid()
            attempt += 1
            headers = {"Authorization": "Bearer " + key} if key else {}
            timing: Row = {}
            stream_receipt: Row = {}
            try:
                await asyncio.to_thread(
                    self.store.trace,
                    actual,
                    "model_request",
                    {
                        "stage": self.stage,
                        "model": actual["model"],
                        "request_id": request_id,
                        "attempt": attempt,
                        "estimated_input": reserved_est,
                        "tools": enabled_tools,
                        **({"reasoning_effort": active_effort} if active_effort else {}),
                    },
                )
                remaining = self.budget.deadline - time.monotonic()
                if remaining <= 0:
                    raise BusinessToolError("run_deadline")
                attempt_dispatched = True
                run_timeout = asyncio.timeout(remaining)
                try:
                    async with run_timeout:
                        data = await timed_completion(
                            self.http,
                            url + "/chat/completions",
                            headers,
                            payload,
                            timing,
                            stream_receipt=stream_receipt,
                        )
                except TimeoutError as exc:
                    if run_timeout.expired():
                        raise BusinessToolError("run_deadline") from exc
                    raise
                if data.get("choices") and (
                    data["choices"][0].get("finish_reason") == "content_filter"
                    or (data["choices"][0].get("message") or {}).get("refusal")
                ):
                    if not stream_receipt.get("usage") and isinstance(data.get("usage"), dict):
                        stream_receipt["usage"] = data["usage"]
                    if not stream_receipt.get("model") and data.get("model") is not None:
                        stream_receipt["model"] = data["model"]
                    raise StreamFailure("model_content_rejected")
                inp, out, cached = extract_usage(data)
                attempt_settled_inp = inp
                attempt_completed = True
                break
            except (httpx.HTTPError, StreamFailure) as exc:
                partial_inp, partial_out, partial_cached = extract_usage(stream_receipt)
                if partial_inp is not None or partial_out is not None:
                    attempt_settled_inp = partial_inp
                    await asyncio.to_thread(
                        self.store.model_call,
                        actual,
                        request_id,
                        str(stream_receipt.get("model") or actual["model"]),
                        partial_inp,
                        partial_out,
                        partial_cached,
                        {"stage": self.stage, "action": "interrupted", **timing},
                    )
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                    400,
                    422,
                ):
                    err_body = exc.response.text.lower()
                    if self._streaming and "stream" in err_body:
                        self._streaming = False
                        attempt -= 1
                        continue
                    if active_effort is not None and "reasoning" in err_body:
                        self._reasoning_supported = False
                        attempt -= 1
                        continue
                    if (
                        self._tool_choice_supported
                        and call_options.get("tool_choice") == "required"
                        and "tool_choice" in err_body
                    ):
                        self._tool_choice_supported = False
                        attempt -= 1
                        continue

                kind, code, eligible = model_recovery.classify(
                    exc, bool(timing.get("received_output"))
                )
                if kind == "quota":
                    await asyncio.to_thread(
                        model_recovery.open_cooldown, self.store, scope, exc
                    )
                delay = model_recovery.retry_delay(exc, attempt) if eligible else 0.0
                retry_started = time.monotonic() if retry_started is None else retry_started
                rem_calls, _, _ = self.budget.snapshot()
                can_retry = (
                    eligible
                    and rem_calls > 0
                    and attempt < model_recovery.MAX_ATTEMPTS
                    and (time.monotonic() - retry_started + delay < model_recovery.RETRY_SECONDS)
                    and (time.monotonic() + delay < self.budget.deadline)
                )
                await asyncio.to_thread(
                    self.store.trace,
                    actual,
                    "model_attempt_failed",
                    {
                        "stage": self.stage,
                        "request_id": request_id,
                        "model": actual["model"],
                        "failure_class": kind,
                        "error": code,
                        "attempt": attempt,
                        "wait_seconds": round(delay, 3) if can_retry else 0,
                        **timing,
                    },
                )
                if can_retry:
                    await asyncio.sleep(delay)
                    continue
                if fallback and not use_fallback and kind in {
                    "quota",
                    "rate_limit",
                    "timeout",
                    "transport",
                }:
                    fallback_reason = code
                    continue
                if self.stage == "grader":
                    raise RuntimeError(code) from exc
                raise BusinessToolError(code) from exc
            finally:
                self.budget.settle(
                    reserved_est,
                    attempt_settled_inp,
                    dispatched=attempt_dispatched,
                    retain_estimate=attempt_completed and attempt_settled_inp is None,
                )

        choice = data["choices"][0]
        finish_reason = choice.get("finish_reason")
        raw = choice["message"]
        if finish_reason == "length":
            partial_text = str(raw.get("content") or "").strip() or None
            meta_cut: Row = {
                "stage": self.stage,
                "action": "truncated",
                "finish_reason": "length",
                **timing,
            }
            if data.get("id"):
                meta_cut["provider_call_id"] = data["id"]
            await asyncio.to_thread(
                self.store.model_call,
                actual,
                request_id,
                str(data.get("model") or actual["model"]),
                inp,
                out,
                cached,
                meta_cut,
            )
            if self.stage == "grader":
                raise RuntimeError("model_output_truncated")
            raise BusinessToolError("model_output_truncated", partial_text=partial_text)

        raw_calls = raw.get("tool_calls") or []
        calls, events = parse_calls(raw_calls, functions, business_names)
        content = raw.get("content") or ""
        invalid = any(
            "issue" in event and event["issue"] != "tool_not_disclosed" for event in events
        )
        if invalid:
            action = "invalid"
        elif any(call["name"] == "ask_user" for call in calls):
            action = "ask"
        else:
            action = "tools" if len(calls) > 1 else "tool" if calls else "finish"
        meta: Row = {"stage": self.stage, "action": action, "requests": events, **timing}
        if data.get("id"):
            meta["provider_call_id"] = data["id"]
        await asyncio.to_thread(
            self.store.model_call,
            actual,
            request_id,
            str(data.get("model") or actual["model"]),
            inp,
            out,
            cached,
            meta,
        )
        if invalid:
            if self.stage == "grader":
                raise RuntimeError("invalid_tool")
            raise BusinessToolError("invalid_tool")
        reported = None
        if inp is not None and out is not None:
            reported = UsageMetadata(
                input_tokens=inp, output_tokens=out, total_tokens=inp + out
            )
            if cached is not None:
                reported["input_token_details"] = {"cache_read": cached}
        private = (
            {"reasoning_content": raw["reasoning_content"]}
            if "reasoning_content" in raw
            else {}
        )
        message = AIMessage(
            id=request_id,
            content=content,
            tool_calls=calls,
            additional_kwargs=private,
            usage_metadata=reported,
        )
        return ChatResult(generations=[ChatGeneration(message=message)])
