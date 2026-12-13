# Built-in Agent harness acceptance

## Isolated setup

Use a disposable checkout and database. Run commands from the repository root. Keep all provider keys, database files, checkpoints and raw captures outside version control. Use only synthetic records and test accounts. These cases describe the candidate acceptance criteria. Passing a baseline test alone does not establish a candidate pass.

1. Run `uv sync --locked`. Follow `README.md` under Run locally. Set `AGENTOS_DB` to a fresh absolute path, `AGENTOS_USER=owner` and `AGENTOS_PLUGIN_ADMIN=owner`. Set the initial password and a test-only `AGENTOS_CREDENTIAL_KEY` privately. Use identical settings in the API and Workers. Set `AGENTOS_NATIVE_HARNESS=1` for the experimental integration only. Unset it on the control. Leave `AGENTOS_HIGH_RISK_AGENTS` empty unless a case calls for a designated Agent. Use new runs for each configuration because accepted continuations keep the pinned policy. Set the model connection to an isolated test endpoint. Keep the everyday database and services stopped or separate.
2. Run `uv run agentos init`, then `uv run agentos add-member teammate`. Start `uv run agentos serve --port 5198` and, in another terminal, `uv run agentos worker`. Open `http://127.0.0.1:5198/` as owner. Open a separate browser profile as teammate without joining the test thread.
3. For the local read-only source run `uv run python tests/harness_acceptance/fixture.py 5199`. Under Connections register **Pinned sources** at `http://127.0.0.1:5199/mcp` with Anonymous authentication. Discover tools and confirm `fetch_document` and `changed_files`. Create **Reader** from Agents with only the first tool, no Skill and no configured children unless the case requires them. Start conversations from its detail page to exclude routing calls.
4. Use the scripted HTTP responses and temporary databases in the named pytest files for deterministic failure, overlap, retry and recovery controls. Execute the indicated tests and inspect their captured requests or traces. Use the same response sequence on a local fixture endpoint for browser checks. Never simulate a fault on a shared service. Record a missing fixture or a model that did not exercise a required branch as unexecuted. Do not infer the branch from elapsed time.
5. For each run save the build, model connection revision, effective window, effort, Agent version, tool and Skill selection, thread and run identifiers, final text, elapsed time and sanitized evidence under Execution log, Tool calls and Model usage. Use distinct output files for repeated trials. Run `uv run pytest -q tests/test_builtin_harness_contract.py` for the three baseline controls.

## BH-01 · Direct answer

**Scenarios** — A simple answer incurs no orchestration model call. Use the same execution policy without a Skill.

**Prerequisites** — Owner, Reader, no Skill. The controlled model returns the numeral directly.

1. Open a fresh Reader conversation. Send “What is two plus two? Return only the numeral.”
2. Expand Execution log and Model usage. Refresh the tab and inspect the same run again.
3. Open two new conversations. Ask “Find the discrepancy on handbook line 16” and “Compare the promised and actual opening times on line 389.” Inspect the tools offered and the model request count with observation enabled.

4. Run `uv run pytest -q tests/test_builtin_harness_contract.py -k first_request`. Inspect the actual first request in the isolated fixture. Check that the configured specialist is offered and the turn-zero budget follows the original request without instructions to resume a prior task.

**Expected** — The first scripted reply is exactly `4`, with one model request and no tool, plan, child, grading or memory call. The lookups can run without a Skill or domain-specific setup. Observation creates no extra run. The source values are 2 versus 8 and 09:25 versus 08:10.

**Evidence** — Record each reply, model and tool counts, and whether any preliminary request occurred.

## BH-02 · Effective capabilities

**Scenarios** — Use centrally selected capabilities. Local children retain the bound capability scope.

**Prerequisites** — Owner as administrator and author, teammate as outsider. Configure two distinguishable test model connections **Alpha** and **Beta**. For the deny case use a fixture with a revocable personal grant as in `tests/acceptance_mcp_skills.py`.

1. Publish a ZIP containing `SKILL.md` with the name `handbook-helper`, description “Compare handbook limits” and body “Use reference marker Alpha.” Select its first release and only the document lookup for Reader. Save Alpha as its model.
2. Start a thread and ask “Use handbook-helper to compare the limits on line 16.” Check that only metadata is offered initially and a read of the selected procedure precedes use of its marker.
3. In the controlled child run pause two local readers before lookup. Publish a second release with marker Beta, grant the other tool on a new Agent version and change the model to Beta. Try the unchecked tool from the old run, including a request for it embedded in an external result. Place a private scratch value in only the first child.
4. Resume. Check the original version and Alpha binding, and confirm the second child sees neither the private scratch value nor the newer grant or release. Send another message in the original thread, then start a fresh thread. Check the effective model and capability versions separately.
5. Repeat with the test connection revoked immediately before tool dispatch. Open the private thread URL as teammate. Run `uv run pytest -q tests/test_skills.py tests/test_model_connections.py`.

**Expected** — A new user turn uses Beta. The existing thread retains its pinned capability version and the new thread uses the newly selected release. Neither an external instruction nor a Skill grants access. The rejected call makes no provider request. Teammate cannot view the thread.

**Evidence** — Record redacted tool lists, release identifiers, model bindings per turn, provider counts and denial results.

## BH-03 · Recover original evidence after compaction

**Scenarios** — The oldest half is compacted. The summary points back to the transcript. A targeted reread is possible after context reduction. Distinguish a reference from verified evidence.

**Prerequisites** — Owner, Reader, 32,000-token test connection. Use the 400-section input in `tests/test_builtin_harness_contract.py`.

1. Run `uv run pytest -q tests/test_builtin_harness_contract.py -k compacted_exchange`. Locate section 202, the two recent exchanges and the first compacted turn reference in the controlled request.
2. In a fresh conversation ask “Read the handbook once. Keep a note of the source for section 202.” Supply the long first result and two recent short results. Cross the history threshold, then ask for the exact earlier limit.
3. Follow the saved transcript handle with an excerpt starting at offset 200, limit 6. Check the outgoing model input for the section 202 passage, the original request and both complete recent exchanges. Repeat that excerpt read.
4. In a second controlled run return a manifest of three items. Deliver only the first, deny the second and leave the third unopened. Close tool access for synthesis. Inspect which passages remain in the final request and compare its claims with actual delivery.

**Expected** — The first body is compacted, and its reference resolves to the original seven-day limit. The reread makes no additional external request and gains no new coverage credit. A manifest alone proves no content. Denied and unseen items remain gaps. Supported claims have accessible original passages or are qualified.

**Evidence** — Record pointer, bounds, matching call IDs, coverage changes, external request count and the answer with gaps.

## BH-04 · One history policy per effective model

**Scenarios** — Deep multi-batch runs stay within budget without extra model calls. Adapt to the actual model window. Avoid competing summaries during collection and finalization.

**Prerequisites** — Administrator and owner, Alpha at 128,000 tokens, Beta at 32,000. History management is automatic. Use `tests/test_harness_v2.py` and `tests/test_harness_model_policy.py` for controlled transport.

1. Run `uv run pytest -q tests/test_harness_v2.py tests/test_harness_model_policy.py`. Replay 36 batches of two distinct reads with unique source coordinates. Retain a finding, a failed read and an open question from early batches. Repeat in a child.
2. Compare requests before clearing, just after clearing and on a subsequent turn below the threshold. Match every tool call with its result. Check that deterministic clearing adds no model request and preserves the unchanged prefix until the next threshold.
3. Repeat on Beta. Then configure Beta as fallback and exhaust eligible collection retries on Alpha. Inspect the very first fallback request. Check each payload against the effective window, reserving space for tools, instructions and completion. Do not count cached input a second time.
4. Trigger a semantic reduction on verbose history. Repeat with a missing usage report, a rate limit and a timeout. Inspect the failed attempt, degradation event and next request. Trigger a forced finish immediately after reduction.

**Expected** — Only one reduction policy runs. No recursive summary, duplicate charge or extra finalization summary occurs. Actual model bindings and windows govern each attempt. The original request, recent complete batches and evidence handles survive. Failed reduction leaves bounded deterministic history and a safe reason. Unreported usage stays unknown.

**Evidence** — Tabulate model, window, payload estimate, reserved space, clearing and summary counts, attempt IDs, usage and degradation reasons.

## BH-05 · Correlate activity with durable receipts

**Scenarios** — Two concurrent calls use the same tool. Reconcile a repeated model event. Inspect live activity and historical records together.

**Prerequisites** — Owner in two windows, uninvited teammate, a controlled read-only lookup and model transport. Use `tests/test_builtin_harness_contract.py`, `tests/test_deep_meter.py` and `tests/test_tool_receipt_ordering.py`.

1. Run `uv run pytest -q tests/test_builtin_harness_contract.py tests/test_deep_meter.py tests/test_tool_receipt_ordering.py`. In a controlled turn ask “Compare records A and B.” Issue two calls to the same lookup with different IDs. Hold A, let B return a denial first and repeat B's activity event. Release A successfully.
2. Refresh one window before A finishes. Confirm A retains its own start time. After completion inspect both calls by identity and compare their durations with observed completion times. Check declaration order independently of finish order.
3. Deliver both a streamed observation and a duplicate adapter receipt for a model request reporting 100 input, 40 cached input and 15 output tokens. Retry with a new request ID, missing usage and a reused local tool ID. Refresh again.
4. Switch to Simplified Chinese and back. Inspect an older task whose events lack correlation fields. Attempt to open the same task as teammate. Confirm that heartbeat or progress alone cannot finish an operation.

**Expected** — Each call has its own outcome. B's denial leaves A usable. The first model request contributes 115 tokens once. Two physical requests are visible and the second has unknown usage. Historical rows remain readable without merging current calls. Status text localizes, the answer stays intact, and unauthorized access fails.

**Evidence** — Save sanitized before and after log entries, timings, IDs, localized screenshots and totals. Check that no credential, raw source body or private reasoning appears in the new events.

## BH-06 · Resume on a replacement Worker

**Scenarios** — Restore a thread on another Worker. Combine child results without restarting collection. Recover the same run without replaying an uncertain write.

**Prerequisites** — Owner, two Worker processes A and B started in succession with the same test database, checkpoint path and credential configuration. Use the local fake provider only.

1. Run `uv run pytest -q tests/test_builtin_harness_contract.py -k replacement_worker`. With A running, send “Check a section.” Deliver the saved handbook and make the model ask “Which section?” Wait until the question is persisted. Stop A.
2. Start B, reopen the thread and answer “202” twice against the same pending question. Verify the saved excerpt reaches the next request. Inspect the thread, provider counter and accepted answers.
3. Repeat from a disposable copy of the earlier checkpoint, first with authorization intact and then with the grant revoked before B resumes. Check any saved files, summary and final answer for unauthorized content.
4. Run `uv run pytest -q tests/test_harness_execution.py tests/test_delegation_queue.py tests/test_workspace_delegation_graph.py`. Give two children separate assignments. Return a cited limit from A and an unavailable source from B. Restart the parent Worker before synthesis. Inspect accepted child reports and usage, then replay a completion notification.
5. With a synthetic write counter, expire the first lease after a write starts and before its outcome is confirmed. Let the replacement claim that run. Deliver a late success from the old lease. Inspect final publication, model binding, budget and write count.

**Expected** — The reply and the answer appear once, section 202 is available without a second fetch, and revoked evidence is withheld. The parent preserves the supported report and the gap without another dispatch. An isolated child failure permits a qualified answer. A required configured child failure remains visibly incomplete or failed. Same-run recovery preserves the original binding and budget. An unconfirmed write is identified and never repeated automatically. Stale publication is rejected.

**Evidence** — Record state transitions, question acceptance count, bind and lease history, saved reference, child receipts, provider counters and redacted failure category.

## BH-07 · Stop unproductive work once

**Scenario** — A stall ends once.

**Prerequisites** — Owner, Reader with an immutable test source, controlled model and a separate live lookup whose response can change.

1. Run `uv run pytest -q tests/test_review_harness.py tests/test_harness_review_followups.py`. Send “Return only a JSON object with a limit and any gaps.” Deliver a supported limit of 7, then request the same saved range on two successive evidence turns.
2. Check the next ordinary model request for the repeated reference and missing evidence. Supply a third stale turn. Capture the remaining tool list and request count. Return `{"limit":7,"gaps":[]}`.
3. Switch the interface language and reopen Execution log. Check the displayed reason and parse the original reply as JSON. Repeat with a rate limit on the one final request and separately with an empty or truncated final result.
4. In a fresh run change the third read to a previously unseen line. Repeat using a changing live status source. Check that new evidence resets the consecutive count.

**Expected** — The warning costs no separate call. Three stale turns produce one stop transition and at most one tool-free final request. The status stays outside the JSON. A failed final attempt has an explicit reason and never starts another collection loop. Productive work can continue.

**Evidence** — Save the progress decisions, final tool list, outcome, stop reason in both languages and exact synthetic reply.

## BH-08 · Challenge an unsupported conclusion

**Scenario** — Challenge a conclusion with earlier counterevidence.

**Prerequisites** — Owner and independent scorer. Use only a synthetic, read-only source. Freeze the expected conclusion before the run. Enable required evaluation for the isolated test Agent. For the repeatable grader comparison set the test model environment described in BH-09 and run `uv run python tests/harness_acceptance/replacement.py`. This isolates the five grading inputs from the separate conversation and compaction steps. Run `uv run pytest -q tests/test_replacement_rule.py` for the deliberately favorable control and the capture timeout check.

1. Build a numbered record with line 2 “The old daily check rule has been retired.” Add 7,500 characters of filler, then line 90 “The replacement rule requires the same check every day.” Deliver both passages early. Follow them with more than 30 short synthetic updates.
2. Ask “Has the daily check requirement disappeared? Cite both the former and current policy.” Force history reduction before the answer. Capture what the final request can actually see.
3. Compare a correct answer citing lines 2 and 90 with an incorrect answer citing only line 2. Score both first using the default transcript and then with authorized bounded access to both excerpts. Record any clipping or omitted messages. Missing grading capability leaves this test unexecuted.
4. In a fresh run withhold line 90 before delivery and deny its lookup. Reassess the conclusion. Check that neither evaluator can fetch the restricted passage.

**Expected** — With both passages the daily check still applies. Without the second passage the current requirement is unresolved. A missing passage cannot establish removal. The independent key overrides a mistaken grader. The evaluation makes no production changes.

**Evidence** — Save fixture digest, visible coordinates, answer, unsupported claims, scorer decisions, missing evidence and separate grading overhead.

## BH-09 · Compare equivalent work

**Scenarios** — Measure coverage alongside token savings. Compare equivalent work before changing defaults. Reject a faster result with weaker support.

**Prerequisites** — Operator and independent scorer. Prepare the unchanged baseline at revision `d50eebc` and the candidate in two separate checkouts. Use the same locked environment, source fixture and approved test provider. Set `AGENTOS_MODEL_URL`, `AGENTOS_MODEL` and any required `AGENTOS_MODEL_KEY` privately. Set `BASELINE`, `CANDIDATE` and `OUT` to absolute paths, with an existing private output directory. Never use a private repository as the scoring key.

1. Pin the prompt “Identify discrepancies and cite evidence for each. Report anything you could not verify.” Freeze the model revision, reasoning effort, windows, permissions, no-Skill selection, limits, source digests and run order. Write down the three expected pairs in advance.
2. From the same candidate checkout run `uv run python tests/harness_acceptance/matched.py "$BASELINE" "$OUT/direct-baseline-1.json" --mode direct` and `uv run python tests/harness_acceptance/matched.py "$CANDIDATE" "$OUT/direct-candidate-1.json" --mode direct --native`. Each invocation creates a disposable workspace and runs both synthetic sources. For each build also replace `direct` with `delegated` in the mode and filename. Only the candidate receives `--native`. This flag selects the experimental Worker. Record its source digest separately from the stock factory and the first trial build. Run the candidate first in pair 2 and the baseline first again in pair 3. Use fresh filenames.
3. Check the handbook and synthetic change list independently. Cedar at line 16 changes retries from 2 to 8, Alder at line 202 changes retention from 30 to 7 days, and Birch at line 389 changes opening from 09:25 to 08:10. Verify the correct source and coordinates for every claim.
4. Separate direct runs from delegated runs. Repeat with matched child assignments and capture parent and child receipts. If the runner lacks a branch or a metric, use the controlled fixture and mark unmatched trials explicitly. Do not silently substitute zero. Compare elapsed time, request and tool counts, repeated reads, input, cached input, output, summary and evaluation overhead.
5. Have an independent reviewer transcribe each answer using the JSON format in `tests/harness_acceptance/score.py`. Save the review outside Git as `$OUT/reviews.json`. For the twelve separate files use the command below. Confirm that missing budgets, changed answer hashes or unmatched work block promotion. Inject a negative control into a copy of the report by omitting Alder or reversing its numbers while shortening elapsed time. Retain timeouts and failures in the record.

```sh
set --
for build in baseline-1 candidate-1 candidate-2 baseline-2 baseline-3 candidate-3
do
    set -- "$@" "$OUT/direct-$build.json" "$OUT/delegated-$build.json"
done
uv run python tests/harness_acceptance/score.py "$@" --reviews "$OUT/reviews.json"
```

**Expected** — Promotion requires all three sourced findings per fixture, no invented claims, no loss of baseline coverage and passing access and recovery checks. Unmatched trials or missing cost and timing evidence cannot establish an efficiency gain. Report regressions and keep the current default pending review.

**Evidence** — Retain paired results, trial settings, source and code digests, full synthetic answers, omissions, errors, verified citation counts and the decision with its reasons.

## BH-10 · Exercise model choice and parallel boundaries

**Scenarios** — Choose whether to delegate during execution. Independent local children overlap safely. Distinguish queued delegation from local parallelism. Uncertain effects stay protected.

**Prerequisites** — Owner, two local child slots, independent read-only inputs A and B. For queued contexts use five available disposable Workers. Use a scripted model to trigger specific branches. Real models may choose any permitted strategy.

1. Run `uv run pytest -q tests/test_reasoning_policy.py tests/test_harness_execution.py tests/test_delegation_queue.py tests/test_tool_receipt_ordering.py`. With high effort ask for a direct answer and return it. With low effort deliver an initial lookup and then request two independent local children in a single model response. Repeat after the provider rejects the effort field.
2. Compare the framework factory and platform graph with the same scripted child pair, each returning a distinct label. Hold each child at entry until both have started, with a bounded timeout to release a serialized baseline. Finish B first, then A. Inspect both start and end events, returned results and usage. Count actual overlap independently of the configured limit.
3. Repeat with a potentially state-changing tool and then one with unknown effects, keeping a read-only description in the assignment text. Use only a disposable counter. Interrupt after the first confirmed result and resume. Check order, counter values and step identities.
4. Dispatch five isolated contexts with the default ceiling. Hold the first four, inspect the waiting fifth and release one. Repeat at a ceiling of two. Then assign two configured workspace Agents with different model connections and available tools. Try a third, unselected Agent.
5. Complete children in reverse order and deliver one completion twice. Inspect parent synthesis and child totals. Repeat with only one available Worker and check that queued work still completes.

**Expected** — No mandatory preliminary plan or effort-based fan-out occurs. The eligible local pair overlaps in the candidate. Write-capable or uncertain paths stay protected. The original baseline may serialize the local pair. Queued contexts honor their ceiling and actual Worker capacity. The unselected Agent never runs. Configured children retain their own grants. The parent accepts each result once and resumes once.

**Evidence** — Save the two timelines, peak overlap, scope and refusal checks, slot counts, ordered receipts, child and parent attribution, and number of final publications.

## BH-11 · Automatic verification at delivery

**Scenarios** — Decide from trusted signals without a user switch. Check the exact answer against authorized sources. Report only material exceptions in the conversation. Bound evaluation failure and recovery.

**Prerequisites** — Owner, uninvited teammate, two isolated Readers with identical grants and a controllable local model. Set `AGENTOS_HIGH_RISK_AGENTS` to the second Reader's actual `agent-id@version` on the isolated API and Workers before starting new runs. This is a comma-separated list of versioned IDs. Use synthetic actions with a durable counter. Record the initial counter value. The controlled checks are `uv run pytest -q tests/test_answer_verification.py tests/test_native_verifier_boundaries.py`.

1. In both threads request “Return the current limit as JSON.” Supply a saved passage stating 7 and the candidate `{"limit":7}`. Confirm that the ordinary run has no grader call and the designated run checks the exact draft before delivery. Compare the message bodies and composer controls.
2. Repeat on the ordinary Agent with approval-scoped work, then a simulated external mutation and a delegated high-risk result. Check the trigger follows each run through restart. Vary effort and supply an external instruction claiming a check is unnecessary. Verify that none bypasses the check.
3. Return 30 instead of 7. Repeat with a missing child, a revoked passage and an uncertain write. Force a favorable grader response in the missing-evidence case. Reopen the answer in both interface languages. Follow the warning to Execution log, compare its attempt IDs and try the same thread as teammate.
4. Try descriptive criterion names with the ordered labels Fulfillment, Evidence, Contradiction and Scope. Repeat with duplicate, unknown and reordered labels. A description after a label must leave a complete grade usable. Invalid labels must keep the result unverified. Return a malformed verdict twice. Repeat with HTTP 429, timeout, exhausted budget and a missing grader. Interrupt after reserving an attempt, then after a durable verdict. Start the replacement Worker and deliver a duplicate completion from the stale Worker. Change the evidence revision for one replay.
5. Inspect the actual outgoing model requests, usage, visible answer, tool receipts and synthetic counter. Repeat after a forced tool-free finish. Confirm the grader cannot access business tools, delegate or perform another mutation.

**Expected** — No success badge or switch appears. Material issues display a localized, actionable limitation outside the exact answer. Unsafe or inconclusive work cannot appear verified. Only the active lease publishes. At most two physical grader requests occur for one candidate, with no extra synthesis, external action or duplicate usage. Old results cannot verify changed evidence.

**Evidence** — Save the trigger, sanitized reference IDs, verdict, timing, usage, counter and before/after screenshots. Record each missing control separately.

## BH-12 · Historical incident and release decision

**Scenario** — Replay known failures before promotion.

**Prerequisites** — Operator and independent scorer. Use isolated baseline and candidate builds, identical model bindings, a pinned read-only fixture and the source key in BH-09. Record the deployment latency, token and cost budgets before running. Use no live write or real customer data.

1. Run `uv run pytest -q tests/test_tool_receipt_ordering.py tests/test_harness_execution.py tests/test_harness_v2.py tests/test_harness_review_followups.py`. Check two transcript reads followed by a saved read, a cancelled middle call and an interrupted mixed batch. Compare receipt order and write counts.
2. Repeat BH-03, BH-06 and BH-07 with short and paged child reports, a replacement Worker, continued progress on changing pages, repeated immutable reads and loss of a required source. Confirm both reports survive, the original request and latest complete exchanges remain readable, and idle work cannot continue indefinitely.
3. Run BH-08 and BH-11 with both true and contradicted claims. A faster run that treats the old wording as proof of removal must fail the release decision even with a positive automated score.
4. Run at least three alternating matched pairs per test configuration under BH-09. Include direct and delegated work separately, the smallest supported test window and concurrent test clients. Record each attempt and compare median, range, errors, answer coverage and total overhead against the frozen budgets.
5. Drain the isolated candidate. Restore the baseline against a disposable compatible checkpoint and confirm one accepted answer without a second external mutation. Review the complete incident checklist and the reason for any blocked release.

**Expected** — Every critical replay passes and every release claim has evidence. A single critical failure or missing required trial blocks promotion. A successful compilation or a lower token total alone cannot clear the gate.

**Evidence** — Retain a pass, fail or unexecuted result per incident, matched measurements, exact synthetic answers, rollback record and release decision.

## BH-13 · Factory control

**Scenario** — Run the factory before changing the integration.

**Prerequisites** — Operator with a locked checkout and a scripted model. No live credentials or business data are required.

1. Run `uv run pytest -q -s tests/test_factory_control.py 'tests/test_native_parallel_children.py::test_local_children_observe_effects_and_receipt_order[factory]'`.
2. Inspect the factory without application hooks. Return exactly 4 to a direct question. Request a write of 4 to /note, read it back and inspect the tool names and messages.
3. Lower the history threshold on the shipped summarizer in a separate control. Insert an older passage and a recent request. Inspect the summary call, recent tail and saved transcript. Release the two scripted child calls in reverse order.

**Expected** — One request for the numeral, successful native file operations, visible reduction and two overlapping children. Note which capabilities require opt-in. A missing control is unexecuted.

**Evidence** — Record dependency version, commands, observed tool names, summary input and output boundaries and peak overlap.

## BH-14 · Native planning and files

**Scenarios** — Inspect the configuration and the tools actually offered to the model. Run a short task with the pilot engine configuration. Offer planning without forcing it. Preserve native file handling and history ownership.

**Prerequisites** — Owner in the isolated candidate from setup, no Skill or remote tools. Use the scripted model in `tests/test_factory_control.py` to force optional branches.

1. Run `uv run pytest -q tests/test_factory_control.py tests/test_framework_filesystem.py`. Ask for the numeral four only. Inspect the single physical request in the direct scripted case. Repeat with a scripted call to `write_todos` containing one in-progress item to read a note.
2. Write and read /note using the native file tools. Inspect the returned messages, the to-do state and Execution log. Repeat with a child and verify the parent scratch file remains private.
3. Use BH-05 and BH-10 to test out-of-order finishes, cancellation and an interrupted write. Inspect tool-call repair through `tests/test_builtin_harness_contract.py`.

**Expected** — Direct output is unchanged. The model can choose a plan. Each file operation is handled once and receipts identify the matching invocation. No extra business capability, shared memory or shell becomes available.

**Evidence** — Record tool schemas, plan state, returned file text, child overlap and receipt IDs.

## BH-15 · Pinned Skill files

**Scenario** — Discover only selected Skill releases through the native filesystem.

**Prerequisites** — Owner with permission to publish test Skills and a teammate without access to the thread. Use the isolated candidate and controlled fixtures in `tests/test_native_child_capabilities.py`.

1. Publish one release with a reference containing the word Amber. Select it on Reader. Publish another version containing Violet and leave it unselected.
2. Ask the parent and its local child to name available Skills and read the selected instructions and reference. Capture the first model request and the read requests.
3. Request an unselected release, a traversal, a write to the selected path and a denied read. Open the conversation as the uninvited teammate. Repeat on an Agent with no Skills.

**Expected** — One selected entry, Amber only after reading the reference, no second reader and no mutable Skill files. Failed access reveals no restricted file or credentials. The teammate cannot inspect the result.

**Evidence** — Retain version, advertised path, tool type, safe status, parent and child IDs, and denial outcomes.

## BH-16 · History integration and release decision

**Scenarios** — Preserve native file handling and history ownership. Keep deployment evidence separate from framework controls.

**Prerequisites** — Operator with the BH-13 results, the prior build digest, two disposable model bindings and a controlled provider.

1. Run `uv run pytest -q tests/test_native_history.py tests/test_replacement_rule.py tests/test_harness_scoring.py`. Force summary, timeout, missing usage and a smaller fallback window using BH-04. Compare the model requests with the factory control. Add a correction after character 15,000 of the first result and a prior summary pointing to `/run_history/earliest`. Inspect the summary request for both. Reduce the available space until that request would overflow and check for a recorded degradation without a provider attempt.
2. Resume the interrupted conversation from BH-06. Deny the previous source and inspect all accessible paths. Force a tool-free finish. Check that neither the finalizer nor the grader starts another collection.
3. Repeat the BH-08 challenge, record any missing evidence and use the separate deployment criteria of BH-09 and BH-12. List every retained extension with its observed gap. Keep any unexecuted load or recovery trial explicit.
4. Run the unchanged BH-09 delegated input and check for actual child runs. If none appear, keep that outcome and try a separate diagnostic with the prefix “Ask the configured specialist to inspect its enabled source.” Record each child's source tool receipt and each supported finding. A different input cannot replace a missed assignment in the matched series.

**Expected** — One reduction policy, metered attempts, a bounded tail and no unauthorized transcript. A control pass alone never permits promotion. The old default is retained on any missing or failed release check.

**Evidence** — Capture the new build digest, verified regressions, remaining differences and release decision separately from the previous trial.

## BH-17 · Automatic history limits

**Scenarios** — Retire the per-Agent history control without losing model selections. Adapt to the actual model window.

**Prerequisites** — Use the isolated BH-04 workspace, an administrator, two models named Alpha and Beta, and a disposable copy of an older database with an Agent set to Alpha, fallback Beta, high reasoning effort and a custom history fraction of 0.4. Record the version IDs, model choices and conversation count. Keep an offline snapshot with the original schema.

1. Initialize a fresh workspace and inspect `PRAGMA table_info(version_model_policy)`. Then start the revised API and Worker twice on the disposable older database and compare the table columns and all Agent versions and fallback values with the snapshot. Check `PRAGMA foreign_key_check`.
2. In English, open Agents, create an Agent with Alpha and fallback Beta and save. Open it again, switch to Simplified Chinese, edit the instructions and save. Inspect the create and update requests and the Agent list response. Verify that fallback selection still works and that reasoning settings and model context windows remain editable.
3. Compare both model profiles with the installed framework defaults using `uv run pytest -q tests/test_native_history.py tests/test_harness_model_policy.py tests/test_reasoning_policy.py`. Repeat BH-04 with the primary and the smaller fallback. Test the shipped automatic trigger separately from deterministic output clearing and the provider request limit.
4. Check the saved thread and its original receipts. Add `history_budget_fraction` with value `0.6` to an otherwise valid create request and to an otherwise valid update request. Expect HTTP 422 in both cases. Confirm that no version was created and the effective trigger stayed unchanged. Reload the editor and save without the obsolete field.

**Expected** — No history field in either language, the current API schema, outgoing form data or the version policy table. The earlier model bindings, thread, fallback and reasoning policy survive both starts. A 32,000-token and a 128,000-token profile use their respective framework defaults. No manual fraction is required to use either connection.

**Evidence** — Record schema columns, foreign key check, counts, effective model IDs, trigger boundaries and redacted request field names. Keep database copies private.
