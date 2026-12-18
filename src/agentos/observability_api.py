"""Live workspace observability status endpoint and negotiated Prometheus/OpenMetrics exporter."""

import hmac
import os
import time
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, Response

from .redaction import redact_text, redact_value
from .store import Problem, Row, Store, _table_exists_in_current_schema
from .telemetry import run_trace_id
from .watchdog import WorkerWatchdogMode, replay_watchdog_from_spans

WORKER_STALE_SECONDS = 45.0
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
OPENMETRICS_CONTENT_TYPE = "application/openmetrics-text; version=1.0.0; charset=utf-8"


def _escape_metric_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_number(val: float) -> str:
    if isinstance(val, int) or (isinstance(val, float) and val.is_integer()):
        return str(int(val))
    return f"{val:.3f}".rstrip("0").rstrip(".")


def build_observability_snapshot(store: Store, user: Row, *, now: float | None = None) -> Row:
    """Compute instantaneous workspace health gauges directly from PostgreSQL indexes."""
    ts = now if now is not None else time.time()
    ws = str(user["ws"])
    is_admin = bool(user.get("admin"))
    _all_ch, allowed_repos_tuple = store._authorized_channel_scope(user)
    allowed_repos = set(allowed_repos_tuple)

    with store.connection() as db:
        waiting_row = db.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE ws = %s AND status = 'waiting'",
            (ws,),
        ).fetchone()
        waiting_tasks = int(waiting_row["c"]) if waiting_row is not None else 0

        wd_wait_row = db.execute(
            """SELECT COUNT(*) AS c
               FROM tasks t
               JOIN thread_checkpoints tc ON tc.task = t.id
               WHERE t.ws = %s
                 AND t.status = 'waiting'
                 AND tc.pending_questions IS NOT NULL
                 AND EXISTS (
                     SELECT 1
                     FROM jsonb_array_elements(tc.pending_questions) AS q
                     WHERE q->>'kind' = 'watchdog'
                 )""",
            (ws,),
        ).fetchone()
        watchdog_waiting_tasks = int(wd_wait_row["c"]) if wd_wait_row is not None else 0

        state_counts = {"queued": 0, "running": 0, "awaiting_children": 0}
        for sr in db.execute(
            """SELECT state, COUNT(*) AS c
               FROM runs
               WHERE ws = %s AND state IN ('queued', 'running', 'awaiting_children')
               GROUP BY state""",
            (ws,),
        ).fetchall():
            st_key = str(sr["state"])
            if st_key in state_counts:
                state_counts[st_key] = int(sr["c"])

        oldest_queued = 0.0
        if state_counts["queued"] > 0:
            age_row = db.execute(
                """SELECT MAX(
                       GREATEST(
                           0.0,
                           %s - COALESCE(
                               r.queued_at,
                               (SELECT MIN(e.created) FROM run_events e WHERE e.run = r.id AND e.kind = 'queued'),
                               t.created
                           )
                       )
                   ) AS max_age
                   FROM runs r
                   JOIN tasks t ON t.id = r.task
                   WHERE r.ws = %s AND r.state = 'queued'""",
                (ts, ws),
            ).fetchone()
            if age_row is not None and age_row["max_age"] is not None:
                oldest_queued = round(max(0.0, float(age_row["max_age"])), 2)

        uncertain_writes = 0
        if _table_exists_in_current_schema(db, "pending_tool_writes"):
            uw_row = db.execute(
                """SELECT COUNT(*) AS c
                   FROM pending_tool_writes p
                   JOIN tasks t ON t.id = p.task
                   WHERE t.ws = %s AND p.state = 'uncertain'""",
                (ws,),
            ).fetchone()
            if uw_row is not None:
                uncertain_writes = int(uw_row["c"])

        # Universal worker_heartbeats with strict OBS-R2 active_run privacy
        worker_items: list[Row] = []
        worker_summary = {"total": 0, "live": 0, "idle": 0, "busy": 0, "draining": 0, "stale": 0}
        watchdog_modes = {"observe": 0, "nudge": 0, "enforce": 0}
        if _table_exists_in_current_schema(db, "worker_heartbeats"):
            hb_rows = db.execute(
                """SELECT w.worker_id, w.instance, w.hostname, w.pid, w.managed,
                          w.state, w.active_run, w.started_at, w.last_seen,
                          COALESCE(w.watchdog_mode, 'observe') AS watchdog_mode,
                          r.ws AS run_ws, r.task AS run_task,
                          t.owner AS task_owner, t.thread_id AS task_thread_id
                   FROM worker_heartbeats w
                   LEFT JOIN runs r ON r.id = w.active_run
                   LEFT JOIN tasks t ON t.id = r.task
                   ORDER BY w.managed DESC, w.worker_id ASC, w.instance ASC"""
            ).fetchall()
            for wr in hb_rows:
                last_seen = float(wr["last_seen"])
                age_sec = max(0.0, ts - last_seen)
                eff_state = (
                    "stale"
                    if age_sec > WORKER_STALE_SECONDS
                    else (
                        str(wr["state"])
                        if str(wr["state"]) in ("idle", "busy", "draining")
                        else "idle"
                    )
                )
                wd_mode = (
                    str(wr["watchdog_mode"])
                    if str(wr["watchdog_mode"]) in watchdog_modes
                    else "observe"
                )
                worker_summary["total"] += 1
                worker_summary[eff_state] += 1
                if eff_state != "stale":
                    worker_summary["live"] += 1
                    watchdog_modes[wd_mode] += 1

                raw_active = str(wr["active_run"]) if wr["active_run"] else None
                can_disclose_run = False
                if (
                    is_admin
                    and raw_active is not None
                    and wr["run_ws"] == ws
                    and wr["run_task"] is not None
                    and wr["task_owner"] is not None
                ):
                    can_disclose_run = store._can_access_task_row(
                        db,
                        user,
                        str(wr["run_task"]),
                        str(wr["run_ws"]),
                        str(wr["task_owner"]),
                    )
                worker_items.append(
                    {
                        "worker_id": str(wr["worker_id"]),
                        "instance": str(wr["instance"]),
                        "hostname": str(wr["hostname"]) if is_admin else None,
                        "pid": int(wr["pid"]) if is_admin else None,
                        "managed": bool(wr["managed"]),
                        "state": eff_state,
                        "watchdog_mode": wd_mode,
                        "has_active_run": raw_active is not None,
                        "active_run": raw_active if can_disclose_run else None,
                        "active_thread_id": str(wr["task_thread_id"])
                        if (can_disclose_run and wr["task_thread_id"])
                        else None,
                        "started_at": float(wr["started_at"]),
                        "last_seen": last_seen,
                        "heartbeat_age_seconds": round(age_sec, 1),
                    }
                )

        # Workspace-scoped model_cooldowns (zero secrets, preserving revision snapshot name)
        cooldowns_out: list[Row] = []
        cd_rows = db.execute(
            """SELECT c.reason, c.until, c.revision, c.connection_id,
                      COALESCE(c.connection_name, mcr.name, 'Environment default') AS conn_label,
                      COALESCE(c.model, mcr.model, 'default') AS model_label
               FROM model_cooldowns c
               LEFT JOIN model_connection_revisions mcr ON mcr.revision = c.revision
               WHERE c.until > %s AND c.ws = %s
               ORDER BY c.until DESC, model_label ASC""",
            (ts, ws),
        ).fetchall()
        for cr in cd_rows:
            until_val = float(cr["until"])
            cooldowns_out.append(
                {
                    "connection_id": str(cr["connection_id"] or "environment"),
                    "connection_name": str(cr["conn_label"]),
                    "model": str(cr["model_label"]),
                    "revision": int(cr["revision"]) if cr["revision"] is not None else None,
                    "reason": redact_text(str(cr["reason"])),
                    "until": until_val,
                    "remaining_seconds": round(max(0.0, until_val - ts), 1),
                }
            )

        # Event channels filtered dynamically by AGENTOS_CHANNEL_MAP for non-admins
        channels_out: list[Row] = []
        ch_rows = db.execute(
            """SELECT id, provider, name, repositories, interval_seconds,
                      enabled, error, next_due, last_sync, created
               FROM event_channels
               WHERE ws = %s
               ORDER BY name ASC, id ASC""",
            (ws,),
        ).fetchall()
        for ch in ch_rows:
            repos_raw = ch["repositories"]
            repos_list = [str(r) for r in repos_raw] if isinstance(repos_raw, list) else []
            if is_admin:
                visible_repos = repos_list
            else:
                visible_repos = [r for r in repos_list if r.lower() in allowed_repos]
                if not visible_repos:
                    continue
            enabled = bool(ch["enabled"])
            err_str = redact_text(str(ch["error"])) if ch["error"] else None
            ch_status = "disabled" if not enabled else ("error" if err_str else "ok")
            anchor_sync = float(ch["last_sync"]) if ch["last_sync"] is not None else float(ch["created"])
            channels_out.append(
                {
                    "id": str(ch["id"]),
                    "name": str(ch["name"]),
                    "provider": str(ch["provider"]),
                    "enabled": enabled,
                    "status": ch_status,
                    "error": err_str,
                    "repositories": visible_repos,
                    "interval_seconds": int(ch["interval_seconds"]),
                    "last_sync": float(ch["last_sync"]) if ch["last_sync"] is not None else None,
                    "next_due": float(ch["next_due"]),
                    "lag_seconds": round(max(0.0, ts - anchor_sync), 1),
                }
            )

        # Recent 24h trace & partition summary
        trace_summary: dict[str, Any] = {
            "spans_24h": 0,
            "error_spans_24h": 0,
            "empty_vfs_24h": 0,
            "watchdog_observed_24h": 0,
            "watchdog_intervened_24h": 0,
            "watchdog_paused_24h": 0,
            "span_retention_days": int(os.getenv("AGENTOS_TRACE_SPAN_RETENTION_DAYS", "90")),
            "payload_retention_days": int(os.getenv("AGENTOS_TRACE_PAYLOAD_RETENTION_DAYS", "30")),
            "otel_log_export_enabled": bool(os.getenv("AGENTOS_OTEL_LOG_DIR", "").strip()),
        }
        wd_24h_row = db.execute(
            """SELECT
                   COUNT(*) FILTER (
                       WHERE COALESCE((r.watchdog_summary->>'paused')::boolean, FALSE)
                   ) AS paused_c,
                   COUNT(*) FILTER (
                       WHERE NOT COALESCE((r.watchdog_summary->>'paused')::boolean, FALSE)
                         AND COALESCE((r.watchdog_summary->>'action_count')::integer, 0) > 0
                   ) AS intervened_c,
                   COUNT(*) FILTER (
                       WHERE COALESCE((r.watchdog_summary->>'action_count')::integer, 0) = 0
                         AND COALESCE((r.watchdog_summary->>'observed_count')::integer, 0) > 0
                   ) AS observed_c
               FROM runs r
               WHERE r.ws = %s
                 AND r.mode != 'channel_ingest'
                 AND r.watchdog_summary IS NOT NULL
                 AND (r.watchdog_summary->>'last_event_at') IS NOT NULL
                 AND (r.watchdog_summary->>'last_event_at')::double precision >= %s""",
            (ws, ts - 86400.0),
        ).fetchone()
        if wd_24h_row is not None:
            trace_summary["watchdog_paused_24h"] = int(wd_24h_row["paused_c"] or 0)
            trace_summary["watchdog_intervened_24h"] = int(wd_24h_row["intervened_c"] or 0)
            trace_summary["watchdog_observed_24h"] = int(wd_24h_row["observed_c"] or 0)
        if _table_exists_in_current_schema(db, "trace_spans"):
            tr_row = db.execute(
                """SELECT COUNT(*) AS total_c,
                          COUNT(*) FILTER (WHERE status = 'error') AS err_c,
                          COUNT(*) FILTER (WHERE attributes->>'agentos.vfs.empty_result' = 'true') AS empty_c
                   FROM trace_spans
                   WHERE ws = %s AND created >= %s""",
                (ws, ts - 86400.0),
            ).fetchone()
            if tr_row is not None:
                trace_summary["spans_24h"] = int(tr_row["total_c"] or 0)
                trace_summary["error_spans_24h"] = int(tr_row["err_c"] or 0)
                trace_summary["empty_vfs_24h"] = int(tr_row["empty_c"] or 0)

    return {
        "timestamp": ts,
        "queue": {
            "queued": state_counts["queued"],
            "running": state_counts["running"],
            "awaiting_children": state_counts["awaiting_children"],
            "waiting_tasks": waiting_tasks,
            "watchdog_waiting_tasks": watchdog_waiting_tasks,
            "oldest_queued_seconds": oldest_queued,
            "uncertain_writes": uncertain_writes,
        },
        "workers": {
            **worker_summary,
            "watchdog_modes": watchdog_modes,
            "mixed_modes": sum(1 for c in watchdog_modes.values() if c > 0) > 1,
            "items": worker_items,
        },
        "cooldowns": cooldowns_out,
        "channels": channels_out,
        "traces": trace_summary,
    }


def render_metrics_exposition(
    store: Store,
    *,
    openmetrics: bool = False,
    now: float | None = None,
) -> str:
    """Render low-cardinality schema-wide gauges in Prometheus 0.0.4 or OpenMetrics 1.0.0 text format."""
    ts = now if now is not None else time.time()
    with store.connection() as db:
        waiting_row = db.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE status = 'waiting'"
        ).fetchone()
        waiting_tasks = int(waiting_row["c"]) if waiting_row is not None else 0

        wd_wait_row = db.execute(
            """SELECT COUNT(*) AS c
               FROM tasks t
               JOIN thread_checkpoints tc ON tc.task = t.id
               WHERE t.status = 'waiting'
                 AND tc.pending_questions IS NOT NULL
                 AND EXISTS (
                     SELECT 1
                     FROM jsonb_array_elements(tc.pending_questions) AS q
                     WHERE q->>'kind' = 'watchdog'
                 )"""
        ).fetchone()
        watchdog_waiting_tasks = int(wd_wait_row["c"]) if wd_wait_row is not None else 0

        state_counts = {"queued": 0, "running": 0, "awaiting_children": 0}
        for sr in db.execute(
            """SELECT state, COUNT(*) AS c
               FROM runs
               WHERE state IN ('queued', 'running', 'awaiting_children')
               GROUP BY state"""
        ).fetchall():
            st = str(sr["state"])
            if st in state_counts:
                state_counts[st] = int(sr["c"])

        oldest_queued = 0.0
        if state_counts["queued"] > 0:
            age_row = db.execute(
                """SELECT MAX(
                       GREATEST(
                           0.0,
                           %s - COALESCE(
                               r.queued_at,
                               (SELECT MIN(e.created) FROM run_events e WHERE e.run = r.id AND e.kind = 'queued'),
                               t.created
                           )
                       )
                   ) AS max_age
                   FROM runs r
                   JOIN tasks t ON t.id = r.task
                   WHERE r.state = 'queued'""",
                (ts,),
            ).fetchone()
            if age_row is not None and age_row["max_age"] is not None:
                oldest_queued = max(0.0, float(age_row["max_age"]))

        uncertain_writes = 0
        if _table_exists_in_current_schema(db, "pending_tool_writes"):
            uw_row = db.execute(
                "SELECT COUNT(*) AS c FROM pending_tool_writes WHERE state = 'uncertain'"
            ).fetchone()
            if uw_row is not None:
                uncertain_writes = int(uw_row["c"])

        worker_buckets: dict[tuple[str, str], int] = {
            (st, mg): 0
            for st in ("idle", "busy", "draining", "stale")
            for mg in ("false", "true")
        }
        watchdog_worker_modes: dict[str, int] = {"observe": 0, "nudge": 0, "enforce": 0}
        if _table_exists_in_current_schema(db, "worker_heartbeats"):
            for wr in db.execute(
                "SELECT managed, state, last_seen, COALESCE(watchdog_mode, 'observe') AS watchdog_mode FROM worker_heartbeats"
            ).fetchall():
                age_sec = max(0.0, ts - float(wr["last_seen"]))
                eff_st = (
                    "stale"
                    if age_sec > WORKER_STALE_SECONDS
                    else (
                        str(wr["state"])
                        if str(wr["state"]) in ("idle", "busy", "draining")
                        else "idle"
                    )
                )
                mg_label = "true" if bool(wr["managed"]) else "false"
                worker_buckets[(eff_st, mg_label)] += 1
                if eff_st != "stale":
                    wd_m = (
                        str(wr["watchdog_mode"])
                        if str(wr["watchdog_mode"]) in watchdog_worker_modes
                        else "observe"
                    )
                    watchdog_worker_modes[wd_m] += 1

        wd_runs_24h: dict[str, int] = {"observed": 0, "intervened": 0, "paused": 0}
        wd_24h_all = db.execute(
            """SELECT
                   COUNT(*) FILTER (
                       WHERE COALESCE((r.watchdog_summary->>'paused')::boolean, FALSE)
                   ) AS paused_c,
                   COUNT(*) FILTER (
                       WHERE NOT COALESCE((r.watchdog_summary->>'paused')::boolean, FALSE)
                         AND COALESCE((r.watchdog_summary->>'action_count')::integer, 0) > 0
                   ) AS intervened_c,
                   COUNT(*) FILTER (
                       WHERE COALESCE((r.watchdog_summary->>'action_count')::integer, 0) = 0
                         AND COALESCE((r.watchdog_summary->>'observed_count')::integer, 0) > 0
                   ) AS observed_c
               FROM runs r
               WHERE r.mode != 'channel_ingest'
                 AND r.watchdog_summary IS NOT NULL
                 AND (r.watchdog_summary->>'last_event_at') IS NOT NULL
                 AND (r.watchdog_summary->>'last_event_at')::double precision >= %s""",
            (ts - 86400.0,),
        ).fetchone()
        if wd_24h_all is not None:
            wd_runs_24h["paused"] = int(wd_24h_all["paused_c"] or 0)
            wd_runs_24h["intervened"] = int(wd_24h_all["intervened_c"] or 0)
            wd_runs_24h["observed"] = int(wd_24h_all["observed_c"] or 0)

        cd_rows = db.execute(
            """SELECT COALESCE(c.ws, 'workspace') AS ws_label,
                      COALESCE(c.connection_name, mcr.name, 'Environment default') AS conn_label,
                      COALESCE(c.model, mcr.model, 'default') AS model_label,
                      c.reason,
                      MAX(c.until) AS until
               FROM model_cooldowns c
               LEFT JOIN model_connection_revisions mcr ON mcr.revision = c.revision
               WHERE c.until > %s
               GROUP BY 1, 2, 3, 4
               ORDER BY 1 ASC, 2 ASC, 3 ASC, 4 ASC""",
            (ts,),
        ).fetchall()

        ch_rows = db.execute(
            """SELECT ws, provider, name, enabled, error, last_sync, created
               FROM event_channels
               ORDER BY ws ASC, name ASC"""
        ).fetchall()

    lines: list[str] = []

    def _emit_scalar(name: str, help_text: str, value: float) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {_format_number(value)}")

    _emit_scalar("agentos_runs_queued", "Number of queued runs waiting for a Worker.", state_counts["queued"])
    _emit_scalar("agentos_runs_running", "Number of runs currently holding an active lease.", state_counts["running"])
    _emit_scalar(
        "agentos_runs_awaiting_children",
        "Number of parent runs awaiting delegated child tasks.",
        state_counts["awaiting_children"],
    )
    _emit_scalar("agentos_tasks_waiting", "Number of tasks currently waiting for user input or OAuth.", waiting_tasks)
    _emit_scalar(
        "agentos_watchdog_waiting_tasks",
        "Number of tasks currently waiting on an active Watchdog pause.",
        watchdog_waiting_tasks,
    )
    _emit_scalar(
        "agentos_queue_oldest_age_seconds",
        "Age in seconds of the oldest currently queued run (0 when empty).",
        oldest_queued,
    )
    _emit_scalar(
        "agentos_pending_writes_uncertain",
        "Number of external write operations in uncertain recovery state.",
        uncertain_writes,
    )

    lines.append("# HELP agentos_workers Number of registered Worker processes by state and mode.")
    lines.append("# TYPE agentos_workers gauge")
    for (st_label, mg_label), count_val in worker_buckets.items():
        lines.append(f'agentos_workers{{state="{st_label}",managed="{mg_label}"}} {count_val}')

    lines.append(
        "# HELP agentos_watchdog_workers Number of live non-stale Worker processes by active Watchdog mode."
    )
    lines.append("# TYPE agentos_watchdog_workers gauge")
    for mode_label in ("observe", "nudge", "enforce"):
        lines.append(f'agentos_watchdog_workers{{mode="{mode_label}"}} {watchdog_worker_modes[mode_label]}')

    lines.append(
        "# HELP agentos_watchdog_runs_24h Mutually exclusive 24-hour runs with Watchdog events by disposition."
    )
    lines.append("# TYPE agentos_watchdog_runs_24h gauge")
    for disp_label in ("observed", "intervened", "paused"):
        lines.append(f'agentos_watchdog_runs_24h{{disposition="{disp_label}"}} {wd_runs_24h[disp_label]}')

    lines.append(
        "# HELP agentos_model_cooldown_remaining_seconds Remaining quota cooldown seconds per model binding."
    )
    lines.append("# TYPE agentos_model_cooldown_remaining_seconds gauge")
    dedup_cd: dict[tuple[str, str, str, str], float] = {}
    for cr in cd_rows:
        rem = max(0.0, float(cr["until"]) - ts)
        key_cd = (
            _escape_metric_label(str(cr["ws_label"])),
            _escape_metric_label(str(cr["conn_label"])),
            _escape_metric_label(str(cr["model_label"])),
            _escape_metric_label(redact_text(str(cr["reason"]))),
        )
        dedup_cd[key_cd] = max(dedup_cd.get(key_cd, 0.0), rem)
    for (ws_l, conn_l, mod_l, rsn_l), rem_val in dedup_cd.items():
        lines.append(
            f'agentos_model_cooldown_remaining_seconds{{workspace="{ws_l}",connection="{conn_l}",model="{mod_l}",reason="{rsn_l}"}} {_format_number(rem_val)}'
        )

    lines.append("# HELP agentos_channel_lag_seconds Seconds since last successful event Channel sync.")
    lines.append("# TYPE agentos_channel_lag_seconds gauge")
    dedup_ch: dict[tuple[str, str, str, str], float] = {}
    for ch in ch_rows:
        enabled = bool(ch["enabled"])
        ch_st = "disabled" if not enabled else ("error" if ch["error"] else "ok")
        anchor = float(ch["last_sync"]) if ch["last_sync"] is not None else float(ch["created"])
        lag = max(0.0, ts - anchor)
        key_ch = (
            _escape_metric_label(str(ch["ws"])),
            _escape_metric_label(str(ch["provider"])),
            _escape_metric_label(str(ch["name"])),
            ch_st,
        )
        dedup_ch[key_ch] = max(dedup_ch.get(key_ch, 0.0), lag)
    for (ws_l, prv_l, nm_l, ch_st), lag_val in dedup_ch.items():
        lines.append(
            f'agentos_channel_lag_seconds{{workspace="{ws_l}",provider="{prv_l}",channel="{nm_l}",status="{ch_st}"}} {_format_number(lag_val)}'
        )

    if openmetrics:
        lines.append("# EOF")
    return "\n".join(lines) + "\n"


def mount_observability_routes(
    app: FastAPI,
    store: Store,
    auth: Callable[..., Row],
    permissions: Callable[[Row], Row],
) -> None:
    @app.get("/api/observability")
    def get_observability(user: Annotated[Row, Depends(auth)]) -> Row:
        return build_observability_snapshot(store, user)

    @app.get("/api/threads/{thread_id}/runs/{run_id}/watchdog-replay")
    def get_watchdog_replay(
        thread_id: str,
        run_id: str,
        user: Annotated[Row, Depends(auth)],
        mode: WorkerWatchdogMode = "enforce",
    ) -> Row:
        with store.connection() as db:
            task = db.execute(
                "SELECT id, thread_id, ws, owner FROM tasks WHERE thread_id = %s AND ws = %s",
                (thread_id, user["ws"]),
            ).fetchone()
            if task is None or not store._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            run_row = db.execute(
                """SELECT id, task, lease, committed_lease, trace_id
                   FROM runs
                   WHERE id = %s AND task = %s AND mode <> 'channel_ingest'""",
                (run_id, task["id"]),
            ).fetchone()
            if run_row is None:
                raise Problem(404, "not_found")
            canonical_lease = (
                str(run_row["committed_lease"])
                if run_row["committed_lease"]
                else (str(run_row["lease"]) if run_row["lease"] else None)
            )
            spans: list[Row] = []
            if _table_exists_in_current_schema(db, "trace_spans"):
                if canonical_lease is None:
                    fb_row = db.execute(
                        """SELECT lease FROM trace_spans
                           WHERE run = %s AND task = %s
                           ORDER BY attempt DESC, lease DESC LIMIT 1""",
                        (run_id, task["id"]),
                    ).fetchone()
                    if fb_row is not None and fb_row["lease"]:
                        canonical_lease = str(fb_row["lease"])
                raw_spans = db.execute(
                    """SELECT span_id, parent_span_id, operation, stage, name, status,
                              error_code, started_at, ended_at, duration_ms, attributes
                       FROM trace_spans
                       WHERE task = %s AND run = %s AND status <> 'superseded'
                         AND (%s::text IS NULL OR lease = %s)
                       ORDER BY started_at ASC, created ASC, span_id ASC""",
                    (task["id"], run_id, canonical_lease, canonical_lease),
                ).fetchall()
                for sr in raw_spans:
                    clean_attrs = redact_value(
                        dict(sr["attributes"]) if isinstance(sr["attributes"], dict) else {}
                    )
                    spans.append(
                        {
                            "span_id": str(sr["span_id"]),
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
                            "started_at": float(sr["started_at"]),
                            "ended_at": float(sr["ended_at"])
                            if sr["ended_at"] is not None
                            else None,
                            "duration_ms": int(sr["duration_ms"])
                            if sr["duration_ms"] is not None
                            else None,
                            "attributes": clean_attrs,
                        }
                    )
        replayed = replay_watchdog_from_spans(spans, simulate_mode=mode)
        return {
            "thread_id": thread_id,
            "run_id": run_id,
            "trace_id": str(run_row["trace_id"] or run_trace_id(run_id)),
            **replayed,
        }

    @app.get("/metrics")
    def get_metrics(request: Request) -> Response:
        auth_hdr = request.headers.get("authorization")
        if auth_hdr is not None:
            parts = auth_hdr.split(" ", 1)
            scheme = parts[0].lower() if parts else ""
            supplied = parts[1].strip() if len(parts) == 2 else ""
            expected = os.getenv("AGENTOS_METRICS_TOKEN", "").strip()
            if (
                scheme != "bearer"
                or not expected
                or not supplied
                or not hmac.compare_digest(
                    supplied.encode("utf-8"), expected.encode("utf-8")
                )
            ):
                raise Problem(401, "invalid_metrics_token")
        else:
            raw_cookie = request.cookies.get("agentos_session", "")
            user = permissions(store.identity(raw_cookie))
            if not user.get("admin"):
                raise Problem(403, "access_denied")

        accept_hdr = (request.headers.get("accept") or "").lower()
        want_openmetrics = "application/openmetrics-text" in accept_hdr
        body = render_metrics_exposition(store, openmetrics=want_openmetrics)
        media_type = (
            OPENMETRICS_CONTENT_TYPE if want_openmetrics else PROMETHEUS_CONTENT_TYPE
        )
        return Response(
            content=body,
            media_type=media_type,
            headers={"Cache-Control": "no-store"},
        )
