# Spec Delta

## MODIFIED Requirements

### Requirement: Multiplex concurrent multi-Agent live traces in a shared thread

When two or more participating Agents execute concurrently in a shared thread, live encrypted `NOTIFY` trace frames and `GET /api/threads/{thread}/traces` SHALL attribute each stream and root Run tree to `(run_id, agent_id, agent_name, handle)`, caching positive live-frame authorization verdicts briefly with immediate `pg_notify` revocation invalidation, while `attempt_reset` purges buffered frames only for the superseded `run_id`.

#### Scenario: Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover

- **WHEN** an authorized viewer opens `#thread/<id>` while `@security-reviewer` (`run_1`) and `@perf-reviewer` (`run_2`) stream `60ms` reasoning, answer, and tool frames concurrently, `run_1`'s Worker lease is reclaimed by a replacement Worker while `run_2` continues, or a viewer session is revoked mid-stream
- **THEN** positive frame-delivery checks reuse a short-lived cache invalidated immediately on `rev_channel` notifications so revoked sessions close with WebSocket `1008` without delay, `attempt_reset` on `run_1` purges only `run_1`'s buffered frames without disturbing `run_2`, and reloading reconciles both W3C `trace_id` trees.
