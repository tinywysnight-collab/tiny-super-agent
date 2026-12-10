# Proposal

## Why

The second AgentOS review found that an exception in one run can stop a Worker, and that a README follow-up can return outdated instructions or silently drop another requested task. Weather reuse also depends on how the Worker receives its tool callable. These issues affect the reliability of a single Worker serving multiple threads.

## What Changes

- Isolate failures of claimed runs, including a checkpoint whose pending question has no matching answer. Preserve a safe failure reason and allow the Worker to claim the next task.
- Honor the user's choice of a saved or fresh README independently of which other tasks they ask the Agent to perform.
- Deliver a grounded README answer and the result of another enabled tool in the same thread when requested together.
- Preserve same-run forecast reuse for city aliases when the weather dispatcher is wrapped.

## Capabilities

### Modified Capabilities

- `task-conversations` gains acceptance criteria for isolating run failures and mismatched checkpoint answers.
- `agent-configuration` gains acceptance criteria for README source selection, compound tool requests and weather reuse across equivalent locations.

## Impact

The Python Worker, its Deep Agents model and tool adapters, task diagnostics, and their regression tests are affected. The change addresses B1/N1 and N2–N4 from the [second review](../../../../REVIEW-2026-12-09.md#new-findings-from-the-changed-code).
