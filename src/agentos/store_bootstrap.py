"""Schema bootstrap, workspace seeding, connection helpers, and run lease fencing."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

from . import deployment
from .db import (
    PARTITIONED_TABLES,
    Database,
    TxConn,
    ensure_table_partitions_on_conn,
    jsonb,
    rolling_partition_timestamps,
    run_with_db_retry,
)
from .execution_log import record
from .general_tools import (
    SYSTEM_TOOL_NAMES,
)
from .store_types import (
    BUILTIN_SEARCH_ALIAS,
    WEB_SEARCH,
    Row,
    Settings,
    _active_tool_names,
    _table_exists_in_current_schema,
    salted_password,
)
from .telemetry import (
    encrypt_live_frame,
    live_notify_channel,
)


class _StoreBootstrapMixin:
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

    def migrate_generation_2(self) -> None:
        """Operator-only transition. All other writers must already be drained."""
        if not deployment.deployed():
            raise RuntimeError("Offline migration requires deployment mode")
        with self.db.schema_init_lock(create=False) as conn, conn.transaction():
            markers = conn.execute(
                "SELECT generation,state,origin FROM agentos_schema_version FOR UPDATE"
            ).fetchall()
            if len(markers) != 1 or markers[0]["state"] != "ready" or markers[0]["origin"] not in (
                "bootstrap", "import"
            ):
                raise RuntimeError("Invalid migration source")
            generation = markers[0]["generation"]
            if generation == 1:
                conn.execute(Path(__file__).with_name("sandbox.sql").read_text(), prepare=False)
            elif generation != deployment.GENERATION:
                raise RuntimeError("Unsupported schema generation")
            conn.execute(
                "SELECT v.sandbox_profile,r.sandbox_target,s.id FROM versions v, runs r,"
                " sandbox_workspaces s, sandbox_operations o, sandbox_volumes p, sandbox_assignments a, "
                "sandbox_revisions rev, sandbox_profiles pr, sandbox_instances i WHERE false"
            )
            if generation == 1:
                conn.execute("UPDATE agentos_schema_version SET generation=2 WHERE generation=1")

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
            "checkpoint_write_journal",
            "login_throttles",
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
            ("runs", "image_calls_reserved"),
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
            ("model_connection_revisions", "protocol"),
            ("model_connection_revisions", "kind"),
            ("mcp_servers", "supports_resources"),
            ("mcp_servers", "resource_identity_gen"),
            ("version_reasoning_policy", "watchdog_mode"),
            ("version_reasoning_policy", "image_connection"),
            ("version_reasoning_policy", "max_image_calls"),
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
            has_role_size_check = (
                db.execute(
                    """SELECT 1
                       FROM pg_constraint c
                       WHERE c.conrelid = to_regclass(format('%I.thread_files', current_schema()))
                         AND c.conname = 'thread_files_size_bytes_role_check'"""
                ).fetchone()
                is not None
                if "thread_files" in present_tables
                else False
            )
            if (
                not set(required_tables).issubset(present_tables)
                or not set(required_columns).issubset(present_cols)
                or not has_role_size_check
            ):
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
            if not _table_exists_in_current_schema(db, "sandbox_workspaces"):
                db.execute(Path(__file__).with_name("sandbox.sql").read_text())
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
                    jsonb(list(_active_tool_names())),
                ),
            )

            if publish:
                deployment.publish_ready(db, "bootstrap")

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
        accepted, _ = _StoreBootstrapMixin._lock_and_check_lease(db, run)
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
