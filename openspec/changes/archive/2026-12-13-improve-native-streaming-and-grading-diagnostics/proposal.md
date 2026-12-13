# Proposal

## Why

In run `c7c137b21b6d47a599edc463fbc38972`, a native correction produced meaningful output through 299.981 seconds, then failed at 300.002 seconds with time left in the task. A terminal warning could not explain which checks had triggered the revision, or distinguish time to reasoning from time to answer text.

## What Changes

- Use a 60-second first-output limit and 120-second idle limit for streamed native Agent, grader and revision requests. Keep the enclosing task or stage deadline. Retire the independent 300-second limit on grading and revision streams.
- Record safe per-criterion outcomes from native rubric evaluations before a possible revision. Show localized reasons and suggested actions separately from the final delivery decision.
- Supply current time, input and context headroom at the end of each revision request. Preserve the original revision scope.
- Distinguish timing of streamed reasoning and answer text without storing either in diagnostics.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains consistent native stream handling, revision guidance and privacy-preserving execution details.

## Impact

Changes affect the shared model adapter, the existing Deep Agents rubric integration, task execution log, localizations, documentation and tests. No new model, task field, permission, external service, request allowance or dependency is needed.
