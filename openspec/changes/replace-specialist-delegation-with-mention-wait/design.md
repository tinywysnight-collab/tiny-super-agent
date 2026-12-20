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
3. Set the caller Run to `awaiting_children`, clear its lease, keep its enclosing work item nonterminal and queue the first eligible stage in that transaction. A peer batch is a separate batch so a parked caller's own outer stage cannot block its peers. Preserve the caller's previous published checkpoint for cancellation. Never write a synthetic member message, question, completed reply or final rubric grade for the suspension.
4. Release the execution slot and stop renewing the parked Run's lease. The Worker's own heartbeat continues. Keep the caller's place in per-Agent serialization. Other eligible Agents and threads proceed. Surface pending human actions even when the aggregate state includes an `awaiting_children` Run. Derive the UI status from outstanding work and the interruption type.

Follow `docs/DATABASE.md` for top-down locking, sorted keys, short transactions and bounded retries. Lock the task first when it is the highest parent involved, then affected Runs in key order, messages and leaf records. Index batch, caller, continuation and foreign keys. Recheck wall-clock lease ownership after locking and before commit. Keep graph execution, HTTP and model work outside DB transactions. Keep blocking pool operations off the event loop and use the existing `FOR UPDATE SKIP LOCKED` queue.

### 3. Return correlated results through a linked continuation

A peer has its own Run, version, model, usage and trace. Keep the requesting member's identity for personal tools. Parallel peers share the request snapshot. Sequential peers also see the successful prior stage replies. Follow the stable work item across `ask_user`, OAuth, Watchdog pauses and linked Runs. A paused peer is outstanding. A failed, exhausted or cancelled peer is terminal. Continue unaffected parallel work and cancel unstarted sequential dependents. Handle all exit paths, including queue exhaustion, removal and revocation.

When the last required outcome commits, lock and finalize the wait once. Freeze the result references and enqueue one system continuation using `resumed_from_run` and the recorded interrupt map. Close the parked segment as internally continued in the same transaction so it cannot block its own successor. Transfer the live outer work item to the continuation. Avoid the ordinary successful-finish path until the logical caller actually finishes. Queued continuations take priority over later turns for this Agent. Claim checks still apply to epoch and access even though ordinary `resume_payload` requests are exempt from some handoff checks.

Clone the saved branch and resume with `Command(resume=...)`. The interrupted tool returns a tool message paired to the original call ID. The following example shows a partial failure.

```json
{
  "results": [
    {"agent_id":"a1","handle":"security-reviewer","run_id":"r5","status":"completed","answer":"Check the callback URL."},
    {"agent_id":"a2","handle":"perf-reviewer","run_id":"r6","status":"failed","error_code":"model_http_503"}
  ]
}
```

Return outcomes in request order. Missing Runs have no `run_id`. Use existing bounded tool-output handling. Mark shortened answers with `truncated: true` and a `message_seq` reference. Recheck visibility before assembling results. Resolve each answer by its saved terminal message reference and preserve the caller's history watermark. The returned answers are tool evidence. Unrelated later messages, partial drafts, raw traces, personal credentials and private files remain outside that evidence.

Keep the original version, primary and fallback binding, reasoning selection, rubric, initiating member, snapshot, hop depth and remaining active-time, model and token allowances. Persist consumed limits at suspension. Carry that debit into automatic continuations without copying prior usage rows. Real member answers retain normal per-turn model resolution for the answering Agent. Each physical Run retains its own claim limit and trace. Explicit safe reruns use their standard fresh budget and reuse settled results. Waiting never authorizes replay of an uncertain write.

### 4. Resolve dependency conflicts before committing

Under the task lock, check outstanding waits, same-Agent serialization and earlier-stage dependencies for cycles before accepting a new batch. Include all proposed edges in the check. A self-target uses the existing error. Reject an edge closing a longer cycle with `wait_cycle` and no partial work. Increment depth only for a peer dispatch. Keep the existing `max_hops` limit, including across nested waits. A return is a tool result and consumes no handoff hop. The caller's remaining model budget bounds repeated consultations.

A new member direction invalidates the old epoch. Cancel pending peers and any unclaimed automatic continuation, detach its interrupts and release the parked caller without publishing stale synthesis. Preserve the last safe checkpoint and settled effects. Already executing peers retain existing lease and takeover semantics. Targeted replies, consent and unrelated existing human waits keep their identities. If a peer is removed before starting, settle it as cancelled. If work is already claimed, retain existing completion rules and recheck access before delivery. If the caller is removed or the initiating member loses access, suppress continuation and clear dependent waits, including orphaned consent. Unrelated authorized work survives. A later re-invitation or rerun cannot reopen a closed wait.

### 5. Keep legacy execution separate from new configuration

The [configuration delta](specs/agent-configuration/spec.md) retires the selector. An empty `delegate_ids` array remains a no-op for existing clients. Reject nonempty lists before version creation. Omit the field from definition reads and writes in the UI. Preserve `task` as a normal visible grant. Do not rebuild legacy specialists as roster peers because doing so would grant access to public thread history.

Treat exact pre-existing `task_delegate_versions(task, parent_agent, delegate)` rows as evidence of prior binding. Retain immutable version records and existing legacy execution paths for those rows. New assignments, Channel dispatch, router binding, invitation, version save and startup must stop creating or copying pins from `version_delegates`. Explicit legacy imports may restore verified recorded bindings. Never synthesize a pin from the latest definition. Audit model snapshots, fallback lookups, tool discovery, MCP and skill scopes, Watchdog, trace and usage queries for the same rule. In particular, remove the delegate lookup fallback to the latest version when a task pin is absent. A new binding to an old Agent version follows the new policy.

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
