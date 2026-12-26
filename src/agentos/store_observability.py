"""Trace spans, live execution receipts, local tool effect ledger, and Worker heartbeats."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any, cast

from .db import (
    TxConn,
    ensure_table_partitions_on_conn,
    jsonb,
    run_with_db_retry,
)
from .execution_log import record
from .general_tools import (
    sanitize_tool_diagnostic_args,
    sanitize_tool_diagnostic_result,
)
from .metering import Usage, measure
from .redaction import redact_text, redact_value, scrub_diagnostic_detail
from .store_auth_agents import _StoreAuthAgentsMixin
from .store_types import (
    Problem,
    Row,
    _ExpiredRunLeaseError,
    _table_exists_in_current_schema,
    one,
)
from .telemetry import (
    emit_otlp_log,
    emit_otlp_span,
    root_run_span_id,
    run_trace_id,
    truncate_redacted_json,
    truncate_redacted_text,
)


class _StoreObservabilityMixin(_StoreAuthAgentsMixin):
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
                "SELECT id, thread_id, ws, owner, status FROM tasks WHERE thread_id = %s AND ws = %s AND NOT COALESCE(is_eval, FALSE)",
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
                              p.content, p.tool_args, p.tool_result, p.error_detail, p.truncated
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
                        "error_detail": sr["error_detail"],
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

    def task_business_receipts(self, task_id: str, evaluated_run: str | None = None) -> list[Row]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.seq, c.run, COALESCE(c.remote_name, mt.name, c.name) AS tool,
                          c.name AS tool_id, c.status, c.args, c.result
                   FROM tool_calls c
                   JOIN runs r ON r.id = c.run
                   LEFT JOIN mcp_tools mt ON mt.id = c.name
                   WHERE r.task = %s AND c.status != 'superseded'
                     AND (NOT c.framework OR (r.id=%s AND c.name IN ('execute','export_file')
                          AND c.result->>'sandbox'='true' AND c.result->>'scope'='main'))
                   ORDER BY c.seq""",
                (task_id, evaluated_run),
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
            for k in (
                "input_delta",
                "reasoning_content",
                "content",
                "tool_args",
                "tool_result",
                "error_detail",
            )
        )
        prior_msg_cnt = 0
        in_delta_val: Any = None
        reasoning_val: str | None = None
        content_val: str | None = None
        t_args_val: Any = None
        t_res_val: Any = None
        err_det_val: dict[str, Any] | None = None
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
            if payload.get("error_detail") is not None:
                err_det_val = scrub_diagnostic_detail(payload["error_detail"], max_bytes=4096)
                truncated_flag = truncated_flag or bool(
                    err_det_val and err_det_val.get("_truncated") is True
                )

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
                               input_delta, reasoning_content, content, tool_args, tool_result,
                               error_detail, truncated
                           ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (created, span_id) DO UPDATE SET
                               input_delta = EXCLUDED.input_delta,
                               reasoning_content = EXCLUDED.reasoning_content,
                               content = EXCLUDED.content,
                               tool_args = EXCLUDED.tool_args,
                               tool_result = EXCLUDED.tool_result,
                               error_detail = EXCLUDED.error_detail,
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
                            jsonb(err_det_val) if err_det_val is not None else None,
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
        if bool(run.get("is_eval")):
            return committed_status != "superseded"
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
            if err_det_val is not None:
                log_body["error_detail"] = err_det_val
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
        reaped_evals = 0
        with suppress(Exception):
            from . import evals

            reaped_evals = evals.reap_expired_eval_trials(cast(Any, self), now=ts)
        trace_pruned = self.db.prune_trace_partitions(now=ts)
        ev_pruned = self.db.prune_run_events_partitions(now=ts)
        if (
            deleted_hb > 0
            or reaped_evals > 0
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
                    "reaped_eval_trials": reaped_evals,
                    "pruned_trace_spans": len(trace_pruned["trace_spans"]),
                    "pruned_trace_payloads": len(trace_pruned["trace_payloads"]),
                    "pruned_run_events": len(ev_pruned),
                },
                timestamp=ts,
            )
        return {
            "pruned_heartbeats": deleted_hb,
            "reaped_eval_trials": reaped_evals,
            **trace_pruned,
            "run_events": ev_pruned,
        }
