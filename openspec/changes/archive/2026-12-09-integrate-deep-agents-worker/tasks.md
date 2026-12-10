# Tasks

## 1. Engine and tools

- [x] 1.1 Lock the Deep Agents, model adapter and async SQLite dependencies. Wire a real Deep Agents graph to the configured model, thread-local virtual filesystem, delegation, platform question tool and authorized business tools. Test actual parent and child tool exposure, wheel execution, name collisions and exclusions.
- [x] 1.2 Meter each physical model request and provider receipt, including nested model calls and failures, and correlate tool receipts to their run and call. Test duplicate events, missing usage, retries and superseded attempts.

## 2. Checkpoints and Worker execution

- [x] 2.1 Persist the accepted checkpoint and interrupt for each thread under the current lease. Test atomic publication of questions, restart, concurrent attempts, access scope and idempotent replies.
- [x] 2.2 Execute bound runs through the graph, resume the accepted interrupt, and seed pre-upgrade threads once from ordered messages and valid evidence. Test recovery after Worker replacement and legacy README evidence reuse.
- [x] 2.3 Support optional suggested answers on an engine question. Persist and expose the choices with that question. Verify button and free-text replies in the browser, reload and language changes, another window answering first, and ordinary list messages.

## 3. Pilot acceptance

- [x] 3.1 Exercise the real model against an isolated API and Worker, replacing the Worker while the weather question waits. Verify a single Shanghai receipt on the original thread, the unchanged timezone wheel on new and old versions, and request and receipt counts.
- [x] 3.2 Document dependency versions, deployment, checkpoint location and rollback. Run the project checks and browser regressions. After both changes pass acceptance, switch the existing web entry point to an independent empty workspace, retain the old database and verify the General Agent and zero tasks.

## 4. Verification findings

- [x] 4.1 Resume the engine interrupt with the matched answer verbatim and deliver queued supplements as distinct user messages exactly once. Test the stored question ID, option selection, free text and replay through the real graph.
- [x] 4.2 Record actual framework filesystem and delegation tool completions under the originating run, model turn and call ID, with bounded non-content metadata. Test success, failure, deduplication and nested calls.
- [x] 4.3 Use the existing README evidence for a snapshot-only follow-up. Cover a request about missing steps with a cited answer, no invented commands, unnecessary clarification or new repository read. Verify with controlled and real model runs.
- [x] 4.4 Resolve Chinese city names and reuse a successful weather lookup for repeated requests for the same city within one run. Verify actual invocations and receipts, separate cities and a later refresh.
- [x] 4.5 Distinguish a request to refresh a known repository's README from a request to use its existing snapshot. Verify both directions in English and Chinese, with actual read counts and cited results.

## Pilot results

- On 2026-12-09, GLM-5.4 paused task `ff53c1df1be84e2fa943a5201df3cff8`. After Worker replacement, question `a2468bccb970495ba47a1d8339fab7ed` resumed on the original thread with one Shanghai weather receipt and three model receipts. An independent task read the Flask README while the weather task waited.
- A separate live question offered CSV, JSON and XLSX. The choices survived a page reload. Clicking JSON resumed the original thread and produced one user reply. Chrome regressions also exercised a custom answer, switching languages, two windows answering the same question, and retrying after losing the submission response. [Live acceptance](../../../../tests/acceptance.py) · [Chrome regressions](../../../../tests/acceptance_ui.py)
- The published wheel converted 2026-01-12 09:00 Shanghai to 2026-01-11 20:00 New York on the new Agent version with one tool receipt. The same request on the old version made zero wheel calls. A third Worker installed and used the original wheel. [Wheel acceptance](../../../../tests/acceptance_tool_wheels.py)
- 107 backend tests and 22 Chrome tests passed, with 89% backend coverage. Locked dependency sync, Ruff, strict mypy and package build passed.
- The API on port 5184 and the managed local Worker use `.agentos/deep-agents-pilot/workspace.sqlite3`. The original owner login worked. At handover the pilot contained one General Agent and zero tasks, and the Worker was eligible to claim work. The previous workspace stays at `.agentos/workspace.sqlite3`. The previous release and its launch configuration are retained under `.agentos/deep-agents-pilot/previous-release/`.

## Manual acceptance coverage

The [manual end-to-end casebook](testcases.md) gives the procedure and evidence for each case. Historical executions are recorded in [the verification report](verification.md).

| Task | Manual cases |
| --- | --- |
| 1.1 | ENG-04, ENG-06 |
| 1.2 | ENG-01, ENG-04 |
| 2.1 | ENG-01, ENG-02, ENG-07 |
| 2.2 | ENG-01, ENG-07 |
| 2.3 | ENG-02 |
| 3.1 | ENG-01, ENG-06 |
| 3.2 | ENG-01, ENG-07 |
| 4.1 | ENG-03 |
| 4.2 | ENG-04 |
| 4.3 | ENG-05 |
| 4.4 | ENG-06 |
| 4.5 | ENG-05 |
