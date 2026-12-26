"""Workspace access checks, member sessions, login/logout, and Agent catalog CRUD."""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import secrets
import time
from contextlib import nullcontext

from .db import (
    TxConn,
    jsonb,
)
from .execution_log import record
from .general_tools import (
    CAPABILITY_GROUP_TOOLS,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    capability_groups_for_system_tools,
    expand_capability_groups,
    is_platform_search_id,
    normalize_version_tools,
    partial_capability_groups,
)
from .store_bootstrap import _StoreBootstrapMixin
from .store_types import (
    AGENT_BY_EXACT_VERSION,
    CURRENT_AGENTS,
    DEFAULT_MAX_IMAGE_CALLS,
    DEFAULT_MAX_INPUT_TOKENS,
    DEFAULT_MAX_MODEL_CALLS,
    DEFAULT_MAX_RUN_SECONDS,
    LATEST_EDITOR_AGENTS,
    Problem,
    Row,
    _active_password_hash,
    _active_tool_names,
    _table_exists_in_current_schema,
    agent_catalog_changed,
    one,
    salted_password,
    uid,
)

_LAST_LIVE_AUTH_TTL_CAP: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "agentos_last_live_auth_ttl_cap",
    default=None,
)


class _StoreAuthAgentsMixin(_StoreBootstrapMixin):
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
        repo = _StoreAuthAgentsMixin._channel_thread_repo(db, task_id)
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

        _LAST_LIVE_AUTH_TTL_CAP.set(None)
        now = time.time()
        with self.connection() as db:
            joined = db.execute(
                """SELECT u.id, u.ws, u.username, s.expires AS session_expires,
                          t.id AS task_found, t.ws AS task_ws, t.owner AS task_owner,
                          EXISTS (
                              SELECT 1 FROM effective_task_members m
                              WHERE m.task = t.id AND m.member = u.id
                          ) AS is_eff_member,
                          EXISTS (
                              SELECT 1 FROM channel_threads ct WHERE ct.task = t.id
                              UNION ALL
                              SELECT 1 FROM delegation_links dl
                              JOIN channel_threads ct2 ON ct2.task = dl.parent_task
                              WHERE dl.child_task = t.id
                          ) AS is_channel_task,
                          r.id AS run_found, r.state AS run_state, r.lease AS run_lease,
                          r.lease_until AS run_lease_until, r.committed_lease AS run_committed_lease
                   FROM sessions s
                   JOIN users u ON u.id = s."user"
                   LEFT JOIN tasks t ON t.id = %s AND t.ws = %s
                   LEFT JOIN runs r ON r.id = %s AND r.task = t.id
                   WHERE s.token = %s AND s.expires > %s""",
                (task_id, ws, run_id, token_digest, now),
            ).fetchone()
            if joined is None or str(joined["ws"]) != ws:
                return "session_invalid"
            if joined["task_found"] is None:
                return "task_denied"
            if joined["is_channel_task"]:
                user_obj: Row = {
                    "id": joined["id"],
                    "ws": joined["ws"],
                    "username": joined["username"],
                }
                user_obj["admin"] = is_workspace_admin(user_obj)
                if not self._can_access_task_row(
                    db,
                    user_obj,
                    str(joined["task_found"]),
                    str(joined["task_ws"]),
                    str(joined["task_owner"]),
                ):
                    return "task_denied"
            elif not bool(joined["is_eff_member"]):
                return "task_denied"
            if joined["run_found"] is None:
                return "lease_superseded"
            active_ok = (
                joined["run_state"] == "running"
                and bool(lease)
                and joined["run_lease"] == lease
                and joined["run_lease_until"] is not None
                and float(joined["run_lease_until"]) > now
            )
            committed_ok = (
                bool(lease)
                and joined["run_committed_lease"] is not None
                and str(joined["run_committed_lease"]) == lease
            )
            if active_ok or committed_ok:
                ttl_cap = max(0.0, float(joined["session_expires"]) - now)
                if active_ok and not committed_ok and joined["run_lease_until"] is not None:
                    ttl_cap = min(ttl_cap, max(0.0, float(joined["run_lease_until"]) - now))
                _LAST_LIVE_AUTH_TTL_CAP.set(ttl_cap)
                return "ok"
            return "lease_superseded"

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
        from .deployment import sandbox_enabled

        if not token_hashes:
            return {}
        placeholders = ",".join("%s" for _ in token_hashes)
        snap = load_channel_map()
        now = time.time()
        sb_flag = sandbox_enabled()
        with self.connection() as db:
            sessions = db.execute(
                f"""SELECT s.token, u.id AS user_id, u.ws, u.username,
                           COALESCE(c.revision, 0) AS catalog_rev
                    FROM sessions s
                    JOIN users u ON u.id = s."user"
                    LEFT JOIN agent_catalog_revisions c ON c.ws = u.ws
                    WHERE s.token IN ({placeholders}) AND s.expires > %s""",
                (*token_hashes, now),
            ).fetchall()
            if not sessions:
                return {}
            ws_channel_digests: dict[str, str | None] = {}
            ws_profiles_cache: dict[str, list[list[object]]] = {}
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
                if ws not in ws_profiles_cache:
                    ws_profiles_cache[ws] = [
                        [
                            str(p["id"]),
                            int(p["revision"]),
                            str(p["network"]),
                            bool(p["enabled"]),
                            bool(p["revoked"]),
                        ]
                        for p in db.execute(
                            """SELECT id, revision, network, enabled, revoked
                               FROM sandbox_profiles WHERE ws = %s ORDER BY id""",
                            (ws,),
                        ).fetchall()
                    ]
                user_row: Row = {
                    "id": str(row["user_id"]),
                    "ws": ws,
                    "username": str(row["username"]),
                }
                ord_row = db.execute(
                    """SELECT COALESCE(MAX(e.seq), 0) AS max_seq
                       FROM effective_task_members m
                       JOIN tasks _ot ON _ot.id = m.task
                       JOIN runs r ON r.task = m.task
                       JOIN run_events e ON e.run = r.id
                       WHERE m.member = %s AND r.ws = %s
                         AND NOT COALESCE(_ot.is_eval, FALSE)
                         AND r.task NOT IN (SELECT task FROM channel_threads)
                         AND r.task NOT IN (
                             SELECT l.child_task FROM delegation_links l
                             JOIN channel_threads ct ON ct.task = l.parent_task
                         )""",
                    (user_row["id"], ws),
                ).fetchone()
                ordinary_seq = int(ord_row["max_seq"]) if ord_row is not None else 0
                channel_seq = 0
                ch_task_ids: list[str] = []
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
                    ch_task_rows = db.execute(
                        f"""SELECT id FROM (
                                SELECT t.id FROM tasks t
                                JOIN channel_threads ct ON ct.task = t.id
                                WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})
                                UNION
                                SELECT l.child_task AS id FROM delegation_links l
                                JOIN tasks t ON t.id = l.parent_task
                                JOIN channel_threads ct ON ct.task = t.id
                                WHERE t.ws = %s AND (%s OR t.owner = %s OR {repo_pred})
                            ) authorized_ch ORDER BY id""",
                        (
                            ws,
                            admin_flag,
                            user_row["id"],
                            *repo_args,
                            ws,
                            admin_flag,
                            user_row["id"],
                            *repo_args,
                        ),
                    ).fetchall()
                    ch_task_ids = [str(r["id"]) for r in ch_task_rows]
                    if ch_task_ids:
                        ch_seq_row = db.execute(
                            """SELECT COALESCE(MAX(e.seq), 0) AS max_seq
                               FROM runs r
                               JOIN run_events e ON e.run = r.id
                               WHERE r.ws = %s AND r.task = ANY(%s)""",
                            (ws, ch_task_ids),
                        ).fetchone()
                        channel_seq = int(ch_seq_row["max_seq"]) if ch_seq_row is not None else 0
                base_rev = max(ordinary_seq, channel_seq) + int(row["catalog_rev"])
                ch_digest = ws_channel_digests[ws]

                # Compute authorized visible sandbox state fingerprint when sandbox is enabled
                # or any sandbox profiles/projects exist for this workspace/user.
                ws_profiles = ws_profiles_cache[ws]
                sb_digest: str | None = None
                if sb_flag or ws_profiles:
                    ord_task_rows = db.execute(
                        """SELECT t.id, t.sandbox_revision
                           FROM effective_task_members m
                           JOIN tasks t ON t.id = m.task
                           WHERE m.member = %s AND t.ws = %s
                             AND NOT COALESCE(t.is_eval, FALSE)
                             AND t.id NOT IN (SELECT task FROM channel_threads)
                             AND t.id NOT IN (
                                 SELECT l.child_task FROM delegation_links l
                                 JOIN channel_threads ct ON ct.task = l.parent_task
                             )
                           ORDER BY t.id""",
                        (user_row["id"], ws),
                    ).fetchall()
                    auth_task_revs: dict[str, int] = {
                        str(r["id"]): int(r["sandbox_revision"] or 0) for r in ord_task_rows
                    }
                    if ch_task_ids:
                        for r in db.execute(
                            "SELECT id, sandbox_revision FROM tasks WHERE ws = %s AND id = ANY(%s)",
                            (ws, ch_task_ids),
                        ).fetchall():
                            auth_task_revs[str(r["id"])] = int(r["sandbox_revision"] or 0)
                    auth_ids = sorted(auth_task_revs)
                    if auth_ids:
                        assignments = [
                            [str(a["task"]), str(a["agent"]), str(a["project"])]
                            for a in db.execute(
                                """SELECT task, agent, project FROM sandbox_assignments
                                   WHERE ws = %s AND task = ANY(%s)
                                   ORDER BY task, agent, project""",
                                (ws, auth_ids),
                            ).fetchall()
                        ]
                        proj_rows = db.execute(
                            """SELECT id, ws, task, profile, dedicated_agent, revision, state,
                                      generation, reset_at, expires, failure, holder, deadline, fence
                               FROM sandbox_workspaces
                               WHERE ws = %s AND task = ANY(%s) AND state != 'deleted'
                               ORDER BY id""",
                            (ws, auth_ids),
                        ).fetchall()
                        proj_ids = [str(p["id"]) for p in proj_rows]
                        candidate_holders = [
                            str(p["holder"])
                            for p in proj_rows
                            if p.get("holder")
                            and p["state"] in ("creating", "live")
                            and float(p.get("deadline") or 0) > now
                        ]
                        ops_by_project: dict[str, Row] = {}
                        if candidate_holders:
                            for op_row in db.execute(
                                """SELECT o.id, o.project, o.ws, o.task, o.run, o.attempt,
                                          o.generation, o.fence
                                   FROM sandbox_operations o
                                   JOIN runs r ON r.id = o.run AND r.ws = o.ws AND r.task = o.task
                                   WHERE o.id = ANY(%s)
                                     AND o.ws = %s
                                     AND o.project = ANY(%s)
                                     AND o.state IN ('reserved', 'dispatched')
                                     AND r.state = 'running'
                                     AND o.attempt = r.attempts
                                     AND r.lease_until > %s""",
                                (candidate_holders, ws, proj_ids, now),
                            ).fetchall():
                                ops_by_project[str(op_row["project"])] = op_row
                        projects_fp: list[list[object]] = []
                        for p in proj_rows:
                            cand_op = (
                                ops_by_project.get(str(p["id"]))
                                if (
                                    p.get("holder")
                                    and p["state"] in ("creating", "live")
                                    and float(p.get("deadline") or 0) > now
                                )
                                else None
                            )
                            active_op = (
                                cand_op
                                if (
                                    cand_op is not None
                                    and cand_op["id"] == p["holder"]
                                    and cand_op["task"] == p["task"]
                                    and cand_op["generation"] == p["generation"]
                                    and cand_op["fence"] == p["fence"]
                                )
                                else None
                            )
                            projects_fp.append(
                                [
                                    str(p["id"]),
                                    str(p["task"]),
                                    int(p["revision"]),
                                    str(p["state"]),
                                    str(p["dedicated_agent"]) if p["dedicated_agent"] else None,
                                    int(p["generation"]),
                                    p["reset_at"],
                                    p["expires"],
                                    p["failure"],
                                    str(p["profile"]),
                                    [
                                        active_op["id"],
                                        active_op["run"],
                                        active_op["attempt"],
                                        active_op["generation"],
                                    ]
                                    if active_op is not None
                                    else None,
                                ]
                            )
                        seeds_fp: list[list[object]] = []
                        captures_fp: list[list[object]] = []
                        incidents_fp: list[list[object]] = []
                        volumes_fp: list[list[object]] = []
                        if proj_ids:
                            seeds_fp = [
                                [
                                    str(s["project"]),
                                    str(s["source"]),
                                    bool(s["baseline"]),
                                    bool(s["installed"]),
                                ]
                                for s in db.execute(
                                    """SELECT project, source, baseline, installed
                                       FROM sandbox_seeds WHERE project = ANY(%s)
                                       ORDER BY project""",
                                    (proj_ids,),
                                ).fetchall()
                            ]
                            captures_fp = [
                                [str(c["project"]), str(c["id"]), str(c["status"])]
                                for c in db.execute(
                                    """SELECT project, id, status
                                       FROM sandbox_captures WHERE project = ANY(%s)
                                       ORDER BY project, id""",
                                    (proj_ids,),
                                ).fetchall()
                            ]
                            incidents_fp = [
                                [str(o["project"]), str(o["id"])]
                                for o in db.execute(
                                    """SELECT project, id
                                       FROM sandbox_operations
                                       WHERE project = ANY(%s) AND state = 'unknown'
                                       ORDER BY project, id""",
                                    (proj_ids,),
                                ).fetchall()
                            ]
                            volumes_fp = [
                                [str(v["project"]), str(v["name"]), str(v["purpose"]), str(v["state"])]
                                for v in db.execute(
                                    """SELECT project, name, purpose, state
                                       FROM sandbox_volumes
                                       WHERE project = ANY(%s)
                                         AND (purpose = 'primary' OR state IN ('missing', 'cleanup_pending'))
                                       ORDER BY project, name""",
                                    (proj_ids,),
                                ).fetchall()
                            ]
                    else:
                        assignments = []
                        projects_fp = []
                        seeds_fp = []
                        captures_fp = []
                        incidents_fp = []
                        volumes_fp = []
                    sb_tasks_fp = [
                        [tid, auth_task_revs[tid]]
                        for tid in auth_ids
                        if auth_task_revs[tid] > 0
                    ]
                    sb_digest = hashlib.sha256(
                        json.dumps(
                            {
                                "base": base_rev,
                                "ch": ch_digest,
                                "enabled": sb_flag,
                                "profiles": ws_profiles,
                                "tasks": sb_tasks_fp,
                                "assignments": assignments,
                                "projects": projects_fp,
                                "seeds": seeds_fp,
                                "captures": captures_fp,
                                "incidents": incidents_fp,
                                "volumes": volumes_fp,
                            },
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest()

                if sb_digest is not None:
                    # 52-bit positive integer strictly within JS Number.MAX_SAFE_INTEGER (2^53 - 1).
                    revisions[str(row["token"])] = int(sb_digest[:13], 16) + 1
                elif ch_digest is not None:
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

    @staticmethod
    def _login_throttle_keys(client_ip: str, username: str) -> tuple[tuple[str, int], ...]:
        from .store_types import LoginRateLimiter

        ip_b = LoginRateLimiter._bucket(client_ip)
        uname = username.strip().lower()
        return (
            (f"acct:{ip_b}:{uname}", 0),
            (f"ip:{ip_b}", 1),
        )

    def check_account_login_throttle(
        self,
        client_ip: str,
        username: str,
        *,
        now: float,
        window_seconds: float,
        max_account_failures: int,
        max_ip_failures: int,
        max_global_account_failures: int = 25,
    ) -> int | None:
        del max_global_account_failures
        if not username.strip():
            return None
        limits = (max_account_failures, max_ip_failures)
        max_lock_span = max(1.0, float(window_seconds) * 2.0)
        key_specs = self._login_throttle_keys(client_ip, username)
        keys = [k for k, _ in key_specs]
        with self.connection() as db:
            if not _table_exists_in_current_schema(db, "login_throttles"):
                return None
            rows = {
                str(r["throttle_key"]): r
                for r in db.execute(
                    "SELECT throttle_key, failures, window_started, locked_until FROM login_throttles WHERE throttle_key = ANY(%s)",
                    (keys,),
                ).fetchall()
            }
            best_retry: int | None = None
            for k, lim_idx in key_specs:
                row = rows.get(k)
                if row is None:
                    continue
                locked_until = float(row["locked_until"] or 0.0)
                if locked_until > now:
                    clamped_rem = min(locked_until - now, max_lock_span)
                    cand = max(1, int(clamped_rem) + 1)
                    best_retry = cand if best_retry is None else max(best_retry, cand)
                    continue
                win_start = float(row["window_started"] or 0.0)
                if 0.0 <= now - win_start < window_seconds and int(row["failures"] or 0) >= limits[lim_idx]:
                    rem = min(window_seconds - (now - win_start), max_lock_span)
                    cand = max(1, int(rem) + 1)
                    best_retry = cand if best_retry is None else max(best_retry, cand)
            return best_retry

    def record_account_login_failure(
        self,
        client_ip: str,
        username: str,
        *,
        now: float,
        window_seconds: float,
        max_account_failures: int,
        max_ip_failures: int,
        max_global_account_failures: int = 25,
    ) -> None:
        del max_global_account_failures
        if not username.strip():
            return
        limits = (max_account_failures, max_ip_failures)
        max_lock_span = max(1.0, float(window_seconds) * 2.0)
        key_specs = sorted(self._login_throttle_keys(client_ip, username), key=lambda x: x[0])
        with self.connection(True) as db:
            if not _table_exists_in_current_schema(db, "login_throttles"):
                return
            db.execute(
                "DELETE FROM login_throttles WHERE (window_started < %s AND locked_until < %s) OR locked_until > %s",
                (now - 86400, now, now + max_lock_span),
            )
            for k, lim_idx in key_specs:
                row = db.execute(
                    "SELECT failures, window_started FROM login_throttles WHERE throttle_key = %s FOR UPDATE",
                    (k,),
                ).fetchone()
                prev_start = float(row["window_started"] or 0.0) if row is not None else 0.0
                if row is None or (now - prev_start) >= window_seconds or prev_start > now + window_seconds:
                    failures = 1
                    win_start = now
                else:
                    failures = int(row["failures"] or 0) + 1
                    win_start = prev_start
                locked_until = (
                    min(now + max_lock_span, win_start + window_seconds)
                    if failures >= limits[lim_idx]
                    else 0.0
                )
                db.execute(
                    """INSERT INTO login_throttles (throttle_key, failures, window_started, locked_until)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (throttle_key) DO UPDATE
                       SET failures = EXCLUDED.failures,
                           window_started = EXCLUDED.window_started,
                           locked_until = EXCLUDED.locked_until""",
                    (k, failures, win_start, locked_until),
                )

    def clear_account_login_throttle(self, client_ip: str, username: str) -> None:
        from .store_types import LoginRateLimiter

        uname = username.strip().lower()
        if not uname:
            return
        ip_b = LoginRateLimiter._bucket(client_ip)
        with self.connection(True) as db:
            if not _table_exists_in_current_schema(db, "login_throttles"):
                return
            db.execute(
                "DELETE FROM login_throttles WHERE throttle_key = %s",
                (f"acct:{ip_b}:{uname}",),
            )

    def login(self, username: str, password: str, locale: str | None) -> tuple[str, Row]:
        with self.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username = %s", (username,)).fetchone()
        salt, expected = (row["password"] if row else "00" * 16 + ":" + "00" * 64).split(":")
        if not hmac.compare_digest(_active_password_hash(password, salt), expected) or not row:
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
        self._live_auth_epoch += 1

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
        item.pop("api_compatibility", None)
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
            "reasoning_enabled": bool(item.get("reasoning_enabled", False)),
            "reasoning_effort": str(item.get("reasoning_effort") or "medium"),
            "approval_policy": str(item.get("approval_policy") or "none"),
            "fallback_model_connection": item.get("fallback_model_connection"),
            "image_model_connection": item.get("image_model_connection"),
            "max_image_calls": int(item.get("max_image_calls") or DEFAULT_MAX_IMAGE_CALLS),
            "harness_limits": limits,
        }
        if effective_model is not None:
            result["effective_model"] = effective_model
        return result

    @staticmethod
    def _load_rollouts_by_agent(db: TxConn, ws: str) -> dict[str, Row]:
        versions_by_agent: dict[str, list[int]] = {}
        for vr in db.execute(
            """SELECT a.id AS agent, v.version
               FROM agents a
               JOIN versions v ON v.agent = a.id
               WHERE a.ws = %s
               ORDER BY a.id ASC, v.version ASC""",
            (ws,),
        ).fetchall():
            versions_by_agent.setdefault(str(vr["agent"]), []).append(int(vr["version"]))

        raw_ro: dict[str, Row] = {}
        if _table_exists_in_current_schema(db, "agent_rollouts"):
            for rr in db.execute(
                """SELECT agent, stable_version, candidate_version, canary_bps,
                          auto_rollback, last_rollback_reason, last_rollback_version,
                          last_rollback_at
                   FROM agent_rollouts
                   WHERE ws = %s""",
                (ws,),
            ).fetchall():
                raw_ro[str(rr["agent"])] = dict(rr)

        out: dict[str, Row] = {}
        for aid, v_list in versions_by_agent.items():
            latest_v = v_list[-1]
            ro = raw_ro.get(aid)
            stable_v = int(ro["stable_version"]) if ro is not None else latest_v
            if stable_v not in v_list:
                stable_v = latest_v
            cand_v = (
                int(ro["candidate_version"])
                if (ro is not None and ro["candidate_version"] is not None)
                else None
            )
            if cand_v is not None and (cand_v == stable_v or cand_v not in v_list):
                cand_v = None
            bps = int(ro["canary_bps"] or 0) if (ro is not None and cand_v is not None) else 0
            bps = max(0, min(10000, bps))
            out[aid] = {
                "stable_version": stable_v,
                "latest_version": latest_v,
                "candidate_version": cand_v,
                "canary_bps": bps,
                "canary_percent": round(bps / 100),
                "auto_rollback": bool(ro["auto_rollback"]) if ro is not None else True,
                "last_rollback_reason": ro["last_rollback_reason"] if ro is not None else None,
                "last_rollback_version": int(ro["last_rollback_version"])
                if (ro is not None and ro["last_rollback_version"] is not None)
                else None,
                "last_rollback_at": float(ro["last_rollback_at"])
                if (ro is not None and ro["last_rollback_at"] is not None)
                else None,
                "versions": v_list,
            }
        return out

    def agents(self, user: Row) -> list[Row]:
        from .model_connections import resolve

        with self.connection() as db:
            legacy_digest = self._resolve_legacy_search_digest(db)
            rows = db.execute(
                CURRENT_AGENTS + " ORDER BY a.seq",
                (user["ws"],),
            ).fetchall()
            rollouts_map = self._load_rollouts_by_agent(db, str(user["ws"]))
            out: list[Row] = []
            for r in rows:
                aid = str(r["id"])
                ro_meta = rollouts_map.get(
                    aid,
                    {
                        "stable_version": int(r["version"]),
                        "latest_version": int(r["version"]),
                        "candidate_version": None,
                        "canary_bps": 0,
                        "canary_percent": 0,
                        "auto_rollback": True,
                        "last_rollback_reason": None,
                        "last_rollback_version": None,
                        "last_rollback_at": None,
                        "versions": [int(r["version"])],
                    },
                )
                formatted = self._format_agent(
                    r,
                    resolve(
                        db,
                        user["ws"],
                        self.cfg.default_model,
                        aid,
                        version=int(ro_meta["stable_version"]),
                    )["model"],
                    legacy_search_digest=legacy_digest,
                )
                formatted["rollout"] = ro_meta
                cand_v = ro_meta.get("candidate_version")
                if cand_v is not None and int(cand_v) != int(ro_meta["stable_version"]):
                    cand_row = db.execute(
                        AGENT_BY_EXACT_VERSION,
                        (user["ws"], aid, int(cand_v)),
                    ).fetchone()
                    if cand_row is not None:
                        formatted["editor_definition"] = self._format_agent(
                            cand_row,
                            resolve(
                                db,
                                user["ws"],
                                self.cfg.default_model,
                                aid,
                                version=int(cand_v),
                            )["model"],
                            legacy_search_digest=legacy_digest,
                        )
                out.append(formatted)
            return out

    def get_agent_rollout(self, user: Row, agent_id: str) -> Row:
        from .model_connections import resolve

        ws = str(user["ws"])
        with self.connection() as db:
            ag = one(
                db,
                "SELECT id, display_name FROM agents WHERE ws = %s AND id = %s",
                (ws, agent_id),
            )
            ro_meta = self._load_rollouts_by_agent(db, ws).get(agent_id)
            if ro_meta is None:
                raise Problem(404, "not_found")
            ro_row = (
                db.execute(
                    "SELECT updated FROM agent_rollouts WHERE ws = %s AND agent = %s",
                    (ws, agent_id),
                ).fetchone()
                if _table_exists_in_current_schema(db, "agent_rollouts")
                else None
            )
            since_ts = float(ro_row["updated"]) if ro_row is not None else 0.0
            stats_by_ver: dict[int, dict[str, int]] = {}
            for sr in db.execute(
                """SELECT COALESCE(r.version, t.version) AS ver,
                          COUNT(*) FILTER (WHERE r.state = 'completed') AS completed_c,
                          COUNT(*) FILTER (WHERE r.state = 'failed') AS failed_c,
                          COUNT(*) FILTER (
                              WHERE r.state = 'completed'
                                AND COALESCE(r.queued_at, t.created) >= %s
                          ) AS since_completed_c,
                          COUNT(*) FILTER (
                              WHERE r.state = 'failed'
                                AND COALESCE(r.queued_at, t.created) >= %s
                          ) AS since_failed_c
                   FROM runs r
                   JOIN tasks t ON t.id = r.task AND t.ws = r.ws
                   WHERE r.ws = %s
                     AND COALESCE(r.agent_id, t.agent_id) = %s
                     AND NOT COALESCE(t.is_eval, FALSE)
                     AND r.mode NOT IN ('channel_ingest', 'stage_plan')
                     AND (r.agent_id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM pending_routes pr WHERE pr.run = r.id))
                     AND r.state IN ('completed', 'failed')
                   GROUP BY COALESCE(r.version, t.version)""",
                (since_ts, since_ts, ws, agent_id),
            ).fetchall():
                stats_by_ver[int(sr["ver"])] = {
                    "completed_runs": int(sr["completed_c"] or 0),
                    "failed_runs": int(sr["failed_c"] or 0),
                    "since_rollout_completed": int(sr["since_completed_c"] or 0),
                    "since_rollout_failed": int(sr["since_failed_c"] or 0),
                }

            ver_rows = db.execute(
                """SELECT v.version, v.name, v.instructions, v.model,
                          (SELECT m.connection FROM version_model_connections m
                           WHERE m.agent = v.agent AND m.version = v.version) AS model_connection
                   FROM versions v
                   WHERE v.agent = %s
                   ORDER BY v.version DESC""",
                (agent_id,),
            ).fetchall()
            version_details: list[Row] = []
            for vr in ver_rows:
                v_num = int(vr["version"])
                v_stats = stats_by_ver.get(
                    v_num,
                    {
                        "completed_runs": 0,
                        "failed_runs": 0,
                        "since_rollout_completed": 0,
                        "since_rollout_failed": 0,
                    },
                )
                eff_m = resolve(
                    db, ws, self.cfg.default_model, agent_id, version=v_num, exact_version=True
                )["model"]
                instr = str(vr["instructions"] or "").strip()
                version_details.append(
                    {
                        "version": v_num,
                        "name": str(vr["name"]),
                        "instructions_preview": instr[:140] + ("…" if len(instr) > 140 else ""),
                        "model": eff_m,
                        "model_connection": vr["model_connection"],
                        "is_stable": v_num == int(ro_meta["stable_version"]),
                        "is_candidate": (
                            ro_meta["candidate_version"] is not None
                            and v_num == int(ro_meta["candidate_version"])
                        ),
                        **v_stats,
                    }
                )
            return {
                "agent_id": agent_id,
                "agent_name": str(ag["display_name"]),
                **ro_meta,
                "version_details": version_details,
            }

    def update_agent_rollout(self, user: Row, agent_id: str, payload: Row) -> Row:
        ws = str(user["ws"])
        now = time.time()
        with self.connection(True) as db:
            one(
                db,
                "SELECT id FROM agents WHERE ws = %s AND id = %s FOR UPDATE",
                (ws, agent_id),
            )
            valid_versions = {
                int(r["version"])
                for r in db.execute(
                    "SELECT version FROM versions WHERE agent = %s",
                    (agent_id,),
                ).fetchall()
            }
            if not valid_versions:
                raise Problem(404, "not_found")
            latest_v = max(valid_versions)
            cur_ro = db.execute(
                """SELECT stable_version, candidate_version, canary_bps,
                          auto_rollback, last_rollback_reason, last_rollback_version,
                          last_rollback_at, updated
                   FROM agent_rollouts
                   WHERE ws = %s AND agent = %s
                   FOR UPDATE""",
                (ws, agent_id),
            ).fetchone()
            cur_stable = int(cur_ro["stable_version"]) if cur_ro is not None else latest_v
            cur_cand = (
                int(cur_ro["candidate_version"])
                if (cur_ro is not None and cur_ro["candidate_version"] is not None)
                else None
            )
            cur_bps = int(cur_ro["canary_bps"] or 0) if cur_ro is not None else 0
            cur_auto = bool(cur_ro["auto_rollback"]) if cur_ro is not None else True
            last_reason = cur_ro["last_rollback_reason"] if cur_ro is not None else None
            last_ver = (
                int(cur_ro["last_rollback_version"])
                if (cur_ro is not None and cur_ro["last_rollback_version"] is not None)
                else None
            )
            last_at = (
                float(cur_ro["last_rollback_at"])
                if (cur_ro is not None and cur_ro["last_rollback_at"] is not None)
                else None
            )
            updated_ts = float(cur_ro["updated"]) if cur_ro is not None else now

            action = payload.get("action")
            req_target = payload.get("target_version")
            req_stable = (
                payload.get("stable_version")
                if payload.get("stable_version") is not None
                else req_target
            )
            req_cand = payload.get("candidate_version")
            req_pct = payload.get("canary_percent")
            req_auto = payload.get("auto_rollback")

            new_auto = bool(req_auto) if req_auto is not None else cur_auto
            new_stable = cur_stable
            new_cand = cur_cand
            new_bps = cur_bps

            if action == "promote":
                target_v = (
                    int(req_cand)
                    if req_cand is not None
                    else (
                        cur_cand
                        if cur_cand is not None
                        else (int(req_stable) if req_stable is not None else latest_v)
                    )
                )
                if target_v not in valid_versions:
                    raise Problem(422, "invalid_version")
                new_stable = target_v
                new_cand = None
                new_bps = 0
                last_reason = None
                last_ver = None
                last_at = None
                updated_ts = now
            elif action == "rollback":
                if req_stable is not None:
                    target_v = int(req_stable)
                else:
                    older = [v for v in sorted(valid_versions) if v < cur_stable]
                    target_v = older[-1] if older else cur_stable
                if target_v not in valid_versions:
                    raise Problem(422, "invalid_version")
                prev_active = cur_cand if (cur_cand is not None and cur_bps > 0) else cur_stable
                new_stable = target_v
                new_cand = None
                new_bps = 0
                last_reason = "manual_rollback"
                last_ver = prev_active
                last_at = now
                updated_ts = now
            elif action == "pause":
                new_bps = 0
                updated_ts = now
            else:
                if req_stable is not None:
                    if int(req_stable) not in valid_versions:
                        raise Problem(422, "invalid_version")
                    new_stable = int(req_stable)
                if "candidate_version" in payload:
                    if req_cand is None:
                        new_cand = None
                        new_bps = 0
                    else:
                        if int(req_cand) not in valid_versions:
                            raise Problem(422, "invalid_version")
                        new_cand = int(req_cand)
                if new_cand == new_stable:
                    if req_pct is not None and int(req_pct) > 0:
                        raise Problem(422, "invalid_rollout_target")
                    new_cand = None
                    new_bps = 0
                if req_pct is not None:
                    pct_int = int(req_pct)
                    if not (0 <= pct_int <= 100):
                        raise Problem(422, "invalid_canary_percent")
                    if pct_int > 0 and new_cand is None:
                        if latest_v != new_stable:
                            new_cand = latest_v
                        else:
                            raise Problem(422, "candidate_version_required")
                    new_bps = pct_int * 100
                    if new_bps > 0:
                        last_reason = None
                        last_ver = None
                        last_at = None
                if (new_stable, new_cand, new_bps) != (cur_stable, cur_cand, cur_bps):
                    updated_ts = now

            db.execute(
                """INSERT INTO agent_rollouts (
                       ws, agent, stable_version, candidate_version, canary_bps,
                       auto_rollback, last_rollback_reason, last_rollback_version,
                       last_rollback_at, updated
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (ws, agent) DO UPDATE SET
                       stable_version = EXCLUDED.stable_version,
                       candidate_version = EXCLUDED.candidate_version,
                       canary_bps = EXCLUDED.canary_bps,
                       auto_rollback = EXCLUDED.auto_rollback,
                       last_rollback_reason = EXCLUDED.last_rollback_reason,
                       last_rollback_version = EXCLUDED.last_rollback_version,
                       last_rollback_at = EXCLUDED.last_rollback_at,
                       updated = EXCLUDED.updated""",
                (
                    ws,
                    agent_id,
                    new_stable,
                    new_cand,
                    new_bps,
                    new_auto,
                    last_reason,
                    last_ver,
                    last_at,
                    updated_ts,
                ),
            )
            if new_stable != cur_stable:
                ver_name_row = db.execute(
                    "SELECT name FROM versions WHERE agent = %s AND version = %s",
                    (agent_id, new_stable),
                ).fetchone()
                if ver_name_row is not None and ver_name_row["name"]:
                    db.execute(
                        "UPDATE agents SET display_name = %s WHERE id = %s AND ws = %s",
                        (str(ver_name_row["name"]), agent_id, ws),
                    )
            agent_catalog_changed(db, ws)
        return self.get_agent_rollout(user, agent_id)

    def _maybe_auto_rollback_canary(
        self,
        ws: str,
        agent_id: str | None,
        finished_version: int | None,
    ) -> bool:
        if not agent_id or finished_version is None:
            return False
        with self.connection() as rdb:
            if not _table_exists_in_current_schema(rdb, "agent_rollouts"):
                return False
            pre = rdb.execute(
                """SELECT 1 FROM agent_rollouts
                   WHERE ws = %s AND agent = %s
                     AND candidate_version = %s
                     AND canary_bps > 0
                     AND auto_rollback = TRUE""",
                (ws, agent_id, int(finished_version)),
            ).fetchone()
            if pre is None:
                return False

        now = time.time()
        with self.connection(True) as db:
            db.execute(
                "SELECT id FROM agents WHERE ws = %s AND id = %s FOR UPDATE",
                (ws, agent_id),
            )
            ro = db.execute(
                """SELECT stable_version, candidate_version, canary_bps, auto_rollback, updated
                   FROM agent_rollouts
                   WHERE ws = %s AND agent = %s
                   FOR UPDATE""",
                (ws, agent_id),
            ).fetchone()
            if (
                ro is None
                or not bool(ro["auto_rollback"])
                or int(ro["canary_bps"] or 0) <= 0
                or ro["candidate_version"] is None
                or int(ro["candidate_version"]) != int(finished_version)
            ):
                return False
            stable_v = int(ro["stable_version"])
            cand_v = int(ro["candidate_version"])
            since_ts = float(ro["updated"])
            counts: dict[int, tuple[int, int]] = {}
            for sr in db.execute(
                """SELECT COALESCE(r.version, t.version) AS ver,
                          COUNT(*) AS total_c,
                          COUNT(*) FILTER (WHERE r.state = 'failed') AS failed_c
                   FROM runs r
                   JOIN tasks t ON t.id = r.task AND t.ws = r.ws
                   WHERE r.ws = %s
                     AND COALESCE(r.agent_id, t.agent_id) = %s
                     AND NOT COALESCE(t.is_eval, FALSE)
                     AND r.mode NOT IN ('channel_ingest', 'stage_plan')
                     AND (r.agent_id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM pending_routes pr WHERE pr.run = r.id))
                     AND r.state IN ('completed', 'failed')
                     AND COALESCE(r.queued_at, t.created) >= %s
                     AND COALESCE(r.version, t.version) IN (%s, %s)
                   GROUP BY COALESCE(r.version, t.version)""",
                (ws, agent_id, since_ts, stable_v, cand_v),
            ).fetchall():
                counts[int(sr["ver"])] = (int(sr["total_c"] or 0), int(sr["failed_c"] or 0))
            cand_total, cand_failed = counts.get(cand_v, (0, 0))
            if cand_total < 3 or cand_failed < 2:
                return False
            cand_fail_rate = cand_failed / cand_total
            if cand_fail_rate < 0.5:
                return False
            stable_total, stable_failed = counts.get(stable_v, (0, 0))
            if stable_total >= 2:
                stable_fail_rate = stable_failed / stable_total
                if cand_fail_rate <= stable_fail_rate + 0.2:
                    return False
            db.execute(
                """UPDATE agent_rollouts
                   SET canary_bps = 0,
                       last_rollback_reason = 'error_spike',
                       last_rollback_version = %s,
                       last_rollback_at = %s,
                       updated = %s
                   WHERE ws = %s AND agent = %s""",
                (cand_v, now, now, ws, agent_id),
            )
            agent_catalog_changed(db, ws)
            return True

    def rename_agent(self, user: Row, agent_id: str, name: str) -> Row:
        with self.connection(True) as db:
            current = one(db, CURRENT_AGENTS + " AND a.id = %s", (user["ws"], agent_id))
            if name != current["name"]:
                db.execute("UPDATE agents SET display_name = %s WHERE id = %s", (name, agent_id))
                agent_catalog_changed(db, user["ws"])
            return {"id": agent_id, "name": name, "version": current["version"]}

    def save_agent(self, user: Row, data: Row, agent_id: str | None = None) -> Row:
        from .model_connections import normalize_kind, normalize_protocol

        data = {k: v for k, v in data.items() if k != "api_compatibility"}
        raw_rollout_mode = data.pop("rollout_mode", None)
        raw_canary_pct = data.pop("canary_percent", None)
        rollout_explicit = raw_rollout_mode is not None or raw_canary_pct is not None
        rollout_mode = str(raw_rollout_mode or "promote").strip()
        if rollout_mode not in ("promote", "draft", "canary"):
            raise Problem(422, "invalid_rollout_mode")
        canary_pct = 0
        if rollout_mode == "canary":
            if raw_canary_pct is None:
                canary_pct = 10
            else:
                if isinstance(raw_canary_pct, bool) or not isinstance(raw_canary_pct, int) or not (1 <= raw_canary_pct <= 100):
                    raise Problem(422, "invalid_canary_percent")
                canary_pct = int(raw_canary_pct)
        elif raw_canary_pct is not None:
            if isinstance(raw_canary_pct, bool) or not isinstance(raw_canary_pct, int) or not (0 <= raw_canary_pct <= 100):
                raise Problem(422, "invalid_canary_percent")
            if rollout_mode == "promote" and int(raw_canary_pct) not in (0, 100):
                raise Problem(422, "invalid_canary_percent")

        with self.connection(True) as db:
            if agent_id:
                one(
                    db,
                    "SELECT id FROM agents WHERE ws = %s AND id = %s FOR UPDATE",
                    (user["ws"], agent_id),
                )
            stable_current = (
                one(db, CURRENT_AGENTS + " AND a.id = %s", (user["ws"], agent_id))
                if agent_id
                else None
            )
            current = (
                one(db, LATEST_EDITOR_AGENTS + " AND a.id = %s", (user["ws"], agent_id))
                if agent_id
                else None
            )
            if current and "model" not in data:
                data = data | {"model": current["model"]}
            elif not current and "model" not in data:
                data = data | {"model": ""}
            raw_conn = data.get("model_connection")
            connection = (str(raw_conn).strip() or None) if raw_conn is not None else None
            if current and "model_connection" not in data and current["model"] == data["model"]:
                connection = current["model_connection"]
            if current and "fallback_model_connection" not in data:
                fallback = current["fallback_model_connection"]
            else:
                raw_fb = data.get("fallback_model_connection")
                fallback = (str(raw_fb).strip() or None) if raw_fb is not None else None
            if "image_model_connection" in data:
                raw_img = data.get("image_model_connection")
                if raw_img is not None and not isinstance(raw_img, str):
                    raise Problem(422, "invalid_input")
                image_connection = (raw_img.strip() or None) if isinstance(raw_img, str) else None
            elif current:
                image_connection = current.get("image_model_connection")
            else:
                image_connection = None
            if "max_image_calls" in data:
                raw_mic = data["max_image_calls"]
                if not isinstance(raw_mic, int) or isinstance(raw_mic, bool) or not (1 <= raw_mic <= 32):
                    raise Problem(422, "invalid_max_image_calls")
                max_image_calls = int(raw_mic)
            elif current:
                max_image_calls = int(current.get("max_image_calls") or DEFAULT_MAX_IMAGE_CALLS)
            else:
                max_image_calls = DEFAULT_MAX_IMAGE_CALLS

            referenced_cids = sorted(
                {str(cid) for cid in (connection, fallback, image_connection) if cid}
            )
            locked_conns: dict[str, Row] = {}
            if referenced_cids:
                locked_rows = db.execute(
                    """SELECT c.id, v.model,
                              COALESCE(v.kind, 'chat') AS kind,
                              COALESCE(v.protocol, 'openai') AS protocol
                       FROM model_connections c
                       JOIN model_connection_revisions v ON c.current_revision = v.revision
                       WHERE c.id = ANY(%s) AND c.ws = %s
                       ORDER BY c.id
                       FOR SHARE OF c""",
                    (referenced_cids, user["ws"]),
                ).fetchall()
                locked_conns = {str(r["id"]): dict(r) for r in locked_rows}
            if connection:
                linked = locked_conns.get(str(connection))
                if linked is None:
                    raise Problem(422, "invalid_model_connection")
                if normalize_kind(linked["kind"]) != "chat":
                    raise Problem(422, "invalid_model_connection_kind")
                data = data | {"model": linked["model"], "model_connection": connection}
            if fallback:
                fb_linked = locked_conns.get(str(fallback))
                if fb_linked is None:
                    raise Problem(422, "invalid_model_connection")
                if normalize_kind(fb_linked["kind"]) != "chat":
                    raise Problem(422, "invalid_model_connection_kind")
            if image_connection:
                img_linked = locked_conns.get(str(image_connection))
                if img_linked is None:
                    raise Problem(422, "invalid_model_connection")
                if (
                    normalize_kind(img_linked["kind"]) != "image"
                    or normalize_protocol(img_linked["protocol"]) != "gemini"
                ):
                    raise Problem(422, "invalid_image_model_connection")
            reasoning_enabled = bool(
                data["reasoning_enabled"]
                if "reasoning_enabled" in data
                else (current["reasoning_enabled"] if current else False)
            )
            raw_approval = (
                data["approval_policy"]
                if "approval_policy" in data
                else (current.get("approval_policy") if current else "none")
            )
            approval_policy = str(raw_approval or "none").strip()
            if approval_policy not in ("none", "external_writes", "sandbox_and_writes"):
                raise Problem(422, "invalid_approval_policy")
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
            available = set(_active_tool_names())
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
            from .sandbox_projects import validate_grant

            cap_groups = capability_groups_for_system_tools(norm_sys)
            grant = validate_grant(db, user, data, current, cap_groups)
            data.pop("expected_version", None)
            data["sandbox_profile"] = grant
            if image_connection is not None and not (
                "files_read" in cap_groups and "files_write" in cap_groups
            ):
                raise Problem(422, "image_requires_file_capabilities")
            data = data | {
                "model_connection": connection,
                "fallback_model_connection": fallback,
                "image_model_connection": image_connection,
                "max_image_calls": max_image_calls,
                "reasoning_enabled": reasoning_enabled,
                "reasoning_effort": reasoning_effort,
                "approval_policy": approval_policy,
                "harness_limits": limits,
                "skill_ids": skills,
                "capability_groups": cap_groups,
                "capability_groups_partial": partial_capability_groups(norm_sys),
                "system_tools": norm_sys,
                "tools": chosen_ext_tools,
            }
            if current:
                if rollout_mode != "draft" and data["name"] != (
                    stable_current["name"] if stable_current is not None else current["name"]
                ):
                    db.execute(
                        "UPDATE agents SET display_name = %s WHERE id = %s",
                        (data["name"], agent_id),
                    )
                if (
                    current["sandbox_profile"] == grant
                    and current["instructions"] == data["instructions"]
                    and current["model"] == data["model"]
                    and current["model_connection"] == connection
                    and current["fallback_model_connection"] == fallback
                    and current.get("image_model_connection") == image_connection
                    and int(current.get("max_image_calls") or DEFAULT_MAX_IMAGE_CALLS)
                    == max_image_calls
                    and bool(current["reasoning_enabled"]) == reasoning_enabled
                    and current["reasoning_effort"] == reasoning_effort
                    and str(current.get("approval_policy") or "none") == approval_policy
                    and prior_limits == limits
                    and set(current_norm_sys) == set(norm_sys)
                    and set(current_norm_ext) == set(chosen_ext_tools)
                    and set(previous_skills) == set(skills)
                ):
                    assert agent_id is not None and stable_current is not None
                    cur_ver_num = int(current["version"])
                    stable_ver_num = int(stable_current["version"])
                    rollout_mutated = False
                    name_updated = False
                    if data["name"] != current["name"]:
                        db.execute(
                            "UPDATE versions SET name = %s WHERE agent = %s AND version = %s",
                            (data["name"], agent_id, cur_ver_num),
                        )
                        name_updated = True
                    if cur_ver_num != stable_ver_num and (
                        rollout_explicit or rollout_mode == "promote"
                    ):
                        now_ro = time.time()
                        if rollout_mode == "promote":
                            db.execute(
                                """INSERT INTO agent_rollouts (
                                       ws, agent, stable_version, candidate_version, canary_bps,
                                       last_rollback_reason, last_rollback_version, last_rollback_at, updated
                                   ) VALUES (%s, %s, %s, NULL, 0, NULL, NULL, NULL, %s)
                                   ON CONFLICT (ws, agent) DO UPDATE SET
                                       stable_version = EXCLUDED.stable_version,
                                       candidate_version = NULL,
                                       canary_bps = 0,
                                       last_rollback_reason = NULL,
                                       last_rollback_version = NULL,
                                       last_rollback_at = NULL,
                                       updated = EXCLUDED.updated""",
                                (user["ws"], agent_id, cur_ver_num, now_ro),
                            )
                            db.execute(
                                "UPDATE agents SET display_name = %s WHERE id = %s",
                                (data["name"], agent_id),
                            )
                            rollout_mutated = True
                        elif rollout_mode in ("draft", "canary"):
                            target_bps = canary_pct * 100 if rollout_mode == "canary" else 0
                            db.execute(
                                """INSERT INTO agent_rollouts (
                                       ws, agent, stable_version, candidate_version, canary_bps,
                                       last_rollback_reason, updated
                                   ) VALUES (%s, %s, %s, %s, %s, NULL, %s)
                                   ON CONFLICT (ws, agent) DO UPDATE SET
                                       candidate_version = EXCLUDED.candidate_version,
                                       canary_bps = EXCLUDED.canary_bps,
                                       last_rollback_reason = CASE
                                           WHEN EXCLUDED.canary_bps > 0 THEN NULL
                                           ELSE agent_rollouts.last_rollback_reason
                                       END,
                                       updated = EXCLUDED.updated""",
                                (user["ws"], agent_id, stable_ver_num, cur_ver_num, target_bps, now_ro),
                            )
                            rollout_mutated = True
                    if name_updated or rollout_mutated:
                        agent_catalog_changed(db, user["ws"])
                    ro_noop = self._load_rollouts_by_agent(db, str(user["ws"])).get(agent_id)
                    return {
                        **data,
                        "id": agent_id,
                        "version": cur_ver_num,
                        "capability_groups": capability_groups_for_system_tools(current_norm_sys),
                        "system_tools": current_norm_sys,
                        "tools": current_norm_ext,
                        **({"rollout": ro_noop} if ro_noop is not None else {}),
                    }
                max_v_row = one(
                    db,
                    "SELECT COALESCE(MAX(version), 0) AS mv FROM versions WHERE agent = %s",
                    (agent_id,),
                )
                version = int(max_v_row["mv"]) + 1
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
                """INSERT INTO versions (agent, version, name, instructions, system_tools, tools, model, sandbox_profile, approval_policy)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    agent_id,
                    version,
                    data["name"],
                    data["instructions"],
                    jsonb(norm_sys),
                    jsonb(chosen_ext_tools),
                    data["model"],
                    grant,
                    approval_policy,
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
                       fallback_connection, image_connection, max_image_calls,
                       max_input_tokens, max_model_calls, max_run_seconds
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    agent_id,
                    version,
                    "openai",
                    bool(reasoning_enabled),
                    reasoning_effort,
                    fallback,
                    image_connection,
                    max_image_calls,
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
            if _table_exists_in_current_schema(db, "agent_rollouts"):
                now_save = time.time()
                if stable_current is None or rollout_mode == "promote":
                    db.execute(
                        """INSERT INTO agent_rollouts (
                               ws, agent, stable_version, candidate_version, canary_bps,
                               last_rollback_reason, last_rollback_version, last_rollback_at, updated
                           ) VALUES (%s, %s, %s, NULL, 0, NULL, NULL, NULL, %s)
                           ON CONFLICT (ws, agent) DO UPDATE SET
                               stable_version = EXCLUDED.stable_version,
                               candidate_version = NULL,
                               canary_bps = 0,
                               last_rollback_reason = NULL,
                               last_rollback_version = NULL,
                               last_rollback_at = NULL,
                               updated = EXCLUDED.updated""",
                        (user["ws"], agent_id, version, now_save),
                    )
                else:
                    prior_stable_v = int(stable_current["version"])
                    save_bps = canary_pct * 100 if rollout_mode == "canary" else 0
                    db.execute(
                        """INSERT INTO agent_rollouts (
                               ws, agent, stable_version, candidate_version, canary_bps,
                               last_rollback_reason, last_rollback_version, last_rollback_at, updated
                           ) VALUES (%s, %s, %s, %s, %s, NULL, NULL, NULL, %s)
                           ON CONFLICT (ws, agent) DO UPDATE SET
                               stable_version = EXCLUDED.stable_version,
                               candidate_version = EXCLUDED.candidate_version,
                               canary_bps = EXCLUDED.canary_bps,
                               last_rollback_reason = NULL,
                               last_rollback_version = NULL,
                               last_rollback_at = NULL,
                               updated = EXCLUDED.updated""",
                        (user["ws"], agent_id, prior_stable_v, version, save_bps, now_save),
                    )
            ro_saved = self._load_rollouts_by_agent(db, str(user["ws"])).get(agent_id)
        return {
            **data,
            "id": agent_id,
            "version": version,
            **({"rollout": ro_saved} if ro_saved is not None else {}),
        }
