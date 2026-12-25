# Spec Delta

## MODIFIED Requirements

### Requirement: Mark Anthropic prompt-caching breakpoints on stable prefixes

Outgoing Anthropic Messages requests SHALL omit top-level automatic tail cache directives and place ephemeral cache markers only on `tools[-1]`, `system`, and `messages[-2]` (`<= 4` breakpoints), while outgoing OpenAI requests SHALL include a deterministic, PII-free `prompt_cache_key` scoped to the workspace, thread, Agent, and execution stage (stripping it once on explicit HTTP 400/422 parameter rejection).

#### Scenario: Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls

- **WHEN** an Agent bound to an Anthropic Messages connection executes a multi-turn tool conversation where `deepagents` middleware or message content supplies cache metadata ahead of the current turn's ephemeral tail notice
- **THEN** top-level `payload["cache_control"]` is omitted so mutated `messages[-1]` tail notices are not cache-written every turn, while `{"type": "ephemeral"}` markers remain on `tools[-1]`, `system`, and `messages[-2]` within the four-breakpoint limit.

#### Scenario: Route OpenAI multi-turn requests with a deterministic prompt cache key and strip on gateway rejection

- **WHEN** an Agent bound to an `openai` connection executes multiple turns in the same thread against a standard OpenAI endpoint versus a strict compatible gateway that rejects `prompt_cache_key` with HTTP 400 or 422
- **THEN** every turn in the same thread and scope sends an identical opaque `prompt_cache_key` containing zero user text or credentials, and if the gateway explicitly rejects `prompt_cache_key`, the Worker strips that field once without consuming transient retry attempts and completes the request cleanly.
