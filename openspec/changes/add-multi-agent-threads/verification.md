# Verification report for add-multi-agent-threads

2026-12-20 · release/baseline · implementation on top of `155e82d`

## Assessment

| Dimension | Result |
| --- | --- |
| Completeness | 13 of 13 tasks checked. Four planning artifacts present. Eight additions and eight modifications across eight capabilities. |
| Correctness | Mapped 16 requirements and reviewed the 41 scenarios against code and tests. The case matrix distinguishes executed checks from manual steps. |
| Coherence | The six design decisions map to the shared PostgreSQL store, Worker and existing workspace UI. No separate queue, browser-owned state or shared disk is required. |

## Checks and results

- Locked dependency sync, Ruff for source and tests, strict mypy for 45 source files and Node syntax checking of `src/agentos/static/workspace.js` passed.
- All 395 tests in the full pytest run passed in 280.76 seconds with 87% aggregate coverage. After the tests and acceptance work, the isolated agentos_test database had zero test schemas and zero public tables.
- A clean copy of the package inputs built offline with uv. The source archive and wheel were produced. The wheel passed its integrity check and contained the schema, live UI, mention resolver and shared backend.
- The two multi-Agent browser tests plus the router mention keyboard test in `tests/acceptance_ui.py` passed in Chrome. The other 85 tests in that file were deselected.
- `tests/acceptance_multi_agent.py` passed against the local model, MCP/OAuth servers and three independent Workers. Parallel overlap was 0.617 seconds. Perf had one reclaim and one WebSocket reset. Architect had neither. The fixture also checked the marker readback, shared files, handoff and wait recovery.
- `tests/acceptance.py` passed with a fresh API, Worker and disposable schema. The development port was occupied, so the test used loopback port 62200. The real provider returned READY with recorded model usage and zero tool calls. The multi-Agent MCP receipts above came from fixtures.
- Strict validation for the change passed. A dry comparison found all existing scenario titles retained in the modified requirements.

## Requirement and case evidence

The table lists executed automated coverage. Line references in the test column refer to `tests/test_multi_agent_threads.py` unless otherwise noted. All paths are relative to the repository root.

| Case | Implemented behavior and evidence | Executed checks |
| --- | --- | --- |
| MAT-01 | Roster bootstrap and assignment, composite keys, import and mention offsets in `src/agentos/schema.sql:87`, `src/agentos/schema.sql:217`, `src/agentos/sqlite_import.py` and `src/agentos/mentions.py:176` | 116, 275, 3347 and browser offset checks |
| MAT-02 | Pinned roster, enrollment, access and last participant guard in `src/agentos/store.py:1246–1497` | 347 and browser roster test |
| MAT-03 | Thread routing and attachment eligibility in `src/agentos/store.py:5147` and `src/agentos/media_policy.py:148` | 474, 1352, 2268, 2457, 3138 |
| MAT-04 | Serialized claims, stable snapshots and parallel use of earlier-stage barriers in `src/agentos/store.py:4203–4638` | 560, 1480, 1948, 2654 and parallel fixture |
| MAT-05 | Bound connections, ordered promotion and failed routing in `src/agentos/store.py:5572` and `src/agentos/store.py:5946` | 560, 2164, 2512, 3010, 3062 |
| MAT-06 | Scope isolation, plan and public history in `src/agentos/context_tools.py:532–770` and `src/agentos/deep_execution.py:1295` | 1480, 1948, 2654 and `tests/test_context_and_conversation_tools.py:34` |
| MAT-07 | Per-Agent questions, consent and revocation in `src/agentos/store.py:3426` and `src/agentos/channels.py:561` | 720, 1737, 1834, 3279 and `tests/test_context_and_conversation_tools.py:576` |
| MAT-08 | Tool exposure, identity and handoff in `src/agentos/context_tools.py:139`, `src/agentos/context_tools.py:1597` and `src/agentos/deep_execution.py:1309` | 818, 2051 and fixture MCP receipts |
| MAT-09 | Hop limits, preemption and lease takeover in `src/agentos/store.py:1572`, `src/agentos/store.py:4203` and `src/agentos/store.py:6411` | 818, 1834, 2051, 2512 |
| MAT-10 | Shared revisions, conflict checks, atomic edits and immutable exports in `src/agentos/shared_store.py:331`, `src/agentos/apply_patch_tool.py` and `src/agentos/general_tools.py` | 979, 1570, 1628, 2355, 2802 and the thread file suite |
| MAT-11 | Durable per-Agent reruns, dependent stages and write safety in `src/agentos/store.py:7029–7312` | 1133, 2164, 2713, 2899, 3062 and the checkpoint suite |
| MAT-12 | Trace attribution, reset isolation and localized controls in `src/agentos/trace_explorer.py:319`, `src/agentos/static/workspace.js:671` and `src/agentos/static/workspace.js:2602` | 1310, 2598, live fixture streams and `tests/acceptance_ui.py:3949`, `tests/acceptance_ui.py:4013` |

## Remaining manual coverage

The [casebook](testcases.md) was checked against launcher behavior, routes, UI controls and commands. The fixture already creates the baseline roster candidates. Its control endpoint accepts JSON and Ctrl+C ends the launcher. The guide now reflects those steps.

The assessment uses automated, fixture and real-provider evidence. The twelve complete manual journeys were not separately executed. Outstanding manual checks include the exact multi-profile rename and invitation sequence (MAT-01–03), timed interleavings and history marker counts (MAT-04–06), mixed-user consent and every intervention window in the UI (MAT-07–09), manual quota and rerun dialogs (MAT-10–11), and visual trace comparison and bilingual screenshots (MAT-12). No claim is made for these manual steps.

No critical implementation gaps were found. The automated verification passed. The remaining manual coverage is recorded for follow-up.
