# Spec Delta

## ADDED Requirements

### Requirement: Execute Turn-0 pre-flight decision routing, sticky tool promotion, and effort selection

When a workspace default `kind="decision"` connection is active, Turn-0 execution SHALL use structured `choice` and `noul` questions to route unmentioned tasks, pre-promote up to five high-probability deferred MCP tools into `allowed_eager_wires` stickily across checkpoint resumptions, and select initial `reasoning_effort` when enabled and unspecified.

#### Scenario: Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn

- **WHEN** a member submits an unmentioned task to a workspace with an active `gemini-decision-2` connection and an Agent binding deferred MCP tools with `reasoning_enabled=true` and no explicit per-message `reasoning_effort`, and the Run later resumes from a checkpoint
- **THEN** `choice` routing selects the matching eligible Agent with calibrated confidence, Turn-0 pre-flight promotes at most five deferred MCP tools (`noul >= 0.55`, sorted deterministically) into eager callable tools from Turn 0 and reuses the exact persisted set on checkpoint resume without mutating `tools[]` mid-run, and selects an initial `reasoning_effort` tier.

### Requirement: Verify side-effect claims against recorded tool receipts before final completion

When an Agent with mutating tools produces a final reply and a workspace default `kind="decision"` connection is active, pre-finish verification SHALL check whether the reply claims completed external mutations that lack matching successful tool receipts and prompt one corrective self-check before publishing.

#### Scenario: Catch an unbacked mutation claim while passing honest status reports

- **WHEN** an Agent enabled for mutating MCP or file tools drafts a final reply claiming it created or updated an external resource despite zero successful mutating tool receipts in the Run
- **THEN** the decision check flags the unbacked side-effect claim (`noul >= 0.75` and low receipt-alignment `score`) and returns corrective feedback to the model once before completion, whereas replies that accurately report read-only findings or tool failures publish immediately.
