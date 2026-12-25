# peer-result-waits Specification

## Purpose

A thread Agent can consult one or more peers, receive their outcomes in the original tool call and continue working without a member having to prompt it again.

## Requirements

### Requirement: Choose whether to wait for a handoff

`mention_agent` SHALL accept an optional boolean `wait`, independent of `mode` (`sequential` by default or `parallel`). Omission and `false` SHALL preserve dispatch after successful caller completion. With `true` the caller SHALL yield at that call, let peers work and receive one result before its next model turn. Only explicit tool calls can dispatch peers.

#### Scenario: Preserve existing handoffs in both modes

- **WHEN** Architect uses sequential mode without `wait` or parallel mode with `wait=false`, and also writes a peer handle in prose
- **THEN** the tool acknowledges staging. Only the requested peers start after Architect completes successfully, in the selected mode. The prose starts no work and peer completion triggers no automatic continuation.

#### Scenario: Consult two peers in parallel and continue using tools

- **WHEN** Architect requests Security and Perf with `wait=true` and `mode="parallel"` and Perf finishes first
- **THEN** both peers are eligible together on the same input snapshot. Architect issues no further model request until both finish. Each peer publishes its own attributed reply. Architect then receives the two results, can edit its proposal or consult another peer and issues its final reply without a new member message.

#### Scenario: Consult peers in order

- **WHEN** Architect requests Security then Perf with `wait=true` and omits `mode`
- **THEN** Perf starts only after Security succeeds and can see Security's published answer. Architect resumes after Perf finishes. A human question from Security holds both later steps until answered.

#### Scenario: Reject invalid waits without dispatch

- **WHEN** a call supplies `wait="false"`, `null`, a missing or blank prompt, an empty list, more than ten handles, the caller itself or a mixture of valid and inactive targets
- **THEN** the caller receives a recoverable validation error. No peer starts and no wait remains. A valid list that repeats a peer by handle or ID dispatches that peer once at its first position.

### Requirement: Return attributed outcomes for the requested work

A waiting call SHALL receive one `results` array in resolved request order. Each entry identifies the peer by stable `agent_id` and `handle`, includes `status` and the terminal `run_id` if one exists, and supplies the published `answer` on success or a safe `error_code` otherwise. Correlation MUST follow the requested work across pauses and exclude unrelated replies, private data and raw tool output.

#### Scenario: Match results to calls and preserve the caller's view

- **WHEN** an unrelated reply, a private file marker and a progress update exist alongside the requested replies, and a peer resumes with a new Run ID
- **THEN** only the final answers of the requested work reach the original tool call. Its caller retains the original history boundary, private files and plan. Large results identify truncation and retain a visible message reference. No hidden instructions, private files, credentials or internal traces enter the result.

#### Scenario: Return mixed outcomes without inventing success

- **WHEN** one parallel peer succeeds and another fails after its allowed retries
- **THEN** the caller receives `completed` with the real answer and `failed` with the error code. A failed draft cannot become an answer. Rerunning the failed peer later does not reopen an already delivered call.

#### Scenario: Stop the remainder of a failed sequential request

- **WHEN** the first sequential peer fails or becomes unavailable before starting
- **THEN** the first entry reports `failed` or `cancelled`, subsequent dependent entries report `cancelled` with `dependency_failed` and no invented Run IDs, and the caller can explain or retry the incomplete work.

#### Scenario: Retry a failed peer without reopening a sealed batch

- **WHEN** a sequential peer exhausts retries, the caller explains the failure and a member reruns the failed peer
- **THEN** once the caller finishes and the queue drains, the thread is `failed` and `failed_agents` identifies the unrecovered peer and its retry eligibility. An eligible retry has independent work. Its success clears that failure and returns an otherwise idle, healthy thread to `completed`. Even a retry before delivery cannot alter the original result, start skipped dependents or trigger another synthesis.

### Requirement: Suspend and resume without occupying a Worker

A waiting caller SHALL release its Worker, retain its version, model binding, checkpoint and budget, and resume once all peer and member outcomes match their interrupt IDs. Waiting MUST NOT complete the enclosing stage, create a member question, consume calls or active time while parked, or block other eligible Agents.

#### Scenario: Complete with one Worker and preserve stage barriers

- **WHEN** a single Worker processes an Architect step that waits on two peers before a later synthesis stage
- **THEN** that Worker can serve both peers one at a time. An unrelated thread can make progress. The next stage stays blocked until Architect itself completes. Architect continues with its remaining limits even if an administrator changes its configuration while it waits.

#### Scenario: Answer only the peer that needs human input

- **WHEN** Security pauses for `ask_user`, Watchdog guidance or personal MCP authorization after Perf has completed, and a Worker restarts
- **THEN** only Security has an actionable wait. The appropriate answer or consent resumes that peer. Architect stays parked until Security terminates and Perf's completed calls are not repeated. Concurrent real questions retain their own identities.

#### Scenario: Join member answers and peer results on one checkpoint

- **WHEN** Architect issues a real question and two waiting calls in the same turn, and the member answers before the peers finish or after both finish
- **THEN** only the real question is actionable. Its accepted answer survives restart without starting a competing Run. The last required outcome releases exactly one continuation with all three results paired to their calls. Completed siblings stay complete. The same rule applies to rename confirmation and personal authorization. Stale, duplicate or wrong-user responses cannot fill another slot or cause another resume.

#### Scenario: Accept a mixed answer and its attachments exactly once

- **WHEN** a member answers a mixed question with a staged upload, retries the same request after restart and then reuses its request ID for changed text, different attachments or another operation
- **THEN** the accepted answer appears once under that member with its files attached to the parked Run. Its interrupt receives the answer and authorized manifest once. An identical authorized retry returns HTTP 200. A conflicting reuse returns HTTP 409 `request_conflict` across reply, rename and rerun paths in either direction. No duplicate message, binding, title change, consent decision or Run is created.

#### Scenario: Resume ahead of a queued handoff to the same Agent

- **WHEN** a separate peer queues an asynchronous handoff to Architect in the same member turn before Architect's own continuation becomes ready
- **THEN** the handoff waits while Architect is parked. The continuation claims the original outer item first, without consuming the handoff prompt. The queued handoff runs once after Architect finishes. Neither the parked segment nor its transfer advances the next stage.

#### Scenario: Carry active limits and effects across long continuation chains

- **WHEN** a caller stages an asynchronous request, sleeps and writes before more than sixteen successive consultations, including a continuation takeover
- **THEN** only the caller's confirmed active intervals, requests and tokens debit its remaining allowance, once per actual use. The 15-second sleep allowance and completed write guards span automatic continuations. Parked and lease recovery gaps are free. Successful logical finish dispatches the original staged request exactly once. An uncertain write still blocks unsafe replay.

#### Scenario: Recover dispatch and continuation once

- **WHEN** a Worker fails before or after persisting a wait, two Workers finish the last peers concurrently, a continuation is reclaimed after lease expiry, or a continuation carrying member answers and/or peer results fails once or twice (either at the barrier checkpoint or on a later model turn) and is rerun or cancelled
- **THEN** each accepted call has one logical batch, at most one work item per distinct target and one delivered result. Stale attempts cannot publish, completed effects are retained, ancestor member answers and cancellation checkpoints resolve cleanly across multi-hop continuation reruns without `404`, barrier successor tracking follows each rerun continuation so frozen peer results are delivered without re-dispatching peers, and uncertain external writes remain subject to the existing rerun prohibition.

### Requirement: Respect authority, dependencies and member intervention

The system SHALL authorize only active peers in the same thread, preserve the initiating member's identity and each peer's pinned permissions, reject circular waits and enforce the existing hop limit. Withdrawal of access or newer member direction MUST prevent obsolete work from starting or resuming. A stopped wait MUST release the caller for later turns.

#### Scenario: Reject circular waits and enforce hop limits

- **WHEN** A waits for B and B tries to wait for A directly or through C, two concurrent calls would create a cycle, or a peer at the hop limit requests another wait
- **THEN** the call closing the cycle fails recoverably with `wait_cycle`, or the excessive hop fails with `hop_limit_reached`. No partial batch starts. A valid nested wait returns from the innermost peer outward without requiring a handoff back.

#### Scenario: Preserve the initiating member and enforce revocation

- **WHEN** Alice initiates a peer request requiring personal authorization, Bob is also a thread member, and Alice later loses Channel access while a peer is paused
- **THEN** Bob's credentials cannot satisfy Alice's consent. Revocation closes the affected wait and prevents further dispatch or result delivery under Alice. Unauthorized viewers cannot read wait details or evidence. Independent authorized work remains intact. Revocation closes affected parked and queued work before any continuation can be created or claimed. Once the thread is idle the next authorized deferred Channel event can start exactly once.

#### Scenario: Handle removal and member preemption

- **WHEN** a requested peer leaves before claim
- **THEN** its entry becomes `cancelled` with `agent_not_in_thread` and unaffected parallel peers can finish. Reinviting the peer does not restart cancelled work.
- **WHEN** the caller is removed or a new ordinary member turn supersedes the pending chain, including after results are ready but before continuation starts
- **THEN** pending work and automatic continuation are cancelled. Already claimed work follows existing lease rules without launching obsolete follow-ups. Targeted answers to open questions do not count as new directions.

#### Scenario: Remove the last outstanding or paused peer

- **WHEN** a member removes the sole remaining peer before claim or while it awaits a question, Watchdog decision or consent
- **THEN** the removal settles the peer immediately as `cancelled` with `agent_not_in_thread`, invalidates its open controls and skips its sequential dependents. No later Worker finish or callback is needed. The caller receives the accepted call's result once even with a one-Agent roster. New coordination stays unavailable.

#### Scenario: Preserve completed first-turn work on preemption

- **WHEN** a caller writes a private file in its first turn, waits and is superseded by a new ordinary prompt while parked or queued for automatic resume
- **THEN** the next turn can read the file. Only the new prompt is processed. The original input stays consumed, completed effects remain recorded and no stale interrupt, unmatched tool call, obsolete synthesis or duplicate write reaches the new turn.

### Requirement: Keep wait evidence attributable and bounded

Authorized viewers SHALL be able to follow a request from the caller's tool call to peer Runs and the caller's continuation. Each execution retains its own model calls, tool receipts, reported usage and trace. The waiting caller MUST NOT charge peer usage, count a second tool call on resume or expose peer internals in status or receipt metadata.

#### Scenario: Inspect a recovered wait and its costs

- **WHEN** a member reopens a thread after a parallel request with one peer restart and inspects the execution log, tool evidence, trace and usage
- **THEN** the member can identify the caller, mode, peers, outcomes and continuation. Each measured call contributes once to totals. Wait metadata contains safe references and statuses. Full result text stays out of the coordination receipt.

### Requirement: Release project access on suspension and revalidate on resume

Suspending for a peer, member or consent SHALL persist the wait and release exclusive foreground access and the Worker. A shared service may continue for one bounded handoff window. Resumption MUST recheck the pinned assignment, current grants, Run lease, generation and relevant project revisions. Parked time MUST NOT consume active budgets.

#### Scenario: Test a live service with one Worker
- **WHEN** a developer starts a local service and waits for an assigned tester using `mention_agent(wait=true)` on a single Worker
- **THEN** the tester can acquire the same project, check the service and release ownership. The developer resumes once with an attributed result and a fresh view of any changed files.

#### Scenario: Resume after expiry or revocation
- **WHEN** a caller waits for a member or consent across expiry, or loses project access while parked
- **THEN** a permitted caller is told to re-establish dependencies and services on the new generation. A revoked caller cannot reconnect. Neither result restores an old lease, impersonates consent or repeats a pending write.

#### Scenario: Revoke a Channel initiator during work or handoff
- **WHEN** a mapped initiating member without independent access loses effective Channel thread access during a command or a parked handoff
- **THEN** the next authorization check fences the affected operation, stops renewal and retires the affected instance. No late result is delivered. Waits cancel with `channel_access_revoked`. Unresolved effects remain quarantined and restoring the mapping never replays them.
