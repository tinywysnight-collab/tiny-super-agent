# Watchdog V1 manual acceptance

Run these journeys against the running workspace after implementation. No case below records an execution result. The scenario names refer to the Watchdog, agent configuration, task conversations, observability, trace explorer and interface localization specifications.

## Shared setup and safety

1. From the repository root use Chrome, the locked Python environment and a local PostgreSQL test database. The following **test-only launcher is a deliverable of this change** in `tests/acceptance_watchdog.py`. It uses `tests/pg_harness.py` and the API and Worker pattern in `tests/acceptance_delegation.py`. Run one instance per mode. Stop an instance before starting the next one.

   ```sh
   uv sync --locked
   export AGENTOS_TEST_DB_URL=postgresql:///agentos_test
   uv run python tests/acceptance_watchdog.py --serve --mode enforce
   ```

2. Confirm the launcher reports a new disposable `wd_<random>` schema in `agentos_test`, the same schema for the loopback API and one Worker, a loopback URL, temporary sign-ins, and the mode. It must reject other databases and ignore inherited development endpoints and provider keys. Use `--mode nudge` to test hints alone. Omit `--mode enforce` for the default run, with the launcher unsetting `AGENTOS_WATCHDOG_MODE`. Use a fresh schema for each launch. Never use the normal development or UAT workspace.
3. Sign in as `alice` (task owner). Use separate browser profiles for `bob` (invited only where specified), `owner` (uninvited workspace administrator) and `eve` (different workspace). The launcher provides **QA Reviewer**, a parallel **QA Specialist**, and **QA Limited** with restricted tools. Use the indicated Agent's detail page to start each named prompt in a new thread unless a step says to reply. The first input line selects a controlled model sequence only inside the fixture. All tool services, repository data, writes, callbacks and consent are local doubles. Keep the real graph, store, checkpoints, trace endpoints, delivery and UI.
4. Expand **Turn trace inspector** in the thread. Use **Platform → Observability → Traces** for cross-task checks. In Chrome Network inspect `GET /api/threads/{thread}/traces`, `GET /api/observability/traces` and the reply requests when needed. Replace placeholders with IDs from the current browser. Use the launcher's terminal command `ledger` to see the latest fixture's ordered model dispatches, notice counts, prefix equality, usage and tool effects. The launcher must show sanitized summaries only. Terminal controls below apply exclusively to the disposable fixture. `release` opens the current scripted gate.
5. For each case record mode, date, case ID, task, run and affected span IDs, actual outcome and any skipped step. Capture only redacted evidence. Never copy authentication headers, cookies, passwords or private payloads. Finish with `quit`, confirm the fixture processes stop and the specific schema disappears. After an interruption check for a leftover schema before running again.

## WD-01 — Check rollout boundaries and per-Agent mode overrides

**Scenarios** — Compare identical work across rollout modes · Respect per-Agent downgrade and emergency Worker rollback · Save and preserve optional Agent Watchdog mode across partial updates

**Prerequisites and roles** — Administrator `owner` and member Alice, QA Reviewer. Run once in each of default, nudge and enforce Worker modes using shared setup.

1. Submit `WD modes missing-summary`. The provider requests the same read-only lookup with a deterministic recoverable missing-argument error on T1–T6, then offers a final answer on T7 if asked.
2. Inspect T3, the next dispatched request, T6 and the final state. Refresh the inspector. Compare the launcher ledger with the user-visible model and tool counts.
3. Repeat after each Worker mode change in a fresh test schema.
4. In an enforcing schema sign in as `owner`, edit **QA Reviewer** to set Watchdog mode to `nudge` (and create **QA Polling** with `observe`), then edit only instructions to confirm `watchdog_mode` is preserved across partial updates (`GET /api/agents`), and verify Alice gets HTTP 403 on `PUT /api/agents/{id}`. Run `WD modes missing-summary` on both Agents, then set **QA Reviewer** to `enforce`, run `restart observe` in the launcher, and run `WD modes missing-summary` once more.

**Expected** — Default records a finding after T3, sends no suffix and reaches T7. Nudge adds one hint to T4 and reaches T7 with no forced wrap-up. Enforce sends the hint on T4, requests wrap-up on T6 and waits before T7. Per-Agent `observe` and `nudge` versions stay capped at their lower modes under an enforcing Worker, partial updates preserve `watchdog_mode` on a new version while existing threads retain their pinned version, and restarting the Worker in `observe` caps even an explicit `enforce` Agent version to observation only. No supervisor request or invented receipt appears. Only delivered actions count.

**Evidence** — Mode and state pairs across Worker and Agent settings, `GET /api/agents` versions, request ordinals, suffix counts, receipts and intervention counts.

## WD-02 — Let a healthy PR review finish

**Scenario** — Complete a productive ten-minute pull request review

**Prerequisites and roles** — Alice, QA Reviewer, enforce, normal 1,800-second run limit and sufficient call and input limits. Use real elapsed time for this case.

1. Submit `WD review demo/shop#17 head=a1b2c3`. The fixture streams a short update every 10 seconds for 30 seconds in each of 21 model turns. The first 20 request distinct diff pages, line ranges, files, a new revision, valid negative queries and a final changed CI result. Each reports 4,000 input tokens. T21 delivers the review.
2. Check progress at minute 3, after turn 15 and at minute 10. Reload once and verify the run ID stays the same. Wait for the final answer.
3. Find the task by trace ID. Check both Intervened and Paused. In another thread submit `WD writing summarize the supplied paragraph` for a tool-free answer.

**Expected** — At least 600 seconds, more than 15 turns and more than 50,000 input tokens do not trigger Watchdog. The review completes once with no correction, wrap-up, early return or pause. No single call reaches 180 seconds. No Watchdog filter for actual actions matches either task. The second task finishes normally.

**Evidence** — Run start/end, T15 and final screenshots, unique page or revision identifiers, usage and zero actual actions.

## WD-03 — Separate slow calls from stalled streams

**Scenario** — Diagnose a long live invocation without treating it as a loop

**Prerequisites and roles** — Alice, QA Reviewer, enforce. The fixture has a long-running local read with its own timeout above 200 seconds.

1. Submit `WD slow reasoning`. One model request emits a reasoning fragment every 10 seconds for 195 seconds and then answers. Keep the inspector open from 175 seconds through completion.
2. Submit `WD slow tool`. The local read remains in flight for 195 seconds. Check the same points and refresh after completion.
3. Submit `WD silent stream` and then `WD retry fallback`. The first emits nothing through the ordinary first-output deadline. The second fails once before output and succeeds on the configured fallback.
4. Inspect timing, retries, live markers, recorded reason codes and request receipts.

**Expected** — Each slow invocation has one live slow-call observation at 180 seconds and one reconciled record. Both complete without intervention. The silent stream follows the existing timeout policy. The recovered request accounts for actual dispatches and only one completed logical turn. No late timer or extra notice appears.

**Evidence** — Live and reloaded call IDs, times, fallback and timeout receipts and action counts.

## WD-04 — Reproduce the unmounted repository searches

**Scenario** — Change search terms on an unavailable repository

**Prerequisites and roles** — Alice, QA Reviewer with `read_repo_file`, then QA Limited without it. No repository checkout is mounted. Use enforce and repeat the first search in observe.

1. Submit `WD missing-root repo/tests`. The fixture searches `repo/tests` for `accept`, `github_unauthorized` and `401`, then uses the available reader if offered.
2. Inspect the first result and the common scope for the next misses. Check for a linked hint after the third and inspect the ledger for actual remote reads.
3. Repeat with QA Limited. Then repeat in observe and compare the first tool response with the unmodified virtual search.

**Expected** — An active first miss explains the unavailable location and avoids claiming absence in repository source. Changing the pattern does not hide the recurring blocker. Only QA Reviewer is offered the authorized reader. No implicit fetch occurs. Each correction has one `completed` framework receipt, one `path_correction` action and zero synthetic business `tool_failures`. Observation keeps the stock result and records zero actions.

**Evidence** — Sanitized reason, first-response comparison, enabled alternatives and ledger counts.

## WD-05 — Preserve legitimate virtual searches

**Scenario** — Preserve valid empty searches and scoped mounts

**Prerequisites and roles** — Alice, QA Reviewer and QA Limited, enforce. The fixture seeds a thread file, saved result, history, a bound skill and a visible deferred MCP schema.

1. Submit `WD valid-root /notes/report.md`. The script reads the file, lists its implied directory and searches it for four distinct absent terms. It issues a root glob for `**/auth.py` and searches a missing filename under an existing directory.
2. Inspect the reads from the saved result, history, skill and tool schema. Run `WD denied mount` as QA Limited to attempt a sibling-only skill.
3. Check the tool results and Watchdog timeline. Verify that no alternative reveals a hidden resource.

**Expected** — Valid negative evidence may retain an empty-result badge. It never becomes a scope correction. The ambiguous root glob remains a normal search. Authorized reads succeed and denied reads remain denied. No unrelated intervention occurs.

**Evidence** — Path categories, original result status, negative searches and access outcome.

## WD-06 — Match repeated work across turns

**Scenario** — Recognize repeated failures, equal reads and cycles

**Prerequisites and roles** — Alice, QA Reviewer, nudge. Use fresh threads for each sequence. A and B are different immutable files at a pinned revision.

1. Submit `WD failures reordered-keys`. Compare two failures with the third equivalent failure using reordered JSON keys. The next request returns the answer.
2. Submit `WD repeat A A A`. Check that successful results can still trigger the rule. Repeat with `WD cycle A B A B A B` and inspect the six contributing turns.
3. Submit `WD batch three-equal-reads` to issue three identical calls in one model turn with a duplicate completion notification. Inspect the ledger and the turn count.

**Expected** — No early trigger at two failures. The third produces a repeated-error finding. Equal rereads produce a repeat finding. The sixth alternating turn identifies the cycle even if a related signal already fired. At most one hint is sent per episode. The batch is one turn with three actual tool receipts and no repetition escalation.

**Evidence** — Trigger ordinals, evidence links, episode and action counts, batch receipts.

## WD-07 — Bound weak signals and reset on evidence

**Scenarios** — Separate weak signals from confirmed repetition · Credit changed evidence and successful recovery

**Prerequisites and roles** — Alice, QA Reviewer, enforce. Each input below starts a new task.

1. Submit `WD plan 12500 12500 12500 12500`. The fixture rewords four TODO lists, then continues planning and answers. Repeat with `WD plan 12500 12500 12500 unknown`.
2. Submit `WD poll pending pending pending passing`. The fixture polls a status operation, backs off on a transient rate limit, then returns the changed result.
3. Submit `WD progress mixed-batch`. After three identical failures it produces a batch with one duplicate and one new file page, edits a file, reads a changed revision, then encounters two failures.

**Expected** — Four planning turns show no progress. High input appears only for the complete 50,000-token window. No weak signal or polling sequence forces wrap-up or pause. A useful mixed result clears escalation. Two later failures cannot inherit the old streak.

**Evidence** — Token coverage, polling status transitions, recovery marker and absence of forced actions.

## WD-08 — Compare correction with partial delivery

**Scenarios** — Recover after a targeted hint · Deliver available evidence before asking for help · Trace an intervention to its cause

**Prerequisites and roles** — Alice, QA Reviewer, enforce. The fixture supports string and content-block request tails.

1. Submit `WD recover saved evidence`. Inspect the model request after the third repeated failure. The script uses a saved result and completes. Repeat with `WD recover blocks`.
2. Ask the launcher for `ledger`. Compare the system and prior-message equality flags, outgoing suffix count, recorded input delta, persisted messages and provider receipt.
3. In a new task enter `WD partial review` and add a standalone second line `/verify Identify unverified files`. The script gathers one valid file, repeats a blocked lookup, receives wrap-up guidance and answers with a limitation. The controlled grader accepts that limitation.
4. Expand the decision, follow its associated tool spans and refresh the inspector.

**Expected** — The hint names a usable alternative. The dynamic tail is the only prompt change. Notices do not enter saved history or deltas and charges use actual receipts. The recovered run has one nudge. The partial run shows a nudge and a wrap-up, delivers available evidence with its gap and completes ordinary grading without a pause. Reload duplicates nothing.

**Evidence** — Sanitized prefix checks, ordered reason, threshold, scope, action and outcome, linked evidence, rubric verdict and usage.

## WD-09 — Resume after a Worker restart

**Scenarios** — Persist and resume a Watchdog question once · Two tasks make independent progress with one execution slot · The Worker continues after the user leaves the page · Ask about previously collected evidence in the same thread · Record Watchdog pause and child early-return end reasons in the execution log · Historical tasks and multiple runs · Task diagnostics are collapsed by default · Reply by keyboard in the task thread · Scroll the task thread and open the new-task page

**Prerequisites and roles** — Alice, QA Reviewer, enforce, one Worker. The script reads an immutable evidence file once before the failure sequence.

1. Click **+ New task**, confirm focus starts in the new-task composer while the previous view keeps its draft, and submit `WD pause preserve-file` to QA Reviewer. Close the tab while it is running. Reopen the thread from the task list after the launcher reports a wait. Confirm **Tool calls** and **Execution log** start collapsed below usage, open **Execution log** via the heading log control, verify the localized Watchdog pause end reason, and scroll the thread to confirm the composer stays visible. Record the current question ID and inspect the explanation and evidence link.
2. Submit `WD writing slot-check` in another thread and confirm that it completes. Enter `restart` in the launcher to replace the Worker. Refresh the original page.
3. Type `Use the evidence already saved and skip the missing appendix.` in the reply box, test `Shift+Enter` for a newline and `Enter` to send. Verify the provider ledger, `Execution log` multi-run separation and run list. Ask `Which value did the saved file contain?` in the same thread.
4. Repeat with two fresh `WD pause preserve-file` tasks, selecting **Continue** on one and **Finish with available evidence** on the other. For the latter enter `restart observe` before answering, then restore `restart enforce` when idle.

**Expected** — The first run ends in waiting before another provider dispatch, with collapsed-by-default diagnostics and an explicit Watchdog pause entry in `Execution log`. The same pending question survives restart and does not occupy the slot. Each accepted answer queues exactly one fresh run on the existing thread with its pinned Agent. The selected instruction appears once. The previous decision does not fire again on resume. The saved file and completed work are reused. The finish choice delivers the available evidence in the scripted run. The active question disappears and history retains the earlier pause and separate run logs.

**Evidence** — Original and resumed IDs, question ID stability, `Execution log` pause summary, intervening task completion, per-run usage, file invocation count and historical wait.

## WD-10 — Protect answer identity, localization and access

**Scenarios** — Reject invalid answers and preserve independent interrupts · A supplement arrives during execution before the Agent asks a question · Two concurrent subagents ask questions in the same run · Resume a subagent waiting on OAuth after sibling completion and Worker restart · Plain-text reply ending with a question mark completes normally · Switch languages in place on a Watchdog pause without altering ask_user options

**Prerequisites and roles** — Alice and invited Bob in separate profiles, uninvited owner and Eve. Enforce, QA Reviewer. Use only the fixture's local consent server.

1. Start `WD pause gated`, invite Bob, and send `Use English units` during the fixture gate. Enter `release` and wait for the Watchdog question. Open a second waiting thread using `WD ordinary city` (which asks an `ask_user` question with options `Shanghai` and `Singapore`). Type an unsent custom draft `Check saved summary` in the Watchdog thread, switch the interface language to Simplified Chinese and back to English, and compare both threads' question banners and option buttons.
2. Use the launcher's `probe answers` command on the pair. It sends the Watchdog question ID to the other thread, tries the original as owner and Eve, then submits Bob's authorized `Use saved evidence` twice with one request ID and once with a new ID. Inspect the statuses and thread history.
3. Answer the ordinary city question with `Shanghai`. Start `WD two questions` and answer the first with `Shanghai`, then the remaining one with `Singapore`. Start `WD plain question` which returns ordinary text ending in a question mark.
4. Submit `WD consent sibling`. After one child completes and another requests consent, enter `restart`. Have Bob attempt to answer via normal chat. Complete the local consent as Alice.
5. Submit `WD channel pending` on the fixture's mapped Channel thread. At the Watchdog wait enter `mention bob review next` to queue an authorized synthetic mention. Switch to Simplified Chinese and click the localized **Finish with available evidence** button as Alice, verify the canonical `"Finish with available evidence"` instruction is delivered, and let the original task finish.

**Expected** — Switching languages translates the Watchdog diagnosis banner and suggested recovery buttons in place (while submitting canonical English option values and preserving the unsent draft), whereas model-authored `ask_user` prompts and options stay untranslated. Wrong or stale question IDs return 409. Unauthorized access fails without disclosure. Identical retries return the same run. The supplement is separate and delivered once. Ordinary questions remain independently answerable. A final question mark creates no wait. Only the initiating user's consent resolves OAuth. The completed sibling runs once. The mention cannot answer a wait and runs separately as Bob after completion. No external message is posted.

**Evidence** — Bilingual Watchdog vs `ask_user` option screenshots, canonical submitted value, status codes and run IDs from the sanitized probe, ordered pending IDs, supplement count, sibling call count and mapped author.

## WD-11 — Preserve budget, rerun, consent and write protections

**Scenarios** — Give existing failure and consent handling priority · Inspect a failed multi-tool request · Rerun from a failed model or subagent checkpoint without repeating completed tools · Block automatic rerun when a write tool outcome is unknown · Reject duplicate, stale, or unauthorized rerun requests · Reconcile a checkpointed Watchdog pending decision across rerun or mode downgrade

**Prerequisites and roles** — Alice, uninvited owner, enforce. Use the launcher's **QA Call Limit 3** (`max_model_calls=3`), **QA Call Limit 5** (`max_model_calls=5`), **QA Call Limit 6** (`max_model_calls=6`), **QA Deadline** with a short configured deadline and QA Reviewer with the isolated write double.

1. Submit `WD modes missing-summary` to **QA Call Limit 3** (verifying `run_turn_limit` after T3 with zero delivered hint), to **QA Call Limit 5** (where T5's tool batch settles and `watchdog_decide` commits `pending_decision.kind="wrap_up"` before `watchdog_act` fails with `run_turn_limit` prior to T6), and across three fresh tasks on **QA Call Limit 6** (where T6's repeating tool batch settles after the wrap-up prompt and `watchdog_decide` commits `pending_decision.kind="pause"` before `watchdog_act` fails with `run_turn_limit` prior to T7). Run `audit checkpoint` on the **QA Call Limit 5** and **QA Call Limit 6** tasks to confirm `failed_checkpoint_ref` holds the persisted `wrap_up` or `pause` `kind` and `decision_id`. Trigger **Rerun from checkpoint** (`POST /api/tasks/{task}/rerun`) on the three **QA Call Limit 6** tasks in `enforce`, after `restart nudge`, and after `restart observe` respectively (and rerun **QA Call Limit 5** after `restart observe`), testing an idempotent duplicate `request_id`, a stale rerun, and an unauthorized rerun as `owner`. Also run `WD wrapup http-503` on QA Reviewer (where T6 fails mid-dispatch with `model_http_503` as a separate provider-error control) and rerun after restoring `restart enforce`.
2. Submit `WD malformed multi-tool` to verify `Execution log` lists unparseable tool arguments without starting execution. Submit `WD deadline reasoning` to QA Deadline across the configured limit and `WD input exhausted` on **QA Input Limit**.
3. Submit `WD write unknown` to QA Reviewer. A final batch includes a repeated failed read and a local write whose transport drops after the fixture records its effect. While the write is held, check for an early wait and then enter `release`.
4. Refresh. Inspect the rerun control and use `probe rerun` to issue a normal authenticated rerun request for the failed task. Repeat using `WD write ambiguous` for a previously recorded ambiguous write.

**Expected** — Ordinary `run_turn_limit`, `run_deadline` and `run_input_budget` take precedence and unsent notices are never counted as delivered actions. Before rerun, `audit checkpoint` confirms `pending_decision` (`wrap_up` at limit 5, `pause` at limit 6) is persisted in `failed_checkpoint_ref`. Across `enforce`, `nudge`, and `observe`, rerunning from the `pause` checkpoint executes T7 as a real provider turn under the fresh budget without immediately suspending into `waiting` and without re-executing T1–T6's settled tool calls; rerunning the `wrap_up` checkpoint in `observe` clears the unpermitted `wrap_up` suffix on T6. Matching `request_id` retries return idempotently, while stale (409) and unauthorized (403/404) reruns fail cleanly. In-flight writes are never cancelled by Watchdog; `tool_outcome_unknown` refuses rerun with 409 (`rerun_write_outcome_unknown`), and `write_replay_ambiguous` prevents duplicate effects.

**Evidence** — `audit checkpoint` `{kind, decision_id}` records before rerun, action and dispatch counts across `enforce`/`nudge`/`observe` reruns, failure codes, local side-effect count, rerun status matrix and disabled or absent controls.

## WD-12 — Isolate parallel specialists, mode inheritance and repeated assignments

**Scenarios** — Isolate two concurrent calls to the same specialist · Detect repeated delegation without penalizing new assignments · Respect per-Agent downgrade and emergency Worker rollback · Save and preserve optional Agent Watchdog mode across partial updates

**Prerequisites and roles** — Administrator `owner` and Alice, QA Reviewer (`inherit`) with **QA Specialist** (`inherit`) and **QA Polling Specialist** (`watchdog_mode="observe"`) enabled, plus **QA Observer Parent** (`watchdog_mode="observe"`, also enabling **QA Specialist**), Worker in `enforce`.

1. As Alice submit `WD parallel specialist` to QA Reviewer. Two simultaneous calls to QA Specialist receive different assignments. One repeatedly reads blocked target A through wrap-up. The other reads three distinct pages from B.
2. Expand each child in Turn trace. Confirm the blocked invocation returns its evidence and limitation through the original delegation while its sibling completes. Inspect the parent's final answer.
3. Submit `WD delegate A A A B` to QA Reviewer. Three equivalent completed assignments produce unchanged results, then the parent requests a different target and receives new evidence.
4. Submit `WD mixed child-modes` to **QA Observer Parent** (`watchdog_mode="observe"` under the `enforce` Worker): it dispatches the same 7-turn blocked loop concurrently to built-in `general-purpose` and to **QA Specialist** (`inherit` → `enforce`). Then submit `WD polling specialist` to QA Reviewer (`enforce`) delegating a 7-turn loop to **QA Polling Specialist** (`observe`).

**Expected** — Independent child invocation IDs and counters, one local early return (`completed` `task` receipt, `child_returned` span and `Execution log` entry with zero synthetic `subagent_error` `tool_failures`), no interruption of the healthy child or task-wide wait, and one synthesized parent response. Equivalent assignments trigger one parent-level finding cleared by B. Under **QA Observer Parent**, built-in `general-purpose` inherits the caller's `observe` mode and runs all 7 turns without hint or early return, whereas **QA Specialist** resolves `enforce` from its own pinned version and returns early via `child_returned`; conversely, **QA Polling Specialist** runs in `observe` without early return even under an `enforce` parent. The ledger reconciles actual shared usage.

**Evidence** — Child span IDs, recorded effective `watchdog_mode` per invocation (`main`, `sub:general-purpose`, `sub:<agent_id>`), target labels, action scopes, parent results, calls and usage.

## WD-13 — Monitor health metrics and find affected tasks in Observability

**Scenarios** — Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels · Surface Worker Watchdog rollout mode drift and low-cardinality supervision metrics · Find tasks with confirmed interventions · Combine Watchdog history with current status and time · Search and open one run in a multi-run thread · Distinguish a resolved interruption from a pending question · Filter, paginate and recover from an empty search

**Prerequisites and roles** — Administrator `owner` and Alice, Worker A in `enforce`. Enter `seed explorer` in the launcher (using a fixed reference timestamp `now` relative to UTC month boundaries `cutoff = now - 90 * 86400`). It seeds 16 accessible `WD list` tasks:
- **4 Watchdog-paused tasks** (`1` active `waiting` task queued at `now - 12m` and paused at `now - 10m`; `1` completed cross-window task whose Run 1 was queued/started at `now - 25h`, observed + nudged + wrapped up + paused at `now - 1h`, and whose clean Run 2 was queued at `now - 35m` and completed at `now - 30m`; `1` completed pause in retained straddling UTC month `M_retained` where `bound_start <= cutoff < bound_end`; and `1` completed pause in expired whole UTC month `M_expired` where `bound_end <= cutoff` with zero active runs or open interrupts in `M_expired`);
- **8 non-paused intervened tasks** (`1` currently `running` under an active lease with `path_correction` + `nudge` at `now - 15m` plus an ignored superseded Attempt 1 action; `1` completed `child_returned` task at `now - 20m`; `1` completed task whose Run 1 intervened at `now - 72h` and whose Run 2 at `now - 25m` recorded observations only; and `5` completed non-paused interventions at `now - 3d` to `now - 10d`, including `1` `path_correction`-only task);
- **4 non-intervened tasks** (`1` pure observation-only task completed at `now - 35m`; `1` clean supervised task at `now - 40m`; `1` ordinary `ask_user` `waiting` task at `now - 45m`; and `1` pre-Watchdog legacy task at `now - 10d` with `watchdog_summary IS NULL`).

1. Start a temporary second Worker in `observe` (`spawn worker-b observe`). Open **Platform → Observability** and inspect `GET /api/observability` plus `GET /metrics` (both Prometheus `0.0.4` and OpenMetrics `1.0.0`). Verify exact values, then drain and stop `worker-b`.
2. In Observability → Traces search `WD list`, select **Intervened** and review both pages (`10 + 2 = 12` tasks). Select one multi-run task (and then two tasks) to open both the per-run execution table and the multi-task comparison, and open one thread's Turn trace inspector to check the per-call step table above the waterfall. Expand one task and use its decision link. Reload the thread and check the selected run and event.
3. Return to the list and try **Observed only** (`1` task), then **Paused** (`4` tasks, confirming the cross-window resumed task appears). Combine Paused with **Waiting** (`1`) and **Completed** (`3`). Clear status to **All task statuses**, then combine Paused with **Last 24 hours** (`1` task: only the active wait queued at `now - 12m` matches, while the cross-window task disappears because Run 1 was queued at `now - 25h` and clean Run 2 was not paused). Clear the time filter back to **All time** so **Paused** alone again shows all `4` tasks. Enter `prune spans 90` in the launcher: first verify via `audit partitions` and `GET /api/threads/{thread}/traces` that `M_expired`'s `trace_spans` partition detached (`spans = 0`) while `M_retained`'s straddling partition remained attached (`spans > 0`), then refresh **Paused** (with time and status cleared) and confirm all `4` paused tasks still match via `runs.watchdog_summary` and `M_expired`'s link falls back cleanly to the run overview.
4. Clear the filters, inspect the clean and legacy rows, and compare multi-task usage and `tool_failures` with the ledger.
5. Change the interface language to Simplified Chinese while a filter and selection are active. In a thread type `Keep this draft` without sending, open a Watchdog diagnosis and switch back to English. Check both keyboard navigation and a narrow window.

**Expected** — With both Workers live, `#observability`, `GET /api/observability`, Prometheus `0.0.4` and OpenMetrics `1.0.0` all report `workers` modes `{enforce: 1, observe: 1, nudge: 0}` (highlighting mixed-mode drift), `waiting_tasks = 2`, `watchdog_waiting_tasks = 1`, and mutually exclusive 1-per-run 24h counts (`last_event_at >= now - 86400`) of `watchdog_paused_24h = 2` (active pause + cross-window resumed pause), `watchdog_intervened_24h = 2` (in-flight multi-action run counted once ignoring superseded Attempt 1 + `child_returned` run), and `watchdog_observed_24h = 2` (pure observation-only run + Run 2 of the task whose Run 1 intervened 72h ago). Trace Explorer `Intervened` returns `12` tasks, `Observed only` returns `1` task (excluding the task with a 72h-old intervention), and `Paused` returns `4` tasks (`1` Waiting, `3` Completed)—narrowing to `1` task under **Paused + Last 24 hours** because `COALESCE(r.queued_at, t.created) >= now - 86400` and `paused = true` must hold on the same run (excluding the `now - 25h` Run 1 and unpaused Run 2), reappearing as `4` when the time filter is cleared, and continuing to return all `4` after `M_expired` detaches while `M_retained` stays intact. Legacy missing coverage is distinct from zero, billing and `tool_failures` totals stay unchanged, and search, selection, draft and authored texts survive language switches.

**Evidence** — Exact `/api/observability` and Prometheus/OpenMetrics numeric outputs, `audit partitions` pre/post-detach report proving `M_expired` detached and `M_retained` stayed attached, filter task counts, per-run and per-call screenshots, and bilingual UI check.

## WD-14 — Recheck rights and redact diagnostics

**Scenarios** — Enforce conversation access on both reads · Isolate competing attempts and sensitive data · Trace an intervention to its cause

**Prerequisites and roles** — Alice, Bob, owner and Eve in separate sessions, enforce. Enter `seed access` for a private ordinary thread and a mapped Channel thread. Only Alice has ordinary access. Bob initially has Channel access. Use generated synthetic markers only.

1. As Alice submit `WD redaction split`. The fixture inserts a split credential-shaped canary and private test content into tool and provider output. Open the live and persisted diagnosis. Enter `audit redaction` to check the fixture's sanitized notice, decision metadata, live records and local export for prohibited values.
2. Enter `probe access` to request list, comparison, thread traces, replay and answer as the uninvited administrator and Eve against the private thread. Inspect the results.
3. As Bob open the Channel trace while its next event is gated. Enter `revoke bob` and `release`. Refresh the list and retry the prior inspector link. Run `probe access` again for Bob. Confirm Alice still sees her authorized data.

**Expected** — No private values or secret fragments in Watchdog metadata, corrections or exported diagnostics. The list leaks no rows or counts. Unauthorized reads and mutations fail with 403 or 404. Queued live frames are withheld after revocation. Current viewers still see the event once. Raw provider material never enters a Watchdog summary.

**Evidence** — Sanitized scan result, status matrix, viewer counts before and after revocation and visible event IDs.

## WD-15 — Replay retained history without affecting work

**Scenario** — Replay complete and incomplete histories

**Prerequisites and roles** — Alice, default observe, QA Reviewer. Enter `seed replay` to create one pre-Watchdog trace with only empty-result flags and one with missing spans. The launcher limits pruning simulations to these test records and the selected completed test run.

1. Submit `WD modes missing-summary`. Save the completed run's usage, event count and actual action count. Open its inspector and choose **Replay Watchdog** twice.
2. Inspect `GET /api/threads/{thread}/runs/{run}/watchdog-replay`. Compare version, contributing turns and the first proposed hint. Enter `prune payloads` and reload the inspector. Replay again.
3. Open each legacy record and repeat. Enter `probe mismatch` to request replay with a valid thread and a different thread's run. Check Intervened and compare the ledger with step 1.

**Expected** — Complete facts reproduce the same simulated threshold on T3. Later projections are conditional. Removing payloads preserves the metadata-based finding. Incomplete traces explicitly report limited coverage. Empty flags alone cannot prove unmounted scope. The mismatched request reveals nothing. No threads, events, actions, usage, provider requests, writes or intervention matches are added.

**Evidence** — Replay version, coverage labels and findings, mismatch response and before/after counts.

## WD-16 — Reject stale Worker decisions

**Scenarios** — A replaced Worker receives a late tool result · Isolate competing attempts and sensitive data · Give existing failure and consent handling priority

**Prerequisites and roles** — Alice, QA Reviewer, enforce. The launcher can hold Worker A before the wait publication and start Worker B in the same disposable schema.

1. Submit `WD takeover pause`. Keep the live inspector open. Worker A records `1,000` input and `100` output tokens across its valid-lease turns (`nudge` + `wrap_up`) before holding at the pre-publication pause gate. Enter `takeover` to expire A's test lease and let Worker B claim Attempt 2; B delivers `1` `nudge` on its fresh window, records `600` input and `60` output tokens, and completes. Enter `release` to permit A's post-expiry late callback (which attempts both a late wait publication and a `400`-token late receipt).
2. Repeat with `WD takeover read` to delay a read-only tool result across takeover. Inspect the active attempt reset, the conversation inspector's per-call step table, and both historical attempts.
3. Reload, search each exact trace ID, and inspect Intervened, Paused, `POST /api/observability/traces/runs`, `POST /api/observability/traces/compare`, task usage and the ledger. Use `audit leases` to check winning lease, checkpoint and pending question counts.

**Expected** — One run per task, two attempts per run, one canonical completion each. A cannot publish a stale wait, deliver a late hint to B or replace accepted evidence. Watchdog badges, `Intervened` (`action_count = 1`, `highest_action = nudge`), `Paused` (`0` matches), turn counts, duration and the per-call step table reflect only B's canonical Attempt 2, whereas task usage, `POST /api/observability/traces/compare` and `POST /api/observability/traces/runs` report `1,600` input and `160` output tokens (preserving both A's `1,000/100` and B's `600/60` valid pre-expiry receipts once without duplicates while rejecting A's post-expiry `400`-token callback).

**Evidence** — Attempt IDs, reset and publication order, `1,000 + 600 = 1,600` token reconciliation across task/compare/run-report views vs B-only Watchdog badges and step rows, sanitized audit and receipt counts.
