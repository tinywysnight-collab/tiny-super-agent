"""YAML identity/repository-role mapping and inbound GitHub polling Channels."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
import yaml  # type: ignore[import-untyped]
from cryptography.fernet import InvalidToken

from .crypto import decrypt_secret
from .db import TxConn, run_with_db_retry
from .decision_model import evaluate_workspace_decisions
from .execution_log import record
from .store import Problem, Row, Store, one, uid
from .store_execution import _StoreExecutionMixin
from .telemetry import emit_otlp_log, run_trace_id

REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", re.ASCII)
TRIGGER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", re.ASCII)
CHANNEL_EVENTS = ("pr_mention", "issue_mention")
CHANNEL_FEEDS = ("items", "issue_comments", "pull_comments")
ROLE_KEYS = ("developers", "testers", "reviewers", "members")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')
_ITEM_NUM_URL = re.compile(r"/(?:issues|pulls|pull)/([1-9][0-9]*)(?:$|#|\?|/)")

MapStatus = Literal["ok", "missing", "invalid"]


@dataclass(frozen=True)
class ChannelMapSnapshot:
    status: MapStatus
    path: str
    error: str | None
    digest: str
    user_to_github: dict[str, str]
    github_to_user: dict[str, str]
    repo_members: dict[str, frozenset[str]]


class _RateLimited(Exception):
    def __init__(self, delay: float):
        super().__init__("rate_limited")
        self.delay = delay


class _ChannelFatalError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _TransientPollError(Exception):
    pass


_MAP_LOCK = threading.Lock()
_MAP_CACHE_KEY: tuple[str, str] | None = None
_MAP_CACHE_VALUE: ChannelMapSnapshot | None = None


def is_valid_ascii_token(token: str) -> bool:
    return bool(token) and all(0x21 <= ord(ch) <= 0x7E for ch in token)


def github_api() -> str:
    local = os.getenv("AGENTOS_GITHUB_TEST_API")
    if local:
        parsed = urlsplit(local)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise Problem(422, "invalid_fixture_url")
        return local.rstrip("/")
    return "https://api.github.com"


def poll_clock() -> float:
    clock = os.getenv("AGENTOS_GITHUB_TEST_CLOCK")
    if clock and os.getenv("AGENTOS_GITHUB_TEST_API"):
        return float(Path(clock).read_text())
    return time.time()


def is_workspace_admin(user: Row) -> bool:
    admin_env = os.getenv("AGENTOS_PLUGIN_ADMIN", "")
    return (user.get("ws") == "workspace" and user.get("id") == "owner") or (
        bool(admin_env)
        and user.get("ws") == "workspace"
        and user.get("username") == admin_env
    )


def normalize_repo(repo: str) -> str:
    cleaned = repo.strip().lower()
    if not REPO_PATTERN.fullmatch(cleaned):
        raise Problem(422, "invalid_channel_repository")
    owner, repo_name = cleaned.split("/", 1)
    if owner in {".", ".."} or repo_name in {".", ".."}:
        raise Problem(422, "invalid_channel_repository")
    return cleaned


def normalize_trigger(handle: str) -> str:
    cleaned = handle.strip().lstrip("@")
    if not TRIGGER_PATTERN.fullmatch(cleaned):
        raise Problem(422, "invalid_trigger_handle")
    return cleaned


def matches_trigger(text: str, trigger_handle: str) -> bool:
    if not text or not trigger_handle:
        return False
    cleaned = _HTML_COMMENT.sub("", text)
    pattern = rf"(?<![A-Za-z0-9_-])@{re.escape(trigger_handle)}(?![A-Za-z0-9_-])"
    return re.search(pattern, cleaned, re.IGNORECASE) is not None


def _strip_trigger_for_triage(text: str, trigger_handle: str) -> str:
    cleaned = _HTML_COMMENT.sub(" ", text or "")
    pattern = rf"(?<![A-Za-z0-9_-])@{re.escape(trigger_handle)}(?![A-Za-z0-9_-])"
    without_handle = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
    return " ".join(without_handle.split())


def _parse_iso_ts(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _extract_item_number(comment: Row) -> int | None:
    for key in ("issue_url", "pull_request_url", "html_url"):
        val = comment.get(key)
        if isinstance(val, str):
            m = _ITEM_NUM_URL.search(val)
            if m:
                return int(m.group(1))
    return None


def _channel_map_path() -> Path:
    raw = os.getenv("AGENTOS_CHANNEL_MAP", "").strip()
    return Path(raw if raw else "channel-map.yaml")


def _digest_payload(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class _StrictSafeLoader(yaml.SafeLoader):  # type: ignore[misc]
    pass


def _construct_unique_mapping(
    loader: _StrictSafeLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[object, object]:
    mapping: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            already = key in mapping
        except TypeError as exc:
            raise ValueError("unhashable_yaml_key") from exc
        if already:
            raise ValueError("duplicate_yaml_key")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _parse_channel_map(path_str: str, raw: str) -> ChannelMapSnapshot:
    def invalid(reason: str) -> ChannelMapSnapshot:
        return ChannelMapSnapshot(
            status="invalid",
            path=path_str,
            error=reason,
            digest=_digest_payload("invalid", path_str, reason, raw),
            user_to_github={},
            github_to_user={},
            repo_members={},
        )

    try:
        loaded = yaml.load(raw, Loader=_StrictSafeLoader)
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as exc:
        reason = "duplicate_yaml_key" if str(exc) == "duplicate_yaml_key" else "yaml_parse_error"
        return invalid(reason)
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        return invalid("yaml_root_not_mapping")

    has_users = "users" in loaded
    has_user_map = "user_map" in loaded
    if has_users and has_user_map:
        return invalid("duplicate_users_section")
    raw_users = loaded.get("users") if has_users else loaded.get("user_map")
    user_to_github: dict[str, str] = {}
    github_to_user: dict[str, str] = {}
    if raw_users is not None:
        if not isinstance(raw_users, dict):
            return invalid("invalid_users_mapping")
        for ws_user, gh_login in raw_users.items():
            if not isinstance(ws_user, str) or not isinstance(gh_login, str):
                return invalid("invalid_user_entry")
            ws_name = ws_user.strip()
            gh_name = gh_login.strip().lower()
            if not ws_name or not gh_name:
                return invalid("empty_user_entry")
            if ws_name in user_to_github:
                return invalid("duplicate_workspace_user")
            if gh_name in github_to_user:
                return invalid("duplicate_github_login")
            user_to_github[ws_name] = gh_name
            github_to_user[gh_name] = ws_name

    raw_repos = loaded.get("repositories")
    repo_members: dict[str, frozenset[str]] = {}
    if raw_repos is not None:
        if not isinstance(raw_repos, dict):
            return invalid("invalid_repositories_mapping")
        for repo_key, roles in raw_repos.items():
            if not isinstance(repo_key, str):
                return invalid("invalid_repository_key")
            norm_repo = repo_key.strip().lower()
            if not REPO_PATTERN.fullmatch(norm_repo):
                return invalid("invalid_repository_key")
            if norm_repo in repo_members:
                return invalid("duplicate_repository_key")
            members: set[str] = set()
            if roles is not None:
                if not isinstance(roles, dict):
                    return invalid("invalid_repository_roles")
                for role_name, entries in roles.items():
                    if role_name not in ROLE_KEYS:
                        return invalid("unknown_repository_role")
                    if entries is None:
                        continue
                    if not isinstance(entries, list):
                        return invalid("invalid_role_members")
                    for member in entries:
                        if not isinstance(member, str) or not member.strip():
                            return invalid("invalid_role_member_name")
                        members.add(member.strip())
            repo_members[norm_repo] = frozenset(members)

    canonical = json.dumps(
        {
            "users": sorted(user_to_github.items()),
            "repositories": {r: sorted(m) for r, m in sorted(repo_members.items())},
        },
        separators=(",", ":"),
    )
    return ChannelMapSnapshot(
        status="ok",
        path=path_str,
        error=None,
        digest=_digest_payload("ok", path_str, canonical),
        user_to_github=user_to_github,
        github_to_user=github_to_user,
        repo_members=repo_members,
    )


def load_channel_map() -> ChannelMapSnapshot:
    global _MAP_CACHE_KEY, _MAP_CACHE_VALUE
    path = _channel_map_path()
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError:
        with _MAP_LOCK:
            _MAP_CACHE_KEY = None
            _MAP_CACHE_VALUE = None
        return ChannelMapSnapshot(
            status="missing",
            path=resolved,
            error="channel_map_missing",
            digest=_digest_payload("missing", resolved),
            user_to_github={},
            github_to_user={},
            repo_members={},
        )
    except OSError:
        with _MAP_LOCK:
            _MAP_CACHE_KEY = None
            _MAP_CACHE_VALUE = None
        return ChannelMapSnapshot(
            status="invalid",
            path=resolved,
            error="channel_map_unreadable",
            digest=_digest_payload("invalid", resolved, "unreadable"),
            user_to_github={},
            github_to_user={},
            repo_members={},
        )

    content_hash = hashlib.sha256(raw_bytes).hexdigest()
    cache_key = (resolved, content_hash)
    with _MAP_LOCK:
        if _MAP_CACHE_KEY == cache_key and _MAP_CACHE_VALUE is not None:
            return _MAP_CACHE_VALUE
    try:
        raw = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        snap = ChannelMapSnapshot(
            status="invalid",
            path=resolved,
            error="channel_map_unreadable",
            digest=_digest_payload("invalid", resolved, "decode_error", content_hash),
            user_to_github={},
            github_to_user={},
            repo_members={},
        )
    else:
        snap = _parse_channel_map(resolved, raw)
    with _MAP_LOCK:
        _MAP_CACHE_KEY = cache_key
        _MAP_CACHE_VALUE = snap
    return snap


def repo_authorized(snapshot: ChannelMapSnapshot, username: str, repo: str) -> bool:
    if snapshot.status != "ok":
        return False
    return username in snapshot.repo_members.get(repo.lower(), frozenset())


def authorized_repos_for_user(snapshot: ChannelMapSnapshot, username: str) -> set[str]:
    if snapshot.status != "ok":
        return set()
    return {repo for repo, members in snapshot.repo_members.items() if username in members}


def _resolve_mapped_user_id(
    db: TxConn, ws: str, snap: ChannelMapSnapshot, github_login: str | None
) -> str | None:
    if snap.status != "ok" or not github_login:
        return None
    username = snap.github_to_user.get(github_login.strip().lower())
    if not username:
        return None
    row = db.execute(
        "SELECT id FROM users WHERE ws = %s AND username = %s",
        (ws, username),
    ).fetchone()
    return str(row["id"]) if row is not None else None


def _format_item_card(repo: str, item: Row, item_kind: str) -> str:
    label = "Pull Request" if item_kind == "pr" else "Issue"
    number = item["number"]
    title = str(item.get("title") or "").strip() or f"{label} #{number}"
    author = str((item.get("user") or {}).get("login") or "unknown")
    url = str(item.get("html_url") or f"https://github.com/{repo}/{'pull' if item_kind == 'pr' else 'issues'}/{number}")
    body = str(item.get("body") or "").strip()
    lines = [
        f"GitHub {label}: {repo}#{number} — {title}",
        f"Author: @{author}",
        f"URL: {url}",
    ]
    if body:
        lines.extend(["", body[:4000]])
    return "\n".join(lines)


def _format_comment_card(
    repo: str, item_number: int, item_kind: str, comment: Row, *, inline: bool
) -> str:
    label = "PR" if item_kind == "pr" else "Issue"
    author = str((comment.get("user") or {}).get("login") or "unknown")
    url = str(comment.get("html_url") or "")
    body = str(comment.get("body") or "").strip()
    header = f"GitHub {label} {repo}#{item_number} comment by @{author}"
    if inline:
        path = str(comment.get("path") or "").strip()
        line = comment.get("line") or comment.get("original_line")
        if path:
            loc = f"{path}:{line}" if line else path
            header = f"GitHub PR {repo}#{item_number} inline comment on `{loc}` by @{author}"
    lines = [header]
    if url:
        lines.append(f"URL: {url}")
    if body:
        lines.extend(["", body[:4000]])
    return "\n".join(lines)


def _format_mention_prompt(
    repo: str,
    item_number: int,
    item_kind: str,
    author_login: str,
    body: str,
    *,
    url: str = "",
    path: str = "",
    line: object = None,
) -> str:
    label = "Pull Request" if item_kind == "pr" else "Issue"
    header = f"GitHub {label} {repo}#{item_number} mention from @{author_login}"
    if path:
        loc = f"{path}:{line}" if line else path
        header += f" on `{loc}`"
    parts = [header]
    if url:
        parts.append(f"Source: {url}")
    parts.append("")
    parts.append(body.strip()[:6000])
    return "\n".join(parts)


def ensure_channel_thread(
    db: TxConn,
    store: Store,
    *,
    ws: str,
    repo: str,
    item: Row,
    snap: ChannelMapSnapshot,
    agent_id: str,
) -> tuple[str, str]:
    from .model_connections import resolve

    number = int(item["number"])
    existing = db.execute(
        """SELECT task, item_kind FROM channel_threads
           WHERE ws = %s AND provider = 'github' AND repo = %s AND item_number = %s""",
        (ws, repo, number),
    ).fetchone()
    if existing is not None:
        return str(existing["task"]), str(existing["item_kind"])

    item_kind = "pr" if "pull_request" in item else "issue"
    author_login = str((item.get("user") or {}).get("login") or "")
    mapped_owner = _resolve_mapped_user_id(db, ws, snap, author_login)
    if mapped_owner is not None:
        owner_id = mapped_owner
    else:
        ws_owner = db.execute(
            "SELECT id FROM users WHERE ws = %s AND id = 'owner'",
            (ws,),
        ).fetchone()
        if ws_owner is None:
            ws_owner = db.execute(
                "SELECT id FROM users WHERE ws = %s ORDER BY seq ASC LIMIT 1",
                (ws,),
            ).fetchone()
        assert ws_owner is not None
        owner_id = str(ws_owner["id"])

    base_agent = db.execute(
        "SELECT id FROM agents WHERE ws = %s AND id = %s",
        (ws, agent_id),
    ).fetchone()
    if base_agent is None:
        base_agent = one(
            db,
            """SELECT id FROM agents
               WHERE ws = %s
               ORDER BY (id = 'general') DESC, seq ASC LIMIT 1""",
            (ws,),
        )
    from .store_types import resolve_rollout_version

    chosen_aid = str(base_agent["id"])
    chosen_ver = resolve_rollout_version(
        db,
        ws,
        chosen_aid,
        user_id=owner_id,
        bucket_key=f"github:{repo}:{number}",
    )
    av = {"id": chosen_aid, "version": chosen_ver}
    model_name = str(
        resolve(db, ws, store.cfg.default_model, chosen_aid, version=chosen_ver)["model"]
    )
    raw_title = str(item.get("title") or "").strip() or f"#{number}"
    title = f"{repo} #{number}: {raw_title}"[:180]
    task_id = uid()
    thread_id = uid()
    now = time.time()
    item_created = _parse_iso_ts(item.get("created_at")) or now

    db.execute(
        """INSERT INTO tasks (
               id, thread_id, router_id, ws, owner, agent_id, version, model,
               title, status, question_id, created, rubric
           ) VALUES (%s, %s, 'main', %s, %s, %s, %s, %s, %s, 'completed', NULL, %s, NULL)""",
        (
            task_id,
            thread_id,
            ws,
            owner_id,
            av["id"],
            av["version"],
            model_name,
            title,
            now,
        ),
    )
    db.execute(
        """INSERT INTO task_members (member, task)
           VALUES (%s, %s)
           ON CONFLICT (member, task) DO NOTHING""",
        (owner_id, task_id),
    )
    db.execute(
        """INSERT INTO channel_threads (ws, provider, repo, item_number, item_kind, task, created)
           VALUES (%s, 'github', %s, %s, %s, %s, %s)""",
        (ws, repo, number, item_kind, task_id, now),
    )
    ingest_run = uid()
    db.execute(
        """INSERT INTO runs (
               id, task, ws, author, request_id, input, state, reasoning_effort, mode,
               requests_logged, trace_id, queued_at
           ) VALUES (%s, %s, %s, %s, %s, %s, 'completed', NULL, 'channel_ingest', TRUE, %s, %s)""",
        (
            ingest_run,
            task_id,
            ws,
            owner_id,
            f"ingest:github:{repo}:{number}",
            title,
            run_trace_id(ingest_run),
            now,
        ),
    )
    db.execute(
        """INSERT INTO messages (task, run, role, text, created, time_source)
           VALUES (%s, %s, 'external', %s, %s, 'external')""",
        (task_id, ingest_run, _format_item_card(repo, item, item_kind), item_created),
    )
    record(
        db,
        ingest_run,
        "queued",
        {"mode": "channel_ingest", "repo": repo, "item_number": number, "item_kind": item_kind},
    )
    record(db, ingest_run, "completed", {"mode": "channel_ingest"})
    return task_id, item_kind


def reconcile_revoked_channel_waits(
    store: _StoreExecutionMixin, *, db: TxConn | None = None
) -> int:
    with nullcontext(db) if db is not None else store.connection(True) as conn:
        if conn.execute("SELECT 1 FROM channel_threads LIMIT 1").fetchone() is None:
            return 0
        from . import peer_waits
        from .sandbox_journal import fence_revoked

        reconciled = 0
        chains = conn.execute(
            """SELECT DISTINCT b.task, r.ws, COALESCE(r.initiating_user, r.author) AS member
               FROM peer_barriers b JOIN channel_threads ct ON ct.task = b.task
               JOIN runs r ON r.id = COALESCE(b.successor, b.run)
               WHERE b.status != 'cancelled' AND r.state IN ('awaiting_children','queued')
               ORDER BY b.task"""
        ).fetchall()
        for chain in chains:
            task_id = str(chain["task"])
            member = str(chain["member"])
            if store.can_access_task(chain["ws"], member, task_id, db=conn):
                continue
            if not conn.execute(
                "SELECT id FROM tasks WHERE id = %s FOR UPDATE SKIP LOCKED", (task_id,)
            ).fetchone():
                continue
            fence_revoked(conn, task_id, member)
            peer_waits.invalidate(store, conn, task_id, "channel_access_revoked", member=member)
            store._recompute_task_status(conn, task_id)
            store.promote_next_deferred_channel_event(conn, task_id)
            reconciled += 1

        waits = conn.execute(
            """SELECT w.question, w.task, w.server, w.member, w.run AS wait_run,
                      COALESCE(w.agent_id, t.agent_id) AS eff_agent,
                      t.ws, t.thread_id, t.question_id, t.status,
                      tc.interrupt_id AS cp_interrupt_id
               FROM mcp_waits w
               JOIN tasks t ON t.id = w.task
               JOIN channel_threads ct ON ct.task = t.id
               LEFT JOIN thread_checkpoints tc
                   ON tc.task = w.task AND tc.agent_id = COALESCE(w.agent_id, t.agent_id)
               WHERE tc.interrupt_id IS NOT NULL OR t.status = 'waiting'
               ORDER BY w.task, w.seq"""
        ).fetchall()
        handled_pairs: set[tuple[str, str]] = set()
        for w in waits:
            task_id = str(w["task"])
            eff_agent = str(w["eff_agent"])
            if (task_id, eff_agent) in handled_pairs:
                continue
            ws = str(w["ws"])
            member = str(w["member"])
            if store.can_access_task(ws, member, task_id, db=conn):
                continue
            locked = conn.execute(
                "SELECT id, status, question_id, agent_id FROM tasks WHERE id = %s FOR UPDATE SKIP LOCKED",
                (task_id,),
            ).fetchone()
            if locked is None:
                continue
            active_qs = {
                str(q["question_id"])
                for q in store._active_pending_questions(conn, task_id, agent_id=eff_agent)
                if q.get("question_id")
            }
            if locked["question_id"] and str(locked["agent_id"]) == eff_agent:
                active_qs.add(str(locked["question_id"]))
            if str(w["question"]) not in active_qs:
                continue

            fence_revoked(conn, task_id, member)
            handled_pairs.add((task_id, eff_agent))
            conn.execute(
                """UPDATE mcp_waits
                   SET invalidated = TRUE
                   WHERE task = %s AND member = %s
                     AND COALESCE(agent_id, %s) = %s""",
                (task_id, member, str(locked["agent_id"]), eff_agent),
            )
            conn.execute(
                """UPDATE mcp_consents
                   SET verifier = %s, token_url = '', resource = ''
                   WHERE member = %s AND (thread = %s OR question = %s)""",
                (b"", member, str(w["thread_id"]), str(w["question"])),
            )
            conn.execute(
                "DELETE FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
                (task_id, eff_agent),
            )
            waiting_run = (
                conn.execute(
                    "SELECT * FROM runs WHERE id = %s AND state = 'waiting' FOR UPDATE",
                    (w["wait_run"],),
                ).fetchone()
                if w.get("wait_run")
                else None
            )
            if waiting_run is None:
                waiting_run = conn.execute(
                    """SELECT * FROM runs
                       WHERE task = %s AND COALESCE(agent_id, %s) = %s AND state = 'waiting'
                       ORDER BY seq DESC LIMIT 1 FOR UPDATE""",
                    (task_id, str(locked["agent_id"]), eff_agent),
                ).fetchone()
            if waiting_run is not None:
                sandbox_wait = bool(waiting_run.get("sandbox_target"))
                reason = "channel_access_revoked" if sandbox_wait else "mcp_connection_required"
                conn.execute(
                    """UPDATE runs
                       SET state = 'failed',
                           error_code = %s,
                           lease = NULL,
                           lease_until = NULL
                       WHERE id = %s""",
                    (reason, waiting_run["id"]),
                )
                if waiting_run.get("work_item_id"):
                    conn.execute(
                        "UPDATE task_work_items SET status = 'failed' WHERE id = %s AND run_id = %s",
                        (waiting_run["work_item_id"], waiting_run["id"]),
                    )
                    if waiting_run.get("batch_id"):
                        conn.execute(
                            """UPDATE task_work_items
                               SET status = 'cancelled', cancel_reason = 'dependency_failed'
                               WHERE batch_id = %s AND stage_index > %s
                                 AND status IN ('planning', 'pending', 'queued')""",
                            (waiting_run["batch_id"], int(waiting_run.get("stage_index") or 0)),
                        )
                store._publish_outcome(
                    conn,
                    dict(waiting_run),
                    "failed",
                    reason,
                    suppress_message=sandbox_wait,
                )
            else:
                store._recompute_task_status(conn, task_id)
            store.promote_next_deferred_channel_event(conn, task_id)
            reconciled += 1
        return reconciled


def _clamp_rate_delay(raw_delay: float) -> float | None:
    if not math.isfinite(raw_delay):
        return None
    return min(max(5.0, raw_delay), 3600.0)


def _rate_limit_delay(resp: httpx.Response, now: float) -> float:
    retry_after = resp.headers.get("retry-after")
    if retry_after:
        try:
            clamped = _clamp_rate_delay(float(retry_after))
            if clamped is not None:
                return clamped
        except ValueError:
            try:
                dt = parsedate_to_datetime(retry_after)
                clamped = _clamp_rate_delay(dt.timestamp() - now)
                if clamped is not None:
                    return clamped
            except (TypeError, ValueError):
                pass
    reset = resp.headers.get("x-ratelimit-reset")
    if reset:
        try:
            clamped = _clamp_rate_delay(float(reset) - now)
            if clamped is not None:
                return clamped
        except ValueError:
            pass
    return 60.0


def _iso_since(ts: float) -> str:
    return datetime.fromtimestamp(max(0.0, ts), UTC).isoformat().replace("+00:00", "Z")


def _body_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _validate_feed_entry(entry: object, *, feed: str) -> Row:
    if not isinstance(entry, dict):
        raise _TransientPollError("github_invalid_payload")
    if feed == "items":
        if not _is_positive_int(entry.get("number")):
            raise _TransientPollError("github_invalid_payload")
        if "title" not in entry or not isinstance(entry["title"], str):
            raise _TransientPollError("github_invalid_payload")
        body = entry.get("body")
        if body is not None and not isinstance(body, str):
            raise _TransientPollError("github_invalid_payload")
    else:
        if not _is_positive_int(entry.get("id")):
            raise _TransientPollError("github_invalid_payload")
        if _extract_item_number(entry) is None:
            raise _TransientPollError("github_invalid_payload")
        if "body" not in entry or not isinstance(entry["body"], str):
            raise _TransientPollError("github_invalid_payload")
    if "user" not in entry:
        raise _TransientPollError("github_invalid_payload")
    user = entry["user"]
    if user is not None and (
        not isinstance(user, dict)
        or not isinstance(user.get("login"), str)
        or not user["login"].strip()
    ):
        raise _TransientPollError("github_invalid_payload")
    if (
        _parse_iso_ts(entry.get("created_at")) is None
        or _parse_iso_ts(entry.get("updated_at")) is None
    ):
        raise _TransientPollError("github_invalid_payload")
    return entry


async def _get_feed_page(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    query: dict[str, str | int] | None,
    *,
    feed: str,
    id_key: str,
    now: float,
) -> tuple[list[Row], list[int], float | None, str | None]:
    try:
        resp = await client.get(url, headers=headers, params=query)
    except httpx.HTTPError as exc:
        raise _TransientPollError(str(exc)) from exc
    if resp.status_code == 429 or (
        resp.status_code == 403
        and (
            resp.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in resp.headers
        )
    ):
        raise _RateLimited(_rate_limit_delay(resp, now))
    if resp.status_code in (401, 403):
        raise _ChannelFatalError("channel_auth_failed")
    if resp.status_code == 404:
        raise _ChannelFatalError("channel_repo_unavailable")
    if resp.status_code >= 500 or not resp.is_success:
        raise _TransientPollError(f"github_http_{resp.status_code}")
    try:
        page = resp.json()
    except ValueError as exc:
        raise _TransientPollError("github_invalid_json") from exc
    if not isinstance(page, list):
        raise _TransientPollError("github_invalid_json")

    entries: list[Row] = []
    page_ids: list[int] = []
    page_max_ts: float | None = None
    for raw_entry in page:
        entry = _validate_feed_entry(raw_entry, feed=feed)
        entries.append(entry)
        page_ids.append(int(entry[id_key]))
        updated_ts = _parse_iso_ts(entry.get("updated_at"))
        if updated_ts is not None and (page_max_ts is None or updated_ts > page_max_ts):
            page_max_ts = updated_ts
    link = resp.headers.get("link", "")
    match = _NEXT_LINK.search(link)
    next_link = match.group(1) if match else None
    if next_link is not None:
        base_split = urlsplit(url)
        next_split = urlsplit(next_link)
        if (
            next_split.scheme.lower() != base_split.scheme.lower()
            or next_split.netloc.lower() != base_split.netloc.lower()
            or next_split.username is not None
            or next_split.password is not None
        ):
            raise _TransientPollError("github_invalid_pagination_link")
    return entries, page_ids, page_max_ts, next_link


async def _fetch_feed_windowed(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    base_params: dict[str, str | int],
    *,
    feed: str,
    id_key: str,
    initial_cursor: float,
    now: float,
) -> tuple[list[Row], float]:
    collected: dict[int, Row] = {}
    current_since = max(0.0, initial_cursor - 1.0)
    safe_cursor = initial_cursor
    next_url: str | None = url
    query: dict[str, str | int] | None = base_params | {"since": _iso_since(current_since)}
    offset_pages: list[tuple[str, dict[str, str | int] | None, list[int]]] = []
    cluster_max_ts: float | None = None
    drift_retries = 0
    requests_used = 0
    max_requests = 40

    while next_url is not None and requests_used < max_requests:
        req_url = next_url
        req_query = query
        entries, page_ids, page_max_ts, next_link = await _get_feed_page(
            client, req_url, headers, req_query, feed=feed, id_key=id_key, now=now
        )
        requests_used += 1
        for entry in entries:
            collected[int(entry[id_key])] = entry
        if page_max_ts is not None:
            cluster_max_ts = (
                page_max_ts if cluster_max_ts is None else max(cluster_max_ts, page_max_ts)
            )

        has_next = next_link is not None
        can_advance_window = page_max_ts is not None and (page_max_ts - 1.0) > current_since

        if not offset_pages:
            if not has_next:
                if page_max_ts is not None:
                    safe_cursor = max(safe_cursor, page_max_ts)
                break
            if can_advance_window and page_max_ts is not None:
                safe_cursor = max(safe_cursor, page_max_ts)
                current_since = page_max_ts - 1.0
                cluster_max_ts = None
                next_url = url
                query = base_params | {"since": _iso_since(current_since)}
                continue
            offset_pages.append((req_url, req_query, page_ids))
            next_url = next_link
            query = None
            continue

        # We are on page >= 2 of a same-second offset cluster.
        if has_next and not can_advance_window:
            offset_pages.append((req_url, req_query, page_ids))
            next_url = next_link
            query = None
            continue

        # Leaving or finishing the offset cluster: re-verify preceding pages' ordered IDs
        # so backward page-boundary shifts (even with zero duplicate IDs) are caught!
        drifted = False
        for prev_url, prev_query, expected_ids in offset_pages:
            if requests_used >= max_requests:
                drifted = True
                break
            v_entries, v_ids, _, _ = await _get_feed_page(
                client, prev_url, headers, prev_query, feed=feed, id_key=id_key, now=now
            )
            requests_used += 1
            for entry in v_entries:
                collected[int(entry[id_key])] = entry
            if v_ids != expected_ids:
                drifted = True
                break

        if drifted:
            if drift_retries < 3 and requests_used < max_requests:
                drift_retries += 1
                offset_pages.clear()
                cluster_max_ts = None
                next_url = url
                query = base_params | {"since": _iso_since(current_since)}
                continue
            # Churn persisted or budget reached: keep safe_cursor at the verified boundary.
            break

        if not has_next:
            if cluster_max_ts is not None:
                safe_cursor = max(safe_cursor, cluster_max_ts)
            break

        assert page_max_ts is not None
        safe_cursor = max(safe_cursor, page_max_ts)
        current_since = page_max_ts - 1.0
        offset_pages.clear()
        cluster_max_ts = None
        next_url = url
        query = base_params | {"since": _iso_since(current_since)}

    return list(collected.values()), safe_cursor


@dataclass(frozen=True)
class _GitHubStatus:
    state: str | None
    updated: float
    changed: float


def _github_status(item: Row, *, detail: bool = False) -> _GitHubStatus | None:
    updated = _parse_iso_ts(item.get("updated_at"))
    state = item.get("state")
    if updated is None or state not in ("open", "closed"):
        return None
    changed = updated
    if state == "closed":
        changed = _parse_iso_ts(item.get("closed_at")) or updated
        if detail or "pull_request" in item:
            pr = item if detail else item.get("pull_request")
            if not isinstance(pr, dict):
                return None
            merged = _parse_iso_ts(pr.get("merged_at"))
            if merged or pr.get("merged") is True:
                state, changed = "merged", merged or changed
            elif pr.get("merged") is not False and (
                "merged_at" not in pr or pr["merged_at"] is not None
            ):
                # A closed item without merge metadata needs the PR detail endpoint.
                state = None
    return _GitHubStatus(state, updated, changed)


def _sync_github_status(
    db: TxConn, ws: str, repo: str, number: int, snapshot: _GitHubStatus
) -> None:
    row = db.execute(
        """SELECT task, item_kind, github_state, github_updated_at, github_refresh_after
           FROM channel_threads
           WHERE ws=%s AND provider='github' AND repo=%s AND item_number=%s
           FOR UPDATE""",
        (ws, repo, number),
    ).fetchone()
    if row is None:
        return
    previous = row["github_state"]
    updated = row["github_updated_at"]
    if updated is not None and snapshot.updated < updated:
        return
    state = snapshot.state
    if state is None:
        if updated is None or snapshot.updated > updated or (
            previous == "open" and row["github_refresh_after"] is None
        ):
            db.execute(
                """UPDATE channel_threads SET github_refresh_after=0, github_updated_at=%s
                   WHERE task=%s""",
                (snapshot.updated, row["task"]),
            )
        return
    if previous == state and updated == snapshot.updated and row["github_refresh_after"] is None:
        return
    if previous == "merged" and state != "merged":
        return
    db.execute(
        """UPDATE channel_threads SET github_state=%s, github_updated_at=%s,
           github_refresh_after=NULL WHERE task=%s""",
        (state, snapshot.updated, row["task"]),
    )
    if state == previous or (previous is None and state == "open"):
        return
    action = "reopened" if state == "open" else state
    kind = "PR" if row["item_kind"] == "pr" else "Issue"
    path = "pull" if kind == "PR" else "issues"
    text = f"GitHub {kind} {repo}#{number} {action}\nURL: https://github.com/{repo}/{path}/{number}"
    db.execute(
        """INSERT INTO messages (task, run, role, text, created, time_source)
           SELECT task, id, 'external', %s, %s, 'external'
           FROM runs WHERE task=%s AND mode='channel_ingest' ORDER BY seq LIMIT 1""",
        (text, snapshot.changed, row["task"]),
    )


async def _fetch_single_item(
    client: httpx.AsyncClient,
    base: str,
    repo: str,
    number: int,
    headers: dict[str, str],
    now: float,
    *,
    pull: bool = False,
) -> Row | None:
    endpoint = "pulls" if pull else "issues"
    try:
        resp = await client.get(f"{base}/repos/{repo}/{endpoint}/{number}", headers=headers)
    except httpx.HTTPError as exc:
        raise _TransientPollError(str(exc)) from exc
    if resp.status_code == 429 or (
        resp.status_code == 403
        and (
            resp.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in resp.headers
        )
    ):
        raise _RateLimited(_rate_limit_delay(resp, now))
    if resp.status_code in (401, 403):
        raise _ChannelFatalError("channel_auth_failed")
    if resp.status_code == 404:
        return None
    if resp.status_code >= 500 or not resp.is_success:
        raise _TransientPollError(f"github_http_{resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise _TransientPollError("github_invalid_json") from exc
    if pull:
        if not isinstance(data, dict) or data.get("number") != number:
            raise _TransientPollError("github_invalid_payload")
        return data
    validated = _validate_feed_entry(data, feed="items")
    if int(validated["number"]) != number:
        raise _TransientPollError("github_invalid_payload")
    return validated


class _StaleChannelLeaseError(Exception):
    """Internal rollback sentinel when a Channel lease expired or changed before commit."""


class ChannelPoller:
    def __init__(
        self,
        store: Store,
        client: httpx.AsyncClient,
        *,
        decision_http: httpx.AsyncClient | None = None,
    ) -> None:
        self.store = store
        self.client = client
        self.decision_http = decision_http if decision_http is not None else client

    async def _triage_non_actionable_comments(
        self,
        *,
        channel: Row,
        comments: list[tuple[str, str, Row]],
        existing_evals: set[tuple[str, str]],
        snap: ChannelMapSnapshot,
    ) -> set[tuple[str, str]]:
        if snap.status != "ok":
            return set()
        ws = str(channel["ws"])
        trigger_handle = str(channel["trigger_handle"])
        events_enabled: set[str] = channel["events"]
        if not ({"issue_mention", "pr_mention"} & events_enabled):
            return set()
        candidates: list[tuple[str, str, int, str, str]] = []
        for repo, prefix, comment in comments:
            if len(candidates) >= 8:
                break
            number = _extract_item_number(comment)
            comment_id = comment.get("id")
            if number is None or comment_id is None:
                continue
            if prefix == "pull_comment" and "pr_mention" not in events_enabled:
                continue
            body = str(comment.get("body") or "")
            eval_key = f"eval:{prefix}:{comment_id}:{_body_digest(body)}"
            if (repo, eval_key) in existing_evals:
                continue
            if not matches_trigger(body, trigger_handle):
                continue
            author_login = str((comment.get("user") or {}).get("login") or "").strip().lower()
            if author_login not in snap.github_to_user:
                continue
            stripped = _strip_trigger_for_triage(body, trigger_handle)
            if len(stripped) > 280:
                continue
            candidates.append((repo, prefix, number, author_login, eval_key))
        if not candidates:
            return set()

        sem = asyncio.Semaphore(4)
        body_by_key: dict[tuple[str, str], str] = {}
        for repo, prefix, comment in comments:
            cid = comment.get("id")
            if cid is not None:
                raw_b = str(comment.get("body") or "")
                ek = f"eval:{prefix}:{cid}:{_body_digest(raw_b)}"
                if any(c[0] == repo and c[4] == ek for c in candidates):
                    body_by_key[(repo, ek)] = _HTML_COMMENT.sub("", raw_b).strip()[:500]

        async def _eval_one(
            repo: str, prefix: str, number: int, author_login: str, eval_key: str
        ) -> tuple[str, str] | None:
            cleaned_body = body_by_key.get((repo, eval_key), "")
            async with sem:
                res = await evaluate_workspace_decisions(
                    self.store,
                    self.decision_http,
                    ws=ws,
                    input_text=(
                        f"GitHub {prefix} on {repo}#{number} by @{author_login}:\n{cleaned_body}"
                    ),
                    questions={
                        "triage": {
                            "type": "choice",
                            "instructions": (
                                "Classify whether this @mention comment requests an action or "
                                "answer from the agent, or is purely a non-actionable polite "
                                "acknowledgement."
                            ),
                            "criteria": {
                                "actionable_request": (
                                    "Asks a question, requests a code review, fix, check, merge, "
                                    "or explanation, reports a problem, or gives an instruction."
                                ),
                                "non_actionable_ack": (
                                    "Purely polite social acknowledgement or sign-off (such as "
                                    "thanks, thank you, LGTM, awesome, looks great) requiring zero "
                                    "agent reply or follow-up work."
                                ),
                            },
                        }
                    },
                    purpose="channel_mention_triage",
                )
            if res is None:
                return None
            ans = res.choices.get("triage")
            if (
                ans is not None
                and ans.choice == "non_actionable_ack"
                and ans.confidence >= 0.85
            ):
                return (repo, eval_key)
            return None

        results = await asyncio.gather(*(_eval_one(*c) for c in candidates))
        return {item for item in results if item is not None}

    def _housekeeping(self) -> None:
        def _step() -> None:
            with self.store.connection(True) as db:
                reconcile_revoked_channel_waits(self.store, db=db)
                self.store.promote_next_deferred_channel_event(db)

        run_with_db_retry(_step)

    def _claim_channel(self) -> Row | None:
        def _step() -> Row | None:
            now = poll_clock()
            wall_now = time.time()
            with self.store.connection(True) as db:
                row = db.execute(
                    """SELECT * FROM event_channels
                       WHERE enabled = TRUE AND error IS NULL AND next_due <= %s
                         AND (lease IS NULL OR lease_until < %s)
                       ORDER BY next_due ASC, created ASC, id ASC
                       FOR UPDATE SKIP LOCKED
                       LIMIT 1""",
                    (now, wall_now),
                ).fetchone()
                if row is None:
                    return None
                lease = uid()
                db.execute(
                    "UPDATE event_channels SET lease = %s, lease_until = %s WHERE id = %s",
                    (lease, wall_now + 120.0, row["id"]),
                )
                cursors = {
                    (str(c["repo"]), str(c["feed"])): (
                        float(c["baseline_ts"]),
                        float(c["cursor_ts"]),
                    )
                    for c in db.execute(
                        "SELECT repo, feed, baseline_ts, cursor_ts FROM channel_cursors WHERE channel = %s",
                        (row["id"],),
                    ).fetchall()
                }
                ev_val = row["events"]
                rep_val = row["repositories"]
                return {
                    "id": str(row["id"]),
                    "ws": str(row["ws"]),
                    "provider": str(row["provider"]),
                    "name": str(row["name"]),
                    "agent_id": str(row["agent_id"]),
                    "trigger_handle": str(row["trigger_handle"]),
                    "events": set(ev_val)
                    if isinstance(ev_val, list)
                    else set(json.loads(str(ev_val))),
                    "repositories": [str(x) for x in rep_val]
                    if isinstance(rep_val, list)
                    else list(json.loads(str(rep_val))),
                    "secret": bytes(row["secret"]),
                    "secret_revision": str(row["secret_revision"]),
                    "interval_seconds": int(row["interval_seconds"]),
                    "lease": lease,
                    "cursors": cursors,
                    "now": now,
                }

        return run_with_db_retry(_step)

    def _existing_threads(
        self, ws: str, repos: list[str]
    ) -> dict[tuple[str, int], tuple[bool, float | None]]:
        if not repos:
            return {}
        placeholders = ",".join("%s" for _ in repos)
        with self.store.connection() as db:
            rows = db.execute(
                f"""SELECT repo, item_number, item_kind, github_refresh_after AS due
                    FROM channel_threads
                    WHERE ws = %s AND provider = 'github' AND repo IN ({placeholders})
                    ORDER BY due, repo, item_number""",
                (ws, *repos),
            ).fetchall()
        return {
            (str(r["repo"]), int(r["item_number"])): (r["item_kind"] == "pr", r["due"])
            for r in rows
        }

    def _existing_eval_keys(self, ws: str, repos: list[str]) -> set[tuple[str, str]]:
        if not repos:
            return set()
        placeholders = ",".join("%s" for _ in repos)
        with self.store.connection() as db:
            rows = db.execute(
                f"""SELECT repo, event_key
                    FROM channel_events
                    WHERE ws = %s AND provider = 'github' AND repo IN ({placeholders})
                      AND event_key LIKE 'eval:%%'""",
                (ws, *repos),
            ).fetchall()
        return {(str(r["repo"]), str(r["event_key"])) for r in rows}

    def _pending_parent_retries(self, ws: str, repos: list[str]) -> list[tuple[str, str, Row]]:
        if not repos:
            return []
        placeholders = ",".join("%s" for _ in repos)
        with self.store.connection() as db:
            rows = db.execute(
                f"""SELECT repo, deferred_prompt
                    FROM channel_events
                    WHERE ws = %s AND provider = 'github' AND repo IN ({placeholders})
                      AND event_key LIKE 'retry_parent:%%'
                      AND deferred_task IS NULL AND deferred_prompt IS NOT NULL
                    ORDER BY created ASC, seq ASC
                    LIMIT 20""",
                (ws, *repos),
            ).fetchall()
        pending: list[tuple[str, str, Row]] = []
        for r in rows:
            try:
                payload = json.loads(str(r["deferred_prompt"]))
            except ValueError:
                continue
            if (
                isinstance(payload, dict)
                and isinstance(payload.get("feed_prefix"), str)
                and isinstance(payload.get("comment"), dict)
            ):
                pending.append((str(r["repo"]), payload["feed_prefix"], payload["comment"]))
        return pending

    def _record_error(self, channel: Row, code: str) -> None:
        def _step() -> None:
            with suppress(_StaleChannelLeaseError), self.store.connection(True) as db:
                fence = db.execute(
                    """SELECT secret_revision, enabled, lease, lease_until
                       FROM event_channels
                       WHERE id = %s
                       FOR UPDATE""",
                    (channel["id"],),
                ).fetchone()
                wall_now = time.time()
                if (
                    fence is None
                    or not fence["enabled"]
                    or fence["lease"] != channel["lease"]
                    or fence["secret_revision"] != channel["secret_revision"]
                    or fence["lease_until"] is None
                    or float(fence["lease_until"]) <= wall_now
                ):
                    return
                updated = db.execute(
                    """UPDATE event_channels
                       SET error = %s, lease = NULL, lease_until = NULL
                       WHERE id = %s AND lease = %s AND secret_revision = %s
                         AND enabled = TRUE""",
                    (code, channel["id"], channel["lease"], channel["secret_revision"]),
                ).rowcount
                if updated != 1 or time.time() >= float(fence["lease_until"]):
                    raise _StaleChannelLeaseError

        run_with_db_retry(_step)
        emit_otlp_log(
            event_name="agentos.channel.error",
            severity="ERROR",
            body={
                "channel_id": str(channel.get("id") or ""),
                "channel_name": str(channel.get("name") or ""),
                "workspace": str(channel.get("ws") or ""),
                "error": code,
            },
        )

    def _backoff(self, channel: Row, delay: float) -> None:
        def _step() -> None:
            next_due = poll_clock() + delay
            with suppress(_StaleChannelLeaseError), self.store.connection(True) as db:
                fence = db.execute(
                    """SELECT enabled, lease, lease_until
                       FROM event_channels
                       WHERE id = %s
                       FOR UPDATE""",
                    (channel["id"],),
                ).fetchone()
                wall_now = time.time()
                if (
                    fence is None
                    or not fence["enabled"]
                    or fence["lease"] != channel["lease"]
                    or fence["lease_until"] is None
                    or float(fence["lease_until"]) <= wall_now
                ):
                    return
                updated = db.execute(
                    """UPDATE event_channels
                       SET next_due = %s, lease = NULL, lease_until = NULL
                       WHERE id = %s AND lease = %s AND enabled = TRUE""",
                    (next_due, channel["id"], channel["lease"]),
                ).rowcount
                if updated != 1 or time.time() >= float(fence["lease_until"]):
                    raise _StaleChannelLeaseError

        run_with_db_retry(_step)
        emit_otlp_log(
            event_name="agentos.channel.backoff",
            severity="WARN",
            body={
                "channel_id": str(channel.get("id") or ""),
                "channel_name": str(channel.get("name") or ""),
                "workspace": str(channel.get("ws") or ""),
                "delay_seconds": round(delay, 2),
            },
        )

    def _commit_poll(
        self,
        channel: Row,
        new_items: list[tuple[str, Row]],
        fetched_parents: dict[tuple[str, int], Row],
        comments: list[tuple[str, str, Row]],
        new_cursors: dict[tuple[str, str], float],
        stale_retry_keys: list[tuple[str, str]] | None = None,
        *,
        statuses: dict[tuple[str, int], _GitHubStatus] | None = None,
        retry_details: list[tuple[str, int]] | None = None,
        ignored_eval_keys: set[tuple[str, str]] | None = None,
    ) -> None:
        ignored_set = set(ignored_eval_keys or ())

        def _step() -> None:
            snap = load_channel_map()
            ws = str(channel["ws"])
            trigger_handle = str(channel["trigger_handle"])
            events: set[str] = channel["events"]
            agent_id = str(channel["agent_id"])
            now = poll_clock()
            with suppress(_StaleChannelLeaseError), self.store.connection(True) as db:
                fence = db.execute(
                    """SELECT secret_revision, enabled, lease, lease_until
                       FROM event_channels
                       WHERE id = %s
                       FOR UPDATE""",
                    (channel["id"],),
                ).fetchone()
                wall_now = time.time()
                if (
                    fence is None
                    or not fence["enabled"]
                    or fence["lease"] != channel["lease"]
                    or fence["lease_until"] is None
                    or float(fence["lease_until"]) <= wall_now
                ):
                    return

                def dispatch_or_defer(
                    repo: str,
                    task_id: str,
                    dispatch_key: str,
                    author_id: str,
                    prompt: str,
                ) -> None:
                    inserted = db.execute(
                        """INSERT INTO channel_events (
                               ws, provider, repo, event_key,
                               deferred_task, deferred_author, deferred_prompt, created
                           ) VALUES (%s, 'github', %s, %s, NULL, NULL, NULL, %s)
                           ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                        (ws, repo, dispatch_key, wall_now),
                    ).rowcount
                    if not inserted:
                        return
                    db.execute("SELECT id FROM tasks WHERE id = %s FOR UPDATE", (task_id,))
                    has_backlog = (
                        db.execute(
                            """SELECT 1 FROM channel_events
                               WHERE deferred_task = %s AND deferred_prompt IS NOT NULL LIMIT 1""",
                            (task_id,),
                        ).fetchone()
                        is not None
                    )
                    if not has_backlog and self.store.task_is_idle(db, task_id):
                        self.store.enqueue_channel_run(
                            db,
                            ws=ws,
                            task_id=task_id,
                            author_id=author_id,
                            request_id=f"ch:github:{repo}:{dispatch_key}",
                            prompt=prompt,
                            source_meta={"channel_event": dispatch_key, "repo": repo},
                        )
                    else:
                        db.execute(
                            """UPDATE channel_events
                               SET deferred_task = %s, deferred_author = %s, deferred_prompt = %s
                               WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                            (task_id, author_id, prompt, ws, repo, dispatch_key),
                        )

                for repo, item in new_items:
                    number = int(item["number"])
                    db.execute(
                        """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                           VALUES (%s, 'github', %s, %s, %s)
                           ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                        (ws, repo, f"item:{number}", wall_now),
                    )
                    task_id, item_kind = ensure_channel_thread(
                        db,
                        self.store,
                        ws=ws,
                        repo=repo,
                        item=item,
                        snap=snap,
                        agent_id=agent_id,
                    )
                    body = str(item.get("body") or "")
                    eval_key = f"eval:item:{number}:{_body_digest(body)}"
                    eval_new = db.execute(
                        """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                           VALUES (%s, 'github', %s, %s, %s)
                           ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                        (ws, repo, eval_key, wall_now),
                    ).rowcount
                    want_event = "pr_mention" if item_kind == "pr" else "issue_mention"
                    if eval_new and want_event in events and matches_trigger(body, trigger_handle):
                        author_login = str((item.get("user") or {}).get("login") or "")
                        author_id = _resolve_mapped_user_id(db, ws, snap, author_login)
                        if author_id is not None:
                            prompt = _format_mention_prompt(
                                repo,
                                number,
                                item_kind,
                                author_login,
                                body,
                                url=str(item.get("html_url") or ""),
                            )
                            dispatch_or_defer(
                                repo, task_id, f"dispatch:item:{number}", author_id, prompt
                            )

                for repo, feed_prefix, comment in comments:
                    item_num = _extract_item_number(comment)
                    if item_num is None:
                        continue
                    comment_id = comment.get("id")
                    if comment_id is None:
                        continue
                    body = str(comment.get("body") or "")
                    author_login = str((comment.get("user") or {}).get("login") or "")
                    author_id = _resolve_mapped_user_id(db, ws, snap, author_login)
                    has_mention = matches_trigger(body, trigger_handle)
                    eval_key = f"eval:{feed_prefix}:{comment_id}:{_body_digest(body)}"
                    retry_key = f"retry_parent:{feed_prefix}:{comment_id}"

                    existing_thread = db.execute(
                        """SELECT task, item_kind FROM channel_threads
                           WHERE ws = %s AND provider = 'github' AND repo = %s AND item_number = %s""",
                        (ws, repo, item_num),
                    ).fetchone()

                    if existing_thread is not None:
                        db.execute(
                            """UPDATE channel_events SET deferred_prompt = NULL
                               WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                            (ws, repo, retry_key),
                        )
                        eval_new = db.execute(
                            """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                               VALUES (%s, 'github', %s, %s, %s)
                               ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                            (ws, repo, eval_key, wall_now),
                        ).rowcount
                        task_id = str(existing_thread["task"])
                        item_kind = str(existing_thread["item_kind"])
                    else:
                        already_evaluated = (
                            db.execute(
                                """SELECT 1 FROM channel_events
                                   WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s LIMIT 1""",
                                (ws, repo, eval_key),
                            ).fetchone()
                            is not None
                        )
                        if already_evaluated:
                            db.execute(
                                """UPDATE channel_events SET deferred_prompt = NULL
                                   WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                                (ws, repo, retry_key),
                            )
                            continue
                        if not has_mention or author_id is None:
                            db.execute(
                                """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                                   VALUES (%s, 'github', %s, %s, %s)
                                   ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                                (ws, repo, eval_key, wall_now),
                            )
                            db.execute(
                                """UPDATE channel_events SET deferred_prompt = NULL
                                   WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                                (ws, repo, retry_key),
                            )
                            continue
                        if feed_prefix == "pull_comment" and "pr_mention" not in events:
                            db.execute(
                                """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                                   VALUES (%s, 'github', %s, %s, %s)
                                   ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                                (ws, repo, eval_key, wall_now),
                            )
                            db.execute(
                                """UPDATE channel_events SET deferred_prompt = NULL
                                   WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                                (ws, repo, retry_key),
                            )
                            continue
                        if (repo, eval_key) in ignored_set:
                            db.execute(
                                """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                                   VALUES (%s, 'github', %s, %s, %s),
                                          (%s, 'github', %s, %s, %s)
                                   ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                                (
                                    ws,
                                    repo,
                                    eval_key,
                                    wall_now,
                                    ws,
                                    repo,
                                    f"ignored_non_actionable:{feed_prefix}:{comment_id}",
                                    wall_now,
                                ),
                            )
                            db.execute(
                                """UPDATE channel_events SET deferred_prompt = NULL
                                   WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                                (ws, repo, retry_key),
                            )
                            continue
                        parent_item = fetched_parents.get((repo, item_num))
                        if parent_item is None:
                            db.execute(
                                """INSERT INTO channel_events (
                                       ws, provider, repo, event_key,
                                       deferred_task, deferred_author, deferred_prompt, created
                                   ) VALUES (%s, 'github', %s, %s, NULL, NULL, %s, %s)
                                   ON CONFLICT (ws, provider, repo, event_key) DO UPDATE
                                   SET deferred_task = NULL,
                                       deferred_author = NULL,
                                       deferred_prompt = EXCLUDED.deferred_prompt,
                                       created = EXCLUDED.created""",
                                (
                                    ws,
                                    repo,
                                    retry_key,
                                    json.dumps({"feed_prefix": feed_prefix, "comment": comment}),
                                    wall_now,
                                ),
                            )
                            continue
                        db.execute(
                            """UPDATE channel_events SET deferred_prompt = NULL
                               WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s""",
                            (ws, repo, retry_key),
                        )
                        eval_new = db.execute(
                            """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                               VALUES (%s, 'github', %s, %s, %s)
                               ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                            (ws, repo, eval_key, wall_now),
                        ).rowcount
                        item_kind = "pr" if "pull_request" in parent_item else "issue"
                        want_event = "pr_mention" if item_kind == "pr" else "issue_mention"
                        if not eval_new or want_event not in events:
                            continue
                        task_id, item_kind = ensure_channel_thread(
                            db,
                            self.store,
                            ws=ws,
                            repo=repo,
                            item=parent_item,
                            snap=snap,
                            agent_id=agent_id,
                        )

                    msg_key = f"{feed_prefix}:{comment_id}"
                    inserted_msg = db.execute(
                        """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                           VALUES (%s, 'github', %s, %s, %s)
                           ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                        (ws, repo, msg_key, wall_now),
                    ).rowcount
                    if inserted_msg:
                        anchor_run = db.execute(
                            "SELECT id FROM runs WHERE task = %s ORDER BY seq DESC LIMIT 1",
                            (task_id,),
                        ).fetchone()
                        if anchor_run is not None:
                            comment_ts = _parse_iso_ts(comment.get("created_at")) or wall_now
                            db.execute(
                                """INSERT INTO messages (task, run, role, text, created, time_source)
                                   VALUES (%s, %s, 'external', %s, %s, 'external')""",
                                (
                                    task_id,
                                    anchor_run["id"],
                                    _format_comment_card(
                                        repo,
                                        item_num,
                                        item_kind,
                                        comment,
                                        inline=(feed_prefix == "pull_comment"),
                                    ),
                                    comment_ts,
                                ),
                            )

                    want_event = "pr_mention" if item_kind == "pr" else "issue_mention"
                    if (
                        eval_new
                        and has_mention
                        and want_event in events
                        and author_id is not None
                        and (repo, eval_key) in ignored_set
                    ):
                        db.execute(
                            """INSERT INTO channel_events (ws, provider, repo, event_key, created)
                               VALUES (%s, 'github', %s, %s, %s)
                               ON CONFLICT (ws, provider, repo, event_key) DO NOTHING""",
                            (
                                ws,
                                repo,
                                f"ignored_non_actionable:{feed_prefix}:{comment_id}",
                                wall_now,
                            ),
                        )
                    elif eval_new and has_mention and want_event in events and author_id is not None:
                        prompt = _format_mention_prompt(
                            repo,
                            item_num,
                            item_kind,
                            author_login,
                            body,
                            url=str(comment.get("html_url") or ""),
                            path=str(comment.get("path") or "")
                            if feed_prefix == "pull_comment"
                            else "",
                            line=(
                                comment.get("line") or comment.get("original_line")
                                if feed_prefix == "pull_comment"
                                else None
                            ),
                        )
                        dispatch_or_defer(
                            repo,
                            task_id,
                            f"dispatch:{feed_prefix}:{comment_id}",
                            author_id,
                            prompt,
                        )

                for repo, retry_key in sorted(stale_retry_keys or ()):
                    db.execute(
                        """DELETE FROM channel_events
                           WHERE ws = %s AND provider = 'github' AND repo = %s AND event_key = %s
                             AND deferred_task IS NULL""",
                        (ws, repo, retry_key),
                    )
                for (repo, number), snapshot in sorted((statuses or {}).items()):
                    _sync_github_status(db, ws, repo, number, snapshot)
                for repo, number in sorted(set(retry_details or ())):
                    db.execute(
                        """UPDATE channel_threads SET github_refresh_after=%s
                           WHERE ws=%s AND provider='github' AND repo=%s AND item_number=%s""",
                        (now + 300, ws, repo, number),
                    )
                for (repo, feed), cursor_ts in sorted(new_cursors.items()):
                    db.execute(
                        """UPDATE channel_cursors
                           SET cursor_ts = GREATEST(cursor_ts, %s)
                           WHERE channel = %s AND repo = %s AND feed = %s""",
                        (cursor_ts, channel["id"], repo, feed),
                    )
                wall_finish = time.time()
                final_updated = db.execute(
                    """UPDATE event_channels
                       SET lease = NULL, lease_until = NULL, last_sync = %s, next_due = %s, error = NULL
                       WHERE id = %s AND lease = %s AND enabled = TRUE AND lease_until > %s""",
                    (
                        now,
                        now + float(channel["interval_seconds"]),
                        channel["id"],
                        channel["lease"],
                        wall_finish,
                    ),
                ).rowcount
                if final_updated != 1:
                    raise _StaleChannelLeaseError

        run_with_db_retry(_step)

    async def once(self) -> bool:
        await asyncio.to_thread(self._housekeeping)
        channel = await asyncio.to_thread(self._claim_channel)
        if channel is None:
            return False
        try:
            token = decrypt_secret(channel["secret"], context="event_channels").strip()
        except (InvalidToken, UnicodeDecodeError, Problem):
            await asyncio.to_thread(self._record_error, channel, "channel_secret_invalid")
            return True
        if not is_valid_ascii_token(token):
            await asyncio.to_thread(self._record_error, channel, "channel_secret_invalid")
            return True

        base = github_api()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        now = float(channel["now"])
        cursors: dict[tuple[str, str], tuple[float, float]] = channel["cursors"]
        new_items: list[tuple[str, Row]] = []
        new_item_keys: set[tuple[str, int]] = set()
        raw_comments: list[tuple[float, int, str, str, Row]] = []
        new_cursors: dict[tuple[str, str], float] = {}

        statuses: dict[tuple[str, int], _GitHubStatus] = {}
        retry_details: list[tuple[str, int]] = []
        existing_threads = await asyncio.to_thread(
            self._existing_threads, channel["ws"], channel["repositories"]
        )
        try:
            for repo in channel["repositories"]:
                items_base, items_cur = cursors.get((repo, "items"), (now, now))
                fetched_items, safe_items_ts = await _fetch_feed_windowed(
                    self.client,
                    f"{base}/repos/{repo}/issues",
                    headers,
                    {
                        "state": "all",
                        "sort": "updated",
                        "direction": "asc",
                        "per_page": 100,
                    },
                    feed="items",
                    id_key="number",
                    initial_cursor=items_cur,
                    now=now,
                )
                for item in fetched_items:
                    key = (repo, int(item["number"]))
                    created_ts = _parse_iso_ts(item.get("created_at"))
                    if created_ts is not None and created_ts >= items_base and item.get("number"):
                        new_items.append((repo, item))
                        new_item_keys.add(key)
                    if key not in existing_threads and key not in new_item_keys:
                        continue
                    if snapshot := _github_status(item):
                        statuses[key] = snapshot
                new_cursors[(repo, "items")] = safe_items_ts

                for feed, path_suffix, prefix in (
                    ("issue_comments", "issues/comments", "issue_comment"),
                    ("pull_comments", "pulls/comments", "pull_comment"),
                ):
                    c_base, c_cur = cursors.get((repo, feed), (now, now))
                    fetched_comments, safe_c_ts = await _fetch_feed_windowed(
                        self.client,
                        f"{base}/repos/{repo}/{path_suffix}",
                        headers,
                        {
                            "sort": "updated",
                            "direction": "asc",
                            "per_page": 100,
                        },
                        feed=feed,
                        id_key="id",
                        initial_cursor=c_cur,
                        now=now,
                    )
                    for comment in fetched_comments:
                        created_ts = _parse_iso_ts(comment.get("created_at"))
                        if created_ts is not None and created_ts >= c_base:
                            cid = int(comment.get("id") or 0)
                            raw_comments.append((created_ts, cid, repo, prefix, comment))
                    new_cursors[(repo, feed)] = safe_c_ts

            retry_comments = await asyncio.to_thread(
                self._pending_parent_retries, channel["ws"], channel["repositories"]
            )
            stale_retry_keys: list[tuple[str, str]] = []
            seen_comment_keys = {
                (repo, prefix, int(comment["id"]))
                for _, _, repo, prefix, comment in raw_comments
            }
            for repo, prefix, comment in retry_comments:
                cid = int(comment.get("id") or 0)
                retry_feed = "issue_comments" if prefix == "issue_comment" else "pull_comments"
                c_base, _ = cursors.get((repo, retry_feed), (now, now))
                created_ts = _parse_iso_ts(comment.get("created_at"))
                if created_ts is None or created_ts < c_base:
                    stale_retry_keys.append((repo, f"retry_parent:{prefix}:{cid}"))
                    continue
                if (repo, prefix, cid) in seen_comment_keys:
                    continue
                raw_comments.append((created_ts, cid, repo, prefix, comment))
                seen_comment_keys.add((repo, prefix, cid))

            raw_comments.sort(key=lambda entry: (entry[0], entry[1]))
            comments = [(repo, prefix, comment) for _, _, repo, prefix, comment in raw_comments]

            existing_evals = await asyncio.to_thread(
                self._existing_eval_keys, channel["ws"], channel["repositories"]
            )
            snap = load_channel_map()
            ignored_eval_keys = await self._triage_non_actionable_comments(
                channel=channel,
                comments=comments,
                existing_evals=existing_evals,
                snap=snap,
            )
            fetched_parents: dict[tuple[str, int], Row] = {}
            missed_parents: set[tuple[str, int]] = set()
            trigger_handle = str(channel["trigger_handle"])
            events_enabled: set[str] = channel["events"]
            for repo, prefix, comment in comments:
                number = _extract_item_number(comment)
                comment_id = comment.get("id")
                if number is None or comment_id is None:
                    continue
                key = (repo, number)
                if (
                    key in existing_threads
                    or key in new_item_keys
                    or key in fetched_parents
                    or key in missed_parents
                ):
                    continue
                if prefix == "pull_comment" and "pr_mention" not in events_enabled:
                    continue
                body = str(comment.get("body") or "")
                eval_key = f"eval:{prefix}:{comment_id}:{_body_digest(body)}"
                if (repo, eval_key) in existing_evals or (repo, eval_key) in ignored_eval_keys:
                    continue
                author_login = str((comment.get("user") or {}).get("login") or "").strip().lower()
                if not matches_trigger(body, trigger_handle):
                    continue
                if snap.status != "ok" or author_login not in snap.github_to_user:
                    continue
                parent = await _fetch_single_item(self.client, base, repo, number, headers, now)
                if parent is not None:
                    fetched_parents[key] = parent
                    if snapshot := _github_status(parent):
                        statuses[key] = snapshot
                    else:
                        # We just read this detail. Delay a retry if state was absent.
                        retry_details.append(key)
                else:
                    missed_parents.add(key)

            # Resolve a bounded batch outside the lease-fenced database transaction.
            pending = [
                (key, is_pr) for key, (is_pr, due) in existing_threads.items()
                if due is not None and due <= now
                and (key not in statuses or statuses[key].state is None)
            ]
            for (repo, number), is_pr in pending[:5]:
                try:
                    detail = await _fetch_single_item(
                        self.client, base, repo, number, headers, now, pull=is_pr
                    )
                except (_TransientPollError, _ChannelFatalError):
                    detail = None
                resolved = _github_status(detail, detail=is_pr) if detail else None
                if resolved and resolved.state:
                    statuses[repo, number] = resolved
                else:
                    retry_details.append((repo, number))

        except _RateLimited as exc:
            await asyncio.to_thread(self._backoff, channel, exc.delay)
            return True
        except _ChannelFatalError as exc:
            await asyncio.to_thread(self._record_error, channel, exc.code)
            return True
        except _TransientPollError:
            await asyncio.to_thread(
                self._backoff, channel, max(float(channel["interval_seconds"]), 30.0)
            )
            return True

        await asyncio.to_thread(
            self._commit_poll,
            channel,
            new_items,
            fetched_parents,
            comments,
            new_cursors,
            stale_retry_keys,
            statuses=statuses,
            retry_details=retry_details,
            ignored_eval_keys=ignored_eval_keys,
        )
        return True

    async def serve(self, stop: asyncio.Event) -> None:
        log = logging.getLogger(__name__)
        while not stop.is_set():
            try:
                if await self.once():
                    continue
            except Exception:
                log.exception("ChannelPoller tick failed; isolating from Worker TaskGroup")
            try:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            except TimeoutError:
                pass
