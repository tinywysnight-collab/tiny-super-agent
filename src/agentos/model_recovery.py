"""Quota classification, cross-Worker cooldowns, and retry backoff for model transports."""

import hashlib
import json
import math
import random
import time
from email.utils import parsedate_to_datetime

import httpx
import openai

from .model_stream import StreamFailure
from .store import Row, Store
from .telemetry import emit_otlp_log

MAX_ATTEMPTS = 3
RETRY_SECONDS = 30.0


def extract_http_response(exc: BaseException) -> httpx.Response | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response
    resp = getattr(exc, "response", None)
    if isinstance(resp, httpx.Response):
        return resp
    cause = exc.__cause__
    if cause is not None:
        if isinstance(cause, httpx.HTTPStatusError):
            return cause.response
        c_resp = getattr(cause, "response", None)
        if isinstance(c_resp, httpx.Response):
            return c_resp
    return None


def classify(exc: Exception, received_output: bool) -> tuple[str, str, bool]:
    response = extract_http_response(exc)
    if response is not None and response.status_code >= 400:
        status = response.status_code
        code = f"model_http_{status}"
        if status in (401, 403):
            return "authentication", code, False
        if status in (402, 429):
            if status == 402:
                return "quota", "model_quota_credit", False
            try:
                value = response.json().get("error", {})
                reason = str(value).lower().replace("_", " ").replace("-", " ")
            except (ValueError, AttributeError):
                reason = response.text.lower().replace("_", " ").replace("-", " ")
            for kind, terms in (
                (
                    "credit",
                    (
                        "insufficient quota",
                        "insufficient balance",
                        "insufficient credit",
                        "credit balance",
                        "out of credit",
                    ),
                ),
                ("spend", ("spend limit", "spending limit", "billing hard limit")),
            ):
                if any(term in reason for term in terms):
                    return "quota", f"model_quota_{kind}", False
            short_window = any(
                term in reason for term in ("per minute", "per second", "per hour", "rate limit")
            )
            if not short_window and any(
                term in reason for term in ("usage limit", "quota exhausted", "quota exceeded")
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
    if isinstance(exc, (httpx.TimeoutException, openai.APITimeoutError)) or isinstance(
        exc.__cause__, (httpx.TimeoutException, openai.APITimeoutError)
    ):
        return "timeout", "model_timeout", not received_output
    return "transport", "model_failed", not received_output


def _retry_after(exc: Exception) -> float:
    delay = 0.0
    response = extract_http_response(exc)
    if response is not None and (value := response.headers.get("Retry-After")):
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


def blocked(store: Store, run: Row, scope: str, stage: str) -> str | None:
    with store.connection() as db:
        row = db.execute(
            "SELECT reason, until FROM model_cooldowns WHERE scope = %s AND until > %s",
            (scope, time.time()),
        ).fetchone()
    if not row:
        return None
    store.trace(
        run,
        "model_cooldown",
        {"stage": stage, "error": row["reason"], "retry_at": row["until"]},
    )
    return str(row["reason"])
