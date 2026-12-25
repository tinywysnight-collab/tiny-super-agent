# Spec Delta

## MODIFIED Requirements

### Requirement: Execute Turn-0 pre-flight decision routing, sticky tool promotion, and effort selection

When a workspace default `kind="decision"` connection is active, Turn-0 execution SHALL use structured `choice` and `noul` questions in one batched request to route unmentioned tasks, pre-promote up to five deferred MCP tools stickily across resumptions and monotonically across later turns, select initial `reasoning_effort` when left automatic, and pre-identify matching bound skills with direct `read_file` guidance.

#### Scenario: Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn

- **WHEN** a member submits an unmentioned task to a workspace with an active `gemini-decision-2` connection and an Agent binding deferred MCP tools, bound workspace skills, and `reasoning_enabled=true` with automatic `reasoning_effort`, the Run resumes from a checkpoint, and the member later posts a second user prompt in the same thread
- **THEN** `choice` routing selects the matching eligible Agent, the single Turn-0 pre-flight request promotes up to five deferred MCP tools (`noul >= 0.55`), selects `reasoning_effort`, and highlights matching bound `/skills/main/<name>/SKILL.md` paths (`noul >= 0.60`) via a tail supplement without mutating `system_prompt` or adding extra HTTP requests, checkpoint resume reuses the persisted state, and Turn 2 monotonically unions newly promoted tools while keeping subagent `/shared/` patch keys turn-unique.
