# Spec Delta

## ADDED Requirements

### Requirement: Deduplicate subagent image calls across crash takeover and validate model paths

When the built-in helper invokes `generate_image` across a Worker crash takeover before the parent task checkpoint advances, the Worker SHALL anchor replay deduplication to the parent delegation call and sequential helper ordinal, verify the request digest before replaying settled outputs, and reject model identifiers containing path separators, reserved URL characters, or whitespace before constructing upstream request paths.

#### Scenario: Replay a committed helper image generation call after Worker crash takeover

- **WHEN** Worker A commits a helper `generate_image` result to PostgreSQL and loses its lease before the parent delegation tool completes, and Worker B re-runs the uncheckpointed helper with a newly minted child tool call ID and identical image arguments
- **THEN** Worker B matches the parent-anchored helper ordinal, verifies the stored request digest, replays the committed generated image receipt with zero duplicate upstream Gemini requests or extra slot charges, and rejects a conflicting digest at the same ordinal without dispatching an upstream call.

#### Scenario: Reject unsafe model identifiers before constructing Gemini request URLs

- **WHEN** an image generation binding references a model identifier containing `/`, `?`, `#`, `:`, `..`, percent-encoding, or control characters
- **THEN** the Worker refuses the call before sending any HTTP request or charging an image slot and records a sanitized validation error.
