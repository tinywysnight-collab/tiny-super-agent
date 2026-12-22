# multi-agent-threads Specification Delta

## ADDED Requirements

### Requirement: Route unmentioned prompts and plan coordinated @mention stages

Answers SHALL resume only the asking `(task, agent_id)`. Unmentioned prompts SHALL route across active `task_agents`, re-queuing busy targets. Multi-`@mention` turns SHALL snapshot target connections, persist one `stage_plan` Run evaluating recent thread context and `can_mention_peers`, allow subset stages when a peer-mention-capable lead will consult the remaining mentioned peers, fall back to a single parallel stage on planner errors, and gate Stage `k + 1` on Stage-`k` completion.

#### Scenario: Route an unmentioned follow-up within the thread roster

- **WHEN** a thread has multiple active `task_agents` and members send two concurrent unmentioned prompts (both selected for `@architect` by Router) while an explicit `@architect` Run is already running or waiting, alongside a roster removal
- **THEN** each `thread_turn` Run evaluates only active media-eligible `task_agents` for its own message and records its routing call once without overwriting `tasks.agent_id`; when `bind_route` selects busy/waiting `@architect`, it persists the Agent binding, deletes `pending_routes`, and re-queues the Run so at most one `@architect` graph executes at a time and later runs load `@architect`'s updated checkpoint in FIFO order.

#### Scenario: Execute independent multi-Agent mentions concurrently on a shared snapshot

- **WHEN** a member submits `"@security-reviewer @perf-reviewer Independently audit this endpoint"` (and retries the identical `request_id` concurrently, then retries the same `request_id` with reversed mention order) with multiple Workers available
- **THEN** identical retries return the single `stage_plan` anchor Run, message, and attachment binding idempotently while altered mention order returns HTTP 409 (`request_conflict`); once leased structured stage planning emits `[["security", "perf"]]`, derived Runs (`request_id = "work:<id>"`) claim concurrently across strictly earlier-stage barriers without blocking same-stage peers or exposing same-stage peer replies mid-run.

#### Scenario: Delegate peer consultation to a lead Agent without duplicate stage execution

- **WHEN** a member submits `"@architect Draft a plan in /shared/plan.md, ask @security-reviewer and @perf-reviewer to review it, and summarize the final design"` where `@architect` has `collaboration` (`can_mention_peers = true`), versus an otherwise identical submission to a lead Agent whose `collaboration` capability group is disabled (`can_mention_peers = false`)
- **THEN** for the peer-mention-capable `@architect`, structured stage planning emits `[["architect"]]` and marks the unscheduled planning items `cancelled` (`delegated_to_lead`) so `@security-reviewer` and `@perf-reviewer` execute once inside `@architect`'s `mention_agent(wait=true)` consultation without a duplicate Stage-1 dispatch after `@architect` finishes; whereas when the lead has `can_mention_peers = false`, planning schedules ordered stages covering the dependent peers so no mentioned target is stranded.

#### Scenario: Execute dependent or fan-out-then-synthesize mentions in ordered stages

- **WHEN** a member submits `"@security-reviewer @perf-reviewer Audit risks first, then @stage-synth synthesize a final design"` where `@perf-reviewer` pauses on `ask_user` after `@security-reviewer` completes, and an administrator switches `@stage-synth`'s model connection from v1 to v2 before Stage 0 finishes
- **THEN** zero Stage-1 Runs exist while `@perf-reviewer` is running or waiting; after `@perf-reviewer` is answered and completes, `Store.finish` materializes Stage-1 `@stage-synth` exactly once with a `snapshot_msg_seq` capturing both Stage-0 replies and using `@stage-synth`'s acceptance-bound v1 connection, while a subsequent new message uses v2.

#### Scenario: Fall back to a parallel stage on planner error and stop downstream stages on peer failure

- **WHEN** a Worker crashes mid-`stage_plan` or Router stage planning exhausts retries/fallback or returns an invalid target set—or in a two-stage plan one Stage-0 peer fails while a higher-`seq` Stage-0 peer succeeds
- **THEN** lease recovery reclaims an interrupted `stage_plan` without duplicating messages or attachments, planner errors or invalid stage sets fall back deterministically to a single parallel stage `[ordered_agents]` rather than serializing independent peers, and any Stage-0 failure in a multi-stage plan keeps zero Stage-1 Runs materialized and marks dependent downstream items `cancelled` (`dependency_failed`).

## MODIFIED Requirements

### Requirement: Coordinate bounded Agent-to-Agent handoffs with human preemption

In threads with two or more active Agents, a main Agent granted the `collaboration` capability group SHALL receive a structured `mention_agent` tool (`handles`, `prompt`, optional `mode`, optional `wait`). Raw `@handle` prose MUST NOT trigger runs. Autonomous chains SHALL inherit `initiating_user`, stop at `max_hops` (default `3`), and yield to `tasks.human_turn_epoch` preemption across both staged handoffs and already-materialized `queued` Runs.

#### Scenario: Hand off or debate across peers using mention_agent without prose false triggers

- **WHEN** `@architect` (granted `collaboration`) outputs prose citing `"Agreed with @zero-tool-critic"` and calls `mention_agent(handles=["security-reviewer"], prompt="Verify repo policy")`, while `@zero-tool-critic` has `collaboration` disabled, and `@security-reviewer` runs an authenticated personal MCP check and hands back to `@architect`
- **THEN** `@zero-tool-critic` does not receive `mention_agent`, the prose `@zero-tool-critic` text triggers zero runs, `@security-reviewer` queues at `hop_index = 1` upon `@architect` completion, `@architect` runs at `hop_index = 2`, and every autonomous hop enforces the human `initiating_user`'s personal MCP credential scope rather than any other thread member's credentials.

#### Scenario: Enforce max_hops, reject invalid targets, and preempt pending hops on human input

- **WHEN** an Agent calls `mention_agent` at `hop_index = 3` (`max_hops = 3`) or targets itself or an inactive handle, an unpreempted `running` autonomous hop loses its Worker lease, or a human posts a new thread message while (a) an in-flight parent called `mention_agent` before `Store.finish`, (b) `hop 1` is already materialized as an unclaimed `queued` Run, or (c) `hop 1` is already `running` (`work_item.status = 'running'`) and then its Worker lease expires while a sequential sibling is `pending`
- **THEN** self/inactive handles fail recoverably (`self_mention_not_allowed` / `agent_not_in_thread`), `hop_index = 3` returns `hop_limit_reached` with a localized notice, first-time `queued` autonomous claims require matching `human_turn_epoch` and `work_item.status = 'queued'` (so Window A/B items and unclaimed Runs cancel with zero model/tool calls), and expired-lease takeover checks `r.state = 'running'`, `r.lease_until < now`, and `work_item.run_id = r.id` (`work_item.status = 'running'`) so both unpreempted and Window-C running hops reclaim the same Run ID with a fresh lease under the three-attempt limit and finish once (with Window C suppressing any further downstream hops).

## REMOVED Requirements

### Requirement: Route unmentioned prompts and plan serial or parallel @mention stages

**Reason**: Replaced by `Route unmentioned prompts and plan coordinated @mention stages`, which permits lead-orchestrated subset stages alongside `mention_agent(wait=true)` and falls back to parallel execution rather than serial execution on planner failure.
**Migration**: Multi-`@mention` requests continue using the existing thread message endpoints; `stage_plan` automatically delegates peer consultations to `collaboration`-enabled lead Agents without duplicate Stage-1 runs.
