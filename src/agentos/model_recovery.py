"""Retry decisions for OpenAI-compatible model transports."""

import math
import random
import time
from email.utils import parsedate_to_datetime

import httpx

from .model_stream import StreamFailure

MAX_ATTEMPTS = 3
RETRY_SECONDS = 30.0


def classify(exc: Exception, received_output: bool) -> tuple[str, str, bool]:
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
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
                reason = ""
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
        return kind, code, not received_output
    if isinstance(exc, httpx.TimeoutException):
        return "timeout", "model_timeout", not received_output
    return "transport", "model_transport_failed", not received_output


def retry_delay(exc: Exception, attempt: int) -> float:
    backoff = 0.5 * math.pow(2, attempt - 1)
    delay = backoff
    if isinstance(exc, httpx.HTTPStatusError) and (
        value := exc.response.headers.get("Retry-After")
    ):
        try:
            delay = float(value)
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                delay = backoff
    minimum = max(backoff, delay) if math.isfinite(delay) else backoff
    return minimum + random.uniform(0.01, backoff / 2)
