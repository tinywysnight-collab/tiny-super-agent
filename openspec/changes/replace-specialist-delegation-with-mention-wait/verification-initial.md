# Verification report for replace-specialist-delegation-with-mention-wait

2026-12-21 · `codex/replace-specialist-delegation-with-mention-wait` · working tree based on `798df86`

**Decision — Return to Apply.** Two critical findings and three warnings. The existing tests pass, but two independent Worker trials started work after the originating caller was removed. Leave the [casebook](testcases.md) unpublished until re-verification passes.

## Assessment

| Dimension | Result |
| --- | --- |
| Completeness | The spec-driven tracker reports 12 of 13 tasks checked. Found implementation for all 11 added requirements. One removal confirmed. No modified or renamed requirements. The remaining task is [5.2](tasks.md#5-verify-the-integrated-behavior). |
| Correctness | Reviewed all 37 scenarios against the 11 requirements, code, tests and casebook. The checks found defects in peer cancellation, attachment references, localized reasons and stale-answer error selection. Full interactive coverage is not verified for the steps listed below. |
| Coherence | The six design decisions use the existing Worker, PostgreSQL queue and live workspace. The implementation follows the project layout and tooling conventions. Decisions 2, 3, 4 and 5 have the discrepancies detailed below. |

## Critical findings

### C1. Removing a waiting caller can leave its running peer free to start more work

Affects PW-09, “Handle removal and member preemption” and [design decision 4](design.md#4-resolve-dependency-conflicts-before-committing).

1. In a fresh disposable schema, enroll Architect, Review and Perf. Have Architect call Review with `wait=true`.
2. In the controlled model transport for Review, remove Architect with the normal thread roster DELETE request. Confirm that the original barrier has committed as `cancelled` before returning the model response.
3. Have Review call Perf from that response. Run once with each wait setting and drain the queue with the real Worker.

| Follow-up | Actual result |
| --- | --- |
| `wait=true` | Architect cancelled, Review continued, Perf completed, Review resumed and completed. A second barrier sealed. |
| `wait=false` | Architect cancelled, Review completed and Perf completed. |

Each trial made four model requests. Perf was claimed once in both. The spec allows the existing Review lease to drain, but requires zero Perf starts. Control trials with a newer member direction or a late ordinary question suppressed further work.

`src/agentos/peer_waits.py:451-495,539-586` leaves a running lease intact. The late-parent check is only reached for ordinary pauses at `src/agentos/store.py:6808-6813`. A new wait checks the current Agent and epoch at `src/agentos/peer_waits.py:61-100`. A staged call checks the epoch at `src/agentos/store.py:6540-6542,6768-6802`. Removing Architect does not change that epoch.

**Recommendation.** Under the task lock, check the originating waited item's parent barrier immediately before both kinds of dispatch. Suppress descendants of a cancelled call while preserving independent work. Add the two Worker regressions above, including removal and re-invitation during the same lease.

### C2. Task 5.2 remains open and several documented controls are unavailable

`openspec instructions apply` lists one unchecked task at `tasks.md:33`. [Apply evidence](apply-report.md) already includes live receipts and skipped observations. A skipped manual observation by itself does not imply a product failure.

The casebook calls for `late_response`, `repeat_answer`, `reverse_conflict` and `history_control` at `testcases.md:179,254,258,277`. None is registered by the launcher. `tests/peer_scenarios.py:376-381,521-539,566,600,708` rejects an unregistered action. These steps cannot be executed as written. Direct API and isolated database probes covered part of this gap.

**Recommendation.** Reconcile the fixture actions with the casebook, exercise the affected trials and record any remaining unexecuted steps. Review the evidence against task 5.2 in Apply and mark the task complete when satisfied. Keep verification independent of the task tracker edits.

## Warnings

### W1. The public message and attachment follow different paths

PW-01, PW-06 and PW-15. With one synthetic upload, a fresh peer and a peer with an earlier checkpoint each received the public marker once but the filename in **two** user inputs. The later invited reader saw one copy. All three searches returned the correct single public message, speaker and sequence, but no file ID or filename. In the cancellation trial the later reader saw the consumed message and its file in context. Search again lost its attachment. The unexecuted cancelled message and its file were excluded, and no file body reached the model.

`src/agentos/store.py:4932-4971` attaches files to the handoff's fallback sequence as well as the original public message. `src/agentos/deep_execution.py:247-268,329-351` formats both. `src/agentos/context_tools.py:810-895` builds the search match without file references.

**Recommendation.** Resolve files by the actual public message sequence. Do not attach them again to a synthetic handoff prompt. Include authorized references in history matches and test fresh, checkpointed, invited and redirected readers for one manifest and no file contents.

### W2. The bilingual execution log omits the cancellation reason

PW-05 and PW-09. After a new member prompt cancelled a parked caller and its unclaimed peer, both execution events contained `preempted_by_user`. Chrome showed the translated cancelled state in both locales and no stale question controls, but neither locale showed the translated reason in the expanded log.

`src/agentos/static/workspace.js:1718-1753` reads `labels[v.reason]`. The cancellation translations are instead in `src/agentos/static/strings.js:685-687,1396-1398`. **Recommendation.** Translate safe reason codes with the workspace catalog, including skipped dependents and revocations. Verify the visible reason in each language without relying on raw event JSON.

### W3. A fresh request ID for an answered question can report a file error

PW-14. A new request ID on a closed mixed question returned HTTP 409 `stale_question` without an upload, but HTTP 409 `upload_already_bound` with the original file. The same authorized request ID correctly replayed with HTTP 200. No duplicate effect was observed.

`src/agentos/store.py:3333-3339,3398-3427` checks upload state before slot freshness. **Recommendation.** After identity replay and access checks, resolve whether the question is still open before validating staged files. Test fresh IDs with and without the previously bound upload.

## Checks in this verification run

- `openspec validate replace-specialist-delegation-with-mention-wait --strict`, `git diff --check`, `uv run ruff check src/ tests/` and `uv run mypy --strict src/` passed. Mypy checked 46 source files.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 431 tests in 325.74 seconds. Overall coverage was 87%. Both `peer_waits.py` and `deep_execution.py` had 93% coverage.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed 90 browser checks in 148.43 seconds.
- `uv run python tests/acceptance_multi_agent.py` passed. Verified both scheduling modes, one result per call, shared handoff and MCP, stream takeover, single-Worker progress and the model switch.
- Additional probes used isolated PostgreSQL schemas, actual Store and Worker paths, controlled HTTP model responses, the test API and Chrome. The multi-Agent schema and all temporary verification schemas were absent after cleanup.
- Four concurrent identical mixed answers returned 200 with one visible message, one file binding, one durable receipt and one successor. An invalid file rolled back without resolving the slot. The same key succeeded after correction. Changed text, changed file list, reuse for create, rename or rerun, and reuse of prior create and rerun keys for the answer all returned 409 `request_conflict`. The older peer snapshot did not include the later answer.
- The separate provider runs, package build, general-tools and legacy restart harness results are from [the preceding Apply run](apply-report.md#live-receipts). They were not rerun here. The live parallel request then produced one waiting call, two completed reviews and one final reply with both reference codes. This verification used controlled model transports to inject timing faults.

## Requirement review

All 37 scenario titles occur in the [casebook](testcases.md). This confirms the mapping only. Source paths below are relative to `src/agentos/` unless they begin with `tests/`.

| Delta requirement | Evidence and exceptions |
| --- | --- |
| [Select configured workspace Agents for delegated work](specs/agent-configuration/spec.md) | Removal confirmed against the accepted spec. New Agent definitions cannot select delegates. PW-11 and PW-13 distinguish historical pins. |
| [Retire specialist selection on Agent definitions](specs/agent-configuration/spec.md) | PW-11. `api.py:65-72,230-257`, `store.py:2060-2117,2417-2420`, `static/workspace.js:2183-2208`. `tests/test_delegate_configuration.py:12` and `tests/acceptance_ui.py:1056`. |
| [Keep the built-in general-purpose helper available under task](specs/agent-configuration/spec.md) | PW-12. `deep_graph.py:2164,2499-2576`, `deep_execution.py:1549-1654`. `tests/test_multi_agent_threads.py:3857` and `tests/test_general_tools_catalog.py:254`. |
| [Honor specialist bindings made before retirement](specs/agent-configuration/spec.md) | PW-10 and PW-13. `store.py:1499-1556,2078-2170,8646-8657`, `sqlite_import.py:1436-1463`. `tests/test_delegation_runtime.py:33,156,294`, `tests/test_mcp_connections.py:317` and the repeated Channel import in `tests/test_postgresql_storage.py`. |
| [Distinguish peer consultation from internal delegation](specs/agent-context/spec.md) | PW-12 and PW-13. `context_tools.py:319-338,567-607`, `deep_execution.py:1326-1351`, `deep_graph.py:1667-1691`. |
| [Preserve public member inputs across peer waits](specs/agent-context/spec.md) | PW-01, PW-06 and PW-15. `store.py:276-407,4575-4664,4951-4972`, `context_tools.py:810-895`. See W1. |
| [Distinguish peer waits from member actions in both languages](specs/interface-localization/spec.md) | PW-04, PW-05, PW-09, PW-11 and PW-14. `static/workspace.js:562,1454-1504,1718-1753,2215-2224,3851-3859`, `tests/acceptance_ui.py:1056,4136`. See W2. |
| [Choose whether to wait for a handoff](specs/peer-result-waits/spec.md) | PW-01 and PW-02. `context_tools.py:1599-1809`, `tests/test_multi_agent_threads.py:3406,3477`. |
| [Return attributed outcomes for the requested work](specs/peer-result-waits/spec.md) | PW-05, PW-06 and PW-14. `peer_waits.py:140-219,268-311`, `tests/test_multi_agent_threads.py:3695,3770`. |
| [Suspend and resume without occupying a Worker](specs/peer-result-waits/spec.md) | PW-03, PW-04, PW-07 and PW-14 through PW-16. `schema.sql:1007-1075`, `deep_execution.py:1789-1955`, `peer_waits.py:181-267,327-449`, `deep_model.py:119-174`, `store.py:4222-4370,5959-5967`. See W3. |
| [Respect authority, dependencies and member intervention](specs/peer-result-waits/spec.md) | PW-08 through PW-10 and PW-15. `peer_waits.py:31-100,451-586`, `channels.py:560-609`, `store.py:1432-1463,1561-1609`. See C1. |
| [Keep wait evidence attributable and bounded](specs/peer-result-waits/spec.md) | PW-06 and PW-07. `execution_log.py:45-75,125-151`, `store.py:1038-1191`, `tests/test_multi_agent_threads.py:3460-3474`. |

## Casebook results

The table distinguishes automated coverage and targeted trials from complete manual runs. It carries forward the outstanding steps from the [Apply record](apply-report.md#casebook-coverage) where they were not completed here. Prior provider, upgrade and fixture evidence is identified separately.

| Case | Evidence and outcome | Unexecuted or unresolved |
| --- | --- | --- |
| PW-01 | Both handoff modes and both wait policies passed in the Worker harness. The attachment probe reproduced W1. | Live history search with the file and the optional clock call. |
| PW-02 | Automated rejection of invalid parameters and targets passed without dispatch. | Browser captures of each mutation and follow-up. |
| PW-03 | Single-Worker run passed. Unrelated work progressed, synthesis preceded the outer dependent and the next turn used the changed model. | No outstanding scripted step. |
| PW-04 | Question handling and browser tests passed. Apply recorded concurrent questions and Watchdog recovery. | Both modes in separate profiles with the exact draft and reversed answer order. |
| PW-05 | Automated failure, sequential skip and retry checks passed. The shared cancellation display failed W2. | Capture both localized failure and retry views after correcting the log. |
| PW-06 | Attribution and snapshot tests passed. The current probes found W1 for fresh and checkpointed peers, and incomplete search results for the later reader. | Combine late input, private files, invitation and full history reconstruction in one session. |
| PW-07 | Automated recovery and replay checks passed. Apply also recorded fenced stale completion, successful synthesis rerun and rejection of an uncertain write. | Reconcile every charge, trace and request across the six interactive failures. |
| PW-08 | Automated cycle and depth checks passed. Apply recorded the fourth edge being rejected. | Fresh manual follow-up after every trial. |
| PW-09 | **Failed** for both late handoff modes after caller removal (C1). Member redirection and a late question were suppressed. Chrome reproduced W2. | The documented late response control is unavailable. Re-invitation and stale callbacks in both languages remain open. |
| PW-10 | Automated authorization checks passed. Apply recorded blocked cross-member approval, revoked access and one authorized deferred event. | Independent second-member consent and live outsider trace denial together in multiple profiles. |
| PW-11 | API and browser tests passed for retired selection and write behavior. | Full narrow-screen editing sequence. |
| PW-12 | Helper and discovery tests passed. Apply recorded general-tools acceptance. | Manually compare the complete inventory for the reduced copy and pinned child. |
| PW-13 | Storage and import tests passed. Prior restart and import trials resumed the pinned child without repeating the sibling. | Both OAuth revisions across routes and re-invitation in one browser session. |
| PW-14 | Concurrent replay, rollback, recovery and cross-operation conflict probes passed. A new ID with the previously bound file failed W3. | The two replay controls are unavailable. Signed-in profile replay and stale callback remain open. |
| PW-15 | Ordering checks passed. The later reader saw only consumed input in context. Its file reference was missing from search (W1). | The history control is unavailable. Repeat the reader inspection after explicit pruning and restart. |
| PW-16 | Automated continuation and budget checks passed. Apply recorded the 17-return chain, sleep limit and uncertain-write refusal. | Correlate every original write signature and request ID with the marker service. |

## Next verification

Return to Apply for C1 and C2 and address W1 through W3. Re-run both late-dispatch trials, the affected casebook steps and the integrated checks against the corrected implementation. Record the live evidence separately. Task 5.2 remains open. No casebook was published and the change remains active.
