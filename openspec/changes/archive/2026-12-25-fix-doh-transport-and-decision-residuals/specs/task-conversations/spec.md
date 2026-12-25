# Spec Delta

## MODIFIED Requirements

### Requirement: Execute Turn-0 pre-flight decision routing, sticky tool promotion, and effort selection

When a workspace default `kind="decision"` connection is active, Turn-0 execution SHALL use structured `choice` and `noul` questions to route unmentioned tasks, pre-promote up to five high-probability deferred MCP tools into `allowed_eager_wires` stickily across checkpoint resumptions and monotonically across subsequent user turns in the same thread, and select initial `reasoning_effort` when enabled and left on automatic selection.

#### Scenario: Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn

- **WHEN** a member submits an unmentioned task to a workspace with an active `gemini-decision-2` connection and an Agent binding deferred MCP tools with `reasoning_enabled=true` and automatic (`""` / omitted) per-message `reasoning_effort`, the Run resumes from a checkpoint, and the member later posts a second user prompt in the same thread needing additional deferred MCP tools
- **THEN** `choice` routing selects the matching eligible Agent with calibrated confidence, Turn-0 pre-flight promotes at most five deferred MCP tools (`noul >= 0.55`, sorted deterministically) into eager callable tools and reuses the exact persisted set on checkpoint resume without mutating `tools[]` mid-run, the second user turn monotonically unions newly promoted tools onto the prior branch set while evaluating `reasoning_effort` for the new turn, and subagent `/shared/` patch idempotency keys remain unique across turns even when a provider reuses `tool_call_id` values.

### Requirement: Verify side-effect claims against recorded tool receipts before final completion

When an Agent enabled for file or external mutating tools produces a final reply and a workspace default `kind="decision"` connection is active, pre-finish verification SHALL exclude read-only Agents and internal coordination tools (`write_todos`, `send_update`, `sleep`), aggregate completed mutating receipts across the Run's continuation lineage, and prompt one corrective self-check when a reply claims unbacked mutations.

#### Scenario: Catch an unbacked mutation claim while passing honest status reports

- **WHEN** an Agent enabled for mutating MCP or file tools updates `write_todos` during execution and drafts a final reply claiming it created or updated an external resource despite zero successful mutating tool receipts across the Run lineage, versus a read-only Agent completing an analysis or a resumed Run referencing a mutation completed before `ask_user`
- **THEN** the decision check still flags the unbacked side-effect claim despite `write_todos` receipts (`noul >= 0.75` and low receipt-alignment `score`) and returns corrective feedback once before completion, whereas read-only Agents skip the decision check with zero extra calls and resumed Runs recognize prior mutating receipts from the same Run lineage.
