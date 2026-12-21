# Design

## Context

The [proposal](proposal.md) extends the accepted [multi-Agent threads](../../specs/multi-agent-threads/spec.md) and [Agent context](../../specs/agent-context/spec.md) requirements. The roster, staged work items, per-Agent checkpoints and `human_turn_epoch` are available on the shared release baseline. [Peer result waits](specs/peer-result-waits/spec.md) extend that scheduling model and keep the asynchronous default. Implementation and verification can proceed in an independent worktree using disposable PostgreSQL schemas. After integration, exercise Worker replacement during a wait on the combined build.

Today `build_mention_agent_tool` in `src/agentos/context_tools.py` records a local effect with `queued_on_finish=true`. In `src/agentos/deep_execution.py` all graph interrupts become member questions. Only a completed Run dispatches staged requests in `Store.finish`. A caller waiting on that path would wait for work that cannot start.

## Goals / Non-Goals

- Keep the conversational turn open while any Worker can run a peer. A completion from another call, including one to the same Agent, cannot satisfy this call.
- Preserve the current roster, per-Agent execution scope, identity, queue serialization, history boundaries, usage and explicit rerun rules. Do not require an active browser or an in-memory waiter.
- Keep public peer replies and final synthesis in one thread. Private specialist conversations, general workflow scheduling, sandbox allocation and guaranteed replay of uncertain external effects are outside this change.

## Decisions

### 1. Separate the return policy from scheduling order

Use one optional strictly typed boolean. Validate the model arguments before coercion. Keep `handles` (one to ten inputs), `prompt` (nonblank, at most 4,000 characters), `mode` and existing self, membership and hop checks. Resolve IDs once, deduplicate in first-seen order and recheck the active roster under the task lock. Only a main Agent with nonempty system grants and two or more active participants gets this tool. It stays outside the selectable system inventory.

| Call | Start peers | Resume caller |
| --- | --- | --- |
| Omitted or false, sequential | After success, one stage per target | No |
| False, parallel | After success, one stage for all | No |
| True, sequential | At suspension, promote one after each success | Once after the chain settles |
| True, parallel | At suspension, all eligible together | Once after the last terminal outcome |

Keep asynchronous effects in the existing finish path. A waiting tool raises a typed internal LangGraph interrupt before any peer becomes runnable. It must never create an undispatched asynchronous effect. This avoids both a second dispatch on final completion and a busy Worker awaiting another Worker. Treat each interrupt by ID. If one model turn emits several tool calls, retain completed siblings, keep independent wait batches and resume by matching interrupt IDs. Present only real questions as member actions. A mixed turn needs all its required tool results before the next model call.

### 2. Make suspension and dispatch one durable decision

`Store` publishes an already durable graph checkpoint reference and peer work in one short PostgreSQL transaction. A checkpoint written before that commit is speculative. Only the published reference can authorize a continuation.

1. Give each waiting call one durable record keyed by originating Run, model turn and tool call ID. Persist its graph interrupt ID, caller, batch ID, checkpoint reference, original snapshot, epoch and disposition. Retain origin identity through resume and takeover. Use a unique batch key and at most one continuation per suspended checkpoint, including when more than one wait shares it.
2. Reuse `task_work_items` for ordered target IDs, prompt, dependencies, initiating user, hop and dispatch-time model bindings. Persist a stable link from the wait to each item and its immutable terminal outcome (Run ID, public message reference or safe reason). A tool replay must find the existing record before creating work. Preserve `bound_model_snapshot` for later sequential stages.
3. Set the caller Run to `awaiting_children`, clear its lease, keep its enclosing work item nonterminal and queue the first eligible stage in that transaction. A peer batch is a separate batch so a parked caller's own outer stage cannot block its peers. Publish the cancellation branch described below alongside the resumable branch. Never write a synthetic member message, question, completed reply or final rubric grade for the suspension.
4. Release the execution slot and stop renewing the parked Run's lease. The Worker's own heartbeat continues. Keep the caller's place in per-Agent serialization. Other eligible Agents and threads proceed. Surface pending human actions even when the aggregate state includes an `awaiting_children` Run. Derive the UI status from outstanding work and the interruption type.

Follow `docs/DATABASE.md` for top-down locking, sorted keys, short transactions and bounded retries. Lock the task first when it is the highest parent involved, then affected Runs in key order, messages and leaf records. Index batch, caller, continuation and foreign keys. Recheck wall-clock lease ownership after locking and before commit. Keep graph execution, HTTP and model work outside DB transactions. Keep blocking pool operations off the event loop and use the existing `FOR UPDATE SKIP LOCKED` queue.

#### One barrier per interrupted checkpoint

Persist a barrier keyed by the caller work item (or direct Run) and checkpoint generation. In the suspension transaction register every outstanding graph interrupt ID and its original tool call ID. Link internal slots to peer batches. Register genuine `ask_user`, `rename_thread` and personal MCP requests in `pending_questions` and, for consent, `mcp_waits`. Preserve already completed sibling results and writes. The caller stays `awaiting_children` even if all peers finish first. Read unresolved member slots from the barrier in question listing, answer validation, OAuth callbacks and Channel reconciliation even when the Run is outside `waiting`. Publish the genuine question once with its original Agent and question ID. An internal slot never gets a question ID. Retain the ordinary answer path for independent human-only checkpoints.

Lock and match task, Agent, generation, interrupt and authorized respondent on each answer. Apply existing option, rename and personal identity checks. Resolve the matching OAuth group only for its owner, storing a safe outcome or authorization reference per affected ID. Keep credentials in the existing server store. Consume the accepted answer once, record it against the original question, remove its controls and retain its validated payload. A duplicate request is idempotent and a conflicting or stale submission cannot replace it. Do not enqueue an answer Run, advance the epoch or inject the answer as a new prompt. Pending consent is outstanding until allowed, denied or invalidated. On invalidation suppress the affected chain before attempting delivery.

#### Member actions without an answer Run

- Use the existing `agentos_request_id` transaction lock for `(ws, author, request_id)` before task locks. Add durable `barrier_requests` with a unique key for that identity, a canonical payload fingerprint, the accepted slot and generation, task, parked Run R, optional message sequence and outcome reference. Use an opaque digest for the request key so a callback state is never copied into the ledger. Keep receipts across restart, transfer and closure for the same lifetime as the task's Run request records. Preserve these references on import and export.
- In `Store.enqueue`, `Store.confirm_thread_rename` and `Store.rerun`, check both `runs` and `barrier_requests` under that lock before accepting either kind of write. Include ordinary creates and replies. Preserve existing Run checks. Compare the operation, task or thread, question, target, text or decision, reasoning selection, ordered mentions and attachment IDs, and consent server and owner where applicable. Use the recorded slot for retries after closure. Recheck access before returning anything. Resolve an existing key before testing slot freshness, staging expiry or rerun eligibility. An identical authorized reply returns HTTP 200 with the original task identity even after files are bound or the question closes. Any different use of the key in either direction returns HTTP 409 `request_conflict`. A fresh key against a resolved slot returns `stale_question`. Commit the receipt, slot and side effects together. A failed validation or transaction leaves no reservation or partial answer.
- For `ask_user` insert exactly one public `messages` row with `role = 'user'`, `speaker_user` set to the actual respondent, `messages.run = R` and `messages.consumed_by_run = R`. Link its sequence to the question slot. Revalidate upload ownership, media compatibility and scope for the bound destination. Use `bind_staged_attachments_locked` to set `thread_files.run = R`, task and `message_seq` to this answer. Keep the ordered file IDs on the slot, leaving R's original input, attachment list and snapshot intact. Build that interrupt's `Command(resume=...)` value from answer text plus `format_attachment_manifest` using the persisted mount and interrupt's read grant before taking the `resume_payload` fast path. Reuse the same message and bindings on recovery. Never merge this row as a supplement or a second prompt.
- For a creator's rename decision retain the existing ordinary-thread restriction and title revision check. Apply the title change once on confirmation and settle superseded proposals for that caller. Cancellation records a declined decision. For personal MCP use the same receipt check for authorized resume, decline and OAuth settlement in their existing transactions. Derive the request identity from the same `resume-` or `decline-` question key or validated OAuth attempt that the existing path passes to `Store.enqueue`. Acquire the request lock before any dependent mutation. Preserve single-use callback validation. Match member, question, server and generation, store only the safe decision per affected interrupt and prevent tool execution on denial. A stale callback cannot establish consent. Rename and consent decisions need no synthetic chat input.
- In `src/agentos/static/workspace.js` derive question cards, selected reply target, rename proposals and allowed consent controls from authorized unresolved `pending_questions` by question ID. Remove the `d.status === "waiting"` and roster-size requirements for rendering and submission. Show each action once with one or many active Agents during `running`, `queued`, `awaiting_children` or `waiting`. Use the slot's own text and options even if another peer spoke last. Clear resolved controls and selections on refresh or events without losing drafts or unrelated actions.

On every member settlement and peer terminal transition, including a restart retry, run the same finalizer under the task lock. Until every slot has a durable outcome, enqueue nothing. The last writer seals the complete interrupt map once, after rechecking access and epoch. Store result references and materialize bounded values at resume. When a resumed personal tool still needs to run, deliver its consent decision to that interrupt and record its actual tool outcome before the next model call. One uniqueness constraint on the barrier prevents duplicate continuations. A mixed turn continues the original model binding and budget. A peer answering its own separate question keeps the ordinary member-answer policy. After resume, verify that all existing and resumed tool results pair exactly once with their original calls before the next model input. Never replay a completed sibling.

### 3. Return correlated results through a linked continuation

A peer has its own Run, version, model, usage and trace. Keep the requesting member's identity for personal tools. Parallel peers share the request snapshot. Sequential peers also see the successful prior stage replies. Follow the stable work item across `ask_user`, OAuth, Watchdog pauses and linked Runs. A paused peer is outstanding. A failed, exhausted or cancelled peer is terminal. Continue unaffected parallel work and cancel unstarted sequential dependents. Handle all exit paths, including queue exhaustion, removal and revocation.

#### Run and work item transitions

Freeze each peer outcome on settlement. Mark the successor with an explicit peer-continuation kind, `resumed_from_run`, barrier ID and `resume_payload` keyed by interrupt ID. Preserve its outer stage, including nested `agent_handoff` ownership. Apply each row atomically. Direct callers without an outer item skip that column.

| Event | `runs.state` | Outer `task_work_items.status` and owner |
| --- | --- | --- |
| Publish suspension | R changes from `running` to `awaiting_children`, lease cleared | `running`, `run_id = R` |
| Last slot settles | R changes to `continued`, create C as `queued` | `queued`, `run_id = C` |
| First claim of C | C changes to `running` with a fresh lease | `running`, `run_id = C` |
| Cancel while parked | R changes to `cancelled` | `cancelled`, `run_id = R` |
| Cancel before claim | R stays `continued`, C changes to `cancelled` | `cancelled`, `run_id = C` |
| C parks again | Repeat suspension with C as R | Keep C as owner until transfer |
| Logical finish | Current segment becomes `completed` or `failed` | Same terminal status, current owner |

`continued` is a terminal segment with a successor link. Preserve its event, usage, trace and branch references across export, import and pruning. Exclude it from active and idle checks, latest-actor failure selection, user-visible completions, synthetic assistant replies and rerun candidates. Its public member inputs remain in history. Migrate state readers, indexes, status aggregation and cleanup together. Only logical finish can grade, publish a final answer, dispatch staged asynchronous effects or advance an outer stage. On cancellation settle dependent outer items and propagate a terminal result to any still-authorized parent.

#### Public input history across segments

Apply one public user-message rule to `model_history`, `_load_peer_public_updates` and `build_search_history_tool` (`search_history`). Keep the existing task, authorization, public scope, verification and `snapshot_msg_seq` checks. Preserve existing current-input, merged-input and stage-anchor rules for the rows actually submitted to that Run. Do not extend those exceptions to later answers merely because they share R or `origin_run_id`.

| Owning segment | Public member input within the reader's snapshot |
| --- | --- |
| `completed`, `failed`, `waiting`, `included` | Preserve existing visibility |
| `awaiting_children`, `continued` | Include the accepted input and its attachment manifest even for a different peer batch |
| `cancelled` | Include only a consumed input with `messages.consumed_by_run IS NOT NULL` from the executed segment |
| Unexecuted queued or cancelled item | Exclude the input and its files |

Remove the unconditional exclusion of cancelled Runs from the `model_history` source. Apply the exception only to eligible user rows. Never fabricate an assistant completion or expose a cancelled segment's unpublished tools or draft. Preserve the original message sequence, author, public text and authorized file references. Apply per-message visibility before pagination and before advancing any peer update cursor. For both fresh history and checkpoint updates, join files by task and `message_seq` and format the manifest for the receiving scope, including in `_peer_update_message`. Search matches public text and returns the bounded excerpt and stable reference to the same message with its authorized attachments. Keep bytes and extracted content out of search and automatic context.

Deduplicate by message sequence against caller inputs and already applied checkpoint updates. A consumed answer can appear in later public history without becoming another model input on resume. In the caller's own graph, use its recorded slot result for that answer and suppress duplicate insertion as a fresh user turn. Apply the snapshot to each message, including a later answer on an older segment. In `model_history` use `origin_run_id` plus segment order to preserve the caller's tool sequence. Keep each issuing model turn and its matched `tool_calls` together, order by the original call positions, and emit settled results once before the next model turn. Keep physical Run attribution and exclude superseded attempts and other Agents' private tool records. Preserve chronological public messages across origins.

In `Store.claim` reserve `(task, agent_id)` for its open barrier or live continuation. Block ordinary claims while parked or while a successor is queued or running. For the exact sealed successor bypass the older `prior_q.seq` exclusion for that Agent, even if an asynchronous handoff in the same epoch has lower sequence. Enforce one running owner, matching epoch, access, active caller, outer dependencies and, when linked, `wi.run_id = r.id AND wi.status = 'queued'`. Recheck under lock. Takeover requires an expired running lease with the same running item and remaining attempts. Share eligibility with status and routing. Keep ordinary FIFO order after the reservation ends. `Store._start` must not merge queued supplements or add a new `HumanMessage` on this resume.

Clone the saved branch and resume with `Command(resume=...)`. If removal has left a single Agent, provide an internal resume-only handler for the exact accepted call and interrupt pair. Consume its frozen outcome without target re-resolution or fresh dispatch. Keep the tool hidden and reject new calls until ordinary eligibility returns. The interrupted tool returns a tool message paired to the original call ID. The following example shows a partial failure.

```json
{
  "results": [
    {"agent_id":"a1","handle":"security-reviewer","run_id":"r5","status":"completed","answer":"Check the callback URL."},
    {"agent_id":"a2","handle":"perf-reviewer","run_id":"r6","status":"failed","error_code":"model_http_503"}
  ]
}
```

Return outcomes in request order. Missing Runs have no `run_id`. Use existing bounded tool-output handling. Mark shortened answers with `truncated: true` and a `message_seq` reference. Recheck visibility before assembling results. Resolve each answer by its saved terminal message reference and preserve the caller's history watermark. The returned answers are tool evidence. Unrelated later messages, partial drafts, raw traces, personal credentials and private files remain outside that evidence.

#### Logical origin, budget and effects

Keep the original version, primary and fallback binding, reasoning selection, rubric, initiating member, snapshot and hop depth for automatic continuation. Index `runs.origin_run_id` within task and Agent. Start a new origin for each independent prompt or peer item. Preserve it for linked answers, automatic segments, takeovers and safe reruns. Backfill existing links by following actual resume and rerun ancestry with cycle detection, never via a peer's `parent_run`. Preserve immediate links for traces. Replace the 16-link walks in `Store._start`, `Store.finish` and `pending_writes.py` with indexed origin lookups. Select accepted inputs only once. Collect unconsumed `wait=false` effects across the origin by original call identity and mark dispatched in the successful finish transaction. Suppress abandoned epochs.

Use a budget owner within the origin. Ordinary member-answer Runs and explicit safe reruns receive their existing fresh allowances. Automatic successors inherit their predecessor's budget owner. In `RunBudget.from_run` subtract the sum of immutable previous segments plus current segment debits, once each. Count actual model requests and input token debits by unique request record across attempts, including provider retries. Keep existing estimates for unsettled requests and replace them with reported usage at settlement. Keep usage on the physical Run. Keep attempt limits per Run. Record active intervals per lease from claim through suspension, release or finish. Persist monotonic elapsed deltas with fenced heartbeats and request or checkpoint progress. On crash retain only through the last confirmed progress of that lease. Never debit queue, parked or expired-lease gaps using `first_started_at`. A takeover starts another interval and reads the committed totals without reapplying a carried balance.

Reserve `sleep_seconds_reserved` atomically on the budget owner by original call ID, up to five seconds per call and 15 seconds total, including across takeover. Use that balance for tool discovery and enforcement. Resolve `completed_write_signatures`, pending or uncertain writes and `check_existing_write_across_rerun_chain` across the whole origin even after a budget reset. Reuse known receipts for the same call. Block ambiguous repeats and unsafe reruns. Keep other Agents and independent turns isolated.

### 4. Resolve dependency conflicts before committing

Under the task lock, check outstanding waits, same-Agent serialization and earlier-stage dependencies for cycles before accepting a new batch. Include all proposed edges in the check. A self-target uses the existing error. Reject an edge closing a longer cycle with `wait_cycle` and no partial work. Increment depth only for a peer dispatch. Keep the existing `max_hops` limit, including across nested waits. A return is a tool result and consumes no handoff hop. The caller's remaining model budget bounds repeated consultations.

#### Preemption and checkpoint retention

Before publishing suspension, build a durable cancellation branch from the **current** paused graph outside the SQL transaction, including on a first turn with no previous checkpoint. Do the same for a peer paused on a real question inside the chain. Reconstruct a quiescent checkpoint from the saved state and successful sibling writes. Keep private files, overlays, plans, accepted inputs, messages and completed tool outputs. Pair each unresolved call with one safe cancellation ToolMessage. Clear pending graph tasks, interrupt writes and scheduling state without executing a tool or model. Retain uncertain-write guards. Verify no unmatched tool calls or runnable nodes before publishing either reference. If preparation fails, fail safely through existing recovery without dispatch.

Stamp accepted inputs in `messages.consumed_by_run` once at park under the task lock. Keep those stamps on transfer and cancellation. `_lease_is_referenced` must protect both branches through suspension and queued recovery, then protect the selected branch and any live resume, retry or history reference until replaced. Prune only unreferenced branches. A new ordinary direction advances the epoch. In `_preempt_autonomous_handoffs` explicitly include queued automatic successors even with non-null `resume_payload` and direct callers. Exempt independent targeted answers and consent. Cancel obsolete pending work, invalidate affected controls and atomically switch the affected Agent's checkpoint to its cancellation branch. The next turn starts with the new prompt once, without graph resume or replay. Recheck epoch at park, finalization and first claim. If preemption wins before park, mark the still-owned segment and any outer item cancelled, retain consumed inputs and publish only the cleaned state. Already running work keeps existing lease and takeover rules, with no obsolete downstream dispatch.

#### Removal, access and rerun

- In `remove_thread_agent` cancel the removed peer's pending, queued or paused work in the roster transaction. Close linked queued and `waiting` Runs, affected nested barriers, queued answers, OAuth and Watchdog actions. Clear only the matching checkpoint interrupts using the cancellation branch. Record `cancelled` with `agent_not_in_thread`, skip pending sequential dependents with `dependency_failed` and invoke the finalizer immediately even for the last peer. Other parallel work survives. A currently running peer can settle under its lease, with access rechecked before publication and no new orphan wait. A removed caller loses its continuation. Suppress its descendants before settling its own item. Re-invitation never reopens a wait.
- In `reconcile_revoked_channel_waits` suppress all affected chains for the revoked initiating member **before** settling any consent failure, including mixed barriers and queued continuations. In one transaction invalidate the matching callbacks and checkpoint actions, cancel parked callers, queued successors, pending peer work and live outer items, and recompute status. Fence stale claims and callback delivery. Preserve independent authorized work. Reevaluate `task_is_idle` and promote the next authorized deferred Channel event exactly once when idle, including after any running owner drains.
- Permanently freeze a waited peer item and its batch outcome at settlement, even before caller delivery. In `Store.rerun` give an eligible failed peer a separate retry item and batch with its original lineage and safety checks. Never reset the frozen item or promote its `dependency_failed` siblings. Ordinary staged member retries retain their existing promotion rules. Caller synthesis may complete while a peer remains failed. Once work drains, `tasks.status` stays `failed` and `failed_agents` lists each latest unrecovered failure with its rerun eligibility. A successful detached retry clears that Agent's entry and leaves the thread `completed` when no failures or work remain. Historical results and the synthesis count stay unchanged.

### 5. Keep legacy execution separate from new configuration

The [configuration delta](specs/agent-configuration/spec.md) retires the selector. An empty `delegate_ids` array remains a no-op for existing clients. After authorization, reject nonempty lists with 422 `specialist_configuration_removed` and non-lists including null with 422 before any mutation. Distinguish omission from explicit null. Omit the field from UI writes and all definition responses, including `GET /api/agents`, `POST /api/agents` and `PUT /api/agents/{agent}`. Cover both `_format_agent` and the immediate `save_agent` response. Preserve `task` as a normal visible grant. Do not rebuild legacy specialists as roster peers because doing so would grant access to public thread history.

Treat exact pre-existing `task_delegate_versions(task, parent_agent, delegate)` rows as evidence of prior binding. Retain immutable version records and existing legacy execution paths for those rows. New assignments, Channel dispatch, router binding, invitation, version save and startup must stop creating or copying pins from `version_delegates`. Explicit legacy imports may restore verified recorded bindings. Never synthesize a pin from the latest definition. Audit model snapshots, fallback lookups, tool discovery, MCP and skill scopes, Watchdog, trace and usage queries for the same rule. In particular, remove the delegate lookup fallback to the latest version when a task pin is absent. A new binding to an old Agent version follows the new policy.

Remove `_pin_task_delegates` calls from both `src/agentos/channels.py` and `Store.enqueue_channel_run`. In `Store.thread` keep ordinary authorized MCP grants. Build the specialist portion of `mcp_servers` from exact task, bound parent, delegate and pinned version joins to `task_delegate_versions`. Remove the `version_delegates` left join and latest-version fallback. Apply the same boundary to the sidebar and consent controls.

Use the existing Deep Agents helper and its inherited permissions. Keep `mention_agent` main-only and separate from `task`. Thread Agent selection and invitation stay unchanged. Update [discovery](specs/agent-context/spec.md), both language catalogs, editor redraw, request serialization and [wait indicators](specs/interface-localization/spec.md) together.

### 6. Keep the evidence useful across restarts

Link caller Run and original model/tool call to peer work items, terminal Run IDs and continuation in the execution log and authorized traces. Record one logical coordination receipt under the issuing call, with status and references only. Link continuation usage to its own actual calls. The UI displays progress and actionable questions separately. Ordinary members without thread access receive no wait data through detail, tracing or live events.

## Risks / Trade-offs

- A successful graph checkpoint and a failed queue commit could strand a caller. Test each boundary under Worker loss and recover only committed wait state. Retain referenced branches until settled.
- A worker may restart after the last result but before delivery. Uniqueness and an immutable result reference make recovery idempotent. Physical provider calls can still fail independently.
- Real member questions may remain open indefinitely under existing policy. Show the responsible peer and allow a newer direction to preempt the chain. Do not add a hidden timer or spend the caller's active budget while parked.
- A model can request peer input on a sensitive thread. Reuse explicit membership and access checks. Results are visible thread answers. Migration must never expand membership implicitly.

## Migration Plan

1. Recheck `add-multi-agent-threads` against its accepted specs. Test fresh bootstrap, upgrade and import in disposable `agentos_test` schemas. Add durable wait records and indexes without dropping legacy rows.
2. Drain old Workers before enabling waited calls or removing specialist writes. Deploy matching API, Worker and static assets. Run the [casebook](testcases.md) against the isolated upgrade and new-install fixtures.
3. To roll back, stop accepting new waits, let the compatible Worker finish or safely cancel outstanding calls and verify no parked or queued continuation remains. Preserve pinned records and history. Older code can recreate specialists from historical versions, so keep the binding guard in place or roll back to a compatible build before accepting new tasks.
