# Spec Delta

## MODIFIED Requirements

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
