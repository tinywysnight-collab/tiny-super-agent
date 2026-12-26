"""Built-in Gemini image generation and multi-turn reference-image editing tool."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import posixpath
import re
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ValidationError

from . import model_connections, model_recovery, model_stream
from .context_tools import current_parent_task_call
from .db import TxConn, jsonb, run_with_db_retry
from .deep_model import FatalRunError, RunBudget, wire_tokens
from .execution_log import record
from .general_tools import (
    sanitize_tool_diagnostic_args,
    sanitize_tool_diagnostic_result,
)
from .store import Problem, Row, Store, uid
from .store_types import DEFAULT_MAX_IMAGE_CALLS, _ExpiredRunLeaseError
from .telemetry import set_tool_span_diagnostic
from .thread_files import MAX_GENERATED_IMAGE_BYTES, validate_file_bytes
from .tool_lifecycle import (
    ToolProblem,
    locate_owning_ai_id,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)

ALLOWED_ASPECT_RATIOS: tuple[str, ...] = (
    "1:1",
    "16:9",
    "9:16",
    "4:3",
    "3:4",
    "3:2",
    "2:3",
)
ALLOWED_IMAGE_SIZES: tuple[str, ...] = ("1K", "2K")
MAX_PROMPT_CHARS = 4000
_SAFE_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _resolve_subagent_image_ordinal(state: Any, call_id: str) -> int | None:
    if not call_id or not isinstance(state, Mapping):
        return None
    msgs = state.get("messages")
    if not isinstance(msgs, Sequence):
        return None
    owning_idx: int | None = None
    pos_in_turn = 0
    for idx in range(len(msgs) - 1, -1, -1):
        msg = msgs[idx]
        if isinstance(msg, AIMessage) and msg.tool_calls:
            cur_pos = 0
            matched_pos: int | None = None
            for tc in msg.tool_calls:
                if tc.get("name") == "generate_image":
                    cur_pos += 1
                    if str(tc.get("id") or "") == call_id and matched_pos is None:
                        matched_pos = cur_pos
            if matched_pos is not None:
                owning_idx = idx
                pos_in_turn = matched_pos
                break
    if owning_idx is None:
        return None
    prior_calls = 0
    for msg in msgs[:owning_idx]:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                if tc.get("name") == "generate_image":
                    prior_calls += 1
    return prior_calls + pos_in_turn
MAX_SOURCE_IMAGES = 4
ESTIMATED_TOKENS_PER_SOURCE_IMAGE = 258
GEMINI_IMAGE_TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)

_SAFETY_REASONS: frozenset[str] = frozenset(
    {
        "IMAGE_SAFETY",
        "SAFETY",
        "PROHIBITED_CONTENT",
        "IMAGE_PROHIBITED_CONTENT",
        "BLOCKLIST",
        "SPII",
        "RECITATION",
    }
)

# Test-only deterministic failover hooks (Tasks 2.3 & 4.1)
_before_commit_hook: Callable[[TxConn, Row], None] | None = None
_after_commit_hook: Callable[[Row, dict[str, Any]], None] | None = None
_pause_renewal_hook: Callable[[Row], bool] | None = None


GENERATE_IMAGE_DESCRIPTION = (
    "Generate a new PNG or JPEG image from a text prompt, or edit 1–4 authorized thread "
    "PNG/JPEG images (`source_images` virtual paths under `/attachments/...` or caller-owned "
    "`/generated/...`), saving the generated file under the active `/generated/...` directory."
)

GENERATE_IMAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "prompt": {
            "type": "string",
            "description": "Non-empty image generation or editing instruction (1–4000 characters).",
        },
        "source_images": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": MAX_SOURCE_IMAGES,
            "description": (
                "Optional ordered list of 0–4 authorized PNG/JPEG virtual file paths "
                "(e.g. `/attachments/<id>/source.png` or `/generated/<scope>/<id>.png`)."
            ),
        },
        "aspect_ratio": {
            "type": "string",
            "enum": list(ALLOWED_ASPECT_RATIOS),
            "description": "Optional output aspect ratio.",
        },
        "size": {
            "type": "string",
            "enum": list(ALLOWED_IMAGE_SIZES),
            "description": "Optional output resolution tier (`1K` or `2K`).",
        },
    },
    "required": ["prompt"],
    "additionalProperties": False,
}


def get_image_calls_reserved(store: Store, run: Row) -> int:
    """Return durable `runs.image_calls_reserved` on `budget_owner`."""
    owner_id = str(run.get("budget_owner") or run["id"])
    with store.connection() as db:
        row = db.execute(
            "SELECT COALESCE(image_calls_reserved, 0) AS n FROM runs WHERE id = %s",
            (owner_id,),
        ).fetchone()
    return int(row["n"]) if row is not None else 0


def _normalize_source_virtual_path(raw_path: Any, *, index: int = 0) -> str:
    if not isinstance(raw_path, str):
        raise ToolProblem(
            "invalid_source_image",
            f"source_images[{index}] must be a valid virtual path string.",
        )
    trimmed = raw_path.strip()
    lowered = trimmed.lower()
    if (
        not trimmed
        or len(trimmed) > 512
        or trimmed.startswith(("http://", "https://", "file://", "data:"))
        or "://" in trimmed
        or "data:" in lowered
        or ";base64," in lowered
        or "\\" in trimmed
        or trimmed.endswith("/")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in trimmed)
    ):
        raise ToolProblem(
            "invalid_source_image",
            f"source_images[{index}] must be a clean thread virtual file path.",
        )
    rel = trimmed if trimmed.startswith("/") else "/" + trimmed
    parts = [seg for seg in rel.split("/") if seg != ""]
    if not parts or any(seg in (".", "..") for seg in parts):
        raise ToolProblem(
            "invalid_source_image",
            f"Path traversal segments are not permitted in source_images[{index}].",
        )
    if any(
        len(seg) > 128 or not all(ch.isalnum() or ch in "._-" for ch in seg)
        for seg in parts
    ):
        raise ToolProblem(
            "invalid_source_image",
            f"source_images[{index}] contains unsupported characters; expected a clean thread virtual path.",
        )
    return posixpath.normpath("/" + "/".join(parts))


_IMAGE_SIZE_ECHO_CUTOFF_RE = re.compile(
    r"(?:\b(?:received|echoed|original|raw|sent|input)\s+(?:request|payload|body)\b"
    r"|\brequest\s*(?:body|payload)?\s*[:=]"
    r"|\{)",
    re.IGNORECASE,
)
_PROMPT_CONTENT_ERROR_RE = re.compile(
    r"(?:\b(?:invalid|malformed|empty|blocked|unsafe)\s+(?:prompt|contents?|text|source_images?)\b"
    r"|\bprompt\s+(?:syntax|is\s+invalid|too\s+long|empty)\b)",
    re.IGNORECASE,
)
_EXPLICIT_IMAGE_SIZE_REJECT_RE = re.compile(
    r"(?:"
    r"['\"`]?(?<![A-Za-z0-9_])(?:imageSize|image_size)(?![A-Za-z0-9_])['\"`]?\s+"
    r"(?:is\s+)?(?:not\s+supported|unsupported|not\s+allowed|not\s+recognized|"
    r"unrecognized|not\s+permitted|not\s+available|unknown|invalid|"
    r"cannot\s+be\s+set|cannot\s+find\s+field)\b"
    r"|"
    r"\b(?:(?:unknown|unsupported|unrecognized|invalid)"
    r"(?:\s+(?:name|field|parameter|argument|option|value))?|"
    r"cannot\s+find\s+field)"
    r"(?:\s*:\s*|\s+)"
    r"(?:[A-Za-z0-9_]+\.)*['\"`]?(?<![A-Za-z0-9_])(?:imageSize|image_size)(?![A-Za-z0-9_])['\"`]?(?!\s*=)"
    r")",
    re.IGNORECASE,
)


def _field_targets_image_size(field_path: str) -> bool:
    segs = [
        s.rstrip("]").strip()
        for s in re.split(r"[./\[]", field_path.strip())
        if s.rstrip("]").strip()
    ]
    if not segs:
        return False
    return segs[-1].lower() in ("imagesize", "image_size")


def _message_explicitly_rejects_image_size(raw_msg: str) -> bool:
    m = _IMAGE_SIZE_ECHO_CUTOFF_RE.search(raw_msg)
    head = raw_msg[: m.start()] if m is not None else raw_msg
    if _PROMPT_CONTENT_ERROR_RE.search(head):
        return False
    return _EXPLICIT_IMAGE_SIZE_REJECT_RE.search(head) is not None


def _extract_error_dict_from_exc(exc: BaseException) -> tuple[int | None, Mapping[str, Any] | None, str]:
    resp = model_recovery.extract_http_response(exc)
    if resp is not None:
        parsed_json: Mapping[str, Any] | None = None
        with contextlib.suppress(httpx.HTTPError, UnicodeDecodeError, ValueError):
            cand = resp.json()
            if isinstance(cand, Mapping):
                parsed_json = cand
        raw_txt = ""
        if parsed_json is None:
            with contextlib.suppress(httpx.HTTPError, UnicodeDecodeError, ValueError):
                raw_txt = resp.text
        return resp.status_code, parsed_json, raw_txt
    if isinstance(exc, genai_errors.APIError):
        code = exc.code if isinstance(exc.code, int) else None
        det = exc.details if isinstance(exc.details, Mapping) else None
        return code, det, str(exc.message or exc)
    return None, None, str(exc)


def _is_image_size_400(exc: BaseException) -> bool:
    status_code, parsed_json, raw_text = _extract_error_dict_from_exc(exc)
    if status_code != 400:
        return False
    if parsed_json is not None:
        explicit_fields: list[str] = []
        error_texts: list[str] = []
        err_obj = parsed_json.get("error")
        if isinstance(err_obj, Mapping):
            msg = err_obj.get("message")
            if isinstance(msg, str):
                error_texts.append(msg)
            details = err_obj.get("details")
            if isinstance(details, list):
                for det in details:
                    if not isinstance(det, Mapping):
                        continue
                    det_field = det.get("field")
                    if isinstance(det_field, str) and det_field.strip():
                        explicit_fields.append(det_field)
                    for dk in ("message", "description"):
                        dv = det.get(dk)
                        if isinstance(dv, str):
                            error_texts.append(dv)
                    fvs = det.get("fieldViolations")
                    if isinstance(fvs, list):
                        for fv in fvs:
                            if not isinstance(fv, Mapping):
                                continue
                            fv_field = fv.get("field")
                            if isinstance(fv_field, str) and fv_field.strip():
                                explicit_fields.append(fv_field)
                            fv_desc = fv.get("description")
                            if isinstance(fv_desc, str):
                                error_texts.append(fv_desc)
        elif isinstance(err_obj, str):
            error_texts.append(err_obj)
        for top_key in ("message", "detail"):
            top_val = parsed_json.get(top_key)
            if isinstance(top_val, str):
                error_texts.append(top_val)
        if explicit_fields:
            return any(_field_targets_image_size(f) for f in explicit_fields)
        if error_texts:
            return any(_message_explicitly_rejects_image_size(t) for t in error_texts)
    return _message_explicitly_rejects_image_size(raw_text)


class _PreSendCancelledError(Exception):
    """Internal signal rolling back an unsent request reservation when its awaiting coroutine is cancelled."""


_KEYLESS_SDK_PLACEHOLDER = "agentos-keyless-placeholder"


class _LeadingByteStream(httpx.AsyncByteStream):
    """Inspect only the first non-whitespace byte of an HTTP 200 stream in O(1) memory."""

    def __init__(
        self,
        inner: httpx.SyncByteStream | httpx.AsyncByteStream,
        on_first_byte: Callable[[int], None],
    ) -> None:
        self._inner = inner
        self._on_first_byte = on_first_byte
        self._seen = False

    def _observe(self, chunk: bytes) -> None:
        if self._seen or not chunk:
            return
        stripped = chunk.lstrip()
        if stripped:
            self._seen = True
            self._on_first_byte(stripped[0])

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if isinstance(self._inner, httpx.AsyncByteStream):
            async for chunk in self._inner:
                self._observe(chunk)
                yield chunk
        else:
            for chunk in self._inner:
                self._observe(chunk)
                yield chunk

    async def aclose(self) -> None:
        if isinstance(self._inner, httpx.AsyncByteStream):
            await self._inner.aclose()
        else:
            self._inner.close()


class _GeminiImageSdkTransport(httpx.AsyncBaseTransport):
    """Route `google.genai` async calls over the workspace's pinned transport without closing shared pools."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        *,
        strip_placeholder_auth: bool = False,
    ) -> None:
        self._inner = inner
        self._strip_placeholder_auth = strip_placeholder_auth
        self.first_ok_non_ws_byte: int | None = None

    def _record_first_byte(self, b_val: int) -> None:
        self.first_ok_non_ws_byte = b_val

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.first_ok_non_ws_byte = None
        if self._strip_placeholder_auth:
            clean_headers = [
                (k, v)
                for k, v in request.headers.raw
                if k.lower() != b"x-goog-api-key"
            ]
            request = httpx.Request(
                method=request.method,
                url=request.url,
                headers=clean_headers,
                stream=request.stream,
                extensions=request.extensions,
            )
        response = await self._inner.handle_async_request(request)
        if 300 <= response.status_code < 400:
            redir_status = response.status_code
            safe_headers = [
                (k, v)
                for k, v in response.headers.raw
                if k.lower() not in (b"location", b"set-cookie")
            ]
            await response.aclose()
            closed_redir = httpx.Response(
                status_code=redir_status,
                headers=safe_headers,
                content=b"",
                request=request,
            )
            raise httpx.HTTPStatusError(
                "Redirects are not allowed",
                request=request,
                response=closed_redir,
            )
        if response.status_code == 200:
            return httpx.Response(
                status_code=200,
                headers=response.headers.raw,
                stream=_LeadingByteStream(response.stream, self._record_first_byte),
                extensions=response.extensions,
                request=request,
            )
        return response

    async def aclose(self) -> None:
        # Caller owns `http._transport`; keep shared pool open across runs.
        return None


def _extract_sdk_gemini_safety_reason(
    response: genai_types.GenerateContentResponse,
) -> str | None:
    prompt_fb = response.prompt_feedback
    if prompt_fb is not None and prompt_fb.block_reason is not None:
        br = prompt_fb.block_reason
        block_reason = str(getattr(br, "value", br) or "").strip().upper()
        if block_reason and block_reason != "BLOCKED_REASON_UNSPECIFIED":
            return block_reason
    for cand in response.candidates or ():
        fr = cand.finish_reason
        fin = str(getattr(fr, "value", fr) or "").strip().upper()
        if fin in _SAFETY_REASONS or "SAFETY" in fin or "PROHIBITED" in fin:
            return fin
    return None


def _extract_sdk_gemini_image(
    response: genai_types.GenerateContentResponse,
) -> tuple[bytes | None, str | None, bool]:
    """Return `(raw_bytes, mime_type, safety_blocked)` from a typed `google.genai` `GenerateContentResponse`."""
    prompt_fb = response.prompt_feedback
    if prompt_fb is not None and prompt_fb.block_reason is not None:
        br = prompt_fb.block_reason
        block_reason = str(getattr(br, "value", br) or "").strip().upper()
        if block_reason and block_reason != "BLOCKED_REASON_UNSPECIFIED":
            return None, None, True

    candidates = response.candidates
    if not candidates:
        return None, None, False

    for cand in candidates:
        fr = cand.finish_reason
        fin = str(getattr(fr, "value", fr) or "").strip().upper()
        if fin in _SAFETY_REASONS or "SAFETY" in fin or "PROHIBITED" in fin:
            return None, None, True

    selected_bytes: bytes | None = None
    selected_mime: str | None = None
    for cand in candidates:
        parts = cand.content.parts if cand.content is not None and cand.content.parts else ()
        for part in parts:
            if bool(part.thought):
                continue
            inline = part.inline_data
            if inline is not None and inline.data is not None:
                selected_bytes = bytes(inline.data)
                selected_mime = str(inline.mime_type or "").strip().lower()
        if selected_bytes is not None:
            return selected_bytes, selected_mime, False

    return None, None, False


def build_generate_image_tool(
    *,
    store: Store,
    run: Row,
    http: httpx.AsyncClient,
    image_binding: Mapping[str, Any],
    budget: RunBudget,
    execution_scope: str,
    effective_agent_id: str,
    attachments_root: str,
    generated_root: str,
    main_gen_scope: str,
    allowed_system_tools: Collection[str],
    primary_input_media: Sequence[str],
    max_image_calls: int = DEFAULT_MAX_IMAGE_CALLS,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
) -> BaseTool:
    sys_set = frozenset(allowed_system_tools)
    att_clean = attachments_root.rstrip("/") or "/attachments"
    gen_clean = generated_root.rstrip("/") or "/generated"
    own_agent_scope = f"main-{effective_agent_id}" if effective_agent_id else "main"
    allowed_gen_scopes: frozenset[str] = frozenset({"main", main_gen_scope, own_agent_scope})
    eff_max_calls = max(1, min(32, int(max_image_calls or DEFAULT_MAX_IMAGE_CALLS)))
    visual_check_available = ("read_file" in sys_set) and ("image" in set(primary_input_media))
    pinned_rev = image_binding.get("revision")
    pinned_model = str(image_binding.get("model") or "")
    pinned_media = frozenset(str(m) for m in (image_binding.get("input_media") or ()))

    image_run_meta: Row = {
        **run,
        "model": pinned_model,
        "revision": pinned_rev,
        "connection_id": image_binding.get("connection_id"),
        "connection_name": image_binding.get("connection_name"),
    }
    budget_owner = str(run.get("budget_owner") or run["id"])
    sub_ordinals_by_parent: dict[tuple[str, str], int] = {}

    def _err(
        code: str,
        msg: str,
        extra: Mapping[str, Any] | None = None,
        *,
        span_error: Mapping[str, Any] | None = None,
        error_detail: Mapping[str, Any] | None = None,
        recovery_events: Sequence[Mapping[str, Any]] | None = None,
    ) -> ToolProblem:
        detail: dict[str, Any] = {
            "error": code,
            "message": msg,
            **(dict(extra) if extra else {}),
        }
        return ToolProblem(
            code,
            msg,
            payload=detail,
            receipt=detail,
            span_error=span_error,
            error_detail=error_detail,
            recovery_events=recovery_events,
        )

    def _check_existing_effect(effect_key: str) -> dict[str, Any] | None:
        with store.connection() as db:
            candidate_ids = [
                str(r["id"])
                for r in db.execute(
                    "SELECT id FROM runs WHERE budget_owner = %s",
                    (budget_owner,),
                ).fetchall()
            ]
            for extra_rid in (run.get("id"), run.get("resumed_from_run"), run.get("origin_run_id")):
                if extra_rid and str(extra_rid) not in candidate_ids:
                    candidate_ids.append(str(extra_rid))
            existing = db.execute(
                """SELECT result_json
                   FROM tool_effects
                   WHERE run = ANY(%s) AND effect_key = %s
                   ORDER BY (run = %s) DESC, created DESC
                   LIMIT 1""",
                (candidate_ids, effect_key, str(run["id"])),
            ).fetchone()
            if existing is None or not isinstance(existing["result_json"], Mapping):
                return None
            stored = dict(existing["result_json"])
            fid = stored.get("file_id")
            if not isinstance(fid, str) or not fid:
                return None
            f_exists = db.execute(
                "SELECT 1 FROM thread_files WHERE id = %s AND task = %s AND role = 'generated'",
                (fid, run["task"]),
            ).fetchone()
            return stored if f_exists is not None else None

    def _resolve_source_images_sync(norm_paths: Sequence[str]) -> list[tuple[str, bytes]]:
        if not norm_paths:
            return []
        if "read_file" not in sys_set:
            raise _err(
                "read_file_required",
                "Reading reference source_images requires files_read permission.",
            )
        resolved: list[tuple[str, bytes]] = []
        with store.connection() as db:
            for idx, vpath in enumerate(norm_paths):
                if vpath.startswith(att_clean + "/"):
                    sub = [s for s in vpath[len(att_clean) :].split("/") if s]
                    if len(sub) != 2:
                        raise _err(
                            "source_image_not_found",
                            f"Reference attachment at source_images[{idx}] was not found in this thread (expected {att_clean}/<file_id>/source.<ext>).",
                            {"index": idx},
                        )
                    fid, fname = sub
                    row = db.execute(
                        """SELECT mime_type, suffix, content
                           FROM thread_files
                           WHERE id = %s AND task = %s AND role = 'upload'""",
                        (fid, run["task"]),
                    ).fetchone()
                    if row is None or fname != f"source{row['suffix']}":
                        raise _err(
                            "source_image_not_found",
                            f"Reference attachment at source_images[{idx}] was not found in this thread (expected {att_clean}/<file_id>/source.<ext>).",
                            {"index": idx},
                        )
                    mime = str(row["mime_type"])
                    if mime not in ("image/png", "image/jpeg"):
                        raise _err(
                            "unsupported_source_image_type",
                            f"source_images[{idx}] only accepts PNG and JPEG images.",
                            {"index": idx},
                        )
                    resolved.append((mime, bytes(row["content"])))
                elif vpath.startswith(gen_clean + "/"):
                    sub = [s for s in vpath[len(gen_clean) :].split("/") if s]
                    if len(sub) != 2 or sub[0] not in allowed_gen_scopes or not effective_agent_id:
                        raise _err(
                            "source_image_not_found",
                            f"Authorized generated image at source_images[{idx}] was not found for this Agent in this thread (expected {gen_clean}/<scope>/<file_id>.<ext>).",
                            {"index": idx},
                        )
                    g_scope, fname = sub
                    gen_id = PurePosixPath(fname).stem
                    row = db.execute(
                        """SELECT tf.mime_type, tf.suffix, tf.content
                           FROM thread_files tf
                           JOIN tasks t ON t.id = tf.task
                           JOIN runs orig_run ON orig_run.id = tf.run
                           WHERE tf.id = %s
                             AND tf.task = %s
                             AND tf.role = 'generated'
                             AND tf.scope = %s
                             AND tf.run IS NOT NULL
                             AND COALESCE(orig_run.agent_id, t.agent_id) = %s""",
                        (gen_id, run["task"], g_scope, effective_agent_id),
                    ).fetchone()
                    if row is None or fname != f"{gen_id}{row['suffix']}":
                        raise _err(
                            "source_image_not_found",
                            f"Authorized generated image at source_images[{idx}] was not found for this Agent in this thread (expected {gen_clean}/<scope>/<file_id>.<ext>).",
                            {"index": idx},
                        )
                    mime = str(row["mime_type"])
                    if mime not in ("image/png", "image/jpeg"):
                        raise _err(
                            "unsupported_source_image_type",
                            f"source_images[{idx}] only accepts PNG and JPEG images.",
                            {"index": idx},
                        )
                    resolved.append((mime, bytes(row["content"])))
                else:
                    raise _err(
                        "invalid_source_image",
                        f"Reference path at source_images[{idx}] must reside under {att_clean}/<file_id>/source.<ext> or {gen_clean}/<scope>/<file_id>.<ext>.",
                        {"index": idx},
                    )
        return resolved

    def _is_guard_cancelled(
        cancel_guard: tuple[threading.Lock, dict[str, bool]] | None,
    ) -> bool:
        if cancel_guard is None:
            return False
        g_lock, g_state = cancel_guard
        with g_lock:
            return bool(g_state["cancelled"])

    def _undo_unsent_reservation(req_id: str, *, release_image_slot: bool) -> None:
        """Idempotently undo an unsent physical request (and optional logical slot) keyed by `req_id`."""
        lock_ids = sorted({budget_owner, str(run["id"])})

        def _step() -> None:
            with store.connection(True) as db:
                if run.get("task"):
                    db.execute(
                        "SELECT id FROM tasks WHERE id = %s FOR UPDATE",
                        (run["task"],),
                    ).fetchone()
                db.execute(
                    "SELECT id FROM runs WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                    (lock_ids,),
                ).fetchall()
                deleted = db.execute(
                    """DELETE FROM run_events
                       WHERE run = %s AND kind = 'model_request' AND data->>'request_id' = %s
                       RETURNING seq""",
                    (run["id"], req_id),
                ).fetchone()
                if deleted is None:
                    return
                if release_image_slot:
                    db.execute(
                        """UPDATE runs
                           SET image_calls_reserved = GREATEST(0, COALESCE(image_calls_reserved, 0) - 1)
                           WHERE id = %s""",
                        (budget_owner,),
                    )
                db.execute(
                    """UPDATE run_model_requests
                       SET count = GREATEST(0, count - 1)
                       WHERE run = %s AND model = %s""",
                    (run["id"], pinned_model),
                )
                db.execute(
                    "DELETE FROM run_model_requests WHERE run = %s AND model = %s AND count <= 0",
                    (run["id"], pinned_model),
                )

        run_with_db_retry(_step)

    def _reserve_slot_and_trace_request(
        req_id: str,
        estimated_input: int,
        cancel_guard: tuple[threading.Lock, dict[str, bool]] | None = None,
    ) -> tuple[bool, int]:
        """Atomically fence lease, reserve 1 logical image slot on `budget_owner`, and trace Attempt 1."""
        lock_ids = sorted({budget_owner, str(run["id"])})

        def _step() -> tuple[bool, int]:
            with store.connection(True) as db:
                if run.get("task"):
                    db.execute(
                        "SELECT id FROM tasks WHERE id = %s FOR UPDATE",
                        (run["task"],),
                    ).fetchone()
                rows = {
                    str(r["id"]): r
                    for r in db.execute(
                        """SELECT id, state, lease, lease_until,
                                  COALESCE(image_calls_reserved, 0) AS image_calls_reserved
                           FROM runs
                           WHERE id = ANY(%s)
                           ORDER BY id
                           FOR UPDATE""",
                        (lock_ids,),
                    ).fetchall()
                }
                cur_run = rows.get(str(run["id"]))
                owner_row = rows.get(budget_owner)
                now = time.time()
                if (
                    cur_run is None
                    or owner_row is None
                    or cur_run["state"] != "running"
                    or cur_run["lease"] != run["lease"]
                    or cur_run["lease_until"] is None
                    or now >= float(cur_run["lease_until"])
                ):
                    raise Problem(409, "superseded")

                if _is_guard_cancelled(cancel_guard):
                    raise _PreSendCancelledError

                used_now = int(owner_row["image_calls_reserved"] or 0)
                if used_now >= eff_max_calls:
                    return False, used_now

                new_used = used_now + 1
                db.execute(
                    "UPDATE runs SET image_calls_reserved = %s WHERE id = %s",
                    (new_used, budget_owner),
                )
                db.execute(
                    """INSERT INTO run_model_requests (run, model, count)
                       VALUES (%s, %s, 1)
                       ON CONFLICT (run, model) DO UPDATE
                       SET count = run_model_requests.count + 1""",
                    (run["id"], pinned_model),
                )
                trace_data: dict[str, Any] = {
                    "request_id": req_id,
                    "stage": "image_gen",
                    "model": pinned_model,
                    "estimated_input": estimated_input,
                    "attempt": 1,
                }
                if image_run_meta.get("connection_id"):
                    trace_data["connection_id"] = image_run_meta["connection_id"]
                    trace_data["connection_name"] = image_run_meta["connection_name"]
                record(db, run["id"], "model_request", trace_data)
                if time.time() >= float(cur_run["lease_until"]):
                    raise _ExpiredRunLeaseError
                if _is_guard_cancelled(cancel_guard):
                    raise _PreSendCancelledError
                return True, new_used

        try:
            ok_reserved, new_used = run_with_db_retry(_step)
        except _PreSendCancelledError:
            return False, -1
        if not ok_reserved:
            return False, new_used

        if cancel_guard is not None:
            g_lock, g_state = cancel_guard
            with g_lock:
                g_state["committed"] = True
                should_undo = g_state["cancelled"]
            if should_undo:
                _undo_unsent_reservation(req_id, release_image_slot=True)
                return False, -1
        return True, new_used

    def _record_retry_request(
        req_id: str,
        estimated_input: int,
        cancel_guard: tuple[threading.Lock, dict[str, bool]] | None = None,
    ) -> tuple[bool, int]:
        """Atomically fence lease and record Attempt 2 physical `run_model_requests` + `model_request` event."""
        try:
            with store.connection(True) as db:
                accepted, lease_until = store._lock_and_check_lease(db, run)
                if not accepted or lease_until is None:
                    raise Problem(409, "superseded")
                if _is_guard_cancelled(cancel_guard):
                    raise _PreSendCancelledError
                db.execute(
                    """INSERT INTO run_model_requests (run, model, count)
                       VALUES (%s, %s, 1)
                       ON CONFLICT (run, model) DO UPDATE
                       SET count = run_model_requests.count + 1""",
                    (run["id"], pinned_model),
                )
                trace_data: dict[str, Any] = {
                    "request_id": req_id,
                    "stage": "image_gen",
                    "model": pinned_model,
                    "estimated_input": estimated_input,
                    "attempt": 2,
                }
                if image_run_meta.get("connection_id"):
                    trace_data["connection_id"] = image_run_meta["connection_id"]
                    trace_data["connection_name"] = image_run_meta["connection_name"]
                record(db, run["id"], "model_request", trace_data)
                if time.time() >= lease_until:
                    raise _ExpiredRunLeaseError
                if _is_guard_cancelled(cancel_guard):
                    raise _PreSendCancelledError
        except _PreSendCancelledError:
            return False, -1

        if cancel_guard is not None:
            g_lock, g_state = cancel_guard
            with g_lock:
                g_state["committed"] = True
                should_undo = g_state["cancelled"]
            if should_undo:
                _undo_unsent_reservation(req_id, release_image_slot=False)
                return False, -1
        return True, 0

    async def _await_fenced_reservation(
        fn: Callable[
            [str, int, tuple[threading.Lock, dict[str, bool]] | None],
            tuple[bool, int],
        ],
        req_id: str,
        estimated_input: int,
        *,
        release_image_slot: bool,
    ) -> tuple[bool, int]:
        guard: tuple[threading.Lock, dict[str, bool]] = (
            threading.Lock(),
            {"cancelled": False, "committed": False},
        )
        res_task = asyncio.create_task(
            asyncio.to_thread(fn, req_id, estimated_input, guard)
        )
        try:
            return await asyncio.shield(res_task)
        except asyncio.CancelledError:
            g_lock, g_state = guard
            with g_lock:
                g_state["cancelled"] = True
                already_committed = g_state["committed"]
            if already_committed:
                while True:
                    try:
                        await asyncio.shield(
                            asyncio.create_task(
                                asyncio.to_thread(
                                    _undo_unsent_reservation,
                                    req_id,
                                    release_image_slot=release_image_slot,
                                )
                            )
                        )
                        break
                    except asyncio.CancelledError:
                        continue
            else:
                while not res_task.done():
                    with contextlib.suppress(asyncio.CancelledError):
                        await asyncio.shield(res_task)
                with contextlib.suppress(BaseException):
                    res_task.result()
            raise

    def _record_billed_failed_response(
        req_id: str,
        inp: int | None,
        out: int | None,
        cached: int | None,
        error_code: str,
    ) -> None:
        try:
            with store.connection(True) as db:
                accepted, lease_until = store._lock_and_check_lease(db, run)
                if not accepted or lease_until is None:
                    raise Problem(409, "superseded")
                cur = db.execute(
                    """INSERT INTO model_calls (
                           id, run, model, input, output, cached_input, price_revision
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (run, id) DO NOTHING""",
                    (req_id, run["id"], pinned_model, inp, out, cached, pinned_rev),
                )
                if cur.rowcount:
                    record(
                        db,
                        run["id"],
                        "model_response",
                        {
                            "model": pinned_model,
                            "call_id": req_id,
                            "stage": "image_gen",
                            "error": error_code,
                            **(
                                {
                                    "connection_id": image_run_meta["connection_id"],
                                    "connection_name": image_run_meta["connection_name"],
                                }
                                if image_run_meta.get("connection_id")
                                else {}
                            ),
                            "input": inp,
                            "output": out,
                            "cached_input": cached,
                        },
                    )
                if time.time() >= lease_until:
                    raise _ExpiredRunLeaseError
        except _ExpiredRunLeaseError as exc:
            raise Problem(409, "superseded") from exc

    async def invoke_generate_image(
        runtime: ToolRuntime[None, Any],
        prompt: Any = "",
        source_images: Any = None,
        aspect_ratio: Any = None,
        size: Any = None,
    ) -> str | ToolMessage:
        call_id = str(runtime.tool_call_id or "")
        model_id = locate_owning_ai_id(runtime.state, call_id)
        raw_args: dict[str, Any] = {"prompt": prompt}
        if source_images is not None:
            raw_args["source_images"] = source_images
        if aspect_ratio is not None:
            raw_args["aspect_ratio"] = aspect_ratio
        if size is not None:
            raw_args["size"] = size
        set_tool_receipt_meta(args=raw_args)

        req_digest = hashlib.sha256(
            json.dumps(
                {
                    "prompt": prompt,
                    "source_images": source_images,
                    "aspect_ratio": aspect_ratio,
                    "size": size,
                },
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()

        parent_pair = (
            current_parent_task_call() if execution_scope.startswith("sub:") else None
        )
        if parent_pair is not None:
            p_turn, p_call = parent_pair
            state_ord = _resolve_subagent_image_ordinal(runtime.state, call_id)
            if state_ord is not None:
                sub_ord = state_ord
                sub_ordinals_by_parent[(p_turn, p_call)] = max(
                    sub_ordinals_by_parent.get((p_turn, p_call), 0), sub_ord
                )
            else:
                sub_ord = sub_ordinals_by_parent.get((p_turn, p_call), 0) + 1
                sub_ordinals_by_parent[(p_turn, p_call)] = sub_ord
            effect_key = f"generate_image:sub:{p_turn}:{p_call}:{sub_ord}"
        else:
            effect_key = (
                f"generate_image:{execution_scope}:{model_id or 'turn'}:{call_id or uid()}"
            )

        # 1. Pre-dispatch replay deduplication across Worker failover / checkpoint replay
        if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
            run.get("eval_tool_interceptor")
        ):
            rec_args: dict[str, Any] = {"prompt": prompt}
            if aspect_ratio is not None:
                rec_args["aspect_ratio"] = aspect_ratio
            if size is not None:
                rec_args["size"] = size
            if source_images is not None:
                rec_args["source_images"] = source_images
            rec_ok, rec_payload = run["eval_tool_interceptor"]("generate_image", None, rec_args)
            if not rec_ok:
                err_c = (
                    "unrecorded_external_write_blocked"
                    if str(rec_payload) == "unrecorded_tool_call"
                    else str(rec_payload)
                )
                raise _err(err_c, "Unrecorded generate_image call blocked in recorded eval mode.")
            set_tool_receipt_meta(result=rec_payload)
            return (
                rec_payload
                if isinstance(rec_payload, str)
                else json.dumps(rec_payload, ensure_ascii=False)
            )

        replayed = await asyncio.to_thread(_check_existing_effect, effect_key)
        if replayed is not None:
            stored_digest = replayed.pop("_request_digest", None)
            if isinstance(stored_digest, str) and stored_digest != req_digest:
                raise _err(
                    "request_conflict",
                    "Replayed generate_image arguments conflict with the committed helper slot.",
                )
            set_tool_receipt_meta(already_receipted=True)
            return json.dumps(replayed, ensure_ascii=False)

        if pinned_rev is None or not pinned_model:
            raise _err(
                "image_generation_not_configured",
                "No Gemini image model connection is bound to this Agent version.",
            )
        if not _SAFE_GEMINI_MODEL_RE.fullmatch(pinned_model):
            raise _err(
                "invalid_image_model",
                "Bound Gemini image model identifier contains invalid URL characters.",
            )

        # 2. Validate prompt, aspect_ratio, size, source_images, and outbound input_media gate
        if not isinstance(prompt, str):
            raise _err("invalid_prompt", "prompt must be a non-empty string.")
        trimmed_prompt = prompt.strip()
        if not trimmed_prompt or len(trimmed_prompt) > MAX_PROMPT_CHARS:
            raise _err(
                "invalid_prompt",
                f"prompt must contain 1–{MAX_PROMPT_CHARS} non-whitespace characters.",
            )

        norm_ratio: str | None = None
        if aspect_ratio is not None:
            if not isinstance(aspect_ratio, str) or aspect_ratio not in ALLOWED_ASPECT_RATIOS:
                raise _err(
                    "invalid_aspect_ratio",
                    f"aspect_ratio must be one of {', '.join(ALLOWED_ASPECT_RATIOS)}.",
                )
            norm_ratio = aspect_ratio

        norm_size: str | None = None
        if size is not None:
            if not isinstance(size, str) or size not in ALLOWED_IMAGE_SIZES:
                raise _err(
                    "invalid_size",
                    f"size must be one of {', '.join(ALLOWED_IMAGE_SIZES)}.",
                )
            norm_size = size

        norm_source_paths: list[str] = []
        if source_images is not None:
            if not isinstance(source_images, list):
                raise _err(
                    "invalid_source_image",
                    "source_images must be an array of up to 4 virtual file paths.",
                )
            if len(source_images) > MAX_SOURCE_IMAGES:
                raise _err(
                    "too_many_source_images",
                    f"source_images accepts at most {MAX_SOURCE_IMAGES} reference images.",
                )
            for idx, item in enumerate(source_images):
                norm_p = _normalize_source_virtual_path(item, index=idx)
                if norm_p in norm_source_paths:
                    raise _err(
                        "duplicate_source_image",
                        f"Duplicate reference path at source_images[{idx}]; each entry must reference a distinct file.",
                        {"index": idx},
                    )
                norm_source_paths.append(norm_p)

        if norm_source_paths and "image" not in pinned_media:
            raise _err(
                "image_input_not_enabled",
                "Reference image editing (source_images) is not enabled on the bound Gemini image model connection.",
            )

        resolved_sources = await asyncio.to_thread(
            _resolve_source_images_sync, norm_source_paths
        )

        # 3. Resolve pinned provider credentials & check image_gen-scoped cooldown
        base_url, api_key = await asyncio.to_thread(
            model_connections.provider, store, int(pinned_rev)
        )
        img_scope = model_recovery.binding_scope(image_run_meta, base_url, api_key)
        cooled = await asyncio.to_thread(
            model_recovery.blocked, store, image_run_meta, img_scope, "image_gen"
        )
        if cooled is not None:
            raise _err(
                "image_model_cooldown",
                "The bound Gemini image model connection is temporarily in quota cooldown.",
            )

        # 4. Reserve RunBudget BEFORE touching durable runs.image_calls_reserved
        est_tokens = wire_tokens(trimmed_prompt) + (
            ESTIMATED_TOKENS_PER_SOURCE_IMAGE * len(resolved_sources)
        )
        reserved_est = budget.reserve(est_tokens)
        req_id = uid()
        attempt_dispatched = False
        attempt_settled = False
        try:
            try:
                slot_ok, new_reserved = await _await_fenced_reservation(
                    _reserve_slot_and_trace_request,
                    req_id,
                    reserved_est,
                    release_image_slot=True,
                )
            except _ExpiredRunLeaseError as exc:
                raise FatalRunError("superseded") from exc
            except Problem as exc:
                if exc.code == "superseded":
                    raise FatalRunError("superseded") from exc
                raise

            if not slot_ok:
                budget.settle(
                    reserved_est, None, dispatched=False, retain_estimate=False
                )
                attempt_settled = True
                raise _err(
                    "image_call_limit_reached",
                    f"Reached the per-run image generation limit ({eff_max_calls}).",
                    {
                        "remaining_image_calls": 0,
                        "max_image_calls": eff_max_calls,
                    },
                )

            attempt_dispatched = True
            with budget._lock:
                budget.image_calls_reserved = max(
                    budget.image_calls_reserved, new_reserved
                )

            # Validate model endpoint against SSRF before dispatching Gemini generateContent
            try:
                model_connections.validate_model_base_url(base_url)
            except Problem as url_exc:
                raise _err(
                    "invalid_model_url",
                    "Bound Gemini image model endpoint is not a permitted address.",
                ) from url_exc
            clean_base = base_url.rstrip("/").removesuffix("/v1beta")
            is_keyless = not bool(api_key)
            sdk_transport = _GeminiImageSdkTransport(
                model_connections.wrap_model_transport(http._transport),
                strip_placeholder_auth=is_keyless,
            )
            sdk_http = httpx.AsyncClient(
                transport=sdk_transport,
                timeout=GEMINI_IMAGE_TIMEOUT,
                follow_redirects=False,
                trust_env=False,
            )
            sdk_client = genai.Client(
                vertexai=False,
                api_key=_KEYLESS_SDK_PLACEHOLDER if is_keyless else str(api_key),
                http_options=genai_types.HttpOptions(
                    base_url=clean_base,
                    api_version="v1beta",
                    httpx_async_client=sdk_http,
                    retry_options=genai_types.HttpRetryOptions(attempts=0),
                ),
            )

            sdk_parts: list[genai_types.Part] = [
                genai_types.Part.from_bytes(data=src_bytes, mime_type=src_mime)
                for src_mime, src_bytes in resolved_sources
            ]
            sdk_parts.append(genai_types.Part.from_text(text=trimmed_prompt))
            sdk_contents = [genai_types.Content(role="user", parts=sdk_parts)]

            def _build_config(include_size: bool) -> genai_types.GenerateContentConfig:
                has_img_cfg = norm_ratio is not None or (
                    include_size and norm_size is not None
                )
                img_cfg = (
                    genai_types.ImageConfig(
                        aspect_ratio=norm_ratio,
                        image_size=norm_size if include_size else None,
                    )
                    if has_img_cfg
                    else None
                )
                return genai_types.GenerateContentConfig(
                    response_modalities=["TEXT", "IMAGE"],
                    image_config=img_cfg,
                )

            async def _dispatch_sdk(
                include_size: bool, *, cur_attempt: int
            ) -> genai_types.GenerateContentResponse:
                nonlocal attempt_settled
                try:
                    resp_obj = await sdk_client.aio.models.generate_content(
                        model=pinned_model,
                        contents=sdk_contents,
                        config=_build_config(include_size),
                    )
                    if sdk_transport.first_ok_non_ws_byte is None:
                        raise ValueError("Empty HTTP 200 response body")
                    if sdk_transport.first_ok_non_ws_byte != ord("{"):
                        await asyncio.to_thread(
                            store.trace,
                            image_run_meta,
                            "model_attempt_failed",
                            {
                                "request_id": req_id,
                                "stage": "image_gen",
                                "model": pinned_model,
                                "error": "invalid_json_structure",
                                "attempt": cur_attempt,
                            },
                        )
                        budget.settle(
                            reserved_est, None, dispatched=True, retain_estimate=False
                        )
                        attempt_settled = True
                        raise _err(
                            "invalid_generated_image",
                            "Image model returned an unexpected response structure.",
                        )
                    return resp_obj
                except ValidationError as val_err:
                    is_root_struct = any(not err.get("loc") for err in val_err.errors())
                    await asyncio.to_thread(
                        store.trace,
                        image_run_meta,
                        "model_attempt_failed",
                        {
                            "request_id": req_id,
                            "stage": "image_gen",
                            "model": pinned_model,
                            "error": (
                                "invalid_json_structure"
                                if is_root_struct
                                else "invalid_generated_image"
                            ),
                            "attempt": cur_attempt,
                        },
                    )
                    budget.settle(
                        reserved_est, None, dispatched=True, retain_estimate=False
                    )
                    attempt_settled = True
                    raise _err(
                        "invalid_generated_image",
                        (
                            "Image model returned an unexpected response structure."
                            if is_root_struct
                            else "Generated image failed validation (invalid_generated_image)."
                        ),
                    ) from val_err
                except ValueError as val_exc:
                    await asyncio.to_thread(
                        store.trace,
                        image_run_meta,
                        "model_attempt_failed",
                        {
                            "request_id": req_id,
                            "stage": "image_gen",
                            "model": pinned_model,
                            "error": "invalid_json_response",
                            "attempt": cur_attempt,
                        },
                    )
                    budget.settle(
                        reserved_est, None, dispatched=True, retain_estimate=False
                    )
                    attempt_settled = True
                    raise _err(
                        "invalid_generated_image",
                        "Image model returned a malformed non-JSON payload.",
                    ) from val_exc

            stop_renew = asyncio.Event()

            async def _renew_loop() -> None:
                while not stop_renew.is_set():
                    try:
                        await asyncio.wait_for(stop_renew.wait(), timeout=0.5)
                        return
                    except TimeoutError:
                        pass
                    hook = _pause_renewal_hook
                    if hook is not None and hook(run):
                        continue
                    await asyncio.to_thread(store.renew, run)

            renew_task = asyncio.create_task(_renew_loop())
            sdk_resp: genai_types.GenerateContentResponse | None = None
            attempt_no = 1
            img_endpoints = tuple(
                dict.fromkeys(u for u in (clean_base, base_url) if u)
            )
            img_recovery_events: list[dict[str, Any]] = []
            try:
                try:
                    sdk_resp = await _dispatch_sdk(
                        include_size=True, cur_attempt=1
                    )
                except (genai_errors.APIError, httpx.HTTPStatusError) as exc_1:
                    if norm_size is not None and _is_image_size_400(exc_1):
                        # Targeted one-time imageSize strip retry
                        diag_sz = model_recovery.extract_error_diagnostic(
                            exc_1,
                            received_output=False,
                            endpoint_urls=img_endpoints,
                            override_code="image_size_unsupported",
                            override_class="capability",
                        )
                        img_recovery_events.append(
                            diag_sz.to_retry_entry(
                                attempt=1,
                                model=pinned_model,
                                will_retry=True,
                                recovery_action="downgrade:image_size",
                            )
                        )
                        await asyncio.to_thread(
                            store.trace,
                            image_run_meta,
                            "model_attempt_failed",
                            {
                                "request_id": req_id,
                                "stage": "image_gen",
                                "model": pinned_model,
                                "error": "image_size_unsupported",
                                "attempt": 1,
                                "summary": diag_sz.summary,
                                "recovery_action": "downgrade:image_size",
                            },
                        )
                        budget.settle(
                            reserved_est,
                            None,
                            dispatched=True,
                            retain_estimate=False,
                        )
                        attempt_settled = True

                        if not await asyncio.to_thread(store.renew, run):
                            raise FatalRunError("superseded") from exc_1
                        if (
                            await asyncio.to_thread(
                                model_recovery.blocked,
                                store,
                                image_run_meta,
                                img_scope,
                                "image_gen",
                            )
                            is not None
                        ):
                            raise _err(
                                "image_model_cooldown",
                                "The bound Gemini image model connection entered quota cooldown.",
                            ) from exc_1

                        reserved_est = budget.reserve(est_tokens)
                        attempt_dispatched = False
                        attempt_settled = False
                        req_id = uid()
                        attempt_no = 2
                        try:
                            await _await_fenced_reservation(
                                _record_retry_request,
                                req_id,
                                reserved_est,
                                release_image_slot=False,
                            )
                        except _ExpiredRunLeaseError as exc_2:
                            raise FatalRunError("superseded") from exc_2
                        except Problem as exc_2:
                            if exc_2.code == "superseded":
                                raise FatalRunError("superseded") from exc_2
                            raise
                        attempt_dispatched = True
                        sdk_resp = await _dispatch_sdk(
                            include_size=False, cur_attempt=2
                        )
                    else:
                        raise
            except (genai_errors.APIError, httpx.HTTPError) as provider_exc:
                kind, cls_code, _ = model_recovery.classify(provider_exc, False)
                prov_diag = model_recovery.extract_error_diagnostic(
                    provider_exc,
                    received_output=False,
                    endpoint_urls=img_endpoints,
                )
                await asyncio.to_thread(
                    store.trace,
                    image_run_meta,
                    "model_attempt_failed",
                    {
                        "request_id": req_id,
                        "stage": "image_gen",
                        "model": pinned_model,
                        "error": cls_code,
                        "attempt": attempt_no,
                        "exception_type": prov_diag.exception_type,
                        "summary": prov_diag.summary,
                        **(
                            {"http_status": prov_diag.http_status}
                            if prov_diag.http_status is not None
                            else {}
                        ),
                    },
                )
                budget.settle(
                    reserved_est, None, dispatched=True, retain_estimate=False
                )
                attempt_settled = True

                status_code, _, _ = _extract_error_dict_from_exc(provider_exc)
                if status_code in (402, 429) and not bool(run.get("is_eval")):
                    opened = await asyncio.to_thread(
                        model_recovery.open_cooldown,
                        store,
                        img_scope,
                        provider_exc,
                        run=image_run_meta,
                    )
                    mapped_q = (
                        "image_model_quota_exceeded"
                        if opened is not None
                        else "image_model_rate_limited"
                    )
                    q_diag = model_recovery.extract_error_diagnostic(
                        provider_exc,
                        received_output=False,
                        endpoint_urls=img_endpoints,
                        override_code=mapped_q,
                    )
                    if opened is not None:
                        raise _err(
                            "image_model_quota_exceeded",
                            "Image generation quota is exhausted on the bound Gemini connection.",
                            span_error=q_diag.to_span_error_attr(),
                            error_detail=q_diag.detail,
                            recovery_events=img_recovery_events,
                        ) from provider_exc
                    raise _err(
                        "image_model_rate_limited",
                        "Image generation rate limit reached; retry shortly.",
                        span_error=q_diag.to_span_error_attr(),
                        error_detail=q_diag.detail,
                        recovery_events=img_recovery_events,
                    ) from provider_exc
                if status_code in (401, 403):
                    a_diag = model_recovery.extract_error_diagnostic(
                        provider_exc,
                        received_output=False,
                        endpoint_urls=img_endpoints,
                        override_code="image_model_auth_failed",
                    )
                    raise _err(
                        "image_model_auth_failed",
                        "Image generation authentication failed on the bound Gemini connection.",
                        span_error=a_diag.to_span_error_attr(),
                        error_detail=a_diag.detail,
                        recovery_events=img_recovery_events,
                    ) from provider_exc
                if status_code is not None and 400 <= status_code < 500:
                    r_diag = model_recovery.extract_error_diagnostic(
                        provider_exc,
                        received_output=False,
                        endpoint_urls=img_endpoints,
                        override_code="image_request_rejected",
                    )
                    raise _err(
                        "image_request_rejected",
                        "Image generation request was rejected by the upstream Gemini model.",
                        {"status_code": status_code},
                        span_error=r_diag.to_span_error_attr(),
                        error_detail=r_diag.detail,
                        recovery_events=img_recovery_events,
                    ) from provider_exc
                if kind == "timeout":
                    t_diag = model_recovery.extract_error_diagnostic(
                        provider_exc,
                        received_output=False,
                        endpoint_urls=img_endpoints,
                        override_code="image_model_timeout",
                    )
                    raise _err(
                        "image_model_timeout",
                        "Image generation timed out waiting for the upstream Gemini model.",
                        span_error=t_diag.to_span_error_attr(),
                        error_detail=t_diag.detail,
                        recovery_events=img_recovery_events,
                    ) from provider_exc
                u_diag = model_recovery.extract_error_diagnostic(
                    provider_exc,
                    received_output=False,
                    endpoint_urls=img_endpoints,
                    override_code="image_model_unavailable",
                )
                raise _err(
                    "image_model_unavailable",
                    "Image generation service failed or is temporarily unavailable.",
                    span_error=u_diag.to_span_error_attr(),
                    error_detail=u_diag.detail,
                    recovery_events=img_recovery_events,
                ) from provider_exc
            finally:
                stop_renew.set()
                with contextlib.suppress(BaseException):
                    await renew_task
                await sdk_http.aclose()

            usage_meta: Mapping[str, Any] | None = None
            if sdk_resp is not None and sdk_resp.usage_metadata is not None:
                usage_meta = sdk_resp.usage_metadata.model_dump(
                    by_alias=True, exclude_none=True
                )
            has_usage = isinstance(usage_meta, Mapping) and bool(usage_meta)
            inp: int | None = None
            out: int | None = None
            cached: int | None = None
            if isinstance(usage_meta, Mapping):
                inp, out, cached = model_stream.extract_usage(
                    {"usage": dict(usage_meta)}, "gemini"
                )
            budget.settle(
                reserved_est,
                inp,
                dispatched=True,
                retain_estimate=(inp is None),
            )
            attempt_settled = True

            assert sdk_resp is not None
            if img_recovery_events:
                set_tool_span_diagnostic(recovery_events=img_recovery_events)
            img_bytes, raw_mime, safety_blocked = _extract_sdk_gemini_image(sdk_resp)
            safety_reason = (
                _extract_sdk_gemini_safety_reason(sdk_resp) if safety_blocked else None
            )

            async def _bill_failure_if_needed(err_code: str) -> None:
                if not has_usage:
                    return
                try:
                    await asyncio.to_thread(
                        _record_billed_failed_response,
                        req_id,
                        inp,
                        out,
                        cached,
                        err_code,
                    )
                except Problem as exc:
                    if exc.code == "superseded":
                        raise FatalRunError("superseded") from exc
                    raise

            if safety_blocked or img_bytes is None:
                err_c = (
                    "image_safety_blocked"
                    if safety_blocked
                    else "image_generation_empty"
                )
                await _bill_failure_if_needed(err_c)
                if safety_blocked:
                    safe_summary = (
                        f"Image generation blocked by Gemini safety filter ({safety_reason})."
                        if safety_reason
                        else "Image generation blocked by Gemini safety filters."
                    )
                    raise _err(
                        "image_safety_blocked",
                        "Image generation was blocked by safety filters. Revise the prompt and try again.",
                        span_error={
                            "failure_class": "safety",
                            "error_code": "image_safety_blocked",
                            "exception_type": "SafetyBlocked",
                            "phase": "validation",
                            **(
                                {"finish_reason": safety_reason}
                                if safety_reason
                                else {}
                            ),
                            "summary": safe_summary,
                        },
                        error_detail={
                            "error_code": "image_safety_blocked",
                            "safety_reason": safety_reason or "SAFETY",
                            "model": pinned_model,
                        },
                        recovery_events=img_recovery_events,
                    )
                raise _err(
                    "image_generation_empty",
                    "Image model returned no image output.",
                    span_error={
                        "failure_class": "protocol",
                        "error_code": "image_generation_empty",
                        "exception_type": "EmptyImageResponse",
                        "phase": "validation",
                        "summary": "Upstream Gemini image model returned no inline image bytes.",
                    },
                    error_detail={
                        "error_code": "image_generation_empty",
                        "model": pinned_model,
                    },
                    recovery_events=img_recovery_events,
                )

            clean_mime = (raw_mime or "").split(";", 1)[0].strip().lower()
            if clean_mime == "image/png":
                ext = ".png"
            elif clean_mime in ("image/jpeg", "image/jpg", "image/pjpeg"):
                clean_mime = "image/jpeg"
                ext = ".jpg"
            else:
                await _bill_failure_if_needed("invalid_generated_image")
                raise _err(
                    "invalid_generated_image",
                    "Image model returned an unsupported MIME type (only PNG and JPEG are permitted).",
                )

            if len(img_bytes) > MAX_GENERATED_IMAGE_BYTES:
                await _bill_failure_if_needed("generated_image_too_large")
                raise _err(
                    "generated_image_too_large",
                    "Generated image exceeds the 15 MiB limit.",
                    {"limit_bytes": MAX_GENERATED_IMAGE_BYTES},
                )

            temp_name = f"generated{ext}"
            try:
                verified = await asyncio.to_thread(
                    validate_file_bytes,
                    temp_name,
                    img_bytes,
                    declared_content_type=clean_mime,
                    allowed_suffixes=(".png", ".jpg", ".jpeg"),
                    max_bytes=MAX_GENERATED_IMAGE_BYTES,
                )
            except Problem as val_exc:
                mapped_code = (
                    "generated_image_too_large"
                    if val_exc.code == "upload_too_large"
                    else (
                        "image_dimensions_exceeded"
                        if val_exc.code == "image_dimensions_exceeded"
                        else "invalid_generated_image"
                    )
                )
                await _bill_failure_if_needed(mapped_code)
                raise _err(
                    mapped_code,
                    f"Generated image failed validation ({mapped_code}).",
                ) from val_exc

            active_ref = await get_active_checkpoint_ref()

            def _atomic_commit_image() -> dict[str, Any]:
                try:
                    with store.connection(True) as db:
                        accepted, lease_until = store._lock_and_check_lease(db, run)
                        if not accepted or lease_until is None:
                            raise Problem(409, "superseded")

                        candidate_ids = [
                            str(r["id"])
                            for r in db.execute(
                                "SELECT id FROM runs WHERE budget_owner = %s",
                                (budget_owner,),
                            ).fetchall()
                        ]
                        for extra_rid in (run.get("id"), run.get("resumed_from_run")):
                            if extra_rid and str(extra_rid) not in candidate_ids:
                                candidate_ids.append(str(extra_rid))
                        existing = db.execute(
                            """SELECT result_json
                               FROM tool_effects
                               WHERE run = ANY(%s) AND effect_key = %s
                               ORDER BY (run = %s) DESC, created DESC
                               LIMIT 1""",
                            (candidate_ids, effect_key, str(run["id"])),
                        ).fetchone()
                        if existing is not None and isinstance(
                            existing["result_json"], Mapping
                        ):
                            if active_ref is not None:
                                db.execute(
                                    """UPDATE runs
                                       SET active_checkpoint_ref = %s
                                       WHERE id = %s AND lease = %s AND state = 'running'""",
                                    (jsonb(dict(active_ref)), run["id"], run["lease"]),
                                )
                            if time.time() >= lease_until:
                                raise _ExpiredRunLeaseError
                            return dict(existing["result_json"])

                        file_id = uid()
                        disp_name = f"generated_{file_id[:8]}{verified['suffix']}"
                        now_ts = time.time()
                        db.execute(
                            """INSERT INTO thread_files (
                                   id, ws, creator, task, run, message_seq, role, scope,
                                   digest, display_name, mime_type, suffix, width, height,
                                   page_count, size_bytes, created, expires_at, content
                               ) VALUES (
                                   %s, %s, %s, %s, %s, NULL, 'generated', %s,
                                   %s, %s, %s, %s, %s, %s,
                                   NULL, %s, %s, NULL, %s
                               )""",
                            (
                                file_id,
                                run["ws"],
                                run["author"],
                                run["task"],
                                run["id"],
                                main_gen_scope,
                                verified["digest"],
                                disp_name,
                                verified["mime_type"],
                                verified["suffix"],
                                verified["width"],
                                verified["height"],
                                verified["size_bytes"],
                                now_ts,
                                verified["content"],
                            ),
                        )

                        cur_mc = db.execute(
                            """INSERT INTO model_calls (
                                   id, run, model, input, output, cached_input, price_revision
                               ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                               ON CONFLICT (run, id) DO NOTHING""",
                            (
                                req_id,
                                run["id"],
                                pinned_model,
                                inp,
                                out,
                                cached,
                                pinned_rev,
                            ),
                        )
                        if cur_mc.rowcount:
                            record(
                                db,
                                run["id"],
                                "model_response",
                                {
                                    "model": pinned_model,
                                    "request_id": req_id,
                                    "call_id": req_id,
                                    "stage": "image_gen",
                                    **(
                                        {
                                            "connection_id": image_run_meta[
                                                "connection_id"
                                            ],
                                            "connection_name": image_run_meta[
                                                "connection_name"
                                            ],
                                        }
                                        if image_run_meta.get("connection_id")
                                        else {}
                                    ),
                                    "input": inp,
                                    "output": out,
                                    "cached_input": cached,
                                },
                            )

                        owner_cur = db.execute(
                            "SELECT COALESCE(image_calls_reserved, 0) AS n FROM runs WHERE id = %s",
                            (budget_owner,),
                        ).fetchone()
                        used_total = (
                            int(owner_cur["n"]) if owner_cur is not None else 1
                        )
                        remaining_calls = max(0, eff_max_calls - used_total)
                        virtual_path = (
                            f"{gen_clean}/{main_gen_scope}/{file_id}{verified['suffix']}"
                        )
                        result_payload: dict[str, Any] = {
                            "path": virtual_path,
                            "file_id": file_id,
                            "display_name": disp_name,
                            "mime_type": verified["mime_type"],
                            "suffix": verified["suffix"],
                            "width": verified["width"],
                            "height": verified["height"],
                            "size_bytes": verified["size_bytes"],
                            "digest": verified["digest"],
                            "model": pinned_model,
                            "visual_check_available": visual_check_available,
                            "visual_check_notice": (
                                "Inspect the generated image with read_file before exporting if visual verification is needed."
                                if visual_check_available
                                else "Primary chat model does not accept image input; pixel visual inspection via read_file is unavailable."
                            ),
                            "remaining_image_calls": remaining_calls,
                            "max_image_calls": eff_max_calls,
                        }

                        stored_effect_payload = {
                            **result_payload,
                            "_request_digest": req_digest,
                        }
                        db.execute(
                            """INSERT INTO tool_effects (
                                   run, effect_key, tool, scope, model_turn, call_id,
                                   result_json, wake_at, created
                               ) VALUES (%s, %s, 'generate_image', %s, %s, %s, %s, NULL, %s)""",
                            (
                                run["id"],
                                effect_key,
                                execution_scope,
                                model_id or None,
                                call_id or None,
                                jsonb(stored_effect_payload),
                                now_ts,
                            ),
                        )
                        if active_ref is not None:
                            db.execute(
                                """UPDATE runs
                                   SET active_checkpoint_ref = %s
                                   WHERE id = %s AND lease = %s AND state = 'running'""",
                                (jsonb(dict(active_ref)), run["id"], run["lease"]),
                            )

                        safe_args = sanitize_tool_diagnostic_args(
                            "generate_image", raw_args, framework=True
                        )
                        safe_res = sanitize_tool_diagnostic_result(
                            "generate_image", result_payload, framework=True
                        )
                        if model_id is not None and call_id:
                            inserted = db.execute(
                                """INSERT INTO tool_calls (
                                       run, name, args, result, status, model_turn, call_id,
                                       framework, server_name, remote_name
                                   ) VALUES (%s, 'generate_image', %s, %s, 'completed', %s, %s, TRUE, NULL, NULL)
                                   ON CONFLICT (run, model_turn, call_id)
                                       WHERE model_turn IS NOT NULL AND call_id IS NOT NULL
                                       DO UPDATE SET
                                           args = EXCLUDED.args,
                                           result = EXCLUDED.result,
                                           status = 'completed'
                                   RETURNING seq""",
                                (
                                    run["id"],
                                    jsonb(safe_args),
                                    jsonb(safe_res),
                                    model_id,
                                    call_id,
                                ),
                            ).fetchone()
                        else:
                            inserted = db.execute(
                                """INSERT INTO tool_calls (
                                       run, name, args, result, status, model_turn, call_id,
                                       framework, server_name, remote_name
                                   ) VALUES (%s, 'generate_image', %s, %s, 'completed', %s, %s, TRUE, NULL, NULL)
                                   RETURNING seq""",
                                (
                                    run["id"],
                                    jsonb(safe_args),
                                    jsonb(safe_res),
                                    model_id or None,
                                    call_id or None,
                                ),
                            ).fetchone()
                        assert inserted is not None
                        ev_payload: dict[str, Any] = {
                            "name": "generate_image",
                            "status": "completed",
                            "receipt": int(inserted["seq"]),
                        }
                        if call_id:
                            ev_payload["id"] = call_id
                        if model_id is not None:
                            ev_payload["model_turn"] = model_id
                        record(db, run["id"], "tool_result", ev_payload)

                        b_hook = _before_commit_hook
                        if b_hook is not None:
                            b_hook(db, run)

                        recheck = db.execute(
                            "SELECT state, lease, lease_until FROM runs WHERE id = %s",
                            (run["id"],),
                        ).fetchone()
                        if (
                            recheck is None
                            or recheck["state"] != "running"
                            or recheck["lease"] != run["lease"]
                            or recheck["lease_until"] is None
                            or time.time() >= float(recheck["lease_until"])
                            or time.time() >= lease_until
                        ):
                            raise _ExpiredRunLeaseError

                        return result_payload
                except _ExpiredRunLeaseError as exc:
                    raise Problem(409, "superseded") from exc

            try:
                committed = await asyncio.to_thread(_atomic_commit_image)
            except Problem as exc:
                if exc.code == "superseded":
                    raise FatalRunError("superseded") from exc
                raise _err(exc.code, f"Failed to persist generated image ({exc.code}).") from exc

            set_tool_receipt_meta(already_receipted=True)
            a_hook = _after_commit_hook
            if a_hook is not None:
                a_hook(run, committed)
            return json.dumps(committed, ensure_ascii=False)
        finally:
            if not attempt_settled:
                budget.settle(
                    reserved_est,
                    None,
                    dispatched=attempt_dispatched,
                    retain_estimate=False,
                )

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="generate_image",
            framework=True,
            self_receipted=True,
            fn=invoke_generate_image,
        ),
        name="generate_image",
        description=GENERATE_IMAGE_DESCRIPTION,
        args_schema=GENERATE_IMAGE_SCHEMA,
        infer_schema=False,
        metadata={"read_only": False, "framework": True, "self_receipted": True},
    )
