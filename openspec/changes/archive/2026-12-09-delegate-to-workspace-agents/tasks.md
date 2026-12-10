# Tasks

## 1. Persist delegated assignments

- [x] 1.0 Support optional versioned delegate IDs on Agent creation and update, expose them in the editor and restrict runtime candidates and commits to the selected authorized intersection. Verify empty legacy versions, version changes, sharing a child across parents, rename and invalid, self or foreign references.

- [x] 1.1 Start with failing store tests against new and pre-change SQLite databases. Add parent task and batch links, atomic lease-checked child creation, version/model binding, and root-only listings. Verify replay creates one child per assignment, old standalone tasks still open, and a suspended parent releases the slot.
- [x] 1.2 On child termination, enqueue the original parent's synthesis once when all children are terminal. Cover competing terminal writers, stale leases, Worker replacement, a child waiting for input, and supplements sent to the parent.

## 2. Delegate and synthesize in the production Worker

- [x] 2.1 Add failing graph tests, then expose workspace-delegation to the accepting Agent alongside its direct reply path. Offer only children configured on the bound parent version that the requester may dispatch, validate the selected IDs and assignments, and persist the accepted batch. Verify a greeting creates no child and a compound request can select two configured specialists with a single Router dispatch.
- [x] 2.2 Execute each child on its bound version with its own tool authorization and checkpoint. Cover Agent rename or version publication after dispatch, inherited user-authorized repository targets, and denied out-of-scope tool or repository requests. Retain the existing tests for inline helper permissions.
- [x] 2.3 Implement parent synthesis using accepted child results and evidence. Test both complete and partial outcomes on the original thread, original model and tool attribution, deduplicated usage and cost across child, parent and workspace totals.

## 3. Continue in the parent thread

- [x] 3.1 Extend the thread API and workspace notifications with child statuses, results, detail links and active question IDs. Cover root membership for owner, invited member and nonmember, later invitations, two simultaneously waiting children, and a retried answer through the parent.
- [x] 3.2 Add the create/edit child multi-select and child progress, question replies and drill-down to the English and Simplified Chinese thread views. Cover a single Router card, multiple windows, refresh, locale switching, free text and option submission with browser regressions. Document the parent and child flow in the workspace guide.

## 4. Run the end-to-end acceptance

- [x] 4.1 In a fresh workspace with one Worker and GLM-5.4, address only the Project Agent. Verify the GitHub child finishes a real Flask README read while the Weather child waits, restart the Worker, reply with the Simplified Chinese spelling of Shanghai from the parent, and check one consolidated answer, its source, current weather receipt and usage. Run the repository's locked dependency, lint, type, coverage, browser, build and strict OpenSpec checks.

## 5. Resolve the verification findings

- [x] 5.1 Handle a model turn that requests delegation together with clarification or authorized direct work. Preserve the assignments, question and normal tool authorization. Regress the mixed turn with the production graph.
- [x] 5.2 Ground the successful parent reply in accepted child evidence. Cover a parent that contradicts the observed temperature and omits the sourced README result, and check the actual README finding in live acceptance.
- [x] 5.3 Show a child's accepted reply on its parent card across windows and after refresh. Cover a member's reply before the replacement result arrives.
- [x] 5.4 Run fresh GLM-5.4 single-Worker acceptance, the project checks, and OpenSpec verification of the resolved findings.

## 6. Resolve the second verification findings

- [x] 6.1 Check delegated README findings against the recorded document. Cover fabricated and documented installation steps and the scope of a truncated receipt.
- [x] 6.2 Preserve a member's repository authorization and the accepted batch when a parent answers its own clarification or resumes synthesis after another interrupt. Cover one read, retained child work, and restart.
- [x] 6.3 Include the member-confirmed title or format in the published parent answer alongside verified facts. Cover a contradictory model reading and a resumed mixed turn.
- [x] 6.4 Document and exercise a failed business-tool receipt and simultaneous child questions with a retried submission in the manual end-to-end cases.
- [x] 6.5 Re-run single-Worker live GLM-5.4 acceptance and project checks and verify the findings before archive.

## Manual acceptance coverage

The [manual end-to-end casebook](testcases.md) gives the procedure and evidence for each case. Historical executions are recorded in [the verification report](verification.md).

| Task | Manual cases |
| --- | --- |
| 1.0 | DEL-02 |
| 1.1 | DEL-01, DEL-02, DEL-08 |
| 1.2 | DEL-01, DEL-05, DEL-08 |
| 2.1 | DEL-01, DEL-02 |
| 2.2 | DEL-02, DEL-03, DEL-08 |
| 2.3 | DEL-01, DEL-03, DEL-04 |
| 3.1 | DEL-01, DEL-05 |
| 3.2 | DEL-01, DEL-02, DEL-05 |
| 4.1 | DEL-01 |
| 5.1 | DEL-03, DEL-06 |
| 5.2 | DEL-03, DEL-07 |
| 5.3 | DEL-01, DEL-05 |
| 5.4 | DEL-01, DEL-08 |
| 6.1 | DEL-03, DEL-08 |
| 6.2 | DEL-06 |
| 6.3 | DEL-03, DEL-07 |
| 6.4 | DEL-04, DEL-05 |
| 6.5 | DEL-01, DEL-08 |
