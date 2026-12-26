"""Worker queue claiming, routing, stage planning, and terminal run/checkpoint publication."""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from typing import Any

from . import peer_waits
from .db import (
    TxConn,
    ensure_table_partitions_on_conn,
    jsonb,
    run_with_db_retry,
)
from .execution_log import record
from .general_tools import (
    can_mention_peers_for_system_tools,
    normalize_version_tools,
)
from .metering import Usage
from .redaction import redact_text, redact_value
from .store_submission import _StoreSubmissionMixin
from .store_types import (
    WEB_SEARCH,
    Problem,
    Row,
    _ExpiredRunLeaseError,
    _load_message_attachments_map,
    _table_exists_in_current_schema,
    mcp_execution_member,
    model_history,
    one,
    uid,
    validate_stage_plan_stages,
)
from .telemetry import (
    emit_otlp_log,
    emit_otlp_span,
    encrypt_live_frame,
    live_notify_channel,
    new_span_id,
    root_run_span_id,
    run_trace_id,
)


def _normalize_usage_obj(usage: Usage) -> Usage:
    norm_models = [
        m.model_copy(
            update={
                "cache_partial": bool(
                    m.cache_partial or (m.calls > 0 and m.cached_input is None)
                )
            }
        )
        for m in usage.models
    ]
    return usage.model_copy(
        update={
            "models": norm_models,
            "cache_partial": bool(
                usage.cache_partial or any(m.cache_partial for m in norm_models)
            ),
        }
    )


def _normalize_usage_dict(raw: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(raw)
    raw_models = out.get("models")
    norm_models: list[dict[str, Any]] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            if isinstance(item, Mapping):
                md = dict(item)
                calls_cnt = int(md.get("calls") or 0)
                md["cache_partial"] = bool(
                    md.get("cache_partial")
                    or (calls_cnt > 0 and md.get("cached_input") is None)
                )
                norm_models.append(md)
        out["models"] = norm_models
    out["cache_partial"] = bool(
        out.get("cache_partial")
        or any(bool(m.get("cache_partial")) for m in norm_models)
    )
    return out


class _StoreExecutionMixin(_StoreSubmissionMixin):
    def renew(self, run: Row) -> bool:
        if run.get("sandbox_target") and not self.can_access_task(
            run["ws"], run.get("initiating_user") or run["author"], run["task"]
        ):
            self.finish(run, "failed", "channel_access_revoked", suppress_message=True)
            return False
        return super().renew(run)

    def workspace_usage(self, user: Row) -> Usage:
        return _normalize_usage_obj(super().workspace_usage(user))

    def tasks(self, user: Row) -> list[Row]:
        rows = super().tasks(user)
        return [
            (
                dict(row) | {"usage": _normalize_usage_dict(row["usage"])}
                if isinstance(row.get("usage"), Mapping)
                else row
            )
            for row in rows
        ]

    def thread(self, user: Row, thread_id: str) -> Row:
        detail = dict(super().thread(user, thread_id))
        if isinstance(detail.get("own_usage"), Mapping):
            detail["own_usage"] = _normalize_usage_dict(detail["own_usage"])
        if isinstance(detail.get("usage"), Mapping):
            detail["usage"] = _normalize_usage_dict(detail["usage"])
        raw_children = detail.get("children")
        if isinstance(raw_children, list):
            detail["children"] = [
                (
                    dict(ch) | {"usage": _normalize_usage_dict(ch["usage"])}
                    if isinstance(ch, Mapping) and isinstance(ch.get("usage"), Mapping)
                    else ch
                )
                for ch in raw_children
            ]
        return detail

    def claim(
        self,
        worker: tuple[str, str] | None = None,
        *,
        specific_run_id: str | None = None,
    ) -> Row | None:
        from .channels import reconcile_revoked_channel_waits
        from .rollouts import can_claim

        def _claim_step() -> tuple[str, Row | None]:
            with self.connection(True) as db:
                now = time.time()
                from . import deployment
                from .sandbox_projects import capable_worker

                if deployment.deployed():
                    marker = db.execute("SELECT generation,state FROM agentos_schema_version").fetchall()
                    if len(marker) != 1 or marker[0] != {"generation": deployment.GENERATION, "state": "ready"}:
                        raise RuntimeError("Unsupported schema generation")
                if not can_claim(db, worker, now):
                    return ("empty", None)
                if specific_run_id is None:
                    reconcile_revoked_channel_waits(self, db=db)
                    self.promote_next_deferred_channel_event(db)
                row = db.execute(
                    """SELECT r.*,
                              t.thread_id, t.model, t.owner,
                              COALESCE(t.is_eval, FALSE) AS is_eval,
                              t.agent_id AS task_agent_id, t.version AS task_version,
                              t.human_turn_epoch AS task_human_turn_epoch,
                              t.title_revision, t.attachments_mount_prefix,
                              t.generated_mount_prefix, t.shared_mount_prefix,
                              t.rubric AS task_rubric, t.question_id AS task_question_id,
                              COALESCE(r.agent_id, t.agent_id) AS eff_agent_id,
                              COALESCE(r.version, t.version) AS eff_version,
                              v.instructions, v.system_tools, v.tools, v.sandbox_profile,
                              COALESCE(v.approval_policy, 'none') AS approval_policy,
                              COALESCE(p.reasoning_enabled, FALSE) AS reasoning_enabled,
                              COALESCE(p.reasoning_effort, 'medium') AS default_reasoning_effort,
                              p.fallback_connection AS fallback_model_connection,
                              p.image_connection AS image_model_connection,
                              COALESCE(p.max_image_calls, 8) AS max_image_calls,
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
                       WHERE (r.sandbox_target IS NULL OR %s)
                         AND (
                             (%s::text IS NULL AND NOT COALESCE(t.is_eval, FALSE))
                             OR r.id = %s
                         )
                         AND (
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
                    (capable_worker(), specific_run_id, specific_run_id, now, now, now),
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
            _StoreExecutionMixin._prune_lease_branch_if_unreferenced(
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
            _StoreExecutionMixin._load_peer_public_updates(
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
            _StoreExecutionMixin._active_pending_questions(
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
                          v.system_tools, v.tools,
                          COALESCE(wi.execution_mode, 'act') AS wi_execution_mode
                   FROM task_work_items wi
                   JOIN agents a ON a.id = wi.assignee_agent
                   LEFT JOIN task_agents ta ON ta.task = wi.task AND ta.agent_id = wi.assignee_agent
                   JOIN versions v ON v.agent = wi.assignee_agent
                    AND v.version = COALESCE(ta.version, (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent = wi.assignee_agent))
                   WHERE wi.batch_id = %s AND wi.status = 'planning'
                   ORDER BY wi.ordinal ASC""",
                (plan_batch_id,),
            ).fetchall()
            plan_run_is_act = str(row.get("execution_mode") or "act") != "plan"
            for sp_r in sp_rows:
                sp_dict = dict(sp_r)
                wi_exec_mode = str(sp_dict.pop("wi_execution_mode", "act") or "act")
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
                sp_dict["can_mention_peers"] = (
                    plan_run_is_act
                    and wi_exec_mode != "plan"
                    and can_mention_peers_for_system_tools(t_norm_sys)
                )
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
            {"revision": None, "protocol": "openai"}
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
                "image_binding": binding(db, str(row["id"]), "image_gen"),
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
        from .sandbox_projects import capable_worker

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
                                  a.display_name AS name, v.instructions, v.system_tools, v.tools, v.sandbox_profile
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
                setting = resolve(
                    db, run["ws"], self.cfg.default_model, chosen_id, version=chosen_ver
                )
                require_destination(
                    db,
                    kinds,
                    chosen_id,
                    chosen_ver,
                    setting,
                    agent_name=str(active_entry["name"]),
                    handle=str(active_entry["handle"]),
                )
                # The turn was inserted before its participant was known.
                # Apply the same admission conditions as sandbox_admission now.
                assigned = one(
                    db,
                    """UPDATE runs r SET agent_id=%s, version=%s,
                    sandbox_target=(SELECT s.id FROM sandbox_assignments a
                        JOIN sandbox_workspaces s ON s.id=a.project
                        JOIN sandbox_profiles p ON p.id=s.profile
                        WHERE a.ws=r.ws AND a.task=r.task AND a.agent=%s AND a.version=%s
                            AND p.id=%s AND p.enabled AND NOT p.revoked
                            AND s.state NOT IN ('deleting','deleted')
                            AND current_setting('agentos.sandbox_enabled',true)='on'
                            AND r.mode<>'stage_plan')
                    WHERE r.id=%s RETURNING sandbox_target""",
                    (
                        chosen_id,
                        chosen_ver,
                        chosen_id,
                        chosen_ver,
                        active_entry["sandbox_profile"],
                        run["id"],
                    ),
                )
                run.update(
                    sandbox_target=assigned["sandbox_target"],
                    sandbox_profile=active_entry["sandbox_profile"],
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
                if (
                    peer_busy
                    or peer_waiting
                    or earlier_queued
                    or earlier_pending_route
                    or (assigned["sandbox_target"] and not capable_worker())
                ):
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
                    """SELECT COALESCE(reasoning_enabled, FALSE) AS reasoning_enabled,
                              COALESCE(reasoning_effort, 'medium') AS default_reasoning_effort,
                              fallback_connection AS fallback_model_connection,
                              image_connection AS image_model_connection,
                              COALESCE(max_image_calls, 8) AS max_image_calls,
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
                    approval_policy=str(active_entry.get("approval_policy") or "none"),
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
                    image_binding=binding(db, run["id"], "image_gen"),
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
            setting = resolve(
                db,
                run["ws"],
                self.cfg.default_model,
                agent["id"],
                version=int(agent["version"]),
            )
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
                """SELECT COALESCE(reasoning_enabled, FALSE) AS reasoning_enabled,
                          COALESCE(reasoning_effort, 'medium') AS default_reasoning_effort,
                          fallback_connection AS fallback_model_connection,
                          image_connection AS image_model_connection,
                          COALESCE(max_image_calls, 8) AS max_image_calls,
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
                approval_policy=str(agent.get("approval_policy") or "none"),
                system_tools=norm_sys,
                system_tools_raw=parsed_sys,
                tools=norm_ext,
                history=rebuilt_assign_history,
                image_binding=binding(db, run["id"], "image_gen"),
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
                       trigger_kind, prompt, attachment_ids, reasoning_effort, execution_mode,
                       rubric, initiating_user, created_by_agent, hop_index,
                       human_turn_epoch, snapshot_msg_seq, run_id, created
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s,
                       'agent_handoff', %s, '[]'::jsonb, %s, %s,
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
                    str(run.get("execution_mode") or "act"),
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
                   execution_mode, rubric, has_rubric, requests_logged, trace_id, queued_at,
                   attachment_ids, agent_id, version, initiating_user, trigger_kind,
                   triggered_by_agent, parent_run, hop_index, human_turn_epoch, batch_id,
                   stage_index, work_item_id, snapshot_msg_seq, target_agents
               ) VALUES (
                   %s, %s, %s, %s, %s, %s, 'queued', %s, 'normal',
                   %s, %s, %s, TRUE, %s, %s,
                   %s, %s, %s, %s, %s,
                   %s, NULL, %s, %s, %s,
                   %s, %s, %s, %s
               )""",
            (
                derived_run,
                work_item["task"],
                ws,
                work_item["initiating_user"],
                f"work:{work_item['id']}",
                str(work_item["prompt"]),
                work_item.get("reasoning_effort"),
                str(work_item.get("execution_mode") or "act"),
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
            setting = resolve(db, ws, self.cfg.default_model, agent_id, version=version)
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
                """SELECT wi.assignee_agent AS id, v.system_tools, v.tools,
                          COALESCE(wi.execution_mode, 'act') AS wi_execution_mode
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
            plan_run_is_act = str(run.get("execution_mode") or "act") != "plan"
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
                can_mention_by_agent[str(vr["id"])] = (
                    plan_run_is_act
                    and str(vr["wi_execution_mode"] or "act") != "plan"
                    and can_mention_peers_for_system_tools(vr_norm_sys)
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
            nonlocal state, text, suppress_message, partial_text, peer_calls, staged_handoffs
            nonlocal checkpoint_ref, failed_checkpoint_ref, pending_questions, rubric_summary
            with suppress(_ExpiredRunLeaseError), self.connection(True) as db:
                accepted, orig_lease_until = self._lock_and_check_lease(db, run)
                if not accepted or orig_lease_until is None:
                    return None, None
                locked_task = one(
                    db,
                    "SELECT id, thread_id, agent_id, version, human_turn_epoch, COALESCE(is_eval, FALSE) AS is_eval FROM tasks WHERE id = %s",
                    (run["task"],),
                )
                if not bool(locked_task.get("is_eval")) and (
                    run.get("sandbox_target") or run.get("sandbox_profile")
                ):
                    from .sandbox_journal import fence_revoked

                    member = run.get("initiating_user") or run["author"]
                    if (
                        state == "failed" and text == "channel_access_revoked"
                    ) or not self.can_access_task(run["ws"], member, run["task"], db=db):
                        # A revoked turn cannot install a checkpoint, deliver a
                        # draft, park a new wait, or dispatch a staged handoff.
                        fence_revoked(db, run["task"], member)
                        state, text, suppress_message = "failed", "channel_access_revoked", True
                        partial_text = peer_calls = staged_handoffs = None
                        checkpoint_ref = failed_checkpoint_ref = pending_questions = (
                            rubric_summary
                        ) = None
                eff_agent_id: str | None = (
                    str(run["agent_id"]) if run.get("agent_id") else None
                )
                cp_agent_id = eff_agent_id or str(locked_task["agent_id"])
                old_cp = db.execute(
                    "SELECT checkpoint_ref, input_seq FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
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
                                      r.mode, r.batch_id,
                                      COALESCE(r.execution_mode, 'act') AS execution_mode,
                                      m.seq AS msg_seq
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
                                or str(qcand.get("execution_mode") or "act")
                                != str(run.get("execution_mode") or "act")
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
                        and _table_exists_in_current_schema(db, "checkpoint_write_journal")
                    ):
                        new_branch = str(
                            checkpoint_ref.get("branch_thread_id")
                            or f"{thread_id_val}:{cp_agent_id}"
                        )
                        db.execute(
                            "DELETE FROM checkpoint_write_journal WHERE thread_id = %s",
                            (new_branch,),
                        )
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
                        new_branch_cmp = str(
                            checkpoint_ref.get("branch_thread_id")
                            or f"{thread_id_val}:{cp_agent_id}"
                        )
                        if old_lease and old_lease != new_lease and old_branch != new_branch_cmp:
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
                    has_pending_route = (
                        db.execute(
                            "SELECT 1 FROM pending_routes WHERE run = %s LIMIT 1",
                            (run["id"],),
                        ).fetchone()
                        is not None
                    )
                    root_otlp["is_eval"] = bool(locked_task.get("is_eval"))
                    root_otlp["is_bound_agent_run"] = (
                        not has_pending_route
                        and run.get("mode") not in ("stage_plan", "channel_ingest")
                    )
                    root_otlp["settled_agent_id"] = eff_agent_id or str(locked_task["agent_id"])
                    root_otlp["settled_version"] = (
                        int(run["version"])
                        if run.get("version") is not None
                        else int(locked_task["version"])
                    )
                if time.time() >= orig_lease_until:
                    raise _ExpiredRunLeaseError
                return obsolete_tid, root_otlp
            return None, None

        obsolete_branch, finalized_root = run_with_db_retry(_finish_step)
        if obsolete_branch:
            self.prune_checkpoint_branch(obsolete_branch)
        if finalized_root is not None:
            is_eval_finish = bool(finalized_root.get("is_eval") or run.get("is_eval"))
            if not is_eval_finish:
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
                if state in ("completed", "failed") and bool(
                    finalized_root.get("is_bound_agent_run")
                ):
                    with suppress(Exception):
                        self._maybe_auto_rollback_canary(
                            str(run.get("ws") or "workspace"),
                            finalized_root.get("settled_agent_id"),
                            finalized_root.get("settled_version"),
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
    def _rollback_journal_entries(db: TxConn, rows: Sequence[Mapping[str, Any]]) -> None:
        for j in rows:
            if j["existed"]:
                db.execute(
                    """INSERT INTO checkpoint_writes (
                           thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
                           channel, type, blob, task_path
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                       DO UPDATE SET
                           channel = EXCLUDED.channel,
                           type = EXCLUDED.type,
                           blob = EXCLUDED.blob,
                           task_path = EXCLUDED.task_path""",
                    (
                        j["thread_id"],
                        j["checkpoint_ns"],
                        j["checkpoint_id"],
                        j["task_id"],
                        j["idx"],
                        j["channel"],
                        j["type"],
                        j["blob"],
                        j["task_path"],
                    ),
                )
            else:
                db.execute(
                    """DELETE FROM checkpoint_writes
                       WHERE thread_id = %s AND checkpoint_ns = %s
                         AND checkpoint_id = %s AND task_id = %s AND idx = %s""",
                    (
                        j["thread_id"],
                        j["checkpoint_ns"],
                        j["checkpoint_id"],
                        j["task_id"],
                        j["idx"],
                    ),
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
        if _StoreExecutionMixin._lease_is_referenced(db, task_id, lease_id):
            return
        if not _table_exists_in_current_schema(db, "checkpoints"):
            return
        eff_agent = str(agent_id or "general")
        stable_tid = f"{thread_id}:{eff_agent}"
        branches = [b for b in (f"{thread_id}:{lease_id}", f"{thread_id}:{eff_agent}:{lease_id}") if b != stable_tid]
        for branch_tid in branches:
            db.execute("DELETE FROM checkpoint_writes WHERE thread_id = %s", (branch_tid,))
            db.execute("DELETE FROM checkpoint_blobs WHERE thread_id = %s", (branch_tid,))
            db.execute("DELETE FROM checkpoints WHERE thread_id = %s", (branch_tid,))
        if _table_exists_in_current_schema(db, "checkpoint_write_journal"):
            j_rows = db.execute(
                """SELECT * FROM checkpoint_write_journal
                   WHERE thread_id = %s AND lease = %s
                   ORDER BY seq DESC""",
                (stable_tid, lease_id),
            ).fetchall()
            if j_rows:
                _StoreExecutionMixin._rollback_journal_entries(db, j_rows)
                db.execute(
                    "DELETE FROM checkpoint_write_journal WHERE thread_id = %s AND lease = %s",
                    (stable_tid, lease_id),
                )
        aborted_cids = [
            (str(r["checkpoint_ns"]), str(r["checkpoint_id"]))
            for r in db.execute(
                """SELECT checkpoint_ns, checkpoint_id
                   FROM checkpoints
                   WHERE thread_id = %s AND metadata->>'agentos_lease' = %s""",
                (stable_tid, lease_id),
            ).fetchall()
        ]
        for c_ns, c_id in aborted_cids:
            db.execute(
                "DELETE FROM checkpoint_writes WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s",
                (stable_tid, c_ns, c_id),
            )
            db.execute(
                "DELETE FROM checkpoints WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s",
                (stable_tid, c_ns, c_id),
            )

    def prune_checkpoint_branch(self, branch_thread_id: str) -> None:
        with self.connection(True) as db:
            if not _table_exists_in_current_schema(db, "checkpoints"):
                return
            if _table_exists_in_current_schema(db, "checkpoint_write_journal"):
                db.execute(
                    "DELETE FROM checkpoint_write_journal WHERE thread_id = %s",
                    (branch_thread_id,),
                )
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
            _StoreExecutionMixin._recompute_task_status(db, str(run["task"]))
        return event
