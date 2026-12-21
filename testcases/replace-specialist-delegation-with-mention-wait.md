# Manual acceptance for peer waits and specialist retirement

## Shared setup

Use only local synthetic data. From the repository root, use PostgreSQL 16+ and run the following with a disposable test account that can create schemas in `agentos_test`.

```sh
uv sync --locked
export AGENTOS_TEST_DB_URL=postgresql:///agentos_test
uv run python tests/acceptance_multi_agent.py serve
```

`tests/acceptance_multi_agent.py` creates a fresh schema, prints the workspace URL, control panel URL, logins and temporary Channel map, and runs a fixture model, MCP services, API and three Workers. Never point the launcher at development or UAT. Open separate browser profiles for `owner` (admin), `alice` (member), `bob` (member) and `carol` (outsider to the tested threads). Use the printed synthetic logins only. End the launcher with Ctrl+C. Confirm its own schema and processes are gone. Do not clean up other test workspaces.

The launcher already seeds Architect, Security Reviewer, Perf Reviewer and Zero-Tool Critic. The fixture keys are `architect`, `security`, `perf` and `critic`. Security can request personal authorization for `audit_repo_policy` and Perf can write a marker. For every independent trial start a fresh thread as Alice with `@Architect Say ready.` Wait for the initial reply, then use **Invite Agent** to add Security Reviewer and Perf Reviewer unless the case specifies otherwise. Use autocomplete for handles. Keep Bob and Carol outside unless instructed. Do not edit baseline presets in a shared session.

### Driving a consultation

Set `PANEL` in a second terminal to the printed loopback URL ending in `/panel/state`. After the initial reply and invitations, POST the following JSON. Send `@architect Review the callback plan.` in the thread. Inspect the control panel GET response, particularly `calls[].agent_key`, timestamps, `tool_names` and `tool_results`. Reload this script for each trial, making the edits specified in the case. A scripted final sentence alone does not prove that results arrived.

```sh
curl -fsS -H 'Content-Type: application/json' --data-binary @- "$PANEL" <<'JSON'
{
  "reset_calls": true,
  "agent_delays": {},
  "fail_agents": {},
  "agent_scripts": {
    "architect": [
      {"tool_calls":[{"id":"consult-1","name":"mention_agent","arguments":{
        "handles":["security-reviewer","perf-reviewer"],
        "prompt":"Review the callback plan.",
        "mode":"parallel","wait":true
      }}]},
      {"content":"Revised plan after review."}
    ],
    "security":[{"delay_seconds":3,"content":"SEC-41 Validate the callback."}],
    "perf":[{"delay_seconds":1,"content":"PERF-82 Cache the lookup."}]
  }
}
JSON
curl -fsS "$PANEL"
```

Inspect **Execution log**, **Tool calls**, **Turn trace** and the authenticated browser responses for `GET /api/threads/{thread}` and `GET /api/threads/{thread}/traces`. For API mutations use the signed-in browser's network request editor on this fixture origin, JSON body and `X-Workspace-Request: 1`. Record only synthetic markers, IDs, counts, statuses and redacted screenshots. Exclude cookies, auth data, private text and raw traces.

### Controlled conditions

Use the acceptance controls in `tests/peer_scenarios.py`. Use the same launcher and loopback panel. For a named preset, POST `{"peer_case":"PW-03"}` with the stated case ID in place of the base script, then inspect the fixture's returned thread, phase and allowed actions. For a control such as `release`, POST `{"peer_action":"release"}`. Owner-only test setup is performed by the isolated launcher, never by production endpoints. Each preset gets a fresh launch. If a required condition is unavailable, record the step as unexecuted. Do not infer a pass from model prose.

## PW-01 — Compare handoffs and waiting calls

**Scenarios** “Preserve existing handoffs in both modes”, “Consult two peers in parallel and continue using tools”, “Consult peers in order” and “Read a consultation prompt while the caller waits and after it continues”.

**Prerequisites** Alice, the base roster and three Workers.

1. Omit both `mode` and `wait`. Change the second Architect step to `{"content":"Handed off. @zero-tool-critic is an example."}`. Also enroll Zero-Tool Critic. Run the consultation and inspect the order. Repeat with `"mode":"parallel","wait":false`.
2. Run the unchanged base script in a fresh thread. During the three-second delay, open the log. After both replies, inspect the first Architect request after the pause.
3. Repeat step 2 with a `current_time` call using `{"zone":"UTC"}` inserted before the final Architect answer. Verify the extra call follows the returned results.
4. In a fresh thread omit only `mode`. Run again, then repeat with explicit `"mode":"sequential"`. Inspect start and end times and the second peer's visible Security marker using the fixture's marker check.
5. In a fresh `{"peer_case":"PW-01","fault":"public_input"}` trial attach a UTF-8 `plan01.txt` containing `BODY-01` and submit `@architect Review the callback plan PUBLIC-01.` The preset leaves Security without a checkpoint, holds Perf and scripts Security to search for `PUBLIC-01`. Inspect Security's initial context before its search and the matching message reference while Architect is `awaiting_children`. Send `release` and compare with the original message sequence. The peer prompt itself omits the marker.

**Expected** In step 1 Architect completes before peers begin, once only. The prose mention does nothing. Default mode serializes peers and parallel mode allows overlap. In steps 2–3 both start before Security finishes, Perf ends first, and one result for `consult-1` lists Security then Perf with matching IDs, statuses and answer markers. Architect can call another tool before its one final reply. In step 4 Perf starts after Security, sees `SEC-41` and finishes before Architect continues. In step 5 Security sees one Alice message with `PUBLIC-01` and a manifest for `plan01.txt`. Search returns the same message once. Neither input contains `BODY-01`.

**Evidence** Record the four mode/wait combinations, omitted defaults, timeline, tool call ID, ordered marker pair, final answer count, initial marker matches, file reference and search sequence.

## PW-02 — Reject malformed or unauthorized targets

**Scenario** “Reject invalid waits without dispatch”.

**Prerequisites** Alice, base roster, no Critic.

1. Repeat the base request with one mutation per trial. Try `"wait":"false"`, `"wait":null`, a missing prompt, a blank prompt, `[]`, an array of eleven copies of `"perf-reviewer"`, `["architect"]` and `["perf-reviewer","zero-tool-critic"]`.
2. Check the next Architect tool result and peer call counts after each submission. Send `@architect Say ready again.` to verify the caller remains usable.
3. Repeat with `["perf-reviewer","security-reviewer","perf-reviewer"]`. Substitute the printed Perf Agent ID for the final duplicate and repeat.

**Expected** All invalid trials return recoverable errors, with zero peer dispatches or stranded waits. A valid repeated target starts once and the array is ordered Perf then Security.

**Evidence** Record error codes, zero dispatch counts and both deduplicated results.

## PW-03 — Continue on one Worker with an outer dependency

**Scenario** “Complete with one Worker and preserve stage barriers”.

**Prerequisites** Start the normal three-Worker launcher. POST `{"peer_case":"PW-03"}`. The preset drains and stops two of its own Workers and waits for their heartbeats to expire. Use its fresh thread with all four Agents enrolled and a two-stage plan (Architect, then Critic). The preset scripts Architect to wait on Security and Perf, delays Security through a real question and gives Architect two model calls.

1. GET `/panel/state` and confirm `active_workers=1` with one current Worker heartbeat. Stop the trial if either count is wrong. As Alice submit `@architect Review with both peers, then @zero-tool-critic summarize the result.` Wait until Security asks for a city. As Bob start a separate single-Agent thread with `@Architect Reply OK.`
2. As owner change the waiting Architect's model selection from Fixture Multimodal to Fixture Text for future turns. Inspect the phase and remaining allowance. Leave it waiting longer than the preset's short active-time allowance.
3. As Alice answer Security with `Shanghai`. Watch the same Worker complete each remaining step. Check the caller's recorded model and the first time Critic ran.
4. After Critic replies, send a new `@architect Identify the active plan.` as Alice. Inspect that request's model ID and the active Worker count again. End this launcher and start a fresh one for the next case.

**Expected** Bob receives a reply while Architect is parked. No Worker is held by the wait and no extra call is charged during the pause. Synthesis uses the one remaining call on `fixture-mm`. Critic runs only after Architect's final answer. The later Architect request uses `fixture-text`. The same single Worker handles both turns.

**Evidence** Record the active Worker ID and heartbeat counts, phase order, timestamps, both Architect request IDs and model IDs, caller usage and Critic's first start.

## PW-04 — Handle a real question in both languages

**Scenarios** “Answer only the peer that needs human input” and “Follow a peer question while the caller waits”.

**Prerequisites** Alice, base roster. Replace the Security script with `[{"tool_calls":[{"id":"city","name":"ask_user","arguments":{"text":"Which city?","options":["Shanghai","Singapore"]}}]},{"content":"SEC-41 Shanghai"}]`. Run once in parallel and once in sequential mode.

1. Send the consultation. Inspect the pending Agent, available reply buttons and peer call counts. In parallel, wait until Perf finishes.
2. Type `@architect draft-51` without sending it. Switch to Simplified Chinese and back to English. Verify the draft and selected handle, then clear the draft and choose `Shanghai` on Security's card.
3. Check the final reply, caller's tool result and peer counts. Repeat using the PW-04 preset for separate Watchdog and concurrent-question trials. Choose **Continue** for the paused peer and answer the two questions in reverse order.

**Expected** Architect has a progress indicator with no question. Only actual interruptions have controls. Authored options and draft survive. Sequential Perf starts only after Security completes. Parallel Perf is not repeated. Answers reach the correct interrupt and Architect continues once after the final terminal peer.

**Evidence** Capture both locales, Agent labels, question IDs, reply order and one continuation per trial.

## PW-05 — Attribute partial failures and skip dependent work

**Scenarios** “Return mixed outcomes without inventing success”, “Stop the remainder of a failed sequential request”, “Retry a failed peer without reopening a sealed batch” and “Inspect cancelled and failed requests in either language”.

**Prerequisites** Alice and the base roster. Remove the Security script and set `"fail_agents":{"security":{"remaining":20,"status":503}}` to exhaust retries.

1. Run the parallel consultation. Open the tool evidence and verify the error and Perf answer. After synthesis and queue drain, switch languages and inspect `status` and `failed_agents` in the thread response.
2. Clear failures and restore a successful Security response through the panel. Use **Rerun** on the failed peer when eligible. Inspect the previous result and continuation count.
3. In a new thread repeat the failure with sequential mode. Inspect the second entry. After synthesis retry Security successfully as in step 2. Refresh and compare the batch and retry item IDs, skipped entries, failure list, Perf starts and number of syntheses.
4. In a fresh `{"peer_case":"PW-05","fault":"retry_before_delivery"}` trial submit `@architect Check Security then Perf.` The preset holds the queued continuation after Security fails. Clear the failure and use `retry_peer` to submit an authorized Security rerun through the ordinary API. Wait for its success, then `release` the continuation. Inspect the result actually delivered.

**Expected** The parallel result contains one safe failure and one successful answer. A later retry cannot issue a second automatic synthesis for that closed call. With no other active work the original synthesis leaves `status=failed` and one retryable Security entry. A successful retry uses a separate batch and item, clears the entry and leaves the idle thread `completed`. In both sequential retry orders the original result still shows Security failed. Perf never starts and has `cancelled`, `dependency_failed` and no Run ID. Architect synthesizes once. System reasons translate and no stale wait control appears.

**Evidence** Save safe error codes, start counts, original and retry batch and item IDs, failure lists, aggregate statuses, closed result identifiers and localized status labels.

## PW-06 — Preserve a caller's context and match the right answer

**Scenarios** “Match results to calls and preserve the caller's view” and “Read a consultation prompt while the caller waits and after it continues”.

**Prerequisites** Fresh PW-06 preset. Alice's Architect writes a private `plan-31` and opens two consultations with distinct IDs. Security sends progress `PROGRESS-19`, writes `PRIVATE-77` in its private root and pauses on a city question. Perf returns an oversized synthetic answer. A previously started unrelated peer publishes `LATE-99` after the snapshot. The preset gives Perf a prior checkpoint. Security starts without one. Both have `search_history` and `read_file`. The fixture omits the public marker from peer prompts, scripts a search for it and reports marker counts from model input before search.

1. Attach a UTF-8 `review06.txt` containing `BODY-06` and send `@architect Review the callback plan twice PUBLIC-06.` Record the member message sequence. While Architect is parked, inspect Security's initial context, Perf's incremental update and both search results. Send `release` to let Critic publish its delayed `LATE-99` reply above the snapshot, then answer `Singapore` to make Security finish with `SEC-41` in a linked Run.
2. Inspect the fixture's per-call result markers, terminal Run references and the caller's scripted read of its original plan and history search for `LATE-99`.
3. Compare the shortened Perf answer to its published message reference. Check the caller has no second unsolicited tool response.
4. Once Architect has replied and the parked segment is `continued`, invite General Agent, configured by the preset with `read_file` and `search_history`. Select its actual handle with autocomplete and send `@general-agent Inspect the original request.` with that handle. Compare the new Agent's initial context and scripted search with the same message sequence. Send `restart_worker` and use `rebuild_history` to inspect the fixture's reconstruction of Architect's own tool turns after restart.

**Expected** Each call receives only its own terminal results. The plan survives, no late history is injected, and all three excluded markers are absent from the consultation results. Perf's shortened output is marked and references the correct message. Each peer finds one `PUBLIC-06` message from Alice and the matching file manifest. Search returns that message's reference. No automatic context or search excerpt contains `BODY-06`. The reconstructed call order matches the original tool IDs once each. No peer receives Architect's private receipts.

**Evidence** Record call-to-Run IDs, truncation flag, reference, marker presence booleans, reader and snapshot sequences, file references, reconstructed call order and history match count.

## PW-07 — Recover once and reconcile usage

**Scenarios** “Recover dispatch and continuation once” and “Inspect a recovered wait and its costs”.

**Prerequisites** Alice and a fresh PW-07 preset per fault. The launcher controls only its own Workers. Use the panel's `fault` field alongside `peer_case` with `before_park_commit`, `after_park_commit`, `last_peer_race`, `resume_lease_expiry`, `synthesis_failure` and `unknown_write` in separate trials.

1. Submit `@architect Compare both checks once.` At the reported phase confirm the panel has paused the matching Worker or synchronized both finishing peers. Inspect the thread and record any committed batch ID.
2. Send `release`. The launcher replaces a stopped Worker, replays a late completion from the superseded attempt or releases both finishers together, depending on the fault. Reload the thread after recovery.
3. For `synthesis_failure` use **Rerun** on Architect after the one-shot failure. For `unknown_write` inspect the refusal to replay an uncertain Perf write and the independent result delivered to Architect.
4. Compare the thread's tool receipts, execution log, traces and usage with fixture request counts and reported token totals. Count unique call identities, including real provider retries. Inspect the original tool record for accidental answer text.

**Expected** No work becomes visible from a rolled-back suspension. Committed work survives restart. Exactly one batch and one result belong to the call. Each requested Agent has one logical item. No stale publication, duplicate successful effect, false success on an unknown write or second delivery occurs. A safe synthesis retry consumes saved results. Only real requests contribute to usage and the original call has a single metadata receipt.

**Evidence** Save a fault matrix with batch, item, Run, trace and call IDs, published reply counts, usage comparison and the blocked rerun outcome.

## PW-08 — Prevent cycles and bound nested calls

**Scenario** “Reject circular waits and enforce hop limits”.

**Prerequisites** Alice and the base roster. Use the base script with one target per step. Replace the Security content step with a copy of Architect's tool step using ID `consult-2`. Give Security a final `{"content":"Security done"}` step. Use a distinct ID for each additional tool call.

1. Send Architect to Security and Security back to Architect with `wait=true` on both. Check Security's returned error and let it issue its final answer.
2. Repeat with Architect to Security to Perf. First let Perf answer `PERF-82`, then use a fresh trial where Perf waits for Architect. Confirm that no circular batch is queued.
3. In a fresh PW-08 preset with `fault` set to `concurrent_cycle`, submit `@architect Test boundaries.` Observe simultaneous opposite waits. Repeat with `{"peer_case":"PW-08","fault":"hop_limit"}`. The preset enrolls Architect (hop 0), Security Reviewer (1), Perf Reviewer (2), General Agent (3) and Zero-Tool Critic (target only). It grants General Agent `current_time` before enrollment and provides its fixture model. Check that the first four have nonempty system tools and `mention_agent`. Follow three accepted waits in that order, then inspect General Agent's request for the distinct Critic at `max_hops=3`.
4. Send `@architect Say ready again.` after each trial.

**Expected** The valid chain unwinds Perf, Security, Architect. Cyclic edges return `wait_cycle` once and only the fourth edge in the five-Agent trial returns `hop_limit_reached`. Critic has zero starts. General Agent can finish and unwind the chain. No blocked caller survives completion. All threads accept the later message.

**Evidence** Record all five handles, tool eligibility of the four callers, dependency order, first rejected call ID, hop count, zero Critic starts, error and final usable thread state.

## PW-09 — Remove a target or redirect the caller

**Scenarios** “Handle removal and member preemption”, “Remove the last outstanding or paused peer” and “Inspect cancelled and failed requests in either language”.

**Prerequisites** Alice and a fresh PW-09 preset per trial. Use `fault` values `before_claim`, `before_continuation`, `peer_running`, `only_target`, `paused_question`, `paused_watchdog` and `paused_consent`. The last four trials enroll only Architect and Security. The panel holds only the named boundary.

1. Send `@architect Review both checks.` For `before_claim` remove Perf using the roster, release the gate, then re-invite Perf. Verify Security completes and inspect the ordered outcomes.
2. In the second trial post a new ordinary message `@architect Stop the review and list open issues.` while the automatic continuation is queued. Send `release` and switch languages on the old status.
3. In the third trial remove Architect while Security is running. Release Security and check the remaining roster. Invite Architect again and post `@architect Confirm availability.`
4. For `only_target` send `@architect Consult Security once.` Remove Security before claim. Before releasing the claim gate inspect the saved outcome and queued caller. Release and wait for synthesis with only Architect enrolled.
5. For each `paused_` trial send the same prompt. After Security pauses use `capture_pending` before removing it. This stages a synthetic answer or prepares, without delivering, the loopback authorization response. Remove Security and use `late_response`. Expect a rejected request (HTTP 409 `stale_question`). Reload before re-inviting Security. Inspect the waiter, tools offered to Architect and numbers of peer starts and resumes.
6. Compare with the targeted answer in PW-04. Confirm no cancellation occurs for that answer.

**Expected** Unstarted Perf is cancelled once with `agent_not_in_thread`. The newer direction wins and cancelled synthesis never starts. Already claimed work can settle without reviving a removed caller. The later invitation starts no old work. Closed waits have no pending controls. In steps 4–5 removal itself settles Security as `cancelled` with `agent_not_in_thread` and queues one continuation. Security never starts in step 4 and never resumes in step 5. Architect receives the original result without a newly offered `mention_agent`. Stale actions have no effect.

**Evidence** Record the cancellation reasons, work item and interrupt states, roster size, late response denials, continuation and tool counts, subsequent Agent replies and localized labels.

## PW-10 — Preserve personal authorization and revoke access

**Scenarios** “Preserve the initiating member and enforce revocation” and “Answer only the peer that needs human input”.

**Prerequisites** PW-10 preset with a simulated `demo/billing` Channel, Alice and Bob mapped to the repository, Carol unmapped, Security waiting for personal MCP consent and Perf configured to finish first. No external repository is contacted.

1. Trigger the preset's synthetic `Review callback PR 17` event as Alice. Inspect the thread as Alice and Bob. Try to use Bob's fixture authorization for Alice's pending request. As Carol request the thread and trace URLs.
2. Send `restart_worker` and verify the consent belongs to Security. Complete consent as Alice through the fixture. Check the MCP receipt, Perf start count and Architect continuation.
3. Restart the launcher and repeat until consent is pending. Send `defer_bob` to queue Bob's authorized `Review callback PR 18` event on the same thread and confirm zero starts for it. Then send `revoke_alice`, which removes only Alice's temporary repository mapping and triggers access reconciliation. Reopen the thread as Alice and attempt the old callback. Inspect Bob's independent pending request in the control thread.
4. Inspect the panel's ordered records of closed Runs and outer items, invalidated actions, `task_is_idle` just before promotion and the event ID and start count after promotion. Send `reconcile` twice. Repeat using `fault` set to `queued_resume`, revoking Alice after consent and peer settlement but before the continuation claim, then `release`.
5. Check the waiting chain through the fixture's redacted state. Inspect another thread as uninvited Carol and owner using its API and live trace view.

**Expected** Only Alice's authorization works in the first trial. Her lost access prevents stale dispatch, callback delivery or synthesis in the second. No affected parked caller, queued continuation, live item or orphaned control remains. With no other active work on the thread, `task_is_idle` becomes true and Bob's deferred event starts exactly once across both reconciliations. Bob's independent request survives and unauthorized clients see no thread or trace data. A private thread stays hidden even from an uninvited administrator.

**Evidence** Record identity labels, denial statuses, closure and idle order, deferred event ID, absence of unauthorized events and start counts before and after revocation. Exclude OAuth URLs and tokens.

## PW-11 — Remove the specialist picker and enforce the API contract

**Scenarios** “Create and edit Agents without a specialist picker”, “Reject legacy writes without silently assigning collaborators” and “Explain the built-in helper on Agent screens”.

**Prerequisites** Owner and Alice in separate profiles. Use the isolated PW-11 preset with an old `Project Assistant` definition that selected Security. Save its version number and existing skills, tools and model names.

1. As owner open **Agents**, create `Project Echo` with instructions `Repeat a short checklist.` and inspect the submitted JSON. Switch languages with the `task` selection unsaved, then save and view the details as Alice.
2. Open Project Assistant, edit only the instructions to `Summarize in three lines.` and save. Inspect the new version and the Agent list response.
3. Replay a valid creation request with a fresh name and `"delegate_ids":["general"]`. Replay a valid update to Project Echo with the same list. Compare versions and membership before and after. Repeat both endpoints with null, a string, an object and a boolean, then with `[]` and with the field omitted. Use a unique name for each valid creation. Inspect the successful POST, PUT and `GET /api/agents` response keys for old and new definitions.
4. As Alice submit the valid update. Inspect both languages on a narrow viewport and confirm Security is still a selectable standalone Agent.

**Expected** Neither language displays a picker or an empty specialist heading. The helper description and `task` grant remain. The UI omits `delegate_ids`. A nonempty list returns 422 `specialist_configuration_removed` with no partial write. Each non-list input returns 422 with no new version, definition, membership or pin. Omission and an empty list succeed without assigning delegates. Definition responses omit the field. Other settings survive and Alice's edit returns 403.

**Evidence** Record form and detail screenshots, version numbers, request field names, response codes and field names by endpoint, pin and roster counts.

## PW-12 — Separate helper permissions and peer discovery

**Scenarios** “Delegate internally without a configured specialist”, “Respond directly to a simple request”, “Preserve explicit task deselection”, “Discover the correct collaboration options for the current scope” and “Exclude coordination from child and zero-tool scopes”.

**Prerequisites** PW-12 preset supports requests for tool inventories, forced tool calls and a pinned legacy child. Owner prepares a copy of Architect with `task` cleared and `read_file` retained. Alice starts single-Agent trials.

1. Send `@architect Hello.` and verify there is no delegation. Send `@architect Report available collaborators.` The preset calls `tool_search` and `context_info`. Inspect the offered schemas and result.
2. Invite Security. Repeat the inspection. Send `@architect Use the built-in helper to count two checklist items.` Inspect the child span and result. Request `@architect Try Security through task.` and check the rejection. Remove Security and repeat discovery.
3. With the reduced Architect copy and Security in a fresh thread, send `Try task and list available collaborators.` Verify the forced `task` refusal and that eligible peer coordination remains offered.
4. Have the preset force `mention_agent` from the built-in child, a preserved specialist and Zero-Tool Critic. Check that no peer starts. Inspect the legacy parent's delegate list separately.

**Expected** Only eligible main Agents in a multi-Agent thread discover coordination. Peer names, remaining hops and `wait` semantics appear only as authorized. The built-in helper operates in its parent's Run with inherited restrictions. It creates no roster member. No child can coordinate. The specialist is discoverable as a delegate only by its pinned historical parent.

**Evidence** Record schema names, scope and handle lists, denial codes, child span, roster and usage counts.

## PW-13 — Upgrade an interrupted specialist without reactivating old lists

**Scenarios** “Resume a pinned specialist and compare a fresh thread” and “Prevent fresh bindings through alternate entry points”.

**Prerequisites** Owner and Alice. Use a new PW-13 preset per `fault` value `upgrade` and `import`. The test fixture prepares a pre-retirement Project Assistant with a pinned Notes specialist v1 waiting on `Which city?`, a personal OAuth server `notes-v1-only` granted only to Notes v1, a finished sibling, an unbound router task and an old definition with no task pin. Initialize the isolated schema twice. Use only the fixture's synthetic legacy input.

1. Before editing the old definition, start a new Project Assistant thread as Alice and ask `List configured helpers.` Compare with the older thread. Verify no prior collaborator appeared automatically in either roster. Before edits have the fixture deliver a Channel event to that same old parent version, then a second event on its existing Channel thread. Inspect `mcp_servers` in `GET /api/threads/{thread}`, the MCP sidebar, controls and fixture pin counts for all three threads.
2. As owner change Notes to v2 with different skills and a replacement server `notes-v2-only`. Edit Project Assistant's instructions. Send `restart_worker`, then answer the original question with `Shanghai`. Open the original execution log and inspect history.
3. Have the preset bind the pending route, simulate a new Channel task, invite Project Assistant to a different existing thread and rerun a safe failed new binding. Compare their available helper names with the preserved legacy binding.
4. Remove and re-invite the old parent in its original thread with a second participant present. Check the recorded specialist version. Inspect the fixture's missing-pin trial and attempt a named specialist call in that new binding. Repeat the server and pin checks after restart across all binding paths.

**Expected** The old question resumes once under Notes v1, with no repeated sibling call and no new permissions. Its receipts and historical messages remain. Only the original recorded binding retains its specialist. Fresh, newly routed, invited and Channel bindings cannot rediscover it through the old definition or a latest-version fallback. Only the exact old binding lists `notes-v1-only`. Fresh and missing-pin threads expose neither server nor related consent controls. Both Channel events create zero pins. No thread inherits `notes-v2-only`. Both upgrade paths are repeatable.

**Evidence** Record the upgrade or import route, pinned version, server presence by thread, pin counts, permission difference, membership counts, stage outcomes and the count of completed sibling calls.

## PW-14 — Join real answers with internal peer results

**Scenarios** “Join member answers and peer results on one checkpoint”, “Accept a mixed answer and its attachments exactly once”, “Answer the caller during a consultation” and “Act on a mixed question regardless of thread status or roster size”.

**Prerequisites** Alice creates the ordinary thread and invites Bob. Start a fresh PW-14 preset with each `fault` below. One Architect response calls `current_time` once, asks `Which city?` (`city-1`) and starts two separate waits (`sec-1` and `perf-1`). The preset records interrupt and tool IDs, file bindings, request outcomes and a one-call final answer. Use synthetic UTF-8 files `city.txt` and `other.txt` containing `CITY-BODY` and `OTHER-BODY`. Use a fresh workspace for each fault.

1. For `answer_first` submit `@architect Compare both reviews for my city.` While both peer Runs are held, switch languages. On Architect's only question attach `city.txt` and submit `Shanghai`. Save the request ID, question ID and file ID. Inspect the visible response, its author, the parked caller's Run ID (R), the answer sequence, consumption stamp and attachment owner. Reload, switch back and check queued Runs.
2. Send `restart_worker`. Copy the synthetic JSON body from step 1, including the original IDs, and pass it as `answer` beside `peer_action` in `{"peer_action":"repeat_answer","answer":{...}}` to replay the exact POST to `/api/threads/{thread}/messages`. Replace the ellipsis with the fields from the original request. Expect `status` 200. With a fresh request ID try the closed slot with the original file and without it. Both must return HTTP 409 `stale_question`. In the signed-in request editor reuse its ID first with `Singapore`, then with only the file changed to `other.txt` and then on `POST /api/tasks/{task_id}/rerun` with the Architect ID. Use `reverse_conflict` with the same `answer` object. The launcher prepared a separate thread with Alice's ordinary submission, confirmed rename and eligible rerun. Check one HTTP 409 `request_conflict` for each of `create`, `rename` and `rerun`. Check codes, unchanged records and pending actions. Send `release`. The preset makes both peers search for `Shanghai` before replying. Check for the answer's message sequence in their results. Inspect the resume value and repeat the original request after synthesis.
3. For `peers_first` send the same prompt. Wait for both peer replies before answering. Restart the Worker, verify only the city card is actionable and answer `Singapore`. Compare the first subsequent model input with the tool IDs.
4. For `rename` request `@architect Rename this thread to Callback plan and consult both peers.` Hold a running peer. Inspect `status=running` in the thread response. Verify Bob cannot confirm. As Alice switch languages and confirm `Callback plan` on the visible card. Repeat the identical POST to `/api/threads/{thread}/rename-confirmation`, then reuse its ID with `cancel` and for a normal message. Check the title revision before `release`. In a fresh `rename_parked` trial let both peers finish first and confirm from the card at `status=awaiting_children`.
5. For `single_remaining` start with only Architect and Security and send the prompt from step 1. The preset issues one wait for Security alongside the question. Remove Security before claim. Confirm only Architect remains, switch languages, reload and answer `Shanghai` using the city card. Inspect the submitted question ID.
6. For `consent` and `decline` the fixture replaces the question with a personal OAuth request. Send the prompt from step 1. Let both peers finish, try Bob's authorization, then use `capture_pending` before completing Alice's fixture consent through a fresh authorization in the browser. Attempt a stale callback via `late_response`. In a fresh `decline` trial repeat the prompt, use `capture_pending` while the consent is open and choose the decline action once. Send `repeat_answer` without an `answer` field to repeat the captured decline. Expect HTTP 200. Inspect the personal tool execution count.
7. For `revoked` trigger the PW-10 Channel event with a pending caller consent. Send `revoke_alice` before `release` and try the obsolete callback.

**Expected** The accepted reply and its exact retries return HTTP 200. Each changed payload or cross-operation reuse returns HTTP 409 `request_conflict` in either direction. Exactly one visible Alice answer has `run = consumed_by_run = R`. One file binding has that Run and the answer sequence. Only the city interrupt receives `Shanghai` with one `city.txt` manifest, without its body. Older peer snapshots exclude the answer sequence. The confirmed title changes once. The rename and single-Agent cards stay usable in both languages and disappear on settlement. Declining consent prevents personal tool execution.

Each authorized trial has one real action, two internal waits (one for `single_remaining`) and one completed clock call. An early answer removes its card while progress persists. The first side to finish queues no resume. The last side releases exactly one continuation, with one matching result per call and one synthesis request on the original binding. No extra member prompt, clock replay or second continuation occurs. Bob cannot authorize Alice's action. Revocation closes all affected slots with zero synthesis.

**Evidence** Record stage and answer order, slot and tool IDs, HTTP codes, message and binding IDs, title revision, active controls by status and locale, queued Run counts, model IDs, result markers, clock count and denial status. Exclude authorization data.

## PW-15 — Serialize continuations and preserve a superseded first turn

**Scenarios** “Resume ahead of a queued handoff to the same Agent”, “Preserve completed first-turn work on preemption” and “Distinguish consumed input from cancelled queued work”.

**Prerequisites** Alice and fresh PW-15 trials. Begin with Security's thread and invite Architect and Perf before Architect has run. The panel reports the epoch, queued sequence numbers, checkpoints, input consumption and per-request marker matches.

1. For `earlier_handoff` submit `@security-reviewer Ask Architect to consult Perf.` Security dispatches Architect asynchronously and finishes. Architect waits on Perf and Security in parallel. Perf stages `mention_agent(wait=false)` to Architect with prompt `LATER-64` before returning `PERF-82`. The preset delays Security's reply until the handoff is queued, then holds new Architect claims after both peers finish. Check that both Architect Runs share an epoch and the handoff has the lower sequence.
2. Send `release` and inspect the order of claims and prompts. Compare Architect's outer item before transfer, on queueing, on claim and after completion. Inspect the early segment's completion events.
3. For `first_park` and `first_queued` attach a UTF-8 `origin15.txt` containing `BODY-15` and submit `@architect Save FIRST-32 and ask Perf about PUBLIC-15.` Record the original message sequence. The preset writes `FIRST-32` to the private `/plan.txt` once and holds the caller while parked or after transfer before claim. Send `@architect Read /plan.txt and report NEW-75.` before `release`. Send `restart_worker` and `prune_unreferenced` before releasing the gate.
4. Check the returned read marker, original input consumption, tool call pairing, queued item states, pending controls and old synthesis count. For `before_park` send the new ordinary message while the first suspension is about to commit. Release that Worker before pruning and confirm zero peer dispatches.
5. After `first_park` and `first_queued` wait for the redirected turn to finish, then use `history_control` to seed a separate unexecuted cancelled item with marker `SKIPPED-15`, no consumption stamp and file `skipped15.txt` in this disposable fixture. Record the returned `message_seq` and `file_id`. Invite General Agent with `read_file` and `search_history` and send `@general-agent Inspect the original request.` using its actual handle. Inspect its initial model input and scripted searches for both markers. Confirm both candidate message sequences are below its snapshot.

**Expected** The parked segment becomes `continued` without a reply. Its outer item moves from running to queued under the successor, then running and completed. Synthesis sees `PERF-82` and no `LATER-64` prompt. The handoff runs exactly once afterwards. In redirected trials the parked Run or unclaimed successor becomes cancelled. When preemption wins before publication the caller closes as cancelled without publishing a wait. The prior segment stays continued if already transferred. The new request reads `FIRST-32` with one original write, one use of each input, no unresolved tool calls, no stale synthesis or controls and no lost checkpoint. The new Agent finds Alice's consumed `PUBLIC-15` message once with the `origin15.txt` manifest and matching search reference. Neither reader shows `SKIPPED-15`, `skipped15.txt`, `BODY-15` or a synthetic reply.

**Evidence** Record epoch, sequences, ownership and status transitions, prompt marker counts, file read match, input stamps, branch retention, cancellation reason, both message sequences, snapshot, file references and search counts.

## PW-16 — Check cumulative limits, takeover and a long origin

**Scenario** “Carry active limits and effects across long continuation chains”.

**Prerequisites** Alice and fresh PW-16 trials with the base roster and Critic enrolled. Grant Architect the fixture marker write and sleep tool. Use the panel's controlled active clock and redacted request, quota, receipt and origin records. The long trial permits 80 model calls and enough tokens and active seconds for all steps.

1. For `long_chain` send `@architect Repeat the Perf check seventeen times.` The preset stages `wait=false` to Critic, writes `ONCE-16`, sleeps twice for five seconds and performs 17 successive `wait=true` calls to Perf with distinct IDs from the same caller at hop zero. Each returns before the next call. Inspect Critic starts before and after final success.
2. After the first continuation the preset requests two more five-second sleeps. Inspect the remaining quota and the second result. Verify the first write signature is still present after the seventeenth return.
3. For `takeover` submit `@architect Recover my remaining limits.` With a 30-second allowance the caller records four active seconds and one request with 100 input tokens, parks for 60 seconds, then records three active seconds and one request with 50 input tokens on its successor. After confirmed progress the launcher stops its owning Worker. Advance through lease expiry with `release`. Inspect recovered counters before another request.
4. For `ambiguous_write` use the same long chain with a new call ID for an ambiguous repeat of the first external write after the last wait. Inspect the denial and remote marker count. For `uncertain_write` simulate lost acknowledgement of a write in an earlier segment and inspect rerun eligibility after failure.

**Expected** Seventeen consultations return to the correct calls. Critic starts once only after successful logical finish. Three sleeps consume 15 seconds and the fourth returns `sleep_budget_exceeded`. The replacement sees 23 seconds remaining, two requests and 150 reported input tokens used, without counting peer costs or idle time. The ambiguous repeat returns `write_replay_ambiguous` without a second write. An uncertain outcome blocks unsafe rerun.

**Evidence** Record distinct origin and segment counts, request IDs and debits, measured intervals, reservation totals, write count, safe error codes and the time of Critic's first start.

## Live acceptance and cleanup

After the fixture runs, use the fresh test workspace instructions in `README.md` and `docs/DATABASE.md`. Start API and Worker on the same disposable schema in `agentos_test`, with port 5184 available, and run `uv run python tests/acceptance.py http://127.0.0.1:5184`. Separately repeat PW-01 with authorized live model connections, requesting both reviewers and synthesis in natural language. Inspect the real tool arguments, peer replies, returned result and provider usage. Report any missing live prerequisite or unobserved call separately. Stop only the acceptance processes and clean up only their disposable schema. Record pass, failure and skipped steps per case in the verification report.
