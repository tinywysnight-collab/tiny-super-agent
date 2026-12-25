# Spec Delta

## MODIFIED Requirements

### Requirement: Rotate master encryption keys and block unapproved internal model endpoints

The platform SHALL accept a comma-separated keyring in `AGENTOS_CREDENTIAL_KEY` across runtime and deployed commands, bind saved model secrets to the `model_connections` encryption context, validate non-allowlisted HTTPS model endpoints against public IPs via cached connection pools honoring the configured Worker DNS backend (`system` or `google_doh`), gate deployed loopback model URLs on `AGENTOS_MODEL_ALLOWED_HOSTS`, and enforce strict Gemini model identifier syntax.

#### Scenario: Decrypt prior credentials after master key rotation and block private HTTPS SSRF

- **WHEN** an operator supplies a comma-separated `NEW_KEY,OLD_KEY` keyring in `AGENTOS_CREDENTIAL_KEY` in deployed mode, saves a new model secret, resolves an external HTTPS model or decision host under `AGENTOS_WEB_DNS_MODE=google_doh` where system DNS returns synthetic `198.18.0.0/15` addresses, or attempts to save or invoke an unallowlisted private `https://` endpoint, an unallowlisted deployed loopback port, or a Gemini model ID containing path traversal characters
- **THEN** deployed `init`, `serve`, and `worker` validation accepts the multi-key ring, historical secrets decrypt under the secondary key while newly saved model secrets encrypt with `model_connections` context binding (rejecting cross-table replay), `google_doh` resolves and pins the real public endpoint IP instead of failing on synthetic host-tunnel addresses, unapproved internal or deployed loopback model URLs and malformed Gemini model IDs are rejected with HTTP 422, and valid requests reuse cached routing transports without leaking sockets.

### Requirement: Meter zero-output decision calls with non-fatal fallback

When a workspace has an active default `kind="decision"` connection, Workers SHALL evaluate structured `noul`, `choice`, and `score` questions over the SSRF-pinned transport within a `256 KiB` body cap and remaining `RunBudget`, clamp non-finite or out-of-range scores and token counts, honor quota cooldowns across Run and polling calls, record `output=0` usage and parented `stage="decision"` spans, and fall back non-fatally without polluting active UI status.

#### Scenario: Record zero-output decision metering and survive upstream decision outages

- **WHEN** a Run invokes the workspace default `kind="decision"` connection during routing or Turn-0 pre-flight, and on subsequent attempts the decision endpoint returns HTTP 503, times out, returns HTTP 429 during Channel polling, or streams an oversized (`> 256 KiB`) or malformed numeric payload
- **THEN** the first Run records `model_calls` (`output = 0`, `price_revision` pinned to the decision revision), settles in-memory `RunBudget`, and writes a parented `stage="decision"` trace span without leaking credentials, while the failing or malformed attempts fall back cleanly to standard generative routing and execution without failing the user's task or sticking the live thread banner on `Model failed`.

#### Scenario: Switch model connection form kinds after clearing hidden context window fields

- **WHEN** an administrator clears `context_window` on `#models` and switches the connection kind to `decision` or `image` before submitting
- **THEN** the hidden `context_window` input is disabled so browser form validation does not block submission, and saving persists the `decision` or `image` connection cleanly.
