# Design

## Context and goals

A native rubric invocation may spend one full provider response and stop with only a generic invalid-search marker. Keep the existing frozen task, native read-only tools, grading graph and per-round request allowance. Diagnose the actual rejection and let the model repair an eligible action once. Do not add a task-specific planner, search heuristic, model connection or retry loop.

## Decisions

1. Validate complete provider frames and inspect the whole batch at the current transport boundary, before SDK coercion or any tool dispatch. Separate terminal protocol, identity, mixed action, permission and closure failures from correctable omissions and schema violations. A batch containing a forbidden action must never be accepted by fixing an unrelated argument.
2. Use the installed LangChain ModelRetryMiddleware inside Deep Agents RubricMiddleware. Retry only a complete response explicitly marked for recovery. Leave ordinary filesystem misses, rubric coverage retries, structured verdict handling and draft revision to their current paths. Keep provider transport retries disabled.
3. Use the current model response receipt to persist a small allowlisted issue, round, count and optional position. A correction reservation links its request to the rejected receipt using grader_retry_for. Reconstruct the allowance from those durable events when a Worker resumes. Never count a response as an executed tool or fabricate a tool result.
4. Retry the original validated decision with a bounded hint at the end of the transient provider payload. Include its size in the context projection. Do not echo rejected text, arguments, paths, tool identifiers or reasoning. Recompute the available schemas, deadline and balances for the actual physical request. Closing instructions take precedence. Preserve the last affordable verdict.
5. Show rejection and actual correction independently in the execution log. Keep historical events without these fields readable. Only a valid later grade with sufficient evidence can complete verification.

## Risks and verification

The SDK may wrap an exception. Trigger correction only from the explicit adapter decision and test through the installed graph using controlled JSON and streamed responses. Verify the same allowance on implicit framework retries, after lease replacement and across a tool-free revision. Reservation and receipt accounting remain authoritative on denial. Rollback requires no schema changes.
