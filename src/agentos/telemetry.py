"""OpenTelemetry GenAI span context, payload truncation, schema-encrypted NOTIFY frames, and OTLP JSONL export."""

from __future__ import annotations

import asyncio
import contextvars
import fcntl
import hashlib
import json
import logging
import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.fernet import Fernet, InvalidToken
from opentelemetry.attributes import BoundedAttributes
from opentelemetry.sdk.resources import Resource

from .general_tools import (
    MCP_RESOURCE_TOOL_NAMES,
    SYSTEM_TOOL_DEFINITIONS,
    sanitize_tool_diagnostic_args,
    sanitize_tool_diagnostic_result,
)
from .redaction import StreamRedactor, redact_text, redact_value, slice_utf8_frames
from .watchdog import (
    SLOW_CALL_THRESHOLD_SECONDS,
    InvocationWatchdog,
    MonotonicClock,
    OperationFact,
    RunWatchdogCollector,
    parse_worker_watchdog_mode,
)

if TYPE_CHECKING:
    from .store import Row, Store

LOG = logging.getLogger(__name__)

MAX_PAYLOAD_CHARS = 16_384
DEFAULT_OTEL_LOG_MAX_BYTES = 104_857_600  # 100 MiB
DEFAULT_OTEL_LOG_BACKUPS = 3
SERVICE_VERSION = "0.1.0"

_SEVERITY_MAP: dict[str, tuple[int, str]] = {
    "DEBUG": (5, "DEBUG"),
    "INFO": (9, "INFO"),
    "WARN": (13, "WARN"),
    "WARNING": (13, "WARN"),
    "ERROR": (17, "ERROR"),
}


@dataclass(frozen=True)
class SpanContext:
    trace_id: str
    span_id: str
    run_id: str
    task_id: str
    ws: str
    attempt: int
    lease: str
    stage_scope: str


_ACTIVE_SPAN_CTX: contextvars.ContextVar[SpanContext | None] = contextvars.ContextVar(
    "agentos_active_span_ctx",
    default=None,
)


def current_span_context() -> SpanContext | None:
    return _ACTIVE_SPAN_CTX.get()


@contextmanager
def bind_span_context(ctx: SpanContext | None) -> Iterator[SpanContext | None]:
    token = _ACTIVE_SPAN_CTX.set(ctx)
    try:
        yield ctx
    finally:
        _ACTIVE_SPAN_CTX.reset(token)


_ACTIVE_TOOL_SPAN_DIAG: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "agentos_active_tool_span_diag",
    default=None,
)


@contextmanager
def bind_tool_span_diagnostic() -> Iterator[dict[str, Any]]:
    box: dict[str, Any] = {}
    token = _ACTIVE_TOOL_SPAN_DIAG.set(box)
    try:
        yield box
    finally:
        _ACTIVE_TOOL_SPAN_DIAG.reset(token)


def set_tool_span_diagnostic(
    *,
    span_error: Mapping[str, Any] | None = None,
    error_detail: Mapping[str, Any] | None = None,
    recovery_events: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    box = _ACTIVE_TOOL_SPAN_DIAG.get()
    if box is None:
        return
    if span_error is not None:
        box["span_error"] = dict(span_error)
    if error_detail is not None:
        box["error_detail"] = dict(error_detail)
    if recovery_events:
        box["recovery_events"] = [dict(item) for item in recovery_events]


def run_trace_id(run_id: str) -> str:
    """Derive a stable deterministic 32-hex W3C traceId for a Run across retries and takeovers."""
    digest = hashlib.sha256(f"agentos-trace:{run_id}".encode()).hexdigest()[:32]
    return digest if digest != "0" * 32 else "1" + ("0" * 31)


def root_run_span_id(run_id: str, lease: str) -> str:
    """Derive a deterministic 16-hex W3C spanId for one Run lease's root invoke_agent span."""
    digest = hashlib.sha256(f"run-root:{run_id}:{lease}".encode()).hexdigest()[:16]
    return digest if digest != "0" * 16 else "1" + ("0" * 15)


def new_span_id() -> str:
    """Generate a random non-zero 16-hex W3C spanId."""
    while True:
        val = secrets.token_hex(8)
        if val != "0" * 16:
            return val


def live_notify_channel(schema: str) -> str:
    """Derive the PostgreSQL LISTEN/NOTIFY channel identifier for a dedicated schema."""
    return "agentos_live_" + hashlib.sha256(schema.encode("utf-8")).hexdigest()[:16]


def encrypt_live_frame(fernet_key: bytes, payload: Mapping[str, Any]) -> str:
    """Encrypt and authenticate a compact live trace notification frame for `pg_notify`."""
    raw = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Fernet(fernet_key).encrypt(raw).decode("ascii")


def decrypt_live_frame(
    fernet_key: bytes,
    expected_schema: str,
    token_str: str,
) -> dict[str, Any] | None:
    """Authenticate, decrypt, and verify schema binding of a `pg_notify` payload."""
    if not token_str:
        return None
    try:
        raw = Fernet(fernet_key).decrypt(token_str.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(parsed, dict) or parsed.get("schema") != expected_schema:
        return None
    return parsed


def truncate_redacted_text(
    text: str | None,
    *,
    limit: int = MAX_PAYLOAD_CHARS,
) -> tuple[str | None, bool]:
    """Redact credentials first, then cap UTF-8 string length to `limit` characters."""
    if text is None:
        return None, False
    scrubbed = redact_text(text)
    if len(scrubbed) <= limit:
        return scrubbed, False
    return scrubbed[:limit], True


def truncate_redacted_json(
    value: Any,
    *,
    limit: int = MAX_PAYLOAD_CHARS,
) -> tuple[Any, bool]:
    """Redact credentials recursively first, then cap serialized JSON representation to `limit` chars."""
    if value is None:
        return None, False
    scrubbed = redact_value(value)
    serialized = json.dumps(scrubbed, ensure_ascii=False, default=str)
    if len(serialized) <= limit:
        return scrubbed, False
    return {"_preview": serialized[:limit], "_truncated": True}, True


def _sanitize_delta_content_blocks(blocks: Sequence[Any]) -> list[Any]:
    out: list[Any] = []
    for block in blocks:
        if not isinstance(block, Mapping):
            out.append(block)
            continue
        btype = block.get("type")
        if btype == "image_url":
            out.append({"type": "image_url", "omitted_media": True})
        elif btype == "file":
            f_obj = block.get("file")
            fname = f_obj.get("filename") if isinstance(f_obj, Mapping) else None
            out.append({"type": "file", "filename": fname, "omitted_media": True})
        elif btype in ("image", "input_image", "document"):
            out.append({"type": str(btype), "omitted_media": True})
        else:
            cleaned_b = dict(block)
            for k, v in list(cleaned_b.items()):
                if isinstance(v, str) and v.startswith("data:") and ";base64," in v[:128]:
                    cleaned_b[k] = f"<data_uri[{len(v)} chars]>"
            out.append(cleaned_b)
    return out


def _sanitize_openai_delta_messages(
    all_messages: Sequence[Mapping[str, Any]],
    start: int,
) -> list[dict[str, Any]]:
    call_id_to_tool: dict[str, str] = {}
    for msg in all_messages:
        raw_tcs = msg.get("tool_calls")
        if isinstance(raw_tcs, Sequence) and not isinstance(raw_tcs, (str, bytes)):
            for tc in raw_tcs:
                if not isinstance(tc, Mapping):
                    continue
                cid = tc.get("id")
                fn = tc.get("function")
                fname = fn.get("name") if isinstance(fn, Mapping) else tc.get("name")
                if isinstance(cid, str) and cid and isinstance(fname, str) and fname:
                    call_id_to_tool[cid] = fname

    sanitized_slice: list[dict[str, Any]] = []
    for raw_msg in all_messages[start:]:
        entry = dict(raw_msg)
        role = entry.get("role")
        content = entry.get("content")
        if isinstance(content, list):
            entry["content"] = _sanitize_delta_content_blocks(content)
        elif isinstance(content, str) and content.startswith("data:") and ";base64," in content[:128]:
            entry["content"] = f"<data_uri[{len(content)} chars]>"

        raw_tcs = entry.get("tool_calls")
        if isinstance(raw_tcs, list):
            clean_tcs: list[dict[str, Any]] = []
            for tc in raw_tcs:
                if not isinstance(tc, Mapping):
                    continue
                tc_copy = dict(tc)
                fn = tc_copy.get("function")
                if isinstance(fn, Mapping):
                    fn_copy = dict(fn)
                    fn_name = str(fn_copy.get("name") or "")
                    raw_args = fn_copy.get("arguments")
                    parsed_args: Any = raw_args
                    if isinstance(raw_args, str):
                        try:
                            parsed_args = json.loads(raw_args)
                        except ValueError:
                            parsed_args = {}
                    is_fw = fn_name in SYSTEM_TOOL_DEFINITIONS or fn_name in MCP_RESOURCE_TOOL_NAMES
                    safe_args = sanitize_tool_diagnostic_args(
                        fn_name,
                        parsed_args if isinstance(parsed_args, Mapping) else {},
                        framework=is_fw,
                    )
                    fn_copy["arguments"] = json.dumps(safe_args, ensure_ascii=False)
                    tc_copy["function"] = fn_copy
                clean_tcs.append(tc_copy)
            entry["tool_calls"] = clean_tcs

        if role == "tool":
            tc_id = entry.get("tool_call_id")
            tool_name = (
                call_id_to_tool.get(tc_id)
                if isinstance(tc_id, str) and tc_id in call_id_to_tool
                else (str(entry["name"]) if isinstance(entry.get("name"), str) else None)
            )
            if tool_name:
                is_fw_res = (
                    tool_name in SYSTEM_TOOL_DEFINITIONS or tool_name in MCP_RESOURCE_TOOL_NAMES
                )
                safe_res = sanitize_tool_diagnostic_result(
                    tool_name, entry.get("content"), framework=is_fw_res
                )
                entry["content"] = (
                    safe_res
                    if isinstance(safe_res, str)
                    else json.dumps(safe_res, ensure_ascii=False, default=str)
                )

        sanitized_slice.append(entry)
    return sanitized_slice


def compute_input_delta(
    messages: Sequence[Mapping[str, Any]],
    prev_count: int,
    *,
    limit: int = MAX_PAYLOAD_CHARS,
) -> tuple[int, list[dict[str, Any]], bool]:
    """Extract only newly appended turn messages since `prev_count`, redacted and capped at `limit` serialized chars."""
    total = len(messages)
    start = prev_count if 0 <= prev_count <= total else 0
    raw_slice = _sanitize_openai_delta_messages(messages, start)
    scrubbed_list = redact_value(raw_slice)
    assert isinstance(scrubbed_list, list)
    if not scrubbed_list:
        return total, [], False
    if len(json.dumps(scrubbed_list, ensure_ascii=False, default=str)) <= limit:
        return total, scrubbed_list, False

    truncated = False
    # Reserve JSON list/envelope headroom so `json.dumps(bounded)` never exceeds `limit`
    # when persisted through `Store.record_trace_span` (`truncate_redacted_json`).
    remaining = max(0, limit - 96)
    bounded: list[dict[str, Any]] = []
    for item in scrubbed_list:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        content = entry.get("content")
        if isinstance(content, str):
            shell_len = len(
                json.dumps({**entry, "content": "", "_truncated": True}, ensure_ascii=False, default=str)
            ) + 4
            budget = max(0, remaining - shell_len)
            if len(content) > budget:
                entry["content"] = content[:budget]
                entry["_truncated"] = True
                truncated = True
            ser_entry = json.dumps(entry, ensure_ascii=False, default=str)
            while len(ser_entry) > remaining and isinstance(entry.get("content"), str) and entry["content"]:
                excess = max(1, len(ser_entry) - remaining)
                entry["content"] = entry["content"][:-excess]
                entry["_truncated"] = True
                truncated = True
                ser_entry = json.dumps(entry, ensure_ascii=False, default=str)
            remaining = max(0, remaining - len(ser_entry) - 2)
        else:
            ser = json.dumps(entry, ensure_ascii=False, default=str)
            if len(ser) > remaining:
                role_val = str(entry.get("role") or "unknown")
                shell_len = len(
                    json.dumps(
                        {"role": role_val, "_preview": "", "_truncated": True},
                        ensure_ascii=False,
                    )
                ) + 4
                prev_budget = max(0, remaining - shell_len)
                entry = {
                    "role": role_val,
                    "_preview": ser[:prev_budget],
                    "_truncated": True,
                }
                ser_entry = json.dumps(entry, ensure_ascii=False, default=str)
                while len(ser_entry) > remaining and entry["_preview"]:
                    excess = max(1, len(ser_entry) - remaining)
                    entry["_preview"] = entry["_preview"][:-excess]
                    ser_entry = json.dumps(entry, ensure_ascii=False, default=str)
                truncated = True
            else:
                ser_entry = ser
            remaining = max(0, remaining - len(ser_entry) - 2)
        bounded.append(entry)
        if remaining <= 32 and len(bounded) < len(scrubbed_list):
            truncated = True
            break

    while bounded and len(json.dumps(bounded, ensure_ascii=False, default=str)) > limit:
        truncated = True
        last = bounded[-1]
        if isinstance(last.get("content"), str) and len(last["content"]) > 64:
            over = max(32, len(json.dumps(bounded, ensure_ascii=False, default=str)) - limit)
            last["content"] = last["content"][:-over]
            last["_truncated"] = True
        elif isinstance(last.get("_preview"), str) and len(last["_preview"]) > 64:
            over = max(32, len(json.dumps(bounded, ensure_ascii=False, default=str)) - limit)
            last["_preview"] = last["_preview"][:-over]
            last["_truncated"] = True
        elif len(bounded) > 1:
            bounded.pop()
        else:
            break
    return total, bounded, truncated


def extract_virtual_fs_attributes(
    tool_name: str,
    args: Mapping[str, Any],
    result_text: str | None,
) -> dict[str, Any]:
    """Extract sanitized virtual-filesystem diagnostic attributes without altering business receipts."""
    attrs: dict[str, Any] = {}
    raw_path = args.get("file_path" if tool_name == "read_file" else "path")
    if isinstance(raw_path, str):
        attrs["agentos.vfs.path"] = redact_text(raw_path)[:512]
    if isinstance(args.get("pattern"), str):
        attrs["agentos.vfs.pattern"] = redact_text(str(args["pattern"]))[:512]
    if isinstance(args.get("glob"), str):
        attrs["agentos.vfs.glob"] = redact_text(str(args["glob"]))[:256]
    for int_key in ("offset", "limit"):
        val = args.get(int_key)
        if type(val) is int:
            attrs[f"agentos.vfs.{int_key}"] = val
    if result_text is not None:
        stripped = result_text.strip()
        lowered = stripped.lower()
        empty = (
            stripped == ""
            or stripped in ("[]", "{}")
            or lowered.startswith(("no matches found", "no files found"))
            or (
                lowered.startswith("virtual path '")
                and "is not mounted in this thread's virtual filesystem" in lowered
            )
        )
        attrs["agentos.vfs.empty_result"] = empty
        attrs["agentos.vfs.result_lines"] = 0 if not stripped else (stripped.count("\n") + 1)
    return attrs


def _to_otlp_any_value(val: Any) -> dict[str, Any]:
    if isinstance(val, bool):
        return {"boolValue": val}
    if type(val) is int:
        return {"intValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    if isinstance(val, str):
        return {"stringValue": val}
    if isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray)):
        return {"arrayValue": {"values": [_to_otlp_any_value(v) for v in val]}}
    if isinstance(val, Mapping):
        return {
            "kvlistValue": {
                "values": [
                    {"key": str(k), "value": _to_otlp_any_value(v)}
                    for k, v in val.items()
                    if v is not None
                ]
            }
        }
    return {"stringValue": str(val)}


def _normalize_sdk_attributes(attrs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not attrs:
        return []
    scrubbed = redact_value(dict(attrs))
    if not isinstance(scrubbed, Mapping):
        return []
    sdk_ready: dict[str, Any] = {}
    complex_extras: dict[str, Any] = {}
    for raw_k, val in scrubbed.items():
        if val is None:
            continue
        key = str(raw_k)
        if isinstance(val, (bool, int, float, str)):
            sdk_ready[key] = val
        elif (
            isinstance(val, Sequence)
            and not isinstance(val, (str, bytes, bytearray))
            and all(isinstance(x, (bool, int, float, str)) for x in val)
        ):
            sdk_ready[key] = list(val)
        else:
            complex_extras[key] = val
    bounded = BoundedAttributes(attributes=sdk_ready, immutable=False)
    out = [{"key": str(k), "value": _to_otlp_any_value(v)} for k, v in bounded.items()]
    for k, v in complex_extras.items():
        out.append({"key": k, "value": _to_otlp_any_value(v)})
    return out


_RESOURCE_CACHE_LOCK = threading.Lock()
_CACHED_OTEL_RESOURCE: tuple[int, str, list[dict[str, Any]]] | None = None
_JSONL_HANDLER_LOCK = threading.Lock()
_JSONL_HANDLERS: dict[str, tuple[int, int, _FaultSafeJsonlRotatingHandler]] = {}
_MAX_CACHED_JSONL_HANDLERS = 32


class _FaultSafeJsonlRotatingHandler(RotatingFileHandler):
    """`RotatingFileHandler` that swallows filesystem faults so telemetry never aborts a Run."""

    def handleError(self, record: logging.LogRecord) -> None:
        LOG.debug("OTLP JSONL export skipped due to filesystem error on %s", self.baseFilename)


def _resource_attributes() -> list[dict[str, Any]]:
    global _CACHED_OTEL_RESOURCE
    pid = os.getpid()
    env_sig = f"{os.getenv('OTEL_SERVICE_NAME', '')}|{os.getenv('OTEL_RESOURCE_ATTRIBUTES', '')}"
    with _RESOURCE_CACHE_LOCK:
        if (
            _CACHED_OTEL_RESOURCE is not None
            and _CACHED_OTEL_RESOURCE[0] == pid
            and _CACHED_OTEL_RESOURCE[1] == env_sig
        ):
            return _CACHED_OTEL_RESOURCE[2]
        res = Resource.create(
            {
                "service.name": "agentos",
                "service.version": SERVICE_VERSION,
                "host.name": socket.gethostname(),
                "process.pid": pid,
            }
        )
        encoded = [
            {"key": str(k), "value": _to_otlp_any_value(redact_value(v))}
            for k, v in res.attributes.items()
        ]
        _CACHED_OTEL_RESOURCE = (pid, env_sig, encoded)
        return encoded


def _append_rotated_jsonl(filename: str, record_obj: dict[str, Any]) -> None:
    raw_dir = os.getenv("AGENTOS_OTEL_LOG_DIR", "").strip()
    if not raw_dir:
        return
    try:
        max_bytes = max(
            512,
            int(os.getenv("AGENTOS_OTEL_LOG_MAX_BYTES", str(DEFAULT_OTEL_LOG_MAX_BYTES))),
        )
    except ValueError:
        max_bytes = DEFAULT_OTEL_LOG_MAX_BYTES
    try:
        backups = max(
            0,
            int(os.getenv("AGENTOS_OTEL_LOG_BACKUPS", str(DEFAULT_OTEL_LOG_BACKUPS))),
        )
    except ValueError:
        backups = DEFAULT_OTEL_LOG_BACKUPS

    line = json.dumps(record_obj, ensure_ascii=False, separators=(",", ":"))
    with _JSONL_HANDLER_LOCK:
        try:
            log_dir = Path(raw_dir)
            log_dir.mkdir(parents=True, exist_ok=True)
            target = (log_dir / filename).resolve()
            cache_key = str(target)
            cached_entry = _JSONL_HANDLERS.get(cache_key)
            if (
                cached_entry is not None
                and cached_entry[0] == max_bytes
                and cached_entry[1] == backups
                and (cached_entry[2].stream is None or target.exists())
            ):
                handler = cached_entry[2]
            else:
                if cached_entry is not None:
                    cached_entry[2].close()
                    _JSONL_HANDLERS.pop(cache_key, None)
                if len(_JSONL_HANDLERS) >= _MAX_CACHED_JSONL_HANDLERS:
                    oldest_key, oldest_val = next(iter(_JSONL_HANDLERS.items()))
                    oldest_val[2].close()
                    _JSONL_HANDLERS.pop(oldest_key, None)
                handler = _FaultSafeJsonlRotatingHandler(
                    cache_key,
                    mode="a",
                    maxBytes=max_bytes,
                    backupCount=backups,
                    encoding="utf-8",
                    delay=True,
                )
                handler.setFormatter(logging.Formatter("%(message)s"))
                _JSONL_HANDLERS[cache_key] = (max_bytes, backups, handler)

            lock_path = target.with_name(f".{target.name}.lock")
            with lock_path.open("a", encoding="utf-8") as lock_fp:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
                try:
                    rec = logging.LogRecord(
                        name="agentos.otlp",
                        level=logging.INFO,
                        pathname="",
                        lineno=0,
                        msg=line,
                        args=(),
                        exc_info=None,
                    )
                    handler.emit(rec)
                    if handler.stream is not None:
                        handler.stream.flush()
                finally:
                    fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        except OSError as exc:
            LOG.debug("OTLP JSONL export skipped due to filesystem error: %s", exc)


def emit_otlp_span(
    *,
    trace_id: str,
    span_id: str,
    parent_span_id: str | None,
    name: str,
    started_at: float,
    ended_at: float,
    status: str,
    error_code: str | None = None,
    kind: int = 1,
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Append one redacted OTLP JSON `resourceSpans` line to `<AGENTOS_OTEL_LOG_DIR>/traces.jsonl`."""
    if not os.getenv("AGENTOS_OTEL_LOG_DIR", "").strip():
        return
    status_code = 1 if status == "ok" else (2 if status == "error" else 0)
    status_msg = redact_text(error_code) if error_code else status
    start_ns = str(max(0, round(started_at * 1_000_000_000)))
    end_ns = str(max(int(start_ns), round(ended_at * 1_000_000_000)))
    payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": _resource_attributes()},
                "scopeSpans": [
                    {
                        "scope": {"name": "agentos.telemetry", "version": SERVICE_VERSION},
                        "spans": [
                            {
                                "traceId": trace_id,
                                "spanId": span_id,
                                "parentSpanId": parent_span_id or "",
                                "name": redact_text(name),
                                "kind": kind,
                                "startTimeUnixNano": start_ns,
                                "endTimeUnixNano": end_ns,
                                "attributes": _normalize_sdk_attributes(attributes),
                                "status": {"code": status_code, "message": status_msg},
                            }
                        ],
                    }
                ],
            }
        ]
    }
    _append_rotated_jsonl("traces.jsonl", payload)


def emit_otlp_log(
    *,
    event_name: str,
    severity: str = "INFO",
    body: Any = "",
    attributes: Mapping[str, Any] | None = None,
    trace_id: str | None = None,
    span_id: str | None = None,
    timestamp: float | None = None,
) -> None:
    """Append one redacted OTLP JSON `resourceLogs` line to `<AGENTOS_OTEL_LOG_DIR>/logs.jsonl`."""
    if not os.getenv("AGENTOS_OTEL_LOG_DIR", "").strip():
        return
    ts = timestamp if timestamp is not None else time.time()
    ts_ns = str(max(0, round(ts * 1_000_000_000)))
    sev_num, sev_text = _SEVERITY_MAP.get(severity.upper(), (9, "INFO"))
    scrubbed_body = redact_value(body)
    payload = {
        "resourceLogs": [
            {
                "resource": {"attributes": _resource_attributes()},
                "scopeLogs": [
                    {
                        "scope": {"name": "agentos.telemetry", "version": SERVICE_VERSION},
                        "logRecords": [
                            {
                                "timeUnixNano": ts_ns,
                                "observedTimeUnixNano": ts_ns,
                                "severityNumber": sev_num,
                                "severityText": sev_text,
                                "eventName": redact_text(event_name),
                                "body": _to_otlp_any_value(scrubbed_body),
                                "attributes": _normalize_sdk_attributes(attributes),
                                "traceId": trace_id or "",
                                "spanId": span_id or "",
                            }
                        ],
                    }
                ],
            }
        ]
    }
    _append_rotated_jsonl("logs.jsonl", payload)


LIVE_THROTTLE_SECONDS = 0.06
LIVE_FRAME_MAX_BYTES = 3200


@dataclass
class RunTelemetry:
    """Run-scoped span registry, incremental prompt counter, and live `pg_notify` sequence emitter."""

    store: Store
    run: Row
    trace_id: str
    root_span_id: str
    attempt: int
    lease: str
    watchdog: RunWatchdogCollector | None = None
    slow_call_seconds: float = SLOW_CALL_THRESHOLD_SECONDS
    slow_call_clock: MonotonicClock | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _seq: int = 0
    _turn_spans: dict[str, str] = field(default_factory=dict)
    _prior_counts: dict[str, int] = field(default_factory=dict)
    _turn_facts: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    _settled_ops: dict[tuple[str, str], tuple[int, OperationFact]] = field(
        default_factory=dict, repr=False
    )
    _scope_misses: dict[tuple[str, str], tuple[str, str | None, str | None]] = field(
        default_factory=dict, repr=False
    )
    _staged_notices: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    _live_queue: list[dict[str, Any]] = field(default_factory=list, repr=False)
    _drain_task: asyncio.Task[None] | None = field(default=None, repr=False)

    @classmethod
    def from_run(cls, store: Store, run: Row) -> RunTelemetry:
        run_id = str(run["id"])
        lease = str(run.get("lease") or "unleased")
        tid = str(run.get("trace_id") or run_trace_id(run_id))
        rsid = str(run.get("root_span_id") or root_run_span_id(run_id, lease))
        attempt = max(1, int(run.get("attempts") or 1))
        worker_mode = parse_worker_watchdog_mode()
        collector = RunWatchdogCollector(
            run_id=run_id,
            worker_mode=worker_mode,
            main_effective_mode=worker_mode,
        )
        return cls(
            store=store,
            run=run,
            trace_id=tid,
            root_span_id=rsid,
            attempt=attempt,
            lease=lease,
            watchdog=collector,
        )

    def root_context(self) -> SpanContext:
        return SpanContext(
            trace_id=self.trace_id,
            span_id=self.root_span_id,
            run_id=str(self.run["id"]),
            task_id=str(self.run["task"]),
            ws=str(self.run.get("ws") or "workspace"),
            attempt=self.attempt,
            lease=self.lease,
            stage_scope="agent",
        )

    def next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def register_turn_span(self, message_id: str, span_id: str) -> None:
        if message_id:
            with self._lock:
                self._turn_spans[message_id] = span_id

    def turn_span_for_message(self, message_id: str | None) -> str | None:
        if not message_id:
            return None
        with self._lock:
            return self._turn_spans.get(message_id)

    def get_prior_message_count(self, stage_scope: str) -> int:
        with self._lock:
            return self._prior_counts.get(stage_scope, 0)

    def set_prior_message_count(self, stage_scope: str, count: int) -> None:
        with self._lock:
            self._prior_counts[stage_scope] = max(0, count)

    def get_active_invocation(
        self,
        *,
        invocation_id: str | None = None,
        stage: str = "agent",
        effective_mode: Any = None,
        is_child: bool = False,
        suggested_alternatives: Sequence[str] = (),
    ) -> InvocationWatchdog | None:
        if self.watchdog is None:
            return None
        inv_id = invocation_id or self.root_span_id
        eff_mode = effective_mode or self.watchdog.main_effective_mode
        return self.watchdog.get_or_create_invocation(
            inv_id,
            stage=stage,
            effective_mode=eff_mode,
            is_child=is_child,
            suggested_alternatives=suggested_alternatives,
        )

    def register_turn_fact(
        self,
        *,
        message_id: str,
        chat_span_id: str,
        invocation_id: str,
        stage: str,
        input_tokens: int | None,
        declared_call_ids: Sequence[str],
    ) -> None:
        if not message_id:
            return
        with self._lock:
            self._turn_facts[message_id] = {
                "chat_span_id": chat_span_id,
                "invocation_id": invocation_id,
                "stage": stage,
                "input_tokens": input_tokens,
                "declared_call_ids": tuple(declared_call_ids),
            }

    def get_turn_fact(self, message_id: str | None) -> dict[str, Any] | None:
        if not message_id:
            return None
        with self._lock:
            item = self._turn_facts.get(message_id)
            return dict(item) if item is not None else None

    def record_scope_miss(
        self,
        message_id: str,
        call_id: str,
        unavailable_root: str,
        action: str | None,
        corrected_content: str | None = None,
    ) -> None:
        with self._lock:
            self._scope_misses[(message_id, call_id)] = (
                unavailable_root,
                action,
                corrected_content,
            )

    def pop_scope_miss(
        self,
        message_id: str | None,
        call_id: str | None,
    ) -> tuple[str, str | None, str | None] | None:
        if not message_id or not call_id:
            return None
        with self._lock:
            return self._scope_misses.pop((message_id, call_id), None)

    def record_settled_op(
        self,
        *,
        message_id: str,
        call_id: str,
        call_order: int,
        op: OperationFact,
    ) -> None:
        if not message_id or not call_id:
            return
        with self._lock:
            key = (message_id, call_id)
            if key not in self._settled_ops:
                self._settled_ops[key] = (call_order, op)

    def get_settled_ops(self, message_id: str) -> list[OperationFact]:
        with self._lock:
            items = [
                val
                for (m_id, _c_id), val in self._settled_ops.items()
                if m_id == message_id
            ]
        items.sort(key=lambda pair: pair[0])
        return [op for _ord, op in items]

    def stage_prompt_notice(
        self,
        invocation_id: str,
        pending: Mapping[str, Any] | None,
    ) -> None:
        with self._lock:
            if pending is None:
                self._staged_notices.pop(invocation_id, None)
            else:
                self._staged_notices[invocation_id] = dict(pending)

    def peek_prompt_notice(self, invocation_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._staged_notices.get(invocation_id)
            return dict(item) if item is not None else None

    def consume_prompt_notice(self, invocation_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._staged_notices.pop(invocation_id, None)
            return dict(item) if item is not None else None

    async def emit_watchdog_event(
        self,
        *,
        parent_span_id: str | None,
        stage: str,
        reason: str,
        disposition: str,
        decision_id: str,
        episode_id: str = "",
        effective_mode: str | None = None,
        action: str | None = None,
        proposed_action: str | None = None,
        outcome: str | None = None,
        reasons: Sequence[str] = (),
        observed_value: int | None = None,
        threshold: int | None = None,
        turn_index: int | None = None,
        evidence_span_ids: Sequence[str] = (),
        extra_attributes: Mapping[str, Any] | None = None,
        timestamp: float | None = None,
    ) -> None:
        if self.watchdog is None:
            return
        ts = timestamp if timestamp is not None else time.time()
        wd_span_id = new_span_id()
        eff_mode = effective_mode or self.watchdog.main_effective_mode
        attrs: dict[str, Any] = {
            "gen_ai.operation.name": "watchdog",
            "agentos.watchdog.policy_version": self.watchdog.policy_version,
            "agentos.watchdog.worker_mode": self.watchdog.worker_mode,
            "agentos.watchdog.mode": eff_mode,
            "agentos.watchdog.decision_id": decision_id,
            "agentos.watchdog.episode_id": episode_id or None,
            "agentos.watchdog.disposition": disposition,
            "agentos.watchdog.reason": reason,
            "agentos.watchdog.reasons": list(reasons) if reasons else [reason],
            "agentos.watchdog.action": action,
            "agentos.watchdog.proposed_action": proposed_action,
            "agentos.watchdog.outcome": outcome,
            "agentos.watchdog.observed_value": observed_value,
            "agentos.watchdog.threshold": threshold,
            "agentos.watchdog.turn_index": turn_index,
            "agentos.watchdog.evidence_span_ids": [str(x) for x in evidence_span_ids if x],
        }
        if extra_attributes:
            attrs.update(extra_attributes)
        label = action or outcome or proposed_action or reason
        await asyncio.to_thread(
            self.store.record_trace_span,
            self.run,
            span_id=wd_span_id,
            parent_span_id=parent_span_id or self.root_span_id,
            operation="watchdog",
            stage=stage,
            name=f"watchdog {label} ({reason})",
            status="ok",
            started_at=ts,
            ended_at=ts,
            duration_ms=0,
            attributes=attrs,
        )
        await asyncio.to_thread(
            self.store.update_watchdog_summary,
            self.run,
            self.watchdog.summary(),
        )
        live_kind = (
            "watchdog_observation" if disposition == "observed" else "watchdog_decision"
        )
        self.schedule_live(
            live_kind,
            span_id=wd_span_id,
            parent_span_id=parent_span_id or self.root_span_id,
            stage=stage,
            decision_id=decision_id,
            reason=reason,
            disposition=disposition,
            action=action,
            outcome=outcome,
            watchdog_summary=self.watchdog.summary(),
        )
        await self.flush_live()

    def _build_live_frame(self, kind: str, **fields: Any) -> dict[str, Any]:
        return {
            "kind": kind,
            "ws": str(self.run.get("ws") or "workspace"),
            "task": str(self.run["task"]),
            "thread_id": str(self.run.get("thread_id") or ""),
            "run": str(self.run["id"]),
            "agent_id": self.run.get("agent_id"),
            "agent_name": self.run.get("agent_name"),
            "handle": self.run.get("agent_handle"),
            "trace_id": self.trace_id,
            "attempt": self.attempt,
            "lease": self.lease,
            "seq": self.next_seq(),
            "ts": time.time(),
            **fields,
        }

    def emit_live(self, kind: str, **fields: Any) -> None:
        if bool(self.run.get("is_eval")):
            return
        frame = self._build_live_frame(kind, **fields)
        self.store.notify_live_trace(frame)

    def schedule_live(self, kind: str, **fields: Any) -> None:
        """Stamp `seq` synchronously and dispatch via a single per-Run FIFO sender task."""
        if bool(self.run.get("is_eval")):
            return
        frame = self._build_live_frame(kind, **fields)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.store.notify_live_trace(frame)
            return
        self._live_queue.append(frame)
        if self._drain_task is None or self._drain_task.done():
            self._drain_task = loop.create_task(self._drain_live_queue())

    async def _drain_live_queue(self) -> None:
        while self._live_queue:
            frame = self._live_queue.pop(0)
            try:
                await asyncio.to_thread(self.store.notify_live_trace, frame)
            except Exception as exc:  # noqa: BLE001
                LOG.debug("Live trace frame notify failed: %s", exc)

    async def flush_live(self) -> None:
        while self._drain_task is not None and not self._drain_task.done():
            task = self._drain_task
            await asyncio.gather(task, return_exceptions=True)
            if self._live_queue and (self._drain_task is None or self._drain_task.done()):
                loop = asyncio.get_running_loop()
                self._drain_task = loop.create_task(self._drain_live_queue())


class TurnLiveBuffer:
    """Throttled (`150ms`), lookahead-redacted, UTF-8 sliced live streaming emitter for one model turn."""

    def __init__(
        self,
        telemetry: RunTelemetry,
        *,
        span_id: str,
        parent_span_id: str | None,
        stage: str,
        model: str,
    ) -> None:
        self.telemetry = telemetry
        self.span_id = span_id
        self.parent_span_id = parent_span_id
        self.stage = stage
        self.model = model
        self._redactors: dict[str, StreamRedactor] = {
            "reasoning_content": StreamRedactor(),
            "content": StreamRedactor(),
        }
        self._buffers: dict[str, str] = {"reasoning_content": "", "content": ""}
        self._last_flush = time.monotonic()

    def _schedule_emit(self, kind: str, **fields: Any) -> None:
        self.telemetry.schedule_live(kind, **fields)

    def start(self) -> None:
        self._schedule_emit(
            "turn_start",
            span_id=self.span_id,
            parent_span_id=self.parent_span_id,
            stage=self.stage,
            model=self.model,
        )

    def _flush_channel(self, field_name: str) -> None:
        buf = self._buffers[field_name]
        if not buf:
            return
        self._buffers[field_name] = ""
        kind = "reasoning_delta" if field_name == "reasoning_content" else "content_delta"
        for chunk in slice_utf8_frames(buf, max_bytes=LIVE_FRAME_MAX_BYTES):
            self._schedule_emit(
                kind,
                span_id=self.span_id,
                parent_span_id=self.parent_span_id,
                stage=self.stage,
                delta=chunk,
            )

    def on_delta(self, field_name: str, piece: str) -> None:
        if field_name not in self._redactors or not piece:
            return
        safe_piece = self._redactors[field_name].push(piece)
        if not safe_piece:
            return
        self._buffers[field_name] += safe_piece
        now_mono = time.monotonic()
        byte_len = len(self._buffers[field_name].encode("utf-8"))
        if (now_mono - self._last_flush >= LIVE_THROTTLE_SECONDS) or (
            byte_len >= LIVE_FRAME_MAX_BYTES
        ):
            for ch in ("reasoning_content", "content"):
                self._flush_channel(ch)
            self._last_flush = now_mono

    async def finish_and_drain(self, *, status: str = "ok") -> None:
        for ch in ("reasoning_content", "content"):
            tail = self._redactors[ch].finish()
            if tail:
                self._buffers[ch] += tail
            self._flush_channel(ch)
        self._schedule_emit(
            "turn_end",
            span_id=self.span_id,
            parent_span_id=self.parent_span_id,
            stage=self.stage,
            status=status,
        )
        await self.telemetry.flush_live()

    async def retry_and_drain(
        self,
        *,
        error_code: str,
        retry_entry: Mapping[str, Any],
    ) -> None:
        for ch in ("reasoning_content", "content"):
            tail = self._redactors[ch].abort()
            if tail:
                self._buffers[ch] += tail
            self._flush_channel(ch)
        self._schedule_emit(
            "turn_end",
            span_id=self.span_id,
            parent_span_id=self.parent_span_id,
            stage=self.stage,
            model=self.model,
            status="error",
            will_retry=True,
            error_code=redact_text(error_code)[:120],
            retry=redact_value(dict(retry_entry)),
        )
        await self.telemetry.flush_live()

    async def abort_and_drain(
        self,
        *,
        error_code: str,
        error_diagnostic: Mapping[str, Any] | None = None,
    ) -> None:
        for ch in ("reasoning_content", "content"):
            tail = self._redactors[ch].abort()
            if tail:
                self._buffers[ch] += tail
            self._flush_channel(ch)
        self._schedule_emit(
            "turn_end",
            span_id=self.span_id,
            parent_span_id=self.parent_span_id,
            stage=self.stage,
            status="error",
            error_code=redact_text(error_code)[:120],
            **(
                {"error_diagnostic": redact_value(dict(error_diagnostic))}
                if error_diagnostic
                else {}
            ),
        )
        await self.telemetry.flush_live()
