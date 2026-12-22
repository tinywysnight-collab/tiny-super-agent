"""PostgreSQL owns the workspace, the queue, durable recovery state, and execution receipts."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import threading
import time
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.fernet import Fernet

from . import deployment, peer_waits
from .db import (
    PARTITIONED_TABLES,
    Database,
    TxConn,
    ensure_table_partitions_on_conn,
    jsonb,
    resolve_scoped_dsn,
    rolling_partition_timestamps,
    run_with_db_retry,
)
from .execution_log import execution_log, record
from .general_tools import (
    CAPABILITY_GROUP_TOOLS,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    can_mention_peers_for_system_tools,
    capability_groups_for_system_tools,
    expand_capability_groups,
    is_platform_search_id,
    normalize_version_tools,
    partial_capability_groups,
    sanitize_tool_diagnostic_args,
    sanitize_tool_diagnostic_result,
)
from .metering import Usage, measure
from .redaction import redact_text, redact_value
from .telemetry import (
    emit_otlp_log,
    emit_otlp_span,
    encrypt_live_frame,
    live_notify_channel,
    new_span_id,
    root_run_span_id,
    run_trace_id,
    truncate_redacted_json,
    truncate_redacted_text,
)


def validate_stage_plan_stages(
    stages: Sequence[Sequence[str]],
    ordered_agents: Sequence[str],
    can_mention_by_agent: Mapping[str, bool],
) -> tuple[list[list[str]], bool]:
    """Validate deduplicated non-empty stages (allowing subset stages only when a scheduled lead can mention peers)."""
    allowed = set(ordered_agents)
    clean_stages: list[list[str]] = []
    seen_agents: set[str] = set()
    valid = bool(stages) and bool(allowed)
    if valid:
        for stage_group in stages:
            if isinstance(stage_group, (str, bytes)) or not stage_group:
                valid = False
                break
            grp: list[str] = []
            for raw_agent in stage_group:
                if not isinstance(raw_agent, str):
                    valid = False
                    break
                aid = raw_agent.strip()
                if aid not in allowed or aid in seen_agents:
                    valid = False
                    break
                seen_agents.add(aid)
                grp.append(aid)
            if not valid or not grp:
                valid = False
                break
            clean_stages.append(grp)
    if valid and seen_agents != allowed and not any(
        can_mention_by_agent.get(aid, False) for aid in seen_agents
    ):
        valid = False
    if not valid:
        return ([list(ordered_agents)] if ordered_agents else [], False)
    return (clean_stages, True)


Row = dict[str, Any]
TOOL_NAMES: tuple[str, ...] = ()
RETIRED_TOOL_NAMES = ("weather", "github_readme")
WEB_SEARCH = "web_search"
# A colon cannot occur in a wheel entry point ID. Use this namespace only if
# a pre-existing PostgreSQL plugin owns the original ID.
BUILTIN_SEARCH_ALIAS = "builtin:web_search"
RESERVED_TOOL_NAMES = (*RETIRED_TOOL_NAMES, "ask_user", WEB_SEARCH, BUILTIN_SEARCH_ALIAS)
DEFAULT_MAX_INPUT_TOKENS = 2_000_000
DEFAULT_MAX_MODEL_CALLS = 80
DEFAULT_MAX_RUN_SECONDS = 1800
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def parse_verify_directive(text: str) -> tuple[str, str | None]:
    fence: str | None = None
    kept: list[str] = []
    rubric: str | None = None
    for line in text.splitlines():
        match = _FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            stripped = line.lstrip()
            if fence is None:
                fence = marker
            elif (
                stripped.startswith(fence[0] * len(fence))
                and not stripped.lstrip(fence[0]).strip()
            ):
                fence = None
            kept.append(line)
            continue
        if fence is None and re.match(r"^\s*/verify(?:\s|$)", line):
            if rubric is not None:
                raise Problem(422, "invalid_verification_criteria")
            criteria = re.sub(r"^\s*/verify\s*", "", line).strip()
            if not criteria:
                raise Problem(422, "invalid_verification_criteria")
            rubric = criteria
            continue
        kept.append(line)
    if rubric is None:
        return text, None
    prompt = "\n".join(kept).strip()
    if not prompt:
        raise Problem(422, "invalid_verification_criteria")
    return prompt, rubric


CURRENT_AGENTS = """SELECT a.id, v.agent, a.display_name AS name,
                           v.version, v.instructions, v.system_tools, v.tools, v.model,
                           (SELECT connection FROM version_model_connections m
                            WHERE m.agent = v.agent AND m.version = v.version) AS model_connection,
                           COALESCE(p.api_compatibility, 'openai') AS api_compatibility,
                           COALESCE(p.reasoning_enabled, FALSE) AS reasoning_enabled,
                           COALESCE(p.reasoning_effort, 'medium') AS reasoning_effort,
                           p.fallback_connection AS fallback_model_connection,
                           COALESCE(p.max_input_tokens, 2000000) AS max_input_tokens,
                           COALESCE(p.max_model_calls, 80) AS max_model_calls,
                           COALESCE(p.max_run_seconds, 1800) AS max_run_seconds,
                           COALESCE(
                               (SELECT jsonb_agg(vs.release ORDER BY vs.release)
                                FROM version_skills vs
                                WHERE vs.agent = v.agent AND vs.version = v.version),
                               '[]'::jsonb
                           ) AS skill_ids
                    FROM agents a
                    JOIN versions v ON v.agent = a.id
                    LEFT JOIN version_reasoning_policy p ON p.agent = v.agent AND p.version = v.version
                    WHERE a.ws = %s
                      AND v.version = (SELECT MAX(version) FROM versions WHERE agent = a.id)"""


def agent_catalog_changed(db: TxConn, workspace: str) -> None:
    db.execute(
        """INSERT INTO agent_catalog_revisions (ws, revision)
           VALUES (%s, 1)
           ON CONFLICT (ws) DO UPDATE SET revision = agent_catalog_revisions.revision + 1""",
        (workspace,),
    )


@dataclass(frozen=True)
class Settings:
    database: str
    username: str = "owner"
    password: str = ""
    default_model: str = "glm-5.4"
    secure_cookie: bool = False
    schema: str | None = None

    def __post_init__(self) -> None:
        scoped_dsn, resolved_schema = resolve_scoped_dsn(self.database, schema=self.schema)
        object.__setattr__(self, "database", scoped_dsn)
        object.__setattr__(self, "schema", resolved_schema)

    @classmethod
    def environment(cls) -> Settings:
        raw_db = os.getenv("AGENTOS_DB", "postgresql:///agentos_dev")
        raw_schema = os.getenv("AGENTOS_DB_SCHEMA")
        return cls(
            raw_db,
            os.getenv("AGENTOS_USER", "owner"),
            os.getenv("AGENTOS_PASSWORD", ""),
            os.getenv("AGENTOS_MODEL", "glm-5.4"),
            os.getenv("AGENTOS_HTTPS") == "1",
            schema=raw_schema if raw_schema and raw_schema.strip() else None,
        )


class Problem(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        *,
        definite: bool = True,
        message: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message if message is not None else code)
        self.status = status
        self.code = code
        self.definite = definite
        self.headers = headers


class LoginRateLimiter:
    """Bounded LRU sliding-window failed-login rate limiter per IP and (IP, username)."""

    def __init__(self, *, max_tracked_keys: int = 4096) -> None:
        self._max_tracked_keys = max_tracked_keys
        self._lock = threading.Lock()
        self._inflight: Counter[tuple[str, str]] = Counter()
        self._ip_failures: OrderedDict[str, deque[float]] = OrderedDict()
        self._acct_failures: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    @staticmethod
    def _prune(bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    @staticmethod
    def _bucket(client_ip: str) -> str:
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            return client_ip
        if isinstance(addr, ipaddress.IPv6Address):
            return str(addr.ipv4_mapped or ipaddress.IPv6Network((addr, 64), strict=False))
        return str(addr)

    def check(
        self,
        client_ip: str,
        username: str,
        *,
        now: float,
        window_seconds: float,
        max_account_failures: int,
        max_ip_failures: int,
        reserve: bool = False,
    ) -> int | None:
        cutoff = now - window_seconds
        client_ip = self._bucket(client_ip)
        acct_key = (client_ip, username.strip())
        with self._lock:
            acct_q = self._acct_failures.get(acct_key)
            if acct_q is not None:
                self._prune(acct_q, cutoff)
                if not acct_q:
                    self._acct_failures.pop(acct_key, None)
                elif len(acct_q) >= max_account_failures:
                    return max(1, math.ceil((acct_q[0] + window_seconds) - now))

            ip_q = self._ip_failures.get(client_ip)
            if ip_q is not None:
                self._prune(ip_q, cutoff)
                if not ip_q:
                    self._ip_failures.pop(client_ip, None)
                elif len(ip_q) >= max_ip_failures:
                    return max(1, math.ceil((ip_q[0] + window_seconds) - now))
            # Only semaphore holders can reserve, so this scan is bounded by the hash slots.
            active = sum(n for (ip, _), n in self._inflight.items() if ip == client_ip)
            if (
                len(acct_q or ()) + self._inflight[acct_key] >= max_account_failures
                or len(ip_q or ()) + active >= max_ip_failures
            ):
                return 1
            if reserve:
                self._inflight[acct_key] += 1
        return None

    def release(self, client_ip: str, username: str) -> None:
        key = (self._bucket(client_ip), username.strip())
        with self._lock:
            self._inflight[key] -= 1
            if not self._inflight[key]:
                del self._inflight[key]

    def record_failure(
        self,
        client_ip: str,
        username: str,
        *,
        now: float,
        window_seconds: float,
    ) -> None:
        cutoff = now - window_seconds
        client_ip = self._bucket(client_ip)
        acct_key = (client_ip, username.strip())
        with self._lock:
            for table_any, key_any in (
                (self._acct_failures, acct_key),
                (self._ip_failures, client_ip),
            ):
                table: OrderedDict[Any, deque[float]] = table_any
                q = table.get(key_any)
                if q is None:
                    q = deque()
                    table[key_any] = q
                else:
                    self._prune(q, cutoff)
                    table.move_to_end(key_any)
                q.append(now)
                while len(table) > self._max_tracked_keys:
                    table.popitem(last=False)

    def clear_account(self, client_ip: str, username: str) -> None:
        acct_key = (self._bucket(client_ip), username.strip())
        with self._lock:
            self._acct_failures.pop(acct_key, None)


class _ExpiredRunLeaseError(Exception):
    """Internal rollback sentinel when a Run lease expires during an open transaction."""


def uid() -> str:
    return uuid4().hex


def mcp_execution_member(run: Row) -> str:
    return str(run.get("initiating_user") or run["author"])


def password_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=64 << 20
    ).hex()


def salted_password(password: str) -> str:
    salt = secrets.token_hex(16)
    return salt + ":" + password_hash(password, salt)


def one(db: TxConn, sql: str, args: tuple[Any, ...] = ()) -> Row:
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    return dict(row)


def _as_json_text(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False)


def _table_exists_in_current_schema(db: TxConn, table_name: str) -> bool:
    return (
        db.execute(
            """SELECT 1
               FROM pg_class c
               JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = current_schema()
                 AND c.relname = %s""",
            (table_name,),
        ).fetchone()
        is not None
    )


def _load_message_attachments_map(
    db: TxConn,
    task_id: str,
    message_seqs: list[int] | None = None,
) -> dict[int, list[dict[str, Any]]]:
    if not _table_exists_in_current_schema(db, "thread_files"):
        return {}
    rows = db.execute(
        """SELECT tf.id, tf.message_seq, tf.display_name, tf.mime_type, tf.suffix,
                  tf.width, tf.height, tf.page_count, tf.size_bytes,
                  COALESCE(r.attachment_ids, '[]'::jsonb) AS attachment_ids
           FROM thread_files tf
           LEFT JOIN runs r ON r.id = tf.run
           WHERE tf.task = %s
             AND tf.role = 'upload'
             AND tf.message_seq IS NOT NULL
             AND (%s::bigint[] IS NULL OR tf.message_seq = ANY(%s::bigint[]))
           ORDER BY tf.message_seq, tf.created, tf.id""",
        (task_id, message_seqs, message_seqs),
    ).fetchall()
    by_seq_raw: dict[int, tuple[list[str], dict[str, dict[str, Any]]]] = {}
    for row in rows:
        mseq = int(row["message_seq"])
        raw_order = row["attachment_ids"]
        order_list = (
            [str(x) for x in raw_order]
            if isinstance(raw_order, list)
            else [str(x) for x in json.loads(str(raw_order or "[]"))]
        )
        entry = {
            "id": str(row["id"]),
            "name": str(row["display_name"]),
            "display_name": str(row["display_name"]),
            "mime_type": str(row["mime_type"]),
            "suffix": str(row["suffix"]),
            "width": row["width"],
            "height": row["height"],
            "page_count": row["page_count"],
            "size_bytes": int(row["size_bytes"]),
        }
        cur_order, cur_map = by_seq_raw.setdefault(mseq, (order_list, {}))
        if not cur_order and order_list:
            by_seq_raw[mseq] = (order_list, cur_map)
        cur_map[entry["id"]] = entry

    out: dict[int, list[dict[str, Any]]] = {}
    for mseq, (order_list, item_map) in by_seq_raw.items():
        ordered = [item_map[fid] for fid in order_list if fid in item_map]
        seen = {item["id"] for item in ordered}
        ordered.extend(v for k, v in item_map.items() if k not in seen)
        out[mseq] = ordered
    return out


def model_history(
    db: TxConn,
    task: str,
    through_run: int,
    *,
    snapshot_msg_seq: int | None = None,
    run_id: str | None = None,
    batch_id: str | None = None,
    agent_id: str | None = None,
) -> list[Row]:
    att_by_seq = _load_message_attachments_map(db, task)
    rows = db.execute(
        """WITH scoped AS (
               SELECT r.id, r.state, r.included_in_run, r.origin_run_id,
                      COALESCE(r.agent_id, t.agent_id) AS eff_agent_id,
                      MAX(CASE WHEN r.state != 'included' THEN r.seq END) OVER (ORDER BY r.seq) AS turn
               FROM runs r
               JOIN tasks t ON t.id = r.task
               WHERE r.task = %s AND r.seq <= %s
           )
           SELECT r.turn AS run_seq, m.seq AS item_seq,
                  CASE WHEN m.role = 'user' THEN 0 ELSE 2 END AS phase,
                  m.role, m.text AS text_val, NULL::jsonb AS result_val,
                  NULL::text AS name, NULL::jsonb AS args,
                  NULL::text AS call_id, NULL::text AS model_turn,
                  m.speaker_agent,
                  a.display_name AS speaker_agent_name,
                  ta.handle AS speaker_agent_handle,
                  m.speaker_user,
                  u.username AS speaker_username, NULL::bigint AS tool_turn, NULL::integer AS position
           FROM messages m
           JOIN scoped r ON m.run = r.id
           LEFT JOIN agents a ON a.id = m.speaker_agent
           LEFT JOIN task_agents ta ON ta.task = m.task AND ta.agent_id = m.speaker_agent
           LEFT JOIN users u ON u.id = m.speaker_user
           WHERE m.role IN ('user', 'assistant')
             AND COALESCE(m.kind, 'message') != 'progress'
             AND COALESCE(m.visibility_scope, 'public') = 'public'
             AND NOT COALESCE(m.unverified, FALSE)
             AND (
                 (
                     m.role = 'assistant'
                     AND (
                         %s::bigint IS NULL
                         OR m.seq <= %s
                         OR (%s::text IS NOT NULL AND m.speaker_agent = %s)
                     )
                 )
                 OR (
                     m.role = 'user'
                     AND (
                         (%s::text IS NOT NULL AND (m.run = %s OR r.included_in_run = %s))
                         OR (%s::text IS NOT NULL AND m.run = %s)
                         OR (
                             (%s::bigint IS NULL OR m.seq <= %s)
                             AND (r.state IN ('completed','failed','waiting','included','awaiting_children','continued')
                                  OR (r.state='cancelled' AND m.consumed_by_run IS NOT NULL))
                         )
                     )
                 )
             )
           UNION ALL
           SELECT r.turn, c.seq, 1, 'tool', NULL::text, c.result,
                  c.name, c.args, c.call_id, c.model_turn,
                  NULL::text, NULL::text, NULL::text, NULL::text, NULL::text,
                  MIN(c.seq) OVER (
                      PARTITION BY r.origin_run_id, COALESCE(c.model_turn, c.seq::text)
                  ), array_position(b.call_order, c.call_id)
           FROM tool_calls c
           JOIN scoped r ON c.run = r.id
           LEFT JOIN peer_barriers b ON b.run = r.id
           WHERE c.status != 'superseded' AND r.state != 'cancelled'
             AND (NOT c.framework OR
                  (b.status = 'sealed' AND c.name = 'mention_agent' AND c.status != 'waiting'))
             AND %s::text IS NOT NULL
             AND r.eff_agent_id = %s
           ORDER BY run_seq, phase, tool_turn, position, item_seq""",
        (
            task,
            through_run,
            snapshot_msg_seq,
            snapshot_msg_seq,
            agent_id,
            agent_id,
            run_id,
            run_id,
            run_id,
            batch_id,
            batch_id,
            snapshot_msg_seq,
            snapshot_msg_seq,
            agent_id,
            agent_id,
        ),
    )
    history: list[Row] = []
    for (_, role, _), group in groupby(
        rows, lambda r: (r["run_seq"], r["role"], r["model_turn"] or r["item_seq"])
    ):
        if role != "tool":
            for row in group:
                item: Row = {
                    "role": role,
                    "text": row["text_val"],
                    "seq": int(row["item_seq"]),
                }
                if role == "assistant":
                    if row.get("speaker_agent"):
                        item["speaker_agent"] = str(row["speaker_agent"])
                        item["speaker_name"] = str(
                            row.get("speaker_agent_name") or row["speaker_agent"]
                        )
                        if row.get("speaker_agent_handle"):
                            item["speaker_handle"] = str(row["speaker_agent_handle"])
                elif role == "user":
                    if row.get("speaker_user"):
                        item["speaker_user"] = str(row["speaker_user"])
                    if row.get("speaker_username"):
                        item["speaker_username"] = str(row["speaker_username"])
                    atts = att_by_seq.get(int(row["item_seq"]))
                    if atts:
                        item["attachments"] = atts
                history.append(item)
            continue
        results = [
            {
                "role": "tool",
                "id": row["call_id"] or f"receipt_{row['item_seq']}",
                "name": row["name"],
                "args": row["args"] if isinstance(row["args"], dict) else {},
                "text": _as_json_text(row["result_val"]),
            }
            for row in group
        ]
        history.append(
            results[0] if len(results) == 1 else {"role": "tool_batch", "results": results}
        )
    return history


def route_state(task: Row) -> Row:
    unassigned = task.pop("pending_selection")
    task["routing"] = bool(unassigned and task["status"] in ("queued", "running"))
    task["routing_failed"] = bool(unassigned and task["status"] == "failed")
    return task


class Store:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self.db = Database(cfg.database, schema=cfg.schema)
        self._obs_fernet_key: bytes | None = None
        self.legacy_search_digest: str | None = None
        self._legacy_search_checked: bool = False

    def _resolve_legacy_search_digest(self, db: TxConn) -> str | None:
        if self.legacy_search_digest is not None or self._legacy_search_checked:
            return self.legacy_search_digest
        if _table_exists_in_current_schema(db, "plugin_tools"):
            legacy = db.execute(
                "SELECT digest FROM plugin_tools WHERE id = %s", (WEB_SEARCH,)
            ).fetchone()
            self.legacy_search_digest = str(legacy["digest"]) if legacy else None
            self._legacy_search_checked = True
        return self.legacy_search_digest

    @property
    def web_search_id(self) -> str:
        return BUILTIN_SEARCH_ALIAS if self.legacy_search_digest is not None else WEB_SEARCH

    def observability_fernet_key(self, db: TxConn | None = None) -> bytes | None:
        if self._obs_fernet_key is not None:
            return self._obs_fernet_key
        with nullcontext(db) if db is not None else self.connection() as conn:
            if not _table_exists_in_current_schema(conn, "observability_secrets"):
                return None
            row = conn.execute(
                "SELECT fernet_key FROM observability_secrets WHERE id = 1"
            ).fetchone()
            if row is None or not row["fernet_key"]:
                return None
            self._obs_fernet_key = bytes(row["fernet_key"])
            return self._obs_fernet_key

    def notify_live_trace(
        self,
        frame: Mapping[str, Any],
        *,
        db: TxConn | None = None,
    ) -> None:
        """Broadcast an authenticated schema-encrypted live trace notification via `pg_notify`."""
        key = self.observability_fernet_key(db=db)
        if key is None:
            return
        channel = live_notify_channel(self.db.schema)
        envelope = {"schema": self.db.schema, **dict(frame)}
        token = encrypt_live_frame(key, envelope)
        if len(token) > 7600:
            return
        if db is not None:
            db.execute("SELECT pg_notify(%s, %s)", (channel, token))
            return
        with suppress(Exception), self.db.pool.connection() as raw_conn:
            raw_conn.execute("SELECT pg_notify(%s, %s)", (channel, token))
            raw_conn.commit()

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[TxConn]:
        with self.db.connection(write=write) as conn:
            yield conn

    def _initialize_schema_locked(self, lock_conn: Any) -> None:
        ddl = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        required_tables = (
            "pending_tool_writes",
            "observability_secrets",
            "worker_heartbeats",
            "trace_spans",
            "trace_payloads",
            "mcp_server_resources",
            "thread_files",
            "tool_effects",
            "task_agents",
            "task_work_items",
            "peer_barriers",
            "barrier_requests",
            "peer_batches",
            "store",
        )
        required_columns = (
            ("versions", "system_tools"),
            ("tasks", "title_revision"),
            ("tasks", "attachments_mount_prefix"),
            ("tasks", "generated_mount_prefix"),
            ("tasks", "shared_mount_prefix"),
            ("tasks", "human_turn_epoch"),
            ("channel_threads", "github_state"),
            ("channel_threads", "github_updated_at"),
            ("channel_threads", "github_refresh_after"),
            ("runs", "trace_id"),
            ("runs", "committed_lease"),
            ("runs", "queued_at"),
            ("runs", "watchdog_summary"),
            ("runs", "attachment_ids"),
            ("runs", "included_in_run"),
            ("runs", "active_checkpoint_ref"),
            ("runs", "sleep_seconds_reserved"),
            ("runs", "resume_payload"),
            ("runs", "agent_id"),
            ("runs", "version"),
            ("runs", "initiating_user"),
            ("runs", "trigger_kind"),
            ("runs", "triggered_by_agent"),
            ("runs", "parent_run"),
            ("runs", "hop_index"),
            ("runs", "human_turn_epoch"),
            ("runs", "batch_id"),
            ("runs", "stage_index"),
            ("runs", "work_item_id"),
            ("runs", "snapshot_msg_seq"),
            ("runs", "target_agents"),
            ("runs", "origin_run_id"),
            ("runs", "budget_owner"),
            ("runs", "peer_resume"),
            ("runs", "cancel_checkpoint"),
            ("runs", "active_seconds"),
            ("runs", "active_since"),
            ("task_work_items", "peer_outcome"),
            ("peer_barriers", "call_order"),
            ("messages", "kind"),
            ("messages", "consumed_by_run"),
            ("messages", "speaker_agent"),
            ("messages", "speaker_user"),
            ("messages", "visibility_scope"),
            ("messages", "recipient_agent"),
            ("messages", "handoff_targets"),
            ("thread_checkpoints", "agent_id"),
            ("task_delegate_versions", "parent_agent"),
            ("pending_routes", "route_scope"),
            ("pending_routes", "message_seq"),
            ("mcp_waits", "agent_id"),
            ("mcp_waits", "run"),
            ("model_connection_revisions", "input_media"),
            ("mcp_servers", "supports_resources"),
            ("mcp_servers", "resource_identity_gen"),
            ("version_reasoning_policy", "watchdog_mode"),
            ("worker_heartbeats", "watchdog_mode"),
            ("model_cooldowns", "ws"),
            ("model_cooldowns", "revision"),
            ("model_cooldowns", "connection_id"),
            ("model_cooldowns", "connection_name"),
            ("model_cooldowns", "model"),
        )
        with self.connection(write=True) as db:
            db.execute("SET LOCAL lock_timeout = '30s'")
            present_tables = {
                str(r["relname"])
                for r in db.execute(
                    """SELECT c.relname
                       FROM pg_class c
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = current_schema()
                         AND c.relname = ANY(%s)""",
                    (list(required_tables),),
                ).fetchall()
            }
            present_cols = {
                (str(r["table_name"]), str(r["column_name"]))
                for r in db.execute(
                    """SELECT table_name, column_name
                       FROM information_schema.columns
                       WHERE table_schema = current_schema()
                         AND table_name IN (
                             'versions', 'tasks', 'runs', 'messages', 'task_work_items',
                             'thread_checkpoints', 'task_delegate_versions',
                             'pending_routes', 'mcp_waits', 'peer_barriers',
                             'model_connection_revisions', 'mcp_servers',
                             'model_cooldowns', 'channel_threads',
                             'version_reasoning_policy', 'worker_heartbeats'
                         )"""
                ).fetchall()
            }
            if not set(required_tables).issubset(present_tables) or not set(
                required_columns
            ).issubset(present_cols):
                db.execute(ddl)
                db.execute(
                    """UPDATE runs
                       SET trace_id = substr(encode(sha256(('agentos-trace:' || id)::bytea), 'hex'), 1, 32)
                       WHERE trace_id IS NULL"""
                )
                db.execute(
                    """UPDATE runs
                       SET queued_at = COALESCE(
                           (SELECT MIN(e.created) FROM run_events e WHERE e.run = runs.id AND e.kind = 'queued'),
                           first_started_at,
                           (SELECT t.created FROM tasks t WHERE t.id = runs.task)
                       )
                       WHERE queued_at IS NULL"""
                )
                self._backfill_multi_agent_upgrade(db)
            hb_def = db.execute(
                """SELECT column_default
                   FROM information_schema.columns
                   WHERE table_schema = current_schema()
                     AND table_name = 'worker_heartbeats'
                     AND column_name = 'watchdog_mode'"""
            ).fetchone()
            if hb_def is not None and "'enforce'" not in str(hb_def["column_default"] or ""):
                db.execute(
                    "ALTER TABLE worker_heartbeats ALTER COLUMN watchdog_mode SET DEFAULT 'enforce'"
                )
            has_obs_key = db.execute(
                "SELECT 1 FROM observability_secrets WHERE id = 1"
            ).fetchone()
            if has_obs_key is None:
                db.execute(
                    """INSERT INTO observability_secrets (id, fernet_key)
                       VALUES (1, %s)
                       ON CONFLICT (id) DO NOTHING""",
                    (Fernet.generate_key(),),
                )
            rolling_ts = rolling_partition_timestamps()
            for tbl in PARTITIONED_TABLES:
                ensure_table_partitions_on_conn(
                    db,
                    tbl,
                    rolling_ts,
                    cache=self.db.provisioned_table_months[tbl],
                    already_locked=True,
                )
        self.db.setup_checkpointer_schema(conn=lock_conn)

    @staticmethod
    def _backfill_multi_agent_upgrade(db: TxConn) -> None:
        from .mentions import allocate_handle

        unseeded_tasks = db.execute(
            """SELECT t.id, t.agent_id, t.version, t.owner, t.created, v.name AS vname
               FROM tasks t
               JOIN versions v ON v.agent = t.agent_id AND v.version = t.version
               WHERE NOT EXISTS (SELECT 1 FROM task_agents ta WHERE ta.task = t.id)
                 AND NOT EXISTS (
                     SELECT 1 FROM pending_routes p
                     WHERE p.task = t.id AND p.route_scope = 'task_assign'
                 )"""
        ).fetchall()
        for row in unseeded_tasks:
            handle = allocate_handle(str(row["vname"]), str(row["agent_id"]), ())
            db.execute(
                """INSERT INTO task_agents (
                       task, agent_id, version, handle, role_in_task, active, added_by, created
                   ) VALUES (%s, %s, %s, %s, 'peer', TRUE, %s, %s)
                   ON CONFLICT (task, agent_id) DO NOTHING""",
                (
                    row["id"],
                    row["agent_id"],
                    int(row["version"]),
                    handle,
                    row["owner"],
                    float(row["created"]),
                ),
            )
        db.execute(
            "UPDATE runs SET initiating_user = author WHERE initiating_user IS NULL"
        )
        db.execute(
            """UPDATE runs r
               SET agent_id = t.agent_id,
                   version = t.version
               FROM tasks t
               WHERE t.id = r.task
                 AND r.agent_id IS NULL
                 AND r.mode NOT IN ('stage_plan', 'channel_ingest')
                 AND NOT EXISTS (SELECT 1 FROM pending_routes p WHERE p.run = r.id)
                 AND NOT EXISTS (
                     SELECT 1 FROM pending_routes p
                     WHERE p.task = r.task AND p.route_scope = 'task_assign'
                 )
                 AND (
                     EXISTS (SELECT 1 FROM run_model_bindings b WHERE b.run = r.id AND b.stage = 'agent')
                     OR NOT EXISTS (SELECT 1 FROM run_model_bindings b WHERE b.run = r.id AND b.stage = 'router')
                 )"""
        )
        db.execute(
            """UPDATE messages m
               SET speaker_user = r.author
               FROM runs r
               WHERE r.id = m.run AND m.role = 'user' AND m.speaker_user IS NULL"""
        )
        db.execute(
            """UPDATE messages m
               SET speaker_agent = COALESCE(r.agent_id, t.agent_id)
               FROM runs r
               JOIN tasks t ON t.id = r.task
               WHERE r.id = m.run
                 AND m.role = 'assistant'
                 AND m.speaker_agent IS NULL
                 AND r.mode NOT IN ('stage_plan', 'channel_ingest')"""
        )

    def initialize_schema(self) -> None:
        """Create PostgreSQL schema, rolling partitions, and LangGraph checkpoint tables without seed rows."""
        with self.db.schema_init_lock() as lock_conn:
            self._initialize_schema_locked(lock_conn)

    @contextmanager
    def import_target(self) -> Iterator[None]:
        if not deployment.deployed():
            self.initialize_schema()
            yield
            return
        with self.db.schema_init_lock() as conn:
            deployment.admit(conn, "import")
            self._initialize_schema_locked(conn)
            yield

    def initialize(self, *, bootstrap: bool = False, check_only: bool = False) -> None:
        strict = deployment.deployed()
        with self.db.schema_init_lock(create=not strict or bootstrap) as conn:
            fresh = strict and deployment.admit(conn, "bootstrap" if bootstrap else None)
            if check_only:
                return
            self._initialize_schema_locked(conn)
            self._seed_workspace_locked(seed=not strict or fresh, publish=fresh)

    def _seed_workspace_locked(self, *, seed: bool = True, publish: bool = False) -> None:
        with self.connection(write=True) as db:
            db.execute("SET LOCAL lock_timeout = '30s'")
            legacy = db.execute("SELECT digest FROM plugin_tools WHERE id = %s", (WEB_SEARCH,)).fetchone()
            self.legacy_search_digest = str(legacy["digest"]) if legacy else None
            self._legacy_search_checked = True
            db.execute(
                """UPDATE tool_calls
                   SET server_name = COALESCE(
                           server_name,
                           (SELECT s.name FROM runs r
                            JOIN mcp_tools mt ON mt.id = tool_calls.name
                            JOIN mcp_servers s ON s.id = mt.server AND s.ws = r.ws
                            WHERE r.id = tool_calls.run)
                       ),
                       remote_name = COALESCE(
                           remote_name,
                           (SELECT mt.name FROM runs r
                            JOIN mcp_tools mt ON mt.id = tool_calls.name
                            JOIN mcp_servers s ON s.id = mt.server AND s.ws = r.ws
                            WHERE r.id = tool_calls.run)
                       )
                   WHERE NOT framework
                     AND (server_name IS NULL OR remote_name IS NULL)
                     AND EXISTS (
                         SELECT 1 FROM runs r
                         JOIN mcp_tools mt ON mt.id = tool_calls.name
                         JOIN mcp_servers s ON s.id = mt.server AND s.ws = r.ws
                         WHERE r.id = tool_calls.run
                     )"""
            )
            if _table_exists_in_current_schema(db, "pr_approval_runs"):
                unfinished = db.execute(
                    """SELECT r.id AS run_id, r.task AS task_id, r.state AS run_state,
                              t.status AS task_status, t.question_id AS task_question_id
                       FROM pr_approval_runs ar
                       JOIN runs r ON r.id = ar.run
                       JOIN tasks t ON t.id = r.task
                       WHERE r.state IN ('queued', 'running', 'awaiting_children')
                          OR (
                              r.state = 'waiting'
                              AND t.status = 'waiting'
                              AND t.question_id IS NOT NULL
                              AND EXISTS (
                                  SELECT 1 FROM run_events e
                                  WHERE e.run = r.id AND e.kind = 'waiting'
                                    AND (
                                        e.data->>'question_id' = t.question_id
                                        OR (
                                            jsonb_typeof(e.data->'pending_questions') = 'array'
                                            AND EXISTS (
                                                SELECT 1 FROM jsonb_array_elements(e.data->'pending_questions') pq
                                                WHERE pq->>'question_id' = t.question_id
                                            )
                                        )
                                    )
                              )
                          )"""
                ).fetchall()
                for row in unfinished:
                    db.execute(
                        """UPDATE runs
                           SET state = 'failed',
                               error_code = 'retired_pr_approval',
                               lease = NULL,
                               lease_until = NULL
                           WHERE id = %s""",
                        (row["run_id"],),
                    )
                    record(db, str(row["run_id"]), "failed", {"error": "retired_pr_approval"})
                    other_active = db.execute(
                        """SELECT 1 FROM runs
                           WHERE task = %s AND id != %s
                             AND state IN ('queued', 'running', 'awaiting_children')
                           LIMIT 1""",
                        (row["task_id"], row["run_id"]),
                    ).fetchone()
                    if other_active is None and row["task_status"] in (
                        "queued",
                        "running",
                        "waiting",
                        "awaiting_children",
                    ):
                        db.execute(
                            "DELETE FROM thread_checkpoints WHERE task = %s",
                            (row["task_id"],),
                        )
                        db.execute("DELETE FROM mcp_waits WHERE task = %s", (row["task_id"],))
                        db.execute(
                            "UPDATE tasks SET status = 'failed', question_id = NULL WHERE id = %s",
                            (row["task_id"],),
                        )
            if not seed:
                return
            if db.execute("SELECT 1 FROM workspaces LIMIT 1").fetchone():
                return
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return
            if not self.cfg.password:
                raise RuntimeError("Set AGENTOS_PASSWORD before initializing the workspace")
            db.execute("INSERT INTO workspaces (id) VALUES ('workspace')")
            db.execute(
                "INSERT INTO users (id, ws, username, password) VALUES ('owner', 'workspace', %s, %s)",
                (self.cfg.username, salted_password(self.cfg.password)),
            )
            db.execute("INSERT INTO routers (id, ws, owner) VALUES ('main', 'workspace', 'owner')")
            db.execute(
                """INSERT INTO agents (id, ws, owner, display_name)
                   VALUES ('general', 'workspace', 'owner', 'General Agent')"""
            )
            db.execute(
                """INSERT INTO versions (agent, version, name, instructions, system_tools, tools, model)
                   VALUES ('general', 1, %s, %s, %s, %s, '')""",
                (
                    "General Agent",
                    "Help the user with their request.",
                    jsonb(list(SYSTEM_TOOL_NAMES)),
                    jsonb(list(TOOL_NAMES)),
                ),
            )

            if publish:
                deployment.publish_ready(db, "bootstrap")

    @staticmethod
    def _is_retired_pr_approval(
        db: TxConn, run_id: str, failed_err: str | None
    ) -> bool:
        if failed_err == "retired_pr_approval":
            return True
        if not _table_exists_in_current_schema(db, "pr_approval_runs"):
            return False
        return (
            db.execute(
                "SELECT 1 FROM pr_approval_runs WHERE run = %s LIMIT 1",
                (run_id,),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _authorized_channel_scope(user: Row) -> tuple[bool, tuple[str, ...]]:
        from .channels import authorized_repos_for_user, is_workspace_admin, load_channel_map

        if is_workspace_admin(user):
            return True, ()
        snap = load_channel_map()
        return False, tuple(sorted(authorized_repos_for_user(snap, str(user["username"]))))

    @staticmethod
    def _channel_thread_repo(db: TxConn, task_id: str) -> str | None:
        row = db.execute(
            """SELECT ct.repo
               FROM channel_threads ct
               WHERE ct.task = %s
                  OR ct.task IN (SELECT parent_task FROM delegation_links WHERE child_task = %s)
               LIMIT 1""",
            (task_id, task_id),
        ).fetchone()
        return str(row["repo"]) if row is not None else None

    @staticmethod
    def _can_access_task_row(
        db: TxConn,
        user: Row,
        task_id: str,
        task_ws: str,
        task_owner: str,
    ) -> bool:
        from .channels import is_workspace_admin, load_channel_map, repo_authorized

        if task_ws != user["ws"]:
            return False
        repo = Store._channel_thread_repo(db, task_id)
        if repo is not None:
            if is_workspace_admin(user) or user["id"] == task_owner:
                return True
            return repo_authorized(load_channel_map(), str(user["username"]), repo)
        return (
            db.execute(
                "SELECT 1 FROM effective_task_members WHERE task = %s AND member = %s LIMIT 1",
                (task_id, user["id"]),
            ).fetchone()
            is not None
        )

    def can_access_task(
        self,
        ws: str,
        user_id: str,
        task_id: str,
        *,
        db: TxConn | None = None,
    ) -> bool:
        with nullcontext(db) if db is not None else self.connection() as conn:
            user = conn.execute(
                "SELECT id, ws, username FROM users WHERE id = %s AND ws = %s",
                (user_id, ws),
            ).fetchone()
            task = conn.execute(
                "SELECT id, ws, owner FROM tasks WHERE id = %s AND ws = %s",
                (task_id, ws),
            ).fetchone()
            if user is None or task is None:
                return False
            return self._can_access_task_row(
                conn, dict(user), str(task["id"]), str(task["ws"]), str(task["owner"])
            )

    def session_can_deliver_live_frame(
        self,
        token_digest: str,
        ws: str,
        task_id: str,
        run_id: str,
        lease: str,
    ) -> str:
        """Re-verify live session, current task access, and active/winning Run lease at WebSocket send time."""
        from .channels import is_workspace_admin

        now = time.time()
        with self.connection() as db:
            sess = db.execute(
                """SELECT u.id, u.ws, u.username
                   FROM sessions s
                   JOIN users u ON u.id = s."user"
                   WHERE s.token = %s AND s.expires > %s""",
                (token_digest, now),
            ).fetchone()
            if sess is None or str(sess["ws"]) != ws:
                return "session_invalid"
            task_row = db.execute(
                "SELECT id, ws, owner FROM tasks WHERE id = %s AND ws = %s",
                (task_id, ws),
            ).fetchone()
            if task_row is None:
                return "task_denied"
            user_obj: Row = dict(sess)
            user_obj["admin"] = is_workspace_admin(user_obj)
            if not self._can_access_task_row(
                db,
                user_obj,
                str(task_row["id"]),
                str(task_row["ws"]),
                str(task_row["owner"]),
            ):
                return "task_denied"
            run_row = db.execute(
                "SELECT state, lease, lease_until, committed_lease FROM runs WHERE id = %s AND task = %s",
                (run_id, task_id),
            ).fetchone()
            if run_row is None:
                return "lease_superseded"
            active_ok = (
                run_row["state"] == "running"
                and bool(lease)
                and run_row["lease"] == lease
                and run_row["lease_until"] is not None
                and float(run_row["lease_until"]) > now
            )
            committed_ok = (
                bool(lease)
                and run_row["committed_lease"] is not None
                and str(run_row["committed_lease"]) == lease
            )
            if active_ok or committed_ok:
                return "ok"
            return "lease_superseded"

    @staticmethod
    def _receipt_steps(db: TxConn, ids: list[str]) -> dict[str, list[Row]]:
        """Recover older single-attempt steps without reading prompts or tool payloads."""
        result: dict[str, list[Row]] = {}
        if not ids:
            return result
        rows = db.execute(
            """SELECT m.run, m.model, m.input, m.cached_input, m.output,
                      e.duration_ms, e.stage, e.action, t.tools, t.failures
               FROM model_calls m
               LEFT JOIN LATERAL (
                   SELECT data->'duration_ms' AS duration_ms, data->>'stage' AS stage,
                          data->>'action' AS action
                   FROM run_events
                   WHERE run=m.run AND kind='model_response' AND data->>'call_id'=m.id
                   ORDER BY seq DESC LIMIT 1
               ) e ON TRUE
               CROSS JOIN LATERAL (
                   SELECT array_agg(name ORDER BY seq) AS tools,
                          count(*) FILTER (WHERE status='failed') AS failures
                   FROM tool_calls WHERE run=m.run AND model_turn=m.id
               ) t
               WHERE m.run=ANY(%s) ORDER BY m.seq""",
            (ids,),
        )
        for row in rows:
            step = dict(row)
            run_id = str(step.pop("run"))
            step["tools"] = step["tools"] or []
            if not isinstance(step["duration_ms"], (int, float)):
                step["duration_ms"] = None
            result.setdefault(run_id, []).append(redact_value(step))
        return result

    def thread_traces(self, user: Row, thread_id: str) -> Row:
        """Return hierarchical OTel GenAI trace trees for all Runs in an authorized thread."""
        with self.connection() as db:
            task = one(
                db,
                "SELECT id, thread_id, ws, owner, status FROM tasks WHERE thread_id = %s AND ws = %s",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            from .execution_log import peer_links

            links = peer_links(db, task["id"])
            run_rows = db.execute(
                """WITH attributed AS (
                       SELECT r.id, r.seq, r.mode, r.state, r.attempts, r.lease, r.committed_lease,
                              r.trace_id, r.queued_at, r.first_started_at, r.error_code,
                              r.watchdog_summary, r.stage_index, r.trigger_kind, r.hop_index,
                              r.origin_run_id, r.resumed_from_run, r.peer_resume,
                              CASE
                                  WHEN r.agent_id IS NOT NULL THEN r.agent_id
                                  WHEN r.mode NOT IN ('stage_plan', 'channel_ingest')
                                   AND NOT EXISTS (SELECT 1 FROM pending_routes pr WHERE pr.run = r.id)
                                   AND (
                                       EXISTS (
                                           SELECT 1 FROM run_model_bindings b
                                           WHERE b.run = r.id AND b.stage = 'agent'
                                       )
                                       OR NOT EXISTS (
                                           SELECT 1 FROM run_model_bindings b
                                           WHERE b.run = r.id
                                       )
                                   )
                                  THEN t.agent_id
                                  ELSE NULL
                              END AS eff_agent_id
                       FROM runs r
                       JOIN tasks t ON t.id = r.task
                       WHERE r.task = %s AND r.mode != 'channel_ingest'
                   )
                   SELECT x.*,
                          a.display_name AS agent_name,
                          ta.handle AS agent_handle
                   FROM attributed x
                   LEFT JOIN agents a ON a.id = x.eff_agent_id
                   LEFT JOIN task_agents ta ON ta.task = %s AND ta.agent_id = x.eff_agent_id
                   ORDER BY x.seq ASC""",
                (task["id"], task["id"]),
            ).fetchall()
            span_rows = (
                db.execute(
                    """SELECT s.span_id, s.trace_id, s.parent_span_id, s.run, s.attempt, s.lease,
                              s.operation, s.stage, s.name, s.status, s.error_code,
                              s.started_at, s.ended_at, s.duration_ms, s.has_payload, s.attributes,
                              (p.span_id IS NOT NULL) AS payload_present,
                              p.prior_message_count, p.input_delta, p.reasoning_content,
                              p.content, p.tool_args, p.tool_result, p.truncated
                       FROM trace_spans s
                       LEFT JOIN trace_payloads p ON p.created = s.created AND p.span_id = s.span_id
                       WHERE s.task = %s
                       ORDER BY s.started_at ASC, s.created ASC, s.span_id ASC""",
                    (task["id"],),
                ).fetchall()
                if _table_exists_in_current_schema(db, "trace_spans")
                else []
            )

            traced = {span["run"] for span in span_rows}
            receipt_steps = self._receipt_steps(
                db,
                [str(r["id"]) for r in run_rows if r["id"] not in traced and r["attempts"] <= 1],
            )

        spans_by_run_lease: dict[tuple[str, str], list[Row]] = {}
        leases_by_run: dict[str, list[tuple[int, str]]] = {}
        seen_run_leases: set[tuple[str, str]] = set()
        for sr in span_rows:
            r_id = str(sr["run"])
            l_id = str(sr["lease"])
            att = int(sr["attempt"])
            key = (r_id, l_id)
            if key not in seen_run_leases:
                seen_run_leases.add(key)
                leases_by_run.setdefault(r_id, []).append((att, l_id))
            has_pl = bool(sr["has_payload"])
            pl_present = bool(sr["payload_present"])
            pl_pruned = has_pl and not pl_present
            pl_obj: Row | None = None
            if has_pl and pl_present:
                pl_obj = redact_value(
                    {
                        "prior_message_count": int(sr["prior_message_count"] or 0),
                        "input_delta": sr["input_delta"],
                        "reasoning_content": sr["reasoning_content"],
                        "content": sr["content"],
                        "tool_args": sr["tool_args"],
                        "tool_result": sr["tool_result"],
                        "truncated": bool(sr["truncated"]),
                    }
                )
            attrs_obj = redact_value(
                dict(sr["attributes"]) if isinstance(sr["attributes"], dict) else {}
            )
            spans_by_run_lease.setdefault(key, []).append(
                {
                    "span_id": str(sr["span_id"]),
                    "trace_id": str(sr["trace_id"]),
                    "parent_span_id": str(sr["parent_span_id"])
                    if sr["parent_span_id"] is not None
                    else None,
                    "operation": str(sr["operation"]),
                    "stage": str(sr["stage"]),
                    "name": redact_text(str(sr["name"])),
                    "status": str(sr["status"]),
                    "error_code": redact_text(str(sr["error_code"]))
                    if sr["error_code"] is not None
                    else None,
                    "attempt": att,
                    "started_at": float(sr["started_at"]),
                    "ended_at": float(sr["ended_at"]) if sr["ended_at"] is not None else None,
                    "duration_ms": int(sr["duration_ms"])
                    if sr["duration_ms"] is not None
                    else None,
                    "attributes": attrs_obj,
                    "has_payload": has_pl,
                    "payload_pruned": pl_pruned,
                    "payload": pl_obj,
                }
            )

        runs_out: list[Row] = []
        for rr in run_rows:
            r_id = str(rr["id"])
            tid = str(rr["trace_id"] or run_trace_id(r_id))
            run_leases = sorted(leases_by_run.get(r_id, []), key=lambda item: item[0])
            canonical_lease: str | None = None
            if rr["committed_lease"]:
                canonical_lease = str(rr["committed_lease"])
            elif rr["lease"]:
                canonical_lease = str(rr["lease"])
            elif run_leases:
                canonical_lease = run_leases[-1][1]

            cur_spans = (
                spans_by_run_lease.get((r_id, canonical_lease), [])
                if canonical_lease is not None
                else []
            )
            cur_attempt_num = (
                cur_spans[0]["attempt"]
                if cur_spans
                else max(1, int(rr["attempts"] or 1))
            )
            root_sp = next((s for s in cur_spans if s["parent_span_id"] is None), None)
            superseded_out: list[Row] = []
            for att_num, l_id in run_leases:
                if l_id == canonical_lease:
                    continue
                superseded_out.append(
                    {
                        "attempt": att_num,
                        "spans": spans_by_run_lease.get((r_id, l_id), []),
                    }
                )
            eff_agent_id = str(rr["eff_agent_id"]) if rr.get("eff_agent_id") else None
            is_router_run = eff_agent_id is None or str(rr["mode"]) == "stage_plan"
            runs_out.append(
                {
                    "run_id": r_id,
                    "origin_run_id": rr["origin_run_id"],
                    "resumed_from_run": rr["resumed_from_run"],
                    "peer_resume": rr["peer_resume"],
                    **links.get(r_id, {}),
                    "seq": int(rr["seq"]),
                    "mode": str(rr["mode"]),
                    "state": str(rr["state"]),
                    "executor_kind": "router" if is_router_run else "agent",
                    "agent_id": None if is_router_run else eff_agent_id,
                    "agent_name": "Router"
                    if is_router_run
                    else redact_text(str(rr.get("agent_name") or eff_agent_id or "Agent")),
                    "handle": None
                    if is_router_run
                    else (str(rr["agent_handle"]) if rr.get("agent_handle") else None),
                    "stage_index": int(rr.get("stage_index") or 0),
                    "trigger_kind": str(rr.get("trigger_kind") or "direct"),
                    "hop_index": int(rr.get("hop_index") or 0),
                    "trace_id": tid,
                    "attempts": int(rr["attempts"] or 0),
                    "queued_at": float(rr["queued_at"]) if rr["queued_at"] is not None else None,
                    "first_started_at": float(rr["first_started_at"])
                    if rr["first_started_at"] is not None
                    else None,
                    "error_code": str(rr["error_code"]) if rr["error_code"] is not None else None,
                    "watchdog_summary": redact_value(dict(rr["watchdog_summary"]))
                    if isinstance(rr["watchdog_summary"], dict)
                    else None,
                    "current_attempt": {
                        "attempt": cur_attempt_num,
                        "root_span_id": root_sp["span_id"] if root_sp is not None else None,
                        "spans": cur_spans,
                    },
                    "superseded_attempts": superseded_out,
                    "receipt_steps": receipt_steps.get(r_id, []),
                }
            )
        return {
            "thread_id": str(task["thread_id"]),
            "task_id": str(task["id"]),
            "status": str(task["status"]),
            "runs": runs_out,
        }

    def _enroll_task_agent(
        self,
        db: TxConn,
        *,
        task_id: str,
        ws: str,
        agent_id: str,
        version: int,
        added_by: str | None,
        role_in_task: str = "peer",
        created: float | None = None,
    ) -> Row:
        from .mentions import allocate_handle

        existing = db.execute(
            """SELECT ta.*, a.display_name AS name
               FROM task_agents ta
               JOIN agents a ON a.id = ta.agent_id
               WHERE ta.task = %s AND ta.agent_id = %s""",
            (task_id, agent_id),
        ).fetchone()
        if existing is not None:
            if not existing["active"]:
                db.execute(
                    "UPDATE task_agents SET active = TRUE WHERE task = %s AND agent_id = %s",
                    (task_id, agent_id),
                )
            return dict(existing) | {"active": True}

        taken = [
            str(r["handle"])
            for r in db.execute(
                "SELECT handle FROM task_agents WHERE task = %s", (task_id,)
            ).fetchall()
        ]
        ver_row = one(
            db,
            """SELECT v.name, a.display_name
               FROM versions v
               JOIN agents a ON a.id = v.agent
               WHERE v.agent = %s AND v.version = %s AND a.ws = %s""",
            (agent_id, version, ws),
        )
        handle = allocate_handle(str(ver_row["name"]), agent_id, taken)
        ts = float(created) if created is not None else time.time()
        db.execute(
            """INSERT INTO task_agents (
                   task, agent_id, version, handle, role_in_task, active, added_by, created
               ) VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)""",
            (task_id, agent_id, version, handle, role_in_task, added_by, ts),
        )
        return {
            "task": task_id,
            "agent_id": agent_id,
            "version": version,
            "handle": handle,
            "role_in_task": role_in_task,
            "active": True,
            "added_by": added_by,
            "created": ts,
            "name": str(ver_row["display_name"]),
        }

    def _task_roster_rows(
        self,
        db: TxConn,
        task_id: str,
        ws: str,
        *,
        active_only: bool = False,
    ) -> list[Row]:
        from .model_connections import resolve

        legacy_digest = self._resolve_legacy_search_digest(db)
        rows = db.execute(
            f"""SELECT ta.task, ta.agent_id AS id, ta.agent_id, ta.version, ta.handle,
                       ta.role_in_task, ta.active, ta.added_by, ta.created,
                       a.display_name AS name, a.display_name,
                       v.instructions, v.system_tools, v.tools, v.model,
                       EXISTS(
                           SELECT 1 FROM thread_checkpoints tc
                           WHERE tc.task = ta.task AND tc.agent_id = ta.agent_id
                             AND tc.interrupt_id IS NOT NULL
                       ) AS has_pending_question,
                       (SELECT r.state FROM runs r
                        WHERE r.task = ta.task AND r.agent_id = ta.agent_id
                          AND r.state != 'cancelled'
                        ORDER BY r.seq DESC LIMIT 1) AS latest_run_state
                FROM task_agents ta
                JOIN agents a ON a.id = ta.agent_id
                JOIN versions v ON v.agent = ta.agent_id AND v.version = ta.version
                WHERE ta.task = %s {"AND ta.active = TRUE" if active_only else ""}
                ORDER BY ta.created ASC, ta.agent_id ASC""",
            (task_id,),
        ).fetchall()
        out: list[Row] = []
        for row in rows:
            raw_sys = row["system_tools"]
            parsed_sys = json.loads(raw_sys) if isinstance(raw_sys, str) else raw_sys
            raw_tools = (
                list(row["tools"])
                if isinstance(row["tools"], list)
                else json.loads(str(row["tools"] or "[]"))
            )
            norm_sys, norm_ext = normalize_version_tools(
                parsed_sys, raw_tools, legacy_search_digest=legacy_digest
            )
            eff = resolve(db, ws, self.cfg.default_model, str(row["agent_id"]))
            out.append(
                dict(row)
                | {
                    "system_tools": norm_sys,
                    "system_tools_raw": parsed_sys,
                    "tools": norm_ext,
                    "effective_model": eff["model"],
                    "active": bool(row["active"]),
                    "has_pending_question": bool(row["has_pending_question"]),
                }
            )
        return out

    def thread_agents(self, user: Row, thread_id: str) -> list[Row]:
        with self.connection() as db:
            task = one(
                db,
                "SELECT id, ws, owner FROM tasks WHERE thread_id = %s AND ws = %s",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            return self._task_roster_rows(db, str(task["id"]), str(task["ws"]), active_only=False)

    def invite_thread_agent(self, user: Row, thread_id: str, agent_id: str) -> Row:
        with self.connection(True) as db:
            task = one(
                db,
                """SELECT t.id, t.ws, t.owner,
                          EXISTS(
                              SELECT 1 FROM delegated_tasks d
                              WHERE d.child_task = t.id AND d.outcome_run IS NOT NULL
                          ) AS assignment_closed
                   FROM tasks t
                   WHERE t.thread_id = %s AND t.ws = %s
                   FOR UPDATE OF t""",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            if task["assignment_closed"]:
                raise Problem(409, "child_completed")
            if (
                db.execute(
                    "SELECT 1 FROM pending_routes WHERE task = %s AND route_scope = 'task_assign'",
                    (task["id"],),
                ).fetchone()
                is not None
            ):
                raise Problem(409, "task_routing_pending")
            latest_ver = one(
                db,
                """SELECT a.id, v.version
                   FROM agents a
                   JOIN versions v ON v.agent = a.id
                   WHERE a.id = %s AND a.ws = %s
                   ORDER BY v.version DESC LIMIT 1""",
                (agent_id, user["ws"]),
            )
            entry = self._enroll_task_agent(
                db,
                task_id=str(task["id"]),
                ws=str(task["ws"]),
                agent_id=str(latest_ver["id"]),
                version=int(latest_ver["version"]),
                added_by=str(user["id"]),
            )
            latest_run = db.execute(
                "SELECT id FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                (task["id"],),
            ).fetchone()
            if latest_run is not None:
                record(
                    db,
                    str(latest_run["id"]),
                    "agent_invited",
                    {
                        "agent_id": entry["agent_id"],
                        "agent": entry["name"],
                        "handle": entry["handle"],
                        "version": entry["version"],
                        "added_by": user["username"],
                    },
                )
            roster = self._task_roster_rows(db, str(task["id"]), str(task["ws"]), active_only=False)
            return next(r for r in roster if r["agent_id"] == entry["agent_id"])

    def remove_thread_agent(self, user: Row, thread_id: str, agent_id: str) -> Row:
        with self.connection(True) as db:
            task = one(
                db,
                "SELECT id, ws, owner FROM tasks WHERE thread_id = %s AND ws = %s FOR UPDATE",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            target = db.execute(
                """SELECT ta.agent_id, ta.handle, ta.version, ta.active, a.display_name AS name
                   FROM task_agents ta
                   JOIN agents a ON a.id = ta.agent_id
                   WHERE ta.task = %s AND ta.agent_id = %s""",
                (task["id"], agent_id),
            ).fetchone()
            if target is None or not target["active"]:
                raise Problem(404, "not_found")
            active_cnt_row = db.execute(
                "SELECT COUNT(*) AS cnt FROM task_agents WHERE task = %s AND active = TRUE",
                (task["id"],),
            ).fetchone()
            if int(active_cnt_row["cnt"] if active_cnt_row else 0) <= 1:
                raise Problem(409, "last_agent_cannot_be_removed")
            db.execute(
                "UPDATE task_agents SET active = FALSE WHERE task = %s AND agent_id = %s",
                (task["id"], agent_id),
            )
            peer_waits.invalidate(self, db, task["id"], "agent_not_in_thread", agent=agent_id)
            self._recompute_task_status(db, task["id"])
            latest_run = db.execute(
                "SELECT id FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                (task["id"],),
            ).fetchone()
            if latest_run is not None:
                record(
                    db,
                    str(latest_run["id"]),
                    "agent_removed",
                    {
                        "agent_id": agent_id,
                        "agent": str(target["name"]),
                        "handle": str(target["handle"]),
                        "removed_by": user["username"],
                    },
                )
            return {
                "ok": True,
                "agent_id": agent_id,
                "handle": str(target["handle"]),
                "active": False,
            }

    def _snapshot_agent_model_binding(
        self,
        db: TxConn,
        ws: str,
        task_id: str,
        agent_id: str,
        version: int,
    ) -> dict[str, Any]:
        from .model_connections import resolve

        del task_id, version
        setting = resolve(db, ws, self.cfg.default_model, agent_id)
        return {
            "agent": {"revision": setting.get("revision"), "model": setting["model"]},
        }

    @staticmethod
    def _apply_model_binding_snapshot(
        db: TxConn,
        run_id: str,
        agent_id: str,
        version: int,
        snapshot: Mapping[str, Any],
    ) -> None:
        from .model_connections import bind

        ag = snapshot.get("agent")
        if isinstance(ag, Mapping):
            bind(
                db,
                run_id,
                "agent",
                {"revision": ag.get("revision"), "model": str(ag["model"])},
                agent=agent_id,
                version=version,
            )

    def _preempt_autonomous_handoffs(self, db: TxConn, task_id: str) -> int:
        row = db.execute(
            """UPDATE tasks
               SET human_turn_epoch = COALESCE(human_turn_epoch, 0) + 1
               WHERE id = %s
               RETURNING human_turn_epoch""",
            (task_id,),
        ).fetchone()
        assert row is not None
        new_epoch = int(row["human_turn_epoch"])
        peer_waits.invalidate(self, db, task_id, "preempted_by_user")
        db.execute(
            """UPDATE task_work_items
               SET status = 'cancelled',
                   cancel_reason = 'preempted_by_user'
               WHERE task = %s
                 AND trigger_kind = 'agent_handoff'
                 AND status IN ('planning', 'pending', 'queued')
                 AND NOT EXISTS (
                     SELECT 1 FROM runs ar
                     WHERE ar.id = task_work_items.run_id
                       AND (
                           ar.mode = 'rerun'
                           OR ar.question_id IS NOT NULL
                           OR ar.resume_payload IS NOT NULL
                           OR ar.answered_interrupt_id IS NOT NULL
                       )
                 )""",
            (task_id,),
        )
        cancelled_runs = db.execute(
            """UPDATE runs
               SET state = 'cancelled',
                   error_code = 'preempted_by_user',
                   lease = NULL,
                   lease_until = NULL
               WHERE task = %s
                 AND trigger_kind = 'agent_handoff'
                 AND state = 'queued'
                 AND mode != 'rerun'
                 AND question_id IS NULL
                 AND resume_payload IS NULL
                 AND answered_interrupt_id IS NULL
               RETURNING id""",
            (task_id,),
        ).fetchall()
        for cr in cancelled_runs:
            record(db, str(cr["id"]), "cancelled", {"reason": "preempted_by_user"})
        return new_epoch

    @staticmethod
    def _recompute_task_status(db: TxConn, task_id: str) -> tuple[str, str | None]:
        running = db.execute(
            """SELECT state FROM runs
               WHERE task = %s AND state IN ('running', 'awaiting_children')
               ORDER BY (state = 'running') DESC, seq DESC
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        if running is not None:
            status = str(running["state"])
            db.execute(
                "UPDATE tasks SET status = %s, question_id = NULL WHERE id = %s",
                (status, task_id),
            )
            return status, None

        # A queued run only makes the task 'queued' if it is not blocked behind its own Agent's open wait.
        claimable_queued = db.execute(
            """SELECT 1 FROM runs r
               WHERE r.task = %s
                 AND r.state = 'queued'
                 AND (
                     r.agent_id IS NULL
                     OR r.mode IN ('stage_plan', 'rerun')
                     OR r.question_id IS NOT NULL
                     OR r.resume_payload IS NOT NULL
                     OR (
                         NOT EXISTS (
                             SELECT 1 FROM thread_checkpoints tc
                             WHERE tc.task = r.task
                               AND tc.agent_id = r.agent_id
                               AND tc.interrupt_id IS NOT NULL
                               AND NOT EXISTS (
                                   SELECT 1 FROM runs lr
                                   WHERE lr.task = tc.task
                                     AND lr.agent_id = tc.agent_id
                                     AND lr.state IN ('completed', 'failed')
                                     AND lr.seq > COALESCE(
                                         (SELECT MAX(wr.seq) FROM runs wr
                                          WHERE wr.task = tc.task
                                            AND wr.agent_id = tc.agent_id
                                            AND wr.state IN ('waiting','awaiting_children')),
                                         0
                                     )
                               )
                         )
                         AND NOT EXISTS (
                             SELECT 1 FROM runs w_run
                             WHERE w_run.task = r.task
                               AND w_run.agent_id = r.agent_id
                               AND w_run.state = 'waiting'
                               AND NOT EXISTS (
                                   SELECT 1 FROM runs later
                                   WHERE later.task = w_run.task
                                     AND later.agent_id = w_run.agent_id
                                     AND later.seq > w_run.seq
                                     AND (
                                         later.state IN ('completed', 'failed', 'running')
                                         OR later.question_id IS NOT NULL
                                         OR later.resume_payload IS NOT NULL
                                     )
                               )
                         )
                     )
                 )
                 AND (
                     r.batch_id IS NULL
                     OR NOT EXISTS (
                         SELECT 1 FROM task_work_items pw
                         WHERE pw.batch_id = r.batch_id
                           AND pw.stage_index < r.stage_index
                           AND pw.status != 'completed'
                           AND NOT (pw.status = 'cancelled' AND pw.cancel_reason = 'delegated_to_lead')
                     )
                 )
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        if claimable_queued is not None:
            db.execute(
                "UPDATE tasks SET status = 'queued', question_id = NULL WHERE id = %s",
                (task_id,),
            )
            return "queued", None

        wait_cp = db.execute(
            """SELECT tc.question_id, tc.pending_questions
               FROM thread_checkpoints tc
               WHERE tc.task = %s
                 AND tc.interrupt_id IS NOT NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM runs lr
                     WHERE lr.task = tc.task
                       AND lr.agent_id = tc.agent_id
                       AND lr.state IN ('completed', 'failed')
                       AND lr.seq > COALESCE(
                           (SELECT MAX(wr.seq) FROM runs wr
                            WHERE wr.task = tc.task
                              AND wr.agent_id = tc.agent_id
                              AND wr.state IN ('waiting','awaiting_children')),
                           0
                       )
                 )
               ORDER BY tc.agent_id ASC
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        if wait_cp is not None:
            qid = str(wait_cp["question_id"]) if wait_cp["question_id"] else None
            if (
                qid is None
                and isinstance(wait_cp["pending_questions"], list)
                and wait_cp["pending_questions"]
            ):
                first_q = wait_cp["pending_questions"][0]
                if isinstance(first_q, dict) and first_q.get("question_id"):
                    qid = str(first_q["question_id"])
            db.execute(
                "UPDATE tasks SET status = 'waiting', question_id = %s WHERE id = %s",
                (qid, task_id),
            )
            return "waiting", qid

        # Check legacy checkpointless waiting runs (only if not superseded by a later non-queued/non-cancelled run)
        waiting_run = db.execute(
            """SELECT r.id,
                      (SELECT e.data->>'question_id' FROM run_events e
                       WHERE e.run = r.id AND e.kind = 'waiting'
                       ORDER BY e.seq DESC LIMIT 1) AS qid
               FROM runs r
               WHERE r.task = %s AND r.state = 'waiting'
                 AND NOT EXISTS (
                     SELECT 1 FROM runs later
                     WHERE later.task = r.task
                       AND COALESCE(later.agent_id, '') = COALESCE(r.agent_id, '')
                       AND later.seq > r.seq
                       AND later.state NOT IN ('cancelled', 'included', 'continued')
                       AND (later.state != 'queued' OR later.question_id IS NOT NULL OR later.resume_payload IS NOT NULL)
                 )
               ORDER BY r.seq DESC LIMIT 1""",
            (task_id,),
        ).fetchone()
        if waiting_run is not None:
            qid = str(waiting_run["qid"]) if waiting_run["qid"] else None
            db.execute(
                "UPDATE tasks SET status = 'waiting', question_id = %s WHERE id = %s",
                (qid, task_id),
            )
            return "waiting", qid

        # Check for any unrecovered failed Agent or active unbound router run
        failed_any = db.execute(
            """SELECT 1
               FROM (
                   SELECT DISTINCT ON (COALESCE(r.agent_id, '__router__'))
                          r.id, r.agent_id, r.mode, r.state
                   FROM runs r
                   WHERE r.task = %s AND r.state NOT IN ('cancelled', 'included', 'continued')
                   ORDER BY COALESCE(r.agent_id, '__router__'), r.seq DESC
               ) latest_per_actor
               WHERE state = 'failed'
                 AND (
                     agent_id IS NOT NULL
                     OR mode = 'stage_plan'
                     OR EXISTS (
                         SELECT 1 FROM pending_routes p
                         WHERE p.run = latest_per_actor.id
                            OR (p.task = %s AND p.route_scope = 'task_assign')
                     )
                 )
               LIMIT 1""",
            (task_id, task_id),
        ).fetchone()
        if failed_any is not None:
            db.execute(
                "UPDATE tasks SET status = 'failed', question_id = NULL WHERE id = %s",
                (task_id,),
            )
            return "failed", None

        db.execute(
            "UPDATE tasks SET status = 'completed', question_id = NULL WHERE id = %s",
            (task_id,),
        )
        return "completed", None

    def add_member(self, username: str, password: str) -> None:
        if not username.strip() or len(username.strip()) > 180 or not 1 <= len(password) <= 1024:
            raise ValueError(
                "Use a login name of 1–180 characters and a password of 1–1024 characters."
            )
        encoded = salted_password(password)
        with self.connection(True) as db:
            inserted = db.execute(
                """INSERT INTO users (id, ws, username, password)
                   SELECT %s, ws, %s, %s FROM users WHERE id = 'owner'
                   ON CONFLICT (username) DO NOTHING""",
                (uid(), username.strip(), encoded),
            )
            if not inserted.rowcount:
                raise ValueError("That login name already exists.")

    def session_revisions(self, token_hashes: tuple[str, ...]) -> dict[str, int]:
        from .channels import load_channel_map

        if not token_hashes:
            return {}
        placeholders = ",".join("%s" for _ in token_hashes)
        snap = load_channel_map()
        with self.connection() as db:
            sessions = db.execute(
                f"""SELECT s.token, u.id AS user_id, u.ws, u.username,
                           COALESCE(c.revision, 0) AS catalog_rev
                    FROM sessions s
                    JOIN users u ON u.id = s."user"
                    LEFT JOIN agent_catalog_revisions c ON c.ws = u.ws
                    WHERE s.token IN ({placeholders}) AND s.expires > %s""",
                (*token_hashes, time.time()),
            ).fetchall()
            if not sessions:
                return {}
            ws_channel_digests: dict[str, str | None] = {}
            revisions: dict[str, int] = {}
            for row in sessions:
                ws = str(row["ws"])
                if ws not in ws_channel_digests:
                    has_channels = (
                        db.execute(
                            "SELECT 1 FROM event_channels WHERE ws = %s LIMIT 1", (ws,)
                        ).fetchone()
                        is not None
                        or db.execute(
                            "SELECT 1 FROM channel_threads WHERE ws = %s LIMIT 1", (ws,)
                        ).fetchone()
                        is not None
                    )
                    if has_channels:
                        ch_rows = [
                            [
                                r["id"],
                                r["name"],
                                r["agent_id"],
                                r["trigger_handle"],
                                r["events"],
                                r["repositories"],
                                r["interval_seconds"],
                                bool(r["enabled"]),
                                r["error"],
                                r["last_sync"],
                            ]
                            for r in db.execute(
                                """SELECT id, name, agent_id, trigger_handle, events, repositories,
                                          interval_seconds, enabled, error, last_sync
                                   FROM event_channels WHERE ws = %s ORDER BY id""",
                                (ws,),
                            ).fetchall()
                        ]
                        ws_channel_digests[ws] = hashlib.sha256(
                            json.dumps(
                                {"map": snap.digest, "channels": ch_rows},
                                separators=(",", ":"),
                            ).encode("utf-8")
                        ).hexdigest()
                    else:
                        ws_channel_digests[ws] = None
                user_row: Row = {
                    "id": str(row["user_id"]),
                    "ws": ws,
                    "username": str(row["username"]),
                }
                ord_row = db.execute(
                    """SELECT COALESCE(MAX(e.seq), 0) AS max_seq
                       FROM effective_task_members m
                       JOIN runs r ON r.task = m.task
                       JOIN run_events e ON e.run = r.id
                       WHERE m.member = %s AND r.ws = %s
                         AND r.task NOT IN (SELECT task FROM channel_threads)
                         AND r.task NOT IN (
                             SELECT l.child_task FROM delegation_links l
                             JOIN channel_threads ct ON ct.task = l.parent_task
                         )""",
                    (user_row["id"], ws),
                ).fetchone()
                ordinary_seq = int(ord_row["max_seq"]) if ord_row is not None else 0
                channel_seq = 0
                if ws_channel_digests[ws] is not None:
                    is_admin, allowed_repos = self._authorized_channel_scope(user_row)
                    if allowed_repos:
                        repo_ph = ",".join("%s" for _ in allowed_repos)
                        repo_pred = f"ct.repo IN ({repo_ph})"
                        repo_args: tuple[object, ...] = allowed_repos
                    else:
                        repo_pred = "FALSE"
                        repo_args = ()
                    admin_flag = bool(is_admin)
                    ch_seq_row = db.execute(
                        f"""SELECT COALESCE(MAX(e.seq), 0) AS max_seq
                            FROM runs r
                            JOIN run_events e ON e.run = r.id
                            WHERE r.ws = %s AND (
                                r.task IN (
                                    SELECT t.id FROM tasks t
                                    JOIN channel_threads ct ON ct.task = t.id
                                    WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})
                                )
                                OR r.task IN (
                                    SELECT l.child_task FROM delegation_links l
                                    JOIN tasks t ON t.id = l.parent_task
                                    JOIN channel_threads ct ON ct.task = t.id
                                    WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})
                                )
                            )""",
                        (
                            ws,
                            ws,
                            admin_flag,
                            user_row["id"],
                            *repo_args,
                            ws,
                            admin_flag,
                            user_row["id"],
                            *repo_args,
                        ),
                    ).fetchone()
                    channel_seq = int(ch_seq_row["max_seq"]) if ch_seq_row is not None else 0
                base_rev = max(ordinary_seq, channel_seq) + int(row["catalog_rev"])
                ch_digest = ws_channel_digests[ws]
                if ch_digest is not None:
                    revisions[str(row["token"])] = (
                        (int(ch_digest[:8], 16) + 1) * 1_000_000 + base_rev
                    )
                else:
                    revisions[str(row["token"])] = base_rev
            return revisions

    def invite(self, user: Row, thread: str, username: str) -> None:
        with self.connection(True) as db:
            task = one(
                db,
                "SELECT id, ws, owner FROM tasks WHERE thread_id = %s AND ws = %s FOR UPDATE",
                (thread, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            if self._channel_thread_repo(db, str(task["id"])) is not None:
                raise Problem(403, "channel_membership_managed")
            if task["owner"] != user["id"]:
                raise Problem(403, "access_denied")
            member = db.execute(
                "SELECT id FROM users WHERE username = %s AND ws = %s",
                (username, user["ws"]),
            ).fetchone()
            if member is None:
                raise Problem(404, "member_not_found")
            added = db.execute(
                "INSERT INTO task_members (member, task) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (member["id"], task["id"]),
            )
            if added.rowcount:
                run = one(
                    db,
                    "SELECT id FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                    (task["id"],),
                )
                record(db, run["id"], "member_invited", {"username": username})

    def login(self, username: str, password: str, locale: str | None) -> tuple[str, Row]:
        with self.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username = %s", (username,)).fetchone()
        salt, expected = (row["password"] if row else "00" * 16 + ":" + "00" * 64).split(":")
        if not hmac.compare_digest(password_hash(password, salt), expected) or not row:
            raise Problem(401, "invalid_login")
        token = secrets.token_urlsafe(32)
        with self.connection(True) as db:
            db.execute("DELETE FROM sessions WHERE expires <= %s", (time.time(),))
            db.execute(
                'INSERT INTO sessions (token, "user", expires) VALUES (%s, %s, %s)',
                (self.digest(token), row["id"], time.time() + 7 * 86400),
            )
            if locale:
                db.execute("UPDATE users SET locale = %s WHERE id = %s", (locale, row["id"]))
        return token, self.identity(token)

    @staticmethod
    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def identity(self, token: str) -> Row:
        with self.connection() as db:
            row = db.execute(
                'SELECT u.id, u.ws, u.username, u.locale FROM users u '
                'JOIN sessions s ON s."user" = u.id WHERE s.token = %s AND s.expires > %s',
                (self.digest(token), time.time()),
            ).fetchone()
            if not row:
                raise Problem(401, "login_required")
            return dict(row)

    def logout(self, token: str) -> None:
        with self.connection(True) as db:
            db.execute("DELETE FROM sessions WHERE token = %s", (self.digest(token),))

    def locale(self, user: Row, locale: str) -> Row:
        with self.connection(True) as db:
            db.execute("UPDATE users SET locale = %s WHERE id = %s", (locale, user["id"]))
        return {**user, "locale": locale}

    @staticmethod
    def _format_agent(
        row: Row,
        effective_model: str | None = None,
        *,
        legacy_search_digest: str | None = None,
    ) -> Row:
        item = dict(row)
        limits = {
            "max_input_tokens": int(item.pop("max_input_tokens", DEFAULT_MAX_INPUT_TOKENS)),
            "max_model_calls": int(item.pop("max_model_calls", DEFAULT_MAX_MODEL_CALLS)),
            "max_run_seconds": int(item.pop("max_run_seconds", DEFAULT_MAX_RUN_SECONDS)),
        }
        raw_sys = item.get("system_tools")
        parsed_sys = json.loads(raw_sys) if isinstance(raw_sys, str) else raw_sys
        raw_tools = (
            json.loads(item["tools"]) if isinstance(item["tools"], str) else list(item["tools"])
        )
        norm_sys, norm_ext = normalize_version_tools(
            parsed_sys, raw_tools, legacy_search_digest=legacy_search_digest
        )
        item.pop("watchdog_mode", None)
        result = item | {
            "capability_groups": capability_groups_for_system_tools(norm_sys),
            "capability_groups_partial": partial_capability_groups(norm_sys),
            "system_tools": norm_sys,
            "tools": norm_ext,
            "skill_ids": (
                json.loads(item["skill_ids"])
                if isinstance(item["skill_ids"], str)
                else list(item["skill_ids"])
            ),
            "api_compatibility": str(item.get("api_compatibility") or "openai"),
            "reasoning_enabled": bool(item.get("reasoning_enabled", False)),
            "reasoning_effort": str(item.get("reasoning_effort") or "medium"),
            "fallback_model_connection": item.get("fallback_model_connection"),
            "harness_limits": limits,
        }
        if effective_model is not None:
            result["effective_model"] = effective_model
        return result

    def agents(self, user: Row) -> list[Row]:
        from .model_connections import resolve

        with self.connection() as db:
            legacy_digest = self._resolve_legacy_search_digest(db)
            rows = db.execute(
                CURRENT_AGENTS + " ORDER BY a.seq",
                (user["ws"],),
            ).fetchall()
            return [
                self._format_agent(
                    r,
                    resolve(db, user["ws"], self.cfg.default_model, r["id"])["model"],
                    legacy_search_digest=legacy_digest,
                )
                for r in rows
            ]

    @staticmethod
    def _active_pending_questions(
        db: TxConn,
        task_id: str,
        fallback_interrupt_id: str | None = None,
        *,
        agent_id: str | None = None,
    ) -> list[Row]:
        if agent_id is not None:
            cps = db.execute(
                """SELECT tc.agent_id, tc.question_id, tc.question_options,
                          tc.pending_questions, tc.interrupt_id,
                          a.display_name AS agent_name, ta.handle
                   FROM thread_checkpoints tc
                   JOIN agents a ON a.id = tc.agent_id
                   LEFT JOIN task_agents ta ON ta.task = tc.task AND ta.agent_id = tc.agent_id
                   WHERE tc.task = %s AND tc.agent_id = %s
                     AND (%s::text IS NOT NULL OR tc.interrupt_id IS NOT NULL)
                     AND (tc.question_id IS NOT NULL OR tc.pending_questions IS NOT NULL)
                     AND NOT EXISTS (
                         SELECT 1 FROM runs lr
                         WHERE lr.task = tc.task
                           AND lr.agent_id = tc.agent_id
                           AND lr.state IN ('completed', 'failed')
                           AND lr.seq > COALESCE(
                               (SELECT MAX(wr.seq) FROM runs wr
                                WHERE wr.task = tc.task
                                  AND wr.agent_id = tc.agent_id
                                  AND wr.state IN ('waiting','awaiting_children')),
                               0
                           )
                     )""",
                (task_id, agent_id, fallback_interrupt_id),
            ).fetchall()
        else:
            cps = db.execute(
                """SELECT tc.agent_id, tc.question_id, tc.question_options,
                          tc.pending_questions, tc.interrupt_id,
                          a.display_name AS agent_name, ta.handle
                   FROM thread_checkpoints tc
                   JOIN agents a ON a.id = tc.agent_id
                   LEFT JOIN task_agents ta ON ta.task = tc.task AND ta.agent_id = tc.agent_id
                   WHERE tc.task = %s
                     AND tc.interrupt_id IS NOT NULL
                     AND (tc.question_id IS NOT NULL OR tc.pending_questions IS NOT NULL)
                     AND NOT EXISTS (
                         SELECT 1 FROM runs lr
                         WHERE lr.task = tc.task
                           AND lr.agent_id = tc.agent_id
                           AND lr.state IN ('completed', 'failed')
                           AND lr.seq > COALESCE(
                               (SELECT MAX(wr.seq) FROM runs wr
                                WHERE wr.task = tc.task
                                  AND wr.agent_id = tc.agent_id
                                  AND wr.state IN ('waiting','awaiting_children')),
                               0
                           )
                     )
                   ORDER BY tc.agent_id ASC""",
                (task_id,),
            ).fetchall()
        if cps:
            collected: list[Row] = []
            for cp in cps:
                cp_qid = cp["question_id"]
                eff_intr = fallback_interrupt_id or cp["interrupt_id"]
                meta = {
                    "agent_id": str(cp["agent_id"]),
                    "agent_name": str(cp["agent_name"]),
                    "handle": str(cp["handle"]) if cp.get("handle") else None,
                }
                pending_list = cp["pending_questions"]
                if isinstance(pending_list, list) and pending_list:
                    items = [dict(x) for x in pending_list]
                    if len(items) == 1:
                        items[0] = {
                            **items[0],
                            "question_id": cp_qid or items[0].get("question_id"),
                            "interrupt_id": items[0].get("interrupt_id") or eff_intr,
                        }
                    for item in items:
                        collected.append({**meta, **item})
                elif cp_qid is not None:
                    opts_raw = cp["question_options"]
                    collected.append(
                        {
                            **meta,
                            "question_id": cp_qid,
                            "interrupt_id": eff_intr,
                            "text": "",
                            "options": list(opts_raw) if isinstance(opts_raw, list) else [],
                            "mcp_server": None,
                        }
                    )
            if collected:
                return collected

        # Legacy fallback only for runs that are STILL actively waiting (not already answered/completed)
        row = db.execute(
            """SELECT e.data->>'question_id' AS qid,
                      e.data->'question_options' AS opts,
                      e.data->'pending_questions' AS pending,
                      COALESCE(r.agent_id, t.agent_id) AS eff_agent_id,
                      a.display_name AS agent_name,
                      ta.handle
               FROM run_events e
               JOIN runs r ON r.id = e.run
               JOIN tasks t ON t.id = r.task
               LEFT JOIN agents a ON a.id = COALESCE(r.agent_id, t.agent_id)
               LEFT JOIN task_agents ta ON ta.task = r.task AND ta.agent_id = COALESCE(r.agent_id, t.agent_id)
               WHERE r.task = %s
                 AND r.state = 'waiting'
                 AND e.kind = 'waiting'
                 AND (%s::text IS NULL OR COALESCE(r.agent_id, t.agent_id) = %s)
                 AND NOT EXISTS (
                     SELECT 1 FROM runs later
                     WHERE later.task = r.task
                       AND COALESCE(later.agent_id, t.agent_id) = COALESCE(r.agent_id, t.agent_id)
                       AND later.seq > r.seq
                       AND later.state IN ('completed', 'failed', 'running')
                 )
               ORDER BY e.seq DESC LIMIT 1""",
            (task_id, agent_id, agent_id),
        ).fetchone()
        if row is None:
            return []
        event_qid = row["qid"]
        ev_meta: dict[str, Any] = {}
        if row.get("eff_agent_id"):
            ev_meta["agent_id"] = str(row["eff_agent_id"])
        if row.get("agent_name"):
            ev_meta["agent_name"] = str(row["agent_name"])
        if row.get("handle"):
            ev_meta["handle"] = str(row["handle"])
        if isinstance(row["pending"], list) and row["pending"]:
            ev_items = [dict(x) for x in row["pending"]]
            if len(ev_items) == 1:
                ev_items[0] = {
                    **ev_meta,
                    **ev_items[0],
                    "question_id": event_qid,
                    "interrupt_id": ev_items[0].get("interrupt_id") or fallback_interrupt_id,
                }
            else:
                ev_items = [{**ev_meta, **item} for item in ev_items]
            return ev_items
        return [
            {
                **ev_meta,
                "question_id": event_qid,
                "interrupt_id": fallback_interrupt_id,
                "text": "",
                "options": list(row["opts"]) if isinstance(row["opts"], list) else [],
                "mcp_server": None,
            }
        ]

    def rename_agent(self, user: Row, agent_id: str, name: str) -> Row:
        with self.connection(True) as db:
            current = one(db, CURRENT_AGENTS + " AND a.id = %s", (user["ws"], agent_id))
            if name != current["name"]:
                db.execute("UPDATE agents SET display_name = %s WHERE id = %s", (name, agent_id))
                agent_catalog_changed(db, user["ws"])
            return {"id": agent_id, "name": name, "version": current["version"]}

    def save_agent(self, user: Row, data: Row, agent_id: str | None = None) -> Row:
        with self.connection(True) as db:
            if agent_id:
                one(
                    db,
                    "SELECT id FROM agents WHERE ws = %s AND id = %s FOR UPDATE",
                    (user["ws"], agent_id),
                )
            current = (
                one(db, CURRENT_AGENTS + " AND a.id = %s", (user["ws"], agent_id))
                if agent_id
                else None
            )
            if current and "model" not in data:
                data = data | {"model": current["model"]}
            elif not current and "model" not in data:
                data = data | {"model": ""}
            connection = data.get("model_connection")
            if current and "model_connection" not in data and current["model"] == data["model"]:
                connection = current["model_connection"]
            if connection:
                linked = db.execute(
                    """SELECT v.model
                       FROM model_connections c
                       JOIN model_connection_revisions v ON c.current_revision = v.revision
                       WHERE c.id = %s AND c.ws = %s""",
                    (connection, user["ws"]),
                ).fetchone()
                if linked is None:
                    raise Problem(422, "invalid_model_connection")
                data = data | {"model": linked["model"], "model_connection": connection}
            if current and "fallback_model_connection" not in data:
                fallback = current["fallback_model_connection"]
            else:
                fallback = data.get("fallback_model_connection")
            if fallback:
                exists = db.execute(
                    "SELECT 1 FROM model_connections WHERE id = %s AND ws = %s",
                    (fallback, user["ws"]),
                ).fetchone()
                if exists is None:
                    raise Problem(422, "invalid_model_connection")
            api_compat = str(
                data["api_compatibility"]
                if "api_compatibility" in data
                else (current["api_compatibility"] if current else "openai")
            )
            reasoning_enabled = bool(
                data["reasoning_enabled"]
                if "reasoning_enabled" in data
                else (current["reasoning_enabled"] if current else False)
            )
            if "watchdog_mode" in data or "visible_system_tools" in data:
                raise Problem(422, "invalid_input")
            reasoning_effort = str(
                data["reasoning_effort"]
                if "reasoning_effort" in data
                else (current["reasoning_effort"] if current else "medium")
            )
            prior_limits = {
                "max_input_tokens": int(current["max_input_tokens"])
                if current
                else DEFAULT_MAX_INPUT_TOKENS,
                "max_model_calls": int(current["max_model_calls"])
                if current
                else DEFAULT_MAX_MODEL_CALLS,
                "max_run_seconds": int(current["max_run_seconds"])
                if current
                else DEFAULT_MAX_RUN_SECONDS,
            }
            raw_limits = data.get("harness_limits")
            limits = {
                key: int(raw_limits[key])
                if isinstance(raw_limits, dict) and raw_limits.get(key) is not None
                else prior_limits[key]
                for key in ("max_input_tokens", "max_model_calls", "max_run_seconds")
            }
            if "delegate_ids" in data:
                if data["delegate_ids"] != []:
                    raise Problem(422, "specialist_configuration_removed")
                data = {k: v for k, v in data.items() if k != "delegate_ids"}
            previous_skills = list(current["skill_ids"]) if current else []
            skills = sorted(set(data.get("skill_ids", previous_skills)))
            if skills:
                chosen = db.execute(
                    "SELECT DISTINCT name FROM skill_releases WHERE ws = %s AND id = ANY(%s)",
                    (user["ws"], list(skills)),
                ).fetchall()
                if len(chosen) != len(skills):
                    raise Problem(422, "invalid_skill_selection")
            legacy_digest = self._resolve_legacy_search_digest(db)
            current_norm_sys: list[str] = []
            current_norm_ext: list[str] = []
            if current is not None:
                cur_raw_sys = current.get("system_tools")
                cur_parsed_sys = json.loads(cur_raw_sys) if isinstance(cur_raw_sys, str) else cur_raw_sys
                cur_raw_tools = (
                    json.loads(current["tools"])
                    if isinstance(current["tools"], str)
                    else list(current["tools"])
                )
                current_norm_sys, current_norm_ext = normalize_version_tools(
                    cur_parsed_sys, cur_raw_tools, legacy_search_digest=legacy_digest
                )

            if "capability_groups" in data and "system_tools" in data:
                cg_val = data["capability_groups"]
                st_val = data["system_tools"]
                if (
                    isinstance(cg_val, list)
                    and all(isinstance(x, str) and x in CAPABILITY_GROUP_TOOLS for x in cg_val)
                    and isinstance(st_val, list)
                    and expand_capability_groups(cg_val) == list(st_val)
                ):
                    data = {k: v for k, v in data.items() if k != "capability_groups"}
                else:
                    raise Problem(422, "invalid_input")

            cap_explicit = "capability_groups" in data
            sys_explicit = "system_tools" in data
            tools_explicit = "tools" in data
            if cap_explicit:
                raw_cg = data.pop("capability_groups")
                if not isinstance(raw_cg, list) or any(not isinstance(x, str) for x in raw_cg):
                    raise Problem(422, "invalid_input")
                if len(set(raw_cg)) != len(raw_cg) or any(
                    x not in CAPABILITY_GROUP_TOOLS for x in raw_cg
                ):
                    raise Problem(422, "invalid_tool")
                if "files_write" in raw_cg and "files_read" not in raw_cg:
                    raise Problem(422, "files_read_required")
                chosen_sys_set = set(expand_capability_groups(raw_cg))
            elif sys_explicit:
                if not isinstance(data["system_tools"], list) or any(
                    not isinstance(x, str) for x in data["system_tools"]
                ):
                    raise Problem(422, "invalid_input")
                raw_sys_in = [str(x) for x in data["system_tools"]]
                if len(set(raw_sys_in)) != len(raw_sys_in) or any(
                    x not in SYSTEM_TOOL_DEFINITIONS for x in raw_sys_in
                ):
                    raise Problem(422, "invalid_tool")
                chosen_sys_set = set(raw_sys_in)
                groups = capability_groups_for_system_tools(raw_sys_in)
                if (
                    chosen_sys_set.intersection(CAPABILITY_GROUP_TOOLS["files_write"])
                    and "files_read" not in groups
                ):
                    raise Problem(422, "files_read_required")
                if chosen_sys_set != set(expand_capability_groups(groups)):
                    raise Problem(422, "invalid_tool")
            elif current is not None:
                chosen_sys_set = set(current_norm_sys)
            else:
                chosen_sys_set = set(SYSTEM_TOOL_NAMES)

            if tools_explicit and (
                not isinstance(data["tools"], list)
                or any(not isinstance(x, str) for x in data["tools"])
            ):
                raise Problem(422, "invalid_input")

            if tools_explicit:
                raw_tools_in = [str(x) for x in data["tools"]]
                if len(set(raw_tools_in)) != len(raw_tools_in):
                    raise Problem(422, "invalid_tool")
                has_legacy_search_in_tools = any(
                    is_platform_search_id(x, legacy_search_digest=legacy_digest)
                    for x in raw_tools_in
                )
                if has_legacy_search_in_tools and "web_search" not in chosen_sys_set:
                    # A legacy alias in external tools cannot change the system grant.
                    raise Problem(422, "invalid_tool")
                chosen_ext_tools = [
                    x
                    for x in raw_tools_in
                    if not is_platform_search_id(x, legacy_search_digest=legacy_digest)
                ]
            elif current is not None:
                chosen_ext_tools = list(current_norm_ext)
            else:
                chosen_ext_tools = []

            norm_sys = [name for name in SYSTEM_TOOL_NAMES if name in chosen_sys_set]
            available = set(TOOL_NAMES)
            if user["ws"] == "workspace":
                available.update(
                    str(row["id"])
                    for row in db.execute(
                        "SELECT id FROM plugin_tools JOIN plugin_wheels USING (digest) WHERE published = TRUE"
                    )
                )
            available.update(
                str(r["id"])
                for r in db.execute(
                    """SELECT t.id
                       FROM mcp_tools t
                       JOIN mcp_servers s ON s.id = t.server
                       WHERE t.active AND NOT s.deleted AND s.ws = %s""",
                    (user["ws"],),
                )
            )
            if _table_exists_in_current_schema(db, "mcp_server_resources"):
                available.update(
                    str(r["id"])
                    for r in db.execute(
                        """SELECT r.id
                           FROM mcp_server_resources r
                           JOIN mcp_servers s ON s.id = r.server
                           WHERE r.active AND NOT s.deleted AND s.ws = %s""",
                        (user["ws"],),
                    )
                )
            if any(tool not in available for tool in chosen_ext_tools):
                raise Problem(422, "invalid_tool")
            cap_groups = capability_groups_for_system_tools(norm_sys)
            data = data | {
                "model_connection": connection,
                "fallback_model_connection": fallback,
                "api_compatibility": api_compat,
                "reasoning_enabled": reasoning_enabled,
                "reasoning_effort": reasoning_effort,
                "harness_limits": limits,
                "skill_ids": skills,
                "capability_groups": cap_groups,
                "capability_groups_partial": partial_capability_groups(norm_sys),
                "system_tools": norm_sys,
                "tools": chosen_ext_tools,
            }
            if current:
                if data["name"] != current["name"]:
                    db.execute(
                        "UPDATE agents SET display_name = %s WHERE id = %s",
                        (data["name"], agent_id),
                    )
                if (
                    current["instructions"] == data["instructions"]
                    and current["model"] == data["model"]
                    and current["model_connection"] == connection
                    and current["fallback_model_connection"] == fallback
                    and current["api_compatibility"] == api_compat
                    and bool(current["reasoning_enabled"]) == reasoning_enabled
                    and current["reasoning_effort"] == reasoning_effort
                    and prior_limits == limits
                    and set(current_norm_sys) == set(norm_sys)
                    and set(current_norm_ext) == set(chosen_ext_tools)
                    and set(previous_skills) == set(skills)
                ):
                    if data["name"] != current["name"]:
                        agent_catalog_changed(db, user["ws"])
                    return {
                        **data,
                        "id": agent_id,
                        "version": current["version"],
                        "capability_groups": capability_groups_for_system_tools(current_norm_sys),
                        "system_tools": current_norm_sys,
                        "tools": current_norm_ext,
                    }
                version = int(current["version"]) + 1
            else:
                agent_id = uid()
                version = 1
                db.execute(
                    "INSERT INTO agents (id, ws, owner, display_name) VALUES (%s, %s, %s, %s)",
                    (agent_id, user["ws"], user["id"], data["name"]),
                )
            assert agent_id is not None
            agent_catalog_changed(db, user["ws"])
            db.execute(
                """INSERT INTO versions (agent, version, name, instructions, system_tools, tools, model)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (
                    agent_id,
                    version,
                    data["name"],
                    data["instructions"],
                    jsonb(norm_sys),
                    jsonb(chosen_ext_tools),
                    data["model"],
                ),
            )
            if connection:
                db.execute(
                    "INSERT INTO version_model_connections (agent, version, connection) VALUES (%s, %s, %s)",
                    (agent_id, version, connection),
                )
            db.execute(
                """INSERT INTO version_reasoning_policy (
                       agent, version, api_compatibility, reasoning_enabled, reasoning_effort,
                       fallback_connection, max_input_tokens, max_model_calls, max_run_seconds
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    agent_id,
                    version,
                    api_compat,
                    bool(reasoning_enabled),
                    reasoning_effort,
                    fallback,
                    limits["max_input_tokens"],
                    limits["max_model_calls"],
                    limits["max_run_seconds"],
                ),
            )
            if skills:
                db.executemany(
                    "INSERT INTO version_skills (agent, version, release) VALUES (%s, %s, %s)",
                    [(agent_id, version, release) for release in sorted(skills)],
                )
        return {**data, "id": agent_id, "version": version}

    @staticmethod
    def _run_bindings_signature(db: TxConn, run_id: str) -> tuple[tuple[str, int | None, str], ...]:
        rows = db.execute(
            "SELECT stage, revision, model FROM run_model_bindings WHERE run = %s ORDER BY stage",
            (run_id,),
        ).fetchall()
        return tuple(
            (
                str(r["stage"]),
                int(r["revision"]) if r["revision"] is not None else None,
                str(r["model"]),
            )
            for r in rows
        )

    @staticmethod
    def _merge_eligible_queued_prefix(
        db: TxConn,
        *,
        task_id: str,
        target_run_id: str,
        author: str,
        reasoning_effort: str | None,
        event_meta: Mapping[str, Any],
        target_agent_id: str | None = None,
    ) -> list[str]:
        target_sig = Store._run_bindings_signature(db, target_run_id)
        if target_agent_id is None:
            tr = db.execute("SELECT agent_id FROM runs WHERE id = %s", (target_run_id,)).fetchone()
            target_agent_id = str(tr["agent_id"]) if tr and tr["agent_id"] else None
        candidates = db.execute(
            """SELECT id, author, reasoning_effort, agent_id, mode, batch_id
               FROM runs
               WHERE task = %s
                 AND state = 'queued'
                 AND question_id IS NULL
                 AND resume_payload IS NULL
                 AND id != %s
               ORDER BY seq ASC
               FOR UPDATE""",
            (task_id, target_run_id),
        ).fetchall()
        merged_ids: list[str] = []
        for cand in candidates:
            cid = str(cand["id"])
            cand_agent = str(cand["agent_id"]) if cand.get("agent_id") else None
            if (
                str(cand.get("mode") or "normal") != "normal"
                or cand.get("batch_id") is not None
                or (target_agent_id is not None and cand_agent != target_agent_id)
                or str(cand["author"]) != str(author)
                or cand["reasoning_effort"] != reasoning_effort
                or Store._run_bindings_signature(db, cid) != target_sig
            ):
                break
            db.execute(
                "UPDATE runs SET state = 'included', included_in_run = %s WHERE id = %s",
                (target_run_id, cid),
            )
            record(db, cid, "included", dict(event_meta))
            merged_ids.append(cid)
        return merged_ids

    def peek_eligible_live_supplements(self, run: Row) -> list[Row]:
        """Return contiguous leading queued supplement messages matching `run`'s target Agent, author, and model bindings."""
        with self.connection() as db:
            locked = db.execute(
                """SELECT state, lease, lease_until, author, reasoning_effort, agent_id
                   FROM runs WHERE id = %s""",
                (run["id"],),
            ).fetchone()
            if (
                locked is None
                or locked["state"] != "running"
                or locked["lease"] != run.get("lease")
                or locked["lease_until"] is None
                or float(locked["lease_until"]) <= time.time()
            ):
                return []
            target_agent_id = str(locked["agent_id"]) if locked.get("agent_id") else None
            target_sig = self._run_bindings_signature(db, str(run["id"]))
            queued = db.execute(
                """SELECT id, author, reasoning_effort, agent_id, mode, batch_id
                   FROM runs
                   WHERE task = %s
                     AND state = 'queued'
                     AND question_id IS NULL
                     AND resume_payload IS NULL
                     AND id != %s
                   ORDER BY seq ASC""",
                (run["task"], run["id"]),
            ).fetchall()
            eligible_run_ids: list[str] = []
            for cand in queued:
                cid = str(cand["id"])
                cand_agent = str(cand["agent_id"]) if cand.get("agent_id") else None
                if (
                    str(cand.get("mode") or "normal") != "normal"
                    or cand.get("batch_id") is not None
                    or (target_agent_id is not None and cand_agent != target_agent_id)
                    or str(cand["author"]) != str(locked["author"])
                    or cand["reasoning_effort"] != locked["reasoning_effort"]
                    or self._run_bindings_signature(db, cid) != target_sig
                ):
                    break
                eligible_run_ids.append(cid)
            if not eligible_run_ids:
                return []
            att_map = _load_message_attachments_map(db, str(run["task"]))
            msgs = db.execute(
                """SELECT m.seq, m.text, m.run
                   FROM messages m
                   JOIN runs r ON r.id = m.run
                   WHERE m.task = %s
                     AND m.role = 'user'
                     AND m.consumed_by_run IS NULL
                     AND m.run = ANY(%s)
                   ORDER BY m.seq ASC""",
                (run["task"], eligible_run_ids),
            ).fetchall()
            return [
                {
                    "seq": int(m["seq"]),
                    "text": str(m["text"]),
                    "run": str(m["run"]),
                    "attachments": att_map.get(int(m["seq"]), []),
                }
                for m in msgs
            ]

    @staticmethod
    def _inspect_sleep_queued_runs_on_conn(
        db: TxConn,
        run: Row,
        *,
        delivered_input_seqs: Collection[int] = (),
        baseline_queued_seq: int | None = None,
    ) -> tuple[bool, bool, int]:
        """Return `(lease_valid, should_wake, next_baseline_queued_seq)` for `run`."""
        locked = db.execute(
            """SELECT seq, state, lease, lease_until, author, reasoning_effort, agent_id
               FROM runs WHERE id = %s""",
            (run["id"],),
        ).fetchone()
        if (
            locked is None
            or locked["state"] != "running"
            or locked["lease"] != run.get("lease")
            or locked["lease_until"] is None
            or float(locked["lease_until"]) <= time.time()
        ):
            return False, False, 0
        target_agent_id = str(locked["agent_id"]) if locked.get("agent_id") else None
        delivered_set = {int(s) for s in delivered_input_seqs}
        target_sig = Store._run_bindings_signature(db, str(run["id"]))
        queued = db.execute(
            """SELECT r.id, r.seq AS run_seq, r.author, r.reasoning_effort,
                      r.agent_id, r.mode, r.batch_id,
                      m.seq AS msg_seq, m.consumed_by_run
               FROM runs r
               LEFT JOIN messages m ON m.run = r.id AND m.role = 'user'
               WHERE r.task = %s
                 AND r.state = 'queued'
                 AND r.question_id IS NULL
                 AND r.resume_payload IS NULL
                 AND r.id != %s
               ORDER BY r.seq ASC""",
            (run["task"], run["id"]),
        ).fetchall()
        computed_baseline = int(locked["seq"])
        should_wake = False
        prefix_open = True
        for cand in queued:
            cid = str(cand["id"])
            rseq = int(cand["run_seq"])
            cand_agent = str(cand["agent_id"]) if cand.get("agent_id") else None
            if prefix_open and (
                str(cand.get("mode") or "normal") != "normal"
                or cand.get("batch_id") is not None
                or (target_agent_id is not None and cand_agent != target_agent_id)
                or str(cand["author"]) != str(locked["author"])
                or cand["reasoning_effort"] != locked["reasoning_effort"]
                or Store._run_bindings_signature(db, cid) != target_sig
            ):
                prefix_open = False
            if prefix_open:
                mseq = int(cand["msg_seq"]) if cand["msg_seq"] is not None else None
                already_delivered = (
                    cand["consumed_by_run"] is not None
                    or (mseq is not None and mseq in delivered_set)
                )
                if already_delivered:
                    computed_baseline = max(computed_baseline, rseq)
                else:
                    should_wake = True
            else:
                computed_baseline = max(computed_baseline, rseq)
                if baseline_queued_seq is None or rseq > baseline_queued_seq:
                    should_wake = True
        return True, should_wake, computed_baseline

    def check_sleep_wake_state(
        self,
        run: Row,
        *,
        delivered_input_seqs: Collection[int] = (),
        baseline_queued_seq: int | None = None,
    ) -> tuple[bool, bool]:
        """Return `(lease_valid, has_new_queued_message)` without holding locks across waits."""
        with self.connection() as db:
            lease_ok, wake_now, _ = self._inspect_sleep_queued_runs_on_conn(
                db,
                run,
                delivered_input_seqs=delivered_input_seqs,
                baseline_queued_seq=baseline_queued_seq,
            )
            return lease_ok, wake_now

    def get_sleep_seconds_reserved(self, run_id: str) -> int:
        with self.connection() as db:
            row = db.execute(
                "SELECT sleep_seconds_reserved FROM runs WHERE id = (SELECT budget_owner FROM runs WHERE id = %s)",
                (run_id,),
            ).fetchone()
            return int(row["sleep_seconds_reserved"] or 0) if row is not None else 0

    def check_rename_thread_eligibility(self, run: Row) -> dict[str, Any]:
        with self.connection() as db:
            t = db.execute(
                """SELECT t.owner, COALESCE(t.title_revision, 0) AS title_revision,
                          EXISTS(SELECT 1 FROM channel_threads ct WHERE ct.task = t.id) AS is_channel,
                          EXISTS(SELECT 1 FROM delegated_tasks d WHERE d.child_task = t.id) AS is_child
                   FROM tasks t
                   WHERE t.id = %s""",
                (run["task"],),
            ).fetchone()
            if t is None:
                return {"eligible": False, "reason": "not_found"}
            if bool(t["is_channel"]):
                return {"eligible": False, "reason": "channel_thread_title_managed"}
            if bool(t["is_child"]):
                return {"eligible": False, "reason": "child_thread_rename_denied"}
            if str(run.get("author") or "") != str(t["owner"]):
                return {"eligible": False, "reason": "rename_not_authorized"}
            return {
                "eligible": True,
                "owner": str(t["owner"]),
                "title_revision": int(t["title_revision"]),
            }

    def confirm_thread_rename(
        self,
        user: Row,
        thread: str,
        question_id: str,
        decision: str,
        request_id: str,
        *,
        reasoning_effort: str | None = None,
    ) -> Row:
        from .model_connections import bind, resolve

        if decision not in ("confirm", "cancel"):
            raise Problem(422, "invalid_decision")
        with self.connection(True) as db:
            db.execute(
                "SELECT pg_advisory_xact_lock("
                "hashtext('agentos_request_id'), hashtext(%s || ':' || %s || ':' || %s))",
                (str(user["ws"]), str(user["id"]), request_id),
            )
            fingerprint = peer_waits.fingerprint(
                ["rename", thread, question_id, decision, reasoning_effort]
            )
            receipt = peer_waits.replay(self, db, user, request_id, fingerprint)
            if receipt is not None:
                return receipt
            old = db.execute(
                """SELECT t.*, r.mode AS run_mode, r.input AS run_decision,
                          r.question_id AS run_question_id,
                          r.reasoning_effort AS run_reasoning_effort
                   FROM runs r
                   JOIN tasks t ON t.id = r.task
                   WHERE r.ws = %s AND r.author = %s AND r.request_id = %s""",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if old is not None:
                if not self._can_access_task_row(
                    db, user, str(old["id"]), str(old["ws"]), str(old["owner"])
                ):
                    raise Problem(404, "not_found")
                if (
                    old["run_mode"] != "rename_confirm"
                    or old["thread_id"] != thread
                    or old["run_question_id"] != question_id
                    or old["run_decision"] != decision
                    or old["run_reasoning_effort"] != reasoning_effort
                ):
                    raise Problem(409, "request_conflict")
                res = dict(old)
                for extra_k in (
                    "run_mode",
                    "run_decision",
                    "run_question_id",
                    "run_reasoning_effort",
                ):
                    res.pop(extra_k, None)
                return res

            task = one(
                db,
                """SELECT t.*,
                          EXISTS(SELECT 1 FROM channel_threads ct WHERE ct.task = t.id) AS is_channel,
                          EXISTS(SELECT 1 FROM delegated_tasks d WHERE d.child_task = t.id) AS is_child
                   FROM tasks t
                   WHERE t.thread_id = %s AND t.ws = %s
                   FOR UPDATE OF t""",
                (thread, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            is_ch = bool(task.pop("is_channel", False))
            is_chd = bool(task.pop("is_child", False))
            if is_ch or is_chd or str(task["owner"]) != str(user["id"]):
                raise Problem(403, "owner_confirmation_required")

            active_pending = self._active_pending_questions(db, str(task["id"]))
            target_q = next(
                (
                    q
                    for q in active_pending
                    if q.get("question_id") == question_id and q.get("kind") == "rename_thread"
                ),
                None,
            )
            if target_q is None or not target_q.get("interrupt_id"):
                raise Problem(409, "stale_question")

            target_agent_id = str(target_q.get("agent_id") or task["agent_id"])
            target_agent_row = db.execute(
                "SELECT version FROM task_agents WHERE task = %s AND agent_id = %s",
                (task["id"], target_agent_id),
            ).fetchone()
            target_version = (
                int(target_agent_row["version"])
                if target_agent_row is not None
                else int(task["version"])
            )
            agent_pending = [
                q
                for q in active_pending
                if str(q.get("agent_id") or task["agent_id"]) == target_agent_id
            ]
            proposed = str(target_q.get("proposed_title") or "").strip()
            cur_rev = int(task.get("title_revision") or 0)
            resume_map: dict[str, Any] = {}
            remaining_pending: list[Row] = []

            if decision == "confirm":
                q_rev = int(target_q.get("title_revision", cur_rev))
                if q_rev != cur_rev or not proposed:
                    raise Problem(409, "stale_question")
                new_rev = cur_rev + 1
                db.execute(
                    "UPDATE tasks SET title = %s, title_revision = %s WHERE id = %s",
                    (proposed, new_rev, task["id"]),
                )
                task["title"] = proposed
                task["title_revision"] = new_rev
                resume_map[str(target_q["interrupt_id"])] = {
                    "confirmed": True,
                    "title": proposed,
                }
                for sq in agent_pending:
                    if sq.get("question_id") == question_id:
                        continue
                    if sq.get("kind") == "rename_thread" and sq.get("interrupt_id"):
                        resume_map[str(sq["interrupt_id"])] = {
                            "confirmed": False,
                            "reason": "superseded",
                        }
                    else:
                        remaining_pending.append(sq)
            else:
                resume_map[str(target_q["interrupt_id"])] = {
                    "confirmed": False,
                    "reason": "declined",
                }
                remaining_pending = [
                    sq for sq in agent_pending if sq.get("question_id") != question_id
                ]

            rem_first_qid = (
                str(remaining_pending[0]["question_id"]) if remaining_pending else None
            )
            rem_first_opts = (
                list(remaining_pending[0].get("options") or [])
                if remaining_pending and remaining_pending[0].get("options")
                else None
            )
            db.execute(
                """UPDATE thread_checkpoints
                   SET pending_questions = %s,
                       question_id = %s,
                       question_options = %s
                   WHERE task = %s AND agent_id = %s""",
                (
                    jsonb(remaining_pending) if remaining_pending else None,
                    rem_first_qid,
                    jsonb(rem_first_opts) if rem_first_opts else None,
                    task["id"],
                    target_agent_id,
                ),
            )

            accepted = peer_waits.answer(
                self,
                db,
                user,
                task,
                target_agent_id,
                question_id,
                request_id,
                fingerprint,
                decisions=resume_map,
            )
            if accepted is not None:
                return accepted
            paused_run = db.execute(
                """SELECT id, snapshot_msg_seq, work_item_id, batch_id, stage_index,
                          initiating_user, trigger_kind, triggered_by_agent, parent_run,
                          hop_index, human_turn_epoch
                   FROM runs
                   WHERE task = %s AND COALESCE(agent_id, %s) = %s AND state = 'waiting'
                   ORDER BY seq DESC LIMIT 1""",
                (task["id"], task["agent_id"], target_agent_id),
            ).fetchone()
            run_id = uid()
            queued_now = time.time()
            prior_rubric = db.execute(
                """SELECT rubric, has_rubric
                   FROM runs
                   WHERE task = %s AND has_rubric = TRUE
                   ORDER BY seq DESC LIMIT 1""",
                (task["id"],),
            ).fetchone()
            run_rubric = prior_rubric["rubric"] if (prior_rubric and prior_rubric["has_rubric"]) else None
            has_run_rubric = bool(prior_rubric and prior_rubric["has_rubric"])

            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                       question_id, answered_interrupt_id, rubric, has_rubric, requests_logged,
                       trace_id, queued_at, resume_payload,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s, 'rename_confirm',
                       %s, %s, %s, %s, TRUE, %s, %s, %s,
                       %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                   )""",
                (
                    run_id,
                    task["id"],
                    user["ws"],
                    user["id"],
                    request_id,
                    decision,
                    reasoning_effort,
                    question_id,
                    str(target_q["interrupt_id"]),
                    run_rubric,
                    has_run_rubric,
                    run_trace_id(run_id),
                    queued_now,
                    jsonb(resume_map),
                    target_agent_id,
                    target_version,
                    str(paused_run["initiating_user"])
                    if paused_run and paused_run.get("initiating_user")
                    else str(user["id"]),
                    str(paused_run["trigger_kind"]) if paused_run else "direct",
                    paused_run["triggered_by_agent"] if paused_run else None,
                    paused_run["parent_run"] if paused_run else None,
                    int(paused_run["hop_index"] or 0) if paused_run else 0,
                    int(paused_run["human_turn_epoch"] or task.get("human_turn_epoch") or 0)
                    if paused_run
                    else int(task.get("human_turn_epoch") or 0),
                    paused_run["batch_id"] if paused_run else None,
                    int(paused_run["stage_index"] or 0) if paused_run else 0,
                    paused_run["work_item_id"] if paused_run else None,
                    paused_run["snapshot_msg_seq"] if paused_run else None,
                ),
            )
            if paused_run and paused_run.get("work_item_id"):
                db.execute(
                    "UPDATE task_work_items SET run_id = %s, status = 'queued' WHERE id = %s",
                    (run_id, paused_run["work_item_id"]),
                )
            setting = resolve(db, user["ws"], self.cfg.default_model, target_agent_id)
            bind(db, run_id, "agent", setting, agent=target_agent_id, version=target_version)
            if not remaining_pending:
                self._merge_eligible_queued_prefix(
                    db,
                    task_id=str(task["id"]),
                    target_run_id=run_id,
                    author=str(user["id"]),
                    reasoning_effort=reasoning_effort,
                    event_meta={"answer_run": run_id, "question_id": question_id},
                    target_agent_id=target_agent_id,
                )
            new_status, new_qid = self._recompute_task_status(db, str(task["id"]))
            task["status"] = new_status
            task["question_id"] = new_qid
            record(
                db,
                run_id,
                "queued",
                {
                    "mode": "rename_confirm",
                    "question_id": question_id,
                    "decision": decision,
                    **({"title": proposed} if decision == "confirm" else {}),
                },
            )
            return task

    def enqueue(
        self,
        user: Row,
        text: str,
        request_id: str,
        agent: str | None = None,
        thread: str | None = None,
        question: str | None = None,
        *,
        agent_ids: Sequence[str] | None = None,
        mention_tokens: Sequence[Mapping[str, Any]] | None = None,
        transaction: TxConn | None = None,
        consent: bool = False,
        reasoning_effort: str | None = None,
        attachment_ids: Sequence[str] | None = None,
    ) -> Row:
        from . import media_policy
        from .mentions import resolve_mentions
        from .model_connections import bind, resolve
        from .thread_files import MAX_ATTACHMENTS_PER_MESSAGE, bind_staged_attachments_locked

        att_ids = [str(x) for x in (attachment_ids or ())]
        if consent and att_ids:
            raise Problem(422, "attachments_not_allowed")

        req_agent_ids: list[str] = []
        if agent_ids:
            seen_req: set[str] = set()
            for raw_aid in agent_ids:
                aid = str(raw_aid).strip()
                if aid and aid not in seen_req:
                    seen_req.add(aid)
                    req_agent_ids.append(aid)
        if agent and req_agent_ids and agent not in req_agent_ids:
            raise Problem(422, "invalid_input")
        if thread and req_agent_ids:
            raise Problem(422, "invalid_input")

        explicit_new_task = not thread
        rubric: str | None = None
        if explicit_new_task:
            text, rubric = parse_verify_directive(text)
        with (nullcontext(transaction) if transaction is not None else self.connection(True)) as db:
            db.execute(
                "SELECT pg_advisory_xact_lock("
                "hashtext('agentos_request_id'), hashtext(%s || ':' || %s || ':' || %s))",
                (str(user["ws"]), str(user["id"]), request_id),
            )
            fingerprint = peer_waits.fingerprint(
                [
                    "reply",
                    thread,
                    question,
                    text,
                    reasoning_effort,
                    att_ids,
                    list(mention_tokens or ()),
                    consent,
                    agent,
                    req_agent_ids,
                ]
            )
            receipt = peer_waits.replay(self, db, user, request_id, fingerprint)
            if receipt is not None:
                return receipt
            old = db.execute(
                """SELECT t.*, r.input, r.mode AS run_mode, r.reasoning_effort AS run_reasoning_effort,
                          r.rubric AS run_rubric, r.has_rubric AS has_run_rubric,
                          r.question_id AS run_question_id,
                          r.agent_id AS run_agent_id,
                          r.target_agents AS run_target_agents,
                          COALESCE(r.attachment_ids, '[]'::jsonb) AS run_attachment_ids
                   FROM runs r
                   JOIN tasks t ON t.id = r.task
                   WHERE r.ws = %s AND r.author = %s AND r.request_id = %s""",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if old:
                if not self._can_access_task_row(
                    db, user, str(old["id"]), str(old["ws"]), str(old["owner"])
                ):
                    raise Problem(404, "not_found")
                old_rubric = (
                    old["run_rubric"]
                    if old["has_run_rubric"]
                    else (old["rubric"] if explicit_new_task else None)
                )
                raw_old_atts = old["run_attachment_ids"]
                old_atts = (
                    [str(x) for x in raw_old_atts]
                    if isinstance(raw_old_atts, list)
                    else [str(x) for x in json.loads(str(raw_old_atts or "[]"))]
                )
                raw_old_targets = old.get("run_target_agents")
                if isinstance(raw_old_targets, list):
                    old_targets: list[str] | None = [str(x) for x in raw_old_targets]
                elif isinstance(raw_old_targets, str) and raw_old_targets:
                    old_targets = [str(x) for x in json.loads(raw_old_targets)]
                elif old.get("run_agent_id"):
                    old_targets = [str(old["run_agent_id"])]
                else:
                    old_targets = None

                replay_targets: list[str] | None = None
                if req_agent_ids:
                    replay_targets = req_agent_ids
                elif agent and not mention_tokens:
                    replay_targets = [agent]
                elif old["run_mode"] == "stage_plan" or mention_tokens:
                    if thread:
                        r_active = self._task_roster_rows(db, str(old["id"]), str(user["ws"]), active_only=True)
                        r_all = self._task_roster_rows(db, str(old["id"]), str(user["ws"]), active_only=False)
                        r_inactive = [x for x in r_all if not x["active"]]
                        ws_cands = [dict(r) for r in db.execute(CURRENT_AGENTS, (user["ws"],)).fetchall()]
                        replay_targets = resolve_mentions(
                            text,
                            mention_tokens,
                            r_active,
                            in_thread=True,
                            inactive_candidates=r_inactive,
                            workspace_candidates=ws_cands,
                            strict_unknown_in_thread=False,
                        )
                    else:
                        ws_cands = [dict(r) for r in db.execute(CURRENT_AGENTS, (user["ws"],)).fetchall()]
                        replay_targets = resolve_mentions(
                            text, mention_tokens, ws_cands, in_thread=False
                        )
                    if not replay_targets and agent:
                        replay_targets = [agent]

                target_mismatch = False
                if replay_targets is not None and old_targets is not None:
                    target_mismatch = replay_targets != old_targets
                elif replay_targets and old_targets is None:
                    target_mismatch = True

                if (
                    old["run_mode"] not in ("normal", "stage_plan")
                    or old["input"] != text
                    or old_atts != att_ids
                    or (explicit_new_task and old_rubric != rubric)
                    or old["run_reasoning_effort"] != reasoning_effort
                    or old["run_question_id"] != question
                    or (thread and thread != old["thread_id"])
                    or target_mismatch
                ):
                    raise Problem(409, "request_conflict")
                result = dict(old)
                for extra in (
                    "input",
                    "run_mode",
                    "run_reasoning_effort",
                    "run_rubric",
                    "has_run_rubric",
                    "run_question_id",
                    "run_agent_id",
                    "run_target_agents",
                    "run_attachment_ids",
                ):
                    result.pop(extra, None)
                return result

            def validate_uploads() -> list[str]:
                if len(att_ids) > MAX_ATTACHMENTS_PER_MESSAGE:
                    raise Problem(422, "too_many_attachments")
                if len(set(att_ids)) != len(att_ids):
                    raise Problem(422, "duplicate_attachment_id")
                return media_policy.staged_media(db, user, att_ids)

            # An exact retry was resolved above. Check a new answer's slot before its files.
            kinds = [] if thread and question else validate_uploads()
            mode = "resumed" if thread else "explicit"
            options: list[Row] = []
            route_scope: str = "task_assign"
            run = uid()
            queued_now = time.time()
            answered_interrupt_id: str | None = None
            run_rubric: str | None = None
            has_run_rubric = False
            run_agent_id: str | None = None
            run_version: int | None = None
            run_initiating_user: str = str(user["id"])
            run_trigger_kind: str = "direct"
            run_triggered_by_agent: str | None = None
            run_parent_run: str | None = None
            run_hop_index: int = 0
            run_human_turn_epoch: int = 1
            run_batch_id: str | None = None
            run_stage_index: int = 0
            run_work_item_id: str | None = None
            run_snapshot_msg_seq: int | None = None
            run_resumed_from: str | None = None
            run_target_agents: list[str] | None = None
            run_mode_col: str = "normal"
            stage_plan_targets: list[tuple[str, int, str, str | None, dict[str, Any]]] = []
            inherited_model_snapshot: dict[str, Any] | None = None
            target_display_name: str | None = None
            target_handle: str | None = None

            if thread:
                task = one(
                    db,
                    """SELECT t.*, p.candidates AS assign_candidates,
                              EXISTS(
                                  SELECT 1 FROM delegated_tasks d
                                  WHERE d.child_task = t.id AND d.outcome_run IS NOT NULL
                              ) AS assignment_closed
                       FROM tasks t
                       LEFT JOIN pending_routes p
                           ON p.task = t.id AND p.route_scope = 'task_assign'
                       WHERE t.thread_id = %s AND t.ws = %s
                       FOR UPDATE OF t""",
                    (thread, user["ws"]),
                )
                if not self._can_access_task_row(
                    db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
                ):
                    raise Problem(404, "not_found")
                if task.pop("assignment_closed"):
                    raise Problem(409, "child_completed")
                pending = task.pop("assign_candidates")
                run_human_turn_epoch = int(task.get("human_turn_epoch") or 0)
                if pending is not None:
                    if question:
                        raise Problem(409, "stale_question")
                    mode = "automatic"
                    route_scope = "task_assign"
                    options = list(pending) if isinstance(pending, list) else json.loads(str(pending))
                    run_agent_id = None
                    run_version = None
                elif question:
                    wait = db.execute(
                        "SELECT member, agent_id FROM mcp_waits WHERE question = %s",
                        (question,),
                    ).fetchone()
                    if wait and (not consent or wait["member"] != user["id"]):
                        raise Problem(403, "personal_authorization_required")
                    already_answered = db.execute(
                        "SELECT 1 FROM runs WHERE task = %s AND question_id = %s LIMIT 1",
                        (task["id"], question),
                    ).fetchone()
                    if already_answered is not None:
                        raise Problem(409, "stale_question")
                    active_pending = self._active_pending_questions(db, str(task["id"]))
                    valid_qids = {
                        str(q["question_id"])
                        for q in active_pending
                        if q.get("question_id")
                    }
                    if task["question_id"] is not None:
                        valid_qids.add(str(task["question_id"]))
                    if question not in valid_qids:
                        raise Problem(409, "stale_question")
                    matched_pq = next(
                        (q for q in active_pending if q.get("question_id") == question),
                        None,
                    )
                    if matched_pq is not None and matched_pq.get("kind") == "rename_thread":
                        raise Problem(409, "rename_confirmation_required")
                    kinds = validate_uploads()
                    if matched_pq and matched_pq.get("agent_id"):
                        accepted = peer_waits.answer(
                            self,
                            db,
                            user,
                            task,
                            str(matched_pq["agent_id"]),
                            question,
                            request_id,
                            fingerprint,
                            text=text,
                            attachments=att_ids,
                            consent=consent,
                        )
                        if accepted is not None:
                            return accepted
                    asking_agent_id = (
                        str(matched_pq["agent_id"])
                        if matched_pq is not None and matched_pq.get("agent_id")
                        else (
                            str(wait["agent_id"])
                            if wait is not None and wait.get("agent_id")
                            else str(task["agent_id"])
                        )
                    )
                    ta_row = db.execute(
                        "SELECT version, handle FROM task_agents WHERE task = %s AND agent_id = %s",
                        (task["id"], asking_agent_id),
                    ).fetchone()
                    run_agent_id = asking_agent_id
                    run_version = (
                        int(ta_row["version"]) if ta_row is not None else int(task["version"])
                    )
                    target_handle = str(ta_row["handle"]) if ta_row is not None else None
                    answered_interrupt_id = (
                        str(matched_pq["interrupt_id"])
                        if matched_pq is not None and matched_pq.get("interrupt_id")
                        else None
                    )
                    if answered_interrupt_id is None:
                        tc_row = db.execute(
                            "SELECT interrupt_id FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
                            (task["id"], asking_agent_id),
                        ).fetchone()
                        if tc_row and tc_row["interrupt_id"]:
                            answered_interrupt_id = str(tc_row["interrupt_id"])
                    paused_run = db.execute(
                        """SELECT id, snapshot_msg_seq, work_item_id, batch_id, stage_index,
                                  initiating_user, trigger_kind, triggered_by_agent, parent_run,
                                  hop_index, human_turn_epoch
                           FROM runs
                           WHERE task = %s AND COALESCE(agent_id, %s) = %s AND state = 'waiting'
                           ORDER BY seq DESC LIMIT 1""",
                        (task["id"], task["agent_id"], asking_agent_id),
                    ).fetchone()
                    if paused_run is not None:
                        run_resumed_from = str(paused_run["id"])
                        run_snapshot_msg_seq = (
                            int(paused_run["snapshot_msg_seq"])
                            if paused_run["snapshot_msg_seq"] is not None
                            else None
                        )
                        run_work_item_id = paused_run["work_item_id"]
                        run_batch_id = paused_run["batch_id"]
                        run_stage_index = int(paused_run["stage_index"] or 0)
                        run_initiating_user = str(
                            paused_run["initiating_user"] or user["id"]
                        )
                        run_trigger_kind = str(paused_run["trigger_kind"] or "direct")
                        run_triggered_by_agent = paused_run["triggered_by_agent"]
                        run_parent_run = paused_run["parent_run"]
                        run_hop_index = int(paused_run["hop_index"] or 0)
                        run_human_turn_epoch = int(
                            paused_run["human_turn_epoch"] or run_human_turn_epoch
                        )
                        if run_work_item_id:
                            wi_row = db.execute(
                                "SELECT bound_model_snapshot FROM task_work_items WHERE id = %s",
                                (run_work_item_id,),
                            ).fetchone()
                            if wi_row and isinstance(wi_row["bound_model_snapshot"], dict):
                                inherited_model_snapshot = dict(wi_row["bound_model_snapshot"])
                    prior_rubric = db.execute(
                        """SELECT rubric, has_rubric
                           FROM runs
                           WHERE task = %s AND has_rubric = TRUE
                           ORDER BY seq DESC LIMIT 1""",
                        (task["id"],),
                    ).fetchone()
                    if prior_rubric is not None and prior_rubric["has_rubric"]:
                        run_rubric = prior_rubric["rubric"]
                        has_run_rubric = True
                    run_target_agents = [asking_agent_id]
                else:
                    all_roster = self._task_roster_rows(
                        db, str(task["id"]), str(user["ws"]), active_only=False
                    )
                    if not all_roster:
                        self._enroll_task_agent(
                            db,
                            task_id=str(task["id"]),
                            ws=str(user["ws"]),
                            agent_id=str(task["agent_id"]),
                            version=int(task["version"]),
                            added_by=str(task["owner"]),
                            created=float(task["created"]),
                        )
                        all_roster = self._task_roster_rows(
                            db, str(task["id"]), str(user["ws"]), active_only=False
                        )
                    active_roster = [r for r in all_roster if r["active"]]
                    inactive_roster = [r for r in all_roster if not r["active"]]
                    if len(active_roster) == 1 and task["question_id"] is not None:
                        raise Problem(409, "stale_question")
                    ws_cands = [
                        dict(r) for r in db.execute(CURRENT_AGENTS, (user["ws"],)).fetchall()
                    ]
                    targets = resolve_mentions(
                        text,
                        mention_tokens,
                        active_roster,
                        in_thread=True,
                        inactive_candidates=inactive_roster,
                        workspace_candidates=ws_cands,
                        strict_unknown_in_thread=(len(active_roster) >= 2 or bool(inactive_roster)),
                    )
                    roster_by_id = {str(r["agent_id"]): r for r in active_roster}
                    run_human_turn_epoch = self._preempt_autonomous_handoffs(db, str(task["id"]))

                    if len(targets) >= 2:
                        for tid_target in targets:
                            entry = roster_by_id[tid_target]
                            t_setting = resolve(
                                db, user["ws"], self.cfg.default_model, tid_target
                            )
                            if any(kinds):
                                media_policy.require_destination(
                                    db,
                                    kinds,
                                    tid_target,
                                    int(entry["version"]),
                                    t_setting,
                                    agent_name=str(entry["name"]),
                                    handle=str(entry["handle"]),
                                )
                            snap = self._snapshot_agent_model_binding(
                                db,
                                str(user["ws"]),
                                str(task["id"]),
                                tid_target,
                                int(entry["version"]),
                            )
                            stage_plan_targets.append(
                                (
                                    tid_target,
                                    int(entry["version"]),
                                    str(entry["name"]),
                                    str(entry["handle"]),
                                    snap,
                                )
                            )
                        run_mode_col = "stage_plan"
                        mode = "stage_plan"
                        run_batch_id = run
                        run_agent_id = None
                        run_version = None
                        run_target_agents = list(targets)
                    elif len(targets) == 1:
                        entry = roster_by_id[targets[0]]
                        run_agent_id = str(entry["agent_id"])
                        run_version = int(entry["version"])
                        target_display_name = str(entry["name"])
                        target_handle = str(entry["handle"])
                        run_target_agents = [run_agent_id]
                    elif len(active_roster) == 1:
                        entry = active_roster[0]
                        run_agent_id = str(entry["agent_id"])
                        run_version = int(entry["version"])
                        target_display_name = str(entry["name"])
                        target_handle = str(entry["handle"])
                        run_target_agents = [run_agent_id]
                    else:
                        eligible_roster = media_policy.eligible(
                            db, user["ws"], active_roster, kinds
                        )
                        if len(eligible_roster) == 1:
                            entry = eligible_roster[0]
                            mode = "sole_candidate"
                            run_agent_id = str(entry["agent_id"])
                            run_version = int(entry["version"])
                            target_display_name = str(entry["name"])
                            target_handle = str(entry["handle"])
                            run_target_agents = [run_agent_id]
                        else:
                            mode = "automatic"
                            route_scope = "thread_turn"
                            options = eligible_roster
                            run_agent_id = None
                            run_version = None
            else:
                available_agents = [
                    dict(row)
                    for row in db.execute(CURRENT_AGENTS, (user["ws"],)).fetchall()
                ]
                by_ws_id = {str(a["id"]): a for a in available_agents}
                targets = []
                if req_agent_ids:
                    for aid in req_agent_ids:
                        if aid not in by_ws_id:
                            raise Problem(404, "not_found")
                    targets = list(req_agent_ids)
                elif agent is not None and not mention_tokens:
                    if agent not in by_ws_id:
                        raise Problem(404, "not_found")
                    targets = [agent]
                else:
                    targets = resolve_mentions(
                        text, mention_tokens, available_agents, in_thread=False
                    )
                    if not targets and agent is not None:
                        if agent not in by_ws_id:
                            raise Problem(404, "not_found")
                        targets = [agent]

                run_human_turn_epoch = 1
                if len(targets) >= 2:
                    # Validate media against EVERY explicit target upfront before creating task
                    target_infos: list[tuple[str, int, str, Row]] = []
                    for tid_target in targets:
                        info = by_ws_id[tid_target]
                        t_ver = int(info["version"])
                        t_setting = resolve(db, user["ws"], self.cfg.default_model, tid_target)
                        if any(kinds):
                            media_policy.require_destination(
                                db,
                                kinds,
                                tid_target,
                                t_ver,
                                t_setting,
                                agent_name=str(info["name"]),
                            )
                        target_infos.append((tid_target, t_ver, str(info["name"]), t_setting))
                    first_id, first_ver, _first_name, first_setting = target_infos[0]
                    task_id = uid()
                    db.execute(
                        """INSERT INTO tasks (
                               id, thread_id, router_id, ws, owner, agent_id, version, model,
                               title, status, question_id, created, rubric, human_turn_epoch
                           ) VALUES (%s, %s, 'main', %s, %s, %s, %s, %s, %s, 'queued', NULL, %s, %s, 1)""",
                        (
                            task_id,
                            uid(),
                            user["ws"],
                            user["id"],
                            first_id,
                            first_ver,
                            first_setting["model"],
                            text[:90],
                            queued_now,
                            rubric,
                        ),
                    )
                    db.execute(
                        "INSERT INTO task_members (member, task) VALUES (%s, %s)",
                        (user["id"], task_id),
                    )
                    for idx_t, (tid_target, t_ver, t_name, _t_setting) in enumerate(target_infos):
                        enrolled = self._enroll_task_agent(
                            db,
                            task_id=task_id,
                            ws=str(user["ws"]),
                            agent_id=tid_target,
                            version=t_ver,
                            added_by=str(user["id"]),
                            created=queued_now + idx_t * 0.0001,
                        )
                        snap = self._snapshot_agent_model_binding(
                            db, str(user["ws"]), task_id, tid_target, t_ver
                        )
                        stage_plan_targets.append(
                            (tid_target, t_ver, t_name, str(enrolled["handle"]), snap)
                        )
                    task = one(db, "SELECT * FROM tasks WHERE id = %s", (task_id,))
                    run_mode_col = "stage_plan"
                    mode = "stage_plan"
                    run_batch_id = run
                    run_agent_id = None
                    run_version = None
                    run_target_agents = list(targets)
                    run_rubric = rubric
                    has_run_rubric = True
                else:
                    if len(targets) == 1:
                        chosen_agent = targets[0]
                    else:
                        eligible_ws = media_policy.eligible(
                            db, user["ws"], available_agents, kinds
                        )
                        if len(eligible_ws) == 1:
                            mode = "sole_candidate"
                            chosen_agent = str(eligible_ws[0]["id"])
                        else:
                            mode = "automatic"
                            route_scope = "task_assign"
                            options = eligible_ws
                            chosen_agent = "general"
                    av = one(
                        db,
                        """SELECT a.id, v.version, v.model, a.display_name
                           FROM agents a
                           JOIN versions v ON a.id = v.agent
                           WHERE a.ws = %s AND a.id = %s
                           ORDER BY v.version DESC LIMIT 1""",
                        (user["ws"], chosen_agent),
                    )
                    if not options and any(kinds):
                        t_setting = resolve(
                            db, user["ws"], self.cfg.default_model, str(av["id"])
                        )
                        media_policy.require_destination(
                            db,
                            kinds,
                            str(av["id"]),
                            int(av["version"]),
                            t_setting,
                            agent_name=str(av["display_name"]),
                        )
                    task_id = uid()
                    db.execute(
                        """INSERT INTO tasks (
                               id, thread_id, router_id, ws, owner, agent_id, version, model,
                               title, status, question_id, created, rubric, human_turn_epoch
                           ) VALUES (%s, %s, 'main', %s, %s, %s, %s, %s, %s, 'queued', NULL, %s, %s, 1)""",
                        (
                            task_id,
                            uid(),
                            user["ws"],
                            user["id"],
                            av["id"],
                            av["version"],
                            resolve(db, user["ws"], self.cfg.default_model, av["id"])["model"],
                            text[:90],
                            queued_now,
                            rubric,
                        ),
                    )
                    db.execute(
                        "INSERT INTO task_members (member, task) VALUES (%s, %s)",
                        (user["id"], task_id),
                    )
                    if not options:
                        enrolled = self._enroll_task_agent(
                            db,
                            task_id=task_id,
                            ws=str(user["ws"]),
                            agent_id=str(av["id"]),
                            version=int(av["version"]),
                            added_by=str(user["id"]),
                            created=queued_now,
                        )
                        run_agent_id = str(av["id"])
                        run_version = int(av["version"])
                        target_display_name = str(av["display_name"])
                        target_handle = str(enrolled["handle"])
                        run_target_agents = [run_agent_id]
                    else:
                        run_agent_id = None
                        run_version = None
                    task = one(db, "SELECT * FROM tasks WHERE id = %s", (task_id,))
                    run_rubric = rubric
                    has_run_rubric = True

            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                       question_id, answered_interrupt_id, rubric, has_rubric, resumed_from_run,
                       requests_logged, trace_id, queued_at, attachment_ids,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq, target_agents
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s, %s,
                       %s, %s, %s, %s, %s, TRUE, %s, %s, %s,
                       %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                   )""",
                (
                    run,
                    task["id"],
                    user["ws"],
                    user["id"],
                    request_id,
                    text,
                    reasoning_effort,
                    run_mode_col,
                    question,
                    answered_interrupt_id,
                    run_rubric,
                    has_run_rubric,
                    run_resumed_from,
                    run_trace_id(run),
                    queued_now,
                    jsonb(att_ids),
                    run_agent_id,
                    run_version,
                    run_initiating_user,
                    run_trigger_kind,
                    run_triggered_by_agent,
                    run_parent_run,
                    run_hop_index,
                    run_human_turn_epoch,
                    run_batch_id,
                    run_stage_index,
                    run_work_item_id,
                    run_snapshot_msg_seq,
                    jsonb(run_target_agents) if run_target_agents is not None else None,
                ),
            )
            msg_row = db.execute(
                """INSERT INTO messages (task, run, role, text, speaker_user, visibility_scope)
                   VALUES (%s, %s, 'user', %s, %s, 'public')
                   RETURNING seq""",
                (task["id"], run, text, user["id"]),
            ).fetchone()
            assert msg_row is not None
            own_msg_seq = int(msg_row["seq"])
            if run_snapshot_msg_seq is None:
                run_snapshot_msg_seq = own_msg_seq
                db.execute(
                    "UPDATE runs SET snapshot_msg_seq = %s WHERE id = %s",
                    (own_msg_seq, run),
                )

            if att_ids:
                bound_files = bind_staged_attachments_locked(
                    db,
                    ws=str(user["ws"]),
                    author_id=str(user["id"]),
                    task_id=str(task["id"]),
                    run_id=run,
                    message_seq=own_msg_seq,
                    attachment_ids=att_ids,
                    now=queued_now,
                )
                kinds = media_policy.media_types(f["mime_type"] for f in bound_files)

            if run_mode_col == "stage_plan":
                router_setting = resolve(db, user["ws"], self.cfg.default_model, None)
                bind(db, run, "router", router_setting, agent=None)
                for idx_w, (tid_target, _t_ver, _t_name, _t_handle, snap) in enumerate(
                    stage_plan_targets
                ):
                    db.execute(
                        """INSERT INTO task_work_items (
                               id, task, batch_id, stage_index, ordinal, assignee_agent,
                               bound_model_snapshot, depends_on, status, trigger_kind,
                               prompt, attachment_ids, reasoning_effort, rubric,
                               initiating_user, created_by_agent, hop_index,
                               human_turn_epoch, snapshot_msg_seq, run_id, created
                           ) VALUES (
                               %s, %s, %s, %s, %s, %s,
                               %s, '[]'::jsonb, 'planning', 'direct',
                               %s, %s, %s, %s,
                               %s, NULL, 0,
                               %s, %s, NULL, %s
                           )""",
                        (
                            uid(),
                            task["id"],
                            run,
                            idx_w,
                            idx_w,
                            tid_target,
                            jsonb(snap),
                            text,
                            jsonb(att_ids),
                            reasoning_effort,
                            run_rubric,
                            run_initiating_user,
                            run_human_turn_epoch,
                            own_msg_seq,
                            queued_now,
                        ),
                    )
                event_sp: Row = {
                    "mode": "stage_plan",
                    "targets": run_target_agents or [],
                }
                if explicit_new_task:
                    event_sp["rubric"] = rubric
                record(db, run, "queued", event_sp)
                new_status, new_qid = self._recompute_task_status(db, str(task["id"]))
                task["status"] = new_status
                task["question_id"] = new_qid
                return task

            if options and thread and route_scope == "task_assign" and any(kinds):
                options = media_policy.eligible(
                    db, user["ws"], options, kinds, pending=media_policy.pending_media(db, task["id"])
                )
                db.execute(
                    """UPDATE pending_routes SET candidates = %s
                       WHERE task = %s AND route_scope = 'task_assign'""",
                    (jsonb(options), task["id"]),
                )

            stage = "router" if options else "agent"
            if inherited_model_snapshot is not None and not options and run_agent_id and run_version is not None:
                ag_snap = inherited_model_snapshot.get("agent")
                setting = (
                    {"revision": ag_snap.get("revision"), "model": str(ag_snap["model"])}
                    if isinstance(ag_snap, Mapping)
                    else resolve(db, user["ws"], self.cfg.default_model, run_agent_id)
                )
                if kinds:
                    media_policy.require_destination(
                        db,
                        kinds,
                        run_agent_id,
                        run_version,
                        setting,
                        agent_name=target_display_name,
                        handle=target_handle,
                    )
                self._apply_model_binding_snapshot(
                    db, run, run_agent_id, run_version, inherited_model_snapshot
                )
            else:
                eff_agent = None if options else (run_agent_id or str(task["agent_id"]))
                eff_version = run_version if run_version is not None else int(task["version"])
                setting = resolve(db, user["ws"], self.cfg.default_model, eff_agent)
                if not options and kinds and eff_agent is not None:
                    media_policy.require_destination(
                        db,
                        kinds,
                        eff_agent,
                        eff_version,
                        setting,
                        agent_name=target_display_name,
                        handle=target_handle,
                    )
                bind(
                    db,
                    run,
                    stage,
                    setting,
                    agent=eff_agent,
                    version=eff_version if eff_agent is not None else None,
                )

            if question is not None:
                if run_work_item_id:
                    db.execute(
                        "UPDATE task_work_items SET run_id = %s, status = 'queued' WHERE id = %s",
                        (run, run_work_item_id),
                    )
                self._merge_eligible_queued_prefix(
                    db,
                    task_id=str(task["id"]),
                    target_run_id=run,
                    author=str(user["id"]),
                    reasoning_effort=reasoning_effort,
                    event_meta={"answer_run": run, "question_id": question},
                    target_agent_id=run_agent_id,
                )

            if options and (not thread or route_scope == "thread_turn"):
                db.execute(
                    """INSERT INTO pending_routes (run, task, candidates, route_scope, message_seq)
                       VALUES (%s, %s, %s, %s, %s)""",
                    (run, task["id"], jsonb(options), route_scope, own_msg_seq),
                )

            event: Row = {"mode": mode}
            if options:
                event["candidates"] = [a["name"] for a in options]
                event["route_scope"] = route_scope
            else:
                eff_aid = run_agent_id or str(task["agent_id"])
                eff_ver = run_version if run_version is not None else int(task["version"])
                name = one(
                    db,
                    "SELECT display_name FROM agents WHERE id = %s",
                    (eff_aid,),
                )
                event.update(
                    agent=name["display_name"],
                    agent_id=eff_aid,
                    version=eff_ver,
                )
            if question is not None:
                event["question_id"] = question
                if has_run_rubric:
                    event["rubric"] = run_rubric
            elif explicit_new_task:
                event["rubric"] = rubric
            record(db, run, "queued", event)
            if question is None and task["status"] == "running":
                return task
            new_status, new_qid = self._recompute_task_status(db, str(task["id"]))
            task["status"] = new_status
            task["question_id"] = new_qid
            return task

    @staticmethod
    def task_is_idle(db: TxConn, task_id: str) -> bool:
        t = db.execute(
            "SELECT status, question_id FROM tasks WHERE id = %s",
            (task_id,),
        ).fetchone()
        if t is None or t["status"] not in ("completed", "failed") or t["question_id"] is not None:
            return False
        active = db.execute(
            """SELECT 1 FROM runs
               WHERE task = %s AND state IN ('queued', 'running', 'awaiting_children')
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        if active is not None:
            return False
        active_wi = db.execute(
            """SELECT 1 FROM task_work_items
               WHERE task = %s AND status IN ('planning', 'pending', 'queued', 'running', 'waiting')
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        if active_wi is not None:
            return False
        open_cp = db.execute(
            """SELECT 1 FROM thread_checkpoints
               WHERE task = %s AND interrupt_id IS NOT NULL
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        return open_cp is None

    def enqueue_channel_run(
        self,
        db: TxConn,
        *,
        ws: str,
        task_id: str,
        author_id: str,
        request_id: str,
        prompt: str,
        source_meta: Row | None = None,
    ) -> str:
        from .model_connections import bind, resolve

        task = one(db, "SELECT * FROM tasks WHERE id = %s AND ws = %s FOR UPDATE", (task_id, ws))
        db.execute(
            "DELETE FROM thread_checkpoints WHERE task = %s AND agent_id = %s AND interrupt_id IS NOT NULL",
            (task_id, task["agent_id"]),
        )
        epoch = self._preempt_autonomous_handoffs(db, task_id)
        self._enroll_task_agent(
            db,
            task_id=task_id,
            ws=ws,
            agent_id=str(task["agent_id"]),
            version=int(task["version"]),
            added_by=str(task["owner"]),
            created=float(task["created"]),
        )
        run_id = uid()
        queued_now = time.time()
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                   requests_logged, trace_id, queued_at,
                   agent_id, version, initiating_user, human_turn_epoch
               ) VALUES (%s, %s, %s, %s, %s, %s, 'queued', NULL, 'channel', TRUE, %s, %s, %s, %s, %s, %s)""",
            (
                run_id,
                task_id,
                ws,
                author_id,
                request_id,
                prompt,
                run_trace_id(run_id),
                queued_now,
                task["agent_id"],
                task["version"],
                author_id,
                epoch,
            ),
        )
        msg_row = db.execute(
            """INSERT INTO messages (task, run, role, text, speaker_user, visibility_scope)
               VALUES (%s, %s, 'user', %s, %s, 'public')
               RETURNING seq""",
            (task_id, run_id, prompt, author_id),
        ).fetchone()
        assert msg_row is not None
        db.execute(
            "UPDATE runs SET snapshot_msg_seq = %s WHERE id = %s",
            (int(msg_row["seq"]), run_id),
        )
        self._recompute_task_status(db, task_id)
        setting = resolve(db, ws, self.cfg.default_model, str(task["agent_id"]))
        bind(
            db,
            run_id,
            "agent",
            setting,
            agent=str(task["agent_id"]),
            version=int(task["version"]),
        )
        name = one(
            db,
            "SELECT display_name FROM agents WHERE id = %s",
            (task["agent_id"],),
        )
        event: Row = {
            "mode": "channel",
            "agent": name["display_name"],
            "agent_id": task["agent_id"],
            "version": task["version"],
        }
        if source_meta:
            event.update(source_meta)
        record(db, run_id, "queued", event)
        return run_id

    def promote_next_deferred_channel_event(
        self, db: TxConn, task_id: str | None = None
    ) -> int:
        if task_id is not None:
            candidates = [task_id]
        else:
            candidates = [
                str(r["deferred_task"])
                for r in db.execute(
                    """SELECT deferred_task
                       FROM channel_events
                       WHERE deferred_task IS NOT NULL AND deferred_prompt IS NOT NULL
                       GROUP BY deferred_task
                       ORDER BY MIN(created) ASC, MIN(seq) ASC"""
                ).fetchall()
            ]
        promoted = 0
        for tid in candidates:
            locked_task = db.execute(
                "SELECT id FROM tasks WHERE id = %s FOR UPDATE SKIP LOCKED",
                (tid,),
            ).fetchone()
            if locked_task is None or not self.task_is_idle(db, tid):
                continue
            row = db.execute(
                """SELECT seq, ws, provider, repo, event_key, deferred_author, deferred_prompt
                   FROM channel_events
                   WHERE deferred_task = %s AND deferred_prompt IS NOT NULL
                   ORDER BY created ASC, seq ASC
                   FOR UPDATE SKIP LOCKED
                   LIMIT 1""",
                (tid,),
            ).fetchone()
            if row is None or not row["deferred_author"] or not row["deferred_prompt"]:
                continue
            cleared = db.execute(
                """UPDATE channel_events
                   SET deferred_task = NULL, deferred_author = NULL, deferred_prompt = NULL
                   WHERE seq = %s AND deferred_prompt IS NOT NULL""",
                (row["seq"],),
            ).rowcount
            if not cleared:
                continue
            self.enqueue_channel_run(
                db,
                ws=str(row["ws"]),
                task_id=tid,
                author_id=str(row["deferred_author"]),
                request_id=f"ch:{row['provider']}:{row['repo']}:{row['event_key']}",
                prompt=str(row["deferred_prompt"]),
                source_meta={"channel_event": str(row["event_key"]), "repo": str(row["repo"])},
            )
            promoted += 1
        return promoted

    def claim(self, worker: tuple[str, str] | None = None) -> Row | None:
        from .channels import reconcile_revoked_channel_waits
        from .rollouts import can_claim

        def _claim_step() -> tuple[str, Row | None]:
            with self.connection(True) as db:
                now = time.time()
                if not can_claim(db, worker, now):
                    return ("empty", None)
                reconcile_revoked_channel_waits(self, db=db)
                self.promote_next_deferred_channel_event(db)
                row = db.execute(
                    """SELECT r.*,
                              t.thread_id, t.model, t.owner,
                              t.agent_id AS task_agent_id, t.version AS task_version,
                              t.human_turn_epoch AS task_human_turn_epoch,
                              t.title_revision, t.attachments_mount_prefix,
                              t.generated_mount_prefix, t.shared_mount_prefix,
                              t.rubric AS task_rubric, t.question_id AS task_question_id,
                              COALESCE(r.agent_id, t.agent_id) AS eff_agent_id,
                              COALESCE(r.version, t.version) AS eff_version,
                              v.instructions, v.system_tools, v.tools,
                              COALESCE(p.api_compatibility, 'openai') AS api_compatibility,
                              COALESCE(p.reasoning_enabled, FALSE) AS reasoning_enabled,
                              COALESCE(p.reasoning_effort, 'medium') AS default_reasoning_effort,
                              p.fallback_connection AS fallback_model_connection,
                              COALESCE(p.max_input_tokens, 2000000) AS max_input_tokens,
                              COALESCE(p.max_model_calls, 80) AS max_model_calls,
                              COALESCE(p.max_run_seconds, 1800) AS max_run_seconds,
                              (SELECT locale FROM users WHERE id = r.author) AS locale
                       FROM runs r
                       JOIN tasks t ON r.task = t.id
                       LEFT JOIN task_work_items wi ON wi.id = r.work_item_id
                       LEFT JOIN versions v
                           ON v.agent = COALESCE(r.agent_id, t.agent_id)
                          AND v.version = COALESCE(r.version, t.version)
                       LEFT JOIN version_reasoning_policy p
                           ON p.agent = v.agent AND p.version = v.version
                       WHERE (
                           -- Class A: stage_plan anchor Run (queued or expired takeover)
                           (
                               r.mode = 'stage_plan'
                               AND (r.state = 'queued' OR (r.state = 'running' AND r.lease_until < %s))
                           )
                           -- Class B: unbound pending_routes Run (task_assign or thread_turn)
                           OR (
                               r.mode != 'stage_plan'
                               AND r.agent_id IS NULL
                               AND (r.state = 'queued' OR (r.state = 'running' AND r.lease_until < %s))
                               AND (
                                   -- thread_turn routes can claim concurrently across Workers
                                   EXISTS (
                                       SELECT 1 FROM pending_routes pr
                                       WHERE pr.run = r.id AND pr.route_scope = 'thread_turn'
                                   )
                                   OR (
                                       -- task_assign routes serialize per task
                                       NOT EXISTS (
                                           SELECT 1 FROM runs other_r
                                           WHERE other_r.task = r.task
                                             AND other_r.id != r.id
                                             AND other_r.state IN ('running', 'awaiting_children')
                                       )
                                       AND (
                                           r.state = 'running'
                                           OR NOT EXISTS (
                                               SELECT 1 FROM runs prior_r
                                               WHERE prior_r.task = r.task
                                                 AND prior_r.seq < r.seq
                                                 AND prior_r.state IN ('queued', 'running')
                                           )
                                       )
                                   )
                               )
                           )
                           -- Class C1: Expired-lease takeover of an already-running bound Agent Run
                           OR (
                               r.mode != 'stage_plan'
                               AND r.agent_id IS NOT NULL
                               AND r.state = 'running'
                               AND r.lease_until < %s
                               AND (
                                   r.work_item_id IS NULL
                                   OR (wi.id IS NOT NULL AND wi.run_id = r.id AND wi.status = 'running')
                               )
                               AND NOT EXISTS (
                                   SELECT 1 FROM runs other_r
                                   WHERE other_r.task = r.task
                                     AND other_r.agent_id = r.agent_id
                                     AND other_r.id != r.id
                                     AND other_r.state IN ('running', 'awaiting_children')
                               )
                           )
                           -- Class C2: First-time queued claim of a bound Agent Run
                           OR (
                               r.mode != 'stage_plan'
                               AND r.agent_id IS NOT NULL
                               AND r.state = 'queued'
                               AND (
                                   r.trigger_kind != 'agent_handoff'
                                   OR (
                                       (
                                           r.mode = 'rerun'
                                           OR r.question_id IS NOT NULL
                                           OR r.resume_payload IS NOT NULL
                                           OR r.answered_interrupt_id IS NOT NULL
                                       )
                                       AND (
                                           r.work_item_id IS NULL
                                           OR (wi.id IS NOT NULL AND wi.run_id = r.id AND wi.status = 'queued')
                                       )
                                   )
                                   OR (
                                       r.human_turn_epoch = t.human_turn_epoch
                                       AND wi.id IS NOT NULL
                                       AND wi.run_id = r.id
                                       AND wi.status = 'queued'
                                   )
                               )
                               AND (
                                   r.batch_id IS NULL
                                   OR NOT EXISTS (
                                       SELECT 1 FROM task_work_items prev_w
                                       WHERE prev_w.batch_id = r.batch_id
                                         AND prev_w.stage_index < r.stage_index
                                         AND prev_w.status != 'completed'
                                         AND NOT (
                                             prev_w.status = 'cancelled'
                                             AND prev_w.cancel_reason = 'delegated_to_lead'
                                         )
                                   )
                               )
                               AND NOT EXISTS (
                                   SELECT 1 FROM runs busy
                                   WHERE busy.task = r.task
                                     AND busy.agent_id = r.agent_id
                                     AND busy.state IN ('running', 'awaiting_children')
                               )
                               AND (
                                   (r.peer_resume AND r.human_turn_epoch = t.human_turn_epoch
                                    AND (wi.id IS NULL OR (wi.run_id=r.id AND wi.status='queued')))
                                   OR (NOT r.peer_resume AND NOT EXISTS (
                                      SELECT 1 FROM runs pc WHERE pc.task=r.task AND pc.agent_id=r.agent_id
                                        AND pc.state='queued' AND pc.peer_resume
                                   ) AND (
                                   (
                                       (
                                           EXISTS (
                                               SELECT 1 FROM thread_checkpoints tc
                                               WHERE tc.task = r.task
                                                 AND tc.agent_id = r.agent_id
                                                 AND tc.interrupt_id IS NOT NULL
                                                 AND NOT EXISTS (
                                                     SELECT 1 FROM runs lr
                                                     WHERE lr.task = tc.task
                                                       AND lr.agent_id = tc.agent_id
                                                       AND lr.state IN ('completed', 'failed')
                                                       AND lr.seq > COALESCE(
                                                           (SELECT MAX(wr.seq) FROM runs wr
                                                            WHERE wr.task = tc.task
                                                              AND wr.agent_id = tc.agent_id
                                                              AND wr.state IN ('waiting','awaiting_children')),
                                                           0
                                                       )
                                                 )
                                           )
                                           OR EXISTS (
                                               SELECT 1 FROM runs w_run
                                               WHERE w_run.task = r.task
                                                 AND w_run.agent_id = r.agent_id
                                                 AND w_run.state = 'waiting'
                                                 AND NOT EXISTS (
                                                     SELECT 1 FROM runs later
                                                     WHERE later.task = w_run.task
                                                       AND later.agent_id = w_run.agent_id
                                                       AND later.seq > w_run.seq
                                                       AND later.state IN ('completed', 'failed', 'running')
                                                 )
                                           )
                                       )
                                       AND r.mode != 'rerun'
                                       AND (r.question_id IS NOT NULL OR r.resume_payload IS NOT NULL)
                                       AND NOT EXISTS (
                                           SELECT 1 FROM runs prior_ans
                                           WHERE prior_ans.task = r.task
                                             AND prior_ans.agent_id = r.agent_id
                                             AND prior_ans.seq < r.seq
                                             AND prior_ans.state = 'queued'
                                             AND (
                                                 prior_ans.question_id IS NOT NULL
                                                 OR prior_ans.resume_payload IS NOT NULL
                                             )
                                       )
                                   )
                                   OR (
                                       (
                                           (
                                               NOT EXISTS (
                                                   SELECT 1 FROM thread_checkpoints tc
                                                   WHERE tc.task = r.task
                                                     AND tc.agent_id = r.agent_id
                                                     AND tc.interrupt_id IS NOT NULL
                                                     AND NOT EXISTS (
                                                         SELECT 1 FROM runs lr
                                                         WHERE lr.task = tc.task
                                                           AND lr.agent_id = tc.agent_id
                                                           AND lr.state IN ('completed', 'failed')
                                                           AND lr.seq > COALESCE(
                                                               (SELECT MAX(wr.seq) FROM runs wr
                                                                WHERE wr.task = tc.task
                                                                  AND wr.agent_id = tc.agent_id
                                                                  AND wr.state IN ('waiting','awaiting_children')),
                                                               0
                                                           )
                                                     )
                                               )
                                               AND NOT EXISTS (
                                                   SELECT 1 FROM runs w_run
                                                   WHERE w_run.task = r.task
                                                     AND w_run.agent_id = r.agent_id
                                                     AND w_run.state = 'waiting'
                                                     AND NOT EXISTS (
                                                         SELECT 1 FROM runs later
                                                         WHERE later.task = w_run.task
                                                           AND later.agent_id = w_run.agent_id
                                                           AND later.seq > w_run.seq
                                                           AND later.state IN ('completed', 'failed', 'running')
                                                     )
                                               )
                                           )
                                           OR r.mode = 'rerun'
                                       )
                                       AND NOT EXISTS (
                                           SELECT 1 FROM runs prior_q
                                           WHERE prior_q.task = r.task
                                             AND prior_q.agent_id = r.agent_id
                                             AND prior_q.seq < r.seq
                                             AND prior_q.state = 'queued'
                                             AND (
                                                 prior_q.trigger_kind != 'agent_handoff'
                                                 OR prior_q.human_turn_epoch = t.human_turn_epoch
                                             )
                                             AND (
                                                 prior_q.batch_id IS NULL
                                                 OR NOT EXISTS (
                                                     SELECT 1 FROM task_work_items pw
                                                     WHERE pw.batch_id = prior_q.batch_id
                                                       AND pw.stage_index < prior_q.stage_index
                                                       AND pw.status != 'completed'
                                                 )
                                             )
                                       )
                                       AND NOT EXISTS (
                                           SELECT 1 FROM runs prior_pr
                                           JOIN pending_routes pr_blk ON pr_blk.run = prior_pr.id
                                           WHERE prior_pr.task = r.task
                                             AND prior_pr.id != r.id
                                             AND prior_pr.agent_id IS NULL
                                             AND prior_pr.state IN ('queued', 'running')
                                             AND prior_pr.seq < r.seq
                                             AND pr_blk.route_scope = 'thread_turn'
                                             AND (
                                                 pr_blk.candidates IS NULL
                                                 OR jsonb_array_length(pr_blk.candidates) = 0
                                                 OR EXISTS (
                                                     SELECT 1 FROM jsonb_array_elements(pr_blk.candidates) elem
                                                     WHERE elem->>'id' = r.agent_id
                                                 )
                                             )
                                       )
                                   )
                               ))
                               )
                           )
                       )
                       ORDER BY (r.state = 'running') DESC, r.seq ASC
                       FOR UPDATE OF t, r SKIP LOCKED
                       LIMIT 1""",
                    (now, now, now),
                ).fetchone()
                if row is None:
                    return ("empty", None)
                if row["state"] == "running" and int(row["attempts"] or 0) >= 3:
                    exhausted_lease = str(row["lease"]) if row.get("lease") else None
                    db.execute(
                        """UPDATE runs
                           SET state = 'failed', error_code = 'run_attempts_exhausted',
                               committed_lease = COALESCE(%s, committed_lease),
                               lease = NULL, lease_until = NULL
                           WHERE id = %s""",
                        (exhausted_lease, row["id"]),
                    )
                    if row.get("work_item_id"):
                        db.execute(
                            "UPDATE task_work_items SET status = 'failed' WHERE id = %s AND run_id = %s",
                            (row["work_item_id"], row["id"]),
                        )
                        if row.get("batch_id"):
                            db.execute(
                                """UPDATE task_work_items
                                   SET status = 'cancelled', cancel_reason = 'dependency_failed'
                                   WHERE batch_id = %s AND stage_index > %s
                                     AND status IN ('planning', 'pending', 'queued')""",
                                (row["batch_id"], int(row.get("stage_index") or 0)),
                            )
                    elif row.get("mode") == "stage_plan" and row.get("batch_id"):
                        db.execute(
                            """UPDATE task_work_items
                               SET status = 'cancelled', cancel_reason = 'stage_plan_failed'
                               WHERE batch_id = %s AND status = 'planning'""",
                            (row["batch_id"],),
                        )
                    if _table_exists_in_current_schema(db, "trace_spans"):
                        db.execute(
                            """UPDATE trace_spans
                               SET status = 'error',
                                   error_code = COALESCE(error_code, 'run_attempts_exhausted'),
                                   ended_at = COALESCE(ended_at, %s),
                                   duration_ms = COALESCE(
                                       duration_ms,
                                       GREATEST(0, ROUND((%s - started_at) * 1000)::integer)
                                   )
                               WHERE run = %s AND status = 'running'""",
                            (now, now, row["id"]),
                        )
                    self._clear_consumed_mcp_interrupt(
                        db, str(row["task"]), str(row["id"]), agent_id=row.get("agent_id")
                    )
                    self._publish_outcome(
                        db,
                        dict(row),
                        "failed",
                        "run_attempts_exhausted",
                        suppress_message=(row.get("mode") == "stage_plan"),
                    )
                    peer_waits.settle(self, db, row["task"])
                    self._recompute_task_status(db, str(row["task"]))
                    self.promote_next_deferred_channel_event(db, str(row["task"]))
                    return ("retry", None)
                return (
                    "claimed",
                    self._start(
                        db,
                        row,
                        now,
                        legacy_search_digest=self._resolve_legacy_search_digest(db),
                    ),
                )

        while True:
            outcome, claimed = run_with_db_retry(_claim_step)
            if outcome == "retry":
                continue
            return claimed

    @staticmethod
    def _load_peer_public_updates(
        db: TxConn,
        *,
        task_id: str,
        run_id: str,
        batch_id: str | None,
        agent_id: str | None,
        after_seq: int,
        snapshot_msg_seq: int | None,
        exclude_seqs: Collection[int] = (),
    ) -> list[Row]:
        """Return incremental `public` messages from other Agents/members within `snapshot_msg_seq`."""
        if snapshot_msg_seq is None:
            return []
        excluded = {int(s) for s in exclude_seqs}
        rows = db.execute(
            """SELECT m.seq, m.role, m.text, m.run, m.speaker_agent, m.speaker_user,
                      a.display_name AS speaker_agent_name,
                      ta.handle AS speaker_agent_handle,
                      u.username AS speaker_username,
                      m.consumed_by_run, r.state AS msg_run_state,
                      r.agent_id AS msg_run_agent_id,
                      r.included_in_run AS msg_included_in_run,
                      cr.agent_id AS consumed_by_agent_id
               FROM messages m
               JOIN runs r ON r.id = m.run
               LEFT JOIN runs cr ON cr.id = m.consumed_by_run
               LEFT JOIN agents a ON a.id = m.speaker_agent
               LEFT JOIN task_agents ta ON ta.task = m.task AND ta.agent_id = m.speaker_agent
               LEFT JOIN users u ON u.id = COALESCE(m.speaker_user, r.author)
               WHERE m.task = %s
                 AND m.seq > %s
                 AND m.seq <= %s
                 AND COALESCE(m.visibility_scope, 'public') = 'public'
                 AND COALESCE(m.kind, 'message') = 'message'
                 AND NOT COALESCE(m.unverified, FALSE)
               ORDER BY m.seq ASC""",
            (task_id, after_seq, snapshot_msg_seq),
        ).fetchall()
        out: list[Row] = []
        for m in rows:
            if int(m["seq"]) in excluded:
                continue
            m_role = str(m["role"])
            if m_role == "assistant":
                sp_agent = str(m["speaker_agent"] or "")
                if agent_id and sp_agent == agent_id:
                    continue
                out.append(
                    {
                        "seq": int(m["seq"]),
                        "role": "assistant",
                        "text": str(m["text"]),
                        "speaker_agent": m["speaker_agent"],
                        "speaker_name": str(m["speaker_agent_name"] or sp_agent or "Agent"),
                        "speaker_handle": str(m["speaker_agent_handle"])
                        if m.get("speaker_agent_handle")
                        else None,
                    }
                )
            elif m_role == "user":
                m_run = str(m["run"])
                if m_run == run_id or (batch_id and m_run == batch_id):
                    continue
                if str(m.get("msg_included_in_run") or "") == run_id:
                    continue
                if agent_id and (
                    str(m.get("msg_run_agent_id") or "") == agent_id
                    or str(m.get("consumed_by_agent_id") or "") == agent_id
                ):
                    continue
                if str(m.get("msg_run_state") or "") not in (
                    "completed",
                    "failed",
                    "waiting",
                    "included",
                    "awaiting_children",
                    "continued",
                ) and not (m["msg_run_state"] == "cancelled" and m["consumed_by_run"]):
                    continue
                out.append(
                    {
                        "seq": int(m["seq"]),
                        "role": "user",
                        "text": str(m["text"]),
                        "speaker_user": m["speaker_user"],
                        "speaker_username": str(m["speaker_username"] or "member"),
                    }
                )
        return out

    @staticmethod
    def _start(
        db: TxConn,
        row: Row,
        now: float,
        *,
        legacy_search_digest: str | None = None,
    ) -> Row:
        from .model_connections import binding

        prev_expired_lease = (
            str(row["lease"]) if row["state"] == "running" and row.get("lease") else None
        )
        record(db, row["id"], "started", {"reclaimed": row["state"] == "running"})
        lease = uid()
        attempt_start = time.monotonic()
        trace_id = str(row.get("trace_id") or run_trace_id(str(row["id"])))
        updated = db.execute(
            """UPDATE runs
               SET state = 'running',
                   lease = %s,
                   lease_until = %s,
                   attempts = COALESCE(attempts, 0) + 1,
                   active_since = %s,
                   first_started_at = COALESCE(first_started_at, %s),
                   trace_id = COALESCE(trace_id, %s),
                   watchdog_summary = NULL
               WHERE id = %s
               RETURNING attempts, first_started_at""",
            (lease, now + 120, now, now, trace_id, row["id"]),
        ).fetchone()
        assert updated is not None
        if row.get("work_item_id"):
            db.execute(
                "UPDATE task_work_items SET status = 'running' WHERE id = %s AND run_id = %s",
                (row["work_item_id"], row["id"]),
            )
        attempt_num = int(updated["attempts"])
        r_span_id = root_run_span_id(str(row["id"]), lease)
        bound_agent_id: str | None = str(row["agent_id"]) if row.get("agent_id") else None
        bound_agent_name: str | None = None
        bound_agent_handle: str | None = None
        if bound_agent_id is not None:
            ag_meta = db.execute(
                """SELECT a.display_name, ta.handle
                   FROM agents a
                   LEFT JOIN task_agents ta ON ta.task = %s AND ta.agent_id = a.id
                   WHERE a.id = %s""",
                (row["task"], bound_agent_id),
            ).fetchone()
            if ag_meta is not None:
                bound_agent_name = str(ag_meta["display_name"])
                bound_agent_handle = str(ag_meta["handle"]) if ag_meta.get("handle") else None
        if _table_exists_in_current_schema(db, "trace_spans"):
            if prev_expired_lease or attempt_num > 1:
                db.execute(
                    """UPDATE trace_spans
                       SET status = 'superseded',
                           ended_at = COALESCE(ended_at, %s),
                           duration_ms = COALESCE(
                               duration_ms,
                               GREATEST(0, ROUND((%s - started_at) * 1000)::integer)
                           )
                       WHERE run = %s AND lease != %s AND status != 'superseded'""",
                    (now, now, row["id"], lease),
                )
            span_cache = (
                db.database.provisioned_table_months["trace_spans"]
                if db.database is not None
                else None
            )
            ensure_table_partitions_on_conn(db, "trace_spans", (now,), cache=span_cache)
            span_label = (
                "stage_plan Router"
                if row.get("mode") == "stage_plan"
                else f"invoke_agent {bound_agent_id or 'router'}"
            )
            db.execute(
                """INSERT INTO trace_spans (
                       created, span_id, trace_id, parent_span_id, task, run, ws,
                       attempt, lease, operation, stage, name, status, started_at,
                       has_payload, attributes
                   ) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s, 'invoke_agent', 'run', %s, 'running', %s, FALSE, %s)
                   ON CONFLICT (created, span_id) DO NOTHING""",
                (
                    now,
                    r_span_id,
                    trace_id,
                    row["task"],
                    row["id"],
                    row["ws"],
                    attempt_num,
                    lease,
                    span_label,
                    now,
                    jsonb(
                        {
                            "gen_ai.operation.name": "invoke_agent",
                            "gen_ai.agent.id": bound_agent_id,
                            "gen_ai.agent.name": bound_agent_name or "Router",
                            "agentos.agent.handle": bound_agent_handle,
                            "gen_ai.request.model": row.get("model"),
                            "agentos.run.mode": row.get("mode") or "normal",
                            "agentos.run.attempt": attempt_num,
                        }
                    ),
                ),
            )
            if (prev_expired_lease or attempt_num > 1) and _table_exists_in_current_schema(
                db, "observability_secrets"
            ):
                sec_row = db.execute(
                    "SELECT fernet_key FROM observability_secrets WHERE id = 1"
                ).fetchone()
                if sec_row is not None and sec_row["fernet_key"] and db.database is not None:
                    chan = live_notify_channel(db.database.schema)
                    tok = encrypt_live_frame(
                        bytes(sec_row["fernet_key"]),
                        {
                            "schema": db.database.schema,
                            "kind": "attempt_reset",
                            "ws": str(row["ws"]),
                            "task": str(row["task"]),
                            "thread_id": str(row.get("thread_id") or ""),
                            "run": str(row["id"]),
                            "agent_id": bound_agent_id,
                            "agent_name": bound_agent_name or "Router",
                            "handle": bound_agent_handle,
                            "trace_id": trace_id,
                            "attempt": attempt_num,
                            "lease": lease,
                            "root_span_id": r_span_id,
                            "ts": now,
                        },
                    )
                    if len(tok) <= 7600:
                        db.execute("SELECT pg_notify(%s, %s)", (chan, tok))
        if prev_expired_lease and prev_expired_lease != lease and row.get("thread_id"):
            Store._prune_lease_branch_if_unreferenced(
                db,
                str(row["task"]),
                str(row["thread_id"]),
                prev_expired_lease,
                agent_id=bound_agent_id,
            )
        db.execute("UPDATE tasks SET status = 'running', question_id = NULL WHERE id = %s", (row["task"],))
        pending_route = (
            db.execute(
                """SELECT p.run AS route_run, p.candidates, p.route_scope, p.message_seq, original.input
                   FROM pending_routes p
                   JOIN runs original ON original.id = p.run
                   WHERE p.run = %s OR (p.task = %s AND p.route_scope = 'task_assign')
                   ORDER BY (p.run = %s) DESC
                   LIMIT 1""",
                (row["id"], row["task"], row["id"]),
            ).fetchone()
            if row.get("mode") != "stage_plan" and bound_agent_id is None
            else None
        )
        checkpoint = (
            db.execute(
                """SELECT checkpoint_ref, input_seq, interrupt_id, question_id,
                          question_options, pending_questions
                   FROM thread_checkpoints
                   WHERE task = %s AND agent_id = %s""",
                (row["task"], bound_agent_id),
            ).fetchone()
            if bound_agent_id is not None
            else None
        )
        active_interrupt = checkpoint["interrupt_id"] if checkpoint else None
        att_map_for_inputs = _load_message_attachments_map(db, str(row["task"]))
        snapshot_seq_val: int | None = (
            int(row["snapshot_msg_seq"]) if row.get("snapshot_msg_seq") is not None else None
        )
        cp_input_seq = int(checkpoint["input_seq"]) if checkpoint else 0
        resumed_chain_ids: list[str] = []
        if row.get("question_id") is None and row.get("resume_payload") is None:
            resumed_chain_ids = [
                str(r["id"])
                for r in db.execute(
                    "SELECT id FROM runs WHERE task = %s AND origin_run_id = %s AND seq < %s",
                    (row["task"], row["origin_run_id"], row["seq"]),
                )
            ]
        route_msg_seq = (
            int(pending_route["message_seq"])
            if pending_route and pending_route.get("message_seq") is not None
            else None
        )
        inputs = db.execute(
            """SELECT m.seq, m.text, r.question_id, r.answered_interrupt_id
               FROM runs r
               JOIN messages m ON m.run = r.id
               WHERE r.task = %s
                 AND m.role = 'user'
                 AND m.consumed_by_run IS NULL
                 AND (
                     r.id = %s
                     OR r.included_in_run = %s
                     OR (
                         %s::text IS NOT NULL
                         AND r.id = %s
                     )
                     OR (
                         %s::bigint IS NOT NULL
                         AND m.seq = %s
                     )
                     OR (
                         CARDINALITY(%s::text[]) > 0
                         AND r.id = ANY(%s::text[])
                         AND (%s::text IS NULL OR r.agent_id IS NULL OR r.agent_id = %s)
                     )
                     OR (
                         r.seq < %s
                         AND r.state IN ('included', 'failed')
                         AND r.author = %s
                         AND (%s::text IS NULL OR r.agent_id = %s)
                         AND m.seq > %s
                     )
                 )
               ORDER BY m.seq""",
            (
                row["task"],
                row["id"],
                row["id"],
                row.get("batch_id"),
                row.get("batch_id"),
                route_msg_seq,
                route_msg_seq,
                resumed_chain_ids,
                resumed_chain_ids,
                bound_agent_id,
                bound_agent_id,
                row["seq"],
                row["author"],
                bound_agent_id,
                bound_agent_id,
                cp_input_seq,
            ),
        ).fetchall()
        enriched_inputs = [
            dict(m) | {"attachments": att_map_for_inputs.get(int(m["seq"]), [])}
            for m in inputs
        ]
        # For derived batch/handoff runs whose prompt lives on task_work_items without a separate user message row
        if not enriched_inputs and row.get("work_item_id") and not row.get("peer_resume"):
            wi_prompt_row = db.execute(
                """SELECT wi.prompt, wi.snapshot_msg_seq, wi.attachment_ids,
                          wi.trigger_kind, wi.created_by_agent,
                          a.display_name AS created_by_name, ta.handle AS created_by_handle
                   FROM task_work_items wi
                   LEFT JOIN agents a ON a.id = wi.created_by_agent
                   LEFT JOIN task_agents ta ON ta.task = wi.task AND ta.agent_id = wi.created_by_agent
                   WHERE wi.id = %s""",
                (row["work_item_id"],),
            ).fetchone()
            if wi_prompt_row is not None:
                batch_msg = (
                    db.execute(
                        "SELECT seq FROM messages WHERE task = %s AND run = %s AND role = 'user' ORDER BY seq DESC LIMIT 1",
                        (row["task"], row.get("batch_id")),
                    ).fetchone()
                    if row.get("batch_id")
                    else None
                )
                fallback_seq = (
                    int(batch_msg["seq"])
                    if batch_msg is not None
                    else (snapshot_seq_val or cp_input_seq or 0)
                )
                enriched_inputs = [
                    {
                        "seq": fallback_seq,
                        "text": str(wi_prompt_row["prompt"]),
                        "question_id": None,
                        "answered_interrupt_id": None,
                        # A snapshot boundary is not a message authored for this handoff.
                        "attachments": att_map_for_inputs.get(fallback_seq, []) if batch_msg else [],
                        "from_work_item": True,
                        "trigger_kind": str(wi_prompt_row.get("trigger_kind") or "direct"),
                        "triggered_by_agent": wi_prompt_row.get("created_by_agent"),
                        "triggered_by_name": wi_prompt_row.get("created_by_name"),
                        "triggered_by_handle": wi_prompt_row.get("created_by_handle"),
                    }
                ]
        peer_updates = (
            Store._load_peer_public_updates(
                db,
                task_id=str(row["task"]),
                run_id=str(row["id"]),
                batch_id=str(row["batch_id"]) if row.get("batch_id") else None,
                agent_id=bound_agent_id,
                after_seq=cp_input_seq,
                snapshot_msg_seq=snapshot_seq_val,
                exclude_seqs={
                    int(item["seq"])
                    for item in enriched_inputs
                    if item.get("trigger_kind") != "agent_handoff"
                },
            )
            if bound_agent_id is not None
            else []
        )
        for update in peer_updates:
            if update["role"] == "user":
                update["attachments"] = att_map_for_inputs.get(update["seq"], [])
        pending_questions = (
            Store._active_pending_questions(
                db, str(row["task"]), active_interrupt, agent_id=bound_agent_id
            )
            if active_interrupt and bound_agent_id is not None
            else []
        )
        if (
            active_interrupt is not None
            and not pending_questions
            and row.get("question_id")
            and row.get("answered_interrupt_id")
        ):
            pending_questions = [
                {
                    "question_id": row["question_id"],
                    "interrupt_id": row["answered_interrupt_id"],
                    "agent_id": bound_agent_id,
                }
            ]
        answered_qid = (
            row["question_id"]
            if row.get("question_id")
            else (checkpoint["question_id"] if checkpoint else None)
        )
        run_rubric = row["rubric"] if row.get("has_rubric") else row.get("task_rubric")
        history = model_history(
            db,
            str(row["task"]),
            int(row["seq"]),
            snapshot_msg_seq=snapshot_seq_val,
            run_id=str(row["id"]),
            batch_id=str(row["batch_id"]) if row.get("batch_id") else None,
            agent_id=bound_agent_id,
        )
        checkpoint_ref = (
            dict(checkpoint["checkpoint_ref"])
            if checkpoint and isinstance(checkpoint["checkpoint_ref"], dict)
            else None
        )
        rerun_from_checkpoint = False
        takeover_active_checkpoint = False
        if (
            row["state"] == "running"
            and isinstance(row.get("active_checkpoint_ref"), dict)
        ):
            checkpoint_ref = dict(row["active_checkpoint_ref"])
            active_interrupt = None
            pending_questions = []
            takeover_active_checkpoint = True
        elif row["mode"] == "rerun":
            failed_row = (
                db.execute(
                    "SELECT failed_checkpoint_ref FROM runs WHERE id = %s",
                    (row["resumed_from_run"],),
                ).fetchone()
                if row.get("resumed_from_run")
                else None
            )
            if failed_row is None:
                failed_row = db.execute(
                    """SELECT failed_checkpoint_ref
                       FROM runs
                       WHERE task = %s AND seq < %s AND state = 'failed'
                         AND (%s::text IS NULL OR agent_id = %s)
                       ORDER BY seq DESC LIMIT 1""",
                    (row["task"], row["seq"], bound_agent_id, bound_agent_id),
                ).fetchone()
            if failed_row and isinstance(failed_row["failed_checkpoint_ref"], dict):
                checkpoint_ref = dict(failed_row["failed_checkpoint_ref"])
                active_interrupt = None
                pending_questions = []
                rerun_from_checkpoint = True
        decline = db.execute(
            """SELECT server FROM mcp_waits
               WHERE question = %s AND member = %s AND task = %s AND %s = 'Connection declined'""",
            (answered_qid, mcp_execution_member(row), row["task"], row["input"]),
        ).fetchone()
        legacy_digest = legacy_search_digest
        if legacy_digest is None and _table_exists_in_current_schema(db, "plugin_tools"):
            leg_row = db.execute(
                "SELECT digest FROM plugin_tools WHERE id = %s", (WEB_SEARCH,)
            ).fetchone()
            legacy_digest = str(leg_row["digest"]) if leg_row else None
        raw_sys = row.get("system_tools")
        parsed_sys = json.loads(raw_sys) if isinstance(raw_sys, str) else raw_sys
        tools_raw = row.get("tools") or []
        parsed_tools = (
            list(tools_raw) if isinstance(tools_raw, list) else json.loads(str(tools_raw))
        )
        norm_sys, norm_ext = normalize_version_tools(
            parsed_sys, parsed_tools, legacy_search_digest=legacy_digest
        )
        normalized_candidates: list[Row] = []
        if pending_route:
            for cand in pending_route["candidates"]:
                c_dict = dict(cand)
                c_sys_raw = c_dict.get("system_tools")
                c_sys_parsed = json.loads(c_sys_raw) if isinstance(c_sys_raw, str) else c_sys_raw
                c_tools_raw = c_dict.get("tools", [])
                c_tools_parsed = (
                    list(c_tools_raw)
                    if isinstance(c_tools_raw, list)
                    else json.loads(str(c_tools_raw))
                )
                c_norm_sys, c_norm_ext = normalize_version_tools(
                    c_sys_parsed, c_tools_parsed, legacy_search_digest=legacy_digest
                )
                normalized_candidates.append(
                    c_dict
                    | {
                        "system_tools": c_norm_sys,
                        "system_tools_raw": c_sys_parsed,
                        "tools": c_norm_ext,
                    }
                )
        stage_plan_targets: list[Row] = []
        stage_plan_recent_messages: list[Row] = []
        if row.get("mode") == "stage_plan":
            plan_batch_id = str(row.get("batch_id") or row["id"])
            sp_rows = db.execute(
                """SELECT wi.id AS work_item_id, wi.ordinal, wi.assignee_agent AS id,
                          a.display_name AS name, ta.handle, v.instructions,
                          v.system_tools, v.tools
                   FROM task_work_items wi
                   JOIN agents a ON a.id = wi.assignee_agent
                   LEFT JOIN task_agents ta ON ta.task = wi.task AND ta.agent_id = wi.assignee_agent
                   JOIN versions v ON v.agent = wi.assignee_agent
                    AND v.version = COALESCE(ta.version, (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent = wi.assignee_agent))
                   WHERE wi.batch_id = %s AND wi.status = 'planning'
                   ORDER BY wi.ordinal ASC""",
                (plan_batch_id,),
            ).fetchall()
            for sp_r in sp_rows:
                sp_dict = dict(sp_r)
                t_raw_sys = sp_dict.pop("system_tools", None)
                t_parsed_sys = json.loads(t_raw_sys) if isinstance(t_raw_sys, str) else t_raw_sys
                t_raw_tools = sp_dict.pop("tools", None) or []
                t_parsed_tools = (
                    list(t_raw_tools)
                    if isinstance(t_raw_tools, list)
                    else json.loads(str(t_raw_tools))
                )
                t_norm_sys, _ = normalize_version_tools(
                    t_parsed_sys, t_parsed_tools, legacy_search_digest=legacy_digest
                )
                sp_dict["can_mention_peers"] = can_mention_peers_for_system_tools(t_norm_sys)
                stage_plan_targets.append(sp_dict)
            recent_rows = db.execute(
                """SELECT m.seq, m.role, m.text, m.speaker_agent, m.speaker_user,
                          a.display_name AS speaker_agent_name,
                          ta.handle AS speaker_agent_handle,
                          u.username AS speaker_username
                   FROM messages m
                   LEFT JOIN runs r ON r.id = m.run
                   LEFT JOIN agents a ON a.id = m.speaker_agent
                   LEFT JOIN task_agents ta ON ta.task = m.task AND ta.agent_id = m.speaker_agent
                   LEFT JOIN users u ON u.id = COALESCE(m.speaker_user, r.author)
                   WHERE m.task = %s
                     AND (%s::bigint IS NULL OR m.seq <= %s)
                     AND m.run NOT IN (%s, %s)
                     AND COALESCE(m.visibility_scope, 'public') = 'public'
                     AND COALESCE(m.kind, 'message') = 'message'
                     AND NOT COALESCE(m.unverified, FALSE)
                   ORDER BY m.seq DESC
                   LIMIT 5""",
                (
                    row["task"],
                    snapshot_seq_val,
                    snapshot_seq_val,
                    str(row["id"]),
                    plan_batch_id,
                ),
            ).fetchall()
            for rm in reversed(recent_rows):
                speaker = (
                    f"{rm['speaker_agent_name'] or rm['speaker_agent'] or 'Agent'}"
                    + (f" (@{rm['speaker_agent_handle']})" if rm.get("speaker_agent_handle") else "")
                    if rm["role"] == "assistant"
                    else str(rm["speaker_username"] or rm["speaker_user"] or "member")
                )
                stage_plan_recent_messages.append(
                    {
                        "seq": int(rm["seq"]),
                        "role": str(rm["role"]),
                        "speaker": speaker,
                        "excerpt": str(rm["text"])[:240],
                    }
                )
        active_roster = [
            dict(r)
            for r in db.execute(
                """SELECT ta.agent_id AS id, ta.agent_id, ta.handle, ta.version, ta.role_in_task,
                          a.display_name AS name
                   FROM task_agents ta
                   JOIN agents a ON a.id = ta.agent_id
                   WHERE ta.task = %s AND ta.active = TRUE
                   ORDER BY ta.created ASC, ta.agent_id ASC""",
                (row["task"],),
            ).fetchall()
        ]
        base_row = dict(row)
        if row.get("peer_resume"):
            base_row["resume_payload"] = peer_waits.materialize(db, base_row)
        base_row["agent_id"] = bound_agent_id
        base_row["version"] = int(row["version"]) if row.get("version") is not None else None
        base_row.pop("task_rubric", None)
        base_row.pop("task_question_id", None)
        base_row.pop("eff_agent_id", None)
        base_row.pop("eff_version", None)
        bind_stage = "router" if (pending_route or row.get("mode") == "stage_plan") else "agent"
        return (
            {"revision": None}
            | base_row
            | binding(db, str(row["id"]), bind_stage)
            | {
                "attempts": int(updated["attempts"]),
                "_attempt_start": attempt_start,
                "first_started_at": updated["first_started_at"],
                "rubric": run_rubric,
                "agent_name": bound_agent_name,
                "agent_handle": bound_agent_handle,
                "active_roster": active_roster,
                "stage_plan_targets": stage_plan_targets,
                "stage_plan_recent_messages": stage_plan_recent_messages,
                "peer_updates": peer_updates,
                "peer_calls": peer_waits.call_ids(db, row),
                "snapshot_msg_seq": snapshot_seq_val,
                "checkpoint_ref": checkpoint_ref,
                "rerun_from_checkpoint": rerun_from_checkpoint,
                "takeover_active_checkpoint": takeover_active_checkpoint,
                "interrupt_id": active_interrupt,
                "checkpoint_question_id": checkpoint["question_id"] if checkpoint else None,
                "pending_questions": pending_questions,
                "checkpoint_input_seq": checkpoint["input_seq"] if checkpoint else None,
                "engine_inputs": enriched_inputs,
                "candidates": normalized_candidates,
                "route_scope": str(pending_route["route_scope"]) if pending_route else None,
                "route_message_seq": (
                    int(pending_route["message_seq"])
                    if pending_route and pending_route.get("message_seq") is not None
                    else None
                ),
                "route_prompt": pending_route["input"] if pending_route else None,
                "declined_mcp_server": str(decline["server"])
                if decline
                else base_row.get("declined_mcp_server"),
                "lease": lease,
                "trace_id": trace_id,
                "root_span_id": r_span_id,
                "system_tools": norm_sys,
                "system_tools_raw": parsed_sys,
                "tools": norm_ext,
                "history": history,
            }
        )

    def media_candidates(self, run: Row) -> list[Row]:
        from .media_policy import eligible_pending, pending_media

        with self.connection() as db:
            msg_seq = (
                int(run["route_message_seq"])
                if run.get("route_scope") == "thread_turn"
                and run.get("route_message_seq") is not None
                else None
            )
            return eligible_pending(
                db, run, pending_media(db, run["task"], message_seq=msg_seq)
            )

    def bind_route(self, run: Row, agent: Row) -> bool:
        from .media_policy import eligible_pending, pending_media, require_destination
        from .model_connections import bind, binding, resolve

        with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
            accepted, lease_until = self._lock_and_check_lease(db, run)
            if not accepted or lease_until is None:
                return False
            route_scope = str(run.get("route_scope") or "task_assign")
            msg_seq = (
                int(run["route_message_seq"])
                if route_scope == "thread_turn" and run.get("route_message_seq") is not None
                else None
            )
            kinds = pending_media(db, run["task"], message_seq=msg_seq)
            if route_scope == "thread_turn":
                def _load_active_entry(target_agent_id: str) -> Row | None:
                    return db.execute(
                        """SELECT ta.agent_id AS id, ta.version, ta.handle,
                                  a.display_name AS name, v.instructions, v.system_tools, v.tools
                           FROM task_agents ta
                           JOIN agents a ON a.id = ta.agent_id
                           JOIN versions v ON v.agent = ta.agent_id AND v.version = ta.version
                           WHERE ta.task = %s AND ta.agent_id = %s AND ta.active = TRUE""",
                        (run["task"], target_agent_id),
                    ).fetchone()

                active_entry = _load_active_entry(str(agent["id"]))
                if active_entry is None:
                    choices = eligible_pending(db, run, kinds)
                    if len(choices) != 1:
                        raise Problem(
                            409,
                            "no_compatible_agent" if (not choices and any(kinds)) else "routed_agent_removed",
                        )
                    agent = choices[0]
                    active_entry = _load_active_entry(str(agent["id"]))
                    if active_entry is None:
                        raise Problem(409, "routed_agent_removed")
                if any(kinds):
                    choices = eligible_pending(db, run, kinds)
                    if not any(c["id"] == agent["id"] for c in choices):
                        if not choices:
                            raise Problem(409, "no_compatible_agent")
                        if len(choices) != 1:
                            raise Problem(409, "media_route_changed")
                        agent = choices[0]
                        active_entry = _load_active_entry(str(agent["id"]))
                        if active_entry is None:
                            raise Problem(409, "routed_agent_removed")
                chosen_id = str(active_entry["id"])
                chosen_ver = int(active_entry["version"])
                setting = resolve(db, run["ws"], self.cfg.default_model, chosen_id)
                require_destination(
                    db,
                    kinds,
                    chosen_id,
                    chosen_ver,
                    setting,
                    agent_name=str(active_entry["name"]),
                    handle=str(active_entry["handle"]),
                )
                db.execute(
                    "UPDATE runs SET agent_id = %s, version = %s WHERE id = %s",
                    (chosen_id, chosen_ver, run["id"]),
                )
                bind(db, run["id"], "agent", setting, agent=chosen_id, version=chosen_ver)
                legacy_digest = self._resolve_legacy_search_digest(db)
                raw_sys = active_entry["system_tools"]
                parsed_sys = json.loads(raw_sys) if isinstance(raw_sys, str) else raw_sys
                tools_val = (
                    list(active_entry["tools"])
                    if isinstance(active_entry["tools"], list)
                    else json.loads(str(active_entry["tools"] or "[]"))
                )
                norm_sys, norm_ext = normalize_version_tools(
                    parsed_sys, tools_val, legacy_search_digest=legacy_digest
                )
                record(
                    db,
                    run["id"],
                    "assigned",
                    {
                        "route_scope": "thread_turn",
                        "agent_id": chosen_id,
                        "agent": str(active_entry["name"]),
                        "handle": str(active_entry["handle"]),
                        "version": chosen_ver,
                        "system_tools": norm_sys,
                        "tools": norm_ext,
                    },
                )
                db.execute("DELETE FROM pending_routes WHERE run = %s", (run["id"],))
                # Target-serialization check: is (task, chosen_id) currently busy, waiting, or behind an earlier queued run?
                peer_busy = (
                    db.execute(
                        """SELECT 1 FROM runs
                           WHERE task = %s AND agent_id = %s AND id != %s
                             AND state IN ('running', 'awaiting_children')
                           LIMIT 1""",
                        (run["task"], chosen_id, run["id"]),
                    ).fetchone()
                    is not None
                )
                peer_waiting = (
                    db.execute(
                        """SELECT 1 FROM thread_checkpoints tc
                           WHERE tc.task = %s AND tc.agent_id = %s AND tc.interrupt_id IS NOT NULL
                             AND NOT EXISTS (
                                 SELECT 1 FROM runs lr
                                 WHERE lr.task = tc.task
                                   AND lr.agent_id = tc.agent_id
                                   AND lr.state IN ('completed', 'failed')
                                   AND lr.seq > COALESCE(
                                       (SELECT MAX(wr.seq) FROM runs wr
                                        WHERE wr.task = tc.task
                                          AND wr.agent_id = tc.agent_id
                                          AND wr.state IN ('waiting','awaiting_children')),
                                       0
                                   )
                             )
                           LIMIT 1""",
                        (run["task"], chosen_id),
                    ).fetchone()
                    is not None
                    or db.execute(
                        """SELECT 1 FROM runs w_run
                           WHERE w_run.task = %s AND w_run.agent_id = %s
                             AND w_run.state = 'waiting'
                             AND NOT EXISTS (
                                 SELECT 1 FROM runs later
                                 WHERE later.task = w_run.task
                                   AND later.agent_id = w_run.agent_id
                                   AND later.seq > w_run.seq
                                   AND later.state IN ('completed', 'failed', 'running')
                             )
                           LIMIT 1""",
                        (run["task"], chosen_id),
                    ).fetchone()
                    is not None
                )
                earlier_queued = (
                    db.execute(
                        """SELECT 1 FROM runs
                           WHERE task = %s AND agent_id = %s AND id != %s
                             AND state = 'queued' AND seq < %s
                           LIMIT 1""",
                        (run["task"], chosen_id, run["id"], run["seq"]),
                    ).fetchone()
                    is not None
                )
                earlier_pending_route = (
                    db.execute(
                        """SELECT 1 FROM runs r2
                           JOIN pending_routes pr ON pr.run = r2.id
                           WHERE r2.task = %s
                             AND r2.id != %s
                             AND r2.agent_id IS NULL
                             AND r2.state IN ('queued', 'running')
                             AND r2.seq < %s
                             AND pr.route_scope = 'thread_turn'
                             AND (
                                 pr.candidates IS NULL
                                 OR jsonb_array_length(pr.candidates) = 0
                                 OR EXISTS (
                                     SELECT 1 FROM jsonb_array_elements(pr.candidates) elem
                                     WHERE elem->>'id' = %s
                                 )
                             )
                           LIMIT 1""",
                        (run["task"], run["id"], run["seq"], chosen_id),
                    ).fetchone()
                    is not None
                )
                if peer_busy or peer_waiting or earlier_queued or earlier_pending_route:
                    db.execute(
                        """UPDATE runs
                           SET state = 'queued',
                               lease = NULL,
                               lease_until = NULL,
                               attempts = GREATEST(0, COALESCE(attempts, 1) - 1)
                           WHERE id = %s AND lease = %s""",
                        (run["id"], run["lease"]),
                    )
                    if _table_exists_in_current_schema(db, "trace_spans"):
                        now_rq = time.time()
                        db.execute(
                            """UPDATE trace_spans
                               SET status = 'ok',
                                   ended_at = COALESCE(ended_at, %s),
                                   duration_ms = COALESCE(
                                       duration_ms,
                                       GREATEST(0, ROUND((%s - started_at) * 1000)::integer)
                                   )
                               WHERE run = %s AND lease = %s AND status = 'running'""",
                            (now_rq, now_rq, run["id"], run["lease"]),
                        )
                    self._recompute_task_status(db, str(run["task"]))
                    if time.time() >= lease_until:
                        raise _ExpiredRunLeaseError
                    return False

                policy = db.execute(
                    """SELECT COALESCE(api_compatibility, 'openai') AS api_compatibility,
                              COALESCE(reasoning_enabled, FALSE) AS reasoning_enabled,
                              COALESCE(reasoning_effort, 'medium') AS default_reasoning_effort,
                              fallback_connection AS fallback_model_connection,
                              COALESCE(max_input_tokens, 2000000) AS max_input_tokens,
                              COALESCE(max_model_calls, 80) AS max_model_calls,
                              COALESCE(max_run_seconds, 1800) AS max_run_seconds
                       FROM version_reasoning_policy
                       WHERE agent = %s AND version = %s""",
                    (chosen_id, chosen_ver),
                ).fetchone()
                cp_row = db.execute(
                    """SELECT checkpoint_ref, input_seq, interrupt_id, question_id,
                              question_options, pending_questions
                       FROM thread_checkpoints
                       WHERE task = %s AND agent_id = %s""",
                    (run["task"], chosen_id),
                ).fetchone()
                cp_in_seq = int(cp_row["input_seq"]) if cp_row else 0
                snap_seq = (
                    int(run["snapshot_msg_seq"])
                    if run.get("snapshot_msg_seq") is not None
                    else None
                )
                delivered_input_exclude = {
                    int(item["seq"])
                    for item in run.get("engine_inputs", ())
                    if item.get("seq") is not None
                }
                peer_updates = self._load_peer_public_updates(
                    db,
                    task_id=str(run["task"]),
                    run_id=str(run["id"]),
                    batch_id=None,
                    agent_id=chosen_id,
                    after_seq=cp_in_seq,
                    snapshot_msg_seq=snap_seq,
                    exclude_seqs=delivered_input_exclude,
                )
                rebuilt_history = model_history(
                    db,
                    str(run["task"]),
                    int(run["seq"]),
                    snapshot_msg_seq=snap_seq,
                    run_id=str(run["id"]),
                    batch_id=str(run["batch_id"]) if run.get("batch_id") else None,
                    agent_id=chosen_id,
                )
                if time.time() >= lease_until:
                    raise _ExpiredRunLeaseError
                run.update(
                    binding(db, run["id"], "agent"),
                    instructions=str(active_entry["instructions"]),
                    agent_id=chosen_id,
                    agent_name=str(active_entry["name"]),
                    agent_handle=str(active_entry["handle"]),
                    version=chosen_ver,
                    system_tools=norm_sys,
                    system_tools_raw=parsed_sys,
                    tools=norm_ext,
                    checkpoint_ref=(
                        dict(cp_row["checkpoint_ref"])
                        if cp_row and isinstance(cp_row["checkpoint_ref"], dict)
                        else None
                    ),
                    checkpoint_input_seq=cp_row["input_seq"] if cp_row else None,
                    peer_updates=peer_updates,
                    history=rebuilt_history,
                    **(dict(policy) if policy else {}),
                )
                return True

            # task_assign initial assignment route
            if any(kinds):
                choices = eligible_pending(db, run, kinds)
                if not any(c["id"] == agent["id"] for c in choices):
                    if len(choices) != 1:
                        raise Problem(409, "media_route_changed")
                    agent = choices[0]
            setting = resolve(db, run["ws"], self.cfg.default_model, agent["id"])
            require_destination(db, kinds, agent["id"], agent["version"], setting)
            enrolled = self._enroll_task_agent(
                db,
                task_id=str(run["task"]),
                ws=str(run["ws"]),
                agent_id=str(agent["id"]),
                version=int(agent["version"]),
                added_by=str(run.get("author") or ""),
            )
            db.execute(
                """UPDATE runs
                   SET agent_id = %s, version = %s
                   WHERE task = %s AND agent_id IS NULL
                     AND state IN ('running', 'queued')""",
                (agent["id"], agent["version"], run["task"]),
            )
            for waiting in db.execute(
                """SELECT r.id
                   FROM runs r
                   WHERE r.task = %s AND r.state IN ('running', 'queued')
                     AND NOT EXISTS (
                         SELECT 1 FROM run_model_bindings b
                         WHERE b.run = r.id AND b.stage = 'agent'
                     )""",
                (run["task"],),
            ).fetchall():
                bind(
                    db,
                    waiting["id"],
                    "agent",
                    setting,
                    agent=agent["id"],
                    version=agent["version"],
                )
            policy = db.execute(
                """SELECT COALESCE(api_compatibility, 'openai') AS api_compatibility,
                          COALESCE(reasoning_enabled, FALSE) AS reasoning_enabled,
                          COALESCE(reasoning_effort, 'medium') AS default_reasoning_effort,
                          fallback_connection AS fallback_model_connection,
                          COALESCE(max_input_tokens, 2000000) AS max_input_tokens,
                          COALESCE(max_model_calls, 80) AS max_model_calls,
                          COALESCE(max_run_seconds, 1800) AS max_run_seconds
                   FROM version_reasoning_policy
                   WHERE agent = %s AND version = %s""",
                (agent["id"], agent["version"]),
            ).fetchone()
            db.execute(
                "UPDATE tasks SET agent_id = %s, version = %s, model = %s WHERE id = %s",
                (
                    agent["id"],
                    agent["version"],
                    setting["model"],
                    run["task"],
                ),
            )
            legacy_digest = self._resolve_legacy_search_digest(db)
            raw_sys = agent.get("system_tools_raw", agent.get("system_tools"))
            parsed_sys = json.loads(raw_sys) if isinstance(raw_sys, str) else raw_sys
            tools_val = (
                list(agent["tools"])
                if isinstance(agent["tools"], list)
                else json.loads(str(agent["tools"]))
            )
            norm_sys, norm_ext = normalize_version_tools(
                parsed_sys, tools_val, legacy_search_digest=legacy_digest
            )
            display_name = str(
                one(db, "SELECT display_name FROM agents WHERE id = %s", (agent["id"],))[
                    "display_name"
                ]
            )
            record(
                db,
                run["id"],
                "assigned",
                {
                    "route_scope": "task_assign",
                    "agent_id": agent["id"],
                    "agent": display_name,
                    "handle": enrolled["handle"],
                    "version": agent["version"],
                    "system_tools": norm_sys,
                    "tools": norm_ext,
                },
            )
            db.execute(
                "DELETE FROM pending_routes WHERE task = %s AND route_scope = 'task_assign'",
                (run["task"],),
            )
            rebuilt_assign_history = model_history(
                db,
                str(run["task"]),
                int(run["seq"]),
                snapshot_msg_seq=(
                    int(run["snapshot_msg_seq"])
                    if run.get("snapshot_msg_seq") is not None
                    else None
                ),
                run_id=str(run["id"]),
                batch_id=str(run["batch_id"]) if run.get("batch_id") else None,
                agent_id=str(agent["id"]),
            )
            if time.time() >= lease_until:
                raise _ExpiredRunLeaseError
            run.update(
                binding(db, run["id"], "agent"),
                instructions=agent["instructions"],
                agent_id=agent["id"],
                agent_name=display_name,
                agent_handle=str(enrolled["handle"]),
                version=agent["version"],
                system_tools=norm_sys,
                system_tools_raw=parsed_sys,
                tools=norm_ext,
                history=rebuilt_assign_history,
                **(dict(policy) if policy else {}),
            )
            return True
        return False

    def _dispatch_peers(
        self,
        db: TxConn,
        run: Row,
        active_targets: list[tuple[str, int, str]],
        sh_prompt: str,
        sh_mode: str,
        handoff_batch_id: str,
        handoff_snap_seq: int,
        is_preempted: bool = False,
    ) -> None:
        next_hop = int(run.get("hop_index") or 0) + 1
        init_user = mcp_execution_member(run)
        eff_agent_id = run["agent_id"]
        locked_epoch = run["human_turn_epoch"]
        finish_now = time.time()
        prev_wi_ids: list[str] = []
        for active_idx, (target_aid, t_ver, _target_handle) in enumerate(active_targets):
            s_idx = 0 if sh_mode == "parallel" else active_idx
            wi_new_id = uid()
            snap_model = self._snapshot_agent_model_binding(
                db, str(run["ws"]), str(run["task"]), target_aid, t_ver
            )
            if is_preempted:
                wi_status = "cancelled"
                wi_cancel: str | None = "preempted_by_user"
            else:
                wi_status = "queued" if s_idx == 0 else "pending"
                wi_cancel = None
            deps = [] if s_idx == 0 else list(prev_wi_ids)
            db.execute(
                """INSERT INTO task_work_items (
                       id, task, batch_id, stage_index, ordinal, assignee_agent,
                       bound_model_snapshot, depends_on, status, cancel_reason,
                       trigger_kind, prompt, attachment_ids, reasoning_effort,
                       rubric, initiating_user, created_by_agent, hop_index,
                       human_turn_epoch, snapshot_msg_seq, run_id, created
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s,
                       'agent_handoff', %s, '[]'::jsonb, %s,
                       NULL, %s, %s, %s,
                       %s, %s, NULL, %s
                   )""",
                (
                    wi_new_id,
                    run["task"],
                    handoff_batch_id,
                    s_idx,
                    active_idx,
                    target_aid,
                    jsonb(snap_model),
                    jsonb(deps),
                    wi_status,
                    wi_cancel,
                    sh_prompt,
                    run.get("reasoning_effort"),
                    init_user,
                    eff_agent_id,
                    next_hop,
                    locked_epoch,
                    handoff_snap_seq,
                    finish_now,
                ),
            )
            if not is_preempted and s_idx == 0:
                wi_dict = one(
                    db,
                    "SELECT * FROM task_work_items WHERE id = %s",
                    (wi_new_id,),
                )
                self._materialize_work_item_run(
                    db,
                    ws=str(run["ws"]),
                    work_item=wi_dict,
                    snapshot_msg_seq=handoff_snap_seq,
                )
            if sh_mode != "parallel":
                prev_wi_ids = [wi_new_id]

    def _materialize_work_item_run(
        self,
        db: TxConn,
        *,
        ws: str,
        work_item: Row,
        snapshot_msg_seq: int | None,
    ) -> str:
        from .model_connections import bind, resolve

        agent_id = str(work_item["assignee_agent"])
        ta_row = one(
            db,
            """SELECT ta.version, ta.handle, a.display_name
               FROM task_agents ta
               JOIN agents a ON a.id = ta.agent_id
               WHERE ta.task = %s AND ta.agent_id = %s""",
            (work_item["task"], agent_id),
        )
        version = int(ta_row["version"])
        derived_run = uid()
        now = time.time()
        raw_atts = work_item.get("attachment_ids")
        att_list = (
            list(raw_atts)
            if isinstance(raw_atts, list)
            else json.loads(str(raw_atts or "[]"))
        )
        wi_rubric = work_item.get("rubric")
        db.execute(
            """INSERT INTO runs (
                   id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                   rubric, has_rubric, requests_logged, trace_id, queued_at, attachment_ids,
                   agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                   parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                   work_item_id, snapshot_msg_seq, target_agents
               ) VALUES (
                   %s, %s, %s, %s, %s, %s, 'queued', %s, 'normal',
                   %s, %s, TRUE, %s, %s, %s,
                   %s, %s, %s, %s, %s,
                   NULL, %s, %s, %s, %s,
                   %s, %s, %s
               )""",
            (
                derived_run,
                work_item["task"],
                ws,
                work_item["initiating_user"],
                f"work:{work_item['id']}",
                str(work_item["prompt"]),
                work_item.get("reasoning_effort"),
                wi_rubric,
                wi_rubric is not None,
                run_trace_id(derived_run),
                now,
                jsonb(att_list),
                agent_id,
                version,
                work_item["initiating_user"],
                str(work_item["trigger_kind"]),
                work_item.get("created_by_agent"),
                int(work_item.get("hop_index") or 0),
                int(work_item.get("human_turn_epoch") or 0),
                str(work_item["batch_id"]),
                int(work_item["stage_index"]),
                str(work_item["id"]),
                snapshot_msg_seq,
                jsonb([agent_id]),
            ),
        )
        snap = work_item.get("bound_model_snapshot")
        if isinstance(snap, str) and snap:
            snap = json.loads(snap)
        if isinstance(snap, Mapping) and isinstance(snap.get("agent"), Mapping):
            self._apply_model_binding_snapshot(db, derived_run, agent_id, version, snap)
        else:
            setting = resolve(db, ws, self.cfg.default_model, agent_id)
            bind(db, derived_run, "agent", setting, agent=agent_id, version=version)
        db.execute(
            "UPDATE task_work_items SET run_id = %s, status = 'queued', snapshot_msg_seq = %s WHERE id = %s",
            (derived_run, snapshot_msg_seq, work_item["id"]),
        )
        record(
            db,
            derived_run,
            "queued",
            {
                "mode": str(work_item["trigger_kind"]),
                "batch_id": str(work_item["batch_id"]),
                "stage_index": int(work_item["stage_index"]),
                "work_item_id": str(work_item["id"]),
                "agent": str(ta_row["display_name"]),
                "agent_id": agent_id,
                "handle": str(ta_row["handle"]),
                "version": version,
                "hop_index": int(work_item.get("hop_index") or 0),
            },
        )
        return derived_run

    def publish_stage_plan(
        self,
        run: Row,
        stages: Sequence[Sequence[str]],
        *,
        fallback_reason: str | None = None,
    ) -> bool:
        """Persist planned stages for a `mode='stage_plan'` anchor Run, materializing Stage 0 only."""
        with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
            accepted, orig_lease_until = self._lock_and_check_lease(db, run)
            if not accepted or orig_lease_until is None:
                return False
            batch_id = str(run.get("batch_id") or run["id"])
            items = [
                dict(r)
                for r in db.execute(
                    """SELECT * FROM task_work_items
                       WHERE batch_id = %s AND status = 'planning'
                       ORDER BY ordinal ASC
                       FOR UPDATE""",
                    (batch_id,),
                ).fetchall()
            ]
            if not items:
                return False
            by_agent: dict[str, Row] = {str(it["assignee_agent"]): it for it in items}
            ordered_agents = [str(it["assignee_agent"]) for it in items]

            legacy_digest = self._resolve_legacy_search_digest(db)
            ver_rows = db.execute(
                """SELECT wi.assignee_agent AS id, v.system_tools, v.tools
                   FROM task_work_items wi
                   LEFT JOIN task_agents ta ON ta.task = wi.task AND ta.agent_id = wi.assignee_agent
                   JOIN versions v ON v.agent = wi.assignee_agent
                    AND v.version = COALESCE(
                        ta.version,
                        (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent = wi.assignee_agent)
                    )
                   WHERE wi.batch_id = %s AND wi.status = 'planning'""",
                (batch_id,),
            ).fetchall()
            can_mention_by_agent: dict[str, bool] = {}
            for vr in ver_rows:
                vr_sys_raw = vr["system_tools"]
                vr_sys = json.loads(vr_sys_raw) if isinstance(vr_sys_raw, str) else vr_sys_raw
                vr_tools_raw = vr["tools"] or []
                vr_tools = (
                    list(vr_tools_raw)
                    if isinstance(vr_tools_raw, list)
                    else json.loads(str(vr_tools_raw))
                )
                vr_norm_sys, _ = normalize_version_tools(
                    vr_sys, vr_tools, legacy_search_digest=legacy_digest
                )
                can_mention_by_agent[str(vr["id"])] = can_mention_peers_for_system_tools(
                    vr_norm_sys
                )

            clean_stages, is_valid = validate_stage_plan_stages(
                stages, ordered_agents, can_mention_by_agent
            )
            if not is_valid and fallback_reason is None:
                fallback_reason = "invalid_stage_plan_fallback"
            scheduled_agents = {aid for grp in clean_stages for aid in grp}
            omitted_agents = [aid for aid in ordered_agents if aid not in scheduled_agents]

            prev_stage_wi_ids: list[str] = []
            stage0_items: list[Row] = []
            for s_idx, grp in enumerate(clean_stages):
                cur_wi_ids: list[str] = []
                for ord_idx, aid in enumerate(grp):
                    wi = by_agent[aid]
                    cur_wi_ids.append(str(wi["id"]))
                    new_status = "queued" if s_idx == 0 else "pending"
                    db.execute(
                        """UPDATE task_work_items
                           SET stage_index = %s,
                               ordinal = %s,
                               depends_on = %s,
                               status = %s,
                               cancel_reason = NULL
                           WHERE id = %s""",
                        (s_idx, ord_idx, jsonb(prev_stage_wi_ids), new_status, wi["id"]),
                    )
                    wi["stage_index"] = s_idx
                    wi["ordinal"] = ord_idx
                    wi["depends_on"] = list(prev_stage_wi_ids)
                    wi["status"] = new_status
                    if s_idx == 0:
                        stage0_items.append(wi)
                prev_stage_wi_ids = cur_wi_ids

            omitted_stage_idx = len(clean_stages)
            for ord_idx, aid in enumerate(omitted_agents):
                omitted_wi = by_agent[aid]
                db.execute(
                    """UPDATE task_work_items
                       SET stage_index = %s,
                           ordinal = %s,
                           depends_on = '[]'::jsonb,
                           status = 'cancelled',
                           cancel_reason = 'delegated_to_lead'
                       WHERE id = %s""",
                    (omitted_stage_idx, ord_idx, omitted_wi["id"]),
                )

            for wi in stage0_items:
                self._materialize_work_item_run(
                    db,
                    ws=str(run["ws"]),
                    work_item=wi,
                    snapshot_msg_seq=(
                        int(wi["snapshot_msg_seq"])
                        if wi.get("snapshot_msg_seq") is not None
                        else None
                    ),
                )

            finish_now = time.time()
            winning_lease = str(run["lease"])
            trace_id_val = str(run.get("trace_id") or run_trace_id(str(run["id"])))
            r_span_id = str(run.get("root_span_id") or root_run_span_id(str(run["id"]), winning_lease))
            db.execute(
                """UPDATE runs
                   SET state = 'completed',
                       committed_lease = %s,
                       trace_id = COALESCE(trace_id, %s),
                       lease = NULL,
                       lease_until = NULL
                   WHERE id = %s AND lease = %s AND state = 'running'""",
                (winning_lease, trace_id_val, run["id"], winning_lease),
            )
            if _table_exists_in_current_schema(db, "trace_spans"):
                db.execute(
                    """UPDATE trace_spans
                       SET status = 'ok',
                           ended_at = %s,
                           duration_ms = GREATEST(0, ROUND((%s - started_at) * 1000)::integer),
                           attributes = attributes || %s
                       WHERE run = %s AND span_id = %s""",
                    (
                        finish_now,
                        finish_now,
                        jsonb(
                            {
                                "agentos.run.terminal_state": "completed",
                                "agentos.stage_plan.stages": clean_stages,
                                "agentos.stage_plan.fallback": fallback_reason,
                                **(
                                    {"agentos.stage_plan.delegated_agents": omitted_agents}
                                    if omitted_agents
                                    else {}
                                ),
                            }
                        ),
                        run["id"],
                        r_span_id,
                    ),
                )
            record(
                db,
                run["id"],
                "stage_plan_published",
                {
                    "batch_id": batch_id,
                    "stages": clean_stages,
                    **({"delegated_agents": omitted_agents} if omitted_agents else {}),
                    **({"fallback_reason": fallback_reason} if fallback_reason else {}),
                },
            )
            record(db, run["id"], "completed", {"mode": "stage_plan", "stages": clean_stages})
            self._recompute_task_status(db, str(run["task"]))
            if time.time() >= orig_lease_until:
                raise _ExpiredRunLeaseError
            return True
        return False

    @staticmethod
    def _lock_and_check_lease(db: TxConn, run: Row) -> tuple[bool, float | None]:
        """Lock parent task and run rows top-down, then verify lease and wall-clock post-lock."""
        task_id = run.get("task")
        if not task_id:
            t_lookup = db.execute(
                "SELECT task FROM runs WHERE id = %s", (run["id"],)
            ).fetchone()
            if t_lookup is None:
                return False, None
            task_id = str(t_lookup["task"])
        db.execute("SELECT id FROM tasks WHERE id = %s FOR UPDATE", (task_id,))
        locked = db.execute(
            "SELECT state, lease, lease_until FROM runs WHERE id = %s FOR UPDATE",
            (run["id"],),
        ).fetchone()
        actual_now = time.time()
        if (
            locked is None
            or locked["state"] != "running"
            or not run.get("lease")
            or locked["lease"] != run.get("lease")
            or locked["lease_until"] is None
            or float(locked["lease_until"]) <= actual_now
        ):
            return False, None
        # Each lease carries a fixed monotonic baseline. The maximum avoids
        # double debits on DB retry and excludes queue, suspension and crash gaps.
        if run.get("_attempt_start") is not None:
            elapsed = max(0.0, time.monotonic() - float(run["_attempt_start"]))
            db.execute(
                """UPDATE runs SET active_seconds = GREATEST(active_seconds, %s)
                   WHERE id = %s AND lease = %s""",
                (float(run["active_seconds"]) + elapsed, run["id"], run["lease"]),
            )
        return True, float(locked["lease_until"])

    @staticmethod
    def _holds_lease(db: TxConn, run: Row) -> bool:
        accepted, _ = Store._lock_and_check_lease(db, run)
        return accepted

    def renew(self, run: Row) -> bool:
        def _renew_step() -> bool:
            with self.connection(True) as db:
                accepted, lease_until = self._lock_and_check_lease(db, run)
                if not accepted or lease_until is None:
                    return False
                now = time.time()
                if lease_until <= now:
                    return False
                return (
                    db.execute(
                        """UPDATE runs
                           SET lease_until = %s
                           WHERE id = %s AND lease = %s AND state = 'running'""",
                        (now + 120.0, run["id"], run["lease"]),
                    ).rowcount
                    == 1
                )

        return run_with_db_retry(_renew_step)

    @staticmethod
    def _save_checkpoint(
        db: TxConn,
        run: Row,
        ref: Row,
        input_seq: int | None,
        interrupt_id: str | None,
        *,
        question_id: str | None = None,
        question_options: list[str] | None = None,
        pending_questions: list[Row] | None = None,
    ) -> None:
        eff_agent = run.get("agent_id")
        if not eff_agent:
            t_row = db.execute(
                "SELECT agent_id FROM tasks WHERE id = %s", (run["task"],)
            ).fetchone()
            eff_agent = str(t_row["agent_id"]) if t_row else "general"
        if input_seq is None:
            inputs = run["engine_inputs"]
            input_seq = inputs[-1]["seq"] if inputs else run["checkpoint_input_seq"]
        if input_seq is None:
            m_row = db.execute(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM messages WHERE task = %s",
                (run["task"],),
            ).fetchone()
            input_seq = int(m_row["s"]) if m_row else 0
        db.execute(
            """INSERT INTO thread_checkpoints (
                   task, agent_id, checkpoint_ref, interrupt_id, input_seq,
                   question_id, question_options, pending_questions
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (task, agent_id) DO UPDATE SET
                   checkpoint_ref = EXCLUDED.checkpoint_ref,
                   interrupt_id = EXCLUDED.interrupt_id,
                   input_seq = EXCLUDED.input_seq,
                   question_id = EXCLUDED.question_id,
                   question_options = EXCLUDED.question_options,
                   pending_questions = EXCLUDED.pending_questions""",
            (
                run["task"],
                str(eff_agent),
                jsonb(ref),
                interrupt_id,
                input_seq,
                question_id if interrupt_id is not None else None,
                jsonb(question_options) if (interrupt_id is not None and question_options is not None) else None,
                jsonb(pending_questions) if (interrupt_id is not None and pending_questions is not None) else None,
            ),
        )

    @staticmethod
    def _clear_consumed_mcp_interrupt(
        db: TxConn, task_id: str, run_id: str, *, agent_id: str | None = None
    ) -> None:
        answered_mcp = db.execute(
            """SELECT COALESCE(w.agent_id, r.agent_id) AS eff_agent
               FROM runs r
               JOIN mcp_waits w ON w.question = r.question_id AND w.task = %s
               WHERE r.id = %s
               LIMIT 1""",
            (task_id, run_id),
        ).fetchone()
        if answered_mcp is not None:
            eff_agent = agent_id or answered_mcp.get("eff_agent")
            if eff_agent:
                db.execute(
                    """DELETE FROM thread_checkpoints
                       WHERE task = %s AND agent_id = %s AND interrupt_id IS NOT NULL""",
                    (task_id, str(eff_agent)),
                )
            else:
                db.execute(
                    "DELETE FROM thread_checkpoints WHERE task = %s AND interrupt_id IS NOT NULL",
                    (task_id,),
                )

    def finish(
        self,
        run: Row,
        state: str,
        text: str,
        *,
        checkpoint_ref: Row | None = None,
        checkpoint_input_seq: int | None = None,
        interrupt_id: str | None = None,
        question_options: list[str] | None = None,
        partial_text: str | None = None,
        auth_server: str | None = None,
        pending_questions: list[Row] | None = None,
        failed_checkpoint_ref: Row | None = None,
        rubric_summary: Row | None = None,
        watchdog_summary: Mapping[str, Any] | None = None,
        delivered_input_seqs: Collection[int] | None = None,
        suppress_message: bool = False,
        staged_handoffs: Sequence[Mapping[str, Any]] | None = None,
        peer_calls: list[Row] | None = None,
        cancel_checkpoint: Row | None = None,
    ) -> None:
        clean_wd: dict[str, Any] | None = None
        if watchdog_summary is not None:
            scrubbed_wd = redact_value(dict(watchdog_summary))
            assert isinstance(scrubbed_wd, dict)
            clean_wd = scrubbed_wd

        def _finish_step() -> tuple[str | None, dict[str, Any] | None]:
            with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
                accepted, orig_lease_until = self._lock_and_check_lease(db, run)
                if not accepted or orig_lease_until is None:
                    return None, None
                locked_task = one(
                    db,
                    "SELECT id, thread_id, agent_id, human_turn_epoch FROM tasks WHERE id = %s",
                    (run["task"],),
                )
                eff_agent_id: str | None = (
                    str(run["agent_id"]) if run.get("agent_id") else None
                )
                cp_agent_id = eff_agent_id or str(locked_task["agent_id"])
                old_cp = db.execute(
                    "SELECT checkpoint_ref FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
                    (run["task"], cp_agent_id),
                ).fetchone()
                winning_lease = str(run["lease"])
                trace_id_val = str(run.get("trace_id") or run_trace_id(str(run["id"])))
                eff_wd = dict(clean_wd) if clean_wd is not None else None
                if eff_wd is not None and state == "waiting" and pending_questions:
                    first_pq = pending_questions[0]
                    if first_pq.get("kind") == "watchdog":
                        eff_wd["paused"] = True
                        eff_wd["outcome"] = "waiting"
                changed = db.execute(
                    """UPDATE runs
                       SET state = %s, active_since = NULL,
                           error_code = %s,
                           failed_checkpoint_ref = %s,
                           active_checkpoint_ref = NULL,
                           committed_lease = %s,
                           trace_id = COALESCE(trace_id, %s),
                           watchdog_summary = COALESCE(%s, watchdog_summary),
                           lease = NULL,
                           lease_until = NULL
                       WHERE id = %s AND lease = %s AND state = 'running'""",
                    (
                        state,
                        text if state == "failed" else None,
                        jsonb(failed_checkpoint_ref)
                        if (state == "failed" and failed_checkpoint_ref is not None)
                        else None,
                        winning_lease,
                        trace_id_val,
                        jsonb(eff_wd) if eff_wd is not None else None,
                        run["id"],
                        run["lease"],
                    ),
                ).rowcount
                if not changed:
                    return None, None

                finish_now = time.time()
                r_span_id = str(
                    run.get("root_span_id") or root_run_span_id(str(run["id"]), winning_lease)
                )
                root_status = (
                    "ok"
                    if state in ("completed", "awaiting_children")
                    else ("interrupted" if state == "waiting" else "error")
                )
                root_err = redact_text(text)[:240] if state == "failed" else None
                root_otlp: dict[str, Any] | None = None
                wd_root_attrs: dict[str, Any] = {}
                if eff_wd is not None:
                    wd_root_attrs = {
                        "agentos.watchdog.policy_version": eff_wd.get("policy_version"),
                        "agentos.watchdog.worker_mode": eff_wd.get("worker_mode"),
                        "agentos.watchdog.mode": eff_wd.get("mode"),
                        "agentos.watchdog.observed_count": eff_wd.get("observed_count"),
                        "agentos.watchdog.action_count": eff_wd.get("action_count"),
                        "agentos.watchdog.highest_action": eff_wd.get("highest_action"),
                        "agentos.watchdog.primary_reason": eff_wd.get("primary_reason"),
                        "agentos.watchdog.paused": eff_wd.get("paused"),
                    }
                if _table_exists_in_current_schema(db, "trace_spans"):
                    root_row = db.execute(
                        """UPDATE trace_spans
                           SET status = %s,
                               error_code = %s,
                               ended_at = %s,
                               duration_ms = GREATEST(0, ROUND((%s - started_at) * 1000)::integer),
                               attributes = attributes || %s
                           WHERE run = %s AND span_id = %s
                           RETURNING started_at, name, attributes""",
                        (
                            root_status,
                            root_err,
                            finish_now,
                            finish_now,
                            jsonb({"agentos.run.terminal_state": state, **wd_root_attrs}),
                            run["id"],
                            r_span_id,
                        ),
                    ).fetchone()
                    if root_row is not None:
                        root_otlp = {
                            "trace_id": trace_id_val,
                            "span_id": r_span_id,
                            "name": str(root_row["name"]),
                            "started_at": float(root_row["started_at"]),
                            "ended_at": finish_now,
                            "status": root_status,
                            "error_code": root_err,
                            "attributes": dict(root_row["attributes"])
                            if isinstance(root_row["attributes"], dict)
                            else {},
                        }
                    else:
                        ensure_table_partitions_on_conn(
                            db,
                            "trace_spans",
                            (finish_now,),
                            cache=self.db.provisioned_table_months["trace_spans"],
                        )
                        attempt_val = max(1, int(run.get("attempts") or 1))
                        root_name = f"invoke_agent {eff_agent_id or 'router'}"
                        root_attrs = {
                            "gen_ai.operation.name": "invoke_agent",
                            "gen_ai.agent.id": eff_agent_id,
                            "agentos.run.terminal_state": state,
                            **wd_root_attrs,
                        }
                        db.execute(
                            """INSERT INTO trace_spans (
                                   created, span_id, trace_id, parent_span_id, task, run, ws,
                                   attempt, lease, operation, stage, name, status, error_code,
                                   started_at, ended_at, duration_ms, has_payload, attributes
                               ) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s, 'invoke_agent', 'run', %s, %s, %s, %s, %s, 0, FALSE, %s)
                               ON CONFLICT (created, span_id) DO NOTHING""",
                            (
                                finish_now,
                                r_span_id,
                                trace_id_val,
                                run["task"],
                                run["id"],
                                run.get("ws") or "workspace",
                                attempt_val,
                                winning_lease,
                                root_name,
                                root_status,
                                root_err,
                                finish_now,
                                finish_now,
                                jsonb(root_attrs),
                            ),
                        )
                        root_otlp = {
                            "trace_id": trace_id_val,
                            "span_id": r_span_id,
                            "name": root_name,
                            "started_at": finish_now,
                            "ended_at": finish_now,
                            "status": root_status,
                            "error_code": root_err,
                            "attributes": root_attrs,
                        }

                if state == "waiting" and pending_questions:
                    first_w = pending_questions[0]
                    if (
                        first_w.get("kind") == "watchdog"
                        and _table_exists_in_current_schema(db, "trace_spans")
                    ):
                        wd_info = (
                            dict(first_w["watchdog"])
                            if isinstance(first_w.get("watchdog"), dict)
                            else {}
                        )
                        ensure_table_partitions_on_conn(
                            db,
                            "trace_spans",
                            (finish_now,),
                            cache=self.db.provisioned_table_months["trace_spans"],
                        )
                        pause_span_id = new_span_id()
                        pause_rsn = str(wd_info.get("reason") or "repeat_error")
                        db.execute(
                            """INSERT INTO trace_spans (
                                   created, span_id, trace_id, parent_span_id, task, run, ws,
                                   attempt, lease, operation, stage, name, status, error_code,
                                   started_at, ended_at, duration_ms, has_payload, attributes
                               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'watchdog', 'agent', %s, 'ok', NULL, %s, %s, 0, FALSE, %s)
                               ON CONFLICT (created, span_id) DO NOTHING""",
                            (
                                finish_now,
                                pause_span_id,
                                trace_id_val,
                                r_span_id,
                                run["task"],
                                run["id"],
                                run.get("ws") or "workspace",
                                max(1, int(run.get("attempts") or 1)),
                                winning_lease,
                                f"watchdog pause ({pause_rsn})",
                                finish_now,
                                finish_now,
                                jsonb(
                                    {
                                        "gen_ai.operation.name": "watchdog",
                                        "agentos.watchdog.policy_version": wd_info.get(
                                            "policy_version", "v1"
                                        ),
                                        "agentos.watchdog.worker_mode": (eff_wd or {}).get(
                                            "worker_mode", "enforce"
                                        ),
                                        "agentos.watchdog.mode": (eff_wd or {}).get(
                                            "mode", "enforce"
                                        ),
                                        "agentos.watchdog.decision_id": wd_info.get("decision_id"),
                                        "agentos.watchdog.episode_id": wd_info.get("episode_id"),
                                        "agentos.watchdog.disposition": "applied",
                                        "agentos.watchdog.action": "pause",
                                        "agentos.watchdog.outcome": "waiting",
                                        "agentos.watchdog.reason": pause_rsn,
                                        "agentos.watchdog.reasons": wd_info.get(
                                            "reasons", [pause_rsn]
                                        ),
                                        "agentos.watchdog.observed_value": wd_info.get(
                                            "observed_value"
                                        ),
                                        "agentos.watchdog.threshold": wd_info.get("threshold"),
                                        "agentos.watchdog.evidence_span_ids": wd_info.get(
                                            "evidence_span_ids", []
                                        ),
                                    }
                                ),
                            ),
                        )

                waiting_qid: str | None = None
                waiting_opts: list[str] | None = None
                waiting_pending: list[Row] | None = None
                if state == "waiting" or (peer_calls and pending_questions):
                    if pending_questions:
                        first = pending_questions[0]
                        waiting_qid = str(first["question_id"])
                        if first.get("options"):
                            waiting_opts = list(first["options"])
                        waiting_pending = [
                            {**dict(q), "agent_id": cp_agent_id} for q in pending_questions
                        ]
                    else:
                        waiting_qid = uid()
                        if question_options:
                            waiting_opts = list(question_options)
                        waiting_pending = [
                            {
                                "question_id": waiting_qid,
                                "interrupt_id": interrupt_id,
                                "text": text,
                                "options": question_options or [],
                                "mcp_server": auth_server,
                                "agent_id": cp_agent_id,
                            }
                        ]

                if state == "failed":
                    self._clear_consumed_mcp_interrupt(
                        db, str(run["task"]), str(run["id"]), agent_id=cp_agent_id
                    )
                    if text == "checkpoint_answer_missing":
                        db.execute(
                            """UPDATE thread_checkpoints
                               SET interrupt_id = NULL,
                                   question_id = NULL,
                                   question_options = NULL,
                                   pending_questions = NULL
                               WHERE task = %s AND agent_id = %s""",
                            (run["task"], cp_agent_id),
                        )

                eff_cp_input_seq = checkpoint_input_seq
                if state in ("completed", "waiting", "awaiting_children"):
                    delivered_set = (
                        {int(s) for s in delivered_input_seqs}
                        if delivered_input_seqs is not None
                        else {int(item["seq"]) for item in run.get("engine_inputs", ())}
                    )
                    if delivered_set:
                        target_sig = self._run_bindings_signature(db, str(run["id"]))
                        queued_cands = db.execute(
                            """SELECT r.id, r.author, r.reasoning_effort, r.agent_id,
                                      r.mode, r.batch_id, m.seq AS msg_seq
                               FROM runs r
                               JOIN messages m ON m.run = r.id AND m.role = 'user'
                               WHERE r.task = %s
                                 AND r.state = 'queued'
                                 AND r.question_id IS NULL
                                 AND r.resume_payload IS NULL
                                 AND r.id != %s
                               ORDER BY r.seq ASC
                               FOR UPDATE OF r""",
                            (run["task"], run["id"]),
                        ).fetchall()
                        for qcand in queued_cands:
                            qcid = str(qcand["id"])
                            qmseq = int(qcand["msg_seq"])
                            q_agent = str(qcand["agent_id"]) if qcand.get("agent_id") else None
                            if (
                                str(qcand.get("mode") or "normal") != "normal"
                                or qcand.get("batch_id") is not None
                                or (eff_agent_id is not None and q_agent != eff_agent_id)
                                or qmseq not in delivered_set
                                or str(qcand["author"]) != str(run["author"])
                                or qcand["reasoning_effort"] != run.get("reasoning_effort")
                                or self._run_bindings_signature(db, qcid) != target_sig
                            ):
                                break
                            db.execute(
                                "UPDATE runs SET state = 'included', included_in_run = %s WHERE id = %s",
                                (run["id"], qcid),
                            )
                            record(db, qcid, "included", {"active_run": str(run["id"])})
                        db.execute(
                            """UPDATE messages
                               SET consumed_by_run = COALESCE(consumed_by_run, %s)
                               WHERE task = %s AND role = 'user' AND seq = ANY(%s)""",
                            (run["id"], run["task"], sorted(delivered_set)),
                        )
                    elif state == "completed":
                        db.execute(
                            """UPDATE messages
                               SET consumed_by_run = COALESCE(consumed_by_run, %s)
                               WHERE task = %s
                                 AND role = 'user'
                                 AND (
                                     run = %s
                                     OR run IN (
                                         SELECT id FROM runs
                                         WHERE task = %s AND included_in_run = %s
                                     )
                                 )""",
                            (run["id"], run["task"], run["id"], run["task"], run["id"]),
                        )

                    # Compute per-Agent input_seq watermark when caller did not freeze checkpoint_input_seq.
                    # Separate answer consumption (messages.consumed_by_run) from public-context sync:
                    # never advance the public watermark past run.snapshot_msg_seq when stamped.
                    if checkpoint_input_seq is None:
                        prev_cp_seq = (
                            int(old_cp["input_seq"])
                            if old_cp and old_cp.get("input_seq") is not None
                            else 0
                        )
                        snap_seq = (
                            int(run["snapshot_msg_seq"])
                            if run.get("snapshot_msg_seq") is not None
                            else None
                        )
                        if snap_seq is not None:
                            max_seen = max(prev_cp_seq, snap_seq)
                        else:
                            max_seen = max(prev_cp_seq, max(delivered_set) if delivered_set else 0)
                        unconsumed_row = db.execute(
                            """SELECT MIN(m.seq) AS min_unconsumed
                               FROM messages m
                               JOIN runs r ON r.id = m.run
                               WHERE m.task = %s
                                 AND m.role = 'user'
                                 AND m.consumed_by_run IS NULL
                                 AND r.state IN ('queued', 'running')
                                 AND (r.agent_id = %s OR r.agent_id IS NULL)
                                 AND (%s::bigint IS NULL OR m.seq <= %s)""",
                            (run["task"], cp_agent_id, max_seen or None, max_seen or None),
                        ).fetchone()
                        if unconsumed_row is not None and unconsumed_row["min_unconsumed"] is not None:
                            contig_max = db.execute(
                                """SELECT COALESCE(MAX(seq), 0) AS max_seq
                                   FROM messages
                                   WHERE task = %s AND seq < %s""",
                                (run["task"], int(unconsumed_row["min_unconsumed"])),
                            ).fetchone()
                            eff_cp_input_seq = int(contig_max["max_seq"]) if contig_max else 0
                        elif max_seen > 0:
                            eff_cp_input_seq = max_seen
                        else:
                            max_cons = db.execute(
                                """SELECT MAX(seq) AS max_seq
                                   FROM messages
                                   WHERE task = %s AND role = 'user' AND consumed_by_run IS NOT NULL""",
                                (run["task"],),
                            ).fetchone()
                            if max_cons is not None and max_cons["max_seq"] is not None:
                                eff_cp_input_seq = int(max_cons["max_seq"])

                if checkpoint_ref is not None:
                    self._save_checkpoint(
                        db,
                        run,
                        checkpoint_ref,
                        eff_cp_input_seq,
                        interrupt_id,
                        question_id=waiting_qid,
                        question_options=waiting_opts,
                        pending_questions=waiting_pending,
                    )
                elif state == "completed":
                    db.execute(
                        """UPDATE thread_checkpoints
                           SET interrupt_id = NULL,
                               question_id = NULL,
                               question_options = NULL,
                               pending_questions = NULL
                           WHERE task = %s AND agent_id = %s AND interrupt_id IS NOT NULL""",
                        (run["task"], cp_agent_id),
                    )
                elif state == "failed" and failed_checkpoint_ref is not None:
                    has_cp = db.execute(
                        "SELECT 1 FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
                        (run["task"], cp_agent_id),
                    ).fetchone()
                    if has_cp is None:
                        self._save_checkpoint(
                            db, run, failed_checkpoint_ref, eff_cp_input_seq, None
                        )

                draft_seq: int | None = None
                if partial_text is not None:
                    draft_row = db.execute(
                        """INSERT INTO messages (
                               task, run, role, text, unverified, failure_error,
                               speaker_agent, visibility_scope
                           ) VALUES (%s, %s, 'assistant', %s, %s, %s, %s, 'public')
                           RETURNING seq""",
                        (
                            run["task"],
                            run["id"],
                            partial_text,
                            state == "failed",
                            text if state == "failed" else None,
                            eff_agent_id,
                        ),
                    ).fetchone()
                    assert draft_row is not None
                    draft_seq = int(draft_row["seq"])

                locked_epoch = int(locked_task.get("human_turn_epoch") or 0)
                run_epoch = int(run.get("human_turn_epoch") or 0)
                is_handoff_preempted = run_epoch < locked_epoch

                # Collect persisted unconsumed mention_agent handoffs across this execution chain
                # (same run takeover, ask_user/OAuth pause-resume, or rerun) plus any in-memory entries.
                resolved_handoffs: list[tuple[list[tuple[str, int, str]], str, str]] = []
                handoff_target_handles: list[str] = []
                consumed_handoff_effect_rows: list[tuple[str, str]] = []
                if state == "completed":
                    chain_ids = [
                        str(r["id"])
                        for r in db.execute(
                            "SELECT id FROM runs WHERE task = %s AND origin_run_id = %s",
                            (run["task"], run["origin_run_id"]),
                        )
                    ]
                    persisted_rows = db.execute(
                        """SELECT run, effect_key, result_json
                           FROM tool_effects
                           WHERE run = ANY(%s)
                             AND tool = 'mention_agent'
                             AND NOT COALESCE((result_json->>'dispatched')::boolean, FALSE)
                           ORDER BY created ASC
                           FOR UPDATE""",
                        (chain_ids,),
                    ).fetchall()
                    combined_handoffs: list[Mapping[str, Any]] = []
                    seen_effect_keys: set[str] = set()
                    for pr in persisted_rows:
                        ek = str(pr["effect_key"])
                        seen_effect_keys.add(ek)
                        consumed_handoff_effect_rows.append((str(pr["run"]), ek))
                        res_obj = pr["result_json"]
                        if isinstance(res_obj, Mapping):
                            combined_handoffs.append(res_obj)
                    for sh in staged_handoffs or ():
                        ek_mem = sh.get("_effect_key")
                        if ek_mem and str(ek_mem) in seen_effect_keys:
                            continue
                        combined_handoffs.append(sh)
                    if combined_handoffs and peer_waits.parent_stop_reason(self, db, run):
                        # Consume the effects, but never dispatch a cancelled parent's descendants.
                        combined_handoffs.clear()
                    for sh in combined_handoffs:
                        target_ids = [str(aid) for aid in (sh.get("agent_ids") or ())]
                        if not target_ids:
                            continue
                        sh_prompt = str(sh.get("prompt") or "")
                        sh_mode = str(sh.get("mode") or "sequential")
                        active_targets: list[tuple[str, int, str]] = []
                        skipped_ids: list[str] = []
                        for target_aid in target_ids:
                            ta_active = db.execute(
                                """SELECT version, handle FROM task_agents
                                   WHERE task = %s AND agent_id = %s AND active = TRUE""",
                                (run["task"], target_aid),
                            ).fetchone()
                            if ta_active is None:
                                skipped_ids.append(target_aid)
                                continue
                            active_targets.append(
                                (target_aid, int(ta_active["version"]), str(ta_active["handle"]))
                            )
                        if skipped_ids:
                            record(
                                db,
                                run["id"],
                                "handoff_targets_skipped",
                                {
                                    "reason": "agent_removed",
                                    "skipped_agent_ids": skipped_ids,
                                    "remaining_handles": [h for _, _, h in active_targets],
                                },
                            )
                        if not active_targets:
                            continue
                        resolved_handoffs.append((active_targets, sh_prompt, sh_mode))
                        if not is_handoff_preempted:
                            for _, _, h in active_targets:
                                if h not in handoff_target_handles:
                                    handoff_target_handles.append(h)

                # Step 4: Publish the Run's public assistant message FIRST (before advancing Stage k + 1)
                published = self._publish_outcome(
                    db,
                    run,
                    state,
                    text,
                    waiting_opts,
                    interrupt_id=interrupt_id,
                    auth_server=auth_server,
                    pending_questions=waiting_pending,
                    failed_checkpoint_ref=failed_checkpoint_ref,
                    draft_seq=draft_seq,
                    rubric_summary=rubric_summary,
                    preallocated_question_id=waiting_qid,
                    suppress_message=suppress_message,
                    handoff_targets=handoff_target_handles or None,
                    recompute_status=False,
                )
                if state == "waiting" or (peer_calls and pending_questions):
                    member = mcp_execution_member(run)
                    for q in published.get("pending_questions") or ():
                        if q.get("mcp_server") and q.get("question_id"):
                            db.execute(
                                """INSERT INTO mcp_waits (
                                       question, task, server, member, agent_id, run
                                   ) VALUES (%s, %s, %s, %s, %s, %s)
                                   ON CONFLICT (question) DO NOTHING""",
                                (
                                    q["question_id"],
                                    run["task"],
                                    q["mcp_server"],
                                    member,
                                    cp_agent_id,
                                    run["id"],
                                ),
                            )

                # Step 6: Work-item transition & all-Stage-<=k-complete Stage k+1 materialization
                wi_id = run.get("work_item_id")
                batch_id = run.get("batch_id")
                stage_idx = int(run.get("stage_index") or 0)
                if wi_id:
                    if state == "waiting":
                        db.execute(
                            "UPDATE task_work_items SET status = 'waiting' WHERE id = %s AND run_id = %s",
                            (wi_id, run["id"]),
                        )
                    elif state == "failed":
                        db.execute(
                            "UPDATE task_work_items SET status = 'failed' WHERE id = %s AND run_id = %s",
                            (wi_id, run["id"]),
                        )
                        if batch_id:
                            db.execute(
                                """UPDATE task_work_items
                                   SET status = 'cancelled', cancel_reason = 'dependency_failed'
                                   WHERE batch_id = %s AND stage_index > %s
                                     AND status IN ('planning', 'pending', 'queued')""",
                                (batch_id, stage_idx),
                            )
                    elif state == "completed":
                        updated_wi = db.execute(
                            """UPDATE task_work_items
                               SET status = 'completed'
                               WHERE id = %s AND run_id = %s""",
                            (wi_id, run["id"]),
                        ).rowcount
                        if updated_wi and batch_id:
                            if (
                                str(run.get("trigger_kind") or "direct") == "agent_handoff"
                                and run_epoch < locked_epoch
                            ):
                                db.execute(
                                    """UPDATE task_work_items
                                       SET status = 'cancelled', cancel_reason = 'preempted_by_user'
                                       WHERE batch_id = %s AND status IN ('planning', 'pending', 'queued')""",
                                    (batch_id,),
                                )
                            else:
                                incomplete_prev = db.execute(
                                    """SELECT 1 FROM task_work_items
                                       WHERE batch_id = %s
                                         AND stage_index <= %s
                                         AND status != 'completed'
                                         AND NOT (
                                             status = 'cancelled'
                                             AND cancel_reason = 'delegated_to_lead'
                                         )
                                       LIMIT 1""",
                                    (batch_id, stage_idx),
                                ).fetchone()
                                if incomplete_prev is None:
                                    next_stage_row = db.execute(
                                        """SELECT MIN(stage_index) AS next_stage
                                           FROM task_work_items
                                           WHERE batch_id = %s AND status = 'pending'""",
                                        (batch_id,),
                                    ).fetchone()
                                    if (
                                        next_stage_row is not None
                                        and next_stage_row["next_stage"] is not None
                                    ):
                                        next_stage = int(next_stage_row["next_stage"])
                                        anchor_row = db.execute(
                                            """SELECT MIN(snapshot_msg_seq) AS anchor_seq
                                               FROM task_work_items
                                               WHERE batch_id = %s AND stage_index = 0""",
                                            (batch_id,),
                                        ).fetchone()
                                        anchor_seq = (
                                            int(anchor_row["anchor_seq"])
                                            if anchor_row and anchor_row["anchor_seq"] is not None
                                            else int(run.get("snapshot_msg_seq") or 0)
                                        )
                                        snap_row = db.execute(
                                            """SELECT COALESCE(MAX(m.seq), %s) AS next_snap
                                               FROM messages m
                                               WHERE m.task = %s
                                                 AND COALESCE(m.visibility_scope, 'public') = 'public'
                                                 AND (
                                                     (m.role = 'assistant' AND COALESCE(m.kind, 'message') = 'message' AND NOT COALESCE(m.unverified, FALSE))
                                                     OR (m.role = 'user' AND m.seq <= %s)
                                                 )""",
                                            (anchor_seq, run["task"], anchor_seq),
                                        ).fetchone()
                                        next_snapshot_seq = (
                                            int(snap_row["next_snap"])
                                            if snap_row and snap_row["next_snap"] is not None
                                            else anchor_seq
                                        )
                                        next_items = [
                                            dict(r)
                                            for r in db.execute(
                                                """UPDATE task_work_items
                                                   SET status = 'queued',
                                                       snapshot_msg_seq = %s
                                                   WHERE batch_id = %s
                                                     AND stage_index = %s
                                                     AND status = 'pending'
                                                   RETURNING *""",
                                                (next_snapshot_seq, batch_id, next_stage),
                                            ).fetchall()
                                        ]
                                        next_items.sort(key=lambda item: int(item["ordinal"]))
                                        for nwi in next_items:
                                            self._materialize_work_item_run(
                                                db,
                                                ws=str(run["ws"]),
                                                work_item=nwi,
                                                snapshot_msg_seq=next_snapshot_seq,
                                            )

                # Step 7: Commit staged mention_agent handoffs (epoch-fenced, dense re-indexed active targets)
                if state == "completed" and consumed_handoff_effect_rows:
                    for eff_run_id, eff_key in consumed_handoff_effect_rows:
                        db.execute(
                            """UPDATE tool_effects
                               SET result_json = result_json || '{"dispatched": true}'::jsonb
                               WHERE run = %s AND effect_key = %s""",
                            (eff_run_id, eff_key),
                        )
                if state == "completed" and resolved_handoffs:
                    latest_pub_row = db.execute(
                        """SELECT COALESCE(MAX(seq), 0) AS s
                           FROM messages
                           WHERE task = %s
                             AND COALESCE(visibility_scope, 'public') = 'public'
                             AND (
                                 role = 'assistant'
                                 OR seq <= COALESCE(%s, 0)
                             )""",
                        (run["task"], run.get("snapshot_msg_seq")),
                    ).fetchone()
                    handoff_snap_seq = int(latest_pub_row["s"]) if latest_pub_row else 0
                    for active_targets, sh_prompt, sh_mode in resolved_handoffs:
                        handoff_batch_id = uid()
                        self._dispatch_peers(
                            db,
                            run,
                            active_targets,
                            sh_prompt,
                            sh_mode,
                            handoff_batch_id,
                            handoff_snap_seq,
                            is_handoff_preempted,
                        )

                if cancel_checkpoint:
                    db.execute(
                        "UPDATE runs SET cancel_checkpoint = %s WHERE id = %s",
                        (jsonb(cancel_checkpoint), run["id"]),
                    )
                if peer_calls and checkpoint_ref:
                    peer_waits.park(self, db, run, checkpoint_ref, peer_calls)
                elif state == "waiting" and batch_id:
                    reason = peer_waits.parent_stop_reason(self, db, run)
                    if reason:
                        peer_waits.stop_run(db, run["id"], reason)
                if peer_calls or (batch_id and state in ("completed", "failed", "waiting")):
                    peer_waits.settle(self, db, run["task"])

                # Step 8 & 9: Recompute aggregate tasks.status and promote deferred Channel events
                self._recompute_task_status(db, str(run["task"]))
                if state in ("completed", "failed"):
                    self.promote_next_deferred_channel_event(db, str(run["task"]))

                thread_id_val = run.get("thread_id") or str(locked_task["thread_id"])
                obsolete_tid: str | None = None
                if thread_id_val:
                    if (
                        state == "completed"
                        and checkpoint_ref is not None
                        and old_cp is not None
                        and isinstance(old_cp["checkpoint_ref"], dict)
                    ):
                        old_lease = str(old_cp["checkpoint_ref"].get("lease") or "")
                        new_lease = str(checkpoint_ref.get("lease") or "")
                        old_branch = str(
                            old_cp["checkpoint_ref"].get("branch_thread_id")
                            or f"{thread_id_val}:{old_lease}"
                        )
                        if old_lease and old_lease != new_lease:
                            still_referenced = db.execute(
                                """SELECT 1 FROM runs
                                   WHERE task = %s
                                     AND failed_checkpoint_ref->>'lease' = %s
                                   LIMIT 1""",
                                (run["task"], old_lease),
                            ).fetchone()
                            if still_referenced is None:
                                obsolete_tid = old_branch
                    elif state == "failed" and failed_checkpoint_ref is None and run.get("lease"):
                        failed_lease = str(run["lease"])
                        self._prune_lease_branch_if_unreferenced(
                            db,
                            str(run["task"]),
                            str(thread_id_val),
                            failed_lease,
                            agent_id=eff_agent_id,
                        )
                if root_otlp is not None:
                    root_otlp["thread_id"] = str(thread_id_val or "")
                    root_otlp["agent_id"] = eff_agent_id
                    root_otlp["agent_name"] = run.get("agent_name")
                    root_otlp["handle"] = run.get("agent_handle")
                if time.time() >= orig_lease_until:
                    raise _ExpiredRunLeaseError
                return obsolete_tid, root_otlp
            return None, None

        obsolete_branch, finalized_root = run_with_db_retry(_finish_step)
        if obsolete_branch:
            self.prune_checkpoint_branch(obsolete_branch)
        if finalized_root is not None:
            emit_otlp_span(
                trace_id=str(finalized_root["trace_id"]),
                span_id=str(finalized_root["span_id"]),
                parent_span_id=None,
                name=str(finalized_root["name"]),
                started_at=float(finalized_root["started_at"]),
                ended_at=float(finalized_root["ended_at"]),
                status=str(finalized_root["status"]),
                error_code=finalized_root["error_code"],
                attributes=finalized_root["attributes"],
            )
            emit_otlp_log(
                event_name=f"agentos.run.{state}",
                severity="ERROR" if state == "failed" else "INFO",
                body={"run": str(run["id"]), "state": state, "error": finalized_root["error_code"]},
                attributes={"gen_ai.operation.name": "invoke_agent", "agentos.task": str(run["task"])},
                trace_id=str(finalized_root["trace_id"]),
                span_id=str(finalized_root["span_id"]),
                timestamp=float(finalized_root["ended_at"]),
            )
            self.notify_live_trace(
                {
                    "kind": "run_end",
                    "ws": str(run.get("ws") or "workspace"),
                    "task": str(run["task"]),
                    "thread_id": str(finalized_root.get("thread_id") or run.get("thread_id") or ""),
                    "run": str(run["id"]),
                    "agent_id": finalized_root.get("agent_id"),
                    "agent_name": finalized_root.get("agent_name"),
                    "handle": finalized_root.get("handle"),
                    "trace_id": str(finalized_root["trace_id"]),
                    "attempt": max(1, int(run.get("attempts") or 1)),
                    "lease": str(run.get("lease") or ""),
                    "span_id": str(finalized_root["span_id"]),
                    "status": str(finalized_root["status"]),
                    "state": state,
                    "ts": float(finalized_root["ended_at"]),
                }
            )

    @staticmethod
    def _lease_is_referenced(db: TxConn, task_id: str, lease_id: str) -> bool:
        cp_ref = db.execute(
            """SELECT 1 FROM thread_checkpoints
               WHERE task = %s AND checkpoint_ref->>'lease' = %s""",
            (task_id, lease_id),
        ).fetchone()
        if cp_ref is not None:
            return True
        run_ref = db.execute(
            """SELECT 1 FROM runs
               WHERE task = %s
                 AND (failed_checkpoint_ref->>'lease' = %s OR active_checkpoint_ref->>'lease' = %s)
               LIMIT 1""",
            (task_id, lease_id, lease_id),
        ).fetchone()
        if run_ref is not None:
            return True
        return (
            db.execute(
                """SELECT 1 FROM peer_barriers b JOIN runs r ON r.id = b.run
               LEFT JOIN runs s ON s.id = b.successor
               WHERE b.task = %s AND (b.status = 'open'
                    OR (b.status = 'sealed' AND s.state IN ('queued','running')))
                 AND (b.checkpoint_ref->>'lease' = %s OR r.cancel_checkpoint->>'lease' = %s)
               LIMIT 1""",
                (task_id, lease_id, lease_id),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _prune_lease_branch_if_unreferenced(
        db: TxConn,
        task_id: str,
        thread_id: str,
        lease_id: str,
        *,
        agent_id: str | None = None,
    ) -> None:
        if Store._lease_is_referenced(db, task_id, lease_id):
            return
        if not _table_exists_in_current_schema(db, "checkpoints"):
            return
        branches = [f"{thread_id}:{lease_id}"]
        if agent_id:
            branches.append(f"{thread_id}:{agent_id}:{lease_id}")
        for branch_tid in branches:
            db.execute("DELETE FROM checkpoint_writes WHERE thread_id = %s", (branch_tid,))
            db.execute("DELETE FROM checkpoint_blobs WHERE thread_id = %s", (branch_tid,))
            db.execute("DELETE FROM checkpoints WHERE thread_id = %s", (branch_tid,))

    def prune_checkpoint_branch(self, branch_thread_id: str) -> None:
        with self.connection(True) as db:
            if not _table_exists_in_current_schema(db, "checkpoints"):
                return
            db.execute("DELETE FROM checkpoint_writes WHERE thread_id = %s", (branch_thread_id,))
            db.execute("DELETE FROM checkpoint_blobs WHERE thread_id = %s", (branch_thread_id,))
            db.execute("DELETE FROM checkpoints WHERE thread_id = %s", (branch_thread_id,))

    @staticmethod
    def _publish_outcome(
        db: TxConn,
        run: Row,
        state: str,
        text: str,
        question_options: list[str] | None = None,
        *,
        interrupt_id: str | None = None,
        auth_server: str | None = None,
        pending_questions: list[Row] | None = None,
        failed_checkpoint_ref: Row | None = None,
        draft_seq: int | None = None,
        rubric_summary: Row | None = None,
        preallocated_question_id: str | None = None,
        suppress_message: bool = False,
        handoff_targets: Sequence[str] | None = None,
        recompute_status: bool = True,
    ) -> Row:
        event: Row = {"error": text} if state == "failed" else {}
        if state == "failed":
            if failed_checkpoint_ref is not None:
                event["failed_checkpoint_ref"] = failed_checkpoint_ref
            if draft_seq is not None:
                event["unverified"] = True
                event["draft_message_seq"] = draft_seq
        if rubric_summary:
            event.update(rubric_summary)
        if state == "waiting" or (state == "awaiting_children" and pending_questions):
            if pending_questions:
                first = pending_questions[0]
                event["question_id"] = first["question_id"]
                if first.get("options"):
                    event["question_options"] = first["options"]
                if first.get("kind") == "watchdog":
                    event["reason"] = "watchdog_pause"
                    if isinstance(first.get("watchdog"), dict):
                        event["watchdog"] = first["watchdog"]
                event["pending_questions"] = pending_questions
            else:
                qid = preallocated_question_id or uid()
                event["question_id"] = qid
                if question_options:
                    event["question_options"] = question_options
                event["pending_questions"] = [
                    {
                        "question_id": qid,
                        "interrupt_id": interrupt_id,
                        "text": text,
                        "options": question_options or [],
                        "mcp_server": auth_server,
                        "agent_id": run.get("agent_id"),
                    }
                ]
        record(db, run["id"], state, event)
        if not suppress_message:
            is_completed_unverified = bool(state == "completed" and event.get("unverified"))
            msg_row = db.execute(
                """INSERT INTO messages (
                       task, run, role, text, unverified, rubric_result,
                       speaker_agent, visibility_scope, handoff_targets
                   ) VALUES (%s, %s, 'assistant', %s, %s, %s, %s, 'public', %s)
                   RETURNING seq""",
                (
                    run["task"],
                    run["id"],
                    text,
                    is_completed_unverified,
                    jsonb(event.get("rubric_result"))
                    if is_completed_unverified and event.get("rubric_result") is not None
                    else None,
                    run.get("agent_id"),
                    jsonb(list(handoff_targets)) if handoff_targets else None,
                ),
            ).fetchone()
            assert msg_row is not None
            if is_completed_unverified:
                db.execute(
                    """UPDATE run_events
                       SET data = data || jsonb_build_object('unverified_message_seq', %s)
                       WHERE run = %s AND kind = 'completed'""",
                    (msg_row["seq"], run["id"]),
                )
        if recompute_status:
            Store._recompute_task_status(db, str(run["task"]))
        return event

    def task_completed_tool_calls(self, task_id: str) -> set[tuple[str, str]]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT DISTINCT c.model_turn, c.call_id
                   FROM tool_calls c
                   JOIN runs r ON r.id = c.run
                   WHERE r.task = %s
                     AND NOT c.framework
                     AND c.status = 'completed'
                     AND c.model_turn IS NOT NULL
                     AND c.call_id IS NOT NULL""",
                (task_id,),
            ).fetchall()
        return {(str(r["model_turn"]), str(r["call_id"])) for r in rows}

    @staticmethod
    def _tool_snapshot_names(
        db: TxConn,
        run_id: str,
        tool_id: str,
        *,
        framework: bool = False,
    ) -> tuple[str | None, str | None]:
        if framework:
            return None, None
        row = db.execute(
            """SELECT s.name AS server_name, mt.name AS remote_name
               FROM runs r
               JOIN mcp_tools mt ON mt.id = %s
               JOIN mcp_servers s ON s.id = mt.server AND s.ws = r.ws
               WHERE r.id = %s""",
            (tool_id, run_id),
        ).fetchone()
        if row is None:
            return None, None
        return str(row["server_name"]), str(row["remote_name"])

    def task_business_receipts(self, task_id: str) -> list[Row]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.seq, c.run, COALESCE(c.remote_name, mt.name, c.name) AS tool,
                          c.name AS tool_id, c.status, c.args, c.result
                   FROM tool_calls c
                   JOIN runs r ON r.id = c.run
                   LEFT JOIN mcp_tools mt ON mt.id = c.name
                   WHERE r.task = %s AND NOT c.framework AND c.status != 'superseded'
                   ORDER BY c.seq""",
                (task_id,),
            ).fetchall()
            return [
                {
                    "seq": r["seq"],
                    "run": r["run"],
                    "tool": r["tool"],
                    "tool_id": r["tool_id"],
                    "status": r["status"],
                    "args": r["args"],
                    "result": r["result"],
                }
                for r in rows
            ]

    @staticmethod
    def _rerun_blocked_by_writes(
        db: TxConn,
        task_id: str,
        latest_run_id: str,
        failed_err: str | None,
        failed_checkpoint_ref: Any = None,
        *,
        agent_id: str | None = None,
    ) -> bool:
        from .pending_writes import has_uncertain_writes

        if (
            failed_err in {"tool_outcome_unknown", "write_replay_ambiguous"}
            or has_uncertain_writes(db, task_id, agent_id=agent_id)
        ):
            return True
        completed_write = db.execute(
            "SELECT 1 FROM pending_tool_writes WHERE task = %s AND run IN (SELECT id FROM runs WHERE origin_run_id = (SELECT origin_run_id FROM runs WHERE id = %s)) AND state = 'completed' LIMIT 1",
            (task_id, latest_run_id),
        ).fetchone()
        if completed_write is None:
            return False
        if failed_checkpoint_ref is not None:
            return False
        failed_cp = db.execute(
            """SELECT data->'failed_checkpoint_ref' AS ref
               FROM run_events
               WHERE run = %s AND kind = 'failed'
               ORDER BY seq DESC LIMIT 1""",
            (latest_run_id,),
        ).fetchone()
        return failed_cp is None or failed_cp["ref"] is None

    def rerun(
        self,
        user: Row,
        task_id: str,
        request_id: str,
        *,
        agent_id: str | None = None,
    ) -> Row:
        from .model_connections import bind, resolve

        with self.connection(True) as db:
            db.execute(
                "SELECT pg_advisory_xact_lock("
                "hashtext('agentos_request_id'), hashtext(%s || ':' || %s || ':' || %s))",
                (str(user["ws"]), str(user["id"]), request_id),
            )
            fingerprint = peer_waits.fingerprint(["rerun", task_id, agent_id])
            receipt = peer_waits.replay(self, db, user, request_id, fingerprint)
            if receipt is not None:
                return receipt
            existing = db.execute(
                """SELECT task, input, mode, agent_id, resumed_from_run,
                          question_id, resume_payload, answered_interrupt_id
                   FROM runs
                   WHERE ws = %s AND author = %s AND request_id = %s""",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if existing is not None:
                is_rerun_record = existing["mode"] == "rerun" or (
                    existing["resumed_from_run"] is not None
                    and existing["question_id"] is None
                    and existing["resume_payload"] is None
                    and existing["answered_interrupt_id"] is None
                )
                if (
                    existing["task"] != task_id
                    or not is_rerun_record
                    or (agent_id is not None and existing["agent_id"] != agent_id)
                ):
                    raise Problem(409, "request_conflict")
                existing_task = one(db, "SELECT * FROM tasks WHERE id = %s", (task_id,))
                if not self._can_access_task_row(
                    db,
                    user,
                    str(existing_task["id"]),
                    str(existing_task["ws"]),
                    str(existing_task["owner"]),
                ):
                    raise Problem(404, "not_found")
                return existing_task

            task = one(
                db,
                "SELECT * FROM tasks WHERE id = %s AND ws = %s FOR UPDATE",
                (task_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")

            unrecovered_failed = [
                dict(r)
                for r in db.execute(
                    """SELECT *
                       FROM (
                           SELECT DISTINCT ON (COALESCE(agent_id, '__router__')) *
                           FROM runs
                           WHERE task = %s AND state NOT IN ('cancelled', 'included', 'continued')
                           ORDER BY COALESCE(agent_id, '__router__'), seq DESC
                       ) latest_per_actor
                       WHERE state = 'failed'
                         AND (
                             agent_id IS NOT NULL
                             OR mode = 'stage_plan'
                             OR EXISTS (
                                 SELECT 1 FROM pending_routes p
                                 WHERE p.run = latest_per_actor.id
                                    OR (p.task = %s AND p.route_scope = 'task_assign')
                             )
                         )
                       ORDER BY seq DESC""",
                    (task_id, task_id),
                ).fetchall()
            ]
            if not unrecovered_failed:
                raise Problem(409, "task_not_failed")
            if agent_id is not None:
                latest = next(
                    (r for r in unrecovered_failed if r.get("agent_id") == agent_id),
                    None,
                )
                if latest is None:
                    raise Problem(409, "task_not_failed")
            else:
                if len(unrecovered_failed) > 1:
                    raise Problem(409, "ambiguous_failed_agent")
                latest = unrecovered_failed[0]

            db.execute("SELECT id FROM runs WHERE id = %s FOR UPDATE", (latest["id"],))
            target_agent_id: str | None = (
                str(latest["agent_id"]) if latest.get("agent_id") else None
            )
            target_version: int | None = (
                int(latest["version"]) if latest.get("version") is not None else None
            )
            now = time.time()
            if target_agent_id:
                db.execute(
                    """UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s
                       WHERE task = %s AND state = 'pending'
                         AND (run = %s OR call_key LIKE %s)""",
                    (now, task_id, latest["id"], f"{target_agent_id}:%"),
                )
            else:
                db.execute(
                    "UPDATE pending_tool_writes SET state = 'uncertain', updated_at = %s WHERE task = %s AND state = 'pending'",
                    (now, task_id),
                )
            failed_err = latest.get("error_code")
            if failed_err is None:
                failed_err_row = db.execute(
                    """SELECT data->>'error' AS err
                       FROM run_events
                       WHERE run = %s AND kind = 'failed'
                       ORDER BY seq DESC LIMIT 1""",
                    (latest["id"],),
                ).fetchone()
                failed_err = failed_err_row["err"] if failed_err_row else None
            if self._is_retired_pr_approval(db, str(latest["id"]), failed_err):
                raise Problem(409, "retired_pr_approval")
            if self._rerun_blocked_by_writes(
                db,
                task_id,
                str(latest["id"]),
                failed_err,
                latest.get("failed_checkpoint_ref"),
                agent_id=target_agent_id,
            ):
                raise Problem(409, "rerun_write_outcome_unknown")

            new_run = uid()
            latest_has_rubric = bool(latest.get("has_rubric"))
            latest_rubric = latest.get("rubric")
            wi_id = latest.get("work_item_id")
            is_stage_plan_rerun = str(latest.get("mode") or "") == "stage_plan"
            pending_route_row = (
                db.execute(
                    """SELECT run, task, candidates, route_scope, message_seq
                       FROM pending_routes
                       WHERE run = %s OR (task = %s AND route_scope = 'task_assign')
                       ORDER BY (run = %s) DESC
                       LIMIT 1""",
                    (latest["id"], task_id, latest["id"]),
                ).fetchone()
                if target_agent_id is None and not is_stage_plan_rerun
                else None
            )
            batch_id = (
                (latest.get("batch_id") or latest["id"])
                if is_stage_plan_rerun
                else latest.get("batch_id")
            )
            stage_idx = int(latest.get("stage_index") or 0)
            # A waited failure is an immutable result of its original batch.
            # A manual retry has no dependencies and cannot reopen that barrier.
            if (
                wi_id
                and db.execute(
                    "SELECT 1 FROM peer_batches WHERE batch_id = %s", (batch_id,)
                ).fetchone()
            ):
                batch_id, original, wi_id, stage_idx = uid(), wi_id, uid(), 0
                db.execute(
                    """INSERT INTO task_work_items (
                           id, task, batch_id, stage_index, ordinal, assignee_agent,
                           bound_model_snapshot, status, trigger_kind, prompt, attachment_ids,
                           reasoning_effort, rubric, initiating_user, created_by_agent, hop_index,
                           human_turn_epoch, snapshot_msg_seq, created)
                       SELECT %s, task, %s, 0, 0, assignee_agent, bound_model_snapshot, 'queued',
                              trigger_kind, prompt, attachment_ids, reasoning_effort, rubric,
                              initiating_user, created_by_agent, hop_index, human_turn_epoch,
                              snapshot_msg_seq, %s
                       FROM task_work_items WHERE id = %s""",
                    (wi_id, batch_id, time.time(), original),
                )
            new_mode = (
                "stage_plan"
                if is_stage_plan_rerun
                else ("normal" if pending_route_row is not None else "rerun")
            )
            rerun_snapshot_seq = latest.get("snapshot_msg_seq")
            if (
                rerun_snapshot_seq is None
                and pending_route_row is not None
                and pending_route_row.get("message_seq") is not None
            ):
                rerun_snapshot_seq = int(pending_route_row["message_seq"])
            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort,
                       mode, rubric, has_rubric, resumed_from_run, requests_logged,
                       trace_id, queued_at, attachment_ids,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq, target_agents
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s,
                       %s, %s, %s, %s, TRUE,
                       %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s, %s
                   )""",
                (
                    new_run,
                    task_id,
                    user["ws"],
                    user["id"],
                    request_id,
                    latest["input"],
                    latest["reasoning_effort"],
                    new_mode,
                    latest_rubric,
                    latest_has_rubric,
                    latest["id"],
                    run_trace_id(new_run),
                    now,
                    jsonb(latest.get("attachment_ids") or []),
                    target_agent_id,
                    target_version,
                    str(latest.get("initiating_user") or user["id"]),
                    str(latest.get("trigger_kind") or "direct"),
                    latest.get("triggered_by_agent"),
                    latest.get("parent_run"),
                    int(latest.get("hop_index") or 0),
                    int(latest.get("human_turn_epoch") or task.get("human_turn_epoch") or 0),
                    batch_id,
                    stage_idx,
                    wi_id,
                    rerun_snapshot_seq,
                    jsonb(latest["target_agents"])
                    if latest.get("target_agents") is not None
                    else None,
                ),
            )
            if is_stage_plan_rerun and batch_id:
                db.execute(
                    """UPDATE task_work_items
                       SET status = 'planning', cancel_reason = NULL
                       WHERE batch_id = %s
                         AND status = 'cancelled'
                         AND cancel_reason = 'stage_plan_failed'""",
                    (batch_id,),
                )
            elif wi_id:
                db.execute(
                    "UPDATE task_work_items SET run_id = %s, status = 'queued' WHERE id = %s",
                    (new_run, wi_id),
                )
                if batch_id:
                    other_failed = db.execute(
                        """SELECT 1 FROM task_work_items
                           WHERE batch_id = %s AND stage_index <= %s AND status = 'failed'
                           LIMIT 1""",
                        (batch_id, stage_idx),
                    ).fetchone()
                    if other_failed is None:
                        db.execute(
                            """UPDATE task_work_items
                               SET status = 'pending', cancel_reason = NULL
                               WHERE batch_id = %s
                                 AND stage_index > %s
                                 AND status = 'cancelled'
                                 AND cancel_reason = 'dependency_failed'""",
                            (batch_id, stage_idx),
                        )
            if (
                pending_route_row is not None
                and str(pending_route_row["route_scope"]) == "thread_turn"
            ):
                db.execute(
                    "UPDATE pending_routes SET run = %s WHERE run = %s",
                    (new_run, pending_route_row["run"]),
                )
            is_router_rerun = is_stage_plan_rerun or pending_route_row is not None
            stage = "router" if is_router_rerun else "agent"
            eff_agent = None if is_router_rerun else (target_agent_id or str(task["agent_id"]))
            eff_ver = (
                target_version
                if target_version is not None
                else int(task["version"])
            )
            setting = resolve(db, user["ws"], self.cfg.default_model, eff_agent)
            bind(
                db,
                new_run,
                stage,
                setting,
                agent=eff_agent,
            )
            display_name = (
                str(
                    one(db, "SELECT display_name FROM agents WHERE id = %s", (eff_agent,))[
                        "display_name"
                    ]
                )
                if eff_agent is not None
                else "Router"
            )
            record(
                db,
                new_run,
                "queued",
                {
                    "mode": new_mode,
                    "resumed_from_run": latest["id"],
                    "agent": display_name,
                    "agent_id": eff_agent,
                    "version": eff_ver if eff_agent is not None else None,
                    **({"rubric": latest_rubric} if latest_has_rubric else {}),
                },
            )
            self._recompute_task_status(db, task_id)
            return one(db, "SELECT * FROM tasks WHERE id = %s", (task_id,))

    def update_watchdog_summary(self, run: Row, summary: Mapping[str, Any]) -> bool:
        """Persist redacted `runs.watchdog_summary` fenced strictly by active lease ownership."""
        scrubbed = redact_value(dict(summary))
        assert isinstance(scrubbed, dict)

        def _step() -> bool:
            with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
                accepted, orig_lease_until = self._lock_and_check_lease(db, run)
                if not accepted or orig_lease_until is None:
                    return False
                changed = db.execute(
                    """UPDATE runs
                       SET watchdog_summary = %s
                       WHERE id = %s AND lease = %s AND state = 'running'""",
                    (jsonb(scrubbed), run["id"], run["lease"]),
                ).rowcount
                if not changed:
                    return False
                if _table_exists_in_current_schema(db, "trace_spans"):
                    r_span_id = str(
                        run.get("root_span_id")
                        or root_run_span_id(str(run["id"]), str(run["lease"]))
                    )
                    db.execute(
                        """UPDATE trace_spans
                           SET attributes = attributes || %s
                           WHERE run = %s AND span_id = %s""",
                        (
                            jsonb(
                                {
                                    "agentos.watchdog.policy_version": scrubbed.get("policy_version"),
                                    "agentos.watchdog.worker_mode": scrubbed.get("worker_mode"),
                                    "agentos.watchdog.mode": scrubbed.get("mode"),
                                }
                            ),
                            run["id"],
                            r_span_id,
                        ),
                    )
                if time.time() >= orig_lease_until:
                    raise _ExpiredRunLeaseError
                return True
            return False

        return run_with_db_retry(_step)

    def record_trace_span(
        self,
        run: Row,
        *,
        span_id: str,
        parent_span_id: str | None,
        operation: str,
        stage: str,
        name: str,
        status: str,
        started_at: float,
        ended_at: float | None = None,
        duration_ms: int | None = None,
        error_code: str | None = None,
        attributes: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> bool:
        """Persist a redacted GenAI trace span (and optional short-TTL payload) fenced by active lease."""
        run_id = str(run["id"])
        task_id = str(run["task"])
        ws_id = str(run.get("ws") or "workspace")
        attempt_num = max(1, int(run.get("attempts") or 1))
        lease_id = str(run.get("lease") or "unleased")
        trace_id = str(run.get("trace_id") or run_trace_id(run_id))

        clean_name = redact_text(name)[:240]
        clean_err = redact_text(error_code)[:240] if error_code else None
        clean_attrs = redact_value(dict(attributes or {}))
        assert isinstance(clean_attrs, dict)

        has_payload = payload is not None and any(
            payload.get(k) is not None
            for k in ("input_delta", "reasoning_content", "content", "tool_args", "tool_result")
        )
        prior_msg_cnt = 0
        in_delta_val: Any = None
        reasoning_val: str | None = None
        content_val: str | None = None
        t_args_val: Any = None
        t_res_val: Any = None
        truncated_flag = False
        if has_payload and payload is not None:
            prior_msg_cnt = max(0, int(payload.get("prior_message_count") or 0))
            truncated_flag = bool(payload.get("truncated", False))
            if payload.get("input_delta") is not None:
                in_delta_val, t1 = truncate_redacted_json(payload["input_delta"])
                truncated_flag = truncated_flag or t1
            if payload.get("reasoning_content") is not None:
                reasoning_val, t2 = truncate_redacted_text(str(payload["reasoning_content"]))
                truncated_flag = truncated_flag or t2
            if payload.get("content") is not None:
                content_val, t3 = truncate_redacted_text(str(payload["content"]))
                truncated_flag = truncated_flag or t3
            if payload.get("tool_args") is not None:
                t_args_val, t4 = truncate_redacted_json(payload["tool_args"])
                truncated_flag = truncated_flag or t4
            if payload.get("tool_result") is not None:
                t_res_val, t5 = truncate_redacted_json(payload["tool_result"])
                truncated_flag = truncated_flag or t5

        end_ts = ended_at if ended_at is not None else time.time()
        dur_ms = (
            duration_ms
            if duration_ms is not None
            else max(0, round((end_ts - started_at) * 1000))
        )

        def _write_span() -> str:
            with self.connection(True) as db:
                if not _table_exists_in_current_schema(db, "trace_spans"):
                    return "superseded"
                accepted, lease_until = self._lock_and_check_lease(db, run)
                eff_status = (
                    status
                    if (accepted and lease_until is not None and time.time() < lease_until)
                    else "superseded"
                )
                ensure_table_partitions_on_conn(
                    db,
                    "trace_spans",
                    (started_at,),
                    cache=self.db.provisioned_table_months["trace_spans"],
                )
                db.execute(
                    """INSERT INTO trace_spans (
                           created, span_id, trace_id, parent_span_id, task, run, ws,
                           attempt, lease, operation, stage, name, status, error_code,
                           started_at, ended_at, duration_ms, has_payload, attributes
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (created, span_id) DO UPDATE SET
                           status = EXCLUDED.status,
                           error_code = EXCLUDED.error_code,
                           ended_at = EXCLUDED.ended_at,
                           duration_ms = EXCLUDED.duration_ms,
                           has_payload = EXCLUDED.has_payload,
                           attributes = EXCLUDED.attributes""",
                    (
                        started_at,
                        span_id,
                        trace_id,
                        parent_span_id,
                        task_id,
                        run_id,
                        ws_id,
                        attempt_num,
                        lease_id,
                        operation,
                        stage,
                        clean_name,
                        eff_status,
                        clean_err,
                        started_at,
                        end_ts,
                        dur_ms,
                        has_payload,
                        jsonb(clean_attrs),
                    ),
                )
                if has_payload:
                    ensure_table_partitions_on_conn(
                        db,
                        "trace_payloads",
                        (started_at,),
                        cache=self.db.provisioned_table_months["trace_payloads"],
                    )
                    db.execute(
                        """INSERT INTO trace_payloads (
                               created, span_id, run, attempt, lease, prior_message_count,
                               input_delta, reasoning_content, content, tool_args, tool_result, truncated
                           ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (created, span_id) DO UPDATE SET
                               input_delta = EXCLUDED.input_delta,
                               reasoning_content = EXCLUDED.reasoning_content,
                               content = EXCLUDED.content,
                               tool_args = EXCLUDED.tool_args,
                               tool_result = EXCLUDED.tool_result,
                               truncated = EXCLUDED.truncated""",
                        (
                            started_at,
                            span_id,
                            run_id,
                            attempt_num,
                            lease_id,
                            prior_msg_cnt,
                            jsonb(in_delta_val) if in_delta_val is not None else None,
                            reasoning_val,
                            content_val,
                            jsonb(t_args_val) if t_args_val is not None else None,
                            jsonb(t_res_val) if t_res_val is not None else None,
                            truncated_flag,
                        ),
                    )
                if eff_status != "superseded" and (
                    lease_until is None or time.time() >= lease_until
                ):
                    eff_status = "superseded"
                    db.execute(
                        "UPDATE trace_spans SET status = 'superseded' WHERE created = %s AND span_id = %s",
                        (started_at, span_id),
                    )
                return eff_status

        committed_status = run_with_db_retry(_write_span)
        emit_otlp_span(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            name=clean_name,
            started_at=started_at,
            ended_at=end_ts,
            status=committed_status,
            error_code=clean_err,
            attributes={
                "gen_ai.operation.name": operation,
                "agentos.stage": stage,
                "agentos.attempt": attempt_num,
                **clean_attrs,
            },
        )
        if committed_status != "superseded" and has_payload:
            log_body: dict[str, Any] = {"operation": operation, "stage": stage, "status": committed_status}
            if reasoning_val:
                log_body["reasoning_content"] = reasoning_val
            if content_val:
                log_body["content"] = content_val
            if t_args_val is not None:
                log_body["tool_args"] = t_args_val
            if t_res_val is not None:
                log_body["tool_result"] = t_res_val
            emit_otlp_log(
                event_name=f"gen_ai.{operation}",
                severity="ERROR" if committed_status == "error" else "INFO",
                body=log_body,
                attributes={"agentos.run": run_id, "agentos.task": task_id},
                trace_id=trace_id,
                span_id=span_id,
                timestamp=end_ts,
            )
        return committed_status != "superseded"

    def trace(self, run: Row, kind: str, data: Row) -> None:
        with self.connection(True) as db:
            if kind == "model_request":
                if run.get("connection_id"):
                    data = data | {
                        "connection_id": run["connection_id"],
                        "connection_name": run["connection_name"],
                    }
                req_model = data.get("model")
                if isinstance(req_model, str) and req_model:
                    db.execute(
                        """INSERT INTO run_model_requests (run, model, count)
                           VALUES (%s, %s, 1)
                           ON CONFLICT (run, model) DO UPDATE
                           SET count = run_model_requests.count + 1""",
                        (run["id"], req_model),
                    )
            record(db, run["id"], kind, data)

    def model_call(
        self,
        run: Row,
        call_id: str,
        model: str,
        inp: int | None,
        out: int | None,
        cached_input: int | None = None,
        decision: Row | None = None,
    ) -> None:
        with self.connection(True) as db:
            cursor = db.execute(
                """INSERT INTO model_calls (
                       id, run, model, input, output, cached_input, price_revision
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (run, id) DO NOTHING""",
                (call_id, run["id"], model, inp, out, cached_input, run.get("revision")),
            )
            if cursor.rowcount:
                record(
                    db,
                    run["id"],
                    "model_response",
                    {
                        "model": model,
                        "call_id": call_id,
                        **(
                            {
                                "connection_id": run["connection_id"],
                                "connection_name": run["connection_name"],
                            }
                            if run.get("connection_id")
                            else {}
                        ),
                        "input": inp,
                        "output": out,
                        **(decision or {}),
                    },
                )

    def saved_tool_result(self, run: Row, call_id: str, path: str, lines: int) -> None:
        with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
            accepted, lease_until = self._lock_and_check_lease(db, run)
            if not accepted or lease_until is None:
                return
            source = db.execute(
                "SELECT seq, name FROM tool_calls WHERE run = %s AND call_id = %s ORDER BY seq DESC LIMIT 1",
                (run["id"], call_id),
            ).fetchone()
            if source:
                record(
                    db,
                    run["id"],
                    "tool_result_saved",
                    {
                        "receipt": source["seq"],
                        "name": source["name"],
                        "id": call_id,
                        "path": path,
                        "lines": lines,
                    },
                )
            if time.time() >= lease_until:
                raise _ExpiredRunLeaseError

    def record_local_tool_effect(
        self,
        run: Row,
        *,
        effect_key: str,
        tool_name: str,
        scope: str,
        model_turn: str | None,
        call_id: str | None,
        args: Row,
        active_checkpoint_ref: Mapping[str, Any] | None,
        mutate_fn: Callable[[TxConn], Mapping[str, Any]],
        wake_at: float | None = None,
        lookup_run_ids: Sequence[str] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Execute a local DB tool effect once per `(run, effect_key)` under active lease, pairing `runs.active_checkpoint_ref` and a sanitized `tool_calls` receipt atomically."""
        candidate_runs: list[str] = (
            [str(r_id) for r_id in lookup_run_ids if r_id]
            if lookup_run_ids is not None
            else [
                str(r_id)
                for r_id in (run.get("id"), run.get("resumed_from_run"))
                if r_id
            ]
        )

        def _step() -> tuple[dict[str, Any], bool]:
            try:
                with self.connection(True) as db:
                    accepted, lease_until = self._lock_and_check_lease(db, run)
                    if not accepted or lease_until is None:
                        raise Problem(409, "superseded")
                    if tool_name == "sleep":
                        candidate_ids = [
                            str(r["id"])
                            for r in db.execute(
                                "SELECT id FROM runs WHERE budget_owner = %s",
                                (run.get("budget_owner") or run["id"],),
                            )
                        ]
                    else:
                        candidate_ids = candidate_runs
                    existing = db.execute(
                        """SELECT result_json, wake_at
                           FROM tool_effects
                           WHERE run = ANY(%s) AND effect_key = %s
                           ORDER BY (run = %s) DESC, created DESC
                           LIMIT 1""",
                        (candidate_ids, effect_key, str(run["id"])),
                    ).fetchone()
                    if existing is not None:
                        if active_checkpoint_ref is not None:
                            db.execute(
                                """UPDATE runs
                                   SET active_checkpoint_ref = %s
                                   WHERE id = %s AND lease = %s AND state = 'running'""",
                                (jsonb(dict(active_checkpoint_ref)), run["id"], run["lease"]),
                            )
                        if time.time() >= lease_until:
                            raise _ExpiredRunLeaseError
                        stored = dict(existing["result_json"])
                        if existing["wake_at"] is not None and "_wake_at" not in stored:
                            stored["_wake_at"] = float(existing["wake_at"])
                        return stored, True

                    raw_out = dict(mutate_fn(db))
                    eff_wake: float | None = wake_at
                    popped_wake = raw_out.pop("_wake_at", None)
                    if eff_wake is None and isinstance(popped_wake, (int, float)):
                        eff_wake = float(popped_wake)
                    now = time.time()
                    db.execute(
                        """INSERT INTO tool_effects (
                               run, effect_key, tool, scope, model_turn, call_id,
                               result_json, wake_at, created
                           ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (
                            run["id"],
                            effect_key,
                            tool_name,
                            scope,
                            model_turn,
                            call_id,
                            jsonb(raw_out),
                            eff_wake,
                            now,
                        ),
                    )
                    if active_checkpoint_ref is not None:
                        db.execute(
                            """UPDATE runs
                               SET active_checkpoint_ref = %s
                               WHERE id = %s AND lease = %s AND state = 'running'""",
                            (jsonb(dict(active_checkpoint_ref)), run["id"], run["lease"]),
                        )
                    safe_args = sanitize_tool_diagnostic_args(tool_name, args, framework=True)
                    safe_result = sanitize_tool_diagnostic_result(
                        tool_name, raw_out, framework=True
                    )
                    if model_turn is not None and call_id is not None:
                        inserted = db.execute(
                            """INSERT INTO tool_calls (
                                   run, name, args, result, status, model_turn, call_id,
                                   framework, server_name, remote_name
                               ) VALUES (%s, %s, %s, %s, 'completed', %s, %s, TRUE, NULL, NULL)
                               ON CONFLICT (run, model_turn, call_id)
                                   WHERE model_turn IS NOT NULL AND call_id IS NOT NULL
                                   DO UPDATE SET
                                       args = EXCLUDED.args,
                                       result = EXCLUDED.result,
                                       status = 'completed'
                               RETURNING seq""",
                            (
                                run["id"],
                                tool_name,
                                jsonb(safe_args),
                                jsonb(safe_result),
                                model_turn,
                                call_id,
                            ),
                        ).fetchone()
                    else:
                        inserted = db.execute(
                            """INSERT INTO tool_calls (
                                   run, name, args, result, status, model_turn, call_id,
                                   framework, server_name, remote_name
                               ) VALUES (%s, %s, %s, %s, 'completed', %s, %s, TRUE, NULL, NULL)
                               RETURNING seq""",
                            (
                                run["id"],
                                tool_name,
                                jsonb(safe_args),
                                jsonb(safe_result),
                                model_turn,
                                call_id,
                            ),
                        ).fetchone()
                    assert inserted is not None
                    event_payload: dict[str, Any] = {
                        "name": tool_name,
                        "status": "completed",
                        "receipt": int(inserted["seq"]),
                    }
                    if call_id is not None:
                        event_payload["id"] = call_id
                    if model_turn is not None:
                        event_payload["model_turn"] = model_turn
                    record(
                        db,
                        str(run["id"]),
                        "tool_result",
                        event_payload,
                    )
                    if time.time() >= lease_until:
                        raise _ExpiredRunLeaseError
                    ret_out = dict(raw_out)
                    if eff_wake is not None:
                        ret_out["_wake_at"] = eff_wake
                    return ret_out, False
            except _ExpiredRunLeaseError as exc:
                raise Problem(409, "superseded") from exc

        return run_with_db_retry(_step)

    def tool_call(
        self,
        run: Row,
        name: str,
        args: Row,
        result: object,
        status: str,
        model_turn: str | None = None,
        call_id: str | None = None,
        *,
        framework: bool = False,
        file_evidence: Row | None = None,
        reused_receipt: int | None = None,
        server_name: str | None = None,
        remote_name: str | None = None,
    ) -> bool:
        with self.connection(True) as db:
            # Every physical call is metered once. Only the current non-expired lease delivers evidence.
            db.execute("LOCK TABLE tool_calls IN ROW EXCLUSIVE MODE")
            accepted, lease_until = self._lock_and_check_lease(db, run)
            receipt_run = str(run["id"])
            if reused_receipt is not None:
                if accepted and lease_until is not None and time.time() < lease_until:
                    record(
                        db,
                        receipt_run,
                        "tool_result",
                        {
                            "name": name,
                            "status": status,
                            "receipt": reused_receipt,
                            "id": call_id,
                            "model_turn": model_turn,
                            "reused": True,
                        },
                    )
                    if time.time() >= lease_until:
                        db.execute(
                            """DELETE FROM run_events
                               WHERE seq = (
                                   SELECT MAX(seq) FROM run_events
                                   WHERE run = %s AND kind = 'tool_result'
                               )""",
                            (receipt_run,),
                        )
                        return False
                    return True
                return False
            if framework:
                turn_row = db.execute(
                    """SELECT m.run
                       FROM model_calls m
                       JOIN runs r ON r.id = m.run
                       WHERE r.task = %s AND m.id = %s""",
                    (run["task"], model_turn),
                ).fetchone()
                if turn_row is not None:
                    receipt_run = str(turn_row["run"])
            if model_turn is not None and call_id is not None:
                existing = db.execute(
                    "SELECT seq, status FROM tool_calls WHERE run = %s AND model_turn = %s AND call_id = %s",
                    (receipt_run, model_turn, call_id),
                ).fetchone()
                if existing:
                    if (
                        framework
                        and accepted
                        and lease_until is not None
                        and time.time() < lease_until
                        and existing["status"] == "superseded"
                    ):
                        db.execute(
                            "UPDATE tool_calls SET status = %s WHERE seq = %s",
                            (status, existing["seq"]),
                        )
                        record(
                            db,
                            receipt_run,
                            "tool_result",
                            {"name": name, "status": status, "receipt": existing["seq"]},
                        )
                        if time.time() >= lease_until:
                            db.execute(
                                "UPDATE tool_calls SET status = 'superseded' WHERE seq = %s",
                                (existing["seq"],),
                            )
                            db.execute(
                                """UPDATE run_events
                                   SET data = %s
                                   WHERE seq = (
                                       SELECT MAX(seq) FROM run_events
                                       WHERE run = %s AND kind = 'tool_result'
                                   )""",
                                (
                                    jsonb(
                                        {
                                            "name": name,
                                            "status": "superseded",
                                            "receipt": existing["seq"],
                                            "outcome": status,
                                        }
                                    ),
                                    receipt_run,
                                ),
                            )
                            return False
                        return True
                    return bool(
                        accepted
                        and lease_until is not None
                        and time.time() < lease_until
                        and existing["status"] != "superseded"
                    )
            evidence: Row = {}
            if framework and file_evidence and accepted:
                source = db.execute(
                    """SELECT (e.data->>'receipt')::bigint AS receipt_seq
                       FROM run_events e
                       JOIN runs r ON r.id = e.run
                       WHERE r.task = %s
                         AND e.kind = 'tool_result_saved'
                         AND e.data->>'path' = %s
                       ORDER BY e.seq DESC LIMIT 1""",
                    (run["task"], file_evidence["path"]),
                ).fetchone()
                if source and source["receipt_seq"] is not None:
                    evidence = file_evidence | {"source_receipt": int(source["receipt_seq"])}
            if accepted and (lease_until is None or time.time() >= lease_until):
                accepted = False
                evidence = {}
            receipt_status = status if accepted else "superseded"
            safe_args = sanitize_tool_diagnostic_args(name, args, framework=bool(framework))
            safe_result = sanitize_tool_diagnostic_result(name, result, framework=bool(framework))
            snap_srv, snap_rem = self._tool_snapshot_names(
                db, receipt_run, name, framework=bool(framework)
            )
            srv_name = server_name if server_name is not None else snap_srv
            rem_name = remote_name if remote_name is not None else snap_rem
            if model_turn is not None and call_id is not None:
                inserted = db.execute(
                    """INSERT INTO tool_calls (
                           run, name, args, result, status, model_turn, call_id, framework,
                           server_name, remote_name
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (run, model_turn, call_id)
                           WHERE model_turn IS NOT NULL AND call_id IS NOT NULL
                           DO NOTHING
                       RETURNING seq""",
                    (
                        receipt_run,
                        name,
                        jsonb(safe_args | evidence),
                        jsonb(safe_result),
                        receipt_status,
                        model_turn,
                        call_id,
                        bool(framework),
                        srv_name,
                        rem_name,
                    ),
                ).fetchone()
                if inserted is None:
                    return False
                receipt_seq = int(inserted["seq"])
            else:
                inserted = db.execute(
                    """INSERT INTO tool_calls (
                           run, name, args, result, status, model_turn, call_id, framework,
                           server_name, remote_name
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       RETURNING seq""",
                    (
                        receipt_run,
                        name,
                        jsonb(safe_args | evidence),
                        jsonb(safe_result),
                        receipt_status,
                        model_turn,
                        call_id,
                        bool(framework),
                        srv_name,
                        rem_name,
                    ),
                ).fetchone()
                assert inserted is not None
                receipt_seq = int(inserted["seq"])

            if accepted and (lease_until is None or time.time() >= lease_until):
                accepted = False
                receipt_status = "superseded"
                evidence = {}
                db.execute(
                    "UPDATE tool_calls SET status = 'superseded', args = %s WHERE seq = %s",
                    (jsonb(safe_args), receipt_seq),
                )

            record(
                db,
                receipt_run,
                "tool_result",
                {"name": name, "status": receipt_status, "receipt": receipt_seq}
                | evidence
                | ({} if accepted else {"outcome": status}),
            )

            if accepted and (lease_until is None or time.time() >= lease_until):
                accepted = False
                db.execute(
                    "UPDATE tool_calls SET status = 'superseded', args = %s WHERE seq = %s",
                    (jsonb(safe_args), receipt_seq),
                )
                db.execute(
                    """UPDATE run_events
                       SET data = %s
                       WHERE seq = (
                           SELECT MAX(seq) FROM run_events
                           WHERE run = %s AND kind = 'tool_result'
                       )""",
                    (
                        jsonb(
                            {
                                "name": name,
                                "status": "superseded",
                                "receipt": receipt_seq,
                                "outcome": status,
                            }
                        ),
                        receipt_run,
                    ),
                )
            return accepted

    def workspace_usage(self, user: Row) -> Usage:
        with self.connection() as db:
            return measure(
                db,
                workspace_member=(user["ws"], user["id"]),
                channel_scope=self._authorized_channel_scope(user),
            )

    def tasks(self, user: Row) -> list[Row]:
        is_admin, allowed_repos = self._authorized_channel_scope(user)
        if allowed_repos:
            repo_ph = ",".join("%s" for _ in allowed_repos)
            repo_pred = f"ct.repo IN ({repo_ph})"
            repo_args: tuple[object, ...] = allowed_repos
        else:
            repo_pred = "FALSE"
            repo_args = ()
        with self.connection() as db:
            return [
                route_state(dict(t))
                | {"usage": measure(db, task=t["id"], include_children=True).model_dump()}
                for t in db.execute(
                    f"""SELECT tasks.*, a.display_name AS agent_name, creator.username AS creator_name,
                               ct.github_state, ct.provider AS channel_provider, ct.repo AS channel_repo,
                               ct.item_number AS channel_item_number, ct.item_kind AS channel_item_kind,
                               (SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run = r.id
                                WHERE r.task = tasks.id AND (e.kind = 'assigned' OR
                                    (e.kind = 'failed' AND EXISTS (
                                        SELECT 1 FROM pending_routes p WHERE p.run = r.id)))) AS routing_time,
                               COALESCE((SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run = r.id
                                   WHERE r.task IN (SELECT tasks.id UNION ALL
                                       SELECT child_task FROM delegation_links WHERE parent_task = tasks.id)
                               ), tasks.created) AS last_activity_at,
                               (SELECT text FROM messages WHERE task = tasks.id AND role = 'user' ORDER BY seq LIMIT 1) AS prompt,
                               latest.text AS preview, reply.state AS preview_state,
                               EXISTS(
                                   SELECT 1 FROM pending_routes p
                                   WHERE p.task = tasks.id AND p.route_scope = 'task_assign'
                               ) AS pending_selection,
                               COALESCE(
                                   (SELECT jsonb_agg(
                                       jsonb_build_object(
                                           'agent_id', ta.agent_id,
                                           'handle', ta.handle,
                                           'name', ag.display_name,
                                           'version', ta.version,
                                           'active', ta.active
                                       ) ORDER BY ta.created ASC, ta.agent_id ASC
                                   )
                                    FROM task_agents ta
                                    JOIN agents ag ON ag.id = ta.agent_id
                                    WHERE ta.task = tasks.id AND ta.active = TRUE),
                                   '[]'::jsonb
                               ) AS agents
                        FROM tasks
                        JOIN agents a ON a.id = tasks.agent_id
                        JOIN users creator ON creator.id = tasks.owner
                        LEFT JOIN channel_threads ct ON ct.task = tasks.id
                        LEFT JOIN messages latest ON latest.seq = (
                            SELECT MAX(seq) FROM messages
                            WHERE task = tasks.id
                              AND role = 'assistant'
                              AND COALESCE(kind, 'message') != 'progress'
                        )
                        LEFT JOIN runs reply ON reply.id = latest.run
                        WHERE tasks.ws = %s
                          AND NOT EXISTS (SELECT 1 FROM delegated_tasks d WHERE d.child_task = tasks.id)
                          AND (
                              (ct.task IS NULL AND EXISTS (
                                  SELECT 1 FROM task_members m WHERE m.task = tasks.id AND m.member = %s
                              ))
                              OR (ct.task IS NOT NULL AND (%s OR tasks.owner = %s OR {repo_pred}))
                          )
                        ORDER BY tasks.created DESC, tasks.id""",
                    (user["ws"], user["id"], bool(is_admin), user["id"], *repo_args),
                )
            ]

    def thread(self, user: Row, thread_id: str) -> Row:
        from .channels import is_workspace_admin, load_channel_map

        with self.connection() as db:
            t = one(
                db,
                """SELECT t.*,
                          EXISTS(
                              SELECT 1 FROM pending_routes p
                              WHERE p.task = t.id AND p.route_scope = 'task_assign'
                          ) AS pending_selection,
                          a.display_name AS agent_name,
                          creator.username AS creator_name,
                          parent.thread_id AS parent_thread_id,
                          caller.id AS caller_id,
                          caller.display_name AS caller_name,
                          d.outcome_run IS NOT NULL AS assignment_closed,
                          ct.github_state, ct.provider AS channel_provider,
                          ct.repo AS channel_repo,
                          ct.item_number AS channel_item_number,
                          ct.item_kind AS channel_item_kind,
                          CASE WHEN t.question_id IS NOT NULL THEN COALESCE(
                              (SELECT tc.question_options FROM thread_checkpoints tc
                               WHERE tc.task = t.id AND tc.question_id = t.question_id
                               LIMIT 1),
                              (SELECT e.data->'question_options'
                               FROM runs r JOIN run_events e ON e.run = r.id
                               WHERE r.task = t.id AND e.kind = 'waiting'
                                 AND e.data->>'question_id' = t.question_id
                               ORDER BY e.seq DESC LIMIT 1)
                          ) END AS question_options
                   FROM tasks t
                   JOIN agents a ON a.id = t.agent_id
                   JOIN users creator ON creator.id = t.owner
                   LEFT JOIN delegated_tasks d ON d.child_task = t.id
                   LEFT JOIN delegation_batches b ON b.dispatch_run = d.batch
                   LEFT JOIN tasks parent ON parent.id = b.parent_task
                   LEFT JOIN agents caller ON caller.id = parent.agent_id
                   LEFT JOIN channel_threads ct ON ct.task = COALESCE(b.parent_task, t.id)
                   WHERE t.thread_id = %s AND t.ws = %s""",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(t["id"]), str(t["ws"]), str(t["owner"])
            ):
                raise Problem(404, "not_found")
            is_channel_thread = t["channel_repo"] is not None
            if is_channel_thread:
                snap = load_channel_map()
                repo_users = (
                    snap.repo_members.get(str(t["channel_repo"]).lower(), frozenset())
                    if snap.status == "ok"
                    else frozenset()
                )
                all_ws_users = [
                    dict(u)
                    for u in db.execute(
                        "SELECT id, ws, username FROM users WHERE ws = %s ORDER BY (id = %s) DESC, username",
                        (user["ws"], t["owner"]),
                    ).fetchall()
                ]
                members_list = [
                    {"id": u["id"], "username": u["username"]}
                    for u in all_ws_users
                    if is_workspace_admin(u)
                    or u["id"] == t["owner"]
                    or u["username"] in repo_users
                ]
            else:
                members_list = [
                    dict(member)
                    for member in db.execute(
                        """SELECT u.id, u.username
                           FROM effective_task_members m
                           JOIN users u ON u.id = m.member
                           WHERE m.task = %s
                           ORDER BY (u.id = %s) DESC, u.username""",
                        (t["id"], t["owner"]),
                    )
                ]
            messages = db.execute(
                """SELECT m.seq, m.role, COALESCE(m.kind, 'message') AS kind,
                          m.text, m.run, m.created, m.time_source,
                          m.unverified, m.failure_error, m.rubric_result,
                          m.speaker_agent, m.speaker_user, m.handoff_targets,
                          r.state AS run_state, r.hop_index AS run_hop_index,
                          r.trigger_kind AS run_trigger_kind,
                          r.triggered_by_agent AS run_triggered_by_agent,
                          u.id AS author_id, u.username AS author_name,
                          sa.display_name AS speaker_name,
                          sta.handle AS speaker_handle
                   FROM messages m
                   JOIN runs r ON m.run = r.id
                   LEFT JOIN users u ON m.role = 'user' AND u.id = COALESCE(m.speaker_user, r.author)
                   LEFT JOIN agents sa ON m.role = 'assistant' AND sa.id = m.speaker_agent
                   LEFT JOIN task_agents sta ON m.role = 'assistant' AND sta.task = m.task AND sta.agent_id = m.speaker_agent
                   WHERE m.task = %s
                     AND COALESCE(m.visibility_scope, 'public') = 'public'
                   ORDER BY m.seq""",
                (t["id"],),
            ).fetchall()
            calls = db.execute(
                """SELECT c.seq, c.run, c.name, c.args, c.result, c.status,
                          c.model_turn, c.call_id, c.framework,
                          COALESCE(c.server_name, s.name) AS server_name,
                          COALESCE(c.remote_name, mt.name) AS remote_name
                   FROM tool_calls c
                   JOIN runs r ON c.run = r.id
                   LEFT JOIN mcp_tools mt ON mt.id = c.name
                   LEFT JOIN mcp_servers s ON s.id = mt.server AND s.ws = r.ws
                   WHERE r.task = %s
                   ORDER BY c.seq""",
                (t["id"],),
            ).fetchall()
            children = [
                dict(child)
                | {
                    "question_options": list(child["question_options"])
                    if isinstance(child["question_options"], list)
                    else [],
                    "question_text": child["preview"] if child["question_id"] else None,
                    "accepted_reply": child["accepted_reply"],
                    "usage": measure(db, task=child["id"]).model_dump(),
                }
                for child in db.execute(
                    """SELECT c.id, c.thread_id, c.title, c.agent_id, a.display_name AS agent_name,
                              c.version, c.status, c.question_id,
                              CASE WHEN c.question_id IS NOT NULL OR outcome.state != 'waiting'
                                   THEN m.text END AS preview,
                              COALESCE(
                                  tc.question_options,
                                  q.data->'question_options'
                              ) AS question_options,
                              m.created AS preview_time, m.time_source AS preview_time_source,
                              (SELECT jsonb_build_object(
                                          'text', r.input,
                                          'author_name', u.username,
                                          'created', answer.created,
                                          'time_source', answer.time_source,
                                          'question_id', r.question_id
                                      )
                               FROM runs r
                               JOIN users u ON u.id = r.author
                               JOIN messages answer ON answer.run = r.id AND answer.role = 'user'
                               WHERE r.task = c.id AND r.question_id IS NOT NULL
                               ORDER BY r.seq DESC LIMIT 1) AS accepted_reply
                       FROM delegation_links l
                       JOIN tasks c ON c.id = l.child_task
                       JOIN agents a ON a.id = c.agent_id
                       LEFT JOIN thread_checkpoints tc ON tc.task = c.id AND tc.agent_id = c.agent_id
                       LEFT JOIN messages m ON m.seq = (
                           SELECT MAX(seq) FROM messages WHERE task = c.id AND role = 'assistant'
                       )
                       LEFT JOIN runs outcome ON outcome.id = m.run
                       LEFT JOIN run_events q ON q.run = m.run AND q.kind = 'waiting'
                           AND q.data->>'question_id' = c.question_id
                       JOIN runs dispatch ON dispatch.id = l.batch
                       WHERE l.parent_task = %s
                       ORDER BY dispatch.seq, l.position""",
                    (t["id"],),
                )
            ]
            att_by_seq = _load_message_attachments_map(db, str(t["id"]))
            exports_list: list[Row] = []
            if _table_exists_in_current_schema(db, "thread_files"):
                exp_rows = db.execute(
                    """SELECT id, run, display_name, mime_type, suffix, width, height,
                              page_count, size_bytes, digest, created
                       FROM thread_files
                       WHERE task = %s AND role = 'export'
                       ORDER BY created, id""",
                    (t["id"],),
                ).fetchall()
                for er in exp_rows:
                    exports_list.append(
                        {
                            "id": str(er["id"]),
                            "run": str(er["run"]) if er["run"] else None,
                            "role": "export",
                            "name": str(er["display_name"]),
                            "display_name": str(er["display_name"]),
                            "mime_type": str(er["mime_type"]),
                            "suffix": str(er["suffix"]),
                            "width": er["width"],
                            "height": er["height"],
                            "page_count": er["page_count"],
                            "size_bytes": int(er["size_bytes"]),
                            "digest": str(er["digest"]),
                            "created": float(er["created"]),
                            "download_path": f"/api/threads/{thread_id}/files/{er['id']}",
                        }
                    )

            own_usage = measure(db, task=t["id"]).model_dump()
            history: list[Row] = []
            for raw_m in messages:
                msg_dict = dict(raw_m)
                msg_atts = att_by_seq.get(int(msg_dict["seq"]), [])
                if msg_atts:
                    msg_dict["attachments"] = [
                        att
                        | {
                            "role": "upload",
                            "download_path": f"/api/threads/{thread_id}/files/{att['id']}",
                        }
                        for att in msg_atts
                    ]
                else:
                    msg_dict["attachments"] = []
                is_unv = bool(msg_dict.pop("unverified", False))
                fail_err = msg_dict.pop("failure_error", None)
                rub_res = msg_dict.pop("rubric_result", None)
                if is_unv:
                    msg_dict["unverified"] = True
                    if fail_err is not None:
                        msg_dict["failure_error"] = fail_err
                    if rub_res is not None:
                        msg_dict["rubric_result"] = rub_res
                history.append(msg_dict)

            caller_id, caller_name = t.pop("caller_id"), t.pop("caller_name")
            if caller_id and history:
                history[0].update(
                    author_id=None, author_agent_id=caller_id, author_name=caller_name
                )
            unverified_seqs: dict[int, Row] = {}
            for ev in db.execute(
                """SELECT e.kind, e.data
                   FROM run_events e
                   JOIN runs r ON r.id = e.run
                   WHERE r.task = %s AND e.kind IN ('failed', 'completed')""",
                (t["id"],),
            ):
                ev_data = ev["data"] if isinstance(ev["data"], dict) else {}
                if ev["kind"] == "failed" and ev_data.get("draft_message_seq"):
                    unverified_seqs[int(ev_data["draft_message_seq"])] = {
                        "unverified": True,
                        "failure_error": ev_data.get("error"),
                    }
                elif ev["kind"] == "completed" and ev_data.get("unverified_message_seq"):
                    unverified_seqs[int(ev_data["unverified_message_seq"])] = {
                        "unverified": True,
                        "rubric_result": ev_data.get("rubric_result"),
                    }
            for msg in history:
                if msg["seq"] in unverified_seqs and not msg.get("unverified"):
                    msg.update(unverified_seqs[msg["seq"]])

            roster_list = self._task_roster_rows(db, str(t["id"]), str(user["ws"]), active_only=False)
            work_items_list = [
                dict(wi)
                for wi in db.execute(
                    """SELECT wi.id, wi.batch_id, wi.stage_index, wi.ordinal,
                              wi.assignee_agent, a.display_name AS agent_name,
                              ta.handle, wi.status, wi.cancel_reason,
                              wi.trigger_kind, wi.hop_index, wi.created_by_agent,
                              wi.run_id, wi.created
                       FROM task_work_items wi
                       LEFT JOIN agents a ON a.id = wi.assignee_agent
                       LEFT JOIN task_agents ta ON ta.task = wi.task AND ta.agent_id = wi.assignee_agent
                       WHERE wi.task = %s
                       ORDER BY wi.created ASC, wi.stage_index ASC, wi.ordinal ASC""",
                    (t["id"],),
                ).fetchall()
            ]
            unrecovered_failed_rows = db.execute(
                """SELECT *
                   FROM (
                       SELECT DISTINCT ON (COALESCE(r.agent_id, '__router__'))
                              r.id, r.agent_id, r.mode, r.state, r.error_code, r.failed_checkpoint_ref,
                              a.display_name AS agent_name, ta.handle,
                              (SELECT e.data->>'error' FROM run_events e
                               WHERE e.run = r.id AND e.kind = 'failed'
                               ORDER BY e.seq DESC LIMIT 1) AS ev_err
                       FROM runs r
                       LEFT JOIN agents a ON a.id = r.agent_id
                       LEFT JOIN task_agents ta ON ta.task = r.task AND ta.agent_id = r.agent_id
                       WHERE r.task = %s AND r.state NOT IN ('cancelled', 'included', 'continued')
                       ORDER BY COALESCE(r.agent_id, '__router__'), r.seq DESC
                   ) sub
                   WHERE state = 'failed'
                     AND (
                         agent_id IS NOT NULL
                         OR mode = 'stage_plan'
                         OR EXISTS (
                             SELECT 1 FROM pending_routes p
                             WHERE p.run = sub.id
                                OR (p.task = %s AND p.route_scope = 'task_assign')
                         )
                     )""",
                (t["id"], t["id"]),
            ).fetchall()
            failed_agents: list[Row] = []
            can_rerun = False
            rerun_blocked_reason: str | None = None
            for fr in unrecovered_failed_rows:
                err_val = fr["error_code"] or fr["ev_err"]
                fa_can = False
                fa_reason: str | None = None
                if self._is_retired_pr_approval(db, str(fr["id"]), err_val):
                    fa_reason = "retired_pr_approval"
                elif self._rerun_blocked_by_writes(
                    db,
                    str(t["id"]),
                    str(fr["id"]),
                    err_val,
                    fr["failed_checkpoint_ref"],
                    agent_id=fr["agent_id"],
                ):
                    fa_reason = "rerun_write_outcome_unknown"
                else:
                    fa_can = True
                failed_agents.append(
                    {
                        "run_id": str(fr["id"]),
                        "agent_id": fr["agent_id"],
                        "agent_name": str(fr["agent_name"] or "Router"),
                        "handle": str(fr["handle"]) if fr.get("handle") else None,
                        "error_code": err_val,
                        "can_rerun": fa_can,
                        "rerun_blocked_reason": fa_reason,
                    }
                )
            if t["status"] == "failed" and failed_agents:
                if len(failed_agents) == 1:
                    can_rerun = bool(failed_agents[0]["can_rerun"])
                    rerun_blocked_reason = failed_agents[0]["rerun_blocked_reason"]
                else:
                    can_rerun = any(bool(fa["can_rerun"]) for fa in failed_agents)
                    if not can_rerun:
                        rerun_blocked_reason = failed_agents[0]["rerun_blocked_reason"]
            answered_qids = {
                str(r["question_id"])
                for r in db.execute(
                    "SELECT DISTINCT question_id FROM runs WHERE task = %s AND question_id IS NOT NULL",
                    (t["id"],),
                ).fetchall()
            }
            active_questions = [
                q
                for q in self._active_pending_questions(db, str(t["id"]))
                if not q.get("question_id") or str(q["question_id"]) not in answered_qids
            ]
            active_qids = {q["question_id"] for q in active_questions if q.get("question_id")}
            if t["question_id"]:
                active_qids.add(t["question_id"])
            mcp_rows = db.execute(
                """SELECT DISTINCT s.id, s.name, s.auth, s.github, s.url,
                       (SELECT login FROM mcp_accounts a WHERE a.server = s.id AND a.member = %s) AS account,
                       EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.member = %s AND c.server = s.id) AS connected,
                       EXISTS(SELECT 1 FROM mcp_view_choices v WHERE v.member = %s AND v.thread = %s AND v.server = s.id) AS viewed
                   FROM versions v
                   CROSS JOIN LATERAL jsonb_array_elements_text(v.tools) AS granted(tool_id)
                   JOIN (
                       SELECT id AS grant_id, server FROM mcp_tools WHERE active
                       UNION ALL
                       SELECT id AS grant_id, server FROM mcp_server_resources WHERE active
                   ) granted_item ON granted_item.grant_id = granted.tool_id
                   JOIN mcp_servers s ON s.id = granted_item.server
                   WHERE s.ws = %s AND NOT s.deleted AND s.auth IN ('bearer', 'oauth') AND (
                       (v.agent = %s AND v.version = %s)
                       OR EXISTS (
                           SELECT 1 FROM task_agents ta
                           WHERE ta.task = %s AND ta.active = TRUE
                             AND v.agent = ta.agent_id AND v.version = ta.version
                       )
                   )
                   ORDER BY s.name""",
                (
                    user["id"],
                    user["id"],
                    user["id"],
                    thread_id,
                    user["ws"],
                    t["agent_id"],
                    t["version"],
                    t["id"],
                ),
            ).fetchall()
            mcp_servers: list[Row] = []
            seen_mcp: set[str] = set()
            for srv in mcp_rows:
                wait_rows = db.execute(
                    """SELECT question, invalidated
                       FROM mcp_waits
                       WHERE server = %s AND member = %s AND task = %s
                       ORDER BY seq DESC""",
                    (srv["id"], user["id"], t["id"]),
                ).fetchall()
                active_wait = next((w for w in wait_rows if w["question"] in active_qids), None)
                pending_q = active_wait["question"] if active_wait else None
                skip_only = bool(active_wait and active_wait["invalidated"])
                seen_mcp.add(str(srv["id"]))
                mcp_servers.append(
                    dict(srv) | {"pending_question": pending_q, "skip_only": skip_only}
                )
            if active_qids:
                orphan_waits = db.execute(
                    """SELECT w.server, w.question, w.invalidated, s.name, s.auth, s.github, s.url, s.deleted
                       FROM mcp_waits w
                       JOIN mcp_servers s ON s.id = w.server
                       WHERE w.member = %s AND w.task = %s AND s.ws = %s
                       ORDER BY w.seq DESC""",
                    (user["id"], t["id"], user["ws"]),
                ).fetchall()
                for w in orphan_waits:
                    if w["question"] in active_qids and w["server"] not in seen_mcp:
                        seen_mcp.add(str(w["server"]))
                        mcp_servers.append(
                            {
                                "id": w["server"],
                                "name": w["name"],
                                "auth": w["auth"],
                                "github": bool(w["github"]),
                                "url": w["url"],
                                "account": None,
                                "connected": False,
                                "viewed": False,
                                "pending_question": w["question"],
                                "skip_only": True,
                            }
                        )
            q_opts = t.pop("question_options", None)
            return route_state(t) | {
                "assignment_closed": bool(t["assignment_closed"]),
                "can_rerun": can_rerun,
                "rerun_blocked_reason": rerun_blocked_reason,
                "failed_agents": failed_agents,
                "agents": roster_list,
                "work_items": work_items_list,
                "question_options": list(q_opts) if isinstance(q_opts, list) else [],
                "pending_questions": active_questions,
                "can_invite": (
                    t["owner"] == user["id"]
                    and t["parent_thread_id"] is None
                    and not is_channel_thread
                ),
                "members": members_list,
                "mcp_servers": mcp_servers,
                "execution_log": execution_log(db, str(t["id"])),
                "messages": history,
                "exports": exports_list,
                "calls": [dict(c) for c in calls],
                "children": children,
                "own_usage": own_usage,
                "usage": measure(db, task=str(t["id"]), include_children=True).model_dump()
                if children
                else own_usage,
            }

    def upsert_worker_heartbeat(
        self,
        *,
        worker_id: str,
        instance: str,
        hostname: str,
        pid: int,
        managed: bool,
        state: str,
        active_run: str | None,
        started_at: float,
        watchdog_mode: str = "enforce",
        now: float | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        norm_state = state if state in ("idle", "busy", "draining") else "idle"
        norm_wd = watchdog_mode if watchdog_mode in ("observe", "enforce") else "enforce"

        def _upsert() -> None:
            with self.connection(True) as db:
                if not _table_exists_in_current_schema(db, "worker_heartbeats"):
                    return
                db.execute(
                    """INSERT INTO worker_heartbeats (
                           worker_id, instance, hostname, pid, managed, state, active_run,
                           started_at, last_seen, watchdog_mode
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (worker_id, instance) DO UPDATE SET
                           hostname = EXCLUDED.hostname,
                           pid = EXCLUDED.pid,
                           managed = EXCLUDED.managed,
                           state = EXCLUDED.state,
                           active_run = EXCLUDED.active_run,
                           last_seen = EXCLUDED.last_seen,
                           watchdog_mode = EXCLUDED.watchdog_mode""",
                    (
                        worker_id[:180],
                        instance[:180],
                        hostname[:240],
                        int(pid),
                        bool(managed),
                        norm_state,
                        active_run,
                        float(started_at),
                        float(ts),
                        norm_wd,
                    ),
                )

        run_with_db_retry(_upsert)

    def delete_worker_heartbeat(self, *, worker_id: str, instance: str) -> None:
        def _delete() -> None:
            with self.connection(True) as db:
                if not _table_exists_in_current_schema(db, "worker_heartbeats"):
                    return
                db.execute(
                    "DELETE FROM worker_heartbeats WHERE worker_id = %s AND instance = %s",
                    (worker_id, instance),
                )

        run_with_db_retry(_delete)

    def run_observability_housekeeping(self, *, now: float | None = None) -> dict[str, Any]:
        """Prune >24h dead worker_heartbeats rows and detach expired monthly trace/event partitions."""
        ts = now if now is not None else time.time()

        def _prune_heartbeats() -> int:
            with self.connection(True) as db:
                if not _table_exists_in_current_schema(db, "worker_heartbeats"):
                    return 0
                cur = db.execute(
                    "DELETE FROM worker_heartbeats WHERE last_seen < %s",
                    (ts - 86400.0,),
                )
                return int(cur.rowcount or 0)

        deleted_hb = run_with_db_retry(_prune_heartbeats)
        trace_pruned = self.db.prune_trace_partitions(now=ts)
        ev_pruned = self.db.prune_run_events_partitions(now=ts)
        if (
            deleted_hb > 0
            or trace_pruned["trace_spans"]
            or trace_pruned["trace_payloads"]
            or ev_pruned
        ):
            emit_otlp_log(
                event_name="agentos.housekeeping.completed",
                severity="INFO",
                body="Observability housekeeping pruned expired state",
                attributes={
                    "pruned_heartbeats": deleted_hb,
                    "pruned_trace_spans": len(trace_pruned["trace_spans"]),
                    "pruned_trace_payloads": len(trace_pruned["trace_payloads"]),
                    "pruned_run_events": len(ev_pruned),
                },
                timestamp=ts,
            )
        return {
            "pruned_heartbeats": deleted_hb,
            **trace_pruned,
            "run_events": ev_pruned,
        }
