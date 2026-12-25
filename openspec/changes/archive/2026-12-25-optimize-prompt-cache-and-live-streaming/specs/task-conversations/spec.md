# Spec Delta

## ADDED Requirements

### Requirement: Stream live assistant answer drafts in the conversation view and parallelize read-only tools

While an Agent run is in flight, authorized thread viewers SHALL see redacted live answer deltas (and optional collapsible reasoning previews) stream directly inside the conversation timeline before replacing them cleanly with the persisted reply on completion, and intra-turn external or MCP tool calls declared `read_only=true` SHALL execute concurrently while mutating calls remain serialized.

#### Scenario: Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel

- **WHEN** an authorized member opens `#thread/<id>` while an Agent streams visible answer text and invokes two `read_only=true` external or MCP tools alongside mutating tools in a turn
- **THEN** `#messages` displays the live streaming draft attributed to the executing Agent without altering persisted `<article>` message counts until final commit, and the two `read_only=true` tool calls overlap concurrently while `read_only=false` calls serialize in request order.
