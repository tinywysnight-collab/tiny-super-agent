"""Long-term scoped `/memory/` virtual filesystem and hybrid 768d + English/CJK GIN RRF retrieval."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
import posixpath
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, cast

import httpx
import wcmatch.glob as wcglob
from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileData,
    FileDownloadResponse,
    FileInfo,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import (
    create_file_data,
    file_data_to_string,
    grep_matches_from_files,
    perform_string_replacement,
    slice_read_response,
)
from google import genai
from google.genai import types as genai_types

from . import decision_model, model_connections, model_recovery, redaction
from .db import TxConn, jsonb
from .execution_log import record
from .store import Problem, Row, Store, uid
from .telemetry import RunTelemetry, new_span_id, root_run_span_id

if TYPE_CHECKING:
    from .deep_model import RunBudget

LOG = logging.getLogger(__name__)

EMBEDDING_DIM = 768
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 4.0
MAX_EMBEDDING_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB for batch float arrays
MAX_AGENTS_MD_BYTES = 16 * 1024  # 16 KiB
MAX_MEMORY_TOPIC_FILE_BYTES = 64 * 1024  # 64 KiB
MAX_MEMORY_SCOPE_BYTES = 512 * 1024  # 512 KiB
MAX_MEMORY_ENTRIES_PER_SCOPE = 2000
MAX_MEMORY_CHUNKS_PER_FILE = 32
MAX_MEMORY_CHUNK_CHARS = 1600
MAX_BACKFILL_MESSAGES_PER_SEARCH = 64
RRF_K = 60
_MAX_INT4 = 2_147_483_647
_KEYLESS_EMBEDDING_PLACEHOLDER = "agentos-keyless-embedding-placeholder"

MemoryScope = Literal["user", "agent", "workspace"]
VALID_MEMORY_SCOPES: tuple[MemoryScope, ...] = ("user", "agent", "workspace")

_ASCII_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_./:-]{0,63}")
_ASCII_SUBTOKEN_RE = re.compile(r"[a-z0-9_]{2,64}")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_SAFE_TSQUERY_TOKEN_RE = re.compile(r"^[a-z0-9_\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$")
_SAFE_MEMORY_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.md$")


@dataclass(frozen=True)
class EmbeddingBatchResult:
    vectors: list[list[float]]
    model_tag: str
    model: str
    protocol: str
    source: str
    connection_id: str
    connection_name: str
    revision: int
    input_tokens: int


def extract_index_tokens(text: str, *, max_tokens: int = 2048) -> list[str]:
    """Extract deterministic ASCII tokens plus CJK overlapping 2-grams for zero-extension Postgres GIN indexing."""
    lowered = text.lower()
    seen: list[str] = []
    seen_set: set[str] = set()

    def _push(tok: str) -> None:
        clean = tok.strip("_./:-")
        if not clean or len(clean) > 64 or not _SAFE_TSQUERY_TOKEN_RE.fullmatch(clean):
            return
        if clean not in seen_set and len(seen) < max_tokens:
            seen_set.add(clean)
            seen.append(clean)

    for m in _ASCII_WORD_RE.finditer(lowered):
        full = m.group(0)
        if _SAFE_TSQUERY_TOKEN_RE.fullmatch(full):
            _push(full)
        else:
            # Normalize dotted/slashed tokens like 198.18.0.107 into both joined and part tokens
            compact = re.sub(r"[^a-z0-9_]", "_", full).strip("_")
            if compact:
                _push(compact)
            for sub in _ASCII_SUBTOKEN_RE.findall(full):
                _push(sub)

    for m in _CJK_RUN_RE.finditer(lowered):
        run_str = m.group(0)
        if len(run_str) == 1:
            _push(run_str)
        else:
            for idx in range(len(run_str) - 1):
                _push(run_str[idx : idx + 2])
        if len(seen) >= max_tokens:
            break

    return seen


def build_search_document(text: str) -> str:
    """Build a whitespace-separated token document suitable for `to_tsvector('simple', %s)`."""
    tokens = extract_index_tokens(text, max_tokens=2048)
    return " ".join(tokens)


def build_or_tsquery(query: str, *, max_terms: int = 24) -> str:
    """Build a safe OR `tsquery` string suitable for `to_tsquery('simple', %s)`."""
    tokens = extract_index_tokens(query, max_tokens=max_terms)
    return " | ".join(tokens[:max_terms])


def normalize_vector_768(raw_values: Sequence[Any]) -> list[float] | None:
    """Project/pad a raw embedding vector to `EMBEDDING_DIM` finite L2-normalized floats."""
    if not raw_values:
        return None
    floats: list[float] = []
    for item in raw_values[:EMBEDDING_DIM]:
        try:
            val = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
        floats.append(val)
    if len(floats) < EMBEDDING_DIM:
        floats.extend([0.0] * (EMBEDDING_DIM - len(floats)))
    norm_sq = sum(v * v for v in floats)
    if not math.isfinite(norm_sq) or norm_sq <= 1e-24:
        return None
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return [round(v * inv_norm, 7) for v in floats]


def cosine_similarity(vec_a: Sequence[float] | None, vec_b: Sequence[float] | None) -> float:
    """Compute dot-product cosine similarity for two L2-normalized 768d vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    if not math.isfinite(dot):
        return 0.0
    return max(-1.0, min(1.0, float(dot)))


def _resolve_workspace_embedding_target(store: Store, ws: str) -> tuple[Row, str | None] | None:
    with store.connection() as db:
        cfg = model_connections.resolve_embedding(db, ws)
    if cfg is None:
        return None
    try:
        base_url, api_key = model_connections.provider(store, int(cfg["revision"]))
    except Problem:
        return None
    return {**cfg, "base_url": base_url}, api_key


def describe_workspace_embedding_status(db: TxConn, ws: str) -> dict[str, Any]:
    """Return non-sensitive metadata describing the active embedding / retrieval mode for a workspace."""
    cfg = model_connections.resolve_embedding(db, ws)
    if cfg is None:
        return {
            "retrieval_mode": "lexical",
            "embedding_active": False,
            "source": "none",
            "connection_id": None,
            "connection_name": None,
            "protocol": None,
            "model": None,
            "dimensions": EMBEDDING_DIM,
        }
    return {
        "retrieval_mode": "hybrid",
        "embedding_active": True,
        "source": str(cfg.get("source") or "explicit"),
        "connection_id": str(cfg["connection_id"]),
        "connection_name": str(cfg["connection_name"]),
        "protocol": str(cfg["protocol"]),
        "model": str(cfg["model"]),
        "dimensions": EMBEDDING_DIM,
    }


def _record_embedding_call_sync(
    store: Store,
    *,
    run: Row,
    call_id: str,
    cfg: Mapping[str, Any],
    purpose: str,
    input_tokens: int,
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
                "stage": "embedding",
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
               ) VALUES (%s, %s, %s, %s, 0, 0, %s)
               ON CONFLICT (run, id) DO NOTHING""",
            (call_id, run["id"], model_name, input_tokens, rev),
        )
        if cur.rowcount:
            record(
                db,
                run["id"],
                "model_response",
                {
                    "request_id": call_id,
                    "call_id": call_id,
                    "stage": "embedding",
                    "purpose": purpose,
                    "model": model_name,
                    "connection_id": cfg["connection_id"],
                    "connection_name": cfg["connection_name"],
                    "input": input_tokens,
                    "output": 0,
                    "cached_input": 0,
                },
            )


async def embed_texts(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    texts: Sequence[str],
    task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
    parent_span_id: str | None = None,
    purpose: str = "memory_embed",
    timeout_seconds: float = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
) -> EmbeddingBatchResult | None:
    """Embed 1..N strings into normalized 768d vectors over pinned transport, returning `None` on fallback."""
    cleaned_inputs = [str(t or "").strip()[:8000] or " " for t in texts]
    if not cleaned_inputs:
        return None
    resolved = await asyncio.to_thread(_resolve_workspace_embedding_target, store, ws)
    if resolved is None:
        return None
    cfg, api_key = resolved
    protocol = str(cfg.get("protocol") or "openai")
    raw_model = str(cfg.get("model") or "").strip()
    try:
        clean_model = (
            model_connections.validate_gemini_model_name(raw_model)
            if protocol == "gemini"
            else raw_model
        )
        if not clean_model:
            return None
        rev = int(cfg["revision"])
    except Exception:  # noqa: BLE001
        return None

    scope_key = f"embedding:{ws}:{rev}:{clean_model}"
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
        model_recovery.blocked, store, trace_run, scope_key, "embedding"
    )
    if blocked is not None:
        return None

    est_input = min(
        _MAX_INT4,
        max(1, sum(len(item.encode("utf-8")) for item in cleaned_inputs) // 4),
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

    owned_base_transport: httpx.AsyncHTTPTransport | None = None
    if http is not None:
        base_transport = model_connections.wrap_model_transport(http._transport)
    else:
        owned_base_transport = httpx.AsyncHTTPTransport(trust_env=False)
        base_transport = model_connections.wrap_model_transport(owned_base_transport)

    is_keyless = not bool(api_key)
    raw_base_url = str(cfg["base_url"]).rstrip("/")
    clean_base = raw_base_url.removesuffix("/v1beta") if protocol == "gemini" else raw_base_url
    sdk_transport = decision_model._DecisionSdkTransport(
        base_transport,
        strip_placeholder_auth=is_keyless,
        max_response_bytes=MAX_EMBEDDING_RESPONSE_BYTES,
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
    in_tok = est_input
    norm_vectors: list[list[float]] = []

    try:
        async with asyncio.timeout(eff_timeout):
            if protocol == "gemini":
                sdk_client = genai.Client(
                    vertexai=False,
                    api_key=_KEYLESS_EMBEDDING_PLACEHOLDER if is_keyless else str(api_key),
                    http_options=genai_types.HttpOptions(
                        base_url=clean_base,
                        api_version="v1beta",
                        httpx_async_client=sdk_http,
                        retry_options=genai_types.HttpRetryOptions(attempts=0),
                    ),
                )
                emb_Contents: Any = list(cleaned_inputs)
                emb_resp = await sdk_client.aio.models.embed_content(
                    model=f"models/{clean_model}",
                    contents=emb_Contents,
                    config=genai_types.EmbedContentConfig(
                        task_type=task_type,
                        output_dimensionality=EMBEDDING_DIM,
                    ),
                )
                raw_embs = getattr(emb_resp, "embeddings", None) or []
                for emb_obj in raw_embs:
                    vals = getattr(emb_obj, "values", None)
                    if not isinstance(vals, Sequence):
                        raise TypeError("embedding_invalid_payload")
                    norm_v = normalize_vector_768(vals)
                    if norm_v is None:
                        raise ValueError("embedding_invalid_vector")
                    norm_vectors.append(norm_v)
                meta_obj = getattr(emb_resp, "metadata", None)
                billed_tok = getattr(meta_obj, "billable_character_count", None)
                if isinstance(billed_tok, int) and billed_tok > 0:
                    in_tok = min(_MAX_INT4, max(1, billed_tok // 4))
            else:
                headers: dict[str, str] = {"Content-Type": "application/json"}
                if not is_keyless and api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                emb_url = (
                    f"{clean_base}/embeddings"
                    if not clean_base.endswith("/embeddings")
                    else clean_base
                )
                req_body: dict[str, Any] = {
                    "model": clean_model,
                    "input": list(cleaned_inputs),
                    "dimensions": EMBEDDING_DIM,
                }
                resp = await sdk_http.post(emb_url, headers=headers, json=req_body)
                if resp.status_code in (400, 422) and "dimensions" in resp.text.lower():
                    req_body.pop("dimensions", None)
                    resp = await sdk_http.post(emb_url, headers=headers, json=req_body)
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, Mapping) or not isinstance(payload.get("data"), list):
                    raise ValueError("embedding_invalid_payload")
                data_rows = sorted(
                    (r for r in payload["data"] if isinstance(r, Mapping)),
                    key=lambda r: int(r.get("index") or 0),
                )
                for item_row in data_rows:
                    raw_vec = item_row.get("embedding")
                    if not isinstance(raw_vec, Sequence):
                        raise TypeError("embedding_invalid_vector")
                    norm_v = normalize_vector_768(raw_vec)
                    if norm_v is None:
                        raise ValueError("embedding_invalid_vector")
                    norm_vectors.append(norm_v)
                usage_map = payload.get("usage")
                if isinstance(usage_map, Mapping):
                    pt = usage_map.get("prompt_tokens") or usage_map.get("total_tokens")
                    if isinstance(pt, int) and pt > 0:
                        in_tok = min(_MAX_INT4, pt)

            if len(norm_vectors) != len(cleaned_inputs):
                raise ValueError("embedding_count_mismatch")
    except Exception as exc:  # noqa: BLE001 - embedding failures fall back non-fatally to lexical GIN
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
                "embedding_timeout"
                if isinstance(exc, (TimeoutError, httpx.TimeoutException))
                else f"embedding_http_{status_code}"
                if status_code is not None
                else "embedding_unavailable"
            )
            diag = model_recovery.extract_error_diagnostic(
                exc,
                received_output=False,
                endpoint_urls=(clean_base, raw_base_url),
                override_code=err_label,
            )
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    store.trace,
                    meta_run,
                    "model_attempt_failed",
                    {
                        "request_id": call_id,
                        "stage": "embedding",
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
                    operation="embeddings",
                    stage="embedding",
                    name=f"embeddings {purpose} ({clean_model})",
                    status="error",
                    error_code=err_label,
                    started_at=started_wall,
                    ended_at=ended_wall,
                    duration_ms=dur_ms,
                    attributes={
                        "gen_ai.operation.name": "embeddings",
                        "gen_ai.request.model": clean_model,
                        "agentos.embedding.purpose": purpose,
                        "agentos.embedding.batch_size": len(cleaned_inputs),
                        "agentos.embedding.source": str(cfg.get("source") or "explicit"),
                        "agentos.embedding.fallback": True,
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
        LOG.debug("Embedding call (%s) unavailable, falling back to lexical GIN: %s", purpose, type(exc).__name__)
        return None
    finally:
        await sdk_http.aclose()
        if owned_base_transport is not None:
            await owned_base_transport.aclose()

    ended_wall = time.time()
    dur_ms = max(0, round((time.monotonic() - started_mono) * 1000))
    if budget is not None and reserved_est is not None:
        budget.settle(reserved_est, in_tok, dispatched=True)

    if run is not None and run.get("id"):
        with contextlib.suppress(Exception):
            await asyncio.to_thread(
                _record_embedding_call_sync,
                store,
                run=run,
                call_id=call_id,
                cfg={**cfg, "model": clean_model},
                purpose=purpose,
                input_tokens=in_tok,
            )
        with contextlib.suppress(Exception):
            await asyncio.to_thread(
                store.record_trace_span,
                run,
                span_id=new_span_id(),
                parent_span_id=eff_parent_span,
                operation="embeddings",
                stage="embedding",
                name=f"embeddings {purpose} ({clean_model})",
                status="ok",
                started_at=started_wall,
                ended_at=ended_wall,
                duration_ms=dur_ms,
                attributes={
                    "gen_ai.operation.name": "embeddings",
                    "gen_ai.request.model": clean_model,
                    "gen_ai.usage.input_tokens": in_tok,
                    "gen_ai.usage.output_tokens": 0,
                    "agentos.embedding.purpose": purpose,
                    "agentos.embedding.batch_size": len(cleaned_inputs),
                    "agentos.embedding.dimensions": EMBEDDING_DIM,
                    "agentos.embedding.source": str(cfg.get("source") or "explicit"),
                },
            )

    model_tag = f"{protocol}:{clean_model}:{EMBEDDING_DIM}"
    return EmbeddingBatchResult(
        vectors=norm_vectors,
        model_tag=model_tag,
        model=clean_model,
        protocol=protocol,
        source=str(cfg.get("source") or "explicit"),
        connection_id=str(cfg["connection_id"]),
        connection_name=str(cfg["connection_name"]),
        revision=rev,
        input_tokens=in_tok,
    )


def memory_store_prefix(ws: str, scope: MemoryScope, scope_id: str) -> str:
    return f"agentos_memory.{ws}.{scope}.{scope_id}"


def is_private_single_user_thread(db: TxConn, task_id: str, user_id: str) -> bool:
    """Return True iff `task_id` is a non-channel thread owned solely by `user_id` with zero other members."""
    if not task_id or not user_id:
        return False
    row = db.execute(
        """SELECT t.owner,
                  EXISTS(SELECT 1 FROM channel_threads ct WHERE ct.task = t.id) AS is_channel,
                  EXISTS(
                      SELECT 1 FROM task_members tm
                      WHERE tm.task = t.id AND tm.member != %s
                  ) AS has_other_members
           FROM tasks t
           WHERE t.id = %s""",
        (user_id, task_id),
    ).fetchone()
    if row is None:
        return False
    return (
        str(row["owner"]) == user_id
        and not bool(row["is_channel"])
        and not bool(row["has_other_members"])
    )


def can_user_write_memory_scope(
    db: TxConn,
    *,
    ws: str,
    user_id: str,
    is_admin: bool,
    scope: MemoryScope,
    scope_id: str,
) -> bool:
    if scope == "user":
        return bool(user_id) and scope_id == user_id
    if scope == "workspace":
        return is_admin and scope_id == "*"
    if scope == "agent":
        if is_admin:
            return True
        ag = db.execute(
            "SELECT owner FROM agents WHERE id = %s AND ws = %s",
            (scope_id, ws),
        ).fetchone()
        return ag is not None and str(ag["owner"]) == user_id
    return False


def chunk_markdown_for_index(file_path: str, content: str) -> list[tuple[str, str]]:
    """Split a Markdown memory file into `(topic, chunk_text)` pairs for hybrid retrieval."""
    stripped = content.strip()
    if not stripped:
        return []
    default_topic = posixpath.basename(file_path).removesuffix(".md") or "general"
    sections: list[tuple[str, list[str]]] = []
    current_topic = default_topic
    current_lines: list[str] = []

    for raw_line in stripped.splitlines():
        heading_m = re.match(r"^(#{1,3})\s+(.+?)\s*$", raw_line)
        if heading_m:
            if current_lines:
                sections.append((current_topic, current_lines))
                current_lines = []
            current_topic = heading_m.group(2).strip()[:120] or default_topic
            current_lines.append(raw_line)
        else:
            current_lines.append(raw_line)
    if current_lines:
        sections.append((current_topic, current_lines))

    chunks: list[tuple[str, str]] = []
    for topic, lines in sections:
        joined = "\n".join(lines).strip()
        if not joined:
            continue
        start = 0
        while start < len(joined) and len(chunks) < MAX_MEMORY_CHUNKS_PER_FILE:
            piece = joined[start : start + MAX_MEMORY_CHUNK_CHARS].strip()
            if piece:
                chunks.append((topic, piece))
            start += MAX_MEMORY_CHUNK_CHARS
        if len(chunks) >= MAX_MEMORY_CHUNKS_PER_FILE:
            break
    return chunks


def _memory_entry_id(ws: str, scope: str, scope_id: str, file_path: str, chunk_index: int) -> str:
    digest = hashlib.sha256(
        f"{ws}:{scope}:{scope_id}:{file_path}:{chunk_index}".encode()
    ).hexdigest()[:32]
    return f"mem_{digest}"


def _persist_memory_file_and_index_sync(
    store: Store,
    *,
    ws: str,
    scope: MemoryScope,
    scope_id: str,
    file_name: str,
    canonical_path: str,
    scrubbed_content: str,
    chunks: Sequence[tuple[str, str]],
    vectors: Sequence[list[float]] | None,
    model_tag: str | None,
    source_task: str | None = None,
    source_run: str | None = None,
    author_user: str | None = None,
) -> None:
    pref = memory_store_prefix(ws, scope, scope_id)
    byte_len = len(scrubbed_content.encode("utf-8"))
    max_file_bytes = (
        MAX_AGENTS_MD_BYTES if file_name == "AGENTS.md" else MAX_MEMORY_TOPIC_FILE_BYTES
    )
    if byte_len > max_file_bytes:
        raise ValueError(
            f"Memory file '{canonical_path}' exceeds the {max_file_bytes // 1024} KiB size limit."
        )

    now_ts = time.time()
    now_iso = datetime.now(UTC).isoformat()
    with store.connection(True) as db:
        existing_rows = db.execute(
            """SELECT key, value FROM store
               WHERE prefix = %s
               FOR UPDATE""",
            (pref,),
        ).fetchall()
        total_other_bytes = 0
        prev_rev = 0
        prev_created = now_iso
        for row in existing_rows:
            val = row["value"] if isinstance(row["value"], Mapping) else {}
            if str(row["key"]) == file_name:
                prev_rev = int(val.get("revision") or 0)
                if isinstance(val.get("created_at"), str):
                    prev_created = str(val["created_at"])
                continue
            if bool(val.get("deleted")):
                continue
            existing_str = (
                file_data_to_string(cast(FileData, dict(val)))
                if isinstance(val.get("content"), (list, str))
                else ""
            )
            total_other_bytes += len(existing_str.encode("utf-8"))
        if total_other_bytes + byte_len > MAX_MEMORY_SCOPE_BYTES:
            raise ValueError(
                f"Memory scope '{scope}' exceeds the {MAX_MEMORY_SCOPE_BYTES // 1024} KiB quota."
            )

        fdata = dict(create_file_data(scrubbed_content, created_at=prev_created))
        fdata["deleted"] = False
        fdata["revision"] = prev_rev + 1
        db.execute(
            """INSERT INTO store (prefix, key, value, created_at, updated_at)
               VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
               ON CONFLICT (prefix, key) DO UPDATE
               SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP""",
            (pref, file_name, jsonb(fdata)),
        )

        db.execute(
            """DELETE FROM memory_entries
               WHERE ws = %s AND scope = %s AND scope_id = %s AND file_path = %s AND chunk_index >= %s""",
            (ws, scope, scope_id, canonical_path, len(chunks)),
        )
        for idx, (topic, chunk_text) in enumerate(chunks):
            search_doc = build_search_document(f"{topic} {file_name} {chunk_text}")
            vec = vectors[idx] if (vectors is not None and idx < len(vectors)) else None
            entry_id = _memory_entry_id(ws, scope, scope_id, canonical_path, idx)
            db.execute(
                """INSERT INTO memory_entries (
                       id, ws, scope, scope_id, file_path, chunk_index, topic, content,
                       search_tsv, embedding, embedding_model,
                       source_task, source_run, author_user, created, updated
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, %s, %s,
                       to_tsvector('simple', %s), %s, %s,
                       %s, %s, %s, %s, %s
                   )
                   ON CONFLICT (ws, scope, scope_id, file_path, chunk_index) DO UPDATE
                   SET topic = EXCLUDED.topic,
                       content = EXCLUDED.content,
                       search_tsv = EXCLUDED.search_tsv,
                       embedding = EXCLUDED.embedding,
                       embedding_model = EXCLUDED.embedding_model,
                       source_task = COALESCE(EXCLUDED.source_task, memory_entries.source_task),
                       source_run = COALESCE(EXCLUDED.source_run, memory_entries.source_run),
                       author_user = COALESCE(EXCLUDED.author_user, memory_entries.author_user),
                       updated = EXCLUDED.updated""",
                (
                    entry_id,
                    ws,
                    scope,
                    scope_id,
                    canonical_path,
                    idx,
                    topic,
                    chunk_text,
                    search_doc,
                    vec,
                    model_tag if vec is not None else None,
                    source_task,
                    source_run,
                    author_user,
                    now_ts,
                    now_ts,
                ),
            )

        # Enforce per-scope entry ceiling by evicting oldest entries beyond MAX_MEMORY_ENTRIES_PER_SCOPE
        db.execute(
            """DELETE FROM memory_entries
               WHERE id IN (
                   SELECT id FROM memory_entries
                   WHERE ws = %s AND scope = %s AND scope_id = %s
                   ORDER BY updated DESC, chunk_index ASC
                   OFFSET %s
               )""",
            (ws, scope, scope_id, MAX_MEMORY_ENTRIES_PER_SCOPE),
        )


async def write_and_index_memory_file(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    scope: MemoryScope,
    scope_id: str,
    file_name: str,
    raw_content: str,
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
    author_user: str | None = None,
) -> str:
    """Scrub credentials, compute 768d embeddings outside DB locks, and atomically persist `/memory/<scope>/<file_name>`."""
    if "\x00" in raw_content:
        raise ValueError("Memory files must be UTF-8 Markdown text without NUL bytes.")
    if not _SAFE_MEMORY_SLUG_RE.fullmatch(file_name):
        raise ValueError(
            f"Invalid memory filename '{file_name}'. Use '<name>.md' under /memory/user/, /memory/agent/, or /memory/workspace/."
        )
    scrubbed = redaction.redact_text(raw_content)
    canonical_path = f"/memory/{scope}/{file_name}"
    byte_len = len(scrubbed.encode("utf-8"))
    max_file_bytes = (
        MAX_AGENTS_MD_BYTES if file_name == "AGENTS.md" else MAX_MEMORY_TOPIC_FILE_BYTES
    )
    if byte_len > max_file_bytes:
        raise ValueError(
            f"Memory file '{canonical_path}' exceeds the {max_file_bytes // 1024} KiB size limit."
        )
    chunks = chunk_markdown_for_index(canonical_path, scrubbed)
    emb_res: EmbeddingBatchResult | None = None
    if chunks:
        emb_res = await embed_texts(
            store,
            http,
            ws=ws,
            texts=[f"{topic}\n{body}" for topic, body in chunks],
            task_type="RETRIEVAL_DOCUMENT",
            run=run,
            budget=budget,
            telemetry=telemetry,
            purpose="memory_index",
        )
    await asyncio.to_thread(
        _persist_memory_file_and_index_sync,
        store,
        ws=ws,
        scope=scope,
        scope_id=scope_id,
        file_name=file_name,
        canonical_path=canonical_path,
        scrubbed_content=scrubbed,
        chunks=chunks,
        vectors=emb_res.vectors if emb_res is not None else None,
        model_tag=emb_res.model_tag if emb_res is not None else None,
        source_task=str(run["task"]) if (run is not None and run.get("task")) else None,
        source_run=str(run["id"]) if (run is not None and run.get("id")) else None,
        author_user=author_user,
    )
    return scrubbed


def delete_memory_file_sync(
    store: Store,
    *,
    ws: str,
    scope: MemoryScope,
    scope_id: str,
    file_name: str,
) -> bool:
    """Tombstone a memory file in `store` and remove all of its indexed `memory_entries` rows."""
    pref = memory_store_prefix(ws, scope, scope_id)
    canonical_path = f"/memory/{scope}/{file_name}"
    now_iso = datetime.now(UTC).isoformat()
    with store.connection(True) as db:
        prev = db.execute(
            "SELECT value FROM store WHERE prefix = %s AND key = %s FOR UPDATE",
            (pref, file_name),
        ).fetchone()
        existed = False
        prev_rev = 0
        if prev is not None and isinstance(prev["value"], Mapping):
            prev_rev = int(prev["value"].get("revision") or 0)
            existed = not bool(prev["value"].get("deleted"))
        if prev is not None:
            tomb = {
                "deleted": True,
                "revision": prev_rev + 1,
                "modified_at": now_iso,
            }
            db.execute(
                "UPDATE store SET value = %s, updated_at = CURRENT_TIMESTAMP WHERE prefix = %s AND key = %s",
                (jsonb(tomb), pref, file_name),
            )
        cur = db.execute(
            """DELETE FROM memory_entries
               WHERE ws = %s AND scope = %s AND scope_id = %s AND file_path = %s""",
            (ws, scope, scope_id, canonical_path),
        )
        return existed or (cur.rowcount > 0)


def clear_memory_scope_sync(
    store: Store,
    *,
    ws: str,
    scope: MemoryScope,
    scope_id: str,
) -> int:
    """Clear all files and indexed entries in `(ws, scope, scope_id)`."""
    pref = memory_store_prefix(ws, scope, scope_id)
    now_iso = datetime.now(UTC).isoformat()
    removed_files = 0
    with store.connection(True) as db:
        rows = db.execute(
            "SELECT key, value FROM store WHERE prefix = %s FOR UPDATE",
            (pref,),
        ).fetchall()
        for r in rows:
            val = r["value"] if isinstance(r["value"], Mapping) else {}
            if not bool(val.get("deleted")):
                removed_files += 1
            tomb = {
                "deleted": True,
                "revision": int(val.get("revision") or 0) + 1,
                "modified_at": now_iso,
            }
            db.execute(
                "UPDATE store SET value = %s, updated_at = CURRENT_TIMESTAMP WHERE prefix = %s AND key = %s",
                (jsonb(tomb), pref, r["key"]),
            )
        db.execute(
            "DELETE FROM memory_entries WHERE ws = %s AND scope = %s AND scope_id = %s",
            (ws, scope, scope_id),
        )
    return removed_files


def list_memory_scope_files_sync(
    db: TxConn,
    *,
    ws: str,
    scope: MemoryScope,
    scope_id: str,
) -> list[dict[str, Any]]:
    pref = memory_store_prefix(ws, scope, scope_id)
    rows = db.execute(
        """SELECT key, value, updated_at
           FROM store
           WHERE prefix = %s
             AND NOT COALESCE((value->>'deleted')::boolean, FALSE)
           ORDER BY CASE WHEN key = 'AGENTS.md' THEN 0 ELSE 1 END, key ASC""",
        (pref,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        fname = str(r["key"])
        val = r["value"] if isinstance(r["value"], Mapping) else {}
        text = (
            file_data_to_string(cast(FileData, dict(val)))
            if isinstance(val.get("content"), (list, str))
            else ""
        )
        out.append(
            {
                "scope": scope,
                "scope_id": scope_id,
                "file_name": fname,
                "path": f"/memory/{scope}/{fname}",
                "content": text,
                "size_bytes": len(text.encode("utf-8")),
                "modified_at": str(val.get("modified_at") or r["updated_at"]),
            }
        )
    return out


async def search_memories_hybrid(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    query: str,
    allowed_scopes: Sequence[tuple[MemoryScope, str]],
    limit: int = 10,
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
) -> dict[str, Any]:
    """Search authorized `memory_entries` via hybrid 768d vector cosine + Postgres GIN `ts_rank_cd` RRF (`k=60`)."""
    trimmed = query.strip()
    if not trimmed or not allowed_scopes:
        return {"retrieval_mode": "lexical", "matches": []}

    q_emb = await embed_texts(
        store,
        http,
        ws=ws,
        texts=[trimmed],
        task_type="RETRIEVAL_QUERY",
        run=run,
        budget=budget,
        telemetry=telemetry,
        purpose="memory_query",
    )
    q_vec = q_emb.vectors[0] if (q_emb is not None and q_emb.vectors) else None
    q_tag = q_emb.model_tag if q_emb is not None else None
    tsq = build_or_tsquery(trimmed)
    needle_low = trimmed.lower()

    def _run_query() -> list[dict[str, Any]]:
        scope_clauses = " OR ".join("(scope = %s AND scope_id = %s)" for _ in allowed_scopes)
        scope_params: list[Any] = []
        for sc, sc_id in allowed_scopes:
            scope_params.extend([sc, sc_id])

        lex_ranks: dict[str, tuple[int, float, Row]] = {}
        dense_ranks: dict[str, tuple[int, float, Row]] = {}

        with store.connection() as db:
            if tsq:
                lex_rows = db.execute(
                    f"""SELECT id, scope, scope_id, file_path, chunk_index, topic, content, updated,
                               ts_rank_cd(search_tsv, to_tsquery('simple', %s)) AS lex_score
                        FROM memory_entries
                        WHERE ws = %s AND ({scope_clauses})
                          AND search_tsv @@ to_tsquery('simple', %s)
                        ORDER BY lex_score DESC, updated DESC
                        LIMIT 40""",
                    (tsq, ws, *scope_params, tsq),
                ).fetchall()
                for rank_idx, r in enumerate(lex_rows, start=1):
                    lex_ranks[str(r["id"])] = (rank_idx, float(r["lex_score"] or 0.0), r)

            # Fallback exact substring check in case punctuation-only query yielded empty tsq
            if not lex_ranks:
                sub_rows = db.execute(
                    f"""SELECT id, scope, scope_id, file_path, chunk_index, topic, content, updated
                        FROM memory_entries
                        WHERE ws = %s AND ({scope_clauses})
                          AND strpos(lower(content), %s) > 0
                        ORDER BY updated DESC
                        LIMIT 40""",
                    (ws, *scope_params, needle_low),
                ).fetchall()
                for rank_idx, r in enumerate(sub_rows, start=1):
                    lex_ranks[str(r["id"])] = (rank_idx, 1.0, r)

            if q_vec is not None and q_tag:
                cand_rows = db.execute(
                    f"""SELECT id, scope, scope_id, file_path, chunk_index, topic, content, updated, embedding
                        FROM memory_entries
                        WHERE ws = %s AND ({scope_clauses})
                          AND embedding IS NOT NULL
                          AND embedding_model = %s
                        ORDER BY updated DESC
                        LIMIT 2000""",
                    (ws, *scope_params, q_tag),
                ).fetchall()
                scored_dense: list[tuple[float, Row]] = []
                for r in cand_rows:
                    sim = cosine_similarity(q_vec, r["embedding"])
                    if sim >= 0.22:
                        scored_dense.append((sim, r))
                scored_dense.sort(key=lambda pair: (-pair[0], -float(pair[1]["updated"])))
                for rank_idx, (sim, r) in enumerate(scored_dense[:40], start=1):
                    dense_ranks[str(r["id"])] = (rank_idx, sim, r)

        all_ids = set(lex_ranks) | set(dense_ranks)
        now_s = time.time()
        fused: list[tuple[float, dict[str, Any]]] = []
        for entry_id in all_ids:
            lex_info = lex_ranks.get(entry_id)
            dense_info = dense_ranks.get(entry_id)
            row_obj = (dense_info or lex_info)[2]  # type: ignore[index]
            rrf_score = 0.0
            if dense_info is not None:
                rrf_score += (1.0 / (RRF_K + dense_info[0])) + (0.05 * max(0.0, dense_info[1]))
            if lex_info is not None:
                rrf_score += 1.0 / (RRF_K + lex_info[0])
            age_days = max(0.0, (now_s - float(row_obj["updated"])) / 86400.0)
            recency_bonus = 0.002 / (1.0 + age_days / 30.0)
            total_score = round(rrf_score + recency_bonus, 6)
            fused.append(
                (
                    total_score,
                    {
                        "id": str(row_obj["id"]),
                        "kind": "memory",
                        "scope": str(row_obj["scope"]),
                        "scope_id": str(row_obj["scope_id"]),
                        "path": str(row_obj["file_path"]),
                        "reference": str(row_obj["file_path"]),
                        "topic": str(row_obj["topic"]),
                        "excerpt": str(row_obj["content"])[:500],
                        "updated": float(row_obj["updated"]),
                        "score": total_score,
                        "semantic_similarity": round(dense_info[1], 4) if dense_info else None,
                        "lexical_match": lex_info is not None,
                    },
                )
            )
        fused.sort(key=lambda item: (-item[0], -item[1]["updated"], item[1]["id"]))
        return [item[1] for item in fused[: max(1, limit)]]

    matches = await asyncio.to_thread(_run_query)
    return {
        "retrieval_mode": "hybrid" if q_vec is not None else "lexical",
        "embedding_model": q_emb.model if q_emb is not None else None,
        "embedding_source": q_emb.source if q_emb is not None else "none",
        "matches": matches,
    }


async def index_thread_messages(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    task_id: str,
    max_rows: int = 32,
) -> int:
    """Index unindexed public verified messages in `task_id` into `message_search_index` outside DB locks."""
    def _fetch_pending() -> list[Row]:
        with store.connection() as db:
            return db.execute(
                """SELECT m.task, m.seq, m.text, t.title
                   FROM messages m
                   JOIN tasks t ON t.id = m.task
                   LEFT JOIN message_search_index idx ON idx.task = m.task AND idx.seq = m.seq
                   WHERE m.task = %s AND t.ws = %s
                     AND m.role IN ('user', 'assistant')
                     AND COALESCE(m.kind, 'message') = 'message'
                     AND COALESCE(m.visibility_scope, 'public') = 'public'
                     AND NOT COALESCE(m.unverified, FALSE)
                     AND idx.seq IS NULL
                   ORDER BY m.seq DESC
                   LIMIT %s""",
                (task_id, ws, max(1, max_rows)),
            ).fetchall()

    pending = await asyncio.to_thread(_fetch_pending)
    if not pending:
        return 0
    return await _embed_and_upsert_message_rows(store, http, ws=ws, rows=pending)


async def _embed_and_upsert_message_rows(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    rows: Sequence[Row],
) -> int:
    if not rows:
        return 0
    texts = [f"{r.get('title') or ''}\n{str(r.get('text') or '')[:4000]}" for r in rows]
    emb_res = await embed_texts(
        store,
        http,
        ws=ws,
        texts=texts,
        task_type="RETRIEVAL_DOCUMENT",
        purpose="message_index",
    )

    def _upsert() -> int:
        now_ts = time.time()
        with store.connection(True) as db:
            for idx, r in enumerate(rows):
                doc_tokens = build_search_document(texts[idx])
                vec = (
                    emb_res.vectors[idx]
                    if (emb_res is not None and idx < len(emb_res.vectors))
                    else None
                )
                db.execute(
                    """INSERT INTO message_search_index (
                           task, seq, ws, search_tsv, embedding, embedding_model, updated
                       ) VALUES (
                           %s, %s, %s, to_tsvector('simple', %s), %s, %s, %s
                       )
                       ON CONFLICT (task, seq) DO UPDATE
                       SET search_tsv = EXCLUDED.search_tsv,
                           embedding = COALESCE(EXCLUDED.embedding, message_search_index.embedding),
                           embedding_model = COALESCE(EXCLUDED.embedding_model, message_search_index.embedding_model),
                           updated = EXCLUDED.updated""",
                    (
                        r["task"],
                        int(r["seq"]),
                        ws,
                        doc_tokens,
                        vec,
                        emb_res.model_tag if vec is not None and emb_res is not None else None,
                        now_ts,
                    ),
                )
        return len(rows)

    return await asyncio.to_thread(_upsert)


def _load_accessible_task_ids_sync(
    store: Store,
    *,
    ws: str,
    user_id: str,
) -> list[str]:
    """Return task IDs in `ws` accessible to `user_id` via `Store._can_access_task_row`."""
    with store.connection() as db:
        user_row = db.execute(
            "SELECT id, ws, username FROM users WHERE id = %s AND ws = %s",
            (user_id, ws),
        ).fetchone()
        if user_row is None:
            return []
        owner_id = db.execute(
            "SELECT id FROM users WHERE ws = %s ORDER BY seq ASC LIMIT 1",
            (ws,),
        ).fetchone()
        user_ctx: Row = {
            "id": str(user_row["id"]),
            "ws": ws,
            "username": str(user_row["username"]),
            "admin": bool(owner_id and str(owner_id["id"]) == str(user_row["id"])),
        }
        cand_rows = db.execute(
            """SELECT t.id, t.owner
               FROM tasks t
               WHERE t.ws = %s
               ORDER BY t.created DESC
               LIMIT 500""",
            (ws,),
        ).fetchall()
        accessible: list[str] = []
        for r in cand_rows:
            if store._can_access_task_row(db, user_ctx, str(r["id"]), ws, str(r["owner"])):
                accessible.append(str(r["id"]))
        return accessible


async def search_accessible_threads_hybrid(
    store: Store,
    http: httpx.AsyncClient | None,
    *,
    ws: str,
    user_id: str,
    current_task_id: str,
    current_snapshot_seq: int | None,
    query: str,
    limit: int = 10,
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
) -> dict[str, Any]:
    """Search authorized `public` messages across `user_id`'s accessible threads using hybrid 768d + GIN `RRF`."""
    trimmed = query.strip()
    if not trimmed or not user_id:
        return {"retrieval_mode": "lexical", "matches": []}

    accessible_tasks = await asyncio.to_thread(
        _load_accessible_task_ids_sync, store, ws=ws, user_id=user_id
    )
    if not accessible_tasks:
        return {"retrieval_mode": "lexical", "matches": []}

    # Lazily backfill up to MAX_BACKFILL_MESSAGES_PER_SEARCH unindexed accessible messages outside locks
    def _fetch_unindexed() -> list[Row]:
        with store.connection() as db:
            return db.execute(
                """SELECT m.task, m.seq, m.text, t.title
                   FROM messages m
                   JOIN tasks t ON t.id = m.task
                   JOIN runs r ON r.id = m.run
                   LEFT JOIN message_search_index idx ON idx.task = m.task AND idx.seq = m.seq
                   WHERE m.task = ANY(%s)
                     AND m.role IN ('user', 'assistant')
                     AND COALESCE(m.kind, 'message') = 'message'
                     AND COALESCE(m.visibility_scope, 'public') = 'public'
                     AND NOT COALESCE(m.unverified, FALSE)
                     AND r.state IN ('completed', 'failed', 'waiting', 'included', 'awaiting_children', 'continued')
                     AND (m.task != %s OR %s::bigint IS NULL OR m.seq <= %s)
                     AND (idx.seq IS NULL OR idx.embedding IS NULL)
                   ORDER BY m.seq DESC
                   LIMIT %s""",
                (
                    accessible_tasks,
                    current_task_id,
                    current_snapshot_seq,
                    current_snapshot_seq,
                    MAX_BACKFILL_MESSAGES_PER_SEARCH,
                ),
            ).fetchall()

    unindexed = await asyncio.to_thread(_fetch_unindexed)
    if unindexed:
        await _embed_and_upsert_message_rows(store, http, ws=ws, rows=unindexed)

    q_emb = await embed_texts(
        store,
        http,
        ws=ws,
        texts=[trimmed],
        task_type="RETRIEVAL_QUERY",
        run=run,
        budget=budget,
        telemetry=telemetry,
        purpose="history_query",
    )
    q_vec = q_emb.vectors[0] if (q_emb is not None and q_emb.vectors) else None
    q_tag = q_emb.model_tag if q_emb is not None else None
    tsq = build_or_tsquery(trimmed)
    needle_low = trimmed.lower()

    def _query_hybrid() -> list[dict[str, Any]]:
        lex_ranks: dict[tuple[str, int], tuple[int, float, Row]] = {}
        dense_ranks: dict[tuple[str, int], tuple[int, float, Row]] = {}
        base_sql = """
            SELECT m.task, t.thread_id, t.title AS thread_title,
                   m.seq, m.role, COALESCE(m.kind, 'message') AS kind,
                   m.text, m.created, m.speaker_agent, m.speaker_user,
                   u.username AS speaker_username,
                   a.display_name AS speaker_agent_name,
                   ta.handle AS speaker_agent_handle
            FROM messages m
            JOIN tasks t ON t.id = m.task
            JOIN runs r ON r.id = m.run
            LEFT JOIN message_search_index idx ON idx.task = m.task AND idx.seq = m.seq
            LEFT JOIN users u ON m.role = 'user' AND u.id = COALESCE(m.speaker_user, r.author)
            LEFT JOIN agents a ON m.role = 'assistant' AND a.id = m.speaker_agent
            LEFT JOIN task_agents ta ON m.role = 'assistant' AND ta.task = m.task AND ta.agent_id = m.speaker_agent
            WHERE m.task = ANY(%s)
              AND m.role IN ('user', 'assistant')
              AND COALESCE(m.kind, 'message') = 'message'
              AND COALESCE(m.visibility_scope, 'public') = 'public'
              AND NOT COALESCE(m.unverified, FALSE)
              AND r.state IN ('completed', 'failed', 'waiting', 'included', 'awaiting_children', 'continued')
              AND (m.task != %s OR %s::bigint IS NULL OR m.seq <= %s)
        """
        with store.connection() as db:
            if tsq:
                l_rows = db.execute(
                    base_sql
                    + """ AND idx.search_tsv @@ to_tsquery('simple', %s)
                          ORDER BY ts_rank_cd(idx.search_tsv, to_tsquery('simple', %s)) DESC, m.seq DESC
                          LIMIT 40""",
                    (accessible_tasks, current_task_id, current_snapshot_seq, current_snapshot_seq, tsq, tsq),
                ).fetchall()
                for rank_i, r in enumerate(l_rows, start=1):
                    lex_ranks[(str(r["task"]), int(r["seq"]))] = (rank_i, 1.0, r)

            if not lex_ranks:
                s_rows = db.execute(
                    base_sql
                    + """ AND strpos(lower(m.text), %s) > 0
                          ORDER BY m.seq DESC
                          LIMIT 40""",
                    (accessible_tasks, current_task_id, current_snapshot_seq, current_snapshot_seq, needle_low),
                ).fetchall()
                for rank_i, r in enumerate(s_rows, start=1):
                    lex_ranks[(str(r["task"]), int(r["seq"]))] = (rank_i, 1.0, r)

            if q_vec is not None and q_tag:
                d_rows = db.execute(
                    base_sql
                    + """ AND idx.embedding IS NOT NULL AND idx.embedding_model = %s
                          ORDER BY m.seq DESC
                          LIMIT 1500""",
                    (accessible_tasks, current_task_id, current_snapshot_seq, current_snapshot_seq, q_tag),
                ).fetchall()
                # Fetch embeddings separately only for candidate keys to keep payloads small
                emb_map = {
                    (str(er["task"]), int(er["seq"])): er["embedding"]
                    for er in db.execute(
                        """SELECT task, seq, embedding
                           FROM message_search_index
                           WHERE task = ANY(%s) AND embedding IS NOT NULL AND embedding_model = %s
                           ORDER BY seq DESC
                           LIMIT 1500""",
                        (accessible_tasks, q_tag),
                    ).fetchall()
                }
                scored_d: list[tuple[float, Row]] = []
                for r in d_rows:
                    key = (str(r["task"]), int(r["seq"]))
                    vec = emb_map.get(key)
                    sim = cosine_similarity(q_vec, vec)
                    if sim >= 0.22:
                        scored_d.append((sim, r))
                scored_d.sort(key=lambda pair: (-pair[0], -int(pair[1]["seq"])))
                for rank_i, (sim, r) in enumerate(scored_d[:40], start=1):
                    dense_ranks[(str(r["task"]), int(r["seq"]))] = (rank_i, sim, r)

        all_keys = set(lex_ranks) | set(dense_ranks)
        now_s = time.time()
        fused: list[tuple[float, dict[str, Any]]] = []
        for key in all_keys:
            l_inf = lex_ranks.get(key)
            d_inf = dense_ranks.get(key)
            r = (d_inf or l_inf)[2]  # type: ignore[index]
            rrf = 0.0
            if d_inf is not None:
                rrf += (1.0 / (RRF_K + d_inf[0])) + (0.05 * max(0.0, d_inf[1]))
            if l_inf is not None:
                rrf += 1.0 / (RRF_K + l_inf[0])
            age_days = max(0.0, (now_s - float(r["created"])) / 86400.0)
            total_sc = round(rrf + (0.002 / (1.0 + age_days / 30.0)), 6)
            role_str = str(r["role"])
            speaker = (
                str(r.get("speaker_username") or "member")
                if role_str == "user"
                else str(r.get("speaker_agent_name") or r.get("speaker_agent") or "Agent")
            )
            compact_txt = " ".join(str(r["text"]).split())
            excerpt = compact_txt[:360] + ("…" if len(compact_txt) > 360 else "")
            item: dict[str, Any] = {
                "kind": str(r["kind"]),
                "thread_id": str(r["thread_id"]),
                "thread_title": str(r["thread_title"]),
                "message_seq": int(r["seq"]),
                "reference": f"thread:{r['thread_id']}#message:{r['seq']}",
                "role": role_str,
                "speaker": speaker,
                "created": float(r["created"]),
                "excerpt": excerpt,
                "score": total_sc,
            }
            if role_str == "assistant" and r.get("speaker_agent"):
                item["speaker_agent"] = str(r["speaker_agent"])
                if r.get("speaker_agent_handle"):
                    item["speaker_handle"] = str(r["speaker_agent_handle"])
            fused.append((total_sc, item))

        fused.sort(key=lambda pair: (-pair[0], -pair[1]["message_seq"]))
        return [pair[1] for pair in fused[: max(1, limit)]]

    matches = await asyncio.to_thread(_query_hybrid)
    return {
        "retrieval_mode": "hybrid" if q_vec is not None else "lexical",
        "embedding_model": q_emb.model if q_emb is not None else None,
        "matches": matches,
    }


class MemoryMountBackend(BackendProtocol):
    """Scoped `/memory/` virtual filesystem backend synchronizing Markdown files with `memory_entries`."""

    def __init__(
        self,
        *,
        store: Store,
        http: httpx.AsyncClient | None,
        ws: str,
        agent_id: str | None,
        user_id: str | None,
        allow_user_memory: bool,
        can_write_agent: bool,
        can_write_workspace: bool,
        execution_mode: str = "act",
        run: Row | None = None,
        budget: RunBudget | None = None,
        telemetry: RunTelemetry | None = None,
    ) -> None:
        self._store = store
        self._http = http
        self._ws = ws
        self._agent_id = agent_id or "general"
        self._user_id = user_id or ""
        self._allow_user_memory = bool(allow_user_memory and self._user_id)
        self._can_write_agent = bool(can_write_agent)
        self._can_write_workspace = bool(can_write_workspace)
        self._execution_mode = execution_mode
        self._run = run
        self._budget = budget
        self._telemetry = telemetry

    def _visible_scopes(self) -> list[tuple[MemoryScope, str]]:
        scopes: list[tuple[MemoryScope, str]] = []
        if self._allow_user_memory:
            scopes.append(("user", self._user_id))
        scopes.append(("agent", self._agent_id))
        scopes.append(("workspace", "*"))
        return scopes

    def _resolve_subpath(
        self, raw_path: str, *, for_write: bool = False
    ) -> tuple[MemoryScope, str, str]:
        cleaned = raw_path.strip()
        if not cleaned or "\x00" in cleaned:
            raise ValueError("Invalid /memory/ path.")
        norm = posixpath.normpath("/" + cleaned.lstrip("/"))
        if norm.startswith("/memory/"):
            norm = norm[len("/memory") :]
        elif norm == "/memory":
            norm = "/"
        parts = [p for p in norm.split("/") if p]
        if len(parts) != 2:
            raise ValueError(
                "Memory files must reside at /memory/user/<file>.md, /memory/agent/<file>.md, or /memory/workspace/<file>.md."
            )
        scope_raw, fname = parts[0], parts[1]
        if scope_raw not in VALID_MEMORY_SCOPES:
            raise ValueError(f"Unknown memory scope '{scope_raw}'.")
        scope: MemoryScope = scope_raw
        if not _SAFE_MEMORY_SLUG_RE.fullmatch(fname):
            raise ValueError(f"Invalid memory filename '{fname}' (must end with .md).")
        if scope == "user":
            if not self._allow_user_memory:
                raise PermissionError(
                    "Personal /memory/user/ is isolated and unavailable in shared multi-member or Channel threads."
                )
            scope_id = self._user_id
        elif scope == "agent":
            scope_id = self._agent_id
        else:
            scope_id = "*"

        if for_write:
            if self._execution_mode == "plan":
                raise PermissionError("Cannot modify /memory/ while Plan mode is active.")
            if scope == "agent" and not self._can_write_agent:
                raise PermissionError("Only the workspace or Agent owner may modify /memory/agent/.")
            if scope == "workspace" and not self._can_write_workspace:
                raise PermissionError("Only a workspace administrator may modify /memory/workspace/.")
        return scope, scope_id, fname

    def _load_file_data_sync(self, scope: MemoryScope, scope_id: str, fname: str) -> dict[str, Any] | None:
        pref = memory_store_prefix(self._ws, scope, scope_id)
        with self._store.connection() as db:
            row = db.execute(
                "SELECT value FROM store WHERE prefix = %s AND key = %s",
                (pref, fname),
            ).fetchone()
        if row is None or not isinstance(row["value"], Mapping) or bool(row["value"].get("deleted")):
            return None
        return dict(row["value"])

    def _load_all_visible_files_sync(self) -> dict[str, dict[str, Any]]:
        files: dict[str, dict[str, Any]] = {}
        with self._store.connection() as db:
            for scope, scope_id in self._visible_scopes():
                pref = memory_store_prefix(self._ws, scope, scope_id)
                rows = db.execute(
                    """SELECT key, value FROM store
                       WHERE prefix = %s
                         AND NOT COALESCE((value->>'deleted')::boolean, FALSE)
                       ORDER BY key ASC""",
                    (pref,),
                ).fetchall()
                for r in rows:
                    if isinstance(r["value"], Mapping):
                        files[f"/{scope}/{r['key']}"] = dict(r["value"])
        return files

    def ls(self, path: str) -> LsResult:
        norm = posixpath.normpath("/" + (path or "/").strip().lstrip("/"))
        if norm.startswith("/memory"):
            norm = norm[len("/memory") :] or "/"
        if norm == "/":
            return LsResult(
                entries=[
                    FileInfo(path=f"/{sc}", is_dir=True)
                    for sc, _ in self._visible_scopes()
                ]
            )
        parts = [p for p in norm.split("/") if p]
        vis_map = dict(self._visible_scopes())
        if len(parts) == 1 and parts[0] in vis_map:
            target_sc = parts[0]
            assert target_sc in VALID_MEMORY_SCOPES
            scope_id = vis_map[target_sc]
            with self._store.connection() as db:
                items = list_memory_scope_files_sync(
                    db, ws=self._ws, scope=target_sc, scope_id=scope_id
                )
            return LsResult(
                entries=[
                    FileInfo(
                        path=f"/{target_sc}/{it['file_name']}",
                        is_dir=False,
                        size=int(it["size_bytes"]),
                        modified_at=str(it["modified_at"]),
                    )
                    for it in items
                ]
            )
        return LsResult(entries=[])

    async def als(self, path: str) -> LsResult:
        return await asyncio.to_thread(self.ls, path)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=False)
        except (ValueError, PermissionError) as exc:
            return ReadResult(error=str(exc))
        fdata = self._load_file_data_sync(scope, scope_id, fname)
        if fdata is None:
            return ReadResult(error=f"File '/memory/{scope}/{fname}' not found")
        return slice_read_response(cast(FileData, fdata), offset, limit)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return await asyncio.to_thread(self.read, file_path, offset, limit)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        responses: list[FileDownloadResponse] = []
        for p in paths:
            try:
                scope, scope_id, fname = self._resolve_subpath(p, for_write=False)
            except PermissionError:
                responses.append(FileDownloadResponse(path=p, content=None, error="file_not_found"))
                continue
            except ValueError:
                responses.append(FileDownloadResponse(path=p, content=None, error="invalid_path"))
                continue
            fdata = self._load_file_data_sync(scope, scope_id, fname)
            if fdata is None:
                responses.append(FileDownloadResponse(path=p, content=None, error="file_not_found"))
            else:
                responses.append(
                    FileDownloadResponse(
                        path=p,
                        content=file_data_to_string(cast(FileData, fdata)).encode("utf-8"),
                        error=None,
                    )
                )
        return responses

    async def adownload_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return await asyncio.to_thread(self.download_files, paths)

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=True)
            await write_and_index_memory_file(
                self._store,
                self._http,
                ws=self._ws,
                scope=scope,
                scope_id=scope_id,
                file_name=fname,
                raw_content=content,
                run=self._run,
                budget=self._budget,
                telemetry=self._telemetry,
                author_user=self._user_id or None,
            )
            return WriteResult(path=f"/memory/{scope}/{fname}")
        except (ValueError, PermissionError) as exc:
            return WriteResult(error=str(exc))

    def write(self, file_path: str, content: str) -> WriteResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=True)
            scrubbed = redaction.redact_text(content)
            canonical = f"/memory/{scope}/{fname}"
            chunks = chunk_markdown_for_index(canonical, scrubbed)
            _persist_memory_file_and_index_sync(
                self._store,
                ws=self._ws,
                scope=scope,
                scope_id=scope_id,
                file_name=fname,
                canonical_path=canonical,
                scrubbed_content=scrubbed,
                chunks=chunks,
                vectors=None,
                model_tag=None,
                source_task=str(self._run["task"]) if (self._run and self._run.get("task")) else None,
                source_run=str(self._run["id"]) if (self._run and self._run.get("id")) else None,
                author_user=self._user_id or None,
            )
            return WriteResult(path=canonical)
        except (ValueError, PermissionError) as exc:
            return WriteResult(error=str(exc))

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=True)
        except (ValueError, PermissionError) as exc:
            return EditResult(error=str(exc))
        fdata = await asyncio.to_thread(self._load_file_data_sync, scope, scope_id, fname)
        if fdata is None:
            if not old_string:
                wres = await self.awrite(file_path, new_string)
                if wres.error:
                    return EditResult(error=wres.error)
                return EditResult(path=f"/memory/{scope}/{fname}", occurrences=1)
            return EditResult(error=f"Error: File '/memory/{scope}/{fname}' not found")
        current_text = file_data_to_string(cast(FileData, fdata))
        replaced = perform_string_replacement(current_text, old_string, new_string, replace_all)
        if isinstance(replaced, str):
            return EditResult(error=replaced)
        updated_text, count = replaced
        wres = await self.awrite(file_path, updated_text)
        if wres.error:
            return EditResult(error=wres.error)
        return EditResult(path=f"/memory/{scope}/{fname}", occurrences=count)

    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=True)
        except (ValueError, PermissionError) as exc:
            return EditResult(error=str(exc))
        fdata = self._load_file_data_sync(scope, scope_id, fname)
        if fdata is None:
            return EditResult(error=f"Error: File '/memory/{scope}/{fname}' not found")
        current_text = file_data_to_string(cast(FileData, fdata))
        replaced = perform_string_replacement(current_text, old_string, new_string, replace_all)
        if isinstance(replaced, str):
            return EditResult(error=replaced)
        updated_text, count = replaced
        wres = self.write(file_path, updated_text)
        if wres.error:
            return EditResult(error=wres.error)
        return EditResult(path=f"/memory/{scope}/{fname}", occurrences=count)

    def delete(self, file_path: str) -> DeleteResult:
        try:
            scope, scope_id, fname = self._resolve_subpath(file_path, for_write=True)
        except (ValueError, PermissionError) as exc:
            return DeleteResult(error=str(exc))
        existed = delete_memory_file_sync(
            self._store, ws=self._ws, scope=scope, scope_id=scope_id, file_name=fname
        )
        if not existed:
            return DeleteResult(error=f"File '/memory/{scope}/{fname}' not found")
        return DeleteResult(path=f"/memory/{scope}/{fname}")

    async def adelete(self, file_path: str) -> DeleteResult:
        return await asyncio.to_thread(self.delete, file_path)

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        files = self._load_all_visible_files_sync()
        norm_p = posixpath.normpath("/" + (path or "/").strip().lstrip("/"))
        if norm_p.startswith("/memory"):
            norm_p = norm_p[len("/memory") :] or "/"
        pref = norm_p.rstrip("/") + "/" if norm_p != "/" else "/"
        matched: list[FileInfo] = []
        flags = wcglob.GLOBSTAR | wcglob.BRACE | wcglob.SPLIT
        for fpath, fval in sorted(files.items()):
            if norm_p != "/" and not (fpath == norm_p or fpath.startswith(pref)):
                continue
            rel = fpath[len(pref) :] if norm_p != "/" else fpath.lstrip("/")
            if wcglob.globmatch(rel, pattern, flags=flags) or wcglob.globmatch(fpath, pattern, flags=flags):
                txt = file_data_to_string(cast(FileData, fval)) if isinstance(fval.get("content"), (list, str)) else ""
                matched.append(
                    FileInfo(
                        path=fpath,
                        is_dir=False,
                        size=len(txt.encode()),
                        modified_at=str(fval.get("modified_at") or ""),
                    )
                )
        return GlobResult(matches=matched)

    async def aglob(self, pattern: str, path: str | None = None) -> GlobResult:
        return await asyncio.to_thread(self.glob, pattern, path)

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
    ) -> GrepResult:
        files = self._load_all_visible_files_sync()
        norm_p = "/"
        if path:
            norm_p = posixpath.normpath("/" + path.strip().lstrip("/"))
            if norm_p.startswith("/memory"):
                norm_p = norm_p[len("/memory") :] or "/"
        return grep_matches_from_files(files, pattern, norm_p, glob, max_count=max_count)

    async def agrep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
    ) -> GrepResult:
        return await asyncio.to_thread(
            lambda: self.grep(pattern, path, glob, max_count=max_count)
        )

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        out: list[FileUploadResponse] = []
        for path, raw_bytes in files:
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                out.append(FileUploadResponse(path=path, error="invalid_path"))
                continue
            wres = self.write(path, text)
            out.append(FileUploadResponse(path=path, error="permission_denied" if wres.error else None))
        return out

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        out: list[FileUploadResponse] = []
        for path, raw_bytes in files:
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                out.append(FileUploadResponse(path=path, error="invalid_path"))
                continue
            wres = await self.awrite(path, text)
            out.append(FileUploadResponse(path=path, error="permission_denied" if wres.error else None))
        return out


async def consolidate_compacted_memories(
    store: Store,
    http: httpx.AsyncClient,
    *,
    ws: str,
    user_id: str,
    human_texts: Sequence[str],
    run: Row | None = None,
    budget: RunBudget | None = None,
    telemetry: RunTelemetry | None = None,
) -> bool:
    """`DM-9`: Score compacted private-thread user statements (`noul >= 0.70`) and apply `ADD | UPDATE | NOOP`."""
    if not user_id or not human_texts:
        return False

    candidates: list[str] = []
    for raw_t in human_texts:
        scrubbed = redaction.redact_text(str(raw_t or "")).strip()
        if not scrubbed or len(scrubbed) < 10:
            continue
        first_line = " ".join(scrubbed.split())[:280]
        if first_line not in candidates:
            candidates.append(first_line)
        if len(candidates) >= 4:
            break
    if not candidates:
        return False

    def _load_existing_notes() -> list[str]:
        pref = memory_store_prefix(ws, "user", user_id)
        with store.connection() as db:
            row = db.execute(
                "SELECT value FROM store WHERE prefix = %s AND key = 'notes.md'",
                (pref,),
            ).fetchone()
        if row is None or not isinstance(row["value"], Mapping) or bool(row["value"].get("deleted")):
            return []
        text = file_data_to_string(cast(FileData, dict(row["value"])))
        return [
            line.lstrip("-* ").strip()
            for line in text.splitlines()
            if line.strip().startswith(("-", "*")) and line.lstrip("-* ").strip()
        ]

    existing_bullets = await asyncio.to_thread(_load_existing_notes)
    questions: dict[str, dict[str, Any]] = {}
    for idx, cand in enumerate(candidates):
        questions[f"worth_{idx}"] = {
            "type": "noul",
            "question": (
                f"Does statement #{idx + 1} express a durable long-term user preference, role, "
                f"format convention, or standing constraint worth remembering across future conversations "
                f"(rather than transient small talk or a one-off task)? Statement: {cand}"
            ),
        }
        questions[f"op_{idx}"] = {
            "type": "choice",
            "question": (
                f"Compared against existing saved user notes, should statement #{idx + 1} be "
                f"ADD (new durable preference), UPDATE (revises/supersedes an existing note), or "
                f"NOOP (already covered or not durable)?"
            ),
            "choices": ["ADD", "UPDATE", "NOOP"],
        }

    existing_block = "\n".join(f"- {b}" for b in existing_bullets[:20]) or "(none)"
    cand_block = "\n".join(f"{idx + 1}. {c}" for idx, c in enumerate(candidates))
    decision_input = (
        f"Existing saved user notes:\n{existing_block}\n\n"
        f"Candidate compacted user statements:\n{cand_block}"
    )

    batch = await decision_model.evaluate_workspace_decisions(
        store,
        http,
        ws=ws,
        input_text=decision_input,
        questions=questions,
        run=run,
        budget=budget,
        telemetry=telemetry,
        purpose="dm9_memory_consolidation",
    )
    if batch is None:
        return False

    updated_bullets = list(existing_bullets)
    changed = False
    for idx, cand in enumerate(candidates):
        noul_res = batch.nouls.get(f"worth_{idx}")
        op_res = batch.choices.get(f"op_{idx}")
        if noul_res is None or noul_res.noul < 0.70:
            continue
        action = op_res.choice if op_res is not None else "ADD"
        if action == "NOOP":
            continue
        if action == "UPDATE" and updated_bullets:
            # Replace the bullet sharing the highest token overlap, or append if none overlap
            cand_toks = set(extract_index_tokens(cand))
            best_i = -1
            best_overlap = 0
            for b_idx, existing in enumerate(updated_bullets):
                ov = len(cand_toks & set(extract_index_tokens(existing)))
                if ov > best_overlap:
                    best_overlap = ov
                    best_i = b_idx
            if best_i >= 0:
                if updated_bullets[best_i] != cand:
                    updated_bullets[best_i] = cand
                    changed = True
                continue
        if cand not in updated_bullets:
            updated_bullets.append(cand)
            changed = True

    if not changed:
        return False

    rendered = "# Consolidated User Notes\n\n" + "\n".join(f"- {b}" for b in updated_bullets[-40:]) + "\n"
    with contextlib.suppress(Exception):
        await write_and_index_memory_file(
            store,
            http,
            ws=ws,
            scope="user",
            scope_id=user_id,
            file_name="notes.md",
            raw_content=rendered,
            run=run,
            budget=budget,
            telemetry=telemetry,
            author_user=user_id,
        )
        return True
    return False
