# Verification report for add-review-verification-workflow

Development checks completed on 2026-12-12. User acceptance is pending. Leave this change open until the user requests archive.

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 9 of 9 tasks complete. All four requirements have implementation and tests. |
| Correctness | All seven scenarios covered through automated checks, browser checks and a controlled end-to-end run. |
| Coherence | The existing delegation queue schedules the steps. Existing Agent versions, LangGraph checkpoints, thread permissions and usage records are reused. |

## Coverage and evidence

### Run independent reviews before one verification

- WF-01 passed. The request schema in `src/agentos/api.py`, transaction in `src/agentos/store.py` and dispatch in `src/agentos/review_workflow.py` bind the slots before a Worker claims them. `tests/test_review_workflow.py` exercises repeated IDs, distinct threads, empty lists and variable counts, invalid Agents, duplicate requests, conflicting replays, order and aggregate model usage. Replay checks used the authenticated test client instead of browser developer tools.
- WF-02 passed. The tests replaced the Worker and reopened the store after a real graph interruption using controlled model responses. Both reviewer and verifier questions resumed, with the original reports supplied once. A separate test rejected a late outcome. No operating-system process was forcibly terminated during this case.
- WF-03 passed. A failed child and an empty report both prevented the verifier call. Browser automation inspected sibling state, refreshed and opened the surviving report. The tests injected terminal outcomes at the queue boundary. The manual separate invalid provider connection and subsequent repair were not exercised. Successful launches were tested independently.

### Show workflow dependencies and progress

- WF-04 passed. `src/agentos/static/workflows.js` renders the configuration and the actual child links. Chrome checked language switching with unsent text and selected Agents, 390-pixel layout, reload, live transitions, sibling navigation and skipped verification. An authenticated second account in the API tests received HTTP 404 for the parent and child. Guest denial was checked through HTTP instead of a second browser.
- The release bundle contains the same workflow code, styles, localized labels and schema as the working tree. The workspace static asset hash test passed.
- WF-05 passed. The form defaults to three reviewers. The browser tests reduced the count to one, checked the disabled lower bound, created a second run with five slots, retained a different Agent in the second slot across localization and reopened the one-slot thread. The API tests also checked one, two, four and seven slots, repeated IDs, ordered results and a single join. Temporary browser sessions checked a two-slot narrow layout and a five-slot diagram with three completed and two running. These used controlled outcomes. The three-slot live test below preceded the count adjustment and was not repeated with a remote model for each count.

### Scope optional instructions to workflow nodes

- WF-06 passed. A single Agent received independent reviewer and verifier instructions. The test provider saw the expected system text on initial calls and after clarification with a replacement Worker under both the native and legacy harnesses. Ordinary follow-ups kept only the original Agent instructions. Blank nodes and legacy ID requests replayed identically. A changed instruction caused a conflict. Invalid instructions and attempted extra fields were rejected. The authenticated browser test checked count changes, localization, escaped text and restored history. The earlier non-member API check covers thread access. The manual Guest login was not repeated.

### Display formatted assistant reports

- WF-07 passed. Chrome verified headings, lists, inline and fenced code, tables and HTTP links in assistant content. It checked inert raw markup and images, original user text, child report previews, expansion, navigation and narrow layouts. Three existing review outputs were also replayed against a disposable database at desktop and phone widths. No third-party request was observed. The parser and MIT license are included in the built wheel.

## Live acceptance

The standard `uv run python tests/acceptance.py http://127.0.0.1:5184` check passed on a new disposable database using the configured model. A separate browser run used another disposable database, three Workers, native execution and the anonymous endpoint of `tests/mcp_fixture.py`. The input requested an assessment of rounding in the simulated demo/billing pull request 17 in Simplified Chinese.

The three review executions overlapped. Verification started after the last review completed. The database recorded four completed execution runs and 11 GLM-5.4 model calls. Each reviewer and the verifier obtained a separate completed read_diff receipt. Two reviewers also read the PR. All six external calls were reads. The final report distinguished the summary of the change from an unconfirmed claim about the implementation. The fixture returned no revision or code lines. No live GitHub repository was accessed.

The node-instruction update also passed the standard browser smoke test on a separate ephemeral loopback port with a fresh database, native execution and one GLM-5.4 receipt. The daily service retained port 5184.

A second disposable workspace used the exact banking-code-review v3 package and one Agent in both roles. Both stages read the skill entrypoint. The reviewer used the requested inputs 7 and 3, and the verifier supplied the requested 8 and 2 regression assertion. Both produced Markdown. Nine GLM-5.4 receipts and the completed verification were recorded. The input was a synthetic subtraction error. No repository or PR was accessed. Both outputs chose Block for a High finding even though the skill recommends Request changes for that severity. Model wording and calibration are advisory. This exercise does not measure review accuracy.

## Regression checks

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing -q` passed 648 tests with 92% coverage.
- `uv run pytest tests/acceptance_ui.py -k "review_workflow or adjust_reviewers or static_urls or assistant_markdown or http_urls_in_conversations or thread_reply_preview or parent_routes or phone_menu_and_thread or brand_language_switch_keeps_thread" -q --tb=short` passed all 12 selected browser checks. The full optional browser suite was not run.
- `openspec validate add-review-verification-workflow --strict` and `git diff --check` passed.

## Limits

No blocking issues found. The first version starts from Workflows or its API. Router messages keep their existing behavior. Completion records execution. Verdicts and source coverage require inspection. The workflow does not automatically pin a PR revision, publish a GitHub comment or merge a change.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 9/9 tasks, 4 requirements and 7 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | WF-01 through WF-07 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Parallel assignments, failure at the join, node instructions and rendered history were checked. Extra checks now come from the inline command. |

Implementation inspected in `src/agentos/review_workflow.py`, `src/agentos/static/workflows.js`. Regression coverage includes `tests/test_review_workflow.py`, `tests/test_scoped_instructions.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
