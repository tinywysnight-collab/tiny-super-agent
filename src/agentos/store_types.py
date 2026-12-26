"""Shared persistence types, constants, and stateless history helpers for Store."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import secrets
import sys
import threading
from collections import Counter, OrderedDict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Any
from uuid import uuid4

from .db import (
    TxConn,
    resolve_scoped_dsn,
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
RESERVED_TOOL_NAMES = (*RETIRED_TOOL_NAMES, "ask_user", "execute", WEB_SEARCH, BUILTIN_SEARCH_ALIAS)
DEFAULT_MAX_INPUT_TOKENS = 2_000_000
DEFAULT_MAX_MODEL_CALLS = 80
DEFAULT_MAX_RUN_SECONDS = 1800
DEFAULT_MAX_IMAGE_CALLS = 8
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


_AGENT_SELECT_PREFIX = """SELECT a.id, v.agent, a.display_name AS name,
                           v.version, v.instructions, v.sandbox_profile, v.system_tools, v.tools, v.model,
                           COALESCE(v.approval_policy, 'none') AS approval_policy,
                           (SELECT connection FROM version_model_connections m
                            WHERE m.agent = v.agent AND m.version = v.version) AS model_connection,
                           COALESCE(p.reasoning_enabled, FALSE) AS reasoning_enabled,
                           COALESCE(p.reasoning_effort, 'medium') AS reasoning_effort,
                           p.fallback_connection AS fallback_model_connection,
                           p.image_connection AS image_model_connection,
                           COALESCE(p.max_image_calls, 8) AS max_image_calls,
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
                    WHERE a.ws = %s"""

CURRENT_AGENTS = (
    _AGENT_SELECT_PREFIX
    + """
                      AND v.version = COALESCE(
                          (SELECT ar.stable_version FROM agent_rollouts ar
                           WHERE ar.ws = a.ws AND ar.agent = a.id),
                          (SELECT MAX(version) FROM versions WHERE agent = a.id)
                      )"""
)

LATEST_EDITOR_AGENTS = (
    _AGENT_SELECT_PREFIX
    + """
                      AND v.version = COALESCE(
                          (SELECT COALESCE(ar.candidate_version, ar.stable_version)
                           FROM agent_rollouts ar
                           WHERE ar.ws = a.ws AND ar.agent = a.id),
                          (SELECT MAX(version) FROM versions WHERE agent = a.id)
                      )"""
)

AGENT_BY_EXACT_VERSION = (
    _AGENT_SELECT_PREFIX
    + """
                      AND a.id = %s
                      AND v.version = %s"""
)


def resolve_rollout_version(
    db: TxConn,
    ws: str,
    agent_id: str,
    *,
    user_id: str | None = None,
    bucket_key: str | None = None,
) -> int:
    """Resolve an Agent's sticky execution version for a new thread or Channel task."""
    row = None
    if _table_exists_in_current_schema(db, "agent_rollouts"):
        row = db.execute(
            """SELECT ar.stable_version, ar.candidate_version, ar.canary_bps
               FROM agent_rollouts ar
               JOIN agents a ON a.id = ar.agent AND a.ws = ar.ws
               WHERE ar.ws = %s AND ar.agent = %s""",
            (ws, agent_id),
        ).fetchone()
    if row is None:
        latest = one(
            db,
            """SELECT v.version
               FROM versions v
               JOIN agents a ON a.id = v.agent
               WHERE a.ws = %s AND a.id = %s
               ORDER BY v.version DESC LIMIT 1""",
            (ws, agent_id),
        )
        return int(latest["version"])
    stable_v = int(row["stable_version"])
    cand_v = int(row["candidate_version"]) if row["candidate_version"] is not None else None
    bps = int(row["canary_bps"] or 0)
    if cand_v is None or bps <= 0 or cand_v == stable_v:
        return stable_v
    has_cand = (
        db.execute(
            "SELECT 1 FROM versions WHERE agent = %s AND version = %s",
            (agent_id, cand_v),
        ).fetchone()
        is not None
    )
    if not has_cand:
        return stable_v
    if bps >= 10000:
        return cand_v
    seed = f"{ws}:{agent_id}:{user_id or ''}:{bucket_key or ''}"
    bucket = int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:4], "big") % 10000
    return cand_v if bucket < bps else stable_v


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
        reason: str | None = None,
    ) -> None:
        super().__init__(message if message is not None else code)
        self.status = status
        self.code = code
        self.definite = definite
        self.headers = headers
        self.reason = reason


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
    return salt + ":" + _active_password_hash(password, salt)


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




def _active_tool_names() -> tuple[str, ...]:
    store_mod = sys.modules.get("agentos.store")
    return tuple(getattr(store_mod, "TOOL_NAMES", TOOL_NAMES))


def _active_password_hash(password: str, salt: str) -> str:
    store_mod = sys.modules.get("agentos.store")
    fn = getattr(store_mod, "password_hash", password_hash)
    return str(fn(password, salt))
