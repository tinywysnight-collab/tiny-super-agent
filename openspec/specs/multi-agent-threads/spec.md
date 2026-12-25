# multi-agent-threads Specification

## Purpose

Allow workspace members to assemble multiple specialized Agents inside one shared conversation thread, coordinate sequential or parallel `@mention` turns and bounded Agent-to-Agent handoffs, and collaborate over a PostgreSQL-backed `/shared/` workspace while isolating each Agent's checkpoint, tool grants, and personal credential boundaries.

## Requirements

### Requirement: Manage participating Agents and pinned versions in a thread

Authorized thread members SHALL select one or more Agents at creation (deferring enrollment on unassigned auto-routed tasks until binding) and invite or remove Agents in existing threads (`task_agents`). Joining pins the Agent's version and a collision-proof `@handle` (`role_in_task = 'peer'`, reserving `'lead'` and `'teammate'`). Offset-bound `mention_tokens` (`[start, end)`) resolve by Agent ID ahead of unbound non-code `@text`.

#### Scenario: Start a multi-Agent thread or upgrade an existing single-Agent thread

- **WHEN** a member starts a task selecting multiple Agents (or submits mixed manual and menu-selected same-name `@Reviewer` spans `[start, end)` across a rename swap alongside a fenced-code `@mention`, or invites colliding-prefix and `All` Agents into one thread), retries a failed initial `task_assign` route after an Agent rename/upgrade, or invites a second Agent into a 1-Agent thread
- **THEN** offset-bound spans resolve strictly to their selected Agent IDs at their exact positions while unbound non-code spans resolve to current names in left-to-right order, colliding/reserved names receive distinct non-reserved `@handle`s, failed `task_assign` retries reuse the original candidate version snapshot and prompt without enrolling placeholders, and 1-Agent threads bind no extra coordination tools.

#### Scenario: Preserve pinned versions, handles, and history across Agent edits or removal

- **WHEN** an administrator publishes a new version of an invited Agent and renames it, and a thread member removes another Agent from the thread before re-inviting it (or attempts to remove the final remaining active Agent)
- **THEN** the edited Agent keeps its pinned version and stable `@handle` while displaying its updated name, removal blocks new mentions or handoffs without deleting prior messages, receipts, or `(task, agent_id)` checkpoints, re-inviting restores its original `@handle` and pinned version, and removing the last active Agent is rejected.

#### Scenario: Enforce thread access on roster mutations

- **WHEN** an uninvited member, an uninvited workspace administrator on a private ordinary thread, or a member without active `AGENTOS_CHANNEL_MAP` access on a Channel thread attempts to list, invite, or remove thread Agents
- **THEN** the API rejects the request with HTTP 404 or 403 without disclosing or mutating the thread roster, while any authorized thread member can invite an existing same-workspace Agent into the thread without gaining administrator permission to edit Agent definitions.

### Requirement: Isolate per-Agent checkpoints and synchronize speaker-attributed public context

Each participating Agent SHALL run on an isolated `(task, agent_id)` checkpoint namespace under its pinned tools, skills, private `/` `StateBackend`, and `RunBudget`. Prompt injection, `search_history`, and interrupt/rerun resumptions SHALL enforce the Run's submission-stamped `snapshot_msg_seq` while excluding unexecuted queued user prompts from earlier snapshots.

#### Scenario: Keep private scratchpads, tool grants, and prompt-cache prefixes isolated across peers

- **WHEN** Agent A writes private `/draft.txt`, fast Stage-0 peer B publishes a marker while slow Stage-0 peer C pauses on `ask_user`, resumes after B completes, and runs paginated `search_history` across a Worker restart—or two authors queue back-to-back prompts for Agent A while Workers are paused
- **THEN** peers cannot read `/draft.txt` or ungranted tools, C's resumed Stage-0 Run preserves its Stage-0 `snapshot_msg_seq` and sees zero B markers until a new turn after Stage 0, Agent A's first claimed Run does not prematurely inject the second queued prompt (delivering each prompt once in its own turn without rewriting cached prefixes), and peer completions never skip A's unmerged supplements.

#### Scenario: Handle independent ask_user or MCP OAuth pauses across peers in the same thread

- **WHEN** Agent A pauses on personal MCP OAuth while Agent B stays `running` (`tasks.status = 'running'`), callbacks arrive with an expired `state` vs. an invalidated server verifier, or on a Channel thread an admin deletes the MCP server (`mcp_waits.invalidated = TRUE`) before a waiting member loses `AGENTOS_CHANNEL_MAP` access and a Worker restarts alongside an authorized peer's wait and a deferred Channel mention
- **THEN** the initiating member can authorize Agent A while `tasks.status` is `running`, expired `state` returns HTTP 404 while invalidated server consent returns HTTP 409, and Channel revocation clears the revoked member's orphaned `(task, agent_id)` checkpoint interrupt (even when already `invalidated = TRUE`) without touching the authorized peer's wait or other Agents' checkpoints, promoting the deferred Channel mention once after the remaining wait finishes.

### Requirement: Coordinate bounded Agent-to-Agent handoffs with human preemption

In threads with two or more active Agents, a main Agent granted the `collaboration` capability group SHALL receive a structured `mention_agent` tool (`handles`, `prompt`, optional `mode`, optional `wait`). Raw `@handle` prose MUST NOT trigger runs. Autonomous chains SHALL inherit `initiating_user`, stop at `max_hops` (default `3`), and yield to `tasks.human_turn_epoch` preemption across both staged handoffs and already-materialized `queued` Runs.

#### Scenario: Hand off or debate across peers using mention_agent without prose false triggers

- **WHEN** `@architect` (granted `collaboration`) outputs prose citing `"Agreed with @zero-tool-critic"` and calls `mention_agent(handles=["security-reviewer"], prompt="Verify repo policy")`, while `@zero-tool-critic` has `collaboration` disabled, and `@security-reviewer` runs an authenticated personal MCP check and hands back to `@architect`
- **THEN** `@zero-tool-critic` does not receive `mention_agent`, the prose `@zero-tool-critic` text triggers zero runs, `@security-reviewer` queues at `hop_index = 1` upon `@architect` completion, `@architect` runs at `hop_index = 2`, and every autonomous hop enforces the human `initiating_user`'s personal MCP credential scope rather than any other thread member's credentials.

#### Scenario: Enforce max_hops, reject invalid targets, and preempt pending hops on human input

- **WHEN** an Agent calls `mention_agent` at `hop_index = 3` (`max_hops = 3`) or targets itself or an inactive handle, an unpreempted `running` autonomous hop loses its Worker lease, or a human posts a new thread message while (a) an in-flight parent called `mention_agent` before `Store.finish`, (b) `hop 1` is already materialized as an unclaimed `queued` Run, or (c) `hop 1` is already `running` (`work_item.status = 'running'`) and then its Worker lease expires while a sequential sibling is `pending`
- **THEN** self/inactive handles fail recoverably (`self_mention_not_allowed` / `agent_not_in_thread`), `hop_index = 3` returns `hop_limit_reached` with a localized notice, first-time `queued` autonomous claims require matching `human_turn_epoch` and `work_item.status = 'queued'` (so Window A/B items and unclaimed Runs cancel with zero model/tool calls), and expired-lease takeover checks `r.state = 'running'`, `r.lease_until < now`, and `work_item.run_id = r.id` (`work_item.status = 'running'`) so both unpreempted and Window-C running hops reclaim the same Run ID with a fresh lease under the three-attempt limit and finish once (with Window C suppressing any further downstream hops).

### Requirement: Share thread deliverables through a lease-fenced /shared/ workspace

Every thread SHALL mount a collision-free shared virtual directory (`/shared/` or `/agentos-shared-<suffix>/` on legacy collision) via `CompositeBackend` and `StoreBackend` over a single-transaction PostgreSQL adapter (`<= 5 MiB`/file, `<= 20 MiB`/thread), needing no shared host or Kubernetes disk. Mutations SHALL atomically enforce Run lease validity, tombstone-safe revision CAS, `tool_effects` replay idempotency, and all-or-nothing mixed `apply_patch`.

#### Scenario: Author in /shared/ with one Agent, review with another, and export to the thread

- **WHEN** Architect writes `/shared/api-contract.md`, read-only Security Reviewer reads `/shared/api-contract.md` across a separate Worker directory and attempts `write_file` on `/shared/tamper.md`, Perf Reviewer updates `/shared/api-contract.md` via `apply_patch`, and in a follow-up turn Architect calls `export_file("/shared/api-contract.md")` before editing it again (plus an upgraded thread already holding a private `/shared/legacy.txt` file)
- **THEN** Security Reviewer reads `/shared/api-contract.md` while `/shared/tamper.md` is denied, Perf Reviewer's patch commits atomically, `export_file` delivers an immutable thread snapshot unaffected by Architect's later edit, other threads see an empty `/shared/`, and the upgraded legacy thread mounts `/agentos-shared-<suffix>/` without shadowing private `/shared/legacy.txt`.

#### Scenario: Prevent concurrent clobbering, quota overflow, and expired-lease writes in /shared/

- **WHEN** two parallel Agents concurrently edit `/shared/report.md` (or delete and recreate it, or write distinct `/shared/a.md` and `/shared/b.md` files whose combined size crosses `20 MiB`, or write a `> 5 MiB` single file), an Agent submits a mixed private + `/shared/` `apply_patch` where one `/shared/` hunk conflicts, a Worker crashes after committing a `/shared/` patch before checkpointing its `ToolMessage`, or an expired-lease Worker attempts a `/shared/` write
- **THEN** single-transaction `tasks`/`runs` lock fencing rejects `> 5 MiB` files, combined `> 20 MiB` two-file quota races, expired-lease writes, and delete-recreate ABA overwrites (`shared_file_conflict`); the mixed `apply_patch` rolls back both `/shared/` and private file deltas completely; and crash takeover replays the committed `tool_effects` receipt once without re-applying or failing on its own patch.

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

### Requirement: Assign at most one project to each participating Agent

A thread owner SHALL be able to select dedicated, shared or none for each participant. One thread supports one shared group and multiple dedicated projects. Ineligible versions, existing threads and new invitations default to none. An eligible Agent explicitly selected at thread creation defaults to dedicated. A mention SHALL use the target's own assignment. Reapplying the current assignment SHALL preserve project identity, revisions, running processes and leases.

#### Scenario: Configure a mixed roster
- **WHEN** the owner creates a thread with a developer and tester sharing a project, a dedicated reviewer and an unassigned coordinator
- **THEN** only the first two share files and services. The sidebar shows assignments and instance state. Neither a second simultaneous assignment, an unauthorized roster edit nor a foreign project reference succeeds.

#### Scenario: Change the membership of a live project
- **WHEN** a peer is invited, removed or re-invited during an active session
- **THEN** an invitation alone grants no project. Removal invalidates further dispatch and publication by that peer, stops access to the old instance and preserves permitted project files. Re-invitation retains the pinned version but requires fresh explicit assignment.

#### Scenario: Start without configuring storage
- **WHEN** the user explicitly selects one eligible Agent and sends a message with default settings
- **THEN** the composer indicates automatic dedicated access without a required selector or Apply action. The thread has one assignment and a plain reply allocates no compute.
- **AND** automatic routing and Channel dispatch do not gain an assignment by default. Explicit opt-out remains available.

#### Scenario: Choose a shared group deliberately
- **WHEN** an owner opens advanced settings with several participants
- **THEN** the owner can keep dedicated access, opt out, or explicitly share with eligible peers. The UI names the participants and explains the visibility of files, inputs and running services before confirmation. Cancelling leaves the draft and effective assignments intact. Incompatible participants cannot join.

#### Scenario: Repeat the effective selection
- **WHEN** an authorized owner requests the same effective assignment again with a fresh request identifier and current revision
- **THEN** there is no extra workspace, detachment, generation, fence increment, revision change or shutdown. Repeating an earlier identical request returns its original result. A conflicting replay or stale edit with a new identifier fails without mutating the roster.
- **AND** an explicit different project requires validation even if the requested mode matches. A member cannot obtain mutation privileges through the no-op path.
- **AND** a fresh dedicated or shared selection against paused, revoked or disabled execution returns 422 `sandbox_unavailable` even if the selection matches. An already unassigned participant can remain unassigned.

### Requirement: Share one execution environment only within a common access boundary

Every participant in a shared project MUST be authorized for the same profile revision, network policy, exposed Skill releases and staged inputs. The owner SHALL see what sharing exposes before confirming. Incompatible membership changes MUST preserve the prior configuration and offer isolation.

#### Scenario: Reject incompatible participants or inputs
- **WHEN** the owner adds an Agent with a different Skill release, or a participant stages an attachment available to only one member of the group
- **THEN** the incompatible assignment or transfer is rejected before exposure. The owner can choose a dedicated project instead. Private Agent files and checkpoints remain isolated even between compatible peers.

#### Scenario: Separate roster rights from project management
- **WHEN** an authorized non-owner thread member invites an Agent or removes an assigned peer using the existing roster controls
- **THEN** existing roster rules apply. The invite has no project, and a permitted removal triggers the same immediate revocation fence and instance retirement as owner removal. The member cannot directly allocate, rebind, recycle, acknowledge or delete a project.

#### Scenario: Assign an existing Channel participant
- **WHEN** an existing Channel thread has no assignment and an administrator other than the recorded thread owner requests one
- **THEN** access to the Channel alone grants no management rights. Only the currently authorized recorded owner can opt in eligible participants, including when ownership originally defaulted to the provisioned owner.

### Requirement: Pre-classify multi-Agent stage topologies with structured choice decisions

When a multi-Agent prompt mentions two or more participating Agents and a workspace default `kind="decision"` connection is active, stage planning SHALL first classify standard parallel, sequential-relay, or single-lead topologies via a `choice` decision and fall back to generative stage planning only for complex or low-confidence cases.

#### Scenario: Plan a two-peer parallel or sequential stage batch without a generative planner round-trip

- **WHEN** a member mentions `@security` and `@perf` in a shared thread with an active workspace decision connection on either an independent review prompt or a sequential A-then-B relay prompt
- **THEN** high-confidence `choice` classification emits the validated `[[security, perf]]` or `[[security], [perf]]` stage plan directly in one prefill decision call, while `complex_llm_plan` or low confidence (`< 0.65`) delegates seamlessly to the existing structured planner.
