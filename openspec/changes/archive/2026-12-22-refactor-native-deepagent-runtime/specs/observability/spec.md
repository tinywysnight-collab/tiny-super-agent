# observability Specification Delta

## MODIFIED Requirements

### Requirement: Track Worker liveness and expose live observability UI and low-cardinality metrics

Every `agentos worker` process SHALL maintain one `worker_heartbeats` row (`15s` interval, `stale` after `45s`, `draining` on shutdown, deleted on exit, pruned after `24h` stale) with its active `watchdog_mode`. Live gauges (waiting tasks, `runs.queued_at` queue age, `model_cooldowns`, and 24h Watchdog counts) SHALL be computed on demand for `#observability` and `GET /metrics` (Prometheus `0.0.4` and OpenMetrics `1.0.0`).

#### Scenario: Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels

- **WHEN** standalone and managed Workers start, claim runs (including a private ordinary task created by a non-admin member), enter `SIGTERM` draining, or crash (`last_seen > 45s` ago plus a `25h`-old dead row), while threads that previously waited and completed coexist with currently waiting tasks, newly queued runs on old threads, active `model_cooldowns` (across edited connection revisions, environment models, and separate workspaces), `uncertain` pending writes, and GitHub Channels
- **THEN** housekeeping prunes the `25h`-old dead heartbeat row while displaying the `>45s` crashed Worker as `stale`, `GET /api/observability` reports accurate active waiting tasks (excluding historical answered `waiting` runs on finished threads), `oldest_queued_seconds` from the queued Run's `queued_at` timestamp (`0` when empty), workspace-scoped cooldowns with connection/model labels (no secrets), and Worker rows exposing `active_run` IDs only to workspace administrators who also hold current task access to that Run's thread in the same workspace (reporting only summary state and `has_active_run` otherwise), and `GET /metrics` emits valid Prometheus `0.0.4` or negotiated OpenMetrics `1.0.0` (with `# EOF`) using only escaped low-cardinality labels.

#### Scenario: Surface Worker Watchdog rollout mode drift and low-cardinality supervision metrics

- **WHEN** live non-stale Workers publish heartbeats (`enforce` by default or operator `observe`) while the workspace holds active `running` and committed runs across the 24-hour `runs.watchdog_summary.last_event_at >= now - 86400` window—including a run started `>24h` ago that paused within `24h` and later resumed to completion, an in-flight multi-action run with a superseded attempt, an observation-only run on a task with an older (`>24h`) intervention, an active Watchdog wait, and a `>24h`-old paused run
- **THEN** `GET /api/observability` and `#observability` display each live Worker's `watchdog_mode` without mixed-mode drift warnings, active `watchdog_waiting_tasks`, and deduplicated 1-per-run mutually exclusive 24-hour counts (`watchdog_paused_24h` for `paused = true` including later-resumed pauses, `watchdog_intervened_24h` for `action_count > 0 AND NOT paused`, and `watchdog_observed_24h` for `observed_count > 0 AND action_count = 0` evaluated per run), and `GET /metrics` exports matching low-cardinality `agentos_watchdog_workers{mode}`, `agentos_watchdog_waiting_tasks`, and `agentos_watchdog_runs_24h{disposition}` gauges without run, task, or user labels.

## REMOVED Requirements

### Requirement: Replay rules against retained evidence

**Reason**: Offline Watchdog rule simulation over retained spans added significant maintenance and UI complexity without driving live supervision or billing behavior now that active deterministic supervision is the single default policy.
**Migration**: Inspect recorded `watchdog` spans and `runs.watchdog_summary` directly in the Turn Trace Inspector and Trace Explorer filters (`Intervened`, `Paused`, `Observed`).
