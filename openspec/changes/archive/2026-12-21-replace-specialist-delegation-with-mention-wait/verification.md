# Verification report for replace-specialist-delegation-with-mention-wait

2026-12-21 · Re-verification after returning to Apply · spec-driven

**Pass.** The five findings in the [initial review](verification-initial.md) are resolved. All verification checks passed. The change is ready for archive.

| Dimension | Result |
| --- | --- |
| Completeness | All 13 tasks complete. The four delta files cover 11 added requirements and one removal. No modified or renamed requirements. |
| Correctness | All 11 added requirements and all 37 scenarios have implementation and test evidence. Confirmed retirement of the configured selection path against the exact accepted requirement and its scenarios. |
| Coherence | All six design decisions reviewed. The implementation keeps the existing queue, lock order, checkpoint, English and Simplified Chinese catalogs, runtime and test conventions. |

## Finding dispositions

- **C1 resolved.** `src/agentos/peer_waits.py:61-87,480-504` and `src/agentos/store.py:6588-6590,6820-6823` check the existing parent barrier under the task lock. A running peer can drain. Neither a new wait nor a deferred handoff starts a descendant of the cancelled call. `tests/test_multi_agent_threads.py:4120-4160` exercises both flags, each with and without restoring the caller to the roster.
- **C2 resolved.** Task 5.2 is complete. `tests/peer_scenarios.py:253-353,496-502,657-659` registers and executes the four missing actions with separate pending-action preparation. `tests/test_peer_scenarios.py:23-56` checks preset scoping and that the cancelled control cannot be claimed. The loopback API trials below executed each control. The [casebook](testcases.md) now specifies how to stage and replay synthetic submissions.
- **W1 resolved.** `src/agentos/store.py:224-273,4945-4951` distinguishes real member messages from fallback sequences. `src/agentos/deep_execution.py:815-820` and `src/agentos/context_tools.py:873-904` limit search references to a visible page and the read grant. `tests/test_multi_agent_threads.py:4162-4219` and PW-15 cover the manifest, filters and file body exclusion.
- **W2 resolved.** `src/agentos/static/workspace.js:1747-1748` now looks up catalog reasons. `src/agentos/static/strings.js:686-690,1399-1403` covers cancellation, skipped dependencies and access loss. `tests/acceptance_ui.py:4207-4240` verifies the translated reason in both locales and zero active controls.
- **W3 resolved.** `src/agentos/store.py:3335-3343,3414-3432` resolves the question before upload state on fresh submissions. `tests/test_multi_agent_threads.py:3816-3831` checks the same ID, reordered files and both fresh-ID variants after initialization.

## Repeated checks

Locked dependency sync, Ruff, strict mypy on 46 sources, package build, strict OpenSpec validation and diff checks passed. Pytest passed 446 tests at 87% coverage. Chrome passed 91 tests. The standalone multi-Agent, general tools and historical delegation scripts passed. [Apply evidence](apply-report.md#return-to-apply-on-2026-12-21) records the initial Watchdog fixture failure and correction and the remaining non-failing Pydantic alias notice.

## Requirement review

All 37 scenario titles occur in the [casebook](testcases.md). This confirms the mapping only. Source paths below are relative to `src/agentos/` unless they begin with `tests/`.

| Delta requirement | Evidence and exceptions |
| --- | --- |
| [Select configured workspace Agents for delegated work](specs/agent-configuration/spec.md) | Removal confirmed against the accepted spec. New Agent definitions cannot select delegates. PW-11 and PW-13 distinguish historical pins. |
| [Retire specialist selection on Agent definitions](specs/agent-configuration/spec.md) | PW-11. `api.py:65-72,230-257`, `store.py:2060-2117,2417-2420`, `static/workspace.js:2183-2208`. `tests/test_delegate_configuration.py:12` and `tests/acceptance_ui.py:1056`. |
| [Keep the built-in general-purpose helper available under task](specs/agent-configuration/spec.md) | PW-12. `deep_graph.py:2164,2499-2576`, `deep_execution.py:1549-1654`. `tests/test_multi_agent_threads.py:3864` and `tests/test_general_tools_catalog.py:254`. |
| [Honor specialist bindings made before retirement](specs/agent-configuration/spec.md) | PW-10 and PW-13. `store.py:1499-1556,2078-2170,8646-8657`, `sqlite_import.py:1436-1463`. `tests/test_delegation_runtime.py:33,156,294`, `tests/test_mcp_connections.py:317` and the repeated Channel import in `tests/test_postgresql_storage.py`. |
| [Distinguish peer consultation from internal delegation](specs/agent-context/spec.md) | PW-12 and PW-13. `context_tools.py:319-338,567-607`, `deep_execution.py:1326-1351`, `deep_graph.py:1667-1691`. |
| [Preserve public member inputs across peer waits](specs/agent-context/spec.md) | PW-01, PW-06 and PW-15. `store.py:276-407,4575-4664,4951-4972`, `context_tools.py:810-908`. See W1. |
| [Distinguish peer waits from member actions in both languages](specs/interface-localization/spec.md) | PW-04, PW-05, PW-09, PW-11 and PW-14. `static/workspace.js:562,1454-1504,1718-1753,2215-2224,3851-3859`, `tests/acceptance_ui.py:1056,4136`. See W2. |
| [Choose whether to wait for a handoff](specs/peer-result-waits/spec.md) | PW-01 and PW-02. `context_tools.py:1599-1809`, `tests/test_multi_agent_threads.py:3406,3477`. |
| [Return attributed outcomes for the requested work](specs/peer-result-waits/spec.md) | PW-05, PW-06 and PW-14. `peer_waits.py:140-219,268-311`, `tests/test_multi_agent_threads.py:3695,3770`. |
| [Suspend and resume without occupying a Worker](specs/peer-result-waits/spec.md) | PW-03, PW-04, PW-07 and PW-14 through PW-16. `schema.sql:1007-1075`, `deep_execution.py:1789-1955`, `peer_waits.py:181-267,327-449`, `deep_model.py:119-174`, `store.py:4222-4370,5959-5967`. See W3. |
| [Respect authority, dependencies and member intervention](specs/peer-result-waits/spec.md) | PW-08 through PW-10 and PW-15. `peer_waits.py:31-100,455-598`, `channels.py:560-609`, `store.py:1432-1463,1561-1609`. See C1. |
| [Keep wait evidence attributable and bounded](specs/peer-result-waits/spec.md) | PW-06 and PW-07. `execution_log.py:45-75,125-151`, `store.py:1038-1191`, `tests/test_multi_agent_threads.py:3460-3474`. |

## Casebook outcomes

These results use the real API, Worker, Chrome and disposable PostgreSQL workspaces. The fault trials used the loopback model and synthetic input. PW-02 used the base panel script with the PW-01 roster. PW-03 used the standalone harness. Selected checks used pytest instead of manual input. There was no live access to a third-party repository. The live provider run is recorded separately below.

| Case | Observations | Limits of the run |
| --- | --- | --- |
| PW-01 | Handoff and waited calls passed in both orders. The public input preset returned the original file once and its history reference without contents. Live parallel synthesis returned both codes. | The extra clock step was exercised in the mixed trial only. |
| PW-02 | Eight invalid payloads produced no peer starts. Two duplicate target lists produced one start per peer in Perf then Security order. All ten subsequent prompts completed. | API and transport assertions replaced individual browser captures. |
| PW-03 | One Worker completed the unrelated thread, resumed on the old model and respected the outer dependency. A fresh prompt used the new model. | Scripted harness. |
| PW-04 | Two simultaneous peer questions settled in reverse order. Watchdog recovery also produced one continuation. Chrome checked language changes and draft retention. | No separate screenshot set for every order and profile. |
| PW-05 | Sequential failure skipped the dependent and a separate retry completed. Frozen results and retry ordering passed. | The prior early-retry preset was covered by automated recovery tests on this run. |
| PW-06 | With a prior Perf checkpoint, a fresh Security peer and a late reader, each initial context included one marker and file. All searches found the filename without the file body. The caller retained its plan. Private progress and a delayed Critic reply were absent from the returned results. Rebuilt tool IDs were sec-1, perf-1 in order. | Truncation checked with the large fixture answer. |
| PW-07 | All six faults passed. Both commit boundaries and the last-peer race recovered. Expiring the successor lease produced one synthesis. Synthesis rerun returned 200. The unknown write refused replay with 409. | Receipt assertions and counts were used. No full export of trace and charge records. |
| PW-08 | Opposite waits and hop exhaustion terminated with the expected errors. Subsequent ordinary prompts succeeded. Direct cycles are covered by pytest. | Scripted transports. |
| PW-09 | All seven panel faults passed. Late question, Watchdog and authorization submissions returned 409 stale_question. Re-invitation did not reopen them. Four additional Worker regressions verified zero Perf starts after removing the caller. | The bilingual log was checked in Chrome for member preemption. |
| PW-10 | Bob's attempt failed with 409 and Carol's read with 404. Revocation denied Alice's read. Repeated reconciliation and the existing deferred-event assertions passed. | Separate authenticated clients and automated trace checks replaced concurrent browser profiles. |
| PW-11 | The admin's retired create and update fields returned 422. A non-admin change returned 403. The list omitted the field and both language versions of the editor passed. | Browser suite and API checks, without a second narrow-screen screenshot series. |
| PW-12 | Discovery and the built-in helper ran through the preset. Tests checked restricted scopes, zero-tool access and unauthorized child coordination. | Custom reduced and pinned scopes were checked in tests. |
| PW-13 | Upgrade and SQLite import each resumed the original Notes question after a Worker restart with a single Checklist call. The legacy restart harness passed. | Alternate Channel and MCP revision visibility were checked by automated tests rather than one continuous browser session. |
| PW-14 | Both settlement orders, rename in both states, single remaining Agent, decline and consent passed. Identical replies replayed successfully before and after synthesis. Reusing create, rename and rerun IDs returned 409 request_conflict. Both late file variants returned stale_question. | Revocation checked with PW-10 and focused mixed consent tests. |
| PW-15 | Both parked and queued redirections survived restart and pruning. The later reader found the consumed file and omitted the deliberately cancelled input. Automated checks covered the pre-commit window and continuation priority. | The cancelled control was inserted and cancelled within one transaction. |
| PW-16 | The long chain resumed 17 times. Recovery preserved 23 seconds, two requests and 150 input tokens. Both uncertain and ambiguous write trials refused rerun with 409. | Marker and budget counts used in place of retaining raw request identifiers. |

### Live provider

A new test workspace on port 5184 passed `uv run python tests/acceptance.py http://127.0.0.1:5184` with a real READY receipt and zero tools. A separate thread used three Workers with glm-5.4 and recorded one parallel `mention_agent` call, a sealed barrier, two completed items, one completed continuation and both SEC-41 and PERF-82 in the final response. The five model requests including setup used 29,548 input and 696 output tokens. The test launcher stopped the API and Workers and confirmed removal of its temporary schema. Every independent panel run checked its own schema after shutdown.

## Assessment

No critical findings, warnings or suggestions remain. The checks for completeness, correctness and coherence all ran. The limits column identifies manual observations that were not separately repeated. Automated scenario checks supply the corresponding evidence. The combined Kubernetes deployment and Worker replacement exercise follows integration with the deployment branch.
