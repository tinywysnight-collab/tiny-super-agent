"""A run-scoped LangChain chat model for the Worker's OpenAI-compatible endpoint."""

import asyncio
import hashlib
import json
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field, PrivateAttr, SecretStr

from agentos import model_recovery
from agentos.model_connections import binding, provider
from agentos.model_history import (
    DEFAULT_FRACTION,
    DEFAULT_WINDOW,
    clear_old_tool_outputs,
    compact_history,
    detach_status,
    needs_semantic_compaction,
)
from agentos.model_stream import StreamFailure, completion
from agentos.store import Row, Store, uid
from agentos.tool_provenance import tool_boundary

_in_reserved_summary: ContextVar[bool] = ContextVar("in_reserved_summary", default=False)


@contextmanager
def reserved_summary() -> Iterator[None]:
    token = _in_reserved_summary.set(True)
    try:
        yield
    finally:
        _in_reserved_summary.reset(token)


class BusinessToolError(Exception):
    """A public Super Agent error code for a rejected run or business operation."""

    def __init__(self, code: str, *, partial_text: str | None = None) -> None:
        super().__init__(code)
        self.partial_text = partial_text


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
    api_key: SecretStr | None = Field(exclude=True, repr=False)
    model_name: str
    store: Store = Field(exclude=True, repr=False)
    run: Row = Field(exclude=True, repr=False)
    _plain_json: bool = PrivateAttr(default=False)

    _streaming: bool = PrivateAttr(default=True)
    _reasoning_supported: bool = PrivateAttr(default=True)
    _semantic_summary: tuple[str, str] | None = PrivateAttr(default=None)

    async def json_reply(self, messages: list[BaseMessage]) -> str:
        if not self._plain_json:
            try:
                reply = await self.ainvoke(messages, response_format={"type": "json_object"})
                return reply.text
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 422) or (
                    exc.response.content and "response_format" not in exc.response.text.lower()
                ):
                    raise
                # Some compatible endpoints only accept JSON through prompt instructions.
                self._plain_json = True
        reply = await self.ainvoke(messages)
        return reply.text

    def call_policy(self) -> tuple[bool, bool, Row, float, bool, str, str]:
        with self.store.connection() as db:
            events = {
                r[0]
                for r in db.execute(
                    "SELECT DISTINCT kind FROM run_events WHERE run=? AND kind IN ('review_synthesis','model_fallback')",
                    (self.run["id"],),
                )
            }
            row = db.execute(
                "SELECT history_fraction FROM version_model_policy WHERE agent=? AND version=?",
                (self.run.get("agent_id"), self.run.get("version")),
            ).fetchone()
            rp = db.execute(
                "SELECT reasoning_enabled,reasoning_effort,api_compatibility FROM version_reasoning_policy WHERE agent=? AND version=?",
                (self.run.get("agent_id"), self.run.get("version")),
            ).fetchone()
            override = db.execute(
                "SELECT reasoning_effort FROM run_reasoning_overrides WHERE run=?",
                (self.run["id"],),
            ).fetchone()
            enabled = bool(rp["reasoning_enabled"]) if rp else False
            effort = (
                str(override["reasoning_effort"])
                if override
                else (str(rp["reasoning_effort"]) if rp else "medium")
            )
            compat = str(rp["api_compatibility"]) if rp else "openai"
            return (
                "review_synthesis" in events,
                "model_fallback" in events,
                binding(db, self.run["id"], "fallback"),
                row[0] if row else DEFAULT_FRACTION,
                enabled,
                effort,
                compat,
            )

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

    async def _try_semantic_compaction(
        self,
        projected: list[BaseMessage],
        evicted: int,
        actual: Row,
        url: str,
        headers: dict[str, str],
    ) -> list[BaseMessage]:
        # Replace only complete, contiguous exchanges represented in the summary.
        # The original request and the two most recent tool batches stay intact.
        starts = [
            i for i, item in enumerate(projected)
            if isinstance(item, AIMessage) and item.tool_calls and item.id
        ]
        begin = end = -1
        digest_lines: list[str] = []
        count = 0
        for start in starts[:min(evicted, max(0, len(starts) - 2))]:
            turn = projected[start]
            assert isinstance(turn, AIMessage)
            if count and start != end:
                break
            stop = start + 1 + len(turn.tool_calls)
            group = projected[start + 1:stop]
            if len(digest_lines) + 1 + len(group) > 40:
                break
            if {m.tool_call_id for m in group if isinstance(m, ToolMessage)} != {
                call["id"] for call in turn.tool_calls
            } or len(group) != len(turn.tool_calls):
                break
            if not count:
                begin = start
            digest_lines.append(f"Tool requests: {json.dumps(turn.tool_calls)[:400]}")
            digest_lines.extend(f"Tool result: {m.text[:400]}" for m in group)
            end = stop
            count += 1
        if not count:
            return projected
        fingerprint = hashlib.sha256(str((actual["model"], actual.get("revision"))).encode())
        for item in projected[begin:end]:
            fingerprint.update(item.model_dump_json().encode())
        key = fingerprint.hexdigest()

        def summarized(text: str) -> list[BaseMessage]:
            note = AIMessage(content=f"[Semantic summary of earlier {count} turns]\n{text}")
            return [*projected[:begin], note, *projected[end:]]

        if self._semantic_summary and self._semantic_summary[0] == key:
            return summarized(self._semantic_summary[1])
        evicted = count
        prompt = (
            "Condense the earlier tool turns below into three short sections: "
            "(1) Checked items, (2) Confirmed findings with exact file/line references, "
            "(3) Pending / Unverified items. Be concise and factual.\n\n"
            + "\n".join(digest_lines)
        )
        payload: Row = {
            "model": actual["model"],
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "max_tokens": 1536,
        }
        timing: Row = {}
        request_id = uid()
        await asyncio.to_thread(
            self.store.trace, self.run, "model_request",
            {"stage": "compaction", "model": actual["model"], "request_id": request_id},
        )
        try:
            async with asyncio.timeout(30.0):
                data = await completion(self.http, url + "/chat/completions", headers, payload, timing)
            usage = data.get("usage") or {}
            cached = (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens", usage.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
            )
            await asyncio.to_thread(
                self.store.model_call, actual, request_id, data.get("model") or actual["model"],
                usage.get("prompt_tokens"), usage.get("completion_tokens"), cached,
                {"stage": "compaction", **timing},
            )
            if (data.get("choices") or [{}])[0].get("finish_reason") == "length":
                raise StreamFailure("model_output_truncated")
            text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            if not text:
                raise StreamFailure("empty_compaction_summary")
            self._semantic_summary = (key, text)
            await asyncio.to_thread(
                self.store.trace,
                self.run,
                "compaction_semantic",
                {"evicted_turns": evicted, "summary_chars": len(text)},
            )
            return summarized(text)
        except (httpx.HTTPError, StreamFailure, TimeoutError, ValueError) as exc:
            from .runtime import run_failure_code

            code = "compaction_timeout" if isinstance(exc, TimeoutError) else run_failure_code(exc)
            await asyncio.to_thread(
                self.store.trace,
                self.run,
                "compaction_degraded",
                {"error": code, "evicted_turns": evicted, "fallback": "tier1_deterministic"},
            )
            return projected

    async def _complete_turn(
        self, messages: list[BaseMessage], options: Row, enabled_business_tools: list[str]
    ) -> tuple[Row, Row, str, Row]:
        (
            reserved,
            switched,
            fallback,
            fraction,
            reasoning_enabled,
            reasoning_effort,
            api_compatibility,
        ) = await asyncio.to_thread(self.call_policy)
        if api_compatibility == "claude":
            raise BusinessToolError("claude_api_not_supported")
        reserved = reserved or _in_reserved_summary.get()
        collection = not reserved and "response_format" not in options
        actual = self.run | {"model": self.model_name}
        url = self.base_url
        key = self.api_key.get_secret_value() if self.api_key else None
        use_fallback = switched and bool(fallback)
        retry_started = None
        attempt = 0
        messages, status = detach_status(messages)
        while True:
            if use_fallback and actual.get("revision") != fallback["revision"]:
                actual = self.run | fallback
                url, key = await asyncio.to_thread(provider, self.store, fallback["revision"])
            window = actual.get("context_window", DEFAULT_WINDOW)
            tier1, cleared = clear_old_tool_outputs(messages, window)
            projected, compacted = compact_history(tier1, window, fraction)
            compacted += cleared
            headers = {"Authorization": "Bearer " + key} if key else {}
            if collection:
                need_sem, evicted = needs_semantic_compaction(projected, window, fraction)
                if need_sem:
                    projected = await self._try_semantic_compaction(
                        projected, evicted, actual, url, headers
                    )
            history = convert_to_openai_messages(projected)
            tool_boundary(projected, history)
            for original, outgoing in zip(projected, history, strict=True):
                if (
                    isinstance(original, AIMessage)
                    and "reasoning_content" in original.additional_kwargs
                ):
                    outgoing["reasoning_content"] = original.additional_kwargs["reasoning_content"]
            if status:
                # Keep platform guidance outside the external-data envelope of tool results.
                if history[-1]["role"] == "user" and isinstance(history[-1]["content"], str):
                    history[-1]["content"] += "\n\n" + status
                else:
                    history.append({"role": "user", "content": status})
            payload: Row = {
                "model": actual["model"],
                "messages": history,
                "stream": self._streaming,
            }
            active_effort = (
                reasoning_effort if (reasoning_enabled and self._reasoning_supported) else None
            )
            if active_effort:
                payload["reasoning_effort"] = active_effort
            payload.update(options)
            if not await asyncio.to_thread(self.store.renew, self.run):
                raise BusinessToolError("superseded")
            request_id = uid()
            attempt += 1
            await asyncio.to_thread(
                self.store.trace,
                self.run,
                "model_request",
                {
                    "stage": "agent",
                    "model": actual["model"],
                    "request_id": request_id,
                    "attempt": attempt,
                    "compacted_turns": compacted,
                    "input_tool_calls": [
                        m.tool_call_id for m in projected if isinstance(m, ToolMessage)
                    ],
                    "agent_version": self.run.get("version"),
                    "tools": enabled_business_tools,
                    **({"reasoning_effort": active_effort} if active_effort else {}),
                },
            )
            timing: Row = {}
            if self._streaming:
                payload["stream_options"] = {"include_usage": True}
            try:
                data = await completion(
                    self.http, url + "/chat/completions", headers, payload, timing
                )
                if data.get("choices") and (
                    data["choices"][0].get("finish_reason") == "content_filter"
                    or (data["choices"][0].get("message") or {}).get("refusal")
                ):
                    raise StreamFailure("model_content_rejected")
                return data, actual, request_id, timing
            except (httpx.HTTPError, StreamFailure) as exc:
                kind, code, eligible = model_recovery.classify(
                    exc, bool(timing.get("received_output"))
                )
                compatibility = (
                    not reserved
                    and self._streaming
                    and isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in (400, 422)
                    and "stream" in exc.response.text.lower()
                    and "support" in exc.response.text.lower()
                )
                reasoning_compat = (
                    active_effort is not None
                    and isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in (400, 422)
                    and "reasoning" in exc.response.text.lower()
                )
                if not compatibility and not reasoning_compat:
                    retry_started = retry_started if retry_started is not None else time.monotonic()
                delay = model_recovery.retry_delay(exc, attempt) if eligible else 0.0
                retry = (
                    eligible
                    and collection
                    and attempt < model_recovery.MAX_ATTEMPTS
                    and retry_started is not None
                    and time.monotonic() - retry_started + delay < model_recovery.RETRY_SECONDS
                )
                await asyncio.to_thread(
                    self.store.trace,
                    self.run,
                    "model_attempt_failed",
                    {
                        "request_id": request_id,
                        "model": actual["model"],
                        "failure_class": kind,
                        "error": code,
                        "attempt": attempt,
                        "wait_seconds": delay if retry else 0,
                        **timing,
                    },
                )
                if compatibility:
                    self._streaming = False
                    continue
                if reasoning_compat:
                    self._reasoning_supported = False
                    continue
                if retry:
                    await asyncio.sleep(delay)
                    continue
                if eligible and collection and fallback and not use_fallback:
                    await asyncio.to_thread(
                        self.store.trace,
                        self.run,
                        "model_fallback",
                        {
                            "from_model": actual["model"],
                            "model": fallback["model"],
                            "connection_id": fallback["connection_id"],
                            "error": code,
                        },
                    )
                    use_fallback, attempt, retry_started = True, 0, None
                    continue
                if isinstance(exc, httpx.HTTPStatusError) and kind != "quota":
                    raise
                raise BusinessToolError(code) from exc

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        from agentos.deep_graph import wire_name

        options = {
            key: kwargs[key]
            for key in ("tools", "tool_choice", "parallel_tool_calls", "response_format")
            if kwargs.get(key) is not None
        }
        if stop:
            options["stop"] = stop
        functions = {t["function"]["name"]: t["function"] for t in options.get("tools", [])}
        business_names = {wire_name(n): n for n in self.run["tools"]}
        enabled = [name for wire, name in business_names.items() if wire in functions]
        data, actual, request_id, timing = await self._complete_turn(messages, options, enabled)
        usage = data.get("usage") or {}
        inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
        cached = (usage.get("prompt_tokens_details") or {}).get(
            "cached_tokens", usage.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
        )
        truncated = data["choices"][0].get("finish_reason") == "length"
        raw = data["choices"][0]["message"]
        raw_calls = [] if truncated else raw.get("tool_calls") or []
        calls, events = parse_calls(raw_calls, functions, business_names)
        content = raw.get("content") or ""
        invalid = any("issue" in event for event in events)
        if (
            not truncated and not raw_calls
            and isinstance(content, str)
            and content.rstrip().endswith(("?", "？"))
            and "ask_user" in functions
            and isinstance(detach_status(messages)[0][-1], HumanMessage)
        ):
            calls.append(
                ToolCall(name="ask_user", args={"text": content}, id=uid(), type="tool_call")
            )
        if truncated:
            action = "incomplete"
            timing["finish_reason"] = "length"
        elif invalid:
            action = "invalid"
        elif any(call["name"] == "ask_user" for call in calls):
            action = "ask"
        else:
            action = "tools" if len(calls) > 1 else "tool" if calls else "finish"
        meta: Row = {"stage": "agent", "action": action, "requests": events, **timing}
        if data.get("id"):
            meta["provider_call_id"] = data["id"]
        await asyncio.to_thread(
            self.store.model_call,
            actual,
            request_id,
            data.get("model") or actual["model"],
            inp,
            out,
            cached,
            meta,
        )
        if truncated:
            raise BusinessToolError("model_output_truncated", partial_text=content or None)
        if invalid:
            raise BusinessToolError("invalid_tool")
        reported = None
        if inp is not None and out is not None:
            reported = UsageMetadata(input_tokens=inp, output_tokens=out, total_tokens=inp + out)
            if cached is not None:
                reported["input_token_details"] = {"cache_read": cached}
        # GLM needs its private reasoning field on the next provider turn after a tool call.
        # It stays in the graph message and is never copied to a platform receipt.
        private = (
            {"reasoning_content": raw["reasoning_content"]} if "reasoning_content" in raw else {}
        )
        message = AIMessage(
            id=request_id,
            content=content,
            tool_calls=calls,
            additional_kwargs=private,
            usage_metadata=reported,
        )
        return ChatResult(generations=[ChatGeneration(message=message)])
