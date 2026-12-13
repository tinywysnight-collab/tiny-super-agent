# Verification report for add-inline-verify-command

Verified on 2026-12-13. Archive remains on hold pending owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Five tasks, one requirement and four scenarios passed. The existing workflow was revised separately after its original identity and configuration were verified. |
| Correctness | The creation API recognizes one independent directive before routing. Ordinary and workflow tasks retain their effective checks, replay identity and access restrictions. Both composers were exercised. |
| Coherence | The service uses the current per-task storage, Worker, Deep Agents rubric, clarification and retry logic. The browser sends the original message and only previews selection. No model call interprets commands. |

## Request native verification in a task message

### VC-01 Launch and recover a verified task

The first run of `tests/test_task_criteria.py` had 12 expected failures. After implementation all 18 passed. The native Worker received clean task text and the grader received the standard. A scripted addition task delivered seven with trigger `criteria`. The HTTP tests exercised normalized replay, conflicting standards, a reclaimed lease, clarification, later replies, a tracked task, and nonmember denial. A follow-up message containing the command remained an ordinary reply. Thread output retained the read-only standard.

### VC-02 Run a workflow with per-launch checks

The three workflow modules passed all 44 tests after demonstrating the old routing and writable definition behavior. Coverage included picker, slash command and natural language launches, manual workflows, disabled revisions, replay conflicts and access boundaries. Controlled Worker requests confirmed that the reviewers and verifier used the shared standard and their own receipts. An isolated Totals workflow returned seven for both nodes with and without the extra standard. Both runs showed trigger `workflow`. Retired fields returned 422, including empty strings. The legacy revision fixture verified byte-for-byte preservation and an empty standard on a fresh launch.

### VC-03 Distinguish directives from task content

Tests checked a leading, middle or trailing command, mixed case and CRLF, paths, inline mentions, quotes, indented examples and both backtick and tilde fences. The 10,000-character body plus 1,000-character standard passed. Empty, duplicate, taskless and oversized inputs returned 422 without creating a task. The API only processes launch payloads. Provider and tool messages bypass it.

### VC-04 Insert the command in either composer

Chromium first demonstrated failures on the old form. A narrow-screen error overlay also blocked the control during recovery. After adjusting notice placement, all 28 selected browser tests passed, including English and Simplified Chinese, 390-pixel layout, ordinary mentions, named and manual workflows, editing a definition, language switching, resizing, lost responses, draft restoration and retry IDs. The effective standard was readable in the thread. The browser sent a single text field for task and directive. No separate criteria property was present.

## Repository and live checks

- Locked dependency sync, Ruff, strict mypy for 51 source files, source distribution, wheel build, strict OpenSpec and whitespace checks passed. The repository run passed 1,206 tests at 94% coverage in 185.86 seconds. The four targeted modules passed 62 tests on a separate rerun. Browser checks ran separately.
- The fresh test database, local API and separate Worker passed `uv run python tests/acceptance.py http://127.0.0.1:52413`. A real glm-5.4 receipt reported 4,484 input and 3 output tokens. The single READY response used zero tools. The command and workflow assertions used scripted transports. No new paid PR benchmark was started.
- On the pilot, an authenticated owner published revision 2 of `code review` through the administrator API. A read-back, catalog lookup and SQLite comparison confirmed the original revision 1 checksum, identical name, description, type, ordered reviewer pair, verifier, instructions and join configuration. The only removed setting was `verification_criteria`. Both MiniMax threads were retained.
- The API now omits both writable criteria properties. The entry page, stylesheet and four JavaScript assets matched the checkout and cache keys. The five Workers were restarted after the comparison. Two exited during API replacement and were restored under their own identities. All five were subsequently observed active within five seconds.

## Assessment

Pass. No outstanding scenario failure. The manual cases were exercised by automated equivalents using disposable fixtures. Failure injection and repeated launches were confined to those fixtures. The live pilot received only the approved revision and service updates. Existing clients must move command text into the launch message. Existing browser tabs should reload before testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 1 requirements and 4 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | VC-01 through VC-04 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The inline directive is removed before dispatch. A saved definition contains no writable verification criteria. |

Implementation inspected in `src/agentos/api.py`, `src/agentos/workflow_definitions.py`. Regression coverage includes `tests/test_task_criteria.py`, `tests/test_workflow_definitions.py`, `tests/test_review_workflow.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
