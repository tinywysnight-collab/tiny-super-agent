# Spec Delta

## ADDED Requirements

### Requirement: Review, edit, or reject gated tool calls before execution

When a Run encounters one or more tool calls gated by the executing Agent version's `approval_policy`, the Worker SHALL persist a `kind="tool_approval"` checkpoint entry carrying the proposed tool calls and release the Worker slot (`waiting`). Authorized thread participants MAY approve, edit JSON arguments (preserving the locked tool name), or reject each call via `POST /api/threads/{thread}/tool-approval`, resuming the Run from its saved checkpoint.

#### Scenario: Approve, edit arguments, and reject gated tool calls in one batch

- **WHEN** an Agent version configured with `approval_policy="sandbox_and_writes"` proposes two gated tool calls in a single turn, and an authorized thread member edits the JSON arguments of the first call and rejects the second call with feedback via the thread approval card
- **THEN** the Run pauses into `waiting` before dispatching either tool, `POST /api/threads/{thread}/tool-approval` rejects tool-name substitution or malformed non-object JSON with HTTP 422 and stale `question_id` replays with HTTP 409, the resumed Worker executes only the first call using the reviewer-edited arguments while returning a rejection notice for the second call without executing it, and the completed Run publishes the final reply.

### Requirement: Draft read-only plans in Plan mode before executing mutations

Task and thread message submissions MAY specify `execution_mode` (`act` or `plan`, defaulting to `act`). During an `execution_mode="plan"` Run, the Worker SHALL restrict both the main Agent and `general-purpose` helper strictly to read-only inspection tools, `write_todos`, and `ask_user`, blocking all file, sandbox, image, and external write tools until a member approves execution in `act` mode on the same thread.

#### Scenario: Inspect repository context in Plan mode and approve execution in Act mode

- **WHEN** a member switches the composer to `Plan` mode, submits a request on an Agent granted full write and external capabilities, reviews the resulting plan reply, and clicks **Approve & Execute Plan**
- **THEN** the `Plan` Run exposes and permits only read-only tools plus `write_todos` and `ask_user` (blocking any attempted mutating call with zero side effects), the completed plan reply displays an **Approve & Execute Plan** action, and clicking it switches the thread submission to `execution_mode="act"` so the resumed Run executes the approved mutations on the existing thread checkpoint.

## MODIFIED Requirements

### Requirement: Stream live assistant answer drafts in the conversation view and parallelize read-only tools

While an Agent run is in flight, authorized thread viewers SHALL see redacted `60ms`-throttled live answer deltas and active/completed live tool progress pills stream inside the timeline and vanish immediately per run once persisted, paused, or cancelled, and intra-turn `read_only=true` external or MCP calls SHALL overlap concurrently after preceding mutating calls while mutating calls wait on prior calls.

#### Scenario: Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel

- **WHEN** an authorized member opens `#thread/<id>` while an Agent streams visible answer text and invokes two `read_only=true` external or MCP tools alongside mutating tools in a turn
- **THEN** `#messages` displays the live streaming draft and live tool activity pills attributed to the executing Agent (even on tool-only turns prior to answer prose) without altering persisted `<article>` message counts until final commit, and the two `read_only=true` tool calls overlap concurrently while `read_only=false` calls preserve write barriers.

#### Scenario: Clear completed or cancelled per-run streaming drafts during multi-Agent handoffs

- **WHEN** Agent A finishes a reply and hands off to Agent B so the thread remains in `running` state, or a user cancels an in-flight run from the API before a terminal Worker frame arrives
- **THEN** Agent A's live streaming draft disappears as soon as Agent A's persisted reply or terminal run state arrives without leaving a duplicate draft bubble while Agent B continues streaming.
