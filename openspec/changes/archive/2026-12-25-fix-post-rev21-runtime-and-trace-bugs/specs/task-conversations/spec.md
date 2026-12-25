# Spec Delta

## MODIFIED Requirements

### Requirement: Execute Turn-0 pre-flight decision routing, sticky tool promotion, and effort selection

When a workspace default `kind="decision"` connection is active, Turn-0 execution SHALL use structured `choice` and `noul` questions in one batched request to route unmentioned tasks, pre-promote up to five deferred MCP tools stickily across resumptions and monotonically across later turns, select initial `reasoning_effort` when left automatic, and pre-identify matching bound skills with direct `read_file` guidance on both brand-new threads and subsequent turns.

#### Scenario: Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn

- **WHEN** a member submits an unmentioned task to a workspace with an active `gemini-decision-2` connection and an Agent binding deferred MCP tools, bound workspace skills, and `reasoning_enabled=true` with automatic `reasoning_effort`, the Run resumes from a checkpoint, and the member later posts a second user prompt in the same thread
- **THEN** `choice` routing selects the matching eligible Agent, the single Turn-0 pre-flight request promotes up to five deferred MCP tools (`noul >= 0.55`), selects `reasoning_effort`, and highlights matching bound `/skills/main/<name>/SKILL.md` paths (`noul >= 0.60`) via a tail supplement on the initial Turn-0 user message (`checkpoint_ref` unset) as well as later turns without mutating `system_prompt` or adding extra HTTP requests, checkpoint resume reuses the persisted state, and Turn 2 monotonically unions newly promoted tools while keeping subagent `/shared/` patch keys turn-unique.

### Requirement: Review, edit, or reject gated tool calls before execution

When a Run hits tool calls gated by the Agent version's `approval_policy`, the Worker SHALL save a `kind="tool_approval"` checkpoint and pause (`waiting`). Authorized thread members MAY approve, edit JSON arguments (keeping the tool name), or reject each call via `POST /api/threads/{thread}/tool-approval` to resume, whereas plain message replies targeting that `question_id` SHALL fail with HTTP 409 (`tool_approval_required`).

#### Scenario: Approve, edit arguments, and reject gated tool calls in one batch

- **WHEN** an Agent version configured with `approval_policy="sandbox_and_writes"` proposes two gated tool calls in a single turn, a client first attempts to answer the pending `tool_approval` `question_id` via `POST /api/threads/{thread}/messages`, and an authorized thread member then edits the JSON arguments of the first call and rejects the second call with feedback via `POST /api/threads/{thread}/tool-approval`
- **THEN** the Run pauses into `waiting` before dispatching either tool, the plain message reply fails with HTTP 409 (`tool_approval_required`) without consuming the checkpoint or stranding the question, `POST /api/threads/{thread}/tool-approval` rejects tool-name substitution or malformed non-object JSON with HTTP 422 and stale `question_id` replays with HTTP 409, the resumed Worker executes only the first call using the reviewer-edited arguments while returning a rejection notice for the second call without executing it, and the completed Run publishes the final reply.

### Requirement: Draft read-only plans in Plan mode before executing mutations

Submissions MAY set `execution_mode` (`act` or `plan`, defaulting to `act` for new turns and inheriting the paused Run's mode on question answers or automatic continuations). In `plan` mode, the Worker SHALL restrict main and `general-purpose` scopes to read-only tools, `write_todos`, and `ask_user`, avoid `delegated_to_lead` peer cancellation in `stage_plan`, and block all writes until approved in `act` mode.

#### Scenario: Inspect repository context in Plan mode and approve execution in Act mode

- **WHEN** a member switches the composer to `Plan` mode (without leaving `#router` or `#agents/<id>` stuck in `Plan` for unrelated future tasks), submits a single-Agent or multi-Agent request on Agents granted full write, deferred MCP, and collaboration capabilities, answers an intermediate `ask_user` prompt during planning, reviews the resulting plan reply, and clicks **Approve & Execute Plan**
- **THEN** every `Plan` segment (including the resumed Run after `ask_user`, peer continuations, and multi-Agent `stage_plan` stages where omitted peers are not cancelled as `delegated_to_lead`) exposes and permits only read-only tools plus `write_todos` and `ask_user` (blocking any attempted mutating call with zero side effects), the completed plan reply displays an **Approve & Execute Plan** action, and clicking it switches the thread submission to `execution_mode="act"` so the resumed Run executes the approved mutations on the existing thread checkpoint.
