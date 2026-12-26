"""Task and reply submission, Channel run enqueueing, and checkpoint rerun scheduling."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import Any

from . import peer_waits
from .db import (
    TxConn,
    jsonb,
)
from .execution_log import record
from .store_threads import _StoreThreadsMixin
from .store_types import (
    AGENT_BY_EXACT_VERSION,
    CURRENT_AGENTS,
    Problem,
    Row,
    one,
    parse_verify_directive,
    resolve_rollout_version,
    uid,
)
from .telemetry import (
    run_trace_id,
)


class _StoreSubmissionMixin(_StoreThreadsMixin):
    def enqueue(
        self,
        user: Row,
        text: str,
        request_id: str,
        agent: str | None = None,
        thread: str | None = None,
        question: str | None = None,
        *,
        sandbox_choices: dict[str, str] | None = None,
        confirm_shared: bool = False,
        agent_ids: Sequence[str] | None = None,
        mention_tokens: Sequence[Mapping[str, Any]] | None = None,
        transaction: TxConn | None = None,
        consent: bool = False,
        reasoning_effort: str | None = None,
        execution_mode: str | None = None,
        attachment_ids: Sequence[str] | None = None,
    ) -> Row:
        from . import media_policy
        from .mentions import resolve_mentions
        from .model_connections import bind, resolve
        from .thread_files import MAX_ATTACHMENTS_PER_MESSAGE, bind_staged_attachments_locked

        explicit_exec_mode: str | None = None
        if execution_mode is not None:
            explicit_exec_mode = str(execution_mode).strip()
            if explicit_exec_mode not in ("act", "plan"):
                raise Problem(422, "invalid_input")
        eff_exec_mode = explicit_exec_mode or "act"
        fp_exec_mode = explicit_exec_mode if (thread and question) else eff_exec_mode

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

        choices = {"choices": sandbox_choices or {}, "confirmed": confirm_shared}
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
                    fp_exec_mode,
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
                          COALESCE(r.execution_mode, 'act') AS run_execution_mode,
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
                    or (
                        (explicit_exec_mode is not None or not (thread and question))
                        and old["run_execution_mode"] != eff_exec_mode
                    )
                    or old["run_question_id"] != question
                    or (thread and thread != old["thread_id"])
                    or (explicit_new_task and (old.get("sandbox_choices") or {"choices": {}, "confirmed": False}) != choices)
                    or target_mismatch
                ):
                    raise Problem(409, "request_conflict")
                result = dict(old)
                for extra in (
                    "input",
                    "run_mode",
                    "run_reasoning_effort",
                    "run_execution_mode",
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
                    if matched_pq is not None and matched_pq.get("kind") == "tool_approval":
                        raise Problem(409, "tool_approval_required")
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
                                  hop_index, human_turn_epoch,
                                  COALESCE(execution_mode, 'act') AS execution_mode
                           FROM runs
                           WHERE task = %s AND COALESCE(agent_id, %s) = %s AND state = 'waiting'
                           ORDER BY seq DESC LIMIT 1""",
                        (task["id"], task["agent_id"], asking_agent_id),
                    ).fetchone()
                    if paused_run is not None:
                        if explicit_exec_mode is None:
                            eff_exec_mode = str(paused_run["execution_mode"] or "act")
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
                                db,
                                user["ws"],
                                self.cfg.default_model,
                                tid_target,
                                version=int(entry["version"]),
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
                raw_agents = [
                    dict(row)
                    for row in db.execute(CURRENT_AGENTS, (user["ws"],)).fetchall()
                ]
                available_agents: list[Row] = []
                for ag_row in raw_agents:
                    rv = resolve_rollout_version(
                        db,
                        str(user["ws"]),
                        str(ag_row["id"]),
                        user_id=str(user["id"]),
                        bucket_key=request_id,
                    )
                    if rv != int(ag_row["version"]):
                        cand_ag = db.execute(
                            AGENT_BY_EXACT_VERSION,
                            (user["ws"], ag_row["id"], rv),
                        ).fetchone()
                        if cand_ag is not None:
                            ag_row = dict(cand_ag)
                    available_agents.append(ag_row)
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
                        t_ver = resolve_rollout_version(
                            db,
                            str(user["ws"]),
                            tid_target,
                            user_id=str(user["id"]),
                            bucket_key=request_id,
                        )
                        t_setting = resolve(
                            db,
                            user["ws"],
                            self.cfg.default_model,
                            tid_target,
                            version=t_ver,
                        )
                        if any(kinds):
                            try:
                                media_policy.require_destination(
                                    db,
                                    kinds,
                                    tid_target,
                                    t_ver,
                                    t_setting,
                                    agent_name=str(info["name"]),
                                )
                            except Problem:
                                st_ver = resolve_rollout_version(db, str(user["ws"]), tid_target)
                                if st_ver == t_ver:
                                    raise
                                st_setting = resolve(
                                    db,
                                    user["ws"],
                                    self.cfg.default_model,
                                    tid_target,
                                    version=st_ver,
                                )
                                media_policy.require_destination(
                                    db,
                                    kinds,
                                    tid_target,
                                    st_ver,
                                    st_setting,
                                    agent_name=str(info["name"]),
                                )
                                t_ver = st_ver
                                t_setting = st_setting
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
                    chosen_ver = resolve_rollout_version(
                        db,
                        str(user["ws"]),
                        chosen_agent,
                        user_id=str(user["id"]),
                        bucket_key=request_id,
                    )
                    av = one(
                        db,
                        """SELECT a.id, v.version, v.model, a.display_name
                           FROM agents a
                           JOIN versions v ON a.id = v.agent
                           WHERE a.ws = %s AND a.id = %s AND v.version = %s""",
                        (user["ws"], chosen_agent, chosen_ver),
                    )
                    t_setting = resolve(
                        db,
                        user["ws"],
                        self.cfg.default_model,
                        str(av["id"]),
                        version=int(av["version"]),
                    )
                    if not options and any(kinds):
                        try:
                            media_policy.require_destination(
                                db,
                                kinds,
                                str(av["id"]),
                                int(av["version"]),
                                t_setting,
                                agent_name=str(av["display_name"]),
                            )
                        except Problem:
                            st_ver = resolve_rollout_version(db, str(user["ws"]), str(av["id"]))
                            if st_ver == int(av["version"]):
                                raise
                            av = one(
                                db,
                                """SELECT a.id, v.version, v.model, a.display_name
                                   FROM agents a
                                   JOIN versions v ON a.id = v.agent
                                   WHERE a.ws = %s AND a.id = %s AND v.version = %s""",
                                (user["ws"], chosen_agent, st_ver),
                            )
                            t_setting = resolve(
                                db,
                                user["ws"],
                                self.cfg.default_model,
                                str(av["id"]),
                                version=int(av["version"]),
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
                            t_setting["model"],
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

            if explicit_new_task:
                from .sandbox_projects import initial_assignments

                initial_assignments(
                    db, task, targets, sandbox_choices or {}, confirm_shared, store=self
                )
                db.execute("UPDATE tasks SET sandbox_choices=%s WHERE id=%s", (jsonb(choices), task_id))

            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort, mode,
                       execution_mode, question_id, answered_interrupt_id, rubric, has_rubric,
                       resumed_from_run, requests_logged, trace_id, queued_at, attachment_ids,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq, target_agents
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, TRUE, %s, %s, %s,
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
                    eff_exec_mode,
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
                               prompt, attachment_ids, reasoning_effort, execution_mode, rubric,
                               initiating_user, created_by_agent, hop_index,
                               human_turn_epoch, snapshot_msg_seq, run_id, created
                           ) VALUES (
                               %s, %s, %s, %s, %s, %s,
                               %s, '[]'::jsonb, 'planning', 'direct',
                               %s, %s, %s, %s, %s,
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
                            eff_exec_mode,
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
                    else resolve(
                        db,
                        user["ws"],
                        self.cfg.default_model,
                        run_agent_id,
                        version=run_version,
                    )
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
                setting = resolve(
                    db,
                    user["ws"],
                    self.cfg.default_model,
                    eff_agent,
                    version=eff_version if eff_agent is not None else None,
                )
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
        setting = resolve(
            db,
            ws,
            self.cfg.default_model,
            str(task["agent_id"]),
            version=int(task["version"]),
        )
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
                           reasoning_effort, execution_mode, rubric, initiating_user,
                           created_by_agent, hop_index, human_turn_epoch, snapshot_msg_seq, created)
                       SELECT %s, task, %s, 0, 0, assignee_agent, bound_model_snapshot, 'queued',
                              trigger_kind, prompt, attachment_ids, reasoning_effort,
                              COALESCE(execution_mode, 'act'), rubric, initiating_user,
                              created_by_agent, hop_index, human_turn_epoch,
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
            has_continuation = (
                latest.get("resume_payload") is not None
                or bool(latest.get("peer_resume"))
                or latest.get("question_id") is not None
            )
            preserve_continuation = False
            if has_continuation:
                failed_cp = latest.get("failed_checkpoint_ref")
                failed_cp_id = (
                    str(failed_cp.get("checkpoint_id") or "")
                    if isinstance(failed_cp, Mapping)
                    else ""
                )
                if not failed_cp_id:
                    preserve_continuation = True
                elif target_agent_id is not None:
                    tc_row = db.execute(
                        "SELECT checkpoint_ref FROM thread_checkpoints WHERE task = %s AND agent_id = %s",
                        (task_id, target_agent_id),
                    ).fetchone()
                    tc_cp_id = (
                        str(tc_row["checkpoint_ref"].get("checkpoint_id") or "")
                        if tc_row and isinstance(tc_row["checkpoint_ref"], Mapping)
                        else ""
                    )
                    if failed_cp_id == tc_cp_id:
                        preserve_continuation = True
                if not preserve_continuation and (
                    latest.get("resumed_from_run") or latest.get("peer_resume")
                ):
                    pb_row = db.execute(
                        "SELECT checkpoint_ref FROM peer_barriers WHERE successor = %s OR run = %s",
                        (latest["id"], latest.get("resumed_from_run")),
                    ).fetchone()
                    pb_cp_id = (
                        str(pb_row["checkpoint_ref"].get("checkpoint_id") or "")
                        if pb_row and isinstance(pb_row["checkpoint_ref"], Mapping)
                        else ""
                    )
                    if pb_cp_id and failed_cp_id == pb_cp_id:
                        preserve_continuation = True

            rerun_resume_payload = (
                latest.get("resume_payload") if preserve_continuation else None
            )
            rerun_question_id = (
                latest.get("question_id") if preserve_continuation else None
            )
            rerun_answered_interrupt_id = (
                latest.get("answered_interrupt_id") if preserve_continuation else None
            )
            rerun_peer_resume = (
                bool(latest.get("peer_resume")) if preserve_continuation else False
            )

            db.execute(
                """INSERT INTO runs (
                       id, task, ws, author, request_id, input, state, reasoning_effort,
                       mode, execution_mode, rubric, has_rubric, resumed_from_run, requests_logged,
                       trace_id, queued_at, attachment_ids,
                       agent_id, version, initiating_user, trigger_kind, triggered_by_agent,
                       parent_run, hop_index, human_turn_epoch, batch_id, stage_index,
                       work_item_id, snapshot_msg_seq, target_agents,
                       resume_payload, question_id, answered_interrupt_id, peer_resume
                   ) VALUES (
                       %s, %s, %s, %s, %s, %s, 'queued', %s,
                       %s, %s, %s, %s, %s, TRUE,
                       %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s,
                       %s, %s, %s,
                       %s, %s, %s, %s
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
                    str(latest.get("execution_mode") or "act"),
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
                    jsonb(rerun_resume_payload)
                    if rerun_resume_payload is not None
                    else None,
                    rerun_question_id,
                    rerun_answered_interrupt_id,
                    rerun_peer_resume,
                ),
            )
            db.execute(
                "UPDATE peer_barriers SET successor = %s WHERE successor = %s",
                (new_run, latest["id"]),
            )
            if rerun_peer_resume and latest.get("resumed_from_run"):
                db.execute(
                    "UPDATE peer_barriers SET successor = %s WHERE run = %s",
                    (new_run, latest["resumed_from_run"]),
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
            setting = resolve(
                db,
                user["ws"],
                self.cfg.default_model,
                eff_agent,
                version=eff_ver if eff_agent is not None else None,
            )
            bind(
                db,
                new_run,
                stage,
                setting,
                agent=eff_agent,
                version=eff_ver if eff_agent is not None else None,
                image_version=eff_ver if eff_agent is not None else None,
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
