"""Consume one OpenAI-compatible model response without publishing partial tool calls."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import nullcontext

import httpx

from .store import Row, Store

STREAM_FIRST_SECONDS = 60
STREAM_STALL_SECONDS = 120


class StreamFailure(Exception):
    def __init__(self, code: str, *, retryable: bool | None = None) -> None:
        super().__init__(code)
        self.retryable = retryable


def token_count(value: object) -> int | None:
    """Only project actual, nonnegative integer counts that fit a receipt."""
    return value if type(value) is int and 0 <= value < 2**63 else None


async def record_usage(
    store: Store, actual: Row, request_id: str, data: Row, timing: Row, *, stage: str,
) -> None:
    """Record one response or partial usage without publishing model output."""
    usage = data["usage"] if isinstance(data.get("usage"), dict) else {}
    details = usage.get("prompt_tokens_details")
    cached = (details if isinstance(details, dict) else {}).get(
        "cached_tokens", usage.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
    )
    counts = [
        token_count(n)
        for n in (usage.get("prompt_tokens"), usage.get("completion_tokens"), cached)
    ]
    if "choices" not in data and counts[0] is None and counts[1] is None:
        return  # An interrupted stream without reported usage has no receipt.
    reported = data.get("model")
    await asyncio.to_thread(
        store.model_call, actual, request_id,
        reported if isinstance(reported, str) and reported else actual["model"],
        counts[0], counts[1], counts[2], {"stage": stage, **timing},
    )


async def timed_completion(
    http: httpx.AsyncClient, url: str, headers: dict[str, str], payload: Row, timing: Row,
    *, stream_receipt: Row, first_seconds: float, stall_seconds: float,
    tool_free: bool = False,
) -> Row:
    """Only real stream output moves the idle deadline. The caller bounds total time."""
    loop = asyncio.get_running_loop()
    streaming = payload.get("stream")
    idle = asyncio.timeout(first_seconds if streaming else None)

    def progress() -> None:
        idle.reschedule(loop.time() + stall_seconds)

    return await completion(
        http, url, headers, payload, timing, stream_receipt=stream_receipt,
        on_progress=progress if streaming else None, idle=idle, tool_free=tool_free,
    )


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
    http: httpx.AsyncClient, url: str, headers: dict[str, str], payload: Row, timing: Row,
    *, on_progress: Callable[[], None] | None = None, stream_receipt: Row | None = None,
    idle: asyncio.Timeout | None = None, tool_free: bool = False,
) -> Row:
    started = time.monotonic()
    # Only an open SSE buffer is safe to discard after a partial read. A timeout
    # waiting for trailing usage after a terminal event cannot reopen the decision.
    replayable: bool | None = None

    def progress(delta: Row | None = None) -> None:
        if on_progress:
            elapsed = round((time.monotonic() - started) * 1000)
            timing.setdefault("first_output_ms", elapsed)
            timing["last_output_ms"] = elapsed
            if delta:
                for field, channel in (("reasoning_content", "reasoning"), ("content", "content")):
                    if (delta.get(field) or "").strip():
                        timing.setdefault(f"first_{channel}_ms", elapsed)
                        timing[f"last_{channel}_ms"] = elapsed
            on_progress()

    try:
        # Classify both the application idle timer and socket timeout with the
        # current buffer state. Cancellation and the outer total deadline propagate.
        async with idle or nullcontext(), http.stream(
            "POST", url, headers=headers, json=payload, follow_redirects=False
        ) as response:
            if not response.is_success:
                replayable = False
                await response.aread()
                response.raise_for_status()
            if "text/event-stream" not in response.headers.get("content-type", ""):
                received = bytearray()
                async for piece in response.aiter_bytes():
                    if piece:
                        timing["received_output"] = True
                        if piece.strip():
                            progress()
                        received.extend(piece)
                body = dict(json.loads(received))
                return body
            raw: Row = {"role": "assistant", "content": ""}
            calls: dict[int, Row] = {}
            malformed_calls = False
            replayable = True
            # Usage can arrive before a later disconnect. Do not expose any partial text.
            result: Row = stream_receipt if stream_receipt is not None else {}
            finish = None
            async for event in events(response, started, timing):
                if not event.strip():
                    continue
                if event == "[DONE]":
                    break
                chunk = json.loads(event)
                for field in ("model", "id"):
                    if chunk.get(field) is not None:
                        result[field] = chunk[field]
                if isinstance(usage := chunk.get("usage"), dict) and usage:
                    result.setdefault("usage", {}).update(usage)
                if chunk.get("error"):
                    raise StreamFailure("model_stream_interrupted")
                for choice in chunk.get("choices", []):
                    if choice.get("index", 0) != 0:
                        continue
                    delta = choice.get("delta") or {}
                    if delta.get("role"):
                        raw["role"] = delta["role"]
                    if delta.get("refusal"):
                        raw["refusal"] = True
                    if delta.get("function_call") is not None:
                        raw["function_call"] = True
                    if any(delta.get(key) for key in ("content", "reasoning_content", "tool_calls")):
                        timing["received_output"] = True
                    meaningful = False
                    for field in ("content", "reasoning_content"):
                        if value := delta.get(field):
                            raw[field] = raw.get(field, "") + value
                            meaningful |= bool(value.strip())
                    pieces = delta.get("tool_calls")
                    if pieces is not None and not isinstance(pieces, list):
                        # Keep reading usage without converting a malformed call into an omission.
                        malformed_calls = True
                        pieces = []
                    for piece in pieces or []:
                        if not isinstance(piece, dict):
                            malformed_calls = True
                            continue
                        index = piece.get("index", 0)
                        if (type(index) is not int or index < 0
                                or piece.get("type") not in (None, "function")):
                            malformed_calls = True
                            continue
                        call = calls.setdefault(
                            index,
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if piece.get("type"):
                            call["type"] = piece["type"]
                        call["id"] += piece.get("id") or ""
                        for field in ("name", "arguments"):
                            if value := (piece.get("function") or {}).get(field):
                                call["function"][field] += value
                                meaningful |= bool(value.strip())
                    if meaningful:
                        progress(delta)
                    finish = choice.get("finish_reason") or finish
                    if (finish or raw.get("refusal") or raw.get("function_call") or malformed_calls
                            or (tool_free and calls)):
                        replayable = False
            if finish == "length":
                # Preserve the partial text and usage, never expose a partial action.
                calls.clear()
            if malformed_calls or finish is None or (calls and finish not in ("tool_calls", "stop")):
                raise StreamFailure("model_stream_incomplete")
            raw["tool_calls"] = [calls[i] for i in sorted(calls)]
            result["choices"] = [{"index": 0, "message": raw, "finish_reason": finish}]
            return result
    except (httpx.ReadTimeout, TimeoutError) as exc:
        if isinstance(exc, TimeoutError) and not (idle and idle.expired()):
            raise
        marker = "first_output_ms" if on_progress else "first_data_ms"
        raise StreamFailure(
            "model_stream_stalled" if marker in timing else "model_first_data_timeout",
            retryable=replayable,
        ) from exc
    except (httpx.RemoteProtocolError, json.JSONDecodeError) as exc:
        raise StreamFailure("model_stream_interrupted") from exc
    finally:
        timing["duration_ms"] = round((time.monotonic() - started) * 1000)
