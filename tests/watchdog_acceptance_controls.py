"""Subprocess Worker and interactive/scripted controller commands for Watchdog V1 acceptance."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from watchdog_acceptance_support import (
    CANARY_GH_PAT,
    CANARY_OPENAI_KEY,
    FIXTURE_TOOL_DEFS,
    PRIVATE_MARKER,
    WatchdogFixtureServer,
)

from agentos.channels import ChannelPoller
from agentos.db import ensure_table_partitions_on_conn, jsonb, table_partition_name_for_month
from agentos.redaction import redact_value
from agentos.runtime import ChatModel, Worker, WorkerHeartbeatDaemon
from agentos.store import Row, Settings, Store, uid
from agentos.telemetry import root_run_span_id, run_trace_id
from agentos.watchdog import WATCHDOG_POLICY_VERSION, parse_worker_watchdog_mode


async def run_fixture_worker_async(provider_url: str, worker_slot: str) -> None:
    """Run a real AgentOS Worker connected to local `FIXTURE_TOOL_DEFS` and takeover hooks."""
    worker_watchdog_mode = parse_worker_watchdog_mode()
    store = Store(Settings.environment())
    store.initialize()
    draining = asyncio.Event()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    current_claimed: dict[str, Any] = {}
    orig_claim = store.claim
    orig_renew = store.renew
    orig_finish = store.finish

    def _wrapped_claim(worker: tuple[str, str] | None = None) -> Row | None:
        claimed = orig_claim(worker=worker)
        if claimed is not None:
            current_claimed.clear()
            current_claimed.update(claimed)
            hist = claimed.get("history") or []
            first_txt = str(hist[0].get("text") or "") if hist else ""
            if first_txt.startswith("WD write ambiguous"):
                with store.connection(True) as db:
                    db.execute(
                        """INSERT INTO pending_tool_writes (
                               task, call_key, run, tool, idempotency_key,
                               state, result_json, updated_at, args_hash
                           ) VALUES (
                               %s, 'legacy-prior-ambiguous', %s, 'local_write',
                               'superagent-legacy-amb', 'completed', %s, %s, NULL
                           )
                           ON CONFLICT (task, call_key) DO NOTHING""",
                        (claimed["task"], claimed["id"], jsonb({"written": True}), time.time()),
                    )
        return claimed

    def _wrapped_renew(run: Row) -> bool:
        if worker_slot == "worker-a":
            with suppress(Exception):
                st = httpx.get(f"{provider_url}/fixture/takeover/status", timeout=2.0).json()
                if st.get("freeze_heartbeat"):
                    return True
        return orig_renew(run)

    def _wrapped_finish(
        run: Row,
        state: str,
        value: str | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> bool:
        if worker_slot == "worker-a" and state == "waiting":
            hist = run.get("history") or []
            first_txt = str(hist[0].get("text") or "") if hist else ""
            if first_txt.startswith("WD takeover pause"):
                httpx.post(
                    f"{provider_url}/fixture/takeover/hold-pause",
                    json={"id": run["id"], "task": run["task"], "lease": run["lease"]},
                    timeout=300.0,
                )
                # Attempt a post-expiry 400-token late turn via real lease-gated renew + late wait publication
                if orig_renew(run):
                    store.model_call(run, f"late-a-{uid()}", str(run["model"]), 400, 40)
        return orig_finish(run, state, value, *args, **kwargs)

    store.claim = _wrapped_claim  # type: ignore[method-assign]
    store.renew = _wrapped_renew  # type: ignore[method-assign]
    store.finish = _wrapped_finish  # type: ignore[method-assign]

    try:
        headers = {"X-WD-Worker-Slot": worker_slot}
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(240.0, connect=12.0),
            headers=headers,
        ) as http:
            worker_id = os.getenv("AGENTOS_WORKER_ID", "") or worker_slot
            instance_id = f"{worker_slot}-{os.getpid()}"
            identity = (worker_id, instance_id)

            def _sync_plugin_ready(phase: str = "active") -> None:
                now = time.time()
                with store.connection(True) as db:
                    db.execute(
                        """INSERT INTO plugin_workers (worker_id, instance, phase, last_seen)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (worker_id) DO UPDATE
                               SET instance = EXCLUDED.instance,
                                   phase = EXCLUDED.phase,
                                   last_seen = EXCLUDED.last_seen""",
                        (worker_id, instance_id, phase, now),
                    )
                    db.execute(
                        """INSERT INTO plugin_instances (worker_id, instance)
                           VALUES (%s, %s) ON CONFLICT DO NOTHING""",
                        (worker_id, instance_id),
                    )
                    for r in db.execute("SELECT digest FROM plugin_wheels WHERE published = TRUE").fetchall():
                        db.execute(
                            """INSERT INTO plugin_installs (digest, worker_id, instance, target, status, attempt)
                               VALUES (%s, %s, %s, TRUE, 'ready', 1)
                               ON CONFLICT (digest, worker_id, instance) DO UPDATE
                                   SET status = 'ready'""",
                            (r["digest"], worker_id, instance_id),
                        )

            await asyncio.to_thread(_sync_plugin_ready, "active")

            async def _plugin_heartbeat_loop() -> None:
                while not stop.is_set():
                    with suppress(Exception):
                        await asyncio.to_thread(
                            _sync_plugin_ready,
                            "draining" if draining.is_set() else "active",
                        )
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=5.0)
                    except TimeoutError:
                        pass

            hb_daemon = WorkerHeartbeatDaemon(
                store,
                worker_id=worker_id,
                instance=instance_id,
                managed=True,
                watchdog_mode=worker_watchdog_mode,
            )
            drain_tasks: set[asyncio.Task[None]] = set()

            def _request_drain() -> None:
                if not draining.is_set():
                    draining.set()
                    t = loop.create_task(asyncio.to_thread(hb_daemon.begin_drain))
                    drain_tasks.add(t)
                    t.add_done_callback(drain_tasks.discard)
                else:
                    stop.set()

            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(_request_drain))

            async def _call_fixture_tool(name: str, args: Row) -> object:
                resp = await http.post(
                    f"{provider_url}/fixture/tool",
                    json={
                        "name": name,
                        "args": args,
                        "worker_slot": worker_slot,
                        "run": {
                            "id": current_claimed.get("id"),
                            "task": current_claimed.get("task"),
                            "lease": current_claimed.get("lease"),
                        },
                    },
                    timeout=240.0,
                )
                resp.raise_for_status()
                return resp.json()["result"]

            worker = Worker(
                store,
                ChatModel(http, FIXTURE_TOOL_DEFS),
                _call_fixture_tool,
            )
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(_plugin_heartbeat_loop())
                tasks.create_task(hb_daemon.serve(stop))
                tasks.create_task(ChannelPoller(store, http).serve(draining))
                while not draining.is_set():
                    if await worker.once(identity, heartbeat=hb_daemon):
                        continue
                    try:
                        await asyncio.wait_for(draining.wait(), timeout=0.2)
                    except TimeoutError:
                        pass
                if drain_tasks:
                    with suppress(Exception):
                        await asyncio.gather(*list(drain_tasks))
                stop.set()
    finally:
        store.close()


class WatchdogController:
    """Interactive and programmatic test controller for a disposable Watchdog workspace."""

    def __init__(
        self,
        *,
        script_path: Path,
        scoped_dsn: str,
        api_base: str,
        provider_url: str,
        clean_env: dict[str, str],
        initial_mode: str | None,
        accounts: dict[str, str],
        agents: dict[str, str],
        fixture: WatchdogFixtureServer,
        channel_map_path: Path,
        channel_id: str,
        oauth_server_id: str,
    ) -> None:
        self.script_path = script_path
        self.scoped_dsn = scoped_dsn
        self.api_base = api_base
        self.provider_url = provider_url
        self.clean_env = dict(clean_env)
        self.current_mode = initial_mode
        self.accounts = dict(accounts)
        self.agents = dict(agents)
        self.fixture = fixture
        self.channel_map_path = channel_map_path
        self.channel_id = channel_id
        self.oauth_server_id = oauth_server_id
        self.worker_a: subprocess.Popen[bytes] | None = None
        self.worker_b: subprocess.Popen[bytes] | None = None
        self.seeded_explorer: dict[str, Any] = {}
        self.seeded_access: dict[str, Any] = {}
        self.seeded_replay: dict[str, Any] = {}

    def spawn_worker(self, slot: str, mode: str | None) -> subprocess.Popen[bytes]:
        env = dict(self.clean_env)
        env.pop("AGENTOS_WATCHDOG_MODE", None)
        if mode is not None:
            env["AGENTOS_WATCHDOG_MODE"] = mode
        env["AGENTOS_WORKER_ID"] = slot
        proc = subprocess.Popen(
            [
                sys.executable,
                str(self.script_path),
                "--worker-subproc",
                "--provider-url",
                self.provider_url,
                "--worker-slot",
                slot,
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if slot == "worker-a":
            self.worker_a = proc
            self.current_mode = mode
        else:
            self.worker_b = proc
        return proc

    @staticmethod
    def stop_proc(proc: subprocess.Popen[bytes] | None) -> None:
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def close_workers(self) -> None:
        self.stop_proc(self.worker_b)
        self.worker_b = None
        self.stop_proc(self.worker_a)
        self.worker_a = None

    @contextmanager
    def client_for(self, username: str) -> Iterator[httpx.Client]:
        with httpx.Client(
            base_url=self.api_base,
            headers={"X-Workspace-Request": "1"},
            timeout=30.0,
        ) as c:
            c.post(
                "/api/login",
                json={"username": username, "password": self.accounts[username]},
            ).raise_for_status()
            yield c

    def _open_store(self) -> Store:
        return Store(Settings(self.scoped_dsn, "owner", self.accounts["owner"]))

    def execute(self, raw_cmd: str) -> dict[str, Any]:
        parts = raw_cmd.strip().split()
        if not parts:
            return {"ok": True}
        verb = parts[0].lower()

        if verb == "ledger":
            entries = self.fixture.sanitized_ledger()
            return {"count": len(entries), "side_effects": self.fixture.side_effects, "entries": entries}

        if verb == "release":
            with self.fixture.lock:
                self.fixture.takeover_freeze_hb = False
            self.fixture.gate.set()
            self.fixture.takeover_release.set()
            return {"released": True}

        if verb == "restart":
            new_mode = parts[1].lower() if len(parts) > 1 else self.current_mode
            if new_mode == "unset":
                new_mode = None
            self.stop_proc(self.worker_a)
            proc = self.spawn_worker("worker-a", new_mode)
            time.sleep(0.4)
            return {"restarted": "worker-a", "pid": proc.pid, "mode": new_mode or "observe (unset)"}

        if verb == "spawn" and len(parts) >= 2 and parts[1] == "worker-b":
            b_mode = parts[2].lower() if len(parts) > 2 else "observe"
            self.stop_proc(self.worker_b)
            proc = self.spawn_worker("worker-b", b_mode)
            deadline = time.monotonic() + 8.0
            with self.client_for("owner") as c:
                while time.monotonic() < deadline:
                    obs = c.get("/api/observability").raise_for_status().json()
                    if any(w["worker_id"] == "worker-b" and w["state"] != "draining" for w in obs["workers"]["items"]):
                        break
                    time.sleep(0.15)
            return {"spawned": "worker-b", "pid": proc.pid, "mode": b_mode}

        if verb == "stop" and len(parts) >= 2 and parts[1] == "worker-b":
            self.stop_proc(self.worker_b)
            self.worker_b = None
            store = self._open_store()
            try:
                with store.connection(True) as db:
                    db.execute("DELETE FROM worker_heartbeats WHERE worker_id = 'worker-b'")
            finally:
                store.close()
            return {"stopped": "worker-b"}

        if raw_cmd.strip() == "seed explorer":
            return self._seed_explorer()

        if verb == "prune" and len(parts) >= 2 and parts[1] == "spans":
            days = int(parts[2]) if len(parts) > 2 else 90
            ref_now = float(self.seeded_explorer.get("now") or time.time())
            store = self._open_store()
            try:
                pruned = store.db.prune_trace_partitions(
                    now=ref_now,
                    span_retention_days=days,
                    payload_retention_days=3650,
                )
            finally:
                store.close()
            return {"pruned": pruned, "days": days}

        if raw_cmd.strip() == "audit partitions":
            return self._audit_partitions()

        if verb == "audit" and len(parts) >= 2 and parts[1] == "checkpoint":
            target_task = parts[2] if len(parts) > 2 else None
            return asyncio.run(self._audit_checkpoint(target_task))

        if raw_cmd.strip() == "probe answers":
            return self._probe_answers()

        if verb == "probe" and len(parts) >= 2 and parts[1] == "rerun":
            target_task = parts[2] if len(parts) > 2 else None
            return self._probe_rerun(target_task)

        if verb == "mention" and len(parts) >= 3 and parts[1] == "bob":
            msg_txt = " ".join(parts[2:])
            comment = self.fixture.add_github_comment("gh-bob", f"@agent {msg_txt}")
            store = self._open_store()
            try:
                with store.connection(True) as db:
                    db.execute("UPDATE event_channels SET next_due = 0 WHERE id = %s", (self.channel_id,))
            finally:
                store.close()
            return {"queued_comment_id": comment["id"], "author": "gh-bob"}

        if raw_cmd.strip() == "seed access":
            return self._seed_access()

        if raw_cmd.strip() == "audit redaction":
            return self._audit_redaction()

        if raw_cmd.strip() == "probe access":
            return self._probe_access()

        if raw_cmd.strip() == "revoke bob":
            self.channel_map_path.write_text(
                "users:\n  alice: gh-alice\n  bob: gh-bob\nrepositories:\n  demo/shop:\n    developers: []\n",
                encoding="utf-8",
            )
            return {"revoked": "bob", "repository": "demo/shop"}

        if raw_cmd.strip() == "seed replay":
            return self._seed_replay()

        if verb == "prune" and len(parts) >= 2 and parts[1] == "payloads":
            target_run = parts[2] if len(parts) > 2 else None
            return self._prune_payloads(target_run)

        if raw_cmd.strip() == "probe mismatch":
            return self._probe_mismatch()

        if verb == "takeover":
            return self._trigger_takeover()

        if raw_cmd.strip() == "audit leases":
            return self._audit_leases()

        return {"error": f"unknown_command:{raw_cmd.strip()}"}

    def _seed_explorer(self) -> dict[str, Any]:
        now = time.time()
        cutoff = now - 90 * 86400
        c_dt = datetime.fromtimestamp(cutoff, UTC)
        m_ret_start = datetime(c_dt.year, c_dt.month, 1, tzinfo=UTC).timestamp()
        if cutoff - m_ret_start < 1200:
            # Ensure straddling month strictly contains timestamps before cutoff
            ts_retained = m_ret_start + max(60.0, (cutoff - m_ret_start) / 2.0)
        else:
            ts_retained = m_ret_start + 3600.0
        ts_expired = m_ret_start - 15 * 86400.0
        exp_dt = datetime.fromtimestamp(ts_expired, UTC)
        ret_dt = datetime.fromtimestamp(ts_retained, UTC)
        m_exp_part = table_partition_name_for_month("trace_spans", exp_dt.year, exp_dt.month)
        m_ret_part = table_partition_name_for_month("trace_spans", ret_dt.year, ret_dt.month)

        store = self._open_store()
        created_ids: dict[str, str] = {}
        try:
            with store.connection(True) as db:
                ensure_table_partitions_on_conn(
                    db, "trace_spans", [ts_expired, ts_retained, now - 10 * 86400, now]
                )
                ensure_table_partitions_on_conn(
                    db, "run_events", [ts_expired, ts_retained, now - 10 * 86400, now]
                )
                alice = db.execute("SELECT id, ws FROM users WHERE username = 'alice'").fetchone()
                assert alice is not None
                ws = str(alice["ws"])
                alice_id = str(alice["id"])
                router = db.execute("SELECT id FROM routers WHERE ws = %s LIMIT 1", (ws,)).fetchone()
                assert router is not None
                router_id = str(router["id"])
                agent_id = self.agents["qa_reviewer"]

                def _mk_summary(
                    *,
                    actions: list[str],
                    highest: str | None,
                    paused: bool,
                    obs_count: int,
                    last_at: float | None,
                    dec_id: str | None = None,
                ) -> dict[str, Any]:
                    return {
                        "coverage": "full",
                        "policy_version": WATCHDOG_POLICY_VERSION,
                        "worker_mode": "enforce",
                        "mode": "enforce",
                        "observed_count": obs_count,
                        "action_count": len(actions),
                        "actions": actions,
                        "highest_action": highest,
                        "primary_reason": "repeat_error" if (actions or obs_count) else None,
                        "outcome": "waiting" if paused else ("recovered" if actions else None),
                        "paused": paused,
                        "decision_id": dec_id or (f"wd_{secrets.token_hex(5)}" if (actions or obs_count) else None),
                        "last_event_at": last_at,
                    }

                def _insert_task_runs(
                    label: str,
                    title: str,
                    status: str,
                    runs_spec: list[dict[str, Any]],
                    *,
                    question_id: str | None = None,
                ) -> str:
                    t_id = f"task_wd13_{secrets.token_hex(5)}"
                    th_id = f"th_wd13_{secrets.token_hex(5)}"
                    t_created = float(runs_spec[0]["queued_at"])
                    db.execute(
                        """INSERT INTO tasks (
                               id, thread_id, router_id, ws, owner, agent_id, version, model,
                               title, status, question_id, created
                           ) VALUES (%s, %s, %s, %s, %s, %s, 1, 'wd-fixture-v1', %s, %s, %s, %s)""",
                        (t_id, th_id, router_id, ws, alice_id, agent_id, title, status, question_id, t_created),
                    )
                    db.execute(
                        "INSERT INTO task_members (member, task) VALUES (%s, %s)",
                        (alice_id, t_id),
                    )
                    last_msg_seq = 0
                    last_p_qs: list[dict[str, Any]] = []
                    last_lease = ""
                    for idx, rs in enumerate(runs_spec, start=1):
                        r_id = f"run_wd13_{secrets.token_hex(5)}"
                        q_at = float(rs["queued_at"])
                        r_state = str(rs["state"])
                        att = int(rs.get("attempt", 1))
                        lease = str(rs.get("lease") or f"lease_{r_id}")
                        last_lease = lease
                        lease_until = rs.get("expires")
                        t_trace = run_trace_id(r_id)
                        committed_lease = None if r_state == "running" else lease
                        w_sum = jsonb(rs["watchdog_summary"]) if rs.get("watchdog_summary") is not None else None
                        db.execute(
                            """INSERT INTO runs (
                                   id, task, ws, author, request_id, input, state,
                                   lease, lease_until, attempts, first_started_at,
                                   trace_id, committed_lease, queued_at, watchdog_summary
                               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            (
                                r_id,
                                t_id,
                                ws,
                                alice_id,
                                f"req_{r_id}",
                                title,
                                r_state,
                                lease if r_state == "running" else None,
                                lease_until,
                                att,
                                q_at + 0.1,
                                t_trace,
                                committed_lease,
                                q_at,
                                w_sum,
                            ),
                        )
                        msg_row = db.execute(
                            """INSERT INTO messages (task, run, role, text, created)
                               VALUES (%s, %s, 'user', %s, %s) RETURNING seq""",
                            (t_id, r_id, title, q_at),
                        ).fetchone()
                        assert msg_row is not None
                        last_msg_seq = int(msg_row["seq"])
                        if rs.get("pending_questions"):
                            last_p_qs = list(rs["pending_questions"])
                        if r_state == "completed":
                            db.execute(
                                "INSERT INTO messages (task, run, role, text, created) VALUES (%s, %s, 'assistant', %s, %s)",
                                (t_id, r_id, f"Completed {title}", q_at + 5.0),
                            )
                        db.execute(
                            """INSERT INTO model_calls (
                                   id, run, model, input, output, cached_input
                               ) VALUES (%s, %s, 'wd-fixture-v1', 500, 50, 100)""",
                            (f"mc_{r_id}", r_id),
                        )
                        r_root = root_run_span_id(r_id, att)
                        db.execute(
                            """INSERT INTO trace_spans (
                                   created, span_id, trace_id, parent_span_id, task, run, ws,
                                   attempt, lease, operation, stage, name, status, started_at,
                                   ended_at, duration_ms, attributes
                               ) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s, 'invoke_agent', 'run', 'run',
                                         'ok', %s, %s, 1200, %s)""",
                            (q_at, r_root, t_trace, t_id, r_id, ws, att, lease, q_at, q_at + 1.2, jsonb({})),
                        )
                        chat_sp = uuid4().hex[:16]
                        db.execute(
                            """INSERT INTO trace_spans (
                                   created, span_id, trace_id, parent_span_id, task, run, ws,
                                   attempt, lease, operation, stage, name, status, started_at,
                                   ended_at, duration_ms, attributes
                               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'chat', 'agent', 'chat',
                                         'ok', %s, %s, 400, %s)""",
                            (
                                q_at + 0.2,
                                chat_sp,
                                t_trace,
                                r_root,
                                t_id,
                                r_id,
                                ws,
                                att,
                                lease,
                                q_at + 0.2,
                                q_at + 0.6,
                                jsonb({"agentos.turn_index": 1, "gen_ai.usage.input_tokens": 500}),
                            ),
                        )
                        if rs.get("superseded_attempt"):
                            sup_sp = uuid4().hex[:16]
                            db.execute(
                                """INSERT INTO trace_spans (
                                       created, span_id, trace_id, parent_span_id, task, run, ws,
                                       attempt, lease, operation, stage, name, status, started_at,
                                       ended_at, duration_ms, attributes
                                   ) VALUES (%s, %s, %s, NULL, %s, %s, %s, 1, 'sup-lease', 'watchdog', 'watchdog', 'pause',
                                             'superseded', %s, %s, 0, %s)""",
                                (
                                    q_at + 0.05,
                                    sup_sp,
                                    t_trace,
                                    t_id,
                                    r_id,
                                    ws,
                                    q_at + 0.05,
                                    q_at + 0.05,
                                    jsonb({"agentos.watchdog.action": "pause", "agentos.watchdog.decision_id": "wd_sup"}),
                                ),
                            )
                        w_dict = rs.get("watchdog_summary")
                        if isinstance(w_dict, dict) and (w_dict.get("action_count") or w_dict.get("observed_count")):
                            dec_id = str(w_dict.get("decision_id") or f"wd_{secrets.token_hex(4)}")
                            act_val = w_dict.get("highest_action")
                            db.execute(
                                """INSERT INTO trace_spans (
                                       created, span_id, trace_id, parent_span_id, task, run, ws,
                                       attempt, lease, operation, stage, name, status, started_at,
                                       ended_at, duration_ms, attributes
                                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'watchdog', 'watchdog', %s,
                                             'ok', %s, %s, 0, %s)""",
                                (
                                    q_at + 0.8,
                                    uuid4().hex[:16],
                                    t_trace,
                                    r_root,
                                    t_id,
                                    r_id,
                                    ws,
                                    att,
                                    lease,
                                    str(act_val or "observe"),
                                    q_at + 0.8,
                                    q_at + 0.8,
                                    jsonb(
                                        {
                                            "agentos.watchdog.decision_id": dec_id,
                                            "agentos.watchdog.policy_version": WATCHDOG_POLICY_VERSION,
                                            "agentos.watchdog.mode": "enforce",
                                            "agentos.watchdog.reason": "repeat_error",
                                            "agentos.watchdog.action": act_val,
                                            "agentos.watchdog.outcome": "waiting" if w_dict.get("paused") else "recovered",
                                            "agentos.watchdog.evidence_span_ids": [chat_sp],
                                        }
                                    ),
                                ),
                            )
                        del idx
                    if status == "waiting" and question_id and last_p_qs:
                        db.execute(
                            """INSERT INTO thread_checkpoints (
                                   task, agent_id, checkpoint_ref, interrupt_id, input_seq,
                                   question_id, question_options, pending_questions
                               ) VALUES (%s, 'general', %s, %s, %s, %s, %s, %s)""",
                            (
                                t_id,
                                jsonb({"lease": last_lease, "checkpoint_id": f"cp_{t_id}"}),
                                f"intr_{t_id}",
                                last_msg_seq,
                                question_id,
                                jsonb(last_p_qs[0].get("options") or []),
                                jsonb(last_p_qs),
                            ),
                        )
                    created_ids[label] = t_id
                    return t_id

                # 4 Watchdog-paused tasks
                q_p1 = f"q_wd_{secrets.token_hex(4)}"
                _insert_task_runs(
                    "paused_waiting",
                    "WD list paused-waiting",
                    "waiting",
                    [
                        {
                            "queued_at": now - 720,
                            "state": "waiting",
                            "pending_questions": [
                                {
                                    "question_id": q_p1,
                                    "kind": "watchdog",
                                    "text": "Watchdog paused execution.",
                                    "options": ["Continue", "Finish with available evidence"],
                                    "watchdog": {"reason": "repeat_error", "decision_id": "wd_p1"},
                                }
                            ],
                            "watchdog_summary": _mk_summary(
                                actions=["nudge", "wrap_up", "pause"],
                                highest="pause",
                                paused=True,
                                obs_count=3,
                                last_at=now - 600,
                                dec_id="wd_p1",
                            ),
                        }
                    ],
                    question_id=q_p1,
                )
                _insert_task_runs(
                    "paused_cross_window",
                    "WD list paused-cross-window",
                    "completed",
                    [
                        {
                            "queued_at": now - 25 * 3600,
                            "state": "waiting",
                            "watchdog_summary": _mk_summary(
                                actions=["nudge", "wrap_up", "pause"],
                                highest="pause",
                                paused=True,
                                obs_count=3,
                                last_at=now - 3600,
                                dec_id="wd_p2",
                            ),
                        },
                        {
                            "queued_at": now - 2100,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[], highest=None, paused=False, obs_count=0, last_at=None
                            ),
                        },
                    ],
                )
                _insert_task_runs(
                    "paused_retained",
                    "WD list paused-retained-month",
                    "completed",
                    [
                        {
                            "queued_at": ts_retained,
                            "state": "waiting",
                            "watchdog_summary": _mk_summary(
                                actions=["nudge", "wrap_up", "pause"],
                                highest="pause",
                                paused=True,
                                obs_count=3,
                                last_at=ts_retained + 30,
                                dec_id="wd_p3",
                            ),
                        },
                        {
                            "queued_at": ts_retained + 120,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[], highest=None, paused=False, obs_count=0, last_at=None
                            ),
                        },
                    ],
                )
                _insert_task_runs(
                    "paused_expired",
                    "WD list paused-expired-month",
                    "completed",
                    [
                        {
                            "queued_at": ts_expired,
                            "state": "waiting",
                            "watchdog_summary": _mk_summary(
                                actions=["nudge", "wrap_up", "pause"],
                                highest="pause",
                                paused=True,
                                obs_count=3,
                                last_at=ts_expired + 30,
                                dec_id="wd_p4",
                            ),
                        },
                        {
                            "queued_at": ts_expired + 120,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[], highest=None, paused=False, obs_count=0, last_at=None
                            ),
                        },
                    ],
                )

                # 8 non-paused intervened tasks
                _insert_task_runs(
                    "intervened_running",
                    "WD list intervened-running",
                    "running",
                    [
                        {
                            "queued_at": now - 900,
                            "state": "running",
                            "attempt": 2,
                            "lease": "seed-active-lease",
                            "expires": now + 7200,
                            "superseded_attempt": True,
                            "watchdog_summary": _mk_summary(
                                actions=["path_correction", "nudge"],
                                highest="nudge",
                                paused=False,
                                obs_count=1,
                                last_at=now - 900,
                            ),
                        }
                    ],
                )
                _insert_task_runs(
                    "intervened_child",
                    "WD list intervened-child-returned",
                    "completed",
                    [
                        {
                            "queued_at": now - 1200,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=["nudge", "wrap_up", "child_returned"],
                                highest="child_returned",
                                paused=False,
                                obs_count=2,
                                last_at=now - 1200,
                            ),
                        }
                    ],
                )
                _insert_task_runs(
                    "intervened_72h_then_obs",
                    "WD list intervened-72h-then-observed",
                    "completed",
                    [
                        {
                            "queued_at": now - 72 * 3600,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=["nudge"],
                                highest="nudge",
                                paused=False,
                                obs_count=1,
                                last_at=now - 72 * 3600,
                            ),
                        },
                        {
                            "queued_at": now - 1500,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[],
                                highest=None,
                                paused=False,
                                obs_count=2,
                                last_at=now - 1500,
                            ),
                        },
                    ],
                )
                for idx in range(5):
                    ts_old = now - (3 + idx) * 86400
                    acts = ["path_correction"] if idx == 0 else ["nudge"]
                    _insert_task_runs(
                        f"intervened_hist_{idx + 1}",
                        f"WD list intervened-hist-{idx + 1}",
                        "completed",
                        [
                            {
                                "queued_at": ts_old,
                                "state": "completed",
                                "watchdog_summary": _mk_summary(
                                    actions=acts,
                                    highest=acts[-1],
                                    paused=False,
                                    obs_count=1,
                                    last_at=ts_old,
                                ),
                            }
                        ],
                    )

                # 4 non-intervened tasks
                _insert_task_runs(
                    "observed_only",
                    "WD list observed-only",
                    "completed",
                    [
                        {
                            "queued_at": now - 2100,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[],
                                highest=None,
                                paused=False,
                                obs_count=2,
                                last_at=now - 2100,
                            ),
                        }
                    ],
                )
                _insert_task_runs(
                    "clean_supervised",
                    "WD list clean-supervised",
                    "completed",
                    [
                        {
                            "queued_at": now - 2400,
                            "state": "completed",
                            "watchdog_summary": _mk_summary(
                                actions=[], highest=None, paused=False, obs_count=0, last_at=None
                            ),
                        }
                    ],
                )
                q_n3 = f"q_ord_{secrets.token_hex(4)}"
                _insert_task_runs(
                    "ordinary_ask_user",
                    "WD list ordinary-ask-user",
                    "waiting",
                    [
                        {
                            "queued_at": now - 2700,
                            "state": "waiting",
                            "pending_questions": [
                                {"question_id": q_n3, "text": "Which city?", "options": ["Shanghai", "Singapore"]}
                            ],
                            "watchdog_summary": _mk_summary(
                                actions=[], highest=None, paused=False, obs_count=0, last_at=None
                            ),
                        }
                    ],
                    question_id=q_n3,
                )
                _insert_task_runs(
                    "legacy_null",
                    "WD list legacy-pre-watchdog",
                    "completed",
                    [
                        {
                            "queued_at": now - 10 * 86400,
                            "state": "completed",
                            "watchdog_summary": None,
                        }
                    ],
                )
        finally:
            store.close()

        self.seeded_explorer = {
            "now": now,
            "m_expired_partition": m_exp_part,
            "m_retained_partition": m_ret_part,
            "tasks": created_ids,
        }
        return {
            "seeded_tasks": len(created_ids),
            "m_expired_partition": m_exp_part,
            "m_retained_partition": m_ret_part,
            "tasks": created_ids,
        }

    def _audit_partitions(self) -> dict[str, Any]:
        exp_p = str(self.seeded_explorer.get("m_expired_partition") or "")
        ret_p = str(self.seeded_explorer.get("m_retained_partition") or "")
        tasks_map = dict(self.seeded_explorer.get("tasks") or {})
        store = self._open_store()
        try:
            with store.connection() as db:
                attached = {
                    str(r["child"])
                    for r in db.execute(
                        """SELECT c.relname AS child
                           FROM pg_inherits i
                           JOIN pg_class p ON p.oid = i.inhparent
                           JOIN pg_class c ON c.oid = i.inhrelid
                           JOIN pg_namespace n ON n.oid = p.relnamespace
                           WHERE n.nspname = current_schema()
                             AND p.relname = 'trace_spans'"""
                    ).fetchall()
                }
                exp_spans = 0
                ret_spans = 0
                if tasks_map.get("paused_expired"):
                    row = db.execute(
                        "SELECT COUNT(*) AS cnt FROM trace_spans WHERE task = %s",
                        (tasks_map["paused_expired"],),
                    ).fetchone()
                    exp_spans = int(row["cnt"]) if row else 0
                if tasks_map.get("paused_retained"):
                    row = db.execute(
                        "SELECT COUNT(*) AS cnt FROM trace_spans WHERE task = %s",
                        (tasks_map["paused_retained"],),
                    ).fetchone()
                    ret_spans = int(row["cnt"]) if row else 0
        finally:
            store.close()
        return {
            "m_expired_partition": exp_p,
            "m_expired_attached": exp_p in attached,
            "m_expired_spans": exp_spans,
            "m_retained_partition": ret_p,
            "m_retained_attached": ret_p in attached,
            "m_retained_spans": ret_spans,
        }

    async def _audit_checkpoint(self, task_id: str | None) -> dict[str, Any]:
        store = self._open_store()
        try:
            with store.connection() as db:
                if task_id:
                    row = db.execute(
                        """SELECT t.id AS task_id, t.thread_id, r.id AS run_id, r.failed_checkpoint_ref
                           FROM tasks t JOIN runs r ON r.task = t.id
                           WHERE t.id = %s ORDER BY r.seq DESC LIMIT 1""",
                        (task_id,),
                    ).fetchone()
                else:
                    row = db.execute(
                        """SELECT t.id AS task_id, t.thread_id, r.id AS run_id, r.failed_checkpoint_ref
                           FROM tasks t JOIN runs r ON r.task = t.id
                           WHERE r.failed_checkpoint_ref IS NOT NULL
                           ORDER BY r.seq DESC, t.created DESC LIMIT 1"""
                    ).fetchone()
                if row is None or not row["failed_checkpoint_ref"]:
                    return {"found": False}
                fref = dict(row["failed_checkpoint_ref"])
                branch_tid = f"{row['thread_id']}:{fref['lease']}"
            async with AsyncPostgresSaver.from_conn_string(self.scoped_dsn) as saver:
                tup = await saver.aget_tuple({"configurable": {"thread_id": branch_tid}})
                channel_vals = (tup.checkpoint or {}).get("channel_values") or {} if tup else {}
                pending = channel_vals.get("watchdog_pending")
        finally:
            store.close()
        if not isinstance(pending, dict):
            return {"found": True, "task_id": str(row["task_id"]), "watchdog_pending": None}
        return {
            "found": True,
            "task_id": str(row["task_id"]),
            "run_id": str(row["run_id"]),
            "kind": pending.get("kind"),
            "decision_id": pending.get("decision_id"),
            "reason": pending.get("reason"),
        }

    def _probe_answers(self) -> dict[str, Any]:
        with self.client_for("alice") as alice_c:
            tasks = alice_c.get("/api/tasks").raise_for_status().json()
            waiting_threads = [
                alice_c.get(f"/api/threads/{t['thread_id']}").raise_for_status().json()
                for t in tasks
                if t["status"] == "waiting"
            ]
            wd_th = next(
                (
                    d
                    for d in waiting_threads
                    if any(q.get("kind") == "watchdog" for q in (d.get("pending_questions") or []))
                ),
                None,
            )
            ord_th = next(
                (
                    d
                    for d in waiting_threads
                    if d.get("question_id")
                    and not any(q.get("kind") == "watchdog" for q in (d.get("pending_questions") or []))
                ),
                None,
            )
            if not wd_th or not ord_th:
                return {"error": "need_both_watchdog_and_ordinary_waiting_threads"}
            wd_qid = str(wd_th["question_id"])
            wrong_thread_resp = alice_c.post(
                f"/api/threads/{ord_th['thread_id']}/messages",
                json={"text": "Continue", "question_id": wd_qid, "request_id": f"prb-wrong-{uid()}"},
            )

        with self.client_for("owner") as owner_c:
            owner_resp = owner_c.post(
                f"/api/threads/{wd_th['thread_id']}/messages",
                json={"text": "Continue", "question_id": wd_qid, "request_id": f"prb-own-{uid()}"},
            )
        with self.client_for("eve") as eve_c:
            eve_resp = eve_c.post(
                f"/api/threads/{wd_th['thread_id']}/messages",
                json={"text": "Continue", "question_id": wd_qid, "request_id": f"prb-eve-{uid()}"},
            )
        with self.client_for("bob") as bob_c:
            runs_before = len(bob_c.get(f"/api/threads/{wd_th['thread_id']}/traces").raise_for_status().json()["runs"])
            shared_req = f"prb-bob-idem-{uid()}"
            bob_1 = bob_c.post(
                f"/api/threads/{wd_th['thread_id']}/messages",
                json={"text": "Use saved evidence", "question_id": wd_qid, "request_id": shared_req},
            )
            bob_2 = bob_c.post(
                f"/api/threads/{wd_th['thread_id']}/messages",
                json={"text": "Use saved evidence", "question_id": wd_qid, "request_id": shared_req},
            )
            bob_3 = bob_c.post(
                f"/api/threads/{wd_th['thread_id']}/messages",
                json={"text": "Use saved evidence", "question_id": wd_qid, "request_id": f"prb-bob-stale-{uid()}"},
            )
            runs_after = bob_c.get(f"/api/threads/{wd_th['thread_id']}/traces").raise_for_status().json()["runs"]
        return {
            "wrong_thread_status": wrong_thread_resp.status_code,
            "owner_uninvited_status": owner_resp.status_code,
            "eve_cross_ws_status": eve_resp.status_code,
            "bob_first_status": bob_1.status_code,
            "bob_retry_same_request_id_status": bob_2.status_code,
            "same_run_id": bob_1.is_success and bob_2.is_success and len(runs_after) == runs_before + 1,
            "bob_second_new_request_id_status": bob_3.status_code,
        }

    def _probe_rerun(self, task_id: str | None) -> dict[str, Any]:
        with self.client_for("alice") as alice_c:
            if not task_id:
                tasks = alice_c.get("/api/tasks").raise_for_status().json()
                failed = next((t for t in tasks if t["status"] == "failed"), None)
                if not failed:
                    return {"error": "no_failed_task"}
                task_id = str(failed["id"])
            resp = alice_c.post(
                f"/api/tasks/{task_id}/rerun",
                json={"request_id": f"probe-rerun-{uid()}"},
            )
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            return {"task_id": task_id, "status_code": resp.status_code, "body": redact_value(body)}

    def _seed_access(self) -> dict[str, Any]:
        # Ensure channel_map allows bob on demo/shop initially
        self.channel_map_path.write_text(
            "users:\n  alice: gh-alice\n  bob: gh-bob\nrepositories:\n  demo/shop:\n    developers: [bob]\n",
            encoding="utf-8",
        )
        with self.client_for("alice") as alice_c:
            priv = (
                alice_c.post(
                    "/api/tasks",
                    json={
                        "text": "WD redaction split",
                        "request_id": f"seed-priv-{uid()}",
                        "agent_id": self.agents["qa_reviewer"],
                    },
                )
                .raise_for_status()
                .json()
            )
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                det = alice_c.get(f"/api/threads/{priv['thread_id']}").raise_for_status().json()
                if det["status"] in ("completed", "waiting", "failed"):
                    break
                time.sleep(0.15)
            traces = alice_c.get(f"/api/threads/{priv['thread_id']}/traces").raise_for_status().json()
            priv_run_id = str(traces["runs"][0]["run_id"])

        # Locate or wait for the Channel-opened demo/shop#17 thread
        self.fixture.enable_github_pr()
        chan_task_id = ""
        chan_thread_id = ""
        store = self._open_store()
        try:
            with store.connection(True) as db:
                db.execute("UPDATE event_channels SET next_due = 0 WHERE id = %s", (self.channel_id,))
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                with store.connection() as db:
                    row = db.execute(
                        """SELECT t.id, t.thread_id
                           FROM channel_threads ct
                           JOIN tasks t ON t.id = ct.task
                           WHERE ct.repo = 'demo/shop' AND ct.item_number = 17"""
                    ).fetchone()
                    if row is not None:
                        chan_task_id = str(row["id"])
                        chan_thread_id = str(row["thread_id"])
                        break
                time.sleep(0.2)
        finally:
            store.close()

        self.seeded_access = {
            "private_task_id": str(priv["id"]),
            "private_thread_id": str(priv["thread_id"]),
            "private_run_id": priv_run_id,
            "channel_task_id": chan_task_id,
            "channel_thread_id": chan_thread_id,
        }
        return dict(self.seeded_access)

    def _audit_redaction(self) -> dict[str, Any]:
        prohibited = (
            CANARY_OPENAI_KEY,
            CANARY_OPENAI_KEY[:18],
            CANARY_GH_PAT,
            CANARY_GH_PAT[:18],
            PRIVATE_MARKER,
        )
        leaks: list[str] = []
        for idx, notice in enumerate(self.fixture.observed_notices):
            for pat in prohibited:
                if pat in notice:
                    leaks.append(f"notice[{idx}]")
        store = self._open_store()
        try:
            with store.connection() as db:
                for idx, r in enumerate(db.execute("SELECT watchdog_summary FROM runs WHERE watchdog_summary IS NOT NULL")):
                    blob = json.dumps(r["watchdog_summary"], default=str)
                    for pat in prohibited:
                        if pat in blob:
                            leaks.append(f"runs.watchdog_summary[{idx}]")
                for idx, r in enumerate(
                    db.execute("SELECT attributes FROM trace_spans WHERE operation = 'watchdog'")
                ):
                    blob = json.dumps(r["attributes"], default=str)
                    for pat in prohibited:
                        if pat in blob:
                            leaks.append(f"trace_spans.watchdog[{idx}]")
                for idx, r in enumerate(
                    db.execute("SELECT data FROM run_events WHERE kind LIKE 'watchdog%' OR data->>'reason' = 'watchdog_pause'")
                ):
                    blob = json.dumps(r["data"], default=str)
                    for pat in prohibited:
                        if pat in blob:
                            leaks.append(f"run_events.watchdog[{idx}]")
        finally:
            store.close()
        return {"clean": len(leaks) == 0, "leak_locations": leaks}

    def _probe_access(self) -> dict[str, Any]:
        if not self.seeded_access:
            return {"error": "run_seed_access_first"}
        p_task = self.seeded_access["private_task_id"]
        p_th = self.seeded_access["private_thread_id"]
        p_run = self.seeded_access["private_run_id"]
        c_task = self.seeded_access.get("channel_task_id") or p_task
        c_th = self.seeded_access.get("channel_thread_id") or p_th

        matrix: dict[str, Any] = {}
        for who, target_task, target_th, target_run in (
            ("owner", p_task, p_th, p_run),
            ("eve", p_task, p_th, p_run),
            ("bob", c_task, c_th, p_run),
        ):
            with self.client_for(who) as c:
                lst = c.get("/api/observability/traces", params={"q": target_task})
                items = lst.json().get("items", []) if lst.is_success else []
                cmp_r = c.post("/api/observability/traces/compare", json={"tasks": [target_task, target_task]})
                runs_r = c.post("/api/observability/traces/runs", json={"tasks": [target_task]})
                tr_r = c.get(f"/api/threads/{target_th}/traces")
                rep_r = c.get(f"/api/threads/{target_th}/runs/{target_run}/watchdog-replay")
                ans_r = c.post(
                    f"/api/threads/{target_th}/messages",
                    json={"text": "Continue", "question_id": "q-any", "request_id": f"acc-{who}-{uid()}"},
                )
                matrix[who] = {
                    "list_status": lst.status_code,
                    "list_matches": len(items),
                    "compare_status": cmp_r.status_code,
                    "runs_status": runs_r.status_code,
                    "thread_traces_status": tr_r.status_code,
                    "replay_status": rep_r.status_code,
                    "reply_status": ans_r.status_code,
                }
        return matrix

    def _seed_replay(self) -> dict[str, Any]:
        now = time.time()
        store = self._open_store()
        try:
            with store.connection(True) as db:
                alice = db.execute("SELECT id, ws FROM users WHERE username = 'alice'").fetchone()
                assert alice is not None
                ws = str(alice["ws"])
                alice_id = str(alice["id"])
                router_id = str(db.execute("SELECT id FROM routers WHERE ws = %s LIMIT 1", (ws,)).fetchone()["id"])  # type: ignore[index]
                agent_id = self.agents["qa_reviewer"]

                def _mk_legacy(title: str, *, include_empty_flags: bool, missing_spans: bool) -> dict[str, str]:
                    t_id = f"task_rep_{secrets.token_hex(4)}"
                    th_id = f"th_rep_{secrets.token_hex(4)}"
                    r_id = f"run_rep_{secrets.token_hex(4)}"
                    db.execute(
                        """INSERT INTO tasks (
                               id, thread_id, router_id, ws, owner, agent_id, version, model,
                               title, status, created
                           ) VALUES (%s, %s, %s, %s, %s, %s, 1, 'wd-fixture-v1', %s, 'completed', %s)""",
                        (t_id, th_id, router_id, ws, alice_id, agent_id, title, now - 120),
                    )
                    db.execute("INSERT INTO task_members (member, task) VALUES (%s, %s)", (alice_id, t_id))
                    t_trace = run_trace_id(r_id)
                    lease_leg = f"lease_{r_id}"
                    db.execute(
                        """INSERT INTO runs (
                               id, task, ws, author, request_id, input, state, attempts,
                               first_started_at, trace_id, committed_lease, queued_at, watchdog_summary
                           ) VALUES (%s, %s, %s, %s, %s, %s, 'completed', 1, %s, %s, %s, %s, NULL)""",
                        (r_id, t_id, ws, alice_id, f"req_{r_id}", title, now - 119, t_trace, lease_leg, now - 120),
                    )
                    if not missing_spans:
                        r_root = root_run_span_id(r_id, 1)
                        db.execute(
                            """INSERT INTO trace_spans (
                                   created, span_id, trace_id, parent_span_id, task, run, ws,
                                   attempt, lease, operation, stage, name, status, started_at, ended_at, duration_ms, attributes
                               ) VALUES (%s, %s, %s, NULL, %s, %s, %s, 1, %s, 'invoke_agent', 'run', 'run',
                                         'ok', %s, %s, 900, %s)""",
                            (now - 119, r_root, t_trace, t_id, r_id, ws, lease_leg, now - 119, now - 118, jsonb({})),
                        )
                        if include_empty_flags:
                            for idx in range(1, 4):
                                c_sp = uuid4().hex[:16]
                                ts_c = now - 119 + idx * 0.2
                                db.execute(
                                    """INSERT INTO trace_spans (
                                           created, span_id, trace_id, parent_span_id, task, run, ws,
                                           attempt, lease, operation, stage, name, status, started_at, ended_at, duration_ms, attributes
                                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, 'chat', 'agent', 'chat',
                                                 'ok', %s, %s, 100, %s)""",
                                    (
                                        ts_c,
                                        c_sp,
                                        t_trace,
                                        r_root,
                                        t_id,
                                        r_id,
                                        ws,
                                        lease_leg,
                                        ts_c,
                                        ts_c + 0.1,
                                        jsonb({"agentos.turn_index": idx}),
                                    ),
                                )
                                db.execute(
                                    """INSERT INTO trace_spans (
                                           created, span_id, trace_id, parent_span_id, task, run, ws,
                                           attempt, lease, operation, stage, name, status, started_at, ended_at, duration_ms, attributes
                                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, 'execute_tool', 'tool', 'grep',
                                                 'ok', %s, %s, 40, %s)""",
                                    (
                                        ts_c + 0.11,
                                        uuid4().hex[:16],
                                        t_trace,
                                        c_sp,
                                        t_id,
                                        r_id,
                                        ws,
                                        lease_leg,
                                        ts_c + 0.11,
                                        ts_c + 0.15,
                                        jsonb({"agentos.empty_result": True, "gen_ai.tool.name": "grep"}),
                                    ),
                                )
                    return {"task_id": t_id, "thread_id": th_id, "run_id": r_id}

                empty_only = _mk_legacy(
                    "WD replay legacy-empty-flags",
                    include_empty_flags=True,
                    missing_spans=False,
                )
                no_spans = _mk_legacy(
                    "WD replay legacy-missing-spans",
                    include_empty_flags=False,
                    missing_spans=True,
                )
        finally:
            store.close()
        self.seeded_replay = {"empty_flags_only": empty_only, "missing_spans": no_spans}
        return dict(self.seeded_replay)

    def _prune_payloads(self, run_id: str | None) -> dict[str, Any]:
        store = self._open_store()
        try:
            with store.connection(True) as db:
                if not run_id:
                    row = db.execute("SELECT id FROM runs ORDER BY queued_at DESC LIMIT 1").fetchone()
                    if row is None:
                        return {"deleted": 0}
                    run_id = str(row["id"])
                res = db.execute("DELETE FROM trace_payloads WHERE run = %s", (run_id,))
                deleted = res.rowcount
        finally:
            store.close()
        return {"run_id": run_id, "deleted_payloads": deleted}

    def _probe_mismatch(self) -> dict[str, Any]:
        with self.client_for("alice") as alice_c:
            tasks = alice_c.get("/api/tasks").raise_for_status().json()
            if len(tasks) < 2:
                return {"error": "need_at_least_two_tasks"}
            th_a = str(tasks[0]["thread_id"])
            th_b = str(tasks[1]["thread_id"])
            tr_b = alice_c.get(f"/api/threads/{th_b}/traces").raise_for_status().json()
            run_b = str(tr_b["runs"][0]["run_id"])
            resp = alice_c.get(f"/api/threads/{th_a}/runs/{run_b}/watchdog-replay")
            return {"thread_a": th_a, "run_b": run_b, "status_code": resp.status_code}

    def _trigger_takeover(self) -> dict[str, Any]:
        if not self.fixture.takeover_ready.wait(timeout=15.0):
            return {"error": "worker_a_not_at_takeover_gate"}
        with self.fixture.lock:
            run_info = dict(self.fixture.active_takeover_run)
        run_id = str(run_info.get("id") or "")
        lease_a = str(run_info.get("lease") or "")
        store = self._open_store()
        try:
            with store.connection(True) as db:
                db.execute(
                    "UPDATE runs SET lease_until = %s WHERE id = %s AND lease = %s",
                    (time.time() - 10.0, run_id, lease_a),
                )
        finally:
            store.close()
        self.fixture.takeover_ready.clear()
        if self.worker_b is None or self.worker_b.poll() is not None:
            self.spawn_worker("worker-b", "enforce")
        return {"expired_run": run_id, "worker_b_active": True}

    def _audit_leases(self) -> dict[str, Any]:
        store = self._open_store()
        try:
            with store.connection() as db:
                rows = [
                    {
                        "task_id": str(r["task"]),
                        "title": str(r["title"]),
                        "run_id": str(r["id"]),
                        "state": str(r["state"]),
                        "attempts": int(r["attempts"]),
                        "committed_lease": r["committed_lease"],
                        "pending_questions": len(r["pending_questions"] or []),
                        "watchdog_summary": r["watchdog_summary"],
                        "input_tokens": int(r["inp"]),
                        "output_tokens": int(r["out"]),
                        "receipt_count": int(r["cnt"]),
                    }
                    for r in db.execute(
                        """SELECT r.id, r.task, t.title, r.state, r.attempts, r.committed_lease,
                                  tc.pending_questions, r.watchdog_summary,
                                  COALESCE((SELECT SUM(input) FROM model_calls c WHERE c.run = r.id), 0) AS inp,
                                  COALESCE((SELECT SUM(output) FROM model_calls c WHERE c.run = r.id), 0) AS out,
                                  (SELECT COUNT(*) FROM model_calls c WHERE c.run = r.id) AS cnt
                           FROM runs r
                           JOIN tasks t ON t.id = r.task
                           LEFT JOIN thread_checkpoints tc ON tc.task = t.id
                           WHERE t.title LIKE 'WD takeover%'
                           ORDER BY t.created ASC"""
                    ).fetchall()
                ]
        finally:
            store.close()
        return {"runs": rows}
