# Spec Delta

## ADDED Requirements

### Requirement: Guard unsigned thinking continuations, retry malformed tool calls, and count BPE tokens

When extended thinking is requested on a tool-continuation turn whose preceding assistant message lacks a cryptographically signed thinking block, the Worker SHALL automatically omit the thinking parameter for that turn rather than sending an invalid payload, SHALL treat zero-output malformed tool-call finishes as retryable across both streaming and non-streaming modes, and SHALL estimate prompt budgets with byte-pair tokenization rather than raw UTF-8 byte division.

#### Scenario: Continue after an unsigned assistant tool call and retry a zero-output malformed tool call

- **WHEN** an assistant turn invokes a tool while extended thinking is disabled or after cross-protocol failover and the next turn runs with extended thinking enabled, or an upstream Gemini turn terminates with a malformed function call before emitting visible text or valid tool calls
- **THEN** the continuation request omits the thinking block so the provider accepts the tool result without HTTP 400, unsigned thinking blocks are never replayed, zero-output malformed function calls trigger bounded retry or fallback instead of completing with an empty reply, and CJK prompt token estimates stay proportional to actual BPE tokens.
