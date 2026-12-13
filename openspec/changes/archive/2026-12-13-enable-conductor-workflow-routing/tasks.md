# Tasks

Use the [manual casebook](testcases.md) for expected behavior and evidence. For each behavior, reproduce the gap with a failing test before implementing it. Use temporary databases, controlled providers and no live workspace credentials.

## 1. Workflow registry and catalog

- [x] 1.1 Define the trusted handler contract and test registration with an inventory implementation that accepts item counts. Verify a missing or invalid type cannot be published and that loading the inventory handler needs no business imports in routing. Document the registration boundary. (CWR-01, CWR-04)
- [x] 1.2 Add idempotent storage initialization, name normalization, immutable revisions and conditional edits. Test an existing database twice, including an empty catalog, stale saves, disabled names and Unicode collisions. (CWR-01, CWR-07)
- [x] 1.3 Add the session-scoped definition API with administrator writes, safe member summaries and current eligibility checks. Document the payloads and verify signed-out, cross-workspace and forged requests with API tests. (CWR-01, CWR-02, CWR-07)

## 2. Resolve and accept a new assignment

- [x] 2.1 Resolve the structured selector, fixed `/workflow` command and anchored English and Simplified Chinese instructions at new task intake. Test text-only submissions without picker state, multiword and quoted names, overlapping names, unknown targets, payload fidelity, unsupported options and mixed selectors without invoking a model. Verify saved names never become slash commands. Document accepted forms and correction messages. (CWR-03, CWR-04, CWR-05, CWR-06)
- [x] 2.2 Check accepted intent and membership before resolving current targets. Commit the original message, execution input, definition revision, scoped plan, queued event and assignments atomically. Test concurrent replays, cross-entry conflicts, changed selectors, revoked access and forced rollback. (CWR-07, CWR-09)
- [x] 2.3 Dispatch a validated workflow before existing source reuse and Agent shortcuts. Test a sole Agent, multiple Agents, ordinary routing recovery, explicit Agent IDs, thread replies and synchronized content with unchanged Agent candidates and accounting. (CWR-04, CWR-06, CWR-11, CWR-12)

## 3. Integrate handlers with execution

- [x] 3.1 Adapt the existing manual workflow to the handler contract. Share plan validation, preparation and launch between manual and named requests. Verify parity for repeated Agent slots, instructions, criteria, current model binding, allowed tools and suppressed verification after failure. Run `uv run pytest tests/test_review_workflow.py`. (CWR-08, CWR-10)
- [x] 3.2 Expose the accepted launch identity, safe progress and outcomes on the original participant-visible task. Test interruption and replacement against the accepted plan, current grants and actual receipts, including a failed stage. (CWR-02, CWR-08, CWR-10)
- [x] 3.3 Provide the isolated launcher `tests/conductor_workflow_fixture.py` and document its profiles, reset, fault controls and redacted ledger in its help. Exercise both registered types and inventory alone against real task intake and Workers. Verify the inventory path uses no business service or routing model and the production registry omits all fixture types. (CWR-01, CWR-04, CWR-07, CWR-09, CWR-10, CWR-11, CWR-12)

## 4. Workspace surfaces

- [x] 4.1 Add save, edit and disable actions to Workflows for administrators. Preserve the manual launch and show localized validation. Browser-test an unsent sample, a two-tab revision conflict and regular member visibility. Document setup in `README.md`. (CWR-01, CWR-02, CWR-08)
- [x] 4.2 Open optional, keyboard-accessible suggestions on `/workflow`. Support continued typing, pasting a complete multiline command and selecting a workflow before entering the task. Browser-test actual paste, dismissal, Enter selection, explicit send, mutually exclusive targets, locale changes, unsupported effort and stale choices at desktop and 390 px. Verify zero launches before send and one per valid submission. (CWR-03, CWR-04, CWR-05, CWR-06, CWR-07)
- [x] 4.3 Render one launch card, the accepted identity, handler progress, failure reason and thread link. Keep submitted intent across refresh, clear it on confirmed success and isolate drafts. Browser-test response loss, interrupted replies, access restrictions and links to the original task. Document invocation examples and retry behavior. (CWR-06, CWR-08, CWR-09, CWR-10, CWR-11, CWR-12)

## 5. Integration checks

- [x] 5.1 Run the implementation checks in `AGENTS.md`, including the route recovery, manual workflow and browser suites. Run the casebook against the isolated API and Workers, compare receipts and record outcomes, failures and any external checks that could not run. (CWR-01 through CWR-12)
- [x] 5.2 Inspect the shared selection code, prompts and picker for dependencies on specific workflows. Repeat the inventory-only run with the other adapter absent. Validate with `openspec validate enable-conductor-workflow-routing --strict` and confirm the documented setup and scenario links match the implementation. (CWR-04, CWR-08, CWR-12)
- [x] 5.3 Verify one-time provisioning in the isolated fixture. At rollout use the normal administrator create operation with the designated workspace's local `workflow-definitions/code-review.json`. Check the exact display name `code review`, both assignments and verifier. Confirm launch-specific criteria separately with `/verify`. Confirm one catalog entry, no automatic launch and no change to other workspaces. Keep private configuration out of the repository and report the actual rollout status separately. (CWR-13, provisioning steps only, [rollout record](design.md#provisioning-outcome-on-2026-12-12))
