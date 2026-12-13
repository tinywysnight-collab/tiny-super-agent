# Verification report for preserve-mcp-disclosure-after-compaction

Verified on 2026-12-13. Archive remains on hold pending owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Four tasks and three scenarios assessed using the installed Deep Agents graph, scripted providers and a live comparison. |
| Correctness | The same authorized operation remained available on the first reduced decision, the next decision and checkpoint recovery. Old read messages stayed out of provider input. Unread and failed operations remained absent. |
| Coherence | The change uses the shared SkillsMiddleware slot in both graphs and its existing tool resolver, execution gate and state. No second catalog, database migration, model retry, automatic read, task-type check or change to authorization or budgets was added. |

## Preserve loaded MCP operations across history reduction

### MC-01 Continue using a loaded operation after reduction

Before the fix, the two positive cases in `tests/test_native_context.py` reproduced an empty MCP tool list on the first decision after a semantic summary or a length stop with degraded reduction. The negative case still withheld a failed read. A further controlled failure exposed provider call ID reuse across turns. The new adapter in `src/agentos/deep_graph.py` uses turn-scoped IDs on the private discovery view. The provider and checkpoint keep their original identifiers.

The fixed cases showed one copy of the selected schema, one successful invocation, and its corresponding tool result in the next provider request. They checked that the old directory read was absent from the compacted messages. A summary naming an unread operation did not expose it.

### MC-02 Recover availability within the originating context

A new graph using the same checkpointer retained the current operation. A fresh thread started with no disclosed operations. The general-purpose child loaded its own operation and used it once. The parent and a subsequent sibling saw none of the child's disclosures. The recovery case used an in-memory LangGraph checkpoint and a rebuilt graph. No real Worker was interrupted during a live task.

### MC-03 Keep unavailable operations closed

The suite covered a failed directory read, removal on catalog refresh, unselected operations, published skill isolation, a tool-free final summary, small catalogs and existing required-input correction. The Worker still rejects a tool that was absent from the current request. Access changes and failure injection were exercised in fixtures only.

## Checks

- Locked dependency sync, Ruff, strict mypy for 51 source files and distribution builds passed. The three targeted modules passed 53 tests.
- The isolated API and Worker passed `uv run python tests/acceptance.py http://127.0.0.1:54560`. The fresh database contained one READY response with a real glm-5.4 receipt for 4,484 input tokens and 3 output tokens. The smoke task used zero tools.
- The manual cases were covered through automated equivalents. The full set of UI steps was not repeated manually.
- The full run passed 1,210 tests with 94% coverage in 173.96 seconds. Strict OpenSpec and whitespace checks passed.
- An additional MC-01 replay used a 128,000-token model profile with four operations loaded. The controlled length stop at 6,144 tokens led to deterministic fallback with 23 evicted turns. The next two decisions still offered all four operations with no directory read IDs in the provider history. Six local reads and two remote tool calls in the same batch completed through the test adapters. This was a synthetic reproduction of the previous failure pattern.

## Live comparison

All five idle Workers restarted in sequence. The API stayed online. Five fresh heartbeats and the new module were checked before enqueue. The fresh thread used Code Assistant version 31, skill version 3, MiniMax-M4 revision 7, Max effort on the main Agent and a five-million-token input budget. Input and effective criteria matched the previous run. Only the new task's model binding changed, leaving Agent defaults intact. The newer grading output policy also applied to this run.

| Observation | Earlier Max | New Max |
| --- | --- | --- |
| Thread | `7e9e4531b74e4e6ea027f20344aca79a` | `140521faac3240c99f987455734cbc81` |
| Elapsed | 888.5 s | 926.4 s |
| Main requests | 27 | 33 |
| Compaction attempts | 1 degraded | 0 |
| Read-only MCP completions | 13 of 13 | 14 of 14 |
| Initial grading | None | 13 of 33 requests |
| Reported input / output | 1,203,922 / 62,816 | 2,086,779 / 95,303 |
| Delivery | Failed during collection, invalid_tool | Failed during verification, source_unavailable |

The new run started at 17:42:26 local time. Four operations appeared on the second decision and remained available through decision 33. Ten file reads and four PR reads succeeded. The PR revision pair matched the earlier run. The main stage took 642.2 seconds and verification took 284.2 seconds. There was no revision, recheck, external comment or published report.

The last grading request ran from 17:57:01 to 17:57:53. The stored OAuth access grant expired at 17:57:33. The actor retained task membership and all 14 receipts still matched the stored grant revision, active operations and read-only designation. The access check in `src/agentos/evidence_access.py` returned false. Final authorization in `src/agentos/store.py` prevented delivery. No credential was refreshed or access check bypassed during diagnosis.

## Assessment

Pass for the specified continuity behavior in controlled tests. The real comparison failed to deliver a report and did not exercise compaction. It cannot establish the live effect of this change. Authorization expiry during long verification and model recovery from a rejected tool batch are independent follow-ups. Neither is changed here.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 3 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | MC-01 through MC-03 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Native discovery retains loaded operations across summaries with eligibility and scope checks. |

Implementation inspected in `src/agentos/deep_graph.py`. Regression coverage includes `tests/test_native_context.py`, `tests/test_bounded_mcp_context.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
