# watchdog Specification

## Purpose

Help Agents recover from repeated, unproductive actions while allowing long, useful work to finish within its existing limits.

## Requirements

### Requirement: Protect productive work and distinguish slow calls

Elapsed time, high input or output volume, model call count, lack of tool use and reasoning duration SHALL NOT independently trigger a correction, forced return or wait. An in-flight call crossing the diagnostic threshold SHALL be observable while still running. Existing timeout, cancellation and budget handling MUST retain precedence.

#### Scenario: Complete a productive ten-minute pull request review

- **WHEN** an enforcing Agent spends at least ten minutes and more than fifteen turns reviewing new files, revisions, pages and valid negative searches, consumes over 50,000 input tokens and stays within its configured limits
- **THEN** the review finishes without a Watchdog hint, wrap-up, pause or shortened deadline, including when several calls use the same tool
- **AND** a final answer or pure writing task can complete without tool evidence.

#### Scenario: Diagnose a long live invocation without treating it as a loop

- **WHEN** one model invocation streams reasoning or an authorized tool remains in flight for 180 seconds
- **THEN** the viewer can see one slow-call observation for that invocation before completion, with no extra stale turns or automatic cancellation
- **AND** a silent stream, a transport retry or a hard deadline follows its original recovery or failure path. Watchdog cannot extend that deadline.

### Requirement: Explain unavailable virtual search scopes

For `ls`, `read_file`, `grep` and `glob` the Worker SHALL distinguish a provably unavailable target from a valid empty search using the current Agent's authorized view. In active modes it SHALL return a recoverable scope explanation at the first confirmed miss. Observation MUST preserve the original tool behavior.

#### Scenario: Change search terms on an unavailable repository

- **WHEN** an Agent searches an explicitly unavailable repository directory for several different terms without a checkout
- **THEN** the first active response explains that this location cannot establish absence in the repository, the misses share the same scope, and suggestions name only available authorized alternatives
- **AND** the Worker records one completed framework receipt and one `execute_tool` span marked with `path_correction` without inflating business `tool_failures`, issuing any implicit remote request, or disclosing inaccessible mounts.

#### Scenario: Preserve valid empty searches and scoped mounts

- **WHEN** a search inside a visible directory has no matches, a root glob has ambiguous intent, or a file exists in thread state, saved results, history or an authorized skill or tool mount
- **THEN** the original result and permissions remain intact. A new valid negative search counts as evidence and an empty-result marker alone cannot establish an unavailable path.

### Requirement: Measure progress across completed turns

The Worker SHALL evaluate one completed logical turn per invocation after its tool batch settles. It MUST distinguish materially new evidence from duplicate effects, errors and planning churn. Uncertain comparisons and legitimate polling MUST NOT authorize a forced stop.

#### Scenario: Recognize repeated failures, equal reads and cycles

- **WHEN** three consecutive turns repeat a recoverable failure on the same target, three of five turns repeat an identical read with no intervening new evidence, or the same two operations and outcomes alternate three times without further progress
- **THEN** the matching reason and contributing turns are identified once per threshold crossing, even across equivalent argument encodings
- **AND** concurrent calls in one batch, request retries, fallback attempts and duplicate callbacks cannot multiply the turn count.

#### Scenario: Separate weak signals from confirmed repetition

- **WHEN** four consecutive eligible turns produce no new evidence, including repeated TODO edits, and together report at least 50,000 input tokens
- **THEN** the Worker identifies lack of progress and high input together. Missing token data remains unknown. Planning changes alone cannot clear an established loop.
- **AND** high consumption, weak signals, transient backoff, status polling and near matches alone cannot cause a forced return or wait.

#### Scenario: Credit changed evidence and successful recovery

- **WHEN** a new page, resource version, valid search, changed status, useful file change or new child result arrives, even alongside duplicates
- **THEN** the active escalation clears before the next request and the outcome records recovery. Later independent problems start a fresh episode.

### Requirement: Escalate once per persistent problem

Active correction SHALL give a specific ephemeral hint on the next eligible request. Under enforcement, two more unproductive turns on the same confirmed problem SHALL request a bounded answer with evidence gaps. If the next turn still repeats the problem, the Worker SHALL interrupt the main Agent at a safe boundary before further dispatch. A final answer or new progress MUST take precedence.

#### Scenario: Recover after a targeted hint

- **WHEN** a correction directs the Agent to existing evidence and the Agent changes strategy successfully
- **THEN** the prompt suffix appears once for that episode, preserves the system and history prefix, stays out of saved messages and input deltas, and produces no follow-up escalation.

#### Scenario: Deliver available evidence before asking for help

- **WHEN** the Agent repeats a confirmed blocker twice after a hint and answers the ensuing wrap-up request with a partial report
- **THEN** the user receives the report with its limitations, ordinary verification still applies if requested, and the Worker creates no Watchdog question.

#### Scenario: Give existing failure and consent handling priority

- **WHEN** a budget expires, a write is in flight or has uncertain outcome, a pending user question or personal consent exists, or a Worker loses its lease
- **THEN** Watchdog cannot cancel or replay a write, bypass consent, consume an unrelated answer, mask a terminal failure or publish from a superseded attempt.

### Requirement: Supervise loops deterministically by default with an operator observe override

The Worker SHALL default to active deterministic supervision (`enforce`) across all Agent versions and built-in `general-purpose` child invocations, and SHALL accept `AGENTOS_WATCHDOG_MODE=observe` only as an operator passive-logging escape hatch (rejecting invalid `AGENTOS_WATCHDOG_MODE` values at startup). Watchdog MUST add no independent model or tool requests, grant no capabilities, and leave existing hard limits, retries, grading and usage accounting in force.

#### Scenario: Active default supervision versus operator observe rollback

- **WHEN** a persistent read failure repeats through the escalation thresholds on a default Worker (`AGENTOS_WATCHDOG_MODE` unset or `enforce`) versus a Worker restarted with `AGENTOS_WATCHDOG_MODE=observe`
- **THEN** the default Worker executes the active deterministic supervision sequence (path correction / targeted hint, wrap-up request, and safe main-Agent pause or child early return), whereas the `observe` Worker records only observations without modifying tool outputs, prompts, or run lifecycle
- **AND** detection itself adds no provider request or tool receipt, and actual prompt tokens remain attributable to ordinary Agent requests.

### Requirement: Isolate unproductive built-in helper delegations

Each main and built-in `general-purpose` child invocation SHALL have its own progress history within the shared run budget. Under active supervision a persistently blocked child SHALL return its available evidence and blocker to the parent without suspending healthy siblings. The parent SHALL independently detect repetitive delegation of equivalent work with unchanged outcomes.

#### Scenario: Isolate two concurrent calls to the built-in helper

- **WHEN** one `general-purpose` invocation loops through wrap-up while a concurrent `general-purpose` invocation in the same turn advances
- **THEN** only the blocked invocation returns early, the other finishes normally, and the parent receives both outcomes without a task-wide Watchdog wait
- **AND** the early return records `child_returned` on the child `invoke_agent` span, parent `task` span, and `Execution log` while completing the framework `task` receipt without counting a synthetic `subagent_error` tool failure.

#### Scenario: Detect repeated delegation without penalizing new assignments

- **WHEN** the parent sends equivalent `task` assignments three times with unchanged outcomes and subsequently changes the assignment or receives new child evidence
- **THEN** repeated delegation is identified in the parent, distinct assignments remain independent and new evidence clears escalation.

### Requirement: Separate sandbox Run precedence from project protection

Before a model call, Watchdog SHALL consider sandbox effects only for the current origin Run. It MUST preserve existing lease, budget, consent and ordinary pending-write precedence. Cross-Run exclusion belongs to the project operation gate. Path checks MUST preserve specific errors for the caller's authorized project route.

#### Scenario: Continue a different turn during project quarantine
- **WHEN** an active Run has its own sandbox write in flight and that outcome later becomes unknown
- **THEN** Watchdog defers intervention during the write and the originating Run fails with `tool_outcome_unknown` on uncertainty. It cannot replay the effect.
- **WHEN** a peer, its helper or the same Agent under a fresh origin requests discovery or authorized private and shared files
- **THEN** the model and non-project tools remain available. Project operations fail at the project fence. An independent project continues normally.

#### Scenario: Preserve an assigned route through path preflight
- **WHEN** the caller lists, reads, searches or globs its valid assigned prefix or a descendant during quarantine, temporary disablement or volume loss
- **THEN** path preflight preserves the project-specific result without `path_correction` or a repository suggestion in active and observe modes. A separate genuinely unmounted repository still follows the existing scope rules.

### Requirement: Adjudicate ambiguous Watchdog no-progress windows with semantic choice decisions

When an invocation triggers a `no_progress` Watchdog `nudge` or `wrap_up` candidate and a workspace default `kind="decision"` connection is active, Watchdog supervision SHALL adjudicate sanitized turn summaries (`making_progress`, `semantic_loop`, or `blocked`) so productive multi-step research is not interrupted by false-positive nudges.

#### Scenario: Suppress a false-positive no-progress nudge during productive investigation

- **WHEN** an Agent executes consecutive read-only investigative turns that cross the syntactic `no_progress` window while a workspace decision connection classifies the sanitized trajectory as `making_progress` with high confidence (`>= 0.70`)
- **THEN** Watchdog records an `observed` semantic verdict (`agentos.watchdog.decision_verdict = "making_progress"`), resets the `no_progress` streak without injecting a disruptive prompt nudge, and still enforces `nudge`/`wrap_up` immediately when classified as `semantic_loop` or `blocked` (never overriding hard `repeat_error` or budget limits).
