"""A run-scoped LangChain chat model for the Worker's OpenAI-compatible endpoint."""

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall
from langchain_core.messages.ai import UsageMetadata
from langchain_core.messages.utils import convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field, PrivateAttr, SecretStr

from agentos.store import Row, Store, uid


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

    async def json_reply(self, messages: list[BaseMessage]) -> str:
        if not self._plain_json:
            try:
                reply = await self.ainvoke(messages, response_format={"type": "json_object"})
                return reply.text
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 422):
                    raise
                # Some compatible endpoints only accept JSON through prompt instructions.
                self._plain_json = True
        reply = await self.ainvoke(messages)
        return reply.text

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

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        from agentos.deep_graph import wire_name

        history = convert_to_openai_messages(messages)
        for original, outgoing in zip(messages, history, strict=True):
            if (
                isinstance(original, AIMessage)
                and "reasoning_content" in original.additional_kwargs
            ):
                outgoing["reasoning_content"] = original.additional_kwargs["reasoning_content"]
        payload: Row = {"model": self.model_name, "messages": history, "stream": False}
        for opt in ("tools", "tool_choice", "parallel_tool_calls", "response_format"):
            if kwargs.get(opt) is not None:
                payload[opt] = kwargs[opt]
        if stop:
            payload["stop"] = stop
        functions = {t["function"]["name"]: t["function"] for t in payload.get("tools", [])}
        business_names = {wire_name(n): n for n in self.run["tools"]}
        if not await asyncio.to_thread(self.store.renew, self.run):
            raise BusinessToolError("superseded")
        request_id = uid()
        await asyncio.to_thread(
            self.store.trace,
            self.run,
            "model_request",
            {
                "stage": "agent",
                "model": self.model_name,
                "request_id": request_id,
                "tools": [name for wire, name in business_names.items() if wire in functions],
            },
        )
        headers = (
            {"Authorization": "Bearer " + self.api_key.get_secret_value()} if self.api_key else {}
        )
        response = await self.http.post(
            self.base_url + "/chat/completions", json=payload, headers=headers
        )
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage") or {}
        inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
        cached = (usage.get("prompt_tokens_details") or {}).get(
            "cached_tokens", usage.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
        )
        raw = data["choices"][0]["message"]
        raw_calls = raw.get("tool_calls") or []
        calls, events = parse_calls(raw_calls, functions, business_names)
        content = raw.get("content") or ""
        invalid = any("issue" in event for event in events)
        if (
            not raw_calls
            and isinstance(content, str)
            and content.rstrip().endswith(("?", "？"))
            and "ask_user" in functions
            and isinstance(messages[-1], HumanMessage)
        ):
            calls.append(
                ToolCall(name="ask_user", args={"text": content}, id=uid(), type="tool_call")
            )
        if invalid:
            action = "invalid"
        elif any(call["name"] == "ask_user" for call in calls):
            action = "ask"
        else:
            action = "tools" if len(calls) > 1 else "tool" if calls else "finish"
        meta: Row = {"stage": "agent", "action": action, "requests": events}
        if data.get("id"):
            meta["provider_call_id"] = data["id"]
        await asyncio.to_thread(
            self.store.model_call,
            self.run,
            request_id,
            data.get("model") or self.model_name,
            inp,
            out,
            cached,
            meta,
        )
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
