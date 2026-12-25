"""Quota classification, cross-Worker cooldowns, and retry backoff for model transports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import anthropic
import httpx
import httpx2
import openai
from google.genai import errors as genai_errors

from .model_stream import StreamFailure
from .redaction import scrub_diagnostic_detail, scrub_diagnostic_text
from .store import Row, Store
from .telemetry import emit_otlp_log

MAX_ATTEMPTS = 3
RETRY_SECONDS = 30.0


def _iter_exception_chain(exc: BaseException, max_depth: int = 5) -> Iterator[BaseException]:
    cur: BaseException | None = exc
    seen: set[int] = set()
    depth = 0
    while cur is not None and id(cur) not in seen and depth < max_depth:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__ or cur.__context__
        depth += 1


def extract_http_response(exc: BaseException) -> httpx.Response | httpx2.Response | None:
    for node in _iter_exception_chain(exc):
        if isinstance(node, (httpx.HTTPStatusError, httpx2.HTTPStatusError)):
            return node.response
        resp = getattr(node, "response", None)
        if isinstance(resp, (httpx.Response, httpx2.Response)):
            return resp
    return None


_CAMEL_1_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_2_RE = re.compile(r"([a-z0-9])([A-Z])")
_REASON_SEP_RE = re.compile(r"[^a-z0-9]+")


def _normalize_reason_text(raw: str) -> str:
    split = _CAMEL_2_RE.sub(r"\1 \2", _CAMEL_1_RE.sub(r"\1 \2", raw))
    cleaned = _REASON_SEP_RE.sub(" ", split.lower()).strip()
    return f" {cleaned} " if cleaned else ""


def _extract_status_and_reason(exc: BaseException) -> tuple[int | None, str]:
    response = extract_http_response(exc)
    if response is not None and not response.is_success:
        if 300 <= response.status_code < 400:
            return response.status_code, ""
        try:
            payload = response.json()
            value = payload.get("error", payload) if isinstance(payload, Mapping) else payload
            reason = _normalize_reason_text(str(value))
        except (
            ValueError,
            AttributeError,
            httpx.ResponseNotRead,
            httpx.StreamClosed,
            httpx.StreamConsumed,
            httpx2.ResponseNotRead,
            httpx2.StreamClosed,
            httpx2.StreamConsumed,
        ):
            try:
                raw_txt = response.text
            except (
                AttributeError,
                httpx.ResponseNotRead,
                httpx.StreamClosed,
                httpx.StreamConsumed,
                httpx2.ResponseNotRead,
                httpx2.StreamClosed,
                httpx2.StreamConsumed,
            ):
                raw_txt = str(exc)
            reason = _normalize_reason_text(raw_txt)
        return response.status_code, reason

    for node in _iter_exception_chain(exc):
        if isinstance(node, genai_errors.APIError):
            status_val = node.code if isinstance(node.code, int) else None
            raw_reason = f"{node.status or ''} {node.message or ''} {node.details or ''}"
            return status_val, _normalize_reason_text(raw_reason)
        if isinstance(node, (anthropic.APIStatusError, openai.APIStatusError)):
            raw_body = getattr(node, "body", None) or str(node)
            return int(node.status_code), _normalize_reason_text(str(raw_body))
    return None, ""


def _extract_retry_after_header(exc: BaseException) -> str | None:
    response = extract_http_response(exc)
    if response is not None:
        val = response.headers.get("Retry-After")
        if val:
            return val
    for node in _iter_exception_chain(exc):
        resp_obj = getattr(node, "response", None)
        headers = getattr(resp_obj, "headers", None)
        if isinstance(headers, Mapping):
            for k, v in headers.items():
                if str(k).lower() == "retry-after" and v:
                    return str(v)
    return None


def classify(exc: Exception, received_output: bool) -> tuple[str, str, bool]:
    status, reason = _extract_status_and_reason(exc)
    if status is not None and status >= 300:
        code = f"model_http_{status}"
        if 300 <= status < 400:
            return "content_rejection", code, False
        if status in (401, 403):
            return "authentication", code, False
        if status in (402, 429):
            if status == 402:
                return "quota", "model_quota_credit", False
            for kind, terms in (
                (
                    "credit",
                    (
                        " insufficient quota ",
                        " insufficient balance ",
                        " insufficient credit ",
                        " credit balance ",
                        " out of credit ",
                    ),
                ),
                (
                    "spend",
                    (
                        " spend limit ",
                        " spending limit ",
                        " billing hard limit ",
                        " monthly spend ",
                    ),
                ),
            ):
                if any(term in reason for term in terms):
                    return "quota", f"model_quota_{kind}", False
            if any(
                term in reason
                for term in (" per day ", " daily ", " per month ", " monthly ", " rpd ")
            ):
                return "quota", "model_quota_usage", False
            if any(
                term in reason
                for term in (
                    " per minute ",
                    " per second ",
                    " per hour ",
                    " rpm ",
                    " tpm ",
                    " rps ",
                    " tps ",
                )
            ):
                return "rate_limit", code, not received_output
            if any(
                term in reason
                for term in (
                    " usage limit ",
                    " quota exhausted ",
                    " quota exceeded ",
                    " exceeded your current quota ",
                    " billing ",
                    " free tier ",
                )
            ):
                return "quota", "model_quota_usage", False
            return "rate_limit", code, not received_output
        if 400 <= status < 500 and status != 408:
            return "content_rejection", code, False
        if status == 408:
            return "timeout", code, not received_output
        return "transport", code, not received_output
    if isinstance(exc, StreamFailure):
        code = str(exc)
        if code == "model_content_rejected":
            return "content_rejection", code, False
        kind = (
            "timeout"
            if code in {"model_first_data_timeout", "model_stream_stalled"}
            else "transport"
        )
        return kind, code, exc.retryable if exc.retryable is not None else not received_output
    timeout_types = (
        httpx.TimeoutException,
        httpx2.TimeoutException,
        openai.APITimeoutError,
        anthropic.APITimeoutError,
    )
    if any(isinstance(node, timeout_types) for node in _iter_exception_chain(exc)):
        return "timeout", "model_timeout", not received_output
    return "transport", "model_failed", not received_output


def _retry_after(exc: Exception) -> float:
    delay = 0.0
    value = _extract_retry_after_header(exc)
    if value:
        try:
            delay = float(value)
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                return 0.0
    return delay if math.isfinite(delay) and delay > 0 else 0.0


def retry_delay(exc: Exception, attempt: int) -> float:
    backoff = 0.5 * math.pow(2, attempt - 1)
    minimum = max(backoff, _retry_after(exc))
    return minimum + random.uniform(0.01, backoff / 2)


def binding_scope(run: Row, url: str, key: str | None) -> str:
    """Separate workspaces and immutable connection revisions, including env-only models."""
    revision = run.get("revision")
    ident: object = revision if revision is not None else [url, run["model"], key]
    return hashlib.sha256(json.dumps([run["ws"], ident]).encode()).hexdigest()


def open_cooldown(
    store: Store,
    scope: str,
    exc: Exception,
    *,
    run: Row | None = None,
) -> str | None:
    kind, code, _ = classify(exc, False)
    if kind != "quota":
        return None
    now = time.time()
    until = now + min(86400.0, max(300.0, _retry_after(exc)))
    ws = str(run["ws"]) if run and run.get("ws") else None
    revision = int(run["revision"]) if run and run.get("revision") is not None else None
    conn_id = (
        str(run["connection_id"])
        if run and run.get("connection_id")
        else ("environment" if run is not None else None)
    )
    conn_name = (
        str(run["connection_name"])
        if run and run.get("connection_name")
        else ("Environment default" if run is not None else None)
    )
    model_name = str(run["model"]) if run and run.get("model") else None
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO model_cooldowns (
                   scope, reason, until, ws, revision, connection_id, connection_name, model
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (scope) DO UPDATE
               SET reason = EXCLUDED.reason,
                   until = EXCLUDED.until,
                   ws = COALESCE(EXCLUDED.ws, model_cooldowns.ws),
                   revision = COALESCE(EXCLUDED.revision, model_cooldowns.revision),
                   connection_id = COALESCE(EXCLUDED.connection_id, model_cooldowns.connection_id),
                   connection_name = COALESCE(EXCLUDED.connection_name, model_cooldowns.connection_name),
                   model = COALESCE(EXCLUDED.model, model_cooldowns.model)
               WHERE EXCLUDED.until > model_cooldowns.until""",
            (scope, code, until, ws, revision, conn_id, conn_name, model_name),
        )
    emit_otlp_log(
        event_name="agentos.model.cooldown",
        severity="WARN",
        body={
            "reason": code,
            "until": until,
            "workspace": ws,
            "connection_id": conn_id,
            "connection_name": conn_name,
            "model": model_name,
        },
    )
    return code


def blocked(store: Store, run: Row | None, scope: str, stage: str) -> str | None:
    with store.connection() as db:
        row = db.execute(
            "SELECT reason, until FROM model_cooldowns WHERE scope = %s AND until > %s",
            (scope, time.time()),
        ).fetchone()
    if not row:
        return None
    if run is not None and run.get("id"):
        store.trace(
            run,
            "model_cooldown",
            {"stage": stage, "error": row["reason"], "retry_at": row["until"]},
        )
    return str(row["reason"])


_ALLOWLISTED_DIAGNOSTIC_HEADERS: tuple[str, ...] = (
    "x-request-id",
    "anthropic-request-id",
    "x-goog-request-id",
    "x-amzn-requestid",
    "cf-ray",
)


@dataclass(frozen=True)
class ModelErrorDiagnostic:
    failure_class: str
    error_code: str
    retryable: bool
    exception_type: str
    http_status: int | None
    provider_code: str | None
    provider_type: str | None
    request_id: str | None
    retry_after_seconds: float | None
    phase: str
    finish_reason: str | None
    summary: str
    detail: dict[str, Any] | None

    def to_span_error_attr(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "failure_class": self.failure_class,
            "error_code": self.error_code,
            "exception_type": self.exception_type,
            "phase": self.phase,
            "summary": self.summary,
        }
        if self.http_status is not None:
            out["http_status"] = self.http_status
        if self.provider_code:
            out["provider_code"] = self.provider_code
        if self.provider_type:
            out["provider_type"] = self.provider_type
        if self.request_id:
            out["request_id"] = self.request_id
        if self.retry_after_seconds is not None and self.retry_after_seconds > 0:
            out["retry_after_seconds"] = round(self.retry_after_seconds, 2)
        if self.finish_reason:
            out["finish_reason"] = self.finish_reason
        return out

    def to_retry_entry(
        self,
        *,
        attempt: int,
        model: str,
        will_retry: bool,
        wait_seconds: float = 0.0,
        recovery_action: str | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "attempt": attempt,
            "model": model,
            "failure_class": self.failure_class,
            "error": self.error_code,
            "will_retry": will_retry,
            "exception_type": self.exception_type,
            "phase": self.phase,
            "summary": self.summary,
        }
        if self.http_status is not None:
            entry["http_status"] = self.http_status
        if self.provider_code:
            entry["provider_code"] = self.provider_code
        if self.provider_type:
            entry["provider_type"] = self.provider_type
        if self.request_id:
            entry["request_id"] = self.request_id
        if wait_seconds > 0:
            entry["wait_seconds"] = round(wait_seconds, 3)
        if recovery_action:
            entry["recovery_action"] = recovery_action
        return entry


def _extract_allowlisted_request_id(exc: BaseException) -> str | None:
    response = extract_http_response(exc)
    if response is not None:
        for hdr in _ALLOWLISTED_DIAGNOSTIC_HEADERS:
            val = response.headers.get(hdr)
            if val and val.strip():
                return scrub_diagnostic_text(val.strip(), max_chars=128)
    for node in _iter_exception_chain(exc):
        req_id = getattr(node, "request_id", None)
        if isinstance(req_id, str) and req_id.strip():
            return scrub_diagnostic_text(req_id.strip(), max_chars=128)
        resp_obj = getattr(node, "response", None)
        headers = getattr(resp_obj, "headers", None)
        if isinstance(headers, Mapping):
            lowered = {str(k).lower(): str(v) for k, v in headers.items() if v}
            for hdr in _ALLOWLISTED_DIAGNOSTIC_HEADERS:
                if hdr in lowered and lowered[hdr].strip():
                    return scrub_diagnostic_text(lowered[hdr].strip(), max_chars=128)
    return None


def _parse_structured_provider_payload(
    payload: Mapping[str, Any],
) -> tuple[str | None, str | None, str]:
    err_field = payload.get("error")
    err_map: Mapping[str, Any] = (
        err_field if isinstance(err_field, Mapping) else payload
    )
    raw_type = err_map.get("type") or payload.get("type")
    provider_type = (
        str(raw_type).strip()
        if isinstance(raw_type, str) and str(raw_type).strip() != "error"
        else None
    )
    raw_code = err_map.get("code")
    raw_status = err_map.get("status")
    provider_code: str | None = None
    if isinstance(raw_status, str) and raw_status.strip():
        provider_code = raw_status.strip()
    elif isinstance(raw_code, str) and raw_code.strip():
        provider_code = raw_code.strip()
    elif isinstance(raw_code, int) and provider_type is None:
        provider_code = str(raw_code)

    msg_parts: list[str] = []
    for key in ("message", "detail", "title"):
        val = err_map.get(key)
        if isinstance(val, str) and val.strip():
            msg_parts.append(val.strip())
            break
    if not msg_parts and isinstance(err_field, str) and err_field.strip():
        msg_parts.append(err_field.strip())
    param_val = err_map.get("param")
    if (
        isinstance(param_val, str)
        and param_val.strip()
        and all(param_val.strip() not in p for p in msg_parts)
    ):
        msg_parts.append(f"(param: {param_val.strip()})")

    details = err_map.get("details")
    if isinstance(details, list):
        fv_bits: list[str] = []
        for det in details:
            if not isinstance(det, Mapping):
                continue
            fvs = det.get("fieldViolations")
            if isinstance(fvs, list):
                for fv in fvs[:4]:
                    if not isinstance(fv, Mapping):
                        continue
                    f_name = str(fv.get("field") or "").strip()
                    f_desc = str(fv.get("description") or "").strip()
                    if f_name and f_desc:
                        fv_bits.append(f"{f_name}: {f_desc}")
                    elif f_name or f_desc:
                        fv_bits.append(f_name or f_desc)
        if fv_bits:
            msg_parts.append("; ".join(fv_bits))
    return provider_type, provider_code, " ".join(msg_parts).strip()


def extract_error_diagnostic(
    exc: BaseException,
    *,
    received_output: bool = False,
    phase_hint: str | None = None,
    endpoint_urls: Sequence[str] = (),
    finish_reason: str | None = None,
    override_code: str | None = None,
    override_class: str | None = None,
) -> ModelErrorDiagnostic:
    """Extract a redacted, bounded `ModelErrorDiagnostic` without changing `classify()` rules."""
    if isinstance(exc, Exception):
        base_class, base_code, retryable = classify(exc, received_output)
        retry_after_val = _retry_after(exc)
    elif isinstance(exc, asyncio.CancelledError):
        base_class, base_code, retryable = "transport", "cancelled", False
        retry_after_val = 0.0
    else:
        base_class, base_code, retryable = "transport", "model_failed", False
        retry_after_val = 0.0

    failure_class = override_class or base_class
    error_code = override_code or base_code

    chain = list(_iter_exception_chain(exc))
    primary_exc: BaseException = exc
    if isinstance(exc, StreamFailure) and len(chain) >= 2:
        primary_exc = chain[1]
    exception_type = primary_exc.__class__.__name__

    http_status: int | None = None
    provider_type: str | None = None
    provider_code: str | None = None
    raw_summary = ""
    raw_detail: Any = None

    response = extract_http_response(exc)
    if response is not None and not response.is_success:
        http_status = int(response.status_code)
        if not (300 <= http_status < 400):
            try:
                parsed = response.json()
                raw_detail = parsed
                if isinstance(parsed, Mapping):
                    provider_type, provider_code, raw_summary = (
                        _parse_structured_provider_payload(parsed)
                    )
                else:
                    raw_summary = str(parsed)
            except (
                ValueError,
                UnicodeDecodeError,
                AttributeError,
                httpx.HTTPError,
                httpx2.HTTPError,
            ):
                try:
                    txt = response.text
                except (
                    UnicodeDecodeError,
                    AttributeError,
                    httpx.HTTPError,
                    httpx2.HTTPError,
                ):
                    txt = ""
                raw_summary = txt
                if txt.strip():
                    raw_detail = {"response_text": txt}

    if http_status is None or not raw_summary:
        for node in chain:
            if isinstance(node, genai_errors.APIError):
                if http_status is None and isinstance(node.code, int):
                    http_status = node.code
                if isinstance(node.details, Mapping):
                    if raw_detail is None:
                        raw_detail = dict(node.details)
                    pt, pc, ps = _parse_structured_provider_payload(node.details)
                    provider_type = provider_type or pt
                    provider_code = provider_code or pc
                    if not raw_summary and ps:
                        raw_summary = ps
                if not provider_code and isinstance(node.status, str) and node.status.strip():
                    provider_code = node.status.strip()
                if not raw_summary and node.message:
                    raw_summary = str(node.message)
                break
            if isinstance(node, (anthropic.APIStatusError, openai.APIStatusError)):
                if http_status is None:
                    http_status = int(node.status_code)
                body = getattr(node, "body", None)
                if isinstance(body, Mapping):
                    if raw_detail is None:
                        raw_detail = dict(body)
                    pt, pc, ps = _parse_structured_provider_payload(body)
                    provider_type = provider_type or pt
                    provider_code = provider_code or pc
                    if not raw_summary and ps:
                        raw_summary = ps
                elif body is not None and not raw_summary:
                    raw_summary = str(body)
                if not raw_summary:
                    raw_summary = str(node)
                break

    if not raw_summary:
        pieces: list[str] = []
        for node in chain:
            msg = str(node).strip()
            if msg and msg not in pieces:
                pieces.append(msg)
        raw_summary = " — ".join(pieces) if pieces else exception_type

    connect_types = (
        httpx.ConnectError,
        httpx2.ConnectError,
        httpx.ConnectTimeout,
        httpx2.ConnectTimeout,
    )
    stream_protocol_types = (
        httpx.RemoteProtocolError,
        httpx2.RemoteProtocolError,
        httpx.DecodingError,
        httpx2.DecodingError,
    )
    if phase_hint:
        phase = phase_hint
    elif any(isinstance(n, connect_types) for n in chain):
        phase = "connect"
    elif (
        received_output
        or error_code in {"model_stream_stalled", "model_stream_interrupted"}
        or (http_status is None and any(isinstance(n, stream_protocol_types) for n in chain))
    ):
        phase = "mid_stream"
    else:
        phase = "first_byte"

    req_id = _extract_allowlisted_request_id(exc)
    clean_summary = scrub_diagnostic_text(
        raw_summary, endpoint_urls=endpoint_urls, max_chars=512
    )
    if not clean_summary:
        clean_summary = (
            f"HTTP {http_status} ({error_code})"
            if http_status is not None
            else f"{exception_type} ({error_code})"
        )
    if raw_detail is None:
        raw_detail = {
            "exception_type": exception_type,
            "error_code": error_code,
            "failure_class": failure_class,
            "phase": phase,
            "message": clean_summary,
            **({"http_status": http_status} if http_status is not None else {}),
            **({"provider_code": provider_code} if provider_code else {}),
            **({"provider_type": provider_type} if provider_type else {}),
            **({"request_id": req_id} if req_id else {}),
        }
    clean_detail = scrub_diagnostic_detail(
        raw_detail, endpoint_urls=endpoint_urls, max_bytes=4096
    )

    return ModelErrorDiagnostic(
        failure_class=failure_class,
        error_code=error_code,
        retryable=retryable,
        exception_type=exception_type,
        http_status=http_status,
        provider_code=(
            scrub_diagnostic_text(provider_code, endpoint_urls=endpoint_urls, max_chars=120)
            if provider_code
            else None
        ),
        provider_type=(
            scrub_diagnostic_text(provider_type, endpoint_urls=endpoint_urls, max_chars=120)
            if provider_type
            else None
        ),
        request_id=req_id,
        retry_after_seconds=retry_after_val if retry_after_val > 0 else None,
        phase=phase,
        finish_reason=(
            scrub_diagnostic_text(finish_reason, endpoint_urls=endpoint_urls, max_chars=80)
            if finish_reason
            else None
        ),
        summary=clean_summary,
        detail=clean_detail,
    )
