# Spec Delta

## MODIFIED Requirements

### Requirement: Stream live assistant answer drafts in the conversation view and parallelize read-only tools

While an Agent run is in flight, authorized thread viewers SHALL see redacted live answer deltas stream inside the timeline and vanish immediately for each run once persisted, paused, or cancelled (including multi-Agent handoffs), and intra-turn `read_only=true` external or MCP calls SHALL overlap concurrently after any preceding mutating call while mutating calls wait on all prior calls.

#### Scenario: Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel

- **WHEN** an authorized member opens `#thread/<id>` while an Agent streams visible answer text and invokes two `read_only=true` external or MCP tools alongside mutating tools in a turn
- **THEN** `#messages` displays the live streaming draft attributed to the executing Agent without altering persisted `<article>` message counts until final commit, and the two `read_only=true` tool calls overlap concurrently while `read_only=false` calls wait for preceding reads and writes in request order and subsequent `read_only=true` calls wait for preceding writes.

#### Scenario: Clear completed or cancelled per-run streaming drafts during multi-Agent handoffs

- **WHEN** Agent A finishes a reply and hands off to Agent B so the thread remains in `running` state, or a user cancels an in-flight run from the API before a terminal Worker frame arrives
- **THEN** Agent A's live streaming draft disappears as soon as Agent A's persisted reply or terminal run state arrives without leaving a duplicate draft bubble while Agent B continues streaming.
