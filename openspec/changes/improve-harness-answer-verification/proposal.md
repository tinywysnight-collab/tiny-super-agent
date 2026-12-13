# Proposal

## Why

The original native harness skipped its rubric when the combined results exceeded 114,000 characters or overflowed the transcript. It also discarded the native revision request and did not check open plan items or task-specific acceptance criteria. A short answer can depend on two distant passages in a much larger source. The Worker needs a way to check both without sending the entire source or repeating the original operation.

## What Changes

- Give the built-in high-risk evaluator a bounded, local search over complete accepted receipts when inline grading cannot fit.
- Require evidence for the answer and check contrary observations. Keep missing, clipped, unauthorized and ambiguous outcomes explicit.
- Preserve the immutable high-risk path and two physical requests per evaluation. Use the installed Deep Agents rubric for one bounded correction and recheck on eligible read-only work.
- Check the native todo list at delivery. Apply role-specific checks automatically to review workflows, with optional task criteria and a local counterevidence tool. Ordinary work without criteria or unfinished plans stays on its existing path.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains task-level native feedback, plan checks and read-only verification of large accepted evidence sets for the experimental built-in harness.

## Impact

Changes affect the Worker verifier and isolated regression tests. The change builds on the native evaluation path in `redesign-built-in-agent-harness`. The API stores optional task criteria and the workflow form exposes them. No new external tools, provider writes, parallel harness or default rollout are required.
