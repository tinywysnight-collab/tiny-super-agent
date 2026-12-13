# Design

## Context

The installed Deep Agents RubricMiddleware already returns structured evaluations and requests revision. The platform supplies authorized tools and admission. A shared decoder handles compatible streaming responses. The old fixed total timer could expire during healthy output, and the final decision alone could not reconstruct a prior failed criterion.

## Decisions

1. Use the existing timed stream reader for native model calls, including collection. Share the 60/120 second limits. Preserve the existing enclosing collection, finalization and task cancellation scopes. For grader and revision streams the remaining task time is the total bound. JSON-only grading keeps a 300-second upper bound. Semantic compaction keeps its separate 30/30/120 policy. Do not add a new scheduler or retry loop.
2. Track the first and latest nonblank reasoning and text offsets during stream assembly. Retain the existing overall output clock, including useful function arguments. Record interrupted receipts without publishing partial output or swallowing cancellation.
3. Use the existing native evaluation callback after checking criterion coverage, frozen names and evidence. Before requesting correction, persist a separate lease-checked grader_evaluation event with the physical request ID, round, native result and criterion flags. Request an optional controlled prefix on native gap fields. Only recognized reason codes, valid section numbers and delivered receipt numbers can enter the diagnostic. Render localized descriptions and action hints from fixed labels. Ignore arbitrary prose, names and model-supplied recommendations in public telemetry. Preserve original feedback privately for revision. Never use the prefix to decide whether a grade passes.
4. Use existing input balance, time and context helpers for a transient notice at the end of the revision request. Only this notice may differ on a timeout replacement. Keep task inputs and static instructions stable. Recompute full request cost before admission. All physical attempts remain attributable and restricted.
5. Distinguish a model assessment from the final platform decision. The existing verification event controls the answer and warning. The new event never grants access, resumes a correction or creates a new call. Keep the API and existing log compatible without schema changes.
6. Explicitly ask for the native GraderResponse tool. When the rubric is the only tool and the model responds with prose, reuse the existing missing_call receipt diagnostic. Leave structured-output recovery to the installed middleware under the same request ceiling. Only the actual graded request can receive a grader_evaluation event.

## Risks

Unknown reason formats must not leak arbitrary provider text or block evaluation. Show an unspecified reason in that case. Locators are model suggestions validated against available coordinates and do not establish correctness. Long generations still consume time and may exhaust the task's remaining allowance. First and last offsets can overlap across channels. They cannot measure billable token splits or hidden reasoning.
