"""Deterministic local multi-protocol (OpenAI, Anthropic, Gemini) test stub and CLI server."""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import gzip
import hashlib
import io
import json
import re
import struct
import zlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from PIL import Image

_SYNTH_IMAGE_CACHE: dict[tuple[str, str, int | None], bytes] = {}


def _deterministic_stub_embedding(text: str, dim: int = 768) -> list[float]:
    """Produce a deterministic L2-normalized 768d vector with cross-lingual concept buckets for E2E tests."""
    vec = [0.0] * dim
    low = text.lower()
    if any(k in low for k in ("cas", "aba", "tombstone", "concurrency", "覆盖", "同时写")):
        vec[7] += 1.0
        vec[8] += 0.6
    if any(k in low for k in ("198.18.0.107", "google_doh", "proxy", "出网代理", "排障")):
        vec[19] += 1.0
        vec[20] += 0.6
    for tok in re.findall(r"[a-z0-9_]{2,}|[\u4e00-\u9fff]", low)[:64]:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        axis = int.from_bytes(digest[:2], "big") % dim
        sign = 1.0 if (digest[2] & 1) == 0 else -1.0
        vec[axis] += sign * 0.25
    norm_sq = sum(v * v for v in vec)
    if norm_sq <= 1e-18:
        vec[0] = 1.0
        norm_sq = 1.0
    inv = 1.0 / (norm_sq**0.5)
    return [round(v * inv, 6) for v in vec]


def synthesize_stub_image(
    preset: str = "1K",
    *,
    mime_type: str = "image/png",
    exact_bytes: int | None = None,
    seed: int = 1,
) -> tuple[bytes, str]:
    """Build deterministic PNG/JPEG payloads including 8 MiB, 15 MiB, 15 MiB + 1 B, and >16 MP headers."""
    norm_preset = preset.strip()
    if norm_preset in ("max_pixels_exceeded", "bomb"):
        ihdr_data = struct.pack(">IIBBBBB", 5000, 5000, 8, 2, 0, 0, 0)
        ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
        iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
        raw_bomb = (
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", 13)
            + b"IHDR"
            + ihdr_data
            + struct.pack(">I", ihdr_crc)
            + struct.pack(">I", 0)
            + b"IEND"
            + struct.pack(">I", iend_crc)
        )
        return raw_bomb, "image/png"

    target_size = exact_bytes
    if target_size is None:
        if norm_preset == "1MiB":
            target_size = 1024 * 1024
        elif norm_preset == "8MiB":
            target_size = 8 * 1024 * 1024
        elif norm_preset == "15MiB":
            target_size = 15_728_640
        elif norm_preset in ("15MiB+1", "15MiB_plus_1"):
            target_size = 15_728_641

    eff_mime = "image/jpeg" if (mime_type == "image/jpeg" or norm_preset.lower() == "jpeg") else "image/png"
    cache_key = (norm_preset, eff_mime, target_size)
    if target_size is not None and target_size >= 1024 * 1024 and cache_key in _SYNTH_IMAGE_CACHE:
        return _SYNTH_IMAGE_CACHE[cache_key], eff_mime

    color = (
        (37 * seed + 40) % 251,
        (73 * seed + 90) % 251,
        (113 * seed + 140) % 251,
    )
    width, height = (32, 32) if norm_preset == "2K" else (16, 16)
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    if eff_mime == "image/jpeg":
        img.save(buf, format="JPEG", quality=92)
        return buf.getvalue(), eff_mime

    img.save(buf, format="PNG")
    base = buf.getvalue()
    if target_size is None:
        return base, eff_mime
    if target_size < len(base) + 12:
        raise ValueError(f"exact_bytes={target_size} smaller than minimal PNG envelope")
    pad_len = target_size - len(base) - 12
    chunk_type = b"prIv"
    chunk_data = bytes([65 + (seed % 26)]) * pad_len
    crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
    ancillary = struct.pack(">I", len(chunk_data)) + chunk_type + chunk_data + struct.pack(">I", crc)
    out = base[:-12] + ancillary + base[-12:]
    if target_size >= 1024 * 1024:
        _SYNTH_IMAGE_CACHE[cache_key] = out
    return out, eff_mime


def _extract_generated_paths_from_openai_body(body: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for msg in body.get("messages") or []:
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        raw_c = msg.get("content")
        if isinstance(raw_c, list):
            txt = "".join(
                str(b.get("text", ""))
                for b in raw_c
                if isinstance(b, dict) and b.get("type") == "text"
            )
        elif isinstance(raw_c, str):
            txt = raw_c
        else:
            continue
        cleaned = txt.split("\n\n[Remaining budget:", 1)[0].strip()
        if not cleaned.startswith("{"):
            continue
        try:
            obj = json.loads(cleaned)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("path"), str) and obj["path"].startswith("/"):
            paths.append(obj["path"])
    return paths


def _substitute_placeholders(val: Any, gen_paths: list[str]) -> Any:
    if isinstance(val, str):
        if val == "__LAST_GENERATED_PATH__" and gen_paths:
            return gen_paths[-1]
        m = re.fullmatch(r"__GENERATED_PATH_(\d+)__", val)
        if m:
            idx = int(m.group(1))
            if 0 <= idx < len(gen_paths):
                return gen_paths[idx]
        return val
    if isinstance(val, list):
        return [_substitute_placeholders(x, gen_paths) for x in val]
    if isinstance(val, dict):
        return {k: _substitute_placeholders(v, gen_paths) for k, v in val.items()}
    return val


def _inspect_and_redact_gemini_json(parsed_json: Any) -> tuple[Any, list[str], list[dict[str, Any]]]:
    """Extract ordered SHA-256 digests of Gemini inlineData parts and redact raw base64 in state."""
    if not isinstance(parsed_json, dict):
        return parsed_json, [], []
    contents = parsed_json.get("contents")
    if not isinstance(contents, list):
        return parsed_json, [], []
    redacted = copy.deepcopy(parsed_json)
    digests: list[str] = []
    part_order: list[dict[str, Any]] = []
    for msg in redacted.get("contents") or []:
        if not isinstance(msg, dict):
            continue
        for part in msg.get("parts") or []:
            if not isinstance(part, dict):
                continue
            inl_key = "inlineData" if "inlineData" in part else ("inline_data" if "inline_data" in part else None)
            if inl_key is not None and isinstance(part.get(inl_key), dict):
                inl = part[inl_key]
                mime = str(inl.get("mimeType") or inl.get("mime_type") or "")
                b64_raw = str(inl.get("data") or "")
                try:
                    raw_bytes = base64.b64decode(b64_raw)
                except ValueError:
                    raw_bytes = b""
                sha = hashlib.sha256(raw_bytes).hexdigest()
                digests.append(sha)
                part_order.append(
                    {
                        "kind": "inlineData",
                        "mimeType": mime,
                        "sha256": sha,
                        "size_bytes": len(raw_bytes),
                    }
                )
                inl["data"] = f"<redacted:sha256:{sha}:{len(raw_bytes)}>"
            elif "text" in part and isinstance(part.get("text"), str):
                part_order.append({"kind": "text", "text": part["text"]})
            elif "functionCall" in part and isinstance(part.get("functionCall"), dict):
                part_order.append({"kind": "functionCall", "name": part["functionCall"].get("name")})
            elif "functionResponse" in part and isinstance(part.get("functionResponse"), dict):
                part_order.append({"kind": "functionResponse", "name": part["functionResponse"].get("name")})
    return redacted, digests, part_order


def _auto_structured_args(schema: dict[str, Any], prompt_text: str) -> dict[str, Any]:
    """Synthesize deterministic valid tool arguments for Router, StagePlan, and Grader schemas."""
    props = schema.get("properties")
    if not isinstance(props, dict):
        return {}
    if "agent_id" in props:
        candidates = re.findall(r"(?:id|agent_id)[=:\s\"']+([a-zA-Z0-9_-]+)", prompt_text)
        chosen = candidates[0] if candidates else "general"
        out: dict[str, Any] = {"agent_id": chosen}
        if "reason" in props:
            out["reason"] = "Selected matching candidate"
        return out
    if "stages" in props:
        ids = re.findall(r"- id:\s*([a-zA-Z0-9_-]+)", prompt_text)
        if not ids:
            ids = ["general"]
        out = {"stages": [ids]}
        if "reason" in props:
            out["reason"] = "Parallel stage 0"
        return out
    if "result" in props and "criteria" in props:
        return {
            "result": "satisfied",
            "explanation": "Rubric requirements satisfied.",
            "criteria": [
                {
                    "name": "Response satisfies rubric requirements",
                    "passed": True,
                }
            ],
        }
    if "passed" in props:
        out = {"passed": True}
        if "feedback" in props:
            out["feedback"] = "Rubric requirements satisfied."
        if "reason" in props:
            out["reason"] = "Rubric requirements satisfied."
        return out
    result: dict[str, Any] = {}
    for key, spec in props.items():
        if not isinstance(spec, dict):
            continue
        typ = spec.get("type")
        if typ == "string":
            enum_vals = spec.get("enum")
            result[key] = enum_vals[0] if isinstance(enum_vals, list) and enum_vals else "ok"
        elif typ == "boolean":
            result[key] = True
        elif typ in ("integer", "number"):
            result[key] = 1
        elif typ == "array":
            result[key] = []
        elif typ == "object":
            result[key] = {}
    return result


def _extract_prompt_text_openai(body: dict[str, Any]) -> str:
    parts: list[str] = []
    for msg in body.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
    return "\n".join(parts)


def _extract_prompt_text_anthropic(body: dict[str, Any]) -> str:
    parts: list[str] = []
    sys_val = body.get("system")
    if isinstance(sys_val, str):
        parts.append(sys_val)
    elif isinstance(sys_val, list):
        for blk in sys_val:
            if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                parts.append(blk["text"])
    for msg in body.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
    return "\n".join(parts)


def _extract_prompt_text_gemini(body: dict[str, Any]) -> str:
    parts: list[str] = []
    sys_inst = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(sys_inst, dict):
        for p in sys_inst.get("parts") or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                parts.append(p["text"])
    for msg in body.get("contents") or []:
        if not isinstance(msg, dict):
            continue
        for p in msg.get("parts") or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                parts.append(p["text"])
    return "\n".join(parts)


@dataclass
class FaultRule:
    prefix: str
    kind: str
    count: int = 1
    spec: dict[str, Any] = field(default_factory=dict)


class ProtocolStub:
    """Stateful multi-protocol request recorder and fault/response injector."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.by_prefix: dict[str, list[dict[str, Any]]] = {}
        self.faults: list[FaultRule] = []
        self.redirect_sink_count: int = 0
        self._holds: dict[str, asyncio.Event] = {}
        self._hold_waiters: set[str] = set()
        self._seq: int = 0

    def reset(self) -> None:
        for ev in self._holds.values():
            ev.set()
        self.requests.clear()
        self.by_prefix.clear()
        self.faults.clear()
        self.redirect_sink_count = 0
        self._holds.clear()
        self._hold_waiters.clear()
        self._seq = 0

    def next_id(self, prefix: str = "stub") -> str:
        self._seq += 1
        return f"{prefix}_{self._seq:04d}"

    def add_fault(self, payload: dict[str, Any]) -> dict[str, Any]:
        prefix = str(payload.get("prefix") or "*")
        kind = str(payload.get("kind") or "http_error")
        count = int(payload.get("count", 1))
        rule = FaultRule(prefix=prefix, kind=kind, count=count, spec=dict(payload))
        self.faults.append(rule)
        return {"armed": len(self.faults), "prefix": prefix, "kind": kind, "count": count}

    def release_hold(self, hold_id: str | None = None) -> dict[str, Any]:
        released: list[str] = []
        if hold_id is None:
            for hid, ev in list(self._holds.items()):
                ev.set()
                released.append(hid)
        else:
            ev = self._holds.setdefault(hold_id, asyncio.Event())
            ev.set()
            released.append(hold_id)
        return {"released": released}

    async def wait_hold(self, hold_id: str, timeout: float = 30.0) -> None:
        ev = self._holds.setdefault(hold_id, asyncio.Event())
        self._hold_waiters.add(hold_id)
        try:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        finally:
            self._hold_waiters.discard(hold_id)

    def record(
        self,
        *,
        prefix: str,
        subpath: str,
        request: Request,
        raw_body: bytes,
    ) -> dict[str, Any]:
        parsed_json: Any = None
        if raw_body:
            try:
                parsed_json = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                parsed_json = None
        redacted_json, inline_digests, part_order = _inspect_and_redact_gemini_json(parsed_json)
        headers = {k.lower(): v for k, v in request.headers.items()}
        entry: dict[str, Any] = {
            "method": request.method,
            "path": request.url.path,
            "prefix": prefix,
            "subpath": subpath,
            "query": request.url.query,
            "headers": headers,
            "json": redacted_json,
            "inline_data_digests": inline_digests,
            "part_order": part_order,
            "raw_body": raw_body.decode("utf-8", errors="replace") if parsed_json is None else None,
        }
        self.requests.append(entry)
        self.by_prefix.setdefault(prefix, []).append(entry)
        return entry

    def pop_fault(self, prefix: str, prompt_text: str = "") -> dict[str, Any] | None:
        for idx, rule in enumerate(self.faults):
            if rule.prefix not in (prefix, "*"):
                continue
            match_sub = rule.spec.get("match_prompt")
            if isinstance(match_sub, str) and match_sub and match_sub not in prompt_text:
                continue
            spec = dict(rule.spec)
            if rule.count > 0:
                rule.count -= 1
                if rule.count == 0:
                    self.faults.pop(idx)
            return spec
        return None

    def state(self, *, redact_headers: bool = False) -> dict[str, Any]:
        if not redact_headers:
            reqs = self.requests
            by_pref = self.by_prefix
        else:
            secret_hdrs = {"authorization", "x-api-key", "x-goog-api-key"}

            def _clean_entry(e: dict[str, Any]) -> dict[str, Any]:
                hdrs = {
                    k: ("<redacted>" if k in secret_hdrs else v)
                    for k, v in (e.get("headers") or {}).items()
                }
                return {**e, "headers": hdrs}

            reqs = [_clean_entry(e) for e in self.requests]
            by_pref = {p: [_clean_entry(e) for e in items] for p, items in self.by_prefix.items()}

        return {
            "total_requests": len(reqs),
            "redirect_sink_count": self.redirect_sink_count,
            "pending_holds": sorted(self._hold_waiters),
            "armed_faults": [
                {"prefix": f.prefix, "kind": f.kind, "count": f.count} for f in self.faults
            ],
            "by_prefix": by_pref,
            "requests": reqs,
        }


def _is_structured_schema_tool(name: str, schema: dict[str, Any]) -> bool:
    props = schema.get("properties")
    if isinstance(props, dict) and (
        {"result", "criteria"} <= set(props)
        or "agent_id" in props
        or "stages" in props
    ):
        return True
    return name in ("GraderResponse", "RouteSelectionOutput", "StagePlanOutput")


def _detect_openai_forced_tool(body: dict[str, Any]) -> dict[str, Any] | None:
    tools = body.get("tools")
    choice = body.get("tool_choice")
    if not isinstance(tools, list) or not tools or not choice or choice in ("none", "auto"):
        return None
    target_name: str | None = None
    if isinstance(choice, dict):
        fn = choice.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            target_name = fn["name"]
    candidates: list[tuple[str, dict[str, Any]]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function")
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        if isinstance(name, str) and (target_name is None or name == target_name):
            params = fn.get("parameters")
            candidates.append((name, params if isinstance(params, dict) else {}))
    if not candidates:
        return None
    chosen_name, chosen_schema = next(
        ((n, s) for n, s in candidates if _is_structured_schema_tool(n, s)),
        candidates[0],
    )
    prompt = _extract_prompt_text_openai(body)
    return {
        "id": "call_forced_1",
        "name": chosen_name,
        "args": _auto_structured_args(chosen_schema, prompt),
    }


def _detect_anthropic_forced_tool(body: dict[str, Any]) -> dict[str, Any] | None:
    tools = body.get("tools")
    choice = body.get("tool_choice")
    if not isinstance(tools, list) or not tools or not isinstance(choice, dict):
        return None
    ctype = choice.get("type")
    if ctype not in ("any", "tool"):
        return None
    target_name = choice.get("name") if ctype == "tool" else None
    candidates: list[tuple[str, dict[str, Any]]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        if isinstance(name, str) and (target_name is None or name == target_name):
            schema = tool.get("input_schema")
            candidates.append((name, schema if isinstance(schema, dict) else {}))
    if not candidates:
        return None
    chosen_name, chosen_schema = next(
        ((n, s) for n, s in candidates if _is_structured_schema_tool(n, s)),
        candidates[0],
    )
    prompt = _extract_prompt_text_anthropic(body)
    return {
        "id": "toolu_forced_1",
        "name": chosen_name,
        "args": _auto_structured_args(chosen_schema, prompt),
    }


def _detect_gemini_forced_tool(body: dict[str, Any]) -> dict[str, Any] | None:
    tools = body.get("tools")
    tcfg = body.get("toolConfig") or body.get("tool_config")
    if not isinstance(tools, list) or not tools or not isinstance(tcfg, dict):
        return None
    fcc = tcfg.get("functionCallingConfig") or tcfg.get("function_calling_config")
    if not isinstance(fcc, dict):
        return None
    mode = str(fcc.get("mode") or "").upper()
    if mode != "ANY":
        return None
    allowed = fcc.get("allowedFunctionNames") or fcc.get("allowed_function_names")
    target_name = allowed[0] if isinstance(allowed, list) and allowed else None
    candidates: list[tuple[str, dict[str, Any]]] = []
    for group in tools:
        if not isinstance(group, dict):
            continue
        decls = group.get("functionDeclarations") or group.get("function_declarations") or []
        for fn in decls:
            if not isinstance(fn, dict):
                continue
            name = fn.get("name")
            if isinstance(name, str) and (target_name is None or name == target_name):
                schema = fn.get("parameters") or fn.get("parametersJsonSchema") or {}
                candidates.append((name, schema if isinstance(schema, dict) else {}))
    if not candidates:
        return None
    chosen_name, chosen_schema = next(
        ((n, s) for n, s in candidates if _is_structured_schema_tool(n, s)),
        candidates[0],
    )
    prompt = _extract_prompt_text_gemini(body)
    return {
        "id": "gcall_forced_1",
        "name": chosen_name,
        "args": _auto_structured_args(chosen_schema, prompt),
    }


def _build_openai_response(
    stub: ProtocolStub, body: dict[str, Any], spec: dict[str, Any]
) -> Response:
    model = str(body.get("model") or "gpt-5.4")
    msg_id = stub.next_id("chatcmpl")
    stream_req = bool(body.get("stream"))
    mode = str(spec.get("mode") or ("sse" if stream_req else "json"))
    forced = _detect_openai_forced_tool(body) if "tool_calls" not in spec and "text" not in spec else None
    tool_calls = spec.get("tool_calls")
    if tool_calls is None and forced is not None:
        tool_calls = [forced]
    if isinstance(tool_calls, list) and tool_calls:
        gen_paths = _extract_generated_paths_from_openai_body(body)
        if gen_paths:
            tool_calls = _substitute_placeholders(tool_calls, gen_paths)
    text = str(spec.get("text", "" if tool_calls else "Stub OpenAI response"))
    reasoning = spec.get("thinking") or spec.get("reasoning")
    finish_reason = str(
        spec.get("finish_reason")
        or spec.get("stop_reason")
        or ("tool_calls" if tool_calls else "stop")
    )
    usage = spec.get(
        "usage",
        {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "prompt_tokens_details": {"cached_tokens": 0},
        },
    )

    if mode == "json":
        message: dict[str, Any] = {"role": "assistant", "content": text}
        if isinstance(reasoning, str) and reasoning:
            message["reasoning_content"] = reasoning
        if isinstance(tool_calls, list) and tool_calls:
            message["tool_calls"] = [
                {
                    "id": tc.get("id") or stub.next_id("call"),
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": (
                            tc["args"]
                            if isinstance(tc.get("args"), str)
                            else json.dumps(tc.get("args") or {}, ensure_ascii=False)
                        ),
                    },
                }
                for tc in tool_calls
            ]
        payload: dict[str, Any] = {
            "id": msg_id,
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        }
        if usage is not None:
            payload["usage"] = usage
        return JSONResponse(payload)

    chunks: list[dict[str, Any]] = []
    if isinstance(reasoning, str) and reasoning:
        chunks.append(
            {
                "id": msg_id,
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [
                    {"index": 0, "delta": {"role": "assistant", "reasoning_content": reasoning}, "finish_reason": None}
                ],
            }
        )
    if text:
        chunks.append(
            {
                "id": msg_id,
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}
                ],
            }
        )
    if isinstance(tool_calls, list) and tool_calls:
        tc_deltas = [
            {
                "index": idx,
                "id": tc.get("id") or stub.next_id("call"),
                "type": "function",
                "function": {
                    "name": tc["name"],
                    "arguments": (
                        tc["args"]
                        if isinstance(tc.get("args"), str)
                        else json.dumps(tc.get("args") or {}, ensure_ascii=False)
                    ),
                },
            }
            for idx, tc in enumerate(tool_calls)
        ]
        chunks.append(
            {
                "id": msg_id,
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [{"index": 0, "delta": {"tool_calls": tc_deltas}, "finish_reason": None}],
            }
        )
    chunks.append(
        {
            "id": msg_id,
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
        }
    )
    if usage is not None:
        chunks.append(
            {
                "id": msg_id,
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [],
                "usage": usage,
            }
        )

    async def _gen() -> AsyncIterator[bytes]:
        for c in chunks:
            yield f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode()
        if spec.get("whitespace_stall_seconds"):
            for _ in range(4):
                yield b"   \n"
                await asyncio.sleep(float(spec["whitespace_stall_seconds"]) / 4.0)
        if spec.get("mid_stream_error"):
            err = spec["mid_stream_error"]
            yield f"data: {json.dumps({'error': err}, ensure_ascii=False)}\n\n".encode()
            return
        if spec.get("abrupt_disconnect"):
            return
        yield b"data: [DONE]\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream; charset=utf-8")


def _build_anthropic_response(
    stub: ProtocolStub, body: dict[str, Any], spec: dict[str, Any]
) -> Response:
    model = str(body.get("model") or "claude-sonnet-4-6")
    msg_id = stub.next_id("msg")
    stream_req = bool(body.get("stream"))
    mode = str(spec.get("mode") or ("sse" if stream_req else "json"))
    forced = (
        _detect_anthropic_forced_tool(body)
        if "tool_calls" not in spec and "text" not in spec
        else None
    )
    tool_calls = spec.get("tool_calls")
    if tool_calls is None and forced is not None:
        tool_calls = [forced]
    if isinstance(tool_calls, list) and tool_calls:
        gen_paths = re.findall(
            r"(/generated/[A-Za-z0-9._/-]+\.(?:png|jpg|jpeg))", json.dumps(body)
        )
        if gen_paths:
            tool_calls = _substitute_placeholders(tool_calls, gen_paths)
    has_text_key = "text" in spec
    text = str(spec.get("text", "" if tool_calls else "Stub Anthropic response"))
    thinking = spec.get("thinking")
    if (
        thinking is None
        and isinstance(body.get("thinking"), dict)
        and body["thinking"].get("type") == "enabled"
        and not forced
        and not has_text_key
        and not tool_calls
    ):
        thinking = "Analyzing with Anthropic extended thinking."
    signature = str(spec.get("signature") or "sig-anthropic-stub")
    redacted_thinking = spec.get("redacted_thinking")
    stop_reason = str(
        spec.get("stop_reason")
        or spec.get("finish_reason")
        or ("tool_use" if tool_calls else "end_turn")
    )
    start_usage = dict(
        spec.get(
            "message_start_usage",
            spec.get(
                "usage",
                {
                    "input_tokens": 100,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 0,
                },
            ),
        )
    )
    delta_usage = dict(
        spec.get(
            "message_delta_usage",
            {"output_tokens": int(spec.get("usage", {}).get("output_tokens", 25))},
        )
    )

    content_blocks: list[dict[str, Any]] = []
    if isinstance(thinking, str) and thinking:
        content_blocks.append({"type": "thinking", "thinking": thinking, "signature": signature})
    if isinstance(redacted_thinking, str) and redacted_thinking:
        content_blocks.append({"type": "redacted_thinking", "data": redacted_thinking})
    if text or (not content_blocks and not tool_calls):
        content_blocks.append({"type": "text", "text": text})
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            args_val = tc.get("args")
            if isinstance(args_val, str):
                try:
                    args_obj = json.loads(args_val)
                except ValueError:
                    args_obj = {"_raw": args_val}
            else:
                args_obj = args_val if isinstance(args_val, dict) else {}
            content_blocks.append(
                {
                    "type": "tool_use",
                    "id": tc["id"] if "id" in tc else stub.next_id("toolu"),
                    "name": tc["name"],
                    "input": args_obj,
                    **(
                        {"_raw_partial_json": tc["raw_partial_json"]}
                        if "raw_partial_json" in tc
                        else {}
                    ),
                }
            )

    if mode == "json":
        merged_usage = {**start_usage, **delta_usage}
        return JSONResponse(
            {
                "id": msg_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": content_blocks,
                "stop_reason": stop_reason,
                "stop_sequence": None,
                "usage": merged_usage,
            }
        )

    text_chunks: list[str] | None = spec.get("text_chunks")

    async def _gen() -> AsyncIterator[bytes]:
        start_ev = {
            "type": "message_start",
            "message": {
                "id": msg_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": start_usage,
            },
        }
        yield f"event: message_start\ndata: {json.dumps(start_ev, ensure_ascii=False)}\n\n".encode()
        for idx, blk in enumerate(content_blocks):
            btype = blk["type"]
            if btype == "thinking":
                cbs = {"type": "content_block_start", "index": idx, "content_block": {"type": "thinking", "thinking": ""}}
                yield f"event: content_block_start\ndata: {json.dumps(cbs, ensure_ascii=False)}\n\n".encode()
                cbd = {"type": "content_block_delta", "index": idx, "delta": {"type": "thinking_delta", "thinking": blk["thinking"]}}
                yield f"event: content_block_delta\ndata: {json.dumps(cbd, ensure_ascii=False)}\n\n".encode()
                sig_d = {"type": "content_block_delta", "index": idx, "delta": {"type": "signature_delta", "signature": blk["signature"]}}
                yield f"event: content_block_delta\ndata: {json.dumps(sig_d, ensure_ascii=False)}\n\n".encode()
                yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n".encode()
            elif btype == "redacted_thinking":
                cbs = {"type": "content_block_start", "index": idx, "content_block": {"type": "redacted_thinking", "data": blk["data"]}}
                yield f"event: content_block_start\ndata: {json.dumps(cbs, ensure_ascii=False)}\n\n".encode()
                yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n".encode()
            elif btype == "text":
                cbs = {"type": "content_block_start", "index": idx, "content_block": {"type": "text", "text": ""}}
                yield f"event: content_block_start\ndata: {json.dumps(cbs, ensure_ascii=False)}\n\n".encode()
                pieces = text_chunks if isinstance(text_chunks, list) and text_chunks else [blk["text"]]
                for piece in pieces:
                    if piece:
                        cbd = {"type": "content_block_delta", "index": idx, "delta": {"type": "text_delta", "text": piece}}
                        yield f"event: content_block_delta\ndata: {json.dumps(cbd, ensure_ascii=False)}\n\n".encode()
                if spec.get("whitespace_stall_seconds"):
                    for _ in range(4):
                        yield b"   \n"
                        await asyncio.sleep(float(spec["whitespace_stall_seconds"]) / 4.0)
                if spec.get("mid_stream_error"):
                    err_ev = {"type": "error", "error": {"type": "overloaded_error", "message": str(spec["mid_stream_error"])}}
                    yield f"event: error\ndata: {json.dumps(err_ev, ensure_ascii=False)}\n\n".encode()
                    return
                if spec.get("abrupt_disconnect"):
                    return
                yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n".encode()
            elif btype == "tool_use":
                cbs = {
                    "type": "content_block_start",
                    "index": idx,
                    "content_block": {"type": "tool_use", "id": blk["id"], "name": blk["name"], "input": {}},
                }
                yield f"event: content_block_start\ndata: {json.dumps(cbs, ensure_ascii=False)}\n\n".encode()
                if "_raw_partial_json" in blk:
                    raw_pj = blk["_raw_partial_json"]
                    pj_chunks = (
                        list(raw_pj)
                        if isinstance(raw_pj, list)
                        else ([raw_pj] if isinstance(raw_pj, str) else [])
                    )
                else:
                    pj_chunks = [json.dumps(blk["input"], ensure_ascii=False)]
                for pj_piece in pj_chunks:
                    cbd = {
                        "type": "content_block_delta",
                        "index": idx,
                        "delta": {"type": "input_json_delta", "partial_json": pj_piece},
                    }
                    yield f"event: content_block_delta\ndata: {json.dumps(cbd, ensure_ascii=False)}\n\n".encode()
                yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n".encode()
        md = {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": delta_usage,
        }
        yield f"event: message_delta\ndata: {json.dumps(md, ensure_ascii=False)}\n\n".encode()
        yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

    return StreamingResponse(_gen(), media_type="text/event-stream; charset=utf-8")


def _encode_b64_sig(sig: str | None) -> str | None:
    import binascii

    if not sig:
        return None
    try:
        decoded = base64.b64decode(sig, validate=True)
    except (binascii.Error, ValueError):
        decoded = None
    if decoded is not None and base64.b64encode(decoded).decode("ascii") == sig:
        return sig
    return base64.b64encode(sig.encode()).decode("ascii")


def _build_gemini_response(
    stub: ProtocolStub,
    model_name: str,
    is_stream_endpoint: bool,
    body: dict[str, Any],
    spec: dict[str, Any],
) -> Response:
    gen_cfg = body.get("generationConfig") or body.get("generation_config") or {}
    raw_mods = (
        gen_cfg.get("responseModalities") or gen_cfg.get("response_modalities")
        if isinstance(gen_cfg, dict)
        else None
    )
    modalities = [str(m).upper() for m in raw_mods] if isinstance(raw_mods, list) else []
    kind = str(spec.get("kind") or "")
    wants_image = (
        not is_stream_endpoint
        and (
            "IMAGE" in modalities
            or kind in ("gemini_image", "image_safety", "corrupt_image")
            or "image_preset" in spec
            or "exact_bytes" in spec
        )
    )

    if kind == "image_safety":
        safety_usage = spec.get(
            "usage",
            {
                "promptTokenCount": 100,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 40,
                "totalTokenCount": 140,
            },
        )
        doc_safety: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": []},
                    "finishReason": "IMAGE_SAFETY",
                    "index": 0,
                }
            ],
            "modelVersion": model_name,
        }
        if safety_usage is not None:
            doc_safety["usageMetadata"] = safety_usage
        return JSONResponse(doc_safety)

    if kind == "corrupt_image":
        corrupt_usage = spec.get(
            "usage",
            {
                "promptTokenCount": 90,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 30,
                "totalTokenCount": 120,
            },
        )
        corrupt_mime = str(spec.get("mime_type") or "image/png")
        corrupt_b64 = base64.b64encode(b"NOT_A_VALID_IMAGE_PAYLOAD").decode("ascii")
        doc_corrupt: dict[str, Any] = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"text": "Synthesized output."},
                            {"inlineData": {"mimeType": corrupt_mime, "data": corrupt_b64}},
                        ],
                    },
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": model_name,
        }
        if corrupt_usage is not None:
            doc_corrupt["usageMetadata"] = corrupt_usage
        return JSONResponse(doc_corrupt)

    if wants_image:
        img_seq = int(stub.next_id("img").split("_")[-1])
        preset = str(spec.get("image_preset") or "1K")
        exact_b = int(spec["exact_bytes"]) if spec.get("exact_bytes") is not None else None
        req_mime = str(spec.get("mime_type") or "image/png")
        img_bytes, out_mime = synthesize_stub_image(
            preset,
            mime_type=req_mime,
            exact_bytes=exact_b,
            seed=int(spec.get("seed", img_seq)),
        )
        img_usage = spec.get(
            "usage",
            {
                "promptTokenCount": 100,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 1000,
                "totalTokenCount": 1100,
            },
        )
        img_parts: list[dict[str, Any]] = []
        note = spec.get("text", "Synthesized raster image.")
        if isinstance(note, str) and note:
            img_parts.append({"text": note})
        img_parts.append(
            {
                "inlineData": {
                    "mimeType": out_mime,
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                }
            }
        )
        doc_img: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": img_parts},
                    "finishReason": str(spec.get("finish_reason") or "STOP"),
                    "index": 0,
                }
            ],
            "modelVersion": model_name,
        }
        if img_usage is not None:
            doc_img["usageMetadata"] = img_usage
        return JSONResponse(doc_img)

    mode = str(spec.get("mode") or ("sse" if is_stream_endpoint else "json"))
    forced = (
        _detect_gemini_forced_tool(body)
        if "tool_calls" not in spec and "text" not in spec
        else None
    )
    tool_calls = spec.get("tool_calls")
    if tool_calls is None and forced is not None:
        tool_calls = [forced]
    if isinstance(tool_calls, list) and tool_calls:
        gen_paths = re.findall(
            r"(/generated/[A-Za-z0-9._/-]+\.(?:png|jpg|jpeg))", json.dumps(body)
        )
        if gen_paths:
            tool_calls = _substitute_placeholders(tool_calls, gen_paths)
    has_text_key = "text" in spec
    text = str(spec.get("text", "" if tool_calls else "Stub Gemini response"))
    thinking = spec.get("thinking")
    t_cfg = gen_cfg.get("thinkingConfig") or gen_cfg.get("thinking_config")
    if (
        thinking is None
        and isinstance(t_cfg, dict)
        and (t_cfg.get("includeThoughts") or t_cfg.get("include_thoughts"))
        and not forced
        and not has_text_key
        and not tool_calls
    ):
        thinking = "Analyzing with Gemini thoughts."
    thought_sig = _encode_b64_sig(spec.get("thought_signature") or ("gsig-stub" if thinking or tool_calls else None))
    finish_reason = str(spec.get("finish_reason") or spec.get("stop_reason") or "STOP")
    default_usage: dict[str, Any] = {
        "promptTokenCount": 110,
        "candidatesTokenCount": 25,
        "totalTokenCount": 135,
    }
    usage = spec.get("usage", default_usage)
    usage_chunks: list[dict[str, Any]] | None = spec.get("usage_chunks")

    parts: list[dict[str, Any]] = []
    if isinstance(thinking, str) and thinking:
        t_part: dict[str, Any] = {"text": thinking, "thought": True}
        if thought_sig:
            t_part["thoughtSignature"] = thought_sig
        parts.append(t_part)
    if text or (not parts and not tool_calls):
        txt_part: dict[str, Any] = {"text": text}
        if thought_sig and not parts and not tool_calls:
            txt_part["thoughtSignature"] = thought_sig
        parts.append(txt_part)
    if isinstance(tool_calls, list):
        for idx, tc in enumerate(tool_calls):
            fc: dict[str, Any] = {
                "name": tc["name"],
                "args": tc.get("args") if isinstance(tc.get("args"), dict) else {},
            }
            if tc.get("id"):
                fc["id"] = tc["id"]
            fc_part: dict[str, Any] = {"functionCall": fc}
            tc_sig = _encode_b64_sig(tc.get("thought_signature")) or (thought_sig if idx == 0 else None)
            if tc_sig:
                fc_part["thoughtSignature"] = tc_sig
            parts.append(fc_part)

    if mode == "json":
        final_u = usage_chunks[-1] if isinstance(usage_chunks, list) and usage_chunks else usage
        doc: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": parts},
                    "finishReason": finish_reason,
                    "index": 0,
                }
            ],
            "modelVersion": model_name,
        }
        if final_u is not None:
            doc["usageMetadata"] = final_u
        return JSONResponse(doc)

    text_chunks: list[str] | None = spec.get("text_chunks")

    async def _gen() -> AsyncIterator[bytes]:
        if isinstance(text_chunks, list) and text_chunks:
            for idx, piece in enumerate(text_chunks):
                is_last = idx == len(text_chunks) - 1
                c_doc: dict[str, Any] = {
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [{"text": piece}]},
                            **(
                                {"finishReason": finish_reason}
                                if is_last and not spec.get("mid_stream_error")
                                else {}
                            ),
                            "index": 0,
                        }
                    ],
                    "modelVersion": model_name,
                }
                if is_last and usage is not None:
                    c_doc["usageMetadata"] = usage
                yield f"data: {json.dumps(c_doc, ensure_ascii=False)}\n\n".encode()
        elif isinstance(usage_chunks, list) and len(usage_chunks) >= 2:
            first_doc: dict[str, Any] = {
                "candidates": [{"content": {"role": "model", "parts": parts[:1] or [{"text": ""}]}, "index": 0}],
                "usageMetadata": usage_chunks[0],
                "modelVersion": model_name,
            }
            yield f"data: {json.dumps(first_doc, ensure_ascii=False)}\n\n".encode()
            for u_mid in usage_chunks[1:-1]:
                mid_doc = {
                    "candidates": [{"content": {"role": "model", "parts": []}, "index": 0}],
                    "usageMetadata": u_mid,
                    "modelVersion": model_name,
                }
                yield f"data: {json.dumps(mid_doc, ensure_ascii=False)}\n\n".encode()
            rem_parts = parts[1:] if len(parts) > 1 else []
            last_doc: dict[str, Any] = {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": rem_parts},
                        "finishReason": finish_reason,
                        "index": 0,
                    }
                ],
                "usageMetadata": usage_chunks[-1],
                "modelVersion": model_name,
            }
            yield f"data: {json.dumps(last_doc, ensure_ascii=False)}\n\n".encode()
        else:
            has_stall_or_err = bool(
                spec.get("whitespace_stall_seconds")
                or spec.get("mid_stream_error")
                or spec.get("abrupt_disconnect")
            )
            c_doc = {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": parts},
                        **({} if has_stall_or_err else {"finishReason": finish_reason}),
                        "index": 0,
                    }
                ],
                "modelVersion": model_name,
            }
            if usage is not None and not has_stall_or_err:
                c_doc["usageMetadata"] = usage
            yield f"data: {json.dumps(c_doc, ensure_ascii=False)}\n\n".encode()

        if spec.get("whitespace_stall_seconds"):
            for _ in range(4):
                yield b"   \n"
                await asyncio.sleep(float(spec["whitespace_stall_seconds"]) / 4.0)
        if spec.get("mid_stream_error"):
            err_doc = {"error": {"code": 503, "message": str(spec["mid_stream_error"]), "status": "UNAVAILABLE"}}
            yield f"data: {json.dumps(err_doc, ensure_ascii=False)}\n\n".encode()
            return
        if spec.get("abrupt_disconnect"):
            return

    return StreamingResponse(_gen(), media_type="text/event-stream; charset=utf-8")


def _maybe_gzip_response(resp: Response, use_gzip: bool) -> Response:
    if not use_gzip:
        return resp
    if isinstance(resp, StreamingResponse):
        orig_iter = resp.body_iterator

        async def _gz_iter() -> AsyncIterator[bytes]:
            comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
            async for chunk in orig_iter:
                raw = chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
                if raw:
                    yield comp.compress(raw) + comp.flush(zlib.Z_SYNC_FLUSH)
            tail = comp.flush(zlib.Z_FINISH)
            if tail:
                yield tail

        hdrs = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
        hdrs["Content-Encoding"] = "gzip"
        return StreamingResponse(
            _gz_iter(),
            status_code=resp.status_code,
            media_type=resp.media_type,
            headers=hdrs,
        )
    compressed = gzip.compress(bytes(resp.body))
    hdrs = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    hdrs["Content-Encoding"] = "gzip"
    return Response(
        content=compressed,
        status_code=resp.status_code,
        media_type=resp.media_type,
        headers=hdrs,
    )


def create_stub_app(stub: ProtocolStub | None = None) -> FastAPI:
    """Create a FastAPI ASGI app serving multi-protocol endpoints and `/__ctl/*` controls."""
    state = stub if stub is not None else ProtocolStub()
    app = FastAPI(title="AgentOS Multi-Protocol Test Stub")
    app.state.stub = state

    @app.post("/__ctl/fault")
    async def ctl_fault(request: Request) -> JSONResponse:
        payload = await request.json()
        return JSONResponse(state.add_fault(payload))

    @app.post("/__ctl/release")
    async def ctl_release(request: Request) -> JSONResponse:
        raw = await request.body()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return JSONResponse(state.release_hold(payload.get("hold_id")))

    @app.post("/__ctl/reset")
    async def ctl_reset() -> JSONResponse:
        state.reset()
        return JSONResponse({"ok": True})

    @app.get("/__ctl/state")
    async def ctl_state(redact_headers: bool = False) -> JSONResponse:
        return JSONResponse(state.state(redact_headers=redact_headers))

    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def dispatch(full_path: str, request: Request) -> Response:
        path = "/" + full_path.lstrip("/")
        raw_body = await request.body()

        if path == "/redirect-sink" or path.startswith("/redirect-sink/"):
            state.redirect_sink_count += 1
            state.record(prefix="/redirect-sink", subpath=path, request=request, raw_body=raw_body)
            return JSONResponse({"sink": True})

        if (
            path.startswith("/gemini-redirect/")
            or "-redirect/" in path
            or "-redirect-body/" in path
        ):
            if "/v1beta/" in path:
                idx = path.index("/v1beta/")
                prefix, subpath = path[:idx] or "/", path[idx:]
            elif "/v1/" in path:
                idx = path.index("/v1/")
                prefix, subpath = path[:idx] or "/", path[idx:]
            else:
                parts = path.strip("/").split("/", 1)
                prefix = "/" + parts[0]
                subpath = "/" + (parts[1] if len(parts) > 1 else "")
            state.record(prefix=prefix, subpath=subpath, request=request, raw_body=raw_body)
            sink_url = f"{request.url.scheme}://{request.url.netloc}/redirect-sink"
            if "-redirect-body/" in path:
                async def _redirect_stream() -> AsyncIterator[bytes]:
                    yield b"<html><body>Moved</body></html>"

                return StreamingResponse(
                    _redirect_stream(),
                    status_code=302,
                    headers={"Location": sink_url},
                    media_type="text/html",
                )
            return Response(status_code=302, headers={"Location": sink_url})

        protocol: str | None = None
        prefix = "/"
        subpath = path
        gemini_model = "gemini-2.5-pro"
        gemini_stream = False

        if path.endswith("/embeddings"):
            idx = path.rfind("/embeddings")
            prefix = path[:idx] or "/"
            subpath = "/embeddings"
            entry = state.record(
                prefix=f"{prefix.rstrip('/')}/embeddings",
                subpath=subpath,
                request=request,
                raw_body=raw_body,
            )
            body = entry["json"] if isinstance(entry["json"], dict) else {}
            raw_in = body.get("input")
            inputs = (
                [str(x) for x in raw_in]
                if isinstance(raw_in, list)
                else [str(raw_in or "")]
            )
            emb_fault = state.pop_fault(f"{prefix.rstrip('/')}/embeddings", " ".join(inputs)) or {}
            if emb_fault.get("kind") == "http_error":
                st_code = int(emb_fault.get("status", 500))
                return JSONResponse(
                    emb_fault.get("body") or {"error": {"message": f"Stub HTTP {st_code}"}},
                    status_code=st_code,
                )
            data_out = [
                {"object": "embedding", "index": i, "embedding": _deterministic_stub_embedding(txt)}
                for i, txt in enumerate(inputs)
            ]
            return JSONResponse(
                {
                    "object": "list",
                    "data": data_out,
                    "model": str(body.get("model") or "text-embedding-3-small"),
                    "usage": {"prompt_tokens": max(1, len(inputs) * 4), "total_tokens": max(1, len(inputs) * 4)},
                }
            )

        if "/v1beta/models/" in path and path.endswith((":embedContent", ":batchEmbedContents")):
            idx = path.index("/v1beta/models/")
            prefix = path[:idx] or "/"
            subpath = path[idx:]
            entry = state.record(
                prefix=f"{prefix.rstrip('/')}/embeddings",
                subpath=subpath,
                request=request,
                raw_body=raw_body,
            )
            body = entry["json"] if isinstance(entry["json"], dict) else {}
            is_batch = path.endswith(":batchEmbedContents")
            texts_in: list[str] = []
            if is_batch and isinstance(body.get("requests"), list):
                for req_item in body["requests"]:
                    if isinstance(req_item, dict):
                        parts = (req_item.get("content") or {}).get("parts") or []
                        texts_in.append(
                            " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                        )
            else:
                parts = (body.get("content") or {}).get("parts") or []
                texts_in.append(
                    " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                )
            emb_fault = state.pop_fault(f"{prefix.rstrip('/')}/embeddings", " ".join(texts_in)) or {}
            if emb_fault.get("kind") == "http_error":
                st_code = int(emb_fault.get("status", 500))
                return JSONResponse(
                    emb_fault.get("body") or {"error": {"code": st_code, "message": f"Stub HTTP {st_code}"}},
                    status_code=st_code,
                )
            if is_batch:
                return JSONResponse(
                    {"embeddings": [{"values": _deterministic_stub_embedding(t)} for t in texts_in]}
                )
            return JSONResponse(
                {"embedding": {"values": _deterministic_stub_embedding(texts_in[0] if texts_in else "")}}
            )

        if path.endswith("/chat/completions"):
            protocol = "openai"
            prefix = path[: -len("/chat/completions")] or "/"
            subpath = "/chat/completions"
        elif path.endswith("/v1/messages"):
            protocol = "anthropic"
            prefix = path[: -len("/v1/messages")] or "/"
            subpath = "/v1/messages"
        elif path.endswith("/v1beta/decisions"):
            entry = state.record(
                prefix=path[: -len("/v1beta/decisions")] or "/",
                subpath="/v1beta/decisions",
                request=request,
                raw_body=raw_body,
            )
            dec_body = entry["json"] if isinstance(entry["json"], dict) else {}
            qs = dec_body.get("questions") if isinstance(dec_body.get("questions"), dict) else {}
            answers: dict[str, Any] = {}
            for q_key, q_spec in qs.items():
                if not isinstance(q_spec, dict):
                    continue
                if q_spec.get("type") == "score":
                    answers[str(q_key)] = {
                        "type": "score",
                        "score": 0.94,
                        "confidence": 0.95,
                        "probabilities": {"0": 0.06, "1": 0.94},
                    }
                elif q_spec.get("type") == "select":
                    opts = q_spec.get("options") if isinstance(q_spec.get("options"), dict) else {}
                    first_opt = next(iter(opts.keys()), "")
                    answers[str(q_key)] = {
                        "type": "select",
                        "choice": str(first_opt),
                        "confidence": 0.95,
                        "probabilities": {str(first_opt): 0.95} if first_opt else {},
                    }
            return JSONResponse(
                {
                    "answers": answers,
                    "usage": {
                        "total_input_tokens": 110,
                        "total_cached_tokens": 30,
                        "total_output_tokens": 0,
                        "total_tokens": 110,
                    },
                }
            )
        elif "/v1beta/models/" in path and path.endswith(
            (":streamGenerateContent", ":generateContent")
        ):
            protocol = "gemini"
            idx = path.index("/v1beta/models/")
            prefix = path[:idx] or "/"
            subpath = path[idx:]
            tail = subpath[len("/v1beta/models/") :]
            if tail.endswith(":streamGenerateContent"):
                gemini_model = tail[: -len(":streamGenerateContent")]
                gemini_stream = True
            else:
                gemini_model = tail[: -len(":generateContent")]
                gemini_stream = False

        entry = state.record(prefix=prefix, subpath=subpath, request=request, raw_body=raw_body)
        if protocol is None:
            return JSONResponse({"error": f"Unrecognized stub path: {path}"}, status_code=404)

        body = entry["json"] if isinstance(entry["json"], dict) else {}
        if protocol == "openai":
            prompt_for_match = _extract_prompt_text_openai(body)
        elif protocol == "anthropic":
            prompt_for_match = _extract_prompt_text_anthropic(body)
        else:
            prompt_for_match = _extract_prompt_text_gemini(body)
        fault = state.pop_fault(prefix, prompt_for_match) or {}
        kind = fault.get("kind")

        if kind == "hold":
            hold_id = str(fault.get("hold_id") or prefix)
            await state.wait_hold(hold_id, timeout=float(fault.get("timeout", 30.0)))
            next_spec = fault.get("then")
            fault = next_spec if isinstance(next_spec, dict) else {}
            kind = fault.get("kind")

        if fault.get("delay_seconds"):
            await asyncio.sleep(float(fault["delay_seconds"]))

        if kind == "reject_image_size_400":
            gen_cfg_chk = body.get("generationConfig") or body.get("generation_config") or {}
            img_cfg_chk = (
                gen_cfg_chk.get("imageConfig") or gen_cfg_chk.get("image_config") or {}
                if isinstance(gen_cfg_chk, dict)
                else {}
            )
            if isinstance(img_cfg_chk, dict) and (
                "imageSize" in img_cfg_chk or "image_size" in img_cfg_chk
            ):
                return JSONResponse(
                    {
                        "error": {
                            "code": 400,
                            "message": str(
                                fault.get("message")
                                or "Invalid argument: imageSize is not supported"
                            ),
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                    status_code=400,
                )
            next_after_strip = fault.get("then")
            fault = next_after_strip if isinstance(next_after_strip, dict) else {}
            kind = fault.get("kind")

        if kind == "rate_limit_429":
            return JSONResponse(
                {
                    "error": {
                        "code": 429,
                        "message": str(
                            fault.get("message")
                            or "Resource exhausted: requests per minute rate limit exceeded"
                        ),
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
                status_code=429,
            )

        if kind == "quota_429":
            return JSONResponse(
                {
                    "error": {
                        "code": 429,
                        "message": str(
                            fault.get("message")
                            or "Quota exceeded for daily limit and billing plan"
                        ),
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
                status_code=429,
            )

        if kind == "http_error":
            status = int(fault.get("status", 500))
            err_headers = {str(k): str(v) for k, v in (fault.get("headers") or {}).items()}
            err_body = fault.get("body")
            if err_body is None:
                err_body = {"error": {"message": f"Stub HTTP {status} error", "type": "stub_error"}}
            return JSONResponse(err_body, status_code=status, headers=err_headers)

        use_gzip = bool(fault.get("gzip"))
        if kind == "raw_json":
            raw_headers = {str(k): str(v) for k, v in (fault.get("headers") or {}).items()}
            return _maybe_gzip_response(
                JSONResponse(
                    fault.get("body", {}),
                    status_code=int(fault.get("status", 200)),
                    headers=raw_headers,
                ),
                use_gzip,
            )

        if protocol == "openai":
            return _maybe_gzip_response(_build_openai_response(state, body, fault), use_gzip)
        if protocol == "anthropic":
            return _maybe_gzip_response(_build_anthropic_response(state, body, fault), use_gzip)
        return _maybe_gzip_response(
            _build_gemini_response(state, gemini_model, gemini_stream, body, fault),
            use_gzip,
        )

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run AgentOS multi-protocol loopback test stub.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18980)
    args = parser.parse_args(argv)
    uvicorn.run(create_stub_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
