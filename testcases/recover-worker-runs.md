# Manual acceptance for Worker recovery

Use a disposable workspace from `testcases/README.md`. From the repository root, start its API on port 5194, sign in as `owner`, stop the QA Worker and keep the API open. In every terminal used below, export the same `AGENTOS_QA_DIR` and `AGENTOS_DB`; the latter must be `$AGENTOS_QA_DIR/workspace.sqlite3`. Start each case with an empty queue and run one Worker at a time. R1 and R2 use a probe in place of the QA Worker. R3 uses the production Worker and the interactive model supplied in `testcases/model_fixture.py`.

Select **General Agent** from Router's `@` menu before typing each new task. Open each task card and record the ID following `#thread/`. At the bottom of the thread expand **Execution log** and **Tool calls**. For exact event names, inspect the authenticated thread response in DevTools Network at `GET /api/threads/<thread-id>`. A run ID, a request ID and a thread ID refer to different records; use the identifier named by each command.

## Fault-injection helper

Run this block once from the repository root in the QA shell. The probe uses the real claim, heartbeat and lease-checked finish paths. It prints the PID, run ID and input when a process claims a run. The `crash` mode exits only the probe. The `expire` and `mismatch` commands target one run in the disposable database. The `exception` mode is also used by W1 in `testcases/fix-worker-and-tool-followups.md`.

```sh
cat > "$AGENTOS_QA_DIR/recovery-worker.py" <<'PY'
import asyncio
import json
import os
import sys
from pathlib import Path
from agentos.runtime import Worker
from agentos.store import Settings, Store

qa = Path(os.environ["AGENTOS_QA_DIR"]).resolve()
db = Path(os.environ["AGENTOS_DB"]).resolve()
assert qa.name.startswith("agentos-manual.") and db == qa / "workspace.sqlite3" and db.is_file()
mode = sys.argv[1]
leases = qa / "crashed-leases.jsonl"
flag = mode
assert mode in {"crash", "normal", "exception", "lock-claim", "lock-renew", "lock-finish", "expire", "late", "mismatch"}

class QAStore(Store):
    def locked_once(self, name, call, *args, **kwargs):
        global flag
        if name == flag:
            flag = ""
            print("Holding a separate SQLite write lock for", name, flush=True)
            with self.connection(True):
                return call(*args, **kwargs)
        return call(*args, **kwargs)

    def claim(self, worker=None):
        return self.locked_once("lock-claim", super().claim, worker)

    def renew(self, run):
        result = self.locked_once("lock-renew", super().renew, run)
        print("Renewed lease:", run["id"], result, flush=True)
        return result

    def finish(self, *args, **kwargs):
        return self.locked_once("lock-finish", super().finish, *args, **kwargs)

store = QAStore(Settings(db))

class Probe(Worker):
    async def execute(self, run):
        print("Claimed:", run["id"], run["input"], "PID", os.getpid(), flush=True)
        if mode == "crash":
            with leases.open("a") as f:
                print(json.dumps({k: run[k] for k in ("id", "task", "lease")}), file=f)
            os._exit(70)
        if mode == "exception" and run["input"].endswith("QA-FIRST"):
            raise RuntimeError("QA_PRIVATE_DIAGNOSTIC")
        if mode == "lock-renew":
            await asyncio.sleep(78)  # Production heartbeat: 30 seconds. SQLite busy timeout: 10 seconds.
        store.finish(run, "completed", "QA delivered " + run["input"].split()[-1])

async def serve():
    w = Probe(store, None, None)
    while True:
        if not await w.once():
            await asyncio.sleep(0.25)

if mode == "expire":
    with store.connection(True) as conn:
        rows = conn.execute("UPDATE runs SET lease_until=0 WHERE state='running' AND id=?",
                            (sys.argv[2],)).rowcount
        assert rows == 1
elif mode == "late":
    for entry in leases.read_text().splitlines():
        old = json.loads(entry)
        if old["id"] == sys.argv[2]:
            store.finish(old, "completed", "QA late answer")
elif mode == "mismatch":
    with store.connection(True) as conn:
        row = conn.execute("""SELECT r.id FROM runs r JOIN tasks t ON t.id=r.task
            WHERE r.state='queued' AND t.thread_id=? ORDER BY r.seq DESC LIMIT 1""",
                           (sys.argv[2],)).fetchone()
        assert row is not None
        assert conn.execute("""UPDATE run_events SET data=json_set(data,'$.question_id','qa-other-question')
            WHERE run=? AND kind='queued' AND json_extract(data,'$.question_id') IS NOT NULL""",
                            (row["id"],)).rowcount == 1
        print("Corrupted queued reply run:", row["id"])
else:
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
PY
```

## R1 — Exhaust three interrupted attempts and continue in the original thread

**Spec scenario:** Process loss repeatedly expires a run's lease

1. With the Worker stopped, create two separate Router tasks in order: `QA-A`, then `QA-B`. Note both thread URLs and confirm both are queued. In the QA terminal run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" crash`. It prints a claim for QA-A and exits. Immediately run `echo $?` and expect 70. Set `A_RUN` to the printed run ID.
2. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" expire "$A_RUN"`. This advances only QA-A's lease expiry; otherwise you can wait the normal lease duration. Repeat the crash and expiry commands twice more. The three crash processes claimed the same run with three different leases. The probe records the leases in `$AGENTOS_QA_DIR/crashed-leases.jsonl`.
3. Run `crash` once more. The claim loop should record one terminal failure for QA-A and print a claim for **QA-B**. Save its run ID as `B_RUN`. In QA-A refresh and inspect its original run. Expect three `started` events and one `failed` event with `run_attempts_exhausted`. The English interface explains that the run stopped after three interrupted attempts.
4. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" late "$A_RUN"`. This submits a completion using each recorded lease of QA-A. Refresh QA-A and verify its failure still appears once and there is no `QA late answer` in the messages.
5. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" expire "$B_RUN"`, then `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" normal`. QA-B completes with one `QA delivered QA-B`. In QA-A's original thread send `QA-NEW`. It receives its own run ID, completes with `QA delivered QA-NEW`, and retains the original failed run. Stop the probe with Ctrl+C.

**Record:** Both thread URLs, QA-A's three distinct claims and one terminal failure, QA-B's completion and the new run ID in QA-A. Capture the message count after submitting the stale results.

## R2 — Keep polling through a lock at claim, renewal and finish

**Spec scenario:** SQLite contention during queue or lease operations

1. Start with the Worker stopped. Create `QA-CLAIM` and run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" lock-claim`. The fixture prints its write-lock marker while an independent SQLite connection attempts the claim. After the roughly ten-second busy timeout, that transaction releases. Expect the Worker to log a busy queue, retry in the same process and deliver `QA delivered QA-CLAIM`. Its log has one committed start and one terminal answer. Stop the probe.
2. Create `QA-RENEW` and run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" lock-renew`. Leave it running for about 80 seconds. At the first heartbeat it prints the lock marker. After that renewal times out, the next heartbeat prints `Renewed lease: <run-id> True`. Expect one claim and one final reply in the thread. Save the terminal output, then stop the probe.
3. Create `QA-FINISH` and `QA-NEXT` as two separate tasks, in that order. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" lock-finish`. Save the printed QA-FINISH run ID as `F_RUN` in a second QA terminal. Wait until QA-NEXT completes. Refresh QA-FINISH before its original 120-second lease expires. Its first finish encountered a busy write and its run still has no completed event or assistant delivery.
4. Leave that process running. In the second QA terminal run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" expire "$F_RUN"` while QA-FINISH is still running. The original process claims it again and delivers `QA delivered QA-FINISH`. Confirm two starts under the **same run ID**, one completed event and one assistant reply. Confirm QA-NEXT completed once. Stop the probe.

**Record:** For each of the three boundaries, capture the lock marker, PID, run ID, final state and number of starts and delivered answers. Retain the successful renewal and the point at which QA-NEXT was complete while QA-FINISH remained recoverable.

## R3 — Continue after an answer is associated with the wrong checkpoint question

**Spec scenario:** Continue the original conversation after a checkpoint-answer mismatch

1. With the probe stopped, use **Control the model manually** in `testcases/README.md` to start the local model fixture and the production QA Worker. As owner, assign `Write PILOT-42 to /qa-note.txt. Then ask which city to use and wait.` to General Agent. Enter these responses in the fixture, one per model request. In the original thread wait for **Waiting for your reply**, save its ID as `THREAD_ID` and record `question_id` and the successful write receipt.

   ```text
   calls [{"name":"write_file","args":{"file_path":"/qa-note.txt","content":"PILOT-42"}}]
   calls [{"name":"ask_user","args":{"text":"Which city?"}}]
   ```

2. Stop the now-idle QA Worker with Ctrl+C. Keep the API and model fixture running. In this thread submit `Shanghai` once. The reply is queued. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" mismatch "$THREAD_ID"`. Record the run ID it prints. Restart the QA Worker pointing to the interactive model on port 5196. The run fails with `checkpoint_answer_missing`, shown in English as **The saved question has no matching reply.** It issues zero model requests and zero new tool calls. The earlier question, reply and write receipt still exist.
3. Stop and restart the idle QA Worker against the same database once more. Refresh the same thread URL. This exercises recovery from a failure already persisted before the process started. In DevTools Network enable **Preserve log**. In the normal thread composer send `Read /qa-note.txt and tell me its contents.`. Find its successful `POST /api/threads/<thread-id>/messages`. In this same QA profile replay it once with **Copy as fetch**, keeping the original body, request ID and thread. Accept both submissions before closing the model prompt. Keep session credentials inside this QA browser.
4. Respond to the new model requests in order:

   ```text
   calls [{"name":"read_file","args":{"file_path":"/qa-note.txt"}}]
   say PILOT-42
   ```

   Refresh the original thread. Its new turn completes with one user request, one final reply and one successful `read_file` receipt. The old `checkpoint_answer_missing` run and its reason, the earlier accepted write and the original user messages remain accessible. Open the Network responses to verify the repeated submission refers to the same task, then count the runs in the execution log.
5. In your QA shell set `THREAD_ID` to the ID from step 1. Run this read-only checkpoint inspection. It reads the accepted branch, copies it into memory and checks the actual result from `read_file`. This independently confirms the previous virtual file survived; a model response that repeats the marker on its own would not prove the file was read.

   ```sh
   THREAD="$THREAD_ID" uv run python - <<'PY'
   import json, os, sqlite3
   from pathlib import Path
   from deepagents import create_deep_agent
   from langchain_core.language_models.fake_chat_models import FakeListChatModel
   from langchain_core.messages import ToolMessage
   from langgraph.checkpoint.sqlite import SqliteSaver

   qa = Path(os.environ["AGENTOS_QA_DIR"]).resolve()
   path = Path(os.environ["AGENTOS_DB"]).resolve()
   assert qa.name.startswith("agentos-manual.") and path == qa / "workspace.sqlite3" and path.is_file()
   thread = os.environ["THREAD"]
   with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
       row = db.execute("""SELECT c.checkpoint_ref FROM thread_checkpoints c
           JOIN tasks t ON t.id=c.task WHERE t.thread_id=?""", (thread,)).fetchone()
   ref = json.loads(row[0])
   branch = path.parent / (path.name + ".checkpoints") / thread / (ref["lease"] + ".sqlite3")
   with sqlite3.connect(branch.as_uri() + "?mode=ro", uri=True) as old, sqlite3.connect(":memory:") as mem:
       old.backup(mem)
       graph = create_deep_agent(model=FakeListChatModel(responses=[]), checkpointer=SqliteSaver(mem))
       state = graph.get_state({"configurable": {"thread_id": thread, "checkpoint_ns": "",
                                                   "checkpoint_id": ref["checkpoint_id"]}})
       assert any(isinstance(m, ToolMessage) and m.name == "read_file" and "PILOT-42" in str(m.content)
                  for m in state.values["messages"])
   print("read_file PASS")
   PY
   ```

   Expect `read_file PASS`. Stop the QA Worker and the interactive model when finished.

**Record:** Original thread and question IDs, failed and recovered run IDs, the replayed request ID and its two response statuses, the retained write and single read receipts, and the checkpoint inspection result. For the automated upgrade and stale-lease checks, the companion regressions are in `tests/test_deep_worker.py` and `tests/test_engine_checkpoint.py`.

| Spec scenario | Manual case |
| --- | --- |
| Process loss repeatedly expires a run's lease | R1 |
| SQLite contention during queue or lease operations | R2 |
| Continue the original conversation after a checkpoint-answer mismatch | R3 |

## Integration evidence for task 1.3

Run the locked dependency, Ruff, strict mypy, pytest coverage and build commands in `AGENTS.md` from the repository root. Run `uv run pytest -q tests/acceptance_ui.py` for the existing Chrome regressions and `openspec validate --all --strict --no-interactive` for the active specs and changes. Record each command's result alongside R1, R2 and R3. For the separate live GLM-5.4 check, use `uv run python tests/acceptance_tool_wheels.py --builtins-only` with the server credentials and network access described in `README.md`. Record the original waiting thread, replacement Worker, independently completed GitHub task, and weather receipt after the city reply. Label the interactive R3 graph run as controlled-model evidence and the live provider run separately.
