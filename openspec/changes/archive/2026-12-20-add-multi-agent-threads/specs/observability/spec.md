# observability Specification

## ADDED Requirements

### Requirement: Multiplex concurrent multi-Agent live traces in a shared thread

When two or more participating Agents execute concurrently in the same thread, live encrypted `NOTIFY` trace frames and `GET /api/threads/{thread}/traces` SHALL attribute each stream and root Run tree to `(run_id, agent_id, agent_name, handle)`. Lease takeover (`attempt_reset`) on one Agent's Run MUST reset and purge buffered frames only for that `run_id`, leaving concurrent peer Agent live streams undisturbed.

#### Scenario: Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover

- **WHEN** an authorized viewer opens `#thread/<id>` while `@security-reviewer` (`run_1`) and `@perf-reviewer` (`run_2`) stream reasoning and tool progress concurrently, and `run_1`'s Worker lease expires and is reclaimed by a replacement Worker while `run_2` continues uninterrupted
- **THEN** the thread inspector renders both active Agent streams labeled with their respective Agent names and `@handle`s, `attempt_reset` on `run_1` purges and restarts only `run_1`'s buffered frames without clearing or interrupting `run_2`'s live output, and reloading reconciles both completed W3C `trace_id` waterfall trees under their distinct executing Agents.
