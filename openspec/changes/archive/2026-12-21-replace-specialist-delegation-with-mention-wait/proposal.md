# Proposal

## Why

Today an Agent that hands work to a peer finishes its turn before the peer replies. Letting the caller wait and use those replies removes the need to maintain a second list of collaborators in the Agent editor.

## What Changes

- Add optional boolean `wait` to `mention_agent`. Omitting it or setting it to `false` keeps the current handoff after the sender finishes. With `true`, schedule peers at the call, suspend the caller without occupying a Worker, and return each outcome to that call. Both sequential and parallel modes work.
- For example, Architect can ask Security Reviewer and Perf Reviewer to check a proposal, use their answers to revise it, then reply. Their work remains attributable and visible in the thread. A peer can ask the member a question without turning the caller's internal wait into another question.
- **BREAKING** Remove the workspace specialist picker from Agent creation, editing and details. Retire the `delegate_ids` option for new definitions and bindings. Keep the built-in `task` helper `general-purpose` under its existing grant. Members choose collaborators in the thread.
- Preserve previously pinned specialists and interrupted work. Never enroll a former specialist in a thread automatically. Keep per-Agent versions, tools, checkpoints, execution identity, receipts and budgets separate.
- Show waiting, partial outcomes, cancellation and continuation in both supported interface languages. Prevent duplicate dispatch, duplicate continuation and circular waits.

## Capabilities

### New Capabilities

- `peer-result-waits` owns the contract for a suspended tool call, its dependencies, result delivery and recovery across Workers. It builds on the roster and work items in the preceding `add-multi-agent-threads` change.

### Modified Capabilities

- `agent-configuration` retires configurable workspace specialists and defines the compatibility boundary for existing bindings.
- `agent-context` distinguishes thread peer discovery from the built-in helper and legacy specialists.
- `interface-localization` identifies the waiting caller, actual questions and continuation in English and Simplified Chinese.

## Impact

The Worker, PostgreSQL queue and checkpoints, Agent API, thread and Agent screens, execution log, usage and existing test fixtures change together. Clients sending nonempty specialist lists must switch to explicit thread enrollment. The [multi-Agent baseline](../../specs/multi-agent-threads/spec.md) was archived on 2026-12-20. This change can be tested independently of the Kubernetes deployment. No sandbox, Kubernetes deployment, workflow designer, new queue service or automatic migration of private collaborators is included.

Review the [wait contract](specs/peer-result-waits/spec.md), [Agent configuration](specs/agent-configuration/spec.md), [discovery rules](specs/agent-context/spec.md) and [localized interface](specs/interface-localization/spec.md). The [design](design.md), [tasks](tasks.md) and [manual cases](testcases.md) describe implementation and acceptance.
