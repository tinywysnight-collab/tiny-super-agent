# Spec Delta

## MODIFIED Requirements

### Requirement: Rotate master encryption keys and block unapproved internal model endpoints

The platform SHALL accept a comma-separated keyring in `AGENTOS_CREDENTIAL_KEY` across all runtime and deployed startup commands, validate non-allowlisted HTTPS model endpoints against public IP addressing via cached connection pools, gate loopback model URLs in deployed mode on `AGENTOS_MODEL_ALLOWED_HOSTS`, and enforce strict Gemini model identifier syntax across chat and image connections.

#### Scenario: Decrypt prior credentials after master key rotation and block private HTTPS SSRF

- **WHEN** an operator supplies a comma-separated `NEW_KEY,OLD_KEY` keyring in `AGENTOS_CREDENTIAL_KEY` in deployed mode, saves a new secret, or attempts to save or invoke an unallowlisted private `https://` endpoint, an unallowlisted deployed loopback port, or a Gemini model ID containing path traversal characters
- **THEN** deployed `init`, `serve`, and `worker` validation accepts the multi-key ring, historical secrets decrypt under the secondary key while new secrets encrypt under the primary key, unapproved internal or deployed loopback model URLs and malformed Gemini model IDs are rejected with HTTP 422, and valid requests reuse cached routing transports without leaking sockets.

### Requirement: Mark Anthropic prompt-caching breakpoints on stable prefixes

Outgoing Anthropic Messages requests SHALL clear any top-level automatic tail cache-control directive and attach ephemeral prompt-cache markers only to the final offered tool definition, the system prompt block, and the final non-thinking block of `messages[-2]`, never taxing mutated tail budget notices or exceeding four cache breakpoints per request.

#### Scenario: Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls

- **WHEN** an Agent bound to an Anthropic Messages connection executes a multi-turn tool conversation where `deepagents` middleware or message content supplies cache metadata ahead of the current turn's ephemeral tail notice
- **THEN** top-level `payload["cache_control"]` is omitted so mutated `messages[-1]` tail notices are not cache-written every turn, while `{"type": "ephemeral"}` markers remain on `tools[-1]`, `system`, and `messages[-2]` within the four-breakpoint limit.
