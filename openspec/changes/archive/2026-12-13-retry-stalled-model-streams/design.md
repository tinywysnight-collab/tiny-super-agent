# Design

## Context and goals

The Deep Agents graph asks a LangChain chat model for one complete decision. The HTTP adapter assembles event stream deltas locally. It only builds the assistant message and hands tool calls to the graph after completion. A timed-out buffer has no external effects. An entire graph turn can include already completed business operations.

## Decisions

1. Determine eligibility where the adapter can distinguish an open event stream from an already terminal or rejected response. Keep the existing stall error code. Never return, concatenate or log dropped fragments. A stalled call starts again from the last accepted messages.
2. Keep one retry owner in `MeteredChatModel._complete_turn`. Deep Agents continues to own graph state, history projection, middleware and tool dispatch. Adding another ModelRetryMiddleware around this model would restart its transport counters and could repeat graph work. The existing limit is three physical attempts per connection with a 30-second retry window, jitter and pinned fallback where configured. Each started attempt retains its own read timeout.
3. Reuse the stream receipt collector and usage recorder for incomplete sends. The failure and any usage share one request ID. No action is attributed to that receipt. Reuse the ledger for unreported input, including partial usage without an input count. Recompute guidance and check admission again before each replacement, including the first send on fallback. Keep the existing evidence, lease, budget and cooldown checks.
4. Apply the change to ordinary collection decisions regardless of task, model or tool. Keep structured responses, the reserved final answer, semantic compaction, Grader transport and draft revision under their separate existing controls. Do not retry a completed or refused stream while waiting for trailing metadata.

## Risks and trade-offs

Regeneration can cost additional tokens and the provider may choose a different next action. A timeout does not prove provider-side cancellation. Charge or reserve both attempts, make discarded attempts visible and test that only a completed decision can execute. The recovery boundary is the Worker buffer. A future adapter that publishes deltas must make a separate delivery decision before enabling replay.
