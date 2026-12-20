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

Some cases require fixture extensions delivered with the implementation. They are acceptance requirements, not features of the current product. Use the same launcher and loopback panel. For a named preset, POST `{"peer_case":"PW-03"}` with the stated case ID in place of the base script, then inspect the fixture's returned thread, phase and allowed actions. For a control such as `release`, POST `{"peer_action":"release"}`. Owner-only test setup is performed by the isolated launcher, never by production endpoints. Each preset gets a fresh launch. If a required condition is unavailable, record the step as unexecuted. Do not infer a pass from model prose.

## PW-01 — Compare handoffs and waiting calls

**Scenarios** “Preserve existing handoffs in both modes”, “Consult two peers in parallel and continue using tools” and “Consult peers in order”.

**Prerequisites** Alice, the base roster and three Workers.

1. Omit both `mode` and `wait`. Change the second Architect step to `{"content":"Handed off. @zero-tool-critic is an example."}`. Also enroll Zero-Tool Critic. Run the consultation and inspect the order. Repeat with `"mode":"parallel","wait":false`.
2. Run the unchanged base script in a fresh thread. During the three-second delay, open the log. After both replies, inspect the first Architect request after the pause.
3. Repeat step 2 with a `current_time` call using `{"zone":"UTC"}` inserted before the final Architect answer. Verify the extra call follows the returned results.
4. In a fresh thread omit only `mode`. Run again, then repeat with explicit `"mode":"sequential"`. Inspect start and end times and the second peer's visible Security marker using the fixture's marker check.

**Expected** In step 1 Architect completes before peers begin, once only. The prose mention does nothing. Default mode serializes peers and parallel mode allows overlap. In steps 2–3 both start before Security finishes, Perf ends first, and one result for `consult-1` lists Security then Perf with matching IDs, statuses and answer markers. Architect can call another tool before its one final reply. In step 4 Perf starts after Security, sees `SEC-41` and finishes before Architect continues.

**Evidence** Record the four mode/wait combinations, omitted defaults, timeline, tool call ID, ordered marker pair and final answer count.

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

**Prerequisites** Fresh PW-03 preset with one Worker, all four Agents enrolled and a two-stage plan (Architect, then Critic). The preset scripts Architect to wait on Security and Perf, delays Security through a real question and gives Architect two model calls.

1. As Alice submit `@architect Review with both peers, then @zero-tool-critic summarize the result.` Wait until Security asks for a city. As Bob start a separate single-Agent thread with `@Architect Reply OK.`
2. As owner change the waiting Architect's model selection from Fixture Multimodal to Fixture Text for future turns. Inspect the phase and remaining allowance. Leave it waiting longer than the preset's short active-time allowance.
3. As Alice answer Security with `Shanghai`. Watch the same Worker complete each remaining step. Check the caller's recorded model and the first time Critic ran.

**Expected** Bob receives a reply while Architect is parked. No Worker is held by the wait and no extra call is charged during the pause. The original model and one remaining call suffice for synthesis. Critic runs only after Architect's final answer. New member turns use their current model selection.

**Evidence** Record Worker count, phase order, timestamps, model IDs, caller usage and Critic's first start.

## PW-04 — Handle a real question in both languages

**Scenarios** “Answer only the peer that needs human input” and “Follow a peer question while the caller waits”.

**Prerequisites** Alice, base roster. Replace the Security script with `[{"tool_calls":[{"id":"city","name":"ask_user","arguments":{"text":"Which city?","options":["Shanghai","Singapore"]}}]},{"content":"SEC-41 Shanghai"}]`. Run once in parallel and once in sequential mode.

1. Send the consultation. Inspect the pending Agent, available reply buttons and peer call counts. In parallel, wait until Perf finishes.
2. Type `@architect draft-51` without sending it. Switch to Simplified Chinese and back to English. Verify the draft and selected handle, then clear the draft and choose `Shanghai` on Security's card.
3. Check the final reply, caller's tool result and peer counts. Repeat using the PW-04 preset for separate Watchdog and concurrent-question trials. Choose **Continue** for the paused peer and answer the two questions in reverse order.

**Expected** Architect has a progress indicator with no question. Only actual interruptions have controls. Authored options and draft survive. Sequential Perf starts only after Security completes. Parallel Perf is not repeated. Answers reach the correct interrupt and Architect continues once after the final terminal peer.

**Evidence** Capture both locales, Agent labels, question IDs, reply order and one continuation per trial.

## PW-05 — Attribute partial failures and skip dependent work

**Scenarios** “Return mixed outcomes without inventing success”, “Stop the remainder of a failed sequential request” and “Inspect cancelled and failed requests in either language”.

**Prerequisites** Alice and the base roster. Remove the Security script and set `"fail_agents":{"security":{"remaining":20,"status":503}}` to exhaust retries.

1. Run the parallel consultation. Open the tool evidence and verify the error and Perf answer. Change languages on the completed thread.
2. Clear failures and restore a successful Security response through the panel. Use **Rerun** on the failed peer when eligible. Inspect the previous result and continuation count.
3. In a new thread repeat the failure with sequential mode. Inspect the second entry, switch languages and refresh the closed thread.

**Expected** The parallel result contains one safe failure and one successful answer. A later retry cannot issue a second automatic synthesis for that closed call. Sequential Perf never starts and has `cancelled`, `dependency_failed` and no Run ID. System reasons translate and no stale wait control appears.

**Evidence** Save safe error codes, start counts, retry IDs, closed result identifiers and localized status labels.

## PW-06 — Preserve a caller's context and match the right answer

**Scenario** “Match results to calls and preserve the caller's view”.

**Prerequisites** Fresh PW-06 preset. Alice's Architect writes a private `plan-31` and opens two consultations with distinct IDs. Security sends progress `PROGRESS-19`, writes `PRIVATE-77` in its private root and pauses on a city question. Perf returns an oversized synthetic answer. A previously started unrelated peer publishes `LATE-99` after the snapshot.

1. Send `@architect Review the callback plan twice.` Observe progress and inspect the pending question. Answer `Singapore` to make Security finish with `SEC-41` in a linked Run.
2. Inspect the fixture's per-call result markers, terminal Run references and the caller's scripted read of its original plan and history search for `LATE-99`.
3. Compare the shortened Perf answer to its published message reference. Check the caller has no second unsolicited tool response.

**Expected** Each call receives only its own terminal results. The plan survives, no late history is injected, and all three excluded markers are absent from the consultation results. Perf's shortened output is marked and references the correct message.

**Evidence** Record call-to-Run IDs, truncation flag, reference, marker presence booleans and history match count.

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
3. In fresh PW-08 preset trials choose `fault` values `concurrent_cycle` and `hop_limit`. Submit `@architect Test boundaries.` The former coordinates simultaneous opposite waits. The latter uses four eligible participants at the default three-hop limit and requests one more active peer.
4. Send `@architect Say ready again.` after each trial.

**Expected** The valid chain unwinds Perf, Security, Architect. Cyclic edges return `wait_cycle` once and the extra hop returns `hop_limit_reached`. No blocked caller survives completion. All threads accept the later message.

**Evidence** Record the dependency order, first rejected call ID, hop count, error and final usable thread state.

## PW-09 — Remove a target or redirect the caller

**Scenarios** “Handle removal and member preemption” and “Inspect cancelled and failed requests in either language”.

**Prerequisites** Alice and a fresh PW-09 preset per trial. Use `fault` values `before_claim`, `before_continuation` and `peer_running`. The panel holds only the named scheduling boundary.

1. Send `@architect Review both checks.` For `before_claim` remove Perf using the roster, release the gate, then re-invite Perf. Verify Security completes and inspect the ordered outcomes.
2. In the second trial post a new ordinary message `@architect Stop the review and list open issues.` while the automatic continuation is queued. Send `release` and switch languages on the old status.
3. In the third trial remove Architect while Security is running. Release Security and check the remaining roster. Invite Architect again and post `@architect Confirm availability.`
4. Compare with the targeted answer in PW-04. Confirm no cancellation occurs for that answer.

**Expected** Unstarted Perf is cancelled once with `agent_not_in_thread`. The newer direction wins and cancelled synthesis never starts. Already claimed work can settle without reviving a removed caller. The later invitation starts no old work. Closed waits have no pending controls.

**Evidence** Record the cancellation reasons, work item states, subsequent Agent replies and localized labels.

## PW-10 — Preserve personal authorization and revoke access

**Scenarios** “Preserve the initiating member and enforce revocation” and “Answer only the peer that needs human input”.

**Prerequisites** PW-10 preset with a simulated `demo/billing` Channel, Alice and Bob mapped to the repository, Carol unmapped, Security waiting for personal MCP consent and Perf configured to finish first. No external repository is contacted.

1. Trigger the preset's synthetic `Review callback PR 17` event as Alice. Inspect the thread as Alice and Bob. Try to use Bob's fixture authorization for Alice's pending request. As Carol request the thread and trace URLs.
2. Send `restart_worker` and verify the consent belongs to Security. Complete consent as Alice through the fixture. Check the MCP receipt, Perf start count and Architect continuation.
3. Restart the launcher and repeat until consent is pending. Send `revoke_alice`, which removes only Alice's temporary repository mapping and triggers access reconciliation. Reopen the thread as Alice and attempt the old callback. Inspect Bob's independent pending request in the control thread.
4. Check the waiting chain through the fixture's redacted state. Inspect another thread as uninvited Carol and owner using its API and live trace view.

**Expected** Only Alice's authorization works in the first trial. Her lost access prevents stale dispatch, callback delivery or synthesis in the second. The old wait is cleared, Bob's independent request survives and unauthorized clients see no thread or trace data. A private thread stays hidden even from an uninvited administrator.

**Evidence** Record identity labels, denial statuses, absence of unauthorized events and counts before and after revocation. Exclude OAuth URLs and tokens.

## PW-11 — Remove the specialist picker and enforce the API contract

**Scenarios** “Create and edit Agents without a specialist picker”, “Reject legacy writes without silently assigning collaborators” and “Explain the built-in helper on Agent screens”.

**Prerequisites** Owner and Alice in separate profiles. Use the isolated PW-11 preset with an old `Project Assistant` definition that selected Security. Save its version number and existing skills, tools and model names.

1. As owner open **Agents**, create `Project Echo` with instructions `Repeat a short checklist.` and inspect the submitted JSON. Switch languages with the `task` selection unsaved, then save and view the details as Alice.
2. Open Project Assistant, edit only the instructions to `Summarize in three lines.` and save. Inspect the new version and the Agent list response.
3. Replay a valid creation request with a fresh name and `"delegate_ids":["general"]`. Replay a valid update to Project Echo with the same list. Compare versions and membership before and after. Repeat with `[]` and with the field omitted.
4. As Alice submit the valid update. Inspect both languages on a narrow viewport and confirm Security is still a selectable standalone Agent.

**Expected** Neither language displays a picker or an empty specialist heading. The helper description and `task` grant remain. The UI omits `delegate_ids`. A nonempty list returns 422 `specialist_configuration_removed` with no partial write. Omission and an empty list succeed without assigning delegates. Definition responses omit the field. Other settings survive and Alice's edit returns 403.

**Evidence** Record form and detail screenshots, version numbers, request field names, response codes and roster counts.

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

**Prerequisites** Owner and Alice. Use a new PW-13 preset per `fault` value `upgrade` and `import`. The test fixture prepares a pre-retirement Project Assistant with a pinned Notes specialist v1 waiting on `Which city?`, a finished sibling, an unbound router task and an old definition with no task pin. Initialize the isolated schema twice. Use only the fixture's synthetic legacy input.

1. Before editing the old definition, start a new Project Assistant thread as Alice and ask `List configured helpers.` Compare with the older thread. Verify no prior collaborator appeared automatically in either roster.
2. As owner change Notes to v2 with different skills and grants. Edit Project Assistant's instructions. Send `restart_worker`, then answer the original question with `Shanghai`. Open the original execution log and inspect history.
3. Have the preset bind the pending route, simulate a new Channel task, invite Project Assistant to a different existing thread and rerun a safe failed new binding. Compare their available helper names with the preserved legacy binding.
4. Remove and re-invite the old parent in its original thread with a second participant present. Check the recorded specialist version. Inspect the fixture's missing-pin trial and attempt a named specialist call in that new binding.

**Expected** The old question resumes once under Notes v1, with no repeated sibling call and no new permissions. Its receipts and historical messages remain. Only the original recorded binding retains its specialist. Fresh, newly routed, invited and Channel bindings cannot rediscover it through the old definition or a latest-version fallback. Both upgrade paths are repeatable.

**Evidence** Record the upgrade or import route, pinned version, permission difference, membership counts, stage outcomes and the count of completed sibling calls.

## Live acceptance and cleanup

After the fixture runs, use the fresh test workspace instructions in `README.md` and `docs/DATABASE.md`. Start API and Worker on the same disposable schema in `agentos_test`, with port 5184 available, and run `uv run python tests/acceptance.py http://127.0.0.1:5184`. Separately repeat PW-01 with authorized live model connections, requesting both reviewers and synthesis in natural language. Inspect the real tool arguments, peer replies, returned result and provider usage. Report any missing live prerequisite or unobserved call separately. Stop only the acceptance processes and clean up only their disposable schema. Record pass, failure and skipped steps per case in the verification report.
