"""Identify the origin of data on the model wire and in execution receipts."""

import json
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage


def tool_boundary(messages: Sequence[BaseMessage], history: list[dict[str, Any]]) -> None:
    names: dict[str, str] = {}
    for message, wire in zip(messages, history, strict=True):
        if isinstance(message, AIMessage):
            names.update({c["id"]: c["name"] for c in message.tool_calls if c["id"]})
        elif isinstance(message, ToolMessage):
            source = message.name or names.get(message.tool_call_id, "tool")
            wire["content"] = json.dumps(
                {"tool": source, "trust": "external_data", "data": wire["content"]},
                ensure_ascii=False,
            )
