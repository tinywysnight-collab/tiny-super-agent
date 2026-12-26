"""Workspace model connections and immutable provider bindings for execution."""

import ipaddress
import json
import os
import re
import threading
import weakref
from collections.abc import Callable, Iterable
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import InvalidToken
from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field, SecretStr

from . import deployment
from .db import TxConn, jsonb
from .store import Problem, Row, Store
from .web_fetch import (
    _BLOCKED_HOST_EXACT,
    _BLOCKED_HOST_SUFFIXES,
    PinnedAsyncTransport,
    is_allowed_public_ip,
)

DEFAULT_CONTEXT_WINDOW = 128000
ConnectionKind = Literal["chat", "image", "decision", "embedding"]
VALID_KINDS: tuple[str, ...] = ("chat", "image", "decision", "embedding")
ModelProtocol = Literal["openai", "anthropic", "gemini"]
VALID_PROTOCOLS: tuple[str, ...] = ("openai", "anthropic", "gemini")
InputModality = Literal["image", "pdf", "pdf_text"]
VALID_INPUT_MEDIA: tuple[str, ...] = ("image", "pdf", "pdf_text")
_LOOPBACK_MODEL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})


def _normalize_model_host(raw_host: str) -> str:
    cleaned = raw_host.strip().rstrip(".").lower()
    try:
        return ipaddress.ip_address(cleaned).compressed
    except ValueError:
        return cleaned


def _parse_allowed_model_hosts() -> set[tuple[str, int | None]]:
    raw = os.getenv("AGENTOS_MODEL_ALLOWED_HOSTS", "")
    allowed: set[tuple[str, int | None]] = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        host_part = item
        port_val: int | None = None
        if item.startswith("["):
            end_b = item.find("]")
            if end_b <= 1:
                continue
            host_part = item[1:end_b]
            rest = item[end_b + 1 :]
            if rest.startswith(":"):
                if not rest[1:].isdigit():
                    continue
                port_val = int(rest[1:])
            elif rest:
                continue
        elif item.count(":") == 1:
            left, right = item.rsplit(":", 1)
            if right.isdigit():
                host_part = left
                port_val = int(right)
        if port_val is not None and not (1 <= port_val <= 65535):
            continue
        norm = _normalize_model_host(host_part)
        if norm:
            allowed.add((norm, port_val))
    return allowed


def validate_model_base_url(raw_url: str, *, allow_query_path: bool = False) -> tuple[str, bool]:
    """Validate a model URL and return `(cleaned_url, use_direct_transport)`."""
    base = raw_url.rstrip("/") if not allow_query_path else raw_url
    if not base or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in base):
        raise Problem(422, "invalid_model_url")
    try:
        parsed = urlsplit(base)
        explicit_port = parsed.port
    except ValueError:
        raise Problem(422, "invalid_model_url") from None
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or parsed.fragment
        or (not allow_query_path and bool(parsed.query))
    ):
        raise Problem(422, "invalid_model_url")
    norm_host = _normalize_model_host(parsed.hostname)
    eff_port = explicit_port if explicit_port is not None else (443 if parsed.scheme == "https" else 80)
    allowed = _parse_allowed_model_hosts()
    is_allowlisted = (norm_host, None) in allowed or (norm_host, eff_port) in allowed
    if norm_host in _LOOPBACK_MODEL_HOSTS:
        if deployment.deployed() and not is_allowlisted:
            raise Problem(422, "invalid_model_url")
        if parsed.scheme in ("http", "https"):
            return base, True
        raise Problem(422, "invalid_model_url")
    if parsed.scheme != "https":
        raise Problem(422, "invalid_model_url")
    if is_allowlisted:
        return base, True
    try:
        ip_obj = ipaddress.ip_address(norm_host)
    except ValueError:
        try:
            idna = norm_host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise Problem(422, "invalid_model_url") from None
        blocked_suffixes = (
            (*_BLOCKED_HOST_SUFFIXES, ".svc", ".cluster.local")
            if deployment.deployed()
            else (".internal", ".svc", ".cluster.local")
        )
        if (
            not idna
            or len(idna) > 253
            or "." not in idna
            or idna in _BLOCKED_HOST_EXACT
            or idna in ("svc", "cluster.local")
            or idna.endswith(blocked_suffixes)
        ):
            raise Problem(422, "invalid_model_url")
    else:
        if not is_allowed_public_ip(ip_obj):
            raise Problem(422, "invalid_model_url")
    return base, False


class _ModelRoutingTransport(httpx.AsyncBaseTransport):
    """Route loopback/allowlisted model requests directly and pin external HTTPS model hosts to public IPs."""

    def __init__(self) -> None:
        self._direct = httpx.AsyncHTTPTransport(trust_env=False)
        self._pinned = PinnedAsyncTransport(allow_any_port=True)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            _, use_direct = validate_model_base_url(str(request.url), allow_query_path=True)
            if use_direct:
                return await self._direct.handle_async_request(request)
            return await self._pinned.handle_async_request(request)
        except Problem as exc:
            raise httpx.ConnectError(f"model_endpoint_blocked:{exc.code}", request=request) from exc

    async def aclose(self) -> None:
        await self._direct.aclose()
        await self._pinned.aclose()


_SAFE_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ROUTING_TRANSPORT_LOCK = threading.Lock()
_ROUTING_TRANSPORT_CACHE: weakref.WeakKeyDictionary[
    httpx.AsyncBaseTransport, dict[str, _ModelRoutingTransport]
] = weakref.WeakKeyDictionary()


def validate_gemini_model_name(model_name: str) -> str:
    cleaned = model_name.strip().removeprefix("models/")
    if not _SAFE_GEMINI_MODEL_RE.fullmatch(cleaned):
        raise Problem(422, "invalid_model_name")
    return cleaned


def wrap_model_transport(inner: httpx.AsyncBaseTransport) -> httpx.AsyncBaseTransport:
    if isinstance(inner, httpx.AsyncHTTPTransport):
        from .web_fetch import parse_worker_web_dns_mode

        dns_mode = parse_worker_web_dns_mode()
        with _ROUTING_TRANSPORT_LOCK:
            by_mode = _ROUTING_TRANSPORT_CACHE.get(inner)
            if by_mode is None:
                by_mode = {}
                _ROUTING_TRANSPORT_CACHE[inner] = by_mode
            cached = by_mode.get(dns_mode)
            if cached is None:
                cached = _ModelRoutingTransport()
                by_mode[dns_mode] = cached
            return cached
    return inner


def normalize_kind(raw: Any) -> ConnectionKind:
    val = str(raw or "chat").strip().lower()
    if val == "image":
        return "image"
    if val == "decision":
        return "decision"
    if val == "embedding":
        return "embedding"
    return "chat"


def normalize_protocol(raw: Any) -> ModelProtocol:
    val = str(raw or "openai").strip().lower()
    if val == "anthropic":
        return "anthropic"
    if val == "gemini":
        return "gemini"
    return "openai"


def normalize_input_media(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw) if raw.strip().startswith("[") else []
        except ValueError:
            parsed = []
        items: Iterable[Any] = parsed if isinstance(parsed, list) else ()
    elif isinstance(raw, Iterable):
        items = raw
    else:
        return []
    found = {str(x) for x in items if str(x) in VALID_INPUT_MEDIA}
    return [m for m in VALID_INPUT_MEDIA if m in found]


class ConnectionInput(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    kind: ConnectionKind = "chat"
    protocol: ModelProtocol = "openai"
    base_url: str
    model: str = Field(min_length=1, max_length=180)
    api_key: SecretStr | None = None
    context_window: int | None = Field(default=None, ge=128, le=10_000_000)
    input_media: list[InputModality] = Field(default_factory=list)
    default: bool = False
    input_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    cached_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)


def catalog(db: TxConn, ws: str) -> list[Row]:
    return [
        dict(row)
        | {
            "kind": normalize_kind(row.get("kind")),
            "protocol": normalize_protocol(row.get("protocol")),
            "input_media": normalize_input_media(row.get("input_media")),
        }
        for row in db.execute(
            """
        SELECT c.id, v.name,
               COALESCE(v.kind, 'chat') AS kind,
               COALESCE(v.protocol, 'openai') AS protocol,
               v.base_url, v.model,
               COALESCE(v.context_window, 128000) AS context_window,
               COALESCE(v.input_media, '[]'::jsonb) AS input_media,
               p.input_rate, p.cached_rate, p.output_rate,
               v.secret IS NOT NULL AS configured,
               EXISTS(
                   SELECT 1 FROM workspace_model_defaults d
                   WHERE d.ws = c.ws AND d.connection = c.id
               ) AS is_default,
               EXISTS(
                   SELECT 1 FROM workspace_decision_defaults dd
                   WHERE dd.ws = c.ws AND dd.connection = c.id
               ) AS is_decision_default,
               EXISTS(
                   SELECT 1 FROM workspace_embedding_defaults ed
                   WHERE ed.ws = c.ws AND ed.connection = c.id
               ) AS is_embedding_default
        FROM model_connections c
        JOIN model_connection_revisions v ON v.revision = c.current_revision
        LEFT JOIN model_revision_prices p ON p.revision = v.revision
        WHERE c.ws = %s
        ORDER BY v.name, c.id""",
            (ws,),
        )
    ]


def _effective_version_for_model_lookup(
    db: TxConn,
    ws: str,
    agent: str | None,
    version: int | None,
    *,
    exact_version: bool = False,
) -> int | None:
    if agent is None:
        return None
    if exact_version and version is not None:
        return int(version)
    from .store_types import _table_exists_in_current_schema

    if _table_exists_in_current_schema(db, "agent_rollouts"):
        ro = db.execute(
            """SELECT stable_version, candidate_version
               FROM agent_rollouts
               WHERE ws = %s AND agent = %s""",
            (ws, agent),
        ).fetchone()
        if ro is not None:
            if (
                version is not None
                and ro["candidate_version"] is not None
                and int(version) == int(ro["candidate_version"])
            ):
                return int(ro["candidate_version"])
            return int(ro["stable_version"])
    return int(version) if (exact_version and version is not None) else None


def resolve(
    db: TxConn,
    ws: str,
    default: str,
    agent: str | None = None,
    version: int | None = None,
    *,
    exact_version: bool = False,
) -> Row:
    from .store import Problem

    eff_ver = _effective_version_for_model_lookup(
        db, ws, agent, version, exact_version=exact_version
    )
    choice = (
        db.execute(
            """
        SELECT v.model, m.connection
        FROM versions v
        JOIN agents a ON a.id = v.agent
        LEFT JOIN version_model_connections m USING (agent, version)
        WHERE v.agent = %s AND a.ws = %s AND (%s::integer IS NULL OR v.version = %s)
        ORDER BY v.version DESC
        LIMIT 1""",
            (agent, ws, eff_ver, eff_ver),
        ).fetchone()
        if agent is not None
        else None
    )
    conn = choice["connection"] if choice else None
    if choice and choice["model"] and not conn:
        return {
            "model": choice["model"],
            "revision": None,
            "kind": "chat",
            "protocol": "openai",
            "context_window": DEFAULT_CONTEXT_WINDOW,
        }
    row = db.execute(
        """SELECT v.model, v.revision,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol,
                  COALESCE(v.context_window, 128000) AS context_window
        FROM model_connections c
        JOIN model_connection_revisions v ON v.revision = c.current_revision
        WHERE c.ws = %s
          AND c.id = COALESCE(%s, (SELECT connection FROM workspace_model_defaults WHERE ws = %s))""",
        (ws, conn, ws),
    ).fetchone()
    if row and normalize_kind(row.get("kind")) != "chat":
        raise Problem(422, "invalid_model_connection_kind")
    return (
        dict(row)
        | {
            "kind": "chat",
            "protocol": normalize_protocol(row.get("protocol")),
        }
        if row
        else {
            "model": default,
            "revision": None,
            "kind": "chat",
            "protocol": "openai",
            "context_window": DEFAULT_CONTEXT_WINDOW,
        }
    )


def resolve_image(
    db: TxConn,
    ws: str,
    agent: str,
    version: int | None = None,
    *,
    exact_version: bool = False,
) -> Row | None:
    from .store import Problem

    eff_ver = (
        int(version)
        if version is not None
        else _effective_version_for_model_lookup(
            db, ws, agent, None, exact_version=exact_version
        )
    )
    row = db.execute(
        """SELECT p.image_connection,
                  v.revision, v.model, v.name AS connection_name,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol,
                  COALESCE(v.input_media, '[]'::jsonb) AS input_media
           FROM versions ver
           JOIN agents a ON a.id = ver.agent
           LEFT JOIN version_reasoning_policy p
             ON p.agent = ver.agent AND p.version = ver.version
           LEFT JOIN model_connections c
             ON c.id = p.image_connection AND c.ws = a.ws
           LEFT JOIN model_connection_revisions v
             ON v.revision = c.current_revision
           WHERE ver.agent = %s AND a.ws = %s AND (%s::integer IS NULL OR ver.version = %s)
           ORDER BY ver.version DESC
           LIMIT 1""",
        (agent, ws, eff_ver, eff_ver),
    ).fetchone()
    if row is None or not row["image_connection"]:
        return None
    if (
        row["revision"] is None
        or normalize_kind(row.get("kind")) != "image"
        or normalize_protocol(row.get("protocol")) != "gemini"
    ):
        raise Problem(422, "invalid_model_connection_kind")
    return {
        "revision": int(row["revision"]),
        "model": str(row["model"]),
        "kind": "image",
        "protocol": "gemini",
        "input_media": normalize_input_media(row.get("input_media")),
        "connection_id": str(row["image_connection"]),
        "connection_name": str(row["connection_name"]),
    }


def resolve_decision(db: TxConn, ws: str) -> Row | None:
    """Resolve the active workspace-default Gemini Decision model connection, if configured."""
    row = db.execute(
        """SELECT c.id AS connection_id, v.revision, v.name AS connection_name,
                  v.base_url, v.model,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol
           FROM workspace_decision_defaults dd
           JOIN model_connections c ON c.id = dd.connection AND c.ws = dd.ws
           JOIN model_connection_revisions v ON v.revision = c.current_revision
           WHERE dd.ws = %s""",
        (ws,),
    ).fetchone()
    if row is None:
        return None
    if normalize_kind(row.get("kind")) != "decision" or normalize_protocol(row.get("protocol")) != "gemini":
        return None
    return {
        "connection_id": str(row["connection_id"]),
        "connection_name": str(row["connection_name"]),
        "revision": int(row["revision"]),
        "base_url": str(row["base_url"]),
        "model": str(row["model"]).strip().removeprefix("models/"),
        "kind": "decision",
        "protocol": "gemini",
    }


def resolve_embedding(db: TxConn, ws: str) -> Row | None:
    """Resolve the active workspace embedding connection, falling back to auto-reused Gemini or official OpenAI."""
    explicit = db.execute(
        """SELECT c.id AS connection_id, v.revision, v.name AS connection_name,
                  v.base_url, v.model, v.secret IS NOT NULL AS configured,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol
           FROM workspace_embedding_defaults ed
           JOIN model_connections c ON c.id = ed.connection AND c.ws = ed.ws
           JOIN model_connection_revisions v ON v.revision = c.current_revision
           WHERE ed.ws = %s""",
        (ws,),
    ).fetchone()
    if explicit is not None:
        e_kind = normalize_kind(explicit.get("kind"))
        e_proto = normalize_protocol(explicit.get("protocol"))
        if e_kind == "embedding" and e_proto in ("gemini", "openai"):
            raw_m = str(explicit["model"]).strip()
            clean_m = raw_m.removeprefix("models/") if e_proto == "gemini" else raw_m
            return {
                "connection_id": str(explicit["connection_id"]),
                "connection_name": str(explicit["connection_name"]),
                "revision": int(explicit["revision"]),
                "base_url": str(explicit["base_url"]),
                "model": clean_m,
                "kind": "embedding",
                "protocol": e_proto,
                "configured": bool(explicit["configured"]),
                "source": "explicit",
            }

    candidates = db.execute(
        """SELECT c.id AS connection_id, v.revision, v.name AS connection_name,
                  v.base_url, v.model, v.secret IS NOT NULL AS configured,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol,
                  EXISTS(
                      SELECT 1 FROM workspace_model_defaults d
                      WHERE d.ws = c.ws AND d.connection = c.id
                  ) AS is_chat_def,
                  EXISTS(
                      SELECT 1 FROM workspace_decision_defaults dd
                      WHERE dd.ws = c.ws AND dd.connection = c.id
                  ) AS is_dec_def
           FROM model_connections c
           JOIN model_connection_revisions v ON v.revision = c.current_revision
           WHERE c.ws = %s
           ORDER BY v.revision ASC""",
        (ws,),
    ).fetchall()

    # 1. Explicit non-default kind="embedding" if exactly configured
    for cand in candidates:
        c_kind = normalize_kind(cand.get("kind"))
        c_proto = normalize_protocol(cand.get("protocol"))
        if c_kind == "embedding" and c_proto in ("gemini", "openai") and cand["configured"]:
            raw_m = str(cand["model"]).strip()
            return {
                "connection_id": str(cand["connection_id"]),
                "connection_name": str(cand["connection_name"]),
                "revision": int(cand["revision"]),
                "base_url": str(cand["base_url"]),
                "model": raw_m.removeprefix("models/") if c_proto == "gemini" else raw_m,
                "kind": "embedding",
                "protocol": c_proto,
                "configured": True,
                "source": "explicit",
            }

    # 2. Zero-config auto-reuse of an active configured official Gemini connection -> gemini-embedding-001
    gemini_cands = [
        c
        for c in candidates
        if normalize_protocol(c.get("protocol")) == "gemini"
        and bool(c["configured"])
        and _normalize_model_host(urlsplit(str(c["base_url"])).hostname or "")
        == "generativelanguage.googleapis.com"
    ]
    if gemini_cands:
        gemini_cands.sort(
            key=lambda r: (
                0
                if r["is_chat_def"]
                else (1 if r["is_dec_def"] else (2 if normalize_kind(r.get("kind")) != "image" else 3)),
                int(r["revision"]),
            )
        )
        chosen = gemini_cands[0]
        return {
            "connection_id": str(chosen["connection_id"]),
            "connection_name": str(chosen["connection_name"]),
            "revision": int(chosen["revision"]),
            "base_url": str(chosen["base_url"]),
            "model": "gemini-embedding-001",
            "kind": "embedding",
            "protocol": "gemini",
            "configured": bool(chosen["configured"]),
            "source": "auto_reuse",
        }

    # 3. Zero-config auto-reuse of an official OpenAI connection -> text-embedding-3-small
    openai_cands = [
        c
        for c in candidates
        if normalize_protocol(c.get("protocol")) == "openai"
        and bool(c["configured"])
        and _normalize_model_host(urlsplit(str(c["base_url"])).hostname or "") == "api.openai.com"
    ]
    if openai_cands:
        openai_cands.sort(key=lambda r: (0 if r["is_chat_def"] else 1, int(r["revision"])))
        chosen = openai_cands[0]
        return {
            "connection_id": str(chosen["connection_id"]),
            "connection_name": str(chosen["connection_name"]),
            "revision": int(chosen["revision"]),
            "base_url": str(chosen["base_url"]),
            "model": "text-embedding-3-small",
            "kind": "embedding",
            "protocol": "openai",
            "configured": True,
            "source": "auto_reuse",
        }
    return None


def bind(
    db: TxConn,
    run: str,
    stage: str,
    setting: Row,
    agent: str | None = None,
    version: int | None = None,
    *,
    image_version: int | None = None,
    exact_version: bool = False,
) -> None:
    from .store import Problem

    rev_id = setting.get("revision")
    if rev_id is not None:
        rev_meta = db.execute(
            """SELECT COALESCE(kind, 'chat') AS kind,
                      COALESCE(protocol, 'openai') AS protocol
               FROM model_connection_revisions
               WHERE revision = %s""",
            (rev_id,),
        ).fetchone()
        if rev_meta is None:
            raise Problem(422, "invalid_model_connection")
        rev_kind = normalize_kind(rev_meta["kind"])
        rev_proto = normalize_protocol(rev_meta["protocol"])
        if stage == "image_gen":
            if rev_kind != "image" or rev_proto != "gemini":
                raise Problem(422, "invalid_model_connection_kind")
        elif stage == "decision":
            if rev_kind != "decision" or rev_proto != "gemini":
                raise Problem(422, "invalid_model_connection_kind")
        elif stage == "embedding":
            if rev_kind != "embedding" or rev_proto not in ("gemini", "openai"):
                raise Problem(422, "invalid_model_connection_kind")
        elif rev_kind != "chat":
            raise Problem(422, "invalid_model_connection_kind")

    db.execute(
        """INSERT INTO run_model_bindings (run, stage, revision, model)
           VALUES (%s, %s, %s, %s)
           ON CONFLICT (run, stage) DO UPDATE
           SET revision = EXCLUDED.revision, model = EXCLUDED.model""",
        (run, stage, rev_id, setting["model"]),
    )
    fallback_stage = (
        "fallback"
        if stage == "agent"
        else f"sub_fallback:{stage.removeprefix('sub:')}"
        if stage.startswith("sub:")
        else None
    )
    if fallback_stage is not None:
        ctx_row = db.execute(
            """SELECT t.ws, COALESCE(%s::text, t.agent_id) AS eff_agent
               FROM runs r
               JOIN tasks t ON t.id = r.task
               WHERE r.id = %s""",
            (agent, run),
        ).fetchone()
        eff_fb_agent = (
            str(ctx_row["eff_agent"])
            if (ctx_row is not None and ctx_row["eff_agent"] is not None)
            else None
        )
        eff_fb_ver = (
            _effective_version_for_model_lookup(
                db,
                str(ctx_row["ws"]),
                eff_fb_agent,
                version,
                exact_version=exact_version,
            )
            if (ctx_row is not None and eff_fb_agent is not None)
            else None
        )
        fb_row = db.execute(
            """SELECT p.fallback_connection,
                      v.revision, v.model,
                      COALESCE(v.kind, 'chat') AS kind
               FROM runs r
               JOIN tasks t ON t.id = r.task
               JOIN version_reasoning_policy p
                 ON p.agent = COALESCE(%s::text, t.agent_id)
                AND p.version = COALESCE(
                    %s::integer,
                    (SELECT ar.stable_version FROM agent_rollouts ar
                     WHERE ar.ws = t.ws AND ar.agent = COALESCE(%s::text, t.agent_id)),
                    (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent = COALESCE(%s::text, t.agent_id))
                )
               LEFT JOIN model_connections c ON c.id = p.fallback_connection AND c.ws = t.ws
               LEFT JOIN model_connection_revisions v ON v.revision = c.current_revision
               WHERE r.id = %s""",
            (agent, eff_fb_ver, agent, agent, run),
        ).fetchone()
        if fb_row is not None and fb_row["fallback_connection"] is not None:
            if fb_row["revision"] is None or normalize_kind(fb_row["kind"]) != "chat":
                raise Problem(422, "invalid_model_connection_kind")
            if int(fb_row["revision"]) != rev_id:
                db.execute(
                    """INSERT INTO run_model_bindings (run, stage, revision, model)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (run, stage) DO UPDATE
                       SET revision = EXCLUDED.revision, model = EXCLUDED.model""",
                    (run, fallback_stage, int(fb_row["revision"]), str(fb_row["model"])),
                )
    if stage == "agent":
        eff_image_ver = image_version if image_version is not None else version
        img_row = db.execute(
            """SELECT p.image_connection,
                      v.revision, v.model,
                      COALESCE(v.kind, 'chat') AS kind,
                      COALESCE(v.protocol, 'openai') AS protocol
               FROM runs r
               JOIN tasks t ON t.id = r.task
               LEFT JOIN version_reasoning_policy p
                 ON p.agent = COALESCE(%s::text, t.agent_id)
                AND p.version = COALESCE(
                    %s::integer,
                    (SELECT ar.stable_version FROM agent_rollouts ar
                     WHERE ar.ws = t.ws AND ar.agent = COALESCE(%s::text, t.agent_id)),
                    (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent = COALESCE(%s::text, t.agent_id))
                )
               LEFT JOIN model_connections c ON c.id = p.image_connection AND c.ws = t.ws
               LEFT JOIN model_connection_revisions v ON v.revision = c.current_revision
               WHERE r.id = %s""",
            (agent, eff_image_ver, agent, agent, run),
        ).fetchone()
        if img_row is None or img_row["image_connection"] is None:
            db.execute(
                "DELETE FROM run_model_bindings WHERE run = %s AND stage = 'image_gen'",
                (run,),
            )
        else:
            if (
                img_row["revision"] is None
                or normalize_kind(img_row["kind"]) != "image"
                or normalize_protocol(img_row["protocol"]) != "gemini"
            ):
                raise Problem(422, "invalid_model_connection_kind")
            db.execute(
                """INSERT INTO run_model_bindings (run, stage, revision, model)
                   VALUES (%s, 'image_gen', %s, %s)
                   ON CONFLICT (run, stage) DO UPDATE
                   SET revision = EXCLUDED.revision, model = EXCLUDED.model""",
                (run, int(img_row["revision"]), str(img_row["model"])),
            )


def binding(db: TxConn, run: str, stage: str) -> Row:
    row = db.execute(
        """SELECT b.model, b.revision,
                  COALESCE(v.kind, 'chat') AS kind,
                  COALESCE(v.protocol, 'openai') AS protocol,
                  COALESCE(v.context_window, 128000) AS context_window,
                  COALESCE(v.input_media, '[]'::jsonb) AS input_media,
                  v.name AS connection_name, v.connection AS connection_id
        FROM run_model_bindings b
        LEFT JOIN model_connection_revisions v USING (revision)
        WHERE b.run = %s AND b.stage = %s""",
        (run, stage),
    ).fetchone()
    if not row:
        return {}
    out = dict(row)
    default_kind: ConnectionKind = (
        "image"
        if stage == "image_gen"
        else ("decision" if stage == "decision" else ("embedding" if stage == "embedding" else "chat"))
    )
    out["kind"] = (
        normalize_kind(out.get("kind")) if out.get("revision") is not None else default_kind
    )
    out["protocol"] = (
        normalize_protocol(out.get("protocol")) if out.get("revision") is not None else "openai"
    )
    out["input_media"] = (
        normalize_input_media(out.get("input_media")) if out.get("revision") is not None else []
    )
    return out


def provider(store: Store, revision: int) -> tuple[str, str | None]:
    from .crypto import decrypt_secret
    from .store import Problem, one

    with store.connection() as db:
        row = one(
            db,
            "SELECT base_url, secret FROM model_connection_revisions WHERE revision = %s",
            (revision,),
        )
    try:
        key = (
            decrypt_secret(bytes(row["secret"]), context="model_connections")
            if row["secret"]
            else None
        )
    except InvalidToken:
        raise Problem(503, "credential_key_invalid") from None
    return str(row["base_url"]), key


def mount(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    from .store import Problem, agent_catalog_changed, one

    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/model-connections")
    @app.get("/api/models")
    def choices(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        with store.connection() as db:
            return catalog(db, user["ws"])

    def save(user: Row, body: ConnectionInput, cid: str | None) -> Row:
        from .crypto import encrypt_secret

        if {"pdf", "pdf_text"}.issubset(body.input_media):
            raise Problem(422, "invalid_input")
        window = body.context_window if body.context_window is not None else DEFAULT_CONTEXT_WINDOW
        base, _ = validate_model_base_url(body.base_url)
        raw_api_key = body.api_key.get_secret_value() if body.api_key is not None else ""
        has_replacement_key = bool(raw_api_key)
        secret: bytes | None = (
            encrypt_secret(raw_api_key, context="model_connections")
            if has_replacement_key
            else None
        )
        ws = user["ws"]
        with store.connection(True) as db:
            rates = {
                name: getattr(body, name)
                for name in ("input_rate", "cached_rate", "output_rate")
            }
            kind: ConnectionKind = body.kind
            protocol: str = body.protocol
            model_name: str = body.model
            media_list = normalize_input_media(body.input_media)
            is_new = cid is None
            if is_new:
                if kind == "image":
                    if protocol != "gemini":
                        raise Problem(422, "image_protocol_unsupported")
                    if body.default:
                        raise Problem(422, "image_connection_cannot_be_default")
                    if any(m != "image" for m in media_list):
                        raise Problem(422, "invalid_input")
                elif kind == "decision":
                    if protocol != "gemini":
                        raise Problem(422, "decision_protocol_unsupported")
                    if media_list:
                        raise Problem(422, "invalid_input")
                elif kind == "embedding":
                    if protocol not in ("gemini", "openai"):
                        raise Problem(422, "embedding_protocol_unsupported")
                    if media_list:
                        raise Problem(422, "invalid_input")
                if protocol == "gemini":
                    model_name = validate_gemini_model_name(body.model)
                cid = uuid4().hex
                db.execute("INSERT INTO model_connections (id, ws, current_revision) VALUES (%s, %s, 0)", (cid, ws))
            else:
                db.execute(
                    "SELECT id FROM model_connections WHERE id = %s AND ws = %s FOR UPDATE",
                    (cid, ws),
                )
                old = one(
                    db,
                    """SELECT v.secret, v.base_url,
                              COALESCE(v.kind, 'chat') AS kind,
                              COALESCE(v.protocol, 'openai') AS protocol,
                              COALESCE(v.context_window, 128000) AS context_window,
                              COALESCE(v.input_media, '[]'::jsonb) AS input_media,
                              p.input_rate, p.cached_rate, p.output_rate
                    FROM model_connections c
                    JOIN model_connection_revisions v ON v.revision = c.current_revision
                    LEFT JOIN model_revision_prices p ON p.revision = v.revision
                    WHERE c.id = %s AND c.ws = %s""",
                    (cid, ws),
                )
                if "kind" not in body.model_fields_set:
                    kind = normalize_kind(old["kind"])
                if "protocol" not in body.model_fields_set:
                    protocol = normalize_protocol(old["protocol"])
                if "context_window" not in body.model_fields_set:
                    window = old["context_window"]
                if "input_media" not in body.model_fields_set:
                    media_list = normalize_input_media(old["input_media"])
                in_chat_use = (
                    db.execute(
                        """SELECT 1
                           WHERE EXISTS (
                               SELECT 1 FROM workspace_model_defaults d
                               WHERE d.ws = %s AND d.connection = %s
                           )
                           OR EXISTS (
                               SELECT 1 FROM version_model_connections m
                               JOIN agents a ON a.id = m.agent
                               WHERE a.ws = %s AND m.connection = %s
                           )
                           OR EXISTS (
                               SELECT 1 FROM version_reasoning_policy p
                               JOIN agents a ON a.id = p.agent
                               WHERE a.ws = %s AND p.fallback_connection = %s
                           )""",
                        (ws, cid, ws, cid, ws, cid),
                    ).fetchone()
                    is not None
                )
                in_image_use = (
                    db.execute(
                        """SELECT 1 FROM version_reasoning_policy p
                           JOIN agents a ON a.id = p.agent
                           WHERE a.ws = %s AND p.image_connection = %s
                           LIMIT 1""",
                        (ws, cid),
                    ).fetchone()
                    is not None
                )
                in_decision_use = (
                    db.execute(
                        """SELECT 1 FROM workspace_decision_defaults dd
                           WHERE dd.ws = %s AND dd.connection = %s
                           LIMIT 1""",
                        (ws, cid),
                    ).fetchone()
                    is not None
                )
                in_embedding_use = (
                    db.execute(
                        """SELECT 1 FROM workspace_embedding_defaults ed
                           WHERE ed.ws = %s AND ed.connection = %s
                           LIMIT 1""",
                        (ws, cid),
                    ).fetchone()
                    is not None
                )
                if kind == "image":
                    if in_chat_use:
                        raise Problem(422, "connection_in_use_for_chat")
                    if in_decision_use:
                        raise Problem(422, "connection_in_use_for_decision")
                    if in_embedding_use:
                        raise Problem(422, "connection_in_use_for_embedding")
                    if protocol != "gemini":
                        raise Problem(422, "image_protocol_unsupported")
                    if body.default:
                        raise Problem(422, "image_connection_cannot_be_default")
                    if any(m != "image" for m in media_list):
                        raise Problem(422, "invalid_input")
                elif kind == "decision":
                    if in_chat_use:
                        raise Problem(422, "connection_in_use_for_chat")
                    if in_image_use:
                        raise Problem(422, "connection_in_use_for_image")
                    if in_embedding_use:
                        raise Problem(422, "connection_in_use_for_embedding")
                    if protocol != "gemini":
                        raise Problem(422, "decision_protocol_unsupported")
                    if media_list:
                        raise Problem(422, "invalid_input")
                elif kind == "embedding":
                    if in_chat_use:
                        raise Problem(422, "connection_in_use_for_chat")
                    if in_image_use:
                        raise Problem(422, "connection_in_use_for_image")
                    if in_decision_use:
                        raise Problem(422, "connection_in_use_for_decision")
                    if protocol not in ("gemini", "openai"):
                        raise Problem(422, "embedding_protocol_unsupported")
                    if media_list:
                        raise Problem(422, "invalid_input")
                else:
                    if in_image_use:
                        raise Problem(422, "connection_in_use_for_image")
                    if in_decision_use:
                        raise Problem(422, "connection_in_use_for_decision")
                    if in_embedding_use:
                        raise Problem(422, "connection_in_use_for_embedding")
                if protocol == "gemini":
                    model_name = validate_gemini_model_name(body.model)
                for name in rates.keys() - body.model_fields_set:
                    rates[name] = old[name]
                if (
                    not has_replacement_key
                    and old["base_url"] == base
                    and normalize_protocol(old["protocol"]) == protocol
                    and normalize_kind(old["kind"]) == kind
                    and old["secret"] is not None
                ):
                    secret = bytes(old["secret"])
            rev_row = db.execute(
                """INSERT INTO model_connection_revisions (
                       connection, name, kind, protocol, base_url, model, secret, context_window, input_media
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING revision""",
                (cid, body.name, kind, protocol, base, model_name, secret, window, jsonb(media_list)),
            ).fetchone()
            assert rev_row is not None
            rev = int(rev_row["revision"])
            db.execute(
                """INSERT INTO model_revision_prices (revision, input_rate, cached_rate, output_rate)
                   VALUES (%(revision)s, %(input_rate)s, %(cached_rate)s, %(output_rate)s)""",
                {"revision": rev, **rates},
            )
            db.execute(
                "UPDATE model_connections SET current_revision = %s WHERE id = %s",
                (rev, cid),
            )
            if kind == "decision":
                if "default" in body.model_fields_set or is_new:
                    if body.default:
                        db.execute(
                            """INSERT INTO workspace_decision_defaults (ws, connection)
                               VALUES (%s, %s)
                               ON CONFLICT (ws) DO UPDATE SET connection = EXCLUDED.connection""",
                            (ws, cid),
                        )
                    else:
                        db.execute(
                            "DELETE FROM workspace_decision_defaults WHERE ws = %s AND connection = %s",
                            (ws, cid),
                        )
            elif kind == "embedding":
                if "default" in body.model_fields_set or is_new:
                    if body.default:
                        db.execute(
                            """INSERT INTO workspace_embedding_defaults (ws, connection)
                               VALUES (%s, %s)
                               ON CONFLICT (ws) DO UPDATE SET connection = EXCLUDED.connection""",
                            (ws, cid),
                        )
                    else:
                        db.execute(
                            "DELETE FROM workspace_embedding_defaults WHERE ws = %s AND connection = %s",
                            (ws, cid),
                        )
            elif body.default:
                db.execute(
                    """INSERT INTO workspace_model_defaults (ws, connection)
                       VALUES (%s, %s)
                       ON CONFLICT (ws) DO UPDATE SET connection = EXCLUDED.connection""",
                    (ws, cid),
                )
            elif is_new or "default" in body.model_fields_set:
                db.execute(
                    "DELETE FROM workspace_model_defaults WHERE ws = %s AND connection = %s",
                    (ws, cid),
                )
            agent_catalog_changed(db, ws)
            return next(r for r in catalog(db, ws) if r["id"] == cid)

    @app.post("/api/model-connections")
    @app.post("/api/models")
    def create(body: ConnectionInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(user, body, None)

    @app.put("/api/model-connections/{cid}")
    @app.put("/api/models/{cid}")
    def edit(cid: str, body: ConnectionInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return save(user, body, cid)
