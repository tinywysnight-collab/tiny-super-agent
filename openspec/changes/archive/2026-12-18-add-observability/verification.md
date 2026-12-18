# Observability verification

2026-12-18 · `feat/add-observability` · `spec-driven`

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | All seven tracked tasks and four planning artifacts are complete. Five added requirements and three modified requirements cover eleven scenarios. There are no removals or renames. |
| Correctness | Implementation and regression evidence covers all eight requirements and eleven scenarios. OBS-01 through OBS-06 passed with controlled data, browser tests and isolated process checks. |
| Coherence | The implementation follows the existing authenticated workspace, Worker lease, member access, database partition, localization and static asset conventions. Watchdog intervention and historical metric storage remain out of scope. |

## Case evidence

- **OBS-01** — `src/agentos/db.py:333-415` and `src/agentos/db.py:610-750` provision and prune UTC months per table. `src/agentos/store.py:330-396` handles existing schemas. `tests/test_observability.py:195-445` verified in-place upgrade, independent retention and current-month writes during pruning. The oldest month lost both tables, the next lost only payloads, and an active wait protected its month until completion. The cutoff month remained intact.
- **OBS-02** — Root claim, takeover, terminal state and late span isolation are implemented in `src/agentos/store.py:1990-2128`, `src/agentos/store.py:2452-2594` and `src/agentos/store.py:3135-3333`. Turn and tool instrumentation in `src/agentos/deep_model.py:370-870` and `src/agentos/deep_graph.py:320-534` uses the shared trace context. `tests/test_observability.py:41-193`, `tests/test_observability.py:623-1174` and `tests/test_observability.py:1987-2126` covered split credentials, parallel SubAgents, virtual file searches, interrupted calls and a single canonical attempt. The grader had its own input history in `tests/test_observability.py:2278-2351`.
- **OBS-03** — `src/agentos/workspace_events.py:108-240` and `src/agentos/workspace_events.py:379-406` authorize each transmission. `src/agentos/store.py:681-840` reads the canonical trace. `tests/test_observability.py:1176-1617` and `tests/test_observability.py:2127-2277` covered two schemas, encrypted delivery, Unicode streaming without per-chunk inserts, invitation, sign-out, Channel grant revocation, FIFO ordering and lease takeover. The invitation and Channel test suites also passed. Chrome verified the inspector, takeover, escaping, language changes, draft preservation and missing details in `tests/acceptance_ui.py:2325-2657`.
- **OBS-04** — `src/agentos/main.py:21-87` and `src/agentos/runtime.py:279-388` manage heartbeat and drain transitions. `src/agentos/observability_api.py:29-260` scopes the dashboard. `tests/test_observability.py:1620-1943` checked waiting tasks, queue age, stale cleanup, cooldown revisions, repository visibility and private Worker identifiers. Chrome checked navigation and read-only access in `tests/acceptance_ui.py:2118-2206` and `tests/acceptance_ui.py:2325-2657`. A separate loopback check ran standalone and managed Workers. Each moved from idle to busy, withheld the private Run ID until the administrator was invited, entered draining on SIGTERM, completed the in-flight task and removed its heartbeat on exit.
- **OBS-05** — `src/agentos/observability_api.py:263-477` implements schema gauges, escaped labels, bearer and session authentication, and format selection. `tests/test_observability.py:1944-1986` and `tests/test_observability.py:2352-2397` checked the formats and unique series. The loopback API returned 401 without credentials and for an invalid token, 403 for a member, and 200 for an administrator or valid token. Only OpenMetrics ended with the EOF marker. The administrator and plugin upload boundary passed in `tests/test_plugin_api.py`.
- **OBS-06** — `src/agentos/telemetry.py:323-473` writes and rotates separate trace and log files. `tests/test_observability.py:448-622` covered correlation, redaction, rotation and export errors. An extra four-process test emitted 180 trace and log pairs into one temporary directory with a 12,288-byte limit and two backups. All retained lines decoded. The three trace files contained 36 records and the three log files contained 44 records. Every retained trace had a corresponding log and neither synthetic secret remained.

## Execution and limits

Dependency sync, Ruff, strict mypy, the package build, packaged asset comparison, Git whitespace checks and strict OpenSpec validation passed. The non-browser suite passed 306 tests with 89% statement coverage. All 77 Chrome tests passed. `tests/acceptance_mcp_skills.py` verified two skill reads and one MCP call on the original thread. `tests/acceptance_delegation.py` verified sibling progress and usage after a Worker restart.

The documented local setup created the owner and two ordinary accounts in a disposable `agentos_test` schema after correction of the connection example. All three command blocks passed Bash and Zsh syntax checks. Test and acceptance schemas and tables in `public` each counted zero before and after testing. Neither `agentos_dev` nor `agentos_uat` was used.

The checks exercised the casebook through automated equivalents and focused process tests. They did not repeat the entire four-terminal walkthrough by hand, edit a real repository grant or attach an external collector. Model and tool scenarios used controlled responses. The earlier live-model readiness check is recorded separately in the trace explorer report. The published `testcases/add-observability.md` matches the original casebook.

## Assessment

All implementation checks passed. No critical findings, warnings or suggestions remain. Ready for archive.
