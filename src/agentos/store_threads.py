"""Thread roster management, status recomputation, sleep/rename helpers, and thread queries."""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from . import peer_waits
from .db import (
    TxConn,
    jsonb,
)
from .execution_log import execution_log, record
from .general_tools import (
    normalize_version_tools,
)
from .metering import measure
from .store_observability import _StoreObservabilityMixin
from .store_types import (
    Problem,
    Row,
    _load_message_attachments_map,
    _table_exists_in_current_schema,
    one,
    resolve_rollout_version,
    route_state,
    uid,
)
from .telemetry import (
    run_trace_id,
)


class _StoreThreadsMixin(_StoreObservabilityMixin):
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
                       v.instructions, v.system_tools, v.tools, v.model, v.sandbox_profile,
                       COALESCE(v.approval_policy, 'none') AS approval_policy,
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
            eff = resolve(
                db,
                ws,
                self.cfg.default_model,
                str(row["agent_id"]),
                version=int(row["version"]),
            )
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
            ag_exists = one(
                db,
                "SELECT id FROM agents WHERE id = %s AND ws = %s",
                (agent_id, user["ws"]),
            )
            chosen_ver = resolve_rollout_version(
                db,
                str(user["ws"]),
                str(ag_exists["id"]),
                user_id=str(user["id"]),
                bucket_key=thread_id,
            )
            entry = self._enroll_task_agent(
                db,
                task_id=str(task["id"]),
                ws=str(task["ws"]),
                agent_id=str(ag_exists["id"]),
                version=chosen_ver,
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
            from .sandbox_projects import detach

            detach(db, task["id"], agent_id)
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
        from .model_connections import resolve, resolve_image

        del task_id
        setting = resolve(db, ws, self.cfg.default_model, agent_id, version=version)
        snap: dict[str, Any] = {
            "agent": {"revision": setting.get("revision"), "model": setting["model"]},
        }
        img_setting = resolve_image(db, ws, agent_id, version=version)
        if img_setting is not None:
            snap["image_gen"] = {
                "revision": img_setting.get("revision"),
                "model": img_setting["model"],
            }
        return snap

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
        img = snapshot.get("image_gen")
        if isinstance(img, Mapping):
            bind(
                db,
                run_id,
                "image_gen",
                {"revision": img.get("revision"), "model": str(img["model"])},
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
        target_sig = _StoreThreadsMixin._run_bindings_signature(db, target_run_id)
        tr = db.execute(
            "SELECT agent_id, COALESCE(execution_mode, 'act') AS execution_mode FROM runs WHERE id = %s",
            (target_run_id,),
        ).fetchone()
        if target_agent_id is None:
            target_agent_id = str(tr["agent_id"]) if tr and tr["agent_id"] else None
        target_exec_mode = str(tr["execution_mode"]) if tr else "act"
        candidates = db.execute(
            """SELECT id, author, reasoning_effort, agent_id, mode, batch_id,
                      COALESCE(execution_mode, 'act') AS execution_mode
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
                or str(cand.get("execution_mode") or "act") != target_exec_mode
                or _StoreThreadsMixin._run_bindings_signature(db, cid) != target_sig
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
                """SELECT state, lease, lease_until, author, reasoning_effort, agent_id,
                          COALESCE(execution_mode, 'act') AS execution_mode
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
                """SELECT id, author, reasoning_effort, agent_id, mode, batch_id,
                          COALESCE(execution_mode, 'act') AS execution_mode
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
                    or str(cand.get("execution_mode") or "act")
                    != str(locked.get("execution_mode") or "act")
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
            """SELECT seq, state, lease, lease_until, author, reasoning_effort, agent_id,
                      COALESCE(execution_mode, 'act') AS execution_mode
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
        target_sig = _StoreThreadsMixin._run_bindings_signature(db, str(run["id"]))
        queued = db.execute(
            """SELECT r.id, r.seq AS run_seq, r.author, r.reasoning_effort,
                      r.agent_id, r.mode, r.batch_id,
                      COALESCE(r.execution_mode, 'act') AS execution_mode,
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
                or str(cand.get("execution_mode") or "act")
                != str(locked.get("execution_mode") or "act")
                or _StoreThreadsMixin._run_bindings_signature(db, cid) != target_sig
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

            already_answered = db.execute(
                "SELECT 1 FROM runs WHERE task = %s AND question_id = %s LIMIT 1",
                (task["id"], question_id),
            ).fetchone()
            if already_answered is not None:
                raise Problem(409, "stale_question")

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
                if not remaining_pending:
                    db.execute(
                        "UPDATE thread_checkpoints SET interrupt_id = NULL WHERE task = %s AND agent_id = %s",
                        (task["id"], target_agent_id),
                    )
                return accepted
            paused_run = db.execute(
                """SELECT id, snapshot_msg_seq, work_item_id, batch_id, stage_index,
                          initiating_user, trigger_kind, triggered_by_agent, parent_run,
                          hop_index, human_turn_epoch,
                          COALESCE(execution_mode, 'act') AS execution_mode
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
                       execution_mode, question_id, answered_interrupt_id, rubric, has_rubric,
                       requests_logged, trace_id, queued_at, resume_payload, resumed_from_run,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s, 'rename_confirm',
                       %s, %s, %s, %s, %s,
                       TRUE, %s, %s, %s, %s,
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
                    str(paused_run["execution_mode"] or "act") if paused_run else "act",
                    question_id,
                    str(target_q["interrupt_id"]),
                    run_rubric,
                    has_run_rubric,
                    run_trace_id(run_id),
                    queued_now,
                    jsonb(resume_map),
                    paused_run["id"] if paused_run else None,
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
            setting = resolve(
                db,
                user["ws"],
                self.cfg.default_model,
                target_agent_id,
                version=target_version,
            )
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

    def approve_thread_tool_calls(
        self,
        user: Row,
        thread: str,
        question_id: str,
        decisions: Sequence[Mapping[str, Any]],
        request_id: str,
        *,
        reasoning_effort: str | None = None,
    ) -> Row:
        from .model_connections import bind, resolve

        if not decisions:
            raise Problem(422, "invalid_tool_approval")
        decision_summary = json.dumps(list(decisions), sort_keys=True, separators=(",", ":"))
        with self.connection(True) as db:
            db.execute(
                "SELECT pg_advisory_xact_lock("
                "hashtext('agentos_request_id'), hashtext(%s || ':' || %s || ':' || %s))",
                (str(user["ws"]), str(user["id"]), request_id),
            )
            fingerprint = peer_waits.fingerprint(
                ["tool_approval", thread, question_id, decision_summary, reasoning_effort]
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
                    old["run_mode"] != "tool_approval"
                    or old["thread_id"] != thread
                    or old["run_question_id"] != question_id
                    or old["run_decision"] != decision_summary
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
                "SELECT * FROM tasks WHERE thread_id = %s AND ws = %s FOR UPDATE",
                (thread, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")

            already_answered = db.execute(
                "SELECT 1 FROM runs WHERE task = %s AND question_id = %s LIMIT 1",
                (task["id"], question_id),
            ).fetchone()
            if already_answered is not None:
                raise Problem(409, "stale_question")

            active_pending = self._active_pending_questions(db, str(task["id"]))
            target_q = next(
                (
                    q
                    for q in active_pending
                    if q.get("question_id") == question_id and q.get("kind") == "tool_approval"
                ),
                None,
            )
            if target_q is None or not target_q.get("interrupt_id"):
                raise Problem(409, "stale_question")

            action_requests = list(target_q.get("action_requests") or ())
            if not action_requests or len(decisions) != len(action_requests):
                raise Problem(422, "invalid_tool_approval")

            normalized_decisions: list[dict[str, Any]] = []
            for dec, req_item in zip(decisions, action_requests, strict=True):
                if not isinstance(dec, Mapping) or not isinstance(req_item, Mapping):
                    raise Problem(422, "invalid_tool_approval")
                dtype = str(dec.get("type") or "").strip()
                locked_wire = str(req_item.get("wire_name") or req_item.get("name") or "").strip()
                if not locked_wire:
                    raise Problem(422, "invalid_tool_approval")
                if dtype == "approve":
                    normalized_decisions.append({"type": "approve"})
                elif dtype == "edit":
                    raw_args = dec.get("args")
                    if raw_args is None and isinstance(dec.get("edited_action"), Mapping):
                        raw_args = dec["edited_action"].get("args")
                    if not isinstance(raw_args, Mapping):
                        raise Problem(422, "invalid_tool_approval")
                    normalized_decisions.append(
                        {
                            "type": "edit",
                            "edited_action": {
                                "name": locked_wire,
                                "args": dict(raw_args),
                            },
                        }
                    )
                elif dtype == "reject":
                    raw_msg = dec.get("message")
                    clean_msg = str(raw_msg).strip()[:1000] if raw_msg is not None else ""
                    normalized_decisions.append(
                        {
                            "type": "reject",
                            **({"message": clean_msg} if clean_msg else {}),
                        }
                    )
                else:
                    raise Problem(422, "invalid_tool_approval")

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
            remaining_pending = [
                sq for sq in agent_pending if sq.get("question_id") != question_id
            ]
            resume_map: dict[str, Any] = {
                str(target_q["interrupt_id"]): {"decisions": normalized_decisions}
            }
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
                if not remaining_pending:
                    db.execute(
                        "UPDATE thread_checkpoints SET interrupt_id = NULL WHERE task = %s AND agent_id = %s",
                        (task["id"], target_agent_id),
                    )
                return accepted

            paused_run = db.execute(
                """SELECT id, snapshot_msg_seq, work_item_id, batch_id, stage_index,
                          initiating_user, trigger_kind, triggered_by_agent, parent_run,
                          hop_index, human_turn_epoch,
                          COALESCE(execution_mode, 'act') AS execution_mode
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
            run_rubric = (
                prior_rubric["rubric"] if (prior_rubric and prior_rubric["has_rubric"]) else None
            )
            has_run_rubric = bool(prior_rubric and prior_rubric["has_rubric"])
            inherited_exec_mode = (
                str(paused_run["execution_mode"]) if paused_run else "act"
            )

            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                       execution_mode, question_id, answered_interrupt_id, rubric, has_rubric,
                       requests_logged, trace_id, queued_at, resume_payload, resumed_from_run,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s, 'tool_approval',
                       %s, %s, %s, %s, %s,
                       TRUE, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s
                   )""",
                (
                    run_id,
                    task["id"],
                    user["ws"],
                    user["id"],
                    request_id,
                    decision_summary,
                    reasoning_effort,
                    inherited_exec_mode,
                    question_id,
                    str(target_q["interrupt_id"]),
                    run_rubric,
                    has_run_rubric,
                    run_trace_id(run_id),
                    queued_now,
                    jsonb(resume_map),
                    paused_run["id"] if paused_run else None,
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
            setting = resolve(
                db,
                user["ws"],
                self.cfg.default_model,
                target_agent_id,
                version=target_version,
            )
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
                    "mode": "tool_approval",
                    "question_id": question_id,
                    "decisions": [d["type"] for d in normalized_decisions],
                },
            )
            return task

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

        sandbox = db.execute(
            """SELECT bool_or(o.state IN ('dispatched','unknown','acknowledged')) AS unresolved,
                      bool_or(COALESCE((o.outcome->>'_effect')::boolean,
                        o.state='completed' AND o.outcome ?| ARRAY['generation','file_id','changed'])) AS wrote
               FROM runs r JOIN sandbox_operations o
                 ON o.task=r.task AND o.origin=coalesce(r.origin_run_id,r.id)
               WHERE r.task=%s AND r.id=%s""",
            (task_id, latest_run_id),
        ).fetchone()
        if sandbox and sandbox["unresolved"]:
            return True

        if (
            failed_err in {"tool_outcome_unknown", "write_replay_ambiguous"}
            or has_uncertain_writes(db, task_id, agent_id=agent_id)
        ):
            return True
        completed_write = db.execute(
            "SELECT 1 FROM pending_tool_writes WHERE task = %s AND run IN (SELECT id FROM runs WHERE origin_run_id = (SELECT origin_run_id FROM runs WHERE id = %s)) AND state = 'completed' LIMIT 1",
            (task_id, latest_run_id),
        ).fetchone()
        if completed_write is None and not (sandbox and sandbox["wrote"]):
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
                          AND NOT COALESCE(tasks.is_eval, FALSE)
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
                   WHERE t.thread_id = %s AND t.ws = %s AND NOT COALESCE(t.is_eval, FALSE)""",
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
                          COALESCE(r.execution_mode, 'act') AS run_execution_mode,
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
                has_sb_ops = _table_exists_in_current_schema(db, "sandbox_operations")
                sb_origin_sql = (
                    """EXISTS(
                        SELECT 1 FROM sandbox_operations o
                        WHERE o.ws = tf.ws AND o.task = tf.task AND o.run = tf.run
                          AND o.state = 'completed'
                          AND o.outcome->>'file_id' = tf.id
                    )"""
                    if has_sb_ops
                    else "FALSE"
                )
                exp_rows = db.execute(
                    f"""SELECT tf.id, tf.run, tf.display_name, tf.mime_type, tf.suffix,
                               tf.width, tf.height, tf.page_count, tf.size_bytes, tf.digest, tf.created,
                               r.agent_id AS export_agent_id,
                               COALESCE(a.display_name, v.name) AS export_agent_name,
                               {sb_origin_sql} AS from_sandbox
                        FROM thread_files tf
                        LEFT JOIN runs r ON r.id = tf.run AND r.ws = tf.ws AND r.task = tf.task
                        LEFT JOIN versions v ON v.agent = r.agent_id AND v.version = r.version
                        LEFT JOIN agents a ON a.id = r.agent_id AND a.ws = tf.ws
                        WHERE tf.task = %s AND tf.role = 'export'
                        ORDER BY tf.created, tf.id""",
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
                            "agent_id": str(er["export_agent_id"]) if er["export_agent_id"] else None,
                            "agent_name": str(er["export_agent_name"]) if er["export_agent_name"] else None,
                            "source_scope": "sandbox" if er["from_sandbox"] else "thread",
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
            from .sandbox_projects import inventory

            t["sandboxes"] = inventory(
                db, str(t["id"]), store=self, is_owner=t["owner"] == user["id"]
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
