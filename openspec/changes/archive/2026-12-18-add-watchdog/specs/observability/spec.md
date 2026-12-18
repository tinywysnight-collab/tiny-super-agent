# Observability

## MODIFIED Requirements

### Requirement: Track Worker liveness and expose live observability UI and low-cardinality metrics

Every `agentos worker` process SHALL maintain one `worker_heartbeats` row (`15s` interval, `stale` after `45s`, `draining` on shutdown, deleted on exit, pruned after `24h` stale) with its active `watchdog_mode`. Live gauges (active and Watchdog `waiting` tasks, `runs.queued_at` queue age, workspace `model_cooldowns`, and 24h Watchdog counts) SHALL be computed on demand for `#observability` and `GET /metrics` (Prometheus `0.0.4` and OpenMetrics `1.0.0`) without storing historical samples.

#### Scenario: Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels

- **WHEN** standalone and managed Workers start, claim runs (including a private ordinary task created by a non-admin member), enter `SIGTERM` draining, or crash (`last_seen > 45s` ago plus a `25h`-old dead row), while threads that previously waited and completed coexist with currently waiting tasks, newly queued runs on old threads, active `model_cooldowns` (across edited connection revisions, environment models, and separate workspaces), `uncertain` pending writes, and GitHub Channels
- **THEN** housekeeping prunes the `25h`-old dead heartbeat row while displaying the `>45s` crashed Worker as `stale`, `GET /api/observability` reports accurate active waiting tasks (excluding historical answered `waiting` runs on finished threads), `oldest_queued_seconds` from the queued Run's `queued_at` timestamp (`0` when empty), workspace-scoped cooldowns with connection/model labels (no secrets), and Worker rows exposing `active_run` IDs only to workspace administrators who also hold current task access to that Run's thread in the same workspace (reporting only summary state and `has_active_run` otherwise), and `GET /metrics` emits valid Prometheus `0.0.4` or negotiated OpenMetrics `1.0.0` (with `# EOF`) using only escaped low-cardinality labels.

#### Scenario: Surface Worker Watchdog rollout mode drift and low-cardinality supervision metrics

- **WHEN** two live non-stale Workers publish heartbeats with mismatched `AGENTOS_WATCHDOG_MODE` values (`enforce` and `observe`) while the workspace holds active `running` and committed runs across the 24-hour `runs.watchdog_summary.last_event_at >= now - 86400` window—including a run started `>24h` ago that paused within `24h` and later resumed to completion, an in-flight multi-action run with a superseded attempt, an observation-only run on a task with an older (`>24h`) intervention, an active Watchdog wait, and a `>24h`-old paused run
- **THEN** `GET /api/observability` and `#observability` display each live Worker's `watchdog_mode` (highlighting mixed-mode drift), active `watchdog_waiting_tasks`, and deduplicated 1-per-run mutually exclusive 24-hour counts (`watchdog_paused_24h` for `paused = true` including later-resumed pauses, `watchdog_intervened_24h` for `action_count > 0 AND NOT paused`, and `watchdog_observed_24h` for `observed_count > 0 AND action_count = 0` evaluated per run), and `GET /metrics` exports matching low-cardinality `agentos_watchdog_workers{mode}`, `agentos_watchdog_waiting_tasks`, and `agentos_watchdog_runs_24h{disposition}` gauges without run, task, or user labels.

## ADDED Requirements

### Requirement: Inspect Watchdog decisions and outcomes

Authorized thread viewers SHALL see live and persisted Watchdog observations, actual actions and outcomes associated with the correct run, attempt, invocation and evidence. The system MUST distinguish advice from confirmed execution, preserve normal usage totals and enforce existing redaction, access, lease and retention rules.

#### Scenario: Trace an intervention to its cause

- **WHEN** a virtual path correction, nudge, wrap-up request, local child return or committed pause occurs
- **THEN** the inspector shows its time, scope, mode, rule, threshold, measured value, affected turns, evidence links and subsequent outcome. A live event reconciles once after reload.
- **AND** a proposed action, slow-call diagnostic, ordinary budget reminder or recovery marker alone counts as zero interventions. A pending pause becomes an actual pause only on successful wait publication.
- **AND** the thread links a Watchdog wait to its diagnosis. Localized controls and system labels switch in place without changing original messages, options, unsent text or the selected run.

#### Scenario: Isolate competing attempts and sensitive data

- **WHEN** a new lease replaces a Worker during a decision, a viewer loses access, or trace payloads expire
- **THEN** late decisions cannot affect the winning attempt, queued live updates respect current access, and retained metadata remains understandable without payloads
- **AND** Watchdog metadata, notices and exports contain no raw arguments, result bodies, credentials, private reasoning or inaccessible resource names. Diagnostic records add no billable calls.

### Requirement: Replay rules against retained evidence

An authorized member SHALL be able to evaluate V1 rules on a recorded run without changing its execution, messages, usage, interventions or status. The result MUST identify simulated findings separately and mark missing or insufficient evidence explicitly.

#### Scenario: Replay complete and incomplete histories

- **WHEN** the member replays an observed run twice and compares it with an older run missing some evidence
- **THEN** identical retained inputs produce the same simulated findings for the same rule version. Unsupported checks show unavailable or partial coverage, with no invented outcome, prompt, tool execution or automatic action.
- **AND** access is rechecked for the exact thread and run. A mismatched or inaccessible run discloses no replay data.
