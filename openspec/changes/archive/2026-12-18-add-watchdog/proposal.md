# Proposal

## Why

A Worker can stay healthy while an Agent repeats an unavailable repository search, rereads the same evidence, or spends its budget on a cycle. A useful ten-minute PR review can look just as expensive, so intervention must depend on repeated outcomes and lack of progress.

## What Changes

- Add a deterministic V1 Watchdog to the shared Worker. Start in `observe`, allow targeted hints in `nudge`, and enable guided wrap-up and safe interruption in `enforce`, with an optional per-Agent mode ceiling override (`inherit`, `observe`, `nudge`, `enforce`) capped by the Worker's active rollout mode so specialized Agents can downgrade supervision while emergency Worker rollback to `observe` still disables active interventions everywhere. Watchdog makes no model or tool requests of its own. Model-based drift assessment is deferred to V2.
- Distinguish unavailable virtual paths from valid negative searches. Detect repeated failures, successful rereads, cycles, ineffective planning, repeated delegation and high input consumption without new evidence. Diagnose long in-flight calls separately. Keep productive work running regardless of elapsed time, turn count or token volume within the existing budgets.
- Isolate concurrent specialists, return blocked work to the parent without inflating tool-failure counts, and preserve useful partial answers. Pause a persistently blocked main Agent at a safe checkpoint, record the end reason in both `Turn trace` and `Execution log`, and accept a single reply in the original thread with localized recovery controls and stable canonical option instructions. Reconcile checkpointed pre-model Watchdog decisions safely across `POST /api/tasks/{task}/rerun` and Worker mode downgrades. Preserve existing approvals, write safety and hard limits.
- Expose active Worker Watchdog modes, 24-hour Watchdog observation/intervention/pause summaries, and low-cardinality Prometheus/OpenMetrics gauges on `#observability` (`GET /api/observability` and `GET /metrics`). Show which tasks were actually affected in **Observability → Traces** (backed by durable canonical summaries on `runs` so filters survive 90-day `trace_spans` partition pruning) as well as in per-run execution and per-call step tables, with separate observation and intervention filters, per-run badges, linked evidence, outcomes and read-only replay. Keep the task's current status visible after recovery. Support English and Simplified Chinese.

## Capabilities

### New Capabilities

- `watchdog` governs deterministic detection, rollout modes, scoped intervention and recovery from unproductive work.

### Modified Capabilities

- `agent-configuration` adds an optional per-Agent `watchdog_mode` setting (`inherit`, `observe`, `nudge`, `enforce`) versioned with the Agent definition and capped by the Worker's rollout mode.
- `task-conversations` extends independent waits, execution-log end reasons, and checkpoint rerun safety to Watchdog questions and safe recovery actions.
- `observability` exposes Worker Watchdog modes, 24-hour Watchdog gauges and low-cardinality `/metrics` series, records attributable decisions, live diagnostics and outcomes, and supports read-only rule replay.
- `trace-explorer` persists durable per-run Watchdog summaries for pruning-resilient filtering, lets authorized viewers filter tasks by Watchdog history, and surfaces Watchdog actions in task rows, per-run execution comparisons, and per-call step tables.
- `interface-localization` localizes system-generated Watchdog diagnostics, recovery option labels (while submitting canonical instructions), filters, and replay indicators in place across English and Simplified Chinese.

## Impact

Extend the Agent policy schema, graph, virtual filesystem, model dispatch, execution log and checkpoint paths in `src/agentos/`. Add an additive `watchdog_mode` column on `version_reasoning_policy` and `worker_heartbeats` plus an additive `watchdog_summary` JSONB column on `runs` so canonical task filters remain indexed and decoupled from 90-day `trace_spans` partition pruning. Reuse PostgreSQL lease fencing, interrupt records, trace retention and authenticated conversation access. Extend `/api/observability`, `/metrics`, trace list/comparison/step views and detail responses, add an authorized replay read, and update the live workspace, tests and operating instructions. No additional provider, daemon, sandbox, external posting or new task status is required.
