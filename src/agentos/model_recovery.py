"""Quota classification, cross-Worker cooldowns, and retry backoff for model transports."""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import time
from collections.abc import Iterator, Mapping
from email.utils import parsedate_to_datetime

import anthropic
import httpx
import httpx2
import openai
from google.genai import errors as genai_errors

from .model_stream import StreamFailure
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
