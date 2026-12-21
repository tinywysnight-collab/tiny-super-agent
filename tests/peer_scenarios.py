"""Loopback-only controls for the disposable multi-Agent acceptance server."""

import json
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
from legacy_delegation import historical_definition, historical_task, import_historical_pins

from agentos.observability_api import WORKER_STALE_SECONDS
from agentos.store import Settings, Store


def call(name, key, **args):
    return {"id": key, "name": name, "arguments": args}


def consultation(key="consult-1", targets=None, **options):
    return call(
        "mention_agent",
        key,
        handles=targets or ["security-reviewer", "perf-reviewer"],
        prompt="Review the callback plan.",
        mode=options.pop("mode", "parallel"),
        wait=options.pop("wait", True),
        **options,
    )


FAULTS = {
    "PW-01": {"public_input"},
    "PW-03": set(),
    "PW-04": {"concurrent_questions", "watchdog"},
    "PW-05": {"sequential", "retry_before_delivery"},
    "PW-06": set(),
    "PW-07": {
        "before_park_commit",
        "after_park_commit",
        "last_peer_race",
        "resume_lease_expiry",
        "synthesis_failure",
        "unknown_write",
    },
    "PW-08": {"concurrent_cycle", "hop_limit"},
    "PW-09": {
        "before_claim",
        "before_continuation",
        "peer_running",
        "only_target",
        "paused_question",
        "paused_consent",
        "paused_watchdog",
    },
    "PW-10": {"queued_resume"},
    "PW-11": set(),
    "PW-12": set(),
    "PW-13": {"upgrade", "import"},
    "PW-14": {
        "answer_first",
        "peers_first",
        "rename",
        "rename_parked",
        "single_remaining",
        "consent",
        "decline",
        "revoked",
    },
    "PW-15": {"earlier_handoff", "first_park", "first_queued", "before_park"},
    "PW-16": {"long_chain", "ambiguous_write", "uncertain_write", "takeover"},
}


def block_claim(fault, row):
    if row["mode"] == "rerun":
        return False
    if row["peer_resume"]:
        return fault in {
            "queued_resume",
            "before_continuation",
            "first_queued",
            "earlier_handoff",
            "retry_before_delivery",
        }
    return row["trigger_kind"] == "agent_handoff" and fault in {
        "only_target",
        "before_claim",
        "single_remaining",
        "after_park_commit",
    }


def fixture_worker(directory):
    """Install gates only in the manual launcher's disposable Worker processes."""
    from agentos import deep_execution, main, peer_waits
    from agentos.db import assert_test_database_dsn

    assert_test_database_dsn(os.environ["AGENTOS_DB"])
    control = directory / "fault"
    stopped = directory / "stopped"

    def current():
        return control.read_text().strip()

    park, complete = peer_waits.park, deep_execution.complete_write

    def crash(run_id):
        # A process exit rolls back its open transaction and drops all local state.
        stopped.write_text(run_id)
        os._exit(75)

    def interrupt_park(store, db, run, ref, calls):
        park(store, db, run, ref, calls)
        if current() == "before_park_commit":
            crash(run["id"])

    def interrupt_write(store, task, key, result):
        if current() in {"unknown_write", "uncertain_write"}:
            with store.connection() as db:
                row = db.execute(
                    "SELECT run FROM pending_tool_writes WHERE task=%s AND call_key=%s", (task, key)
                ).fetchone()
            crash(row["run"])
        complete(store, task, key, result)

    class FixtureStore(Store):
        def model_call(self, run, call_id, model, inp, out, *args, **kwargs):
            takeover = current() == "takeover" and "Design API contracts" in run.get(
                "instructions", ""
            )
            if takeover:
                inp = 50 if run["peer_resume"] else 100
            super().model_call(run, call_id, model, inp, out, *args, **kwargs)
            if takeover and run["peer_resume"]:
                # Controlled clock. Only the two caller segments receive active time.
                with self.connection(True) as db:
                    db.execute(
                        """UPDATE runs SET active_seconds=CASE WHEN peer_resume THEN 3 ELSE 4 END,
                               active_since=NULL,first_started_at=%s WHERE budget_owner=%s""",
                        (time.time() - 67, run["budget_owner"]),
                    )
                crash(run["id"])

        @staticmethod
        def _start(db, row, now, **kwargs):
            if block_claim(current(), row) or (stopped.exists() and current() != "released"):
                (directory / "phase").write_text("claim_held")
                return None
            result = Store._start(db, row, now, **kwargs)
            if result.get("peer_resume") and result["attempts"] > 1:
                (directory / "phase").write_text("resume_reclaimed")
            return result

        def finish(self, run, state, text, **kwargs):
            if state == "awaiting_children" and current() == "before_park":
                (directory / "phase").write_text("before_park")
                while current() == "before_park":
                    time.sleep(0.1)
            super().finish(run, state, text, **kwargs)
            if state == "awaiting_children" and current() == "after_park_commit":
                crash(run["id"])

    main.Store = FixtureStore
    peer_waits.park = interrupt_park
    deep_execution.complete_write = interrupt_write
    main.main()


class PeerScenarios:
    """Own only this launcher's Worker processes and test schema."""

    def __init__(
        self, dsn, seeded, processes, panel, launch, directory, *, base_url=None, callback=None
    ):
        self.base_url = base_url
        self.callback = callback
        self.pending_post = None
        self.control_keys = {}
        self.db = Store(Settings(dsn, default_model="fixture-model"))
        self.seeded = seeded
        self.processes = processes
        self.panel = panel
        self.directory = Path(directory)
        self.channel_map = self.directory / "channel-map.yaml"
        self.fault = self.directory / "fault"
        self.stopped = self.directory / "stopped"
        self.phase = self.directory / "phase"
        self.actions = []
        self.recovered = None
        self.launch = launch
        self.gate = threading.Event()
        self.gate.set()
        self.lock = threading.Lock()
        self.task = None
        self.owner = {"id": "owner", "username": "owner", "ws": "workspace", "admin": True}
        self.alice = {"id": "u-alice", "username": "alice", "ws": "workspace"}

    def live(self):
        with self.db.connection() as db:
            beats = [
                dict(r)
                for r in db.execute(
                    """SELECT worker_id, pid, state FROM worker_heartbeats
                   WHERE last_seen >= %s ORDER BY pid""",
                    (time.time() - WORKER_STALE_SECONDS,),
                )
            ]
            progress = []
            if self.task:
                progress = [
                    dict(r)
                    for r in db.execute(
                        """SELECT r.id, r.state, r.agent_id, r.attempts, r.peer_resume, r.budget_owner,
                              r.active_seconds, r.origin_run_id, r.lease IS NOT NULL AS leased,
                              r.seq, r.human_turn_epoch, r.sleep_seconds_reserved, r.error_code,
                              r.work_item_id, r.batch_id,
                              (SELECT sum(input) FROM model_calls WHERE run=r.id) AS input_tokens,
                              (SELECT sum(count) FROM run_model_requests WHERE run=r.id) AS requests,
                              (SELECT model FROM run_model_bindings WHERE run=r.id AND stage='agent') AS model
                       FROM runs r WHERE task=%s ORDER BY r.seq""",
                        (self.task["id"],),
                    )
                ]
        return {
            "active_workers": sum(p.poll() is None for p in self.processes[2:]),
            "heartbeats": beats,
            "segments": progress,
            "phase": (
                "worker_stopped"
                if self.stopped.exists() and self.fault.read_text() != "released"
                else self.phase.read_text()
                if self.phase.exists()
                else "ready"
            ),
            "actions": self.actions,
            "recovered_budget": self.recovered,
        }

    def drain(self, count):
        alive = [p for p in self.processes[2:] if p.poll() is None]
        for proc in alive[count:]:
            proc.terminate()
        for proc in alive[count:]:
            proc.wait(timeout=20)

    def control(self, patch):
        with self.lock:
            return self._control(patch)

    @staticmethod
    def replay_actions(fault):
        if fault in {"paused_consent", "paused_question", "paused_watchdog", "consent"}:
            return ["capture_pending", "late_response"]
        if fault == "decline":
            return ["capture_pending", "repeat_answer"]
        if fault == "answer_first":
            return ["repeat_answer", "reverse_conflict"]
        if fault in {"first_park", "first_queued"}:
            return ["history_control"]
        return []

    def _history_control(self):
        from agentos.thread_files import validate_and_stage_upload

        thread = self.task["thread_id"]
        upload = validate_and_stage_upload(
            self.db, self.alice, "skipped15.txt", b"SKIP-BODY", declared_content_type="text/plain"
        )
        key = uuid4().hex
        # The insert and cancellation share a transaction. No Worker can claim this input.
        with self.db.connection(True) as db:
            self.db.enqueue(
                self.alice, "@architect SKIPPED-15", key, thread=thread,
                attachment_ids=[upload["id"]], transaction=db,
            )
            row = db.execute(
                """UPDATE runs r SET state='cancelled', error_code='preempted_by_user'
                   FROM messages m WHERE r.task=%s AND r.request_id=%s AND r.state='queued'
                   AND m.run=r.id AND m.role='user' AND m.consumed_by_run IS NULL
                   RETURNING m.seq""",
                (self.task["id"], key),
            ).fetchone()
            assert row is not None
            self.db._recompute_task_status(db, self.task["id"])
        return {"message_seq": row["seq"], "file_id": upload["id"]}

    def _conflict_setup(self):
        """Obtain real request IDs for three operations before holding the reviewers."""
        self.control_keys = {op: uuid4().hex for op in ("create", "rename", "rerun")}
        self.panel.update({"agent_scripts": {"agent": [
            {"tool_calls": [call("rename_thread", "rename-control", title="Control title")]},
            {"content": "Renamed."}, {"status": 400}, {"content": "Recovered."},
        ]}})
        task = self.db.enqueue(self.alice, "Rename the control.", self.control_keys["create"], agent="general")
        thread = task["thread_id"]

        def await_state(status):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                detail = self.db.thread(self.alice, thread)
                if detail["status"] == status:
                    return detail
                time.sleep(0.1)
            raise RuntimeError(f"Conflict control did not reach {status}")

        question = await_state("waiting")["pending_questions"][0]
        self.db.confirm_thread_rename(
            self.alice, thread, question["question_id"], "confirm", self.control_keys["rename"]
        )
        await_state("completed")
        self.db.enqueue(self.alice, "Fail once.", uuid4().hex, thread=thread)
        await_state("failed")
        self.db.rerun(self.alice, task["id"], self.control_keys["rerun"], agent_id="general")
        await_state("completed")

    def _replay(self, action, patch):
        thread = self.task["thread_id"]
        endpoint = f"/api/threads/{thread}/messages"
        with httpx.Client(
            base_url=self.base_url, headers={"X-Workspace-Request": "1"}, timeout=20
        ) as client:
            client.post("/api/login", json={"username": "alice", "password": "alice-pass"}).raise_for_status()

            def submit(path, body):
                response = client.post(path, json=body)
                return {"status": response.status_code, "code": response.json().get("error")}

            if action == "capture_pending":
                questions = self.db.thread(self.alice, thread)["pending_questions"]
                if len(questions) != 1:
                    return {"error": "expected_one_pending_question"}
                question = questions[0]["question_id"]
                fault = self.fault.read_text()
                if fault in {"consent", "paused_consent", "decline"}:
                    server = self.seeded["security_mcp_server"]
                    path = f"/api/mcp/servers/{server}"
                    body = {"thread": thread, "question": question}
                    if fault == "decline":
                        self.pending_post = (path + "/view", body)
                    else:
                        auth = client.post(path + "/authorize", json=body).raise_for_status()
                        self.pending_post = ("/api/mcp/callback", self.callback(auth.json()["url"], "alice"))
                else:
                    self.pending_post = (endpoint, {
                        "question_id": question, "request_id": uuid4().hex, "text": "Continue",
                    })
                return {"captured": True}
            if self.pending_post:
                return submit(*self.pending_post)
            answer = patch.get("answer")
            if not isinstance(answer, dict) or not answer.get("question_id") or not answer.get("request_id"):
                return {"error": "missing_captured_answer"}
            if action == "reverse_conflict":
                return {op: submit(endpoint, {**answer, "request_id": key})
                        for op, key in self.control_keys.items()}
            return submit(endpoint, answer)

    def _act(self, action):
        if action == "release":
            fault = self.fault.read_text()
            if fault != "released":
                if fault == "takeover" and self.stopped.exists():
                    from agentos.deep_model import RunBudget

                    with self.db.connection() as db:
                        row = db.execute(
                            "SELECT * FROM runs WHERE id=%s", (self.stopped.read_text(),)
                        ).fetchone()
                    budget = RunBudget.from_run({**row, "max_run_seconds": 30}, self.db)
                    self.recovered = {
                        "input_tokens": budget.input_tokens_settled,
                        "requests": budget.calls_reserved,
                        "seconds": round(budget.deadline - time.monotonic(), 2),
                    }
                self.fault.write_text("released")
                self.phase.write_text("released")
                if self.stopped.exists():
                    with self.db.connection(True) as db:
                        db.execute(
                            "UPDATE runs SET lease_until=1 WHERE state='running' AND id=%s",
                            (self.stopped.read_text(),),
                        )
                    self.processes.append(self.launch())
                if fault == "resume_lease_expiry":
                    with self.db.connection(True) as db:
                        db.execute(
                            "UPDATE runs SET lease_until=1 WHERE state='running' AND task=%s AND peer_resume",
                            (self.task["id"],),
                        )
            self.gate.set()
        elif action == "restart_worker":
            count = self.live()["active_workers"]
            for proc in self.processes[2:]:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
            with self.db.connection(True) as db:
                db.execute(
                    "UPDATE runs SET lease_until=1 WHERE state='running' AND task=%s",
                    (self.task["id"],),
                )
            for _ in range(count):
                self.processes.append(self.launch())
        elif action == "retry_peer":
            self.panel.update(
                {
                    "fail_agents": {},
                    "agent_scripts": {
                        "security": [{"content": "Recovered."}],
                        "architect": [{"content": "Revised plan."}],
                    },
                }
            )
            self.db.rerun(
                self.alice, self.task["id"], uuid4().hex, agent_id=self.seeded["security"]
            )
            # Leave the successor unclaimed while a different Worker claims the retry.
            if self.fault.read_text() == "retry_before_delivery":
                until = time.monotonic() + 8
                with self.db.connection(True) as db:
                    db.execute(
                        "SELECT id FROM runs WHERE task=%s AND peer_resume AND state='queued' FOR UPDATE",
                        (self.task["id"],),
                    ).fetchall()
                    while not db.execute(
                        "SELECT 1 FROM runs WHERE task=%s AND mode='rerun' AND state!='queued'",
                        (self.task["id"],),
                    ).fetchone():
                        if time.monotonic() > until:
                            return {"error": "retry_claim_timeout"}
                        time.sleep(0.1)
        elif action == "rebuild_history":
            from agentos.store import model_history

            with self.db.connection() as db:
                rows = model_history(db, self.task["id"], 2**62, agent_id=self.seeded["architect"])
                return {
                    "turns": len(rows),
                    "tool_ids": [
                        item["id"] for row in rows if row["role"] in {"tool", "tool_batch"}
                        for item in row.get("results", [row])
                    ],
                    "late_marker": "LATE-99" in json.dumps(rows),
                }
        elif action == "prune_unreferenced":
            with self.db.connection(True) as db:
                for row in db.execute(
                    "SELECT agent_id, committed_lease FROM runs WHERE task=%s AND committed_lease IS NOT NULL",
                    (self.task["id"],),
                ):
                    self.db._prune_lease_branch_if_unreferenced(
                        db,
                        self.task["id"],
                        self.task["thread_id"],
                        row["committed_lease"],
                        agent_id=row["agent_id"],
                    )
        else:
            return self._channel_action(action)
        return self.live()

    def _channel_action(self, action):
        from agentos.channels import reconcile_revoked_channel_waits

        with self.db.connection(True) as db:
            if action == "trigger_alice":
                self.db.enqueue_channel_run(
                    db,
                    ws="workspace",
                    task_id=self.task["id"],
                    author_id="u-alice",
                    request_id="pw-10-alice",
                    prompt="Review callback PR 17",
                )
            elif action == "defer_bob":
                db.execute(
                    """INSERT INTO channel_events(ws,provider,repo,event_key,deferred_task,
                    deferred_author,deferred_prompt,created) VALUES ('workspace','github','demo/billing',
                    'bob-18',%s,'u-bob','Review callback PR 18',%s) ON CONFLICT DO NOTHING""",
                    (self.task["id"], time.time()),
                )
            else:
                if action == "revoke_alice":
                    original = self.channel_map.read_text()
                    temp = self.channel_map.with_suffix(".new")
                    temp.write_text(original.replace("[alice, bob]", "[bob]"))
                    temp.replace(self.channel_map)
                reconcile_revoked_channel_waits(self.db, db=db)
                self.db.promote_next_deferred_channel_event(db, self.task["id"])
        return self.live()

    def _control(self, patch):
        action = patch.get("peer_action")
        if action:
            if action not in self.actions:
                return {"error": "unsupported_action"}
            if action == "history_control":
                return self._history_control()
            if action in {"capture_pending", "late_response", "repeat_answer", "reverse_conflict"}:
                return self._replay(action, patch)
            return self._act(action)
        case, fault = patch["peer_case"], patch.get("fault")
        if not isinstance(case, str) or case not in FAULTS:
            return {"error": "unsupported_case"}
        if fault is not None and (not isinstance(fault, str) or fault not in FAULTS[case]):
            return {"error": "unsupported_fault"}
        if self.task:
            return {"error": "start_a_fresh_launcher"}
        if case == "PW-03":
            self.drain(1)
            until = time.monotonic() + WORKER_STALE_SECONDS + 12
            while time.monotonic() < until:
                state = self.live()
                if (
                    len(state["heartbeats"]) == 1
                    and state["heartbeats"][0]["pid"] == self.processes[2].pid
                ):
                    break
                time.sleep(0.3)
            else:
                return {"error": "worker_drain_timeout"}
        definitions = {a["id"]: a for a in self.db.agents(self.owner)}
        parent = definitions[self.seeded["architect"]]
        security = definitions[self.seeded["security"]]
        if case == "PW-03":
            parent = self.db.save_agent(
                self.owner,
                {
                    "name": parent["name"],
                    "instructions": parent["instructions"],
                    "tools": [],
                    "model_connection": self.seeded["multimodal_connection"],
                    "harness_limits": {"max_model_calls": 2, "max_run_seconds": 15},
                },
                parent["id"],
            )
        if case in ("PW-11", "PW-13"):
            parent = self.db.save_agent(
                self.owner,
                {
                    "name": "Project Assistant",
                    "instructions": parent["instructions"],
                    "tools": [],
                    "model_connection": self.seeded["multimodal_connection"],
                },
            )
            if case == "PW-11":
                historical_definition(self.db, parent, [security])
            else:
                with self.db.connection(True) as db:
                    db.execute(
                        "UPDATE mcp_servers SET name='notes-v1-only' WHERE id=%s",
                        (self.seeded["security_mcp_server"],),
                    )
                notes = self.db.save_agent(
                    self.owner,
                    {
                        "name": "Notes",
                        "instructions": security["instructions"],
                        "tools": [self.seeded["audit_repo_policy_tool"]],
                        "model_connection": self.seeded["text_connection"],
                    },
                )
                sibling = self.db.save_agent(
                    self.owner,
                    {
                        "name": "Checklist",
                        "instructions": "Provide plain-text critique only.",
                        "tools": [],
                        "model_connection": self.seeded["text_connection"],
                    },
                )
        if case == "PW-06":
            self.db.save_agent(
                self.owner,
                {
                    "name": security["name"],
                    "instructions": security["instructions"],
                    "tools": [],
                    "model_connection": self.seeded["text_connection"],
                    "visible_system_tools": [
                        "read_file", "write_file", "search_history", "send_update", "ask_user"
                    ],
                },
                security["id"],
            )
        if case == "PW-15":
            parent = security
        if case == "PW-16" or fault in {"consent", "decline", "revoked"}:
            tool = "record_perf_marker_tool" if case == "PW-16" else "audit_repo_policy_tool"
            parent = self.db.save_agent(
                self.owner,
                {
                    "name": parent["name"],
                    "instructions": parent["instructions"],
                    "model_connection": self.seeded["multimodal_connection"],
                    "tools": [self.seeded[tool]],
                    "system_tools": ["current_time", "sleep", "ask_user", "search_history"],
                    "harness_limits": {
                        "max_model_calls": 80,
                        "max_run_seconds": 30 if fault == "takeover" else 1800,
                    },
                },
                parent["id"],
            )
        if case == "PW-13":
            self.drain(0)
        self.task = self.db.enqueue(self.alice, "Say ready.", uuid4().hex, agent=parent["id"])
        thread = self.task["thread_id"]
        if case == "PW-13":
            if fault == "import":
                import_historical_pins(
                    self.db, self.task, parent, [notes, sibling], self.directory / "pins.sqlite3"
                )
            else:
                historical_task(self.db, self.task, parent, [notes, sibling])
            self.db.initialize()
            self.db.initialize()
            for _ in range(3):
                self.processes.append(self.launch())
        until = time.monotonic() + 25
        while self.db.thread(self.alice, thread)["status"] != "completed":
            if time.monotonic() > until:
                return {"error": "bootstrap_failed"}
            time.sleep(0.15)
        roster = [] if case in ("PW-11", "PW-12", "PW-13") else ["security", "perf"]
        if case == "PW-15":
            roster = ["architect", "perf"]
        if fault == "hop_limit" or case == "PW-06":
            self.db.save_agent(
                self.owner,
                {
                    "name": "General Agent",
                    "tools": [],
                    "visible_system_tools": ["current_time", "read_file", "search_history"],
                    "instructions": "Review the callback plan.",
                    "model_connection": self.seeded["text_connection"],
                },
                "general",
            )
            if fault == "hop_limit":
                self.db.invite_thread_agent(self.alice, thread, "general")
        if case in ("PW-03", "PW-06", "PW-16") or fault == "hop_limit":
            roster.append("critic")
        if fault in (
            "only_target",
            "single_remaining",
            "paused_question",
            "paused_watchdog",
            "paused_consent",
        ):
            roster = ["security"]
        for name in roster:
            self.db.invite_thread_agent(self.alice, thread, self.seeded[name])
        self.actions = ["release", "restart_worker", *self.replay_actions(fault)]
        if fault == "answer_first":
            self._conflict_setup()
        if case == "PW-10" or fault == "revoked":
            with self.db.connection(True) as db:
                db.execute("UPDATE tasks SET owner='owner' WHERE id=%s", (self.task["id"],))
                db.execute(
                    """INSERT INTO channel_threads(ws, provider, repo, item_number, item_kind, task, created)
                    VALUES ('workspace','github','demo/billing',17,'pr',%s,%s)""",
                    (self.task["id"], time.time()),
                )
            self.actions += ["trigger_alice", "defer_bob", "revoke_alice", "reconcile"]
        elif case == "PW-14":
            self.db.invite(self.alice, thread, "bob")
        ask = call("ask_user", "city-1", text="Which city?", options=["Shanghai", "Singapore"])
        request = [consultation()]
        scripts = {
            "architect": [{"tool_calls": request}, {"content": "Revised plan."}],
            "security": [{"content": "SEC-41"}],
            "perf": [{"content": "PERF-82"}],
            "critic": [{"content": "Summary"}],
        }
        if case in ("PW-03", "PW-04") or fault == "paused_question":
            scripts["security"].insert(0, {"tool_calls": [ask]})
        if fault == "concurrent_questions":
            scripts["perf"].insert(
                0, {"tool_calls": [call("ask_user", "region", text="Which region?")]}
            )
        if fault in {"watchdog", "paused_watchdog"}:
            scripts["security"] = [
                {"tool_calls": [call("read_file", f"miss-{n}", file_path="/missing.txt")]}
                for n in range(6)
            ] + [{"content": "SEC-41"}]
        if fault == "public_input":
            scripts["security"].insert(
                0, {"tool_calls": [call("search_history", "find", query="PUBLIC-01")]}
            )
            scripts["perf"][0]["hold"] = True
            self.gate.clear()
        if case in ("PW-06", "PW-14"):
            request[:] = [
                call("current_time", "clock"),
                consultation("sec-1", ["security-reviewer"]),
            ]
            if "perf" in roster:
                request.append(consultation("perf-1", ["perf-reviewer"]))
            if case == "PW-06":
                self.actions.append("rebuild_history")
                # Perf must receive a checkpoint update. Security must start fresh.
                self.db.enqueue(self.alice, "@perf-reviewer Say ready.", uuid4().hex, thread=thread)
                deadline = time.monotonic() + 25
                while self.db.thread(self.alice, thread)["status"] != "completed":
                    if time.monotonic() >= deadline:
                        return {"error": "checkpoint_setup_timeout"}
                    time.sleep(0.1)
                self.gate.clear()
                scripts["critic"] = [{"content": "LATE-99", "hold": True}]
                scripts["perf"][0]["content"] = "PERF-82" + "x" * 18000
                request[0] = call("write_file", "plan", file_path="/plan.txt", content="plan-31")
                for key in ("security", "perf", "agent"):
                    scripts.setdefault(key, [{"content": "Checked."}]).insert(
                        0,
                        {
                            "tool_calls": [
                                call("search_history", f"search-{key}", query="PUBLIC-06")
                            ]
                        },
                    )
                scripts["security"].insert(
                    1, {"tool_calls": [
                        call("write_file", "private", file_path="/private.txt", content="PRIVATE-77"),
                        call("send_update", "progress", text="PROGRESS-19"),
                        ask,
                    ]}
                )
                scripts["architect"].insert(
                    1,
                    {
                        "tool_calls": [
                            call("read_file", "read", file_path="/plan.txt"),
                            call("search_history", "late", query="LATE-99"),
                        ]
                    },
                )
            elif fault in {"consent", "decline", "revoked"}:
                request.append(
                    call(self.seeded["audit_repo_policy_tool"], "policy", repo="demo/billing")
                )
            elif fault in {"rename", "rename_parked"}:
                request.append(call("rename_thread", "rename", title="Callback plan"))
            else:
                request.append(ask)
        if case == "PW-05":
            scripts["security"] = [{"status": 503} for _ in range(12)]
            self.actions.append("retry_peer")
            if fault in {"sequential", "retry_before_delivery"}:
                request[:] = [consultation(mode="sequential")]
        if case == "PW-07":
            if fault == "before_park_commit":
                # The model request can be repeated when no checkpoint committed.
                scripts["architect"].insert(1, {"tool_calls": request})
            elif fault == "resume_lease_expiry":
                self.gate.clear()
                scripts["architect"].insert(1, {"content": "STALE", "hold": True})
            elif fault == "synthesis_failure":
                scripts["architect"].insert(1, {"status": 400})
            elif fault == "unknown_write":
                scripts["perf"].insert(
                    0,
                    {
                        "tool_calls": [
                            call(self.seeded["record_perf_marker_tool"], "write", label="ONCE-07")
                        ]
                    },
                )
        if case == "PW-08":
            request[:] = [consultation(targets=["security-reviewer"])]
            if fault == "hop_limit":
                for a, b in [
                    ("security", "perf-reviewer"),
                    ("perf", "general-agent"),
                    ("agent", "zero-tool-critic"),
                ]:
                    scripts.setdefault(a, [{"content": "Done."}]).insert(
                        0, {"tool_calls": [consultation("from-" + a, [b])]}
                    )
            elif fault == "concurrent_cycle":
                request[:] = [consultation()]
                for a, b in [("security", "perf-reviewer"), ("perf", "security-reviewer")]:
                    scripts[a].insert(0, {"tool_calls": [consultation("from-" + a, [b])]})
            else:
                scripts["security"].insert(
                    0, {"tool_calls": [consultation("cycle", ["architect"])]}
                )
        if case == "PW-09" and len(roster) == 1:
            request[:] = [consultation(targets=["security-reviewer"])]
        if case == "PW-10" or fault == "paused_consent":
            scripts["security"].insert(
                0,
                {
                    "tool_calls": [
                        call(self.seeded["audit_repo_policy_tool"], "policy", repo="demo/billing")
                    ]
                },
            )
        if case == "PW-12":
            scripts["architect"] = [
                {"content": "Hello"},
                {
                    "tool_calls": [
                        call("tool_search", "search", query="mention_agent"),
                        call("context_info", "scope"),
                    ]
                },
                {"content": "Scope checked."},
                {
                    "tool_calls": [
                        call(
                            "task",
                            "builtin",
                            subagent_type="general-purpose",
                            description="Count two checklist items.",
                        )
                    ]
                },
                {"content": "Counted."},
            ]
            discover = scripts["architect"][1:3]
            scripts["architect"][3:3] = discover
            scripts["architect"].extend(
                [
                    {
                        "tool_calls": [
                            call(
                                "task",
                                "forbidden",
                                subagent_type="security-reviewer",
                                description="Review",
                            )
                        ]
                    },
                    {"content": "Scope checked."},
                    *discover,
                ]
            )
        if case == "PW-13":
            request[:] = [
                call("task", "legacy", subagent_type="notes", description="Ask which city."),
                call(
                    "task",
                    "sibling",
                    subagent_type="checklist",
                    description="Prepare the checklist.",
                ),
            ]
            scripts["security"].insert(0, {"tool_calls": [ask]})
        if fault == "answer_first":
            for key in ("perf", "security"):
                scripts[key].insert(
                    0, {"tool_calls": [call("search_history", "search-" + key, query="Shanghai")]}
                )
        if case == "PW-15":
            self.actions.append("prune_unreferenced")
            if fault in {"first_queued", "first_park", "before_park"}:
                request[:] = [
                    call("write_file", "save", file_path="/plan.txt", content="FIRST-32"),
                    consultation("check", ["perf-reviewer"]),
                ]
                scripts["architect"].insert(
                    1, {"tool_calls": [call("read_file", "read", file_path="/plan.txt")]}
                )
                scripts["agent"] = [
                    {
                        "tool_calls": [
                            call("search_history", "accepted", query="PUBLIC-15"),
                            call("search_history", "skipped", query="SKIPPED-15"),
                        ]
                    },
                    {"content": "Checked."},
                ]
            else:
                scripts["security"] = [
                    {"tool_calls": [consultation("outer", ["architect"], wait=False)]},
                    {"content": "Started."},
                    {"content": "SEC-41", "delay_seconds": 3},
                ]
                later = consultation("later", ["architect"], wait=False)
                later["arguments"]["prompt"] = "LATER-64"
                scripts["perf"].insert(0, {"tool_calls": [later]})
                scripts["architect"].append({"content": "Later work complete."})
        if case == "PW-16":
            marker = self.seeded["record_perf_marker_tool"]
            scripts["architect"] = [
                {
                    "tool_calls": [
                        consultation("later", ["zero-tool-critic"], wait=False),
                        call(marker, "initial", label="ONCE-16"),
                    ]
                }
            ]
            for n in range(17):
                if n < 2:
                    scripts["architect"].extend(
                        {"tool_calls": [call("sleep", f"sleep-{i}", seconds=5)]}
                        for i in (2 * n, 2 * n + 1)
                    )
                scripts["architect"].append(
                    {"tool_calls": [consultation(f"check-{n}", ["perf-reviewer"])]}
                )
            if fault == "ambiguous_write":
                scripts["architect"].append(
                    {"tool_calls": [call(marker, "repeat", label="ONCE-16")]}
                )
            scripts["architect"].append({"content": "Finished checks."})
            if fault == "takeover":
                scripts["architect"] = [
                    {"tool_calls": [consultation("inspect", ["perf-reviewer"])]},
                    {"content": "Interrupted."},
                    {"content": "Recovered."},
                ]
        if fault in (
            "answer_first",
            "rename",
            "last_peer_race",
            "peer_running",
            "first_park",
            "revoked",
        ):
            self.gate.clear()
            for key in ("perf", "security"):
                scripts[key][0]["hold"] = True
                if fault == "answer_first":
                    scripts[key][-1]["hold"] = True
        self.fault.write_text(fault or "normal")
        self.panel.update(
            {
                "stage_plan_mode": "sequential",
                "agent_scripts": scripts,
                "reset_calls": True,
                "peer_case": case,
                "fault": fault,
                "thread": thread,
                "phase": "ready",
                "actions": self.actions,
            }
        )
        if case == "PW-06":
            self.db.enqueue(
                self.alice, "@zero-tool-critic Prepare a separate note.", uuid4().hex, thread=thread
            )
            deadline = time.monotonic() + 25
            while self.panel.get()["agent_scripts"]["critic"]:
                if time.monotonic() >= deadline:
                    return {"error": "late_peer_setup_timeout"}
                time.sleep(0.1)
        return self.panel.get() | self.live()


if __name__ == "__main__":
    import sys

    fixture_worker(Path(sys.argv.pop(1)))
