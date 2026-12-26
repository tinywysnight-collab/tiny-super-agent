"""Native Gemini Decisions API (`client.aio.decisions.create`) adapter with zero-output metering and graceful fallback."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
from google import genai
from google.genai import types as genai_types

from . import model_connections, model_recovery
from .execution_log import record
from .store import Problem, Row, Store, uid
from .telemetry import RunTelemetry, new_span_id, root_run_span_id

if TYPE_CHECKING:
    from .deep_model import RunBudget

LOG = logging.getLogger(__name__)

DEFAULT_DECISION_TIMEOUT_SECONDS = 4.0
MAX_DECISION_RESPONSE_BYTES = 256 * 1024  # 256 KiB
_MAX_INT4 = 2_147_483_647
_KEYLESS_DECISION_PLACEHOLDER = "agentos-keyless-decision-placeholder"


@dataclass(frozen=True)
class ChoiceResult:
    choice: str
    confidence: float
    probabilities: dict[str, float]


@dataclass(frozen=True)
class NoulResult:
    noul: float
    confidence: float


@dataclass(frozen=True)
class ScoreResult:
    score: float
    confidence: float
    probabilities: dict[str, float]


@dataclass(frozen=True)
class DecisionBatchResult:
    model: str
    revision: int
    connection_id: str
    connection_name: str
    input_tokens: int
    cached_tokens: int
    choices: dict[str, ChoiceResult]
    nouls: dict[str, NoulResult]
    scores: dict[str, ScoreResult]


def _clamp_unit_float(raw: Any, default: float = 0.0) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val):
        return default
    return min(1.0, max(0.0, val))


def _finite_float(raw: Any, default: float = 0.0) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) else default


def _clamp_int4(raw: Any, default: int = 0) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return min(_MAX_INT4, max(0, val))


class _BoundedDecisionStream(httpx.AsyncByteStream):
    """Stream wrapper enforcing a hard 256 KiB cap on HTTP 200 decision payloads."""

    def __init__(self, inner: httpx.AsyncByteStream, max_bytes: int = MAX_DECISION_RESPONSE_BYTES) -> None:
        self._inner = inner
        self._max_bytes = max_bytes

    async def __aiter__(self) -> AsyncIterator[bytes]:
        seen = 0
        try:
            async for chunk in self._inner:
                seen += len(chunk)
                if seen > self._max_bytes:
                    raise ValueError("decision_response_too_large")
                yield chunk
        finally:
            await self._inner.aclose()

    async def aclose(self) -> None:
        await self._inner.aclose()


class _DecisionSdkTransport(httpx.AsyncBaseTransport):
    """Route `google.genai` async decision calls over the pinned workspace transport without redirects or unbounded bodies."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        *,
        strip_placeholder_auth: bool = False,
        max_response_bytes: int = MAX_DECISION_RESPONSE_BYTES,
    ) -> None:
        self._inner = inner
        self._strip_placeholder_auth = strip_placeholder_auth
        self._max_response_bytes = max_response_bytes

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        stripped_headers = {b"accept-encoding"}
        if self._strip_placeholder_auth:
            stripped_headers.update({b"x-goog-api-key", b"authorization"})
        clean_headers = [
            (k, v)
            for k, v in request.headers.raw
            if k.lower() not in stripped_headers
        ]
        clean_headers.append((b"accept-encoding", b"identity"))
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
            await response.aclose()
            closed = httpx.Response(
                status_code=redir_status,
                content=b"",
                request=request,
            )
            raise httpx.HTTPStatusError(
                "Redirects are not allowed",
                request=request,
                response=closed,
            )
        raw_ce = response.headers.get("content-encoding")
        if raw_ce is not None:
            encodings = [part.strip().lower() for part in raw_ce.split(",") if part.strip()]
            if any(enc != "identity" for enc in encodings):
                await response.aclose()
                raise ValueError("compressed_response_not_permitted")
        raw_cl = response.headers.get("content-length")
        if raw_cl is not None:
            with contextlib.suppress(ValueError):
                if int(raw_cl) > self._max_response_bytes:
                    await response.aclose()
                    raise ValueError("decision_response_too_large")
        assert isinstance(response.stream, httpx.AsyncByteStream)
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers.raw,
            stream=_BoundedDecisionStream(response.stream, self._max_response_bytes),
            extensions=response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        return None


def _resolve_workspace_decision_target(store: Store, ws: str) -> tuple[Row, str | None] | None:
    with store.connection() as db:
        cfg = model_connections.resolve_decision(db, ws)
    if cfg is None:
        return None
    try:
        base_url, api_key = model_connections.provider(store, int(cfg["revision"]))
    except Problem:
        return None
    return {**cfg, "base_url": base_url}, api_key


def _record_decision_call_sync(
    store: Store,
    *,
    run: Row,
    call_id: str,
    cfg: Mapping[str, Any],
    purpose: str,
    input_tokens: int,
    cached_tokens: int,
) -> None:
    rev = int(cfg["revision"])
    model_name = str(cfg["model"])
    with store.connection(True) as db:
        accepted, _lease_until = store._lock_and_check_lease(db, run)
        if not accepted:
            return
        db.execute(
            """INSERT INTO run_model_requests (run, model, count)
               VALUES (%s, %s, 1)
               ON CONFLICT (run, model) DO UPDATE
               SET count = run_model_requests.count + 1""",
            (run["id"], model_name),
        )
        record(
            db,
            run["id"],
            "model_request",
            {
                "request_id": call_id,
                "stage": "decision",
                "purpose": purpose,
                "model": model_name,
                "connection_id": cfg["connection_id"],
                "connection_name": cfg["connection_name"],
                "estimated_input": input_tokens,
            },
        )
        cur = db.execute(
            """INSERT INTO model_calls (
                   id, run, model, input, output, cached_input, price_revision
               ) VALUES (%s, %s, %s, %s, 0, %s, %s)
               ON CONFLICT (run, id) DO NOTHING""",
            (call_id, run["id"], model_name, input_tokens, cached_tokens, rev),
        )
        if cur.rowcount:
            record(
                db,
                run["id"],
                "model_response",
                {
                    "request_id": call_id,
                    "call_id": call_id,
                    "stage": "decision",
                    "purpose": purpose,
                    "model": model_name,
                    "connection_id": cfg["connection_id"],
                    "connection_name": cfg["connection_name"],
                    "input": input_tokens,
                    "output": 0,
                    "cached_input": cached_tokens,
                },
            )


async def evaluate_workspace_decisions(
    store: Store,
    http: httpx.AsyncClient,
    *,
    ws: str,
    input_text: str,
    questions: Mapping[str, Mapping[str, Any]],
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
    parent_span_id: str | None = None,
    purpose: str = "decision",
    timeout_seconds: float = DEFAULT_DECISION_TIMEOUT_SECONDS,
) -> DecisionBatchResult | None:
    """Evaluate a structured batch of `choice`, `noul`, and `score` questions, returning `None` on any unavailability."""
    if not questions or not input_text.strip():
        return None
    resolved = await asyncio.to_thread(_resolve_workspace_decision_target, store, ws)
    if resolved is None:
        return None
    cfg, api_key = resolved
    try:
        clean_model = model_connections.validate_gemini_model_name(str(cfg["model"]))
        rev = int(cfg["revision"])
    except Exception:  # noqa: BLE001
        return None

    scope_key = f"decision:{ws}:{rev}:{clean_model}"
    meta_run: Row = {
        **(dict(run) if run is not None else {"ws": ws}),
        "ws": ws,
        "model": clean_model,
        "revision": rev,
        "connection_id": cfg["connection_id"],
        "connection_name": cfg["connection_name"],
    }
    trace_run = meta_run if (run is not None and run.get("id")) else None
    blocked = await asyncio.to_thread(
        model_recovery.blocked, store, trace_run, scope_key, "decision"
    )
    if blocked is not None:
        return None

    questions_bytes = len(
        json.dumps(questions, ensure_ascii=False, default=str).encode("utf-8")
    )
    est_input = min(
        _MAX_INT4,
        max(1, (len(input_text.encode("utf-8")) + questions_bytes) // 4),
    )
    eff_timeout = max(0.5, float(timeout_seconds))
    reserved_est: int | None = None
    if budget is not None and run is not None and run.get("id"):
        rem_calls, rem_tokens, rem_secs = budget.snapshot()
        if rem_calls < 1 or rem_tokens < est_input or rem_secs <= 0.5:
            return None
        try:
            reserved_est = budget.reserve(est_input)
        except Exception:  # noqa: BLE001
            return None
        eff_timeout = min(eff_timeout, max(0.5, rem_secs))

    eff_parent_span = (
        parent_span_id
        or (telemetry.root_span_id if telemetry is not None else None)
        or (
            root_run_span_id(str(run["id"]), str(run["lease"]))
            if run is not None and run.get("id") and run.get("lease")
            else None
        )
    )

    is_keyless = not bool(api_key)
    clean_base = str(cfg["base_url"]).rstrip("/").removesuffix("/v1beta")
    sdk_transport = _DecisionSdkTransport(
        model_connections.wrap_model_transport(http._transport),
        strip_placeholder_auth=is_keyless,
    )
    sdk_http = httpx.AsyncClient(
        transport=sdk_transport,
        timeout=httpx.Timeout(eff_timeout),
        follow_redirects=False,
        trust_env=False,
    )
    started_wall = time.time()
    started_mono = time.monotonic()
    call_id = uid()
    try:
        sdk_client = genai.Client(
            vertexai=False,
            api_key=_KEYLESS_DECISION_PLACEHOLDER if is_keyless else str(api_key),
            http_options=genai_types.HttpOptions(
                base_url=clean_base,
                api_version="v1beta",
                httpx_async_client=sdk_http,
                retry_options=genai_types.HttpRetryOptions(attempts=0),
            ),
        )
        decisions_api: Any = sdk_client.aio.decisions
        if hasattr(decisions_api, "sdk_configuration"):
            decisions_api.sdk_configuration.retry_config = None
        async with asyncio.timeout(eff_timeout):
            resp: Any = await decisions_api.create(
                model=f"models/{clean_model}",
                input=input_text,
                questions={str(k): dict(v) for k, v in questions.items()},
                timeout=eff_timeout,
            )

        ended_wall = time.time()
        dur_ms = max(0, round((time.monotonic() - started_mono) * 1000))
        usage_obj = getattr(resp, "usage", None)
        in_tok = _clamp_int4(getattr(usage_obj, "total_input_tokens", None) or 0)
        if in_tok <= 0:
            in_tok = est_input
        cached_tok = min(
            in_tok, _clamp_int4(getattr(usage_obj, "total_cached_tokens", None) or 0)
        )

        choices_out: dict[str, ChoiceResult] = {}
        nouls_out: dict[str, NoulResult] = {}
        scores_out: dict[str, ScoreResult] = {}
        raw_answers = getattr(resp, "answers", None)
        if not isinstance(raw_answers, Mapping):
            raise TypeError("decision_invalid_answers")
        for q_key, ans in raw_answers.items():
            a_type = getattr(ans, "type", None) or (
                ans.get("type") if isinstance(ans, Mapping) else None
            )
            if a_type == "choice":
                c_val = str(
                    getattr(ans, "choice", None)
                    if not isinstance(ans, Mapping)
                    else ans.get("choice") or ""
                )
                conf = _clamp_unit_float(
                    getattr(ans, "confidence", 0.0)
                    if not isinstance(ans, Mapping)
                    else ans.get("confidence", 0.0)
                )
                probs_raw = (
                    getattr(ans, "probabilities", None)
                    if not isinstance(ans, Mapping)
                    else ans.get("probabilities")
                )
                probs = (
                    {
                        str(pk): _clamp_unit_float(pv)
                        for pk, pv in probs_raw.items()
                    }
                    if isinstance(probs_raw, Mapping)
                    else {}
                )
                choices_out[str(q_key)] = ChoiceResult(
                    choice=c_val, confidence=conf, probabilities=probs
                )
            elif a_type == "noul":
                n_val = _clamp_unit_float(
                    getattr(ans, "noul", 0.0)
                    if not isinstance(ans, Mapping)
                    else ans.get("noul", 0.0)
                )
                conf = _clamp_unit_float(
                    getattr(ans, "confidence", 0.0)
                    if not isinstance(ans, Mapping)
                    else ans.get("confidence", 0.0)
                )
                nouls_out[str(q_key)] = NoulResult(noul=n_val, confidence=conf)
            elif a_type == "score":
                s_val = _finite_float(
                    getattr(ans, "score", 0.0)
                    if not isinstance(ans, Mapping)
                    else ans.get("score", 0.0)
                )
                conf = _clamp_unit_float(
                    getattr(ans, "confidence", 0.0)
                    if not isinstance(ans, Mapping)
                    else ans.get("confidence", 0.0)
                )
                probs_raw = (
                    getattr(ans, "probabilities", None)
                    if not isinstance(ans, Mapping)
                    else ans.get("probabilities")
                )
                probs = (
                    {
                        str(pk): _clamp_unit_float(pv)
                        for pk, pv in probs_raw.items()
                    }
                    if isinstance(probs_raw, Mapping)
                    else {}
                )
                scores_out[str(q_key)] = ScoreResult(
                    score=s_val, confidence=conf, probabilities=probs
                )
    except Exception as exc:  # noqa: BLE001 - decision failures are strictly non-fatal
        if budget is not None and reserved_est is not None:
            budget.settle(reserved_est, None, dispatched=False)
        ended_wall = time.time()
        dur_ms = max(0, round((time.monotonic() - started_mono) * 1000))
        status_code: int | None = None
        http_resp = model_recovery.extract_http_response(exc)
        raw_sc = getattr(exc, "status_code", None)
        raw_code = getattr(exc, "code", None)
        if http_resp is not None:
            status_code = http_resp.status_code
        elif isinstance(raw_sc, int):
            status_code = raw_sc
        elif isinstance(raw_code, int):
            status_code = raw_code
        if status_code in (402, 429):
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    model_recovery.open_cooldown, store, scope_key, exc, run=meta_run
                )
        if run is not None and run.get("id"):
            err_label = (
                "decision_timeout"
                if isinstance(exc, (TimeoutError, httpx.TimeoutException))
                else "decision_response_too_large"
                if str(exc) == "decision_response_too_large"
                else f"decision_http_{status_code}"
                if status_code is not None
                else "decision_unavailable"
            )
            diag = model_recovery.extract_error_diagnostic(
                exc,
                received_output=False,
                endpoint_urls=(clean_base, str(cfg["base_url"])),
                override_code=err_label,
            )
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    store.trace,
                    meta_run,
                    "model_attempt_failed",
                    {
                        "request_id": call_id,
                        "stage": "decision",
                        "purpose": purpose,
                        "model": clean_model,
                        "error": err_label,
                        "exception_type": diag.exception_type,
                        "summary": diag.summary,
                        **({"http_status": diag.http_status} if diag.http_status is not None else {}),
                        **({"provider_code": diag.provider_code} if diag.provider_code else {}),
                        "non_fatal": True,
                    },
                )
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    store.record_trace_span,
                    run,
                    span_id=new_span_id(),
                    parent_span_id=eff_parent_span,
                    operation="decision",
                    stage="decision",
                    name=f"decision {purpose} ({clean_model})",
                    status="error",
                    error_code=err_label,
                    started_at=started_wall,
                    ended_at=ended_wall,
                    duration_ms=dur_ms,
                    attributes={
                        "gen_ai.operation.name": "decision",
                        "gen_ai.request.model": clean_model,
                        "agentos.decision.purpose": purpose,
                        "agentos.decision.question_count": len(questions),
                        "agentos.decision.fallback": True,
                        "error.type": diag.exception_type,
                        **(
                            {"http.response.status_code": diag.http_status}
                            if diag.http_status is not None
                            else {}
                        ),
                        "agentos.error": diag.to_span_error_attr(),
                    },
                    payload={"error_detail": diag.detail},
                )
        LOG.debug("Decision evaluation (%s) unavailable, falling back: %s", purpose, type(exc).__name__)
        return None
    finally:
        await sdk_http.aclose()

    if budget is not None and reserved_est is not None:
        budget.settle(reserved_est, in_tok, dispatched=True)

    if run is not None and run.get("id"):
        with contextlib.suppress(Exception):
            await asyncio.to_thread(
                _record_decision_call_sync,
                store,
                run=run,
                call_id=call_id,
                cfg=cfg,
                purpose=purpose,
                input_tokens=in_tok,
                cached_tokens=cached_tok,
            )
        with contextlib.suppress(Exception):
            await asyncio.to_thread(
                store.record_trace_span,
                run,
                span_id=new_span_id(),
                parent_span_id=eff_parent_span,
                operation="decision",
                stage="decision",
                name=f"decision {purpose} ({clean_model})",
                status="ok",
                started_at=started_wall,
                ended_at=ended_wall,
                duration_ms=dur_ms,
                attributes={
                    "gen_ai.operation.name": "decision",
                    "gen_ai.request.model": clean_model,
                    "gen_ai.usage.input_tokens": in_tok,
                    "gen_ai.usage.output_tokens": 0,
                    "gen_ai.usage.cache_read_input_tokens": cached_tok,
                    "agentos.usage.cached_input_tokens": cached_tok,
                    "agentos.decision.purpose": purpose,
                    "agentos.decision.question_count": len(questions),
                },
            )

    return DecisionBatchResult(
        model=clean_model,
        revision=rev,
        connection_id=str(cfg["connection_id"]),
        connection_name=str(cfg["connection_name"]),
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        choices=choices_out,
        nouls=nouls_out,
        scores=scores_out,
    )
