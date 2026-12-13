# Conductor workflow routing verification

Verified on 2026-12-13 against the working tree based on `153dcb3`.

**Decision** — Pass. All 15 tasks are complete. The 13 casebook journeys reference all 22 scenario titles across five new requirements and one modified requirement. The implementation, automated scenarios and controlled acceptance checks support archive.

## Evidence

- Locked dependency sync, Ruff, strict mypy on 51 files and the source and wheel builds passed.
- The full pytest suite passed 1,253 tests with 94% coverage of `src/agentos`. A focused rerun covering the fixture, routing, saved definitions, manual workflows and route recovery passed 61 tests.
- Chrome passed all 123 tests in `tests/acceptance_ui.py`. The first full run caught a stale asset URL. After refreshing both module and entry-point content hashes, the complete suite passed.
- The three launcher profiles ran on separate loopback ports with disposable databases and controlled HTTP responses. Standard and inventory-only executed a command and both supported instruction languages. Reset created new logins and an empty task list. The upgrade profile preserved the original thread and empty catalog across two API restarts.
- A separate live browser smoke using `tests/acceptance.py` against a fresh API and native Worker on port 49846 completed one run. The database recorded one glm-5.4 receipt with 4,484 input and 15 output tokens, one READY answer and no tool calls. This checks service integration only.
- Strict OpenSpec validation passed. The change-local casebook describes the current launch-specific `/verify` behavior. The earlier provisioning record in the design remains historical.

## Scenario and implementation checks

| Cases | Result and evidence |
| --- | --- |
| CWR-01, CWR-07 | Passed. Catalog initialization, normalized conflicts, revision checks, disabling and two-tab editing are covered in `tests/test_workflow_definitions.py` and the browser suite. `tests/test_conductor_fixture.py` withdrew the grant, hid the referenced Agent and removed the handler independently. Each rejected a stale launch with zero queued work. Restoration made the target discoverable again. |
| CWR-02 | Passed. The same eligibility check runs during discovery and launch. A separate invitation probe confirmed that Guest could read the shared result only after invitation and gained no catalog access. Cross-workspace launch and unauthorized administration were denied. |
| CWR-03 through CWR-05 | Passed. Browser tests covered keyboard selection, actual paste, dismissal, mobile layout, locale changes, stale choices and explicit submission. The independent inventory handler returned 7 with one model receipt, zero selection calls and zero external operations in both profiles. Invalid quantities and ambiguous selectors stopped before dispatch. |
| CWR-06 | Passed. The tracked link returned to its original thread outside a named launch. Controlled external messages and tool records did not dispatch work. `tests/test_workflow_routing.py` checked the original text and exact extracted input on both assignments. |
| CWR-08 | Passed. The manual and named paths used the same assignment factory and dispatch transaction. Both retained the updated Reader model and version, two ordered slots, node instructions, read-only lookup and per-launch criterion. Each successful launch had three model receipts. Permanent failure and an empty second report preserved the first report and skipped consolidation. |
| CWR-09 | Passed. A dropped confirmation, two concurrent retries, rename, disable, reopened API, access removal and pre-commit fault were exercised. Replays returned one original launch. Conflicts and revocation were rejected. The forced failure left no queued work. |
| CWR-10 | Passed. The Worker resumed the second slot after a question and a definition edit. Four model receipts covered two initial assignments, one resumed assignment and one consolidation. Disabling the lookup removed it from both later claims. The original kept two slots and revision 1. New work used one slot and revision 2. Browser tests covered the linked question, uninvited user, failed reply stage, surviving sibling and localized launch method. |
| CWR-11, CWR-12 | Passed. Explicit assignments, literal replies, name collisions, ordinary routing and failed selection recovery were exercised against the API and Worker. `tests/test_route_recovery.py` verified the retry kept the original candidate versions. |
| CWR-13 | Passed in isolation. An administrator created the reference definition twice with one resulting identity and no launch. A fresh quoted request used Reader, General Agent and Checker. After rename, disable and restart the original revision and three model receipts were still available. Outsider saw no definitions. |

## Coherence and scope

Inspected `src/agentos/workflow_routing.py`, `src/agentos/static/workflow-picker.js`, the catalog and the routing prompt. Selection is independent of the two example domains. The default registry rejected the fixture type. The fixture uses the product API, queue, Worker, model transport interface and store with synthetic provider data. It does not perform external repository operations.

The casebook was exercised through automated browser, API, database and Worker checks. Individual combinations of every language, viewport and injected fault were not repeated by hand. No production configuration was recreated, no live grants were revoked and no external writes or live fault injection were attempted. The earlier designated-workspace rollout is recorded in `design.md`.
