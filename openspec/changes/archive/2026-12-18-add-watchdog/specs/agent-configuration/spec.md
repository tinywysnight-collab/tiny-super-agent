# Agent configuration

## ADDED Requirements

### Requirement: Configure optional per-Agent Watchdog supervision mode

An Agent definition MAY configure `watchdog_mode` (`inherit`, `observe`, `nudge`, or `enforce`, defaulting to `inherit`), publishing a new immutable version on change and preserving omitted values on partial updates. At runtime, `inherit` SHALL use `AGENTOS_WATCHDOG_MODE` and explicit modes SHALL be capped by the Worker's active mode (`observe < nudge < enforce`) so specialized Agents can downgrade supervision while Worker rollback to `observe` overrides all versions.

#### Scenario: Save and preserve optional Agent Watchdog mode across partial updates

- **WHEN** a workspace administrator creates or updates an Agent with `watchdog_mode="observe"` (or `"nudge"`), subsequently updates only the Agent's instructions omitting `watchdog_mode`, and runs tasks delegating to built-in `general-purpose` and configured workspace specialists
- **THEN** each configuration change persists a new immutable Agent version, `GET /api/agents` returns the preserved `watchdog_mode`, existing threads keep their pinned version's `watchdog_mode` (inherited by built-in `general-purpose` children while configured specialists resolve `min(worker_mode, specialist_version_mode)` from their own pinned versions), and non-administrator updates are rejected with HTTP 403 (`access_denied`).
