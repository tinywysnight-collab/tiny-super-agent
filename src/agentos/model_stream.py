"""Consume one OpenAI-compatible model response without publishing partial tool calls."""

import json
import time
from collections.abc import AsyncIterator

import httpx

from .store import Row


class StreamFailure(Exception):
    pass


async def events(response: httpx.Response, started: float, timing: Row) -> AsyncIterator[str]:
    parts: list[str] = []
    async for line in response.aiter_lines():
        elapsed = round((time.monotonic() - started) * 1000)
        timing.setdefault("first_data_ms", elapsed)
        timing["last_data_ms"] = elapsed
        if line.startswith("data:"):
            parts.append(line[5:].removeprefix(" "))
        elif not line and parts:
            yield "\n".join(parts)
            parts.clear()
    if parts:
        yield "\n".join(parts)


async def completion(
    http: httpx.AsyncClient, url: str, headers: dict[str, str], payload: Row, timing: Row
) -> Row:
    started = time.monotonic()
    try:
        async with http.stream("POST", url, headers=headers, json=payload) as response:
            if response.is_error:
                await response.aread()
                response.raise_for_status()
            if "text/event-stream" not in response.headers.get("content-type", ""):
                received = bytearray()
                async for piece in response.aiter_bytes():
                    if piece:
                        timing["received_output"] = True
                        received.extend(piece)
                body = dict(json.loads(received))
                return body
            raw: Row = {"content": ""}
            calls: dict[int, Row] = {}
            result: Row = {}
            finish = None
            async for event in events(response, started, timing):
                if event == "[DONE]":
                    break
                chunk = json.loads(event)
                if chunk.get("error"):
                    raise StreamFailure("model_stream_interrupted")
                for field in ("model", "id", "usage"):
                    if chunk.get(field) is not None:
                        result[field] = chunk[field]
                for choice in chunk.get("choices", []):
                    if choice.get("index", 0) != 0:
                        continue
                    delta = choice.get("delta") or {}
                    if any(delta.get(key) for key in ("content","reasoning_content","tool_calls")):
                        timing["received_output"] = True
                    for field in ("content", "reasoning_content"):
                        if delta.get(field):
                            raw[field] = raw.get(field, "") + delta[field]
                    for piece in delta.get("tool_calls") or []:
                        call = calls.setdefault(
                            piece.get("index", 0), {"id": "", "function": {"name": "", "arguments": ""}}
                        )
                        call["id"] += piece.get("id") or ""
                        for field in ("name", "arguments"):
                            call["function"][field] += (piece.get("function") or {}).get(
                                field
                            ) or ""
                    finish = choice.get("finish_reason") or finish
            if finish == "length":
                # Preserve the partial text and usage, never expose a partial action.
                calls.clear()
            if finish is None or (calls and finish not in ("tool_calls", "stop")):
                raise StreamFailure("model_stream_incomplete")
            raw["tool_calls"] = [calls[i] for i in sorted(calls)]
            result["choices"] = [{"message": raw, "finish_reason": finish}]
            return result
    except httpx.ReadTimeout as exc:
        raise StreamFailure(
            "model_stream_stalled" if "first_data_ms" in timing else "model_first_data_timeout"
        ) from exc
    except (httpx.RemoteProtocolError, json.JSONDecodeError) as exc:
        raise StreamFailure("model_stream_interrupted") from exc
    finally:
        timing["duration_ms"] = round((time.monotonic() - started) * 1000)
