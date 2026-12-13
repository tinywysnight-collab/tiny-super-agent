# Tasks

Use the [manual end-to-end cases](testcases.md) for each group. Capture the failing case before changing runtime behavior. The initial controls in `tests/test_builtin_harness_contract.py` characterize the [frozen baseline](baseline.md). The [Apply record](implementation.md) separates regression results from the release decision. A checked comparison task records the experiment, even if the comparison rejects promotion.

## 1. Establish a reproducible baseline

- [x] 1.1 Freeze the current Worker, dependency and fixture digests and trial settings. Run both no-Skill fixtures and record source support, omissions, usage and elapsed time in a baseline report (BH-01, BH-09).
- [x] 1.2 Inspect parent and child middleware and list every proposed override alongside its native equivalent, observed gap and regression case. Verify a direct answer needs exactly one physical model request (BH-01, BH-02).
- [x] 1.3 Capture the existing same-name receipt and two-child concurrency controls. Prove the local serialization difference with a bounded two-child start barrier and record the observed order (BH-05, BH-10).

## 2. Configure the native execution path

- [x] 2.1 Keep one Deep Agents invocation per dispatch and verify the actual model, tool and Skill scope in parent, local child and configured Agent requests, including a denied capability (BH-01, BH-02).
- [x] 2.2 Exercise direct, delayed and declined delegation at different effort settings. Verify that no forced planning call, domain-specific branch or permission change occurs (BH-01, BH-10).
- [x] 2.3 Restore overlap for eligible local children with isolated state and enforceable read-only effects. Test reverse completion, cancellation, mixed writes and serial interrupt recovery with distinct step IDs (BH-02, BH-05, BH-10).
- [x] 2.4 Retain bounded isolated queues and workspace delegation. Verify available-Worker limits, rejected targets, failure reporting, one parent wake-up and one synthesis using queue tests and the casebook (BH-06, BH-10).

## 3. Preserve context and evidence

- [x] 3.1 Configure one history policy for parent and child graphs. Replace the empty override and competing adapter reduction together. Inspect actual requests on both model sizes and fallback for complete exchanges, prefix stability and output headroom (BH-03, BH-04).
- [x] 3.2 Keep deterministic clearing free of model calls. Test bounded, metered semantic reduction, missing usage, timeout and rate-limit degradation with no recursion or finalization summary (BH-04, BH-07).
- [x] 3.3 Reopen authorized source windows from saved files, transcripts and child receipts. Verify fresh versus repeated coverage, missing passages, revoked access and preserved counterevidence after compaction (BH-03, BH-06, BH-08).
- [x] 3.4 Verify changing sources can advance collection while stale work stops once. Check the single tool-free finish, valid requested format and failure reason with controlled responses (BH-07).

## 4. Observe and recover execution

- [x] 4.1 Correlate framework activity and middleware with durable call identities. Verify two same-name calls, repeat delivery and new attempts across refresh, including usage and unknown counts (BH-05).
- [x] 4.2 Validate localized activity and log output with browser tests. Check historical records, unauthorized access, clock accuracy, safe errors and unchanged reply text (BH-05, BH-07).
- [x] 4.3 Restore an earlier checkpoint on a new Worker. Test a pending answer, expired lease, stale completion, revoked source, ambiguous write and returned child reports without duplicate publication (BH-06).

## 5. Verify high-risk deliverables automatically

- [x] 5.1 Persist trusted risk signals across delegation and recovery. Test designated read-only work, approved work, attempted writes and ordinary one-call answers without a composer override (BH-01, BH-11).
- [x] 5.2 Apply the native read-only grader to the exact high-risk draft and authorized evidence. Test counterevidence, revoked access, clipped input, physical request limits, duplicate notifications and recovery without side-effect replay (BH-08, BH-11).
- [x] 5.3 Surface only material exceptions beside the answer, with safe localized execution log details. Verify clean success, failed and inconclusive checks, no leaked data, exact JSON and no additional control in the composer (BH-05, BH-11).

## 6. Decide whether to change defaults

- [x] 6.1 Add the replacement-rule fixture and restricted-source control. Compare the clipped and source-backed evaluator views with the independent key and record grading overhead separately (BH-08).
- [x] 6.2 Run matched trials in alternating order. Compare like-for-like direct and delegated runs, and prove the gate rejects a faster unsupported answer or unmatched work (BH-09, BH-10).
- [x] 6.3 Run the project checks in `AGENTS.md`, isolated browser and live acceptance. Document retained extensions and rollback steps, record the evidence and unexecuted cases for BH-01 through BH-12, and keep defaults unchanged if a required gate fails (BH-06, BH-09, BH-12).

## 7. Reapply from the framework control

Sections 1–6 describe the first experiment. Recheck the affected behavior against the revised [manual cases](testcases.md) below before claiming equivalence.

- [x] 7.1 Run the installed factory without platform hooks and capture the direct answer, virtual file round trip, triggered summary and child overlap. Add a reproducible control (BH-13).
- [x] 7.2 Use the shipped optional planning tool, tool-call repair and local child stack. Check tool exposure, one-call direct answers, working plans and protected writes (BH-01, BH-10, BH-14).
- [x] 7.3 Separate platform observation and ordering from native filesystem handling. Remove redundant file overrides and verify receipt identity, saved evidence, isolation and recovery (BH-03, BH-05, BH-06, BH-14).
- [x] 7.4 Mount authorized Skill releases for native discovery and on-demand reads in both scopes. Remove the candidate's custom reader and prompt index. Test denial and immutability (BH-02, BH-15).
- [x] 7.5 Exercise stock history reduction, then use public configuration for the candidate and delete redundant compaction. Recheck the effective model window, late corrections, prior summary references, oversized inputs, authorization, metering and forced finish (BH-03, BH-04, BH-07, BH-16).
- [x] 7.6 Re-run project checks and isolated candidate smoke tests. Check raw first requests for unintended continuation instructions and compare actual child receipts with the requested mode. Record the factory differences, justified extensions, grader and recovery controls, missing trials and rollout decision. Keep the default when release evidence is incomplete (BH-01, BH-08 through BH-16).

## 8. Use automatic history limits

- [x] 8.1 Remove the history control and request field from both editor languages. Test creation, editing and fallback selection (BH-17).
- [x] 8.2 Remove the API and database setting. Exercise fresh initialization, upgrades, repeated startup and fallback preservation (BH-17).
- [x] 8.3 Use the installed factory trigger with the active context window, remove the Worker setting lookup and recheck model, history and migration regressions (BH-04, BH-16, BH-17).
