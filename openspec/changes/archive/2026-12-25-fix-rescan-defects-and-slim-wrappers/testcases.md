# Manual End-to-End Acceptance Cases: `fix-rescan-defects-and-slim-wrappers`

All scenarios below run against an isolated disposable schema in PostgreSQL `agentos_test` (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test`), leaving `agentos_dev` and `agentos_uat` untouched.

## Shared Prerequisites

1. Sync locked dependencies from the repository root:
   ```sh
   uv sync --locked
   ```
2. Start a temporary API and Worker against a fresh schema in `agentos_test` when exercising interactive browser/HTTP cases:
   ```sh
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3Dtest_manual_rescan"
   export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode() + \",\" + Fernet.generate_key().decode())')"
   uv run agentos init --bootstrap
   ```

---

### Case `RD-01`: Intra-turn mixed read-only and mutating business tool read-write barrier

- **Spec scenario**: `task-conversations` — *Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel*
- **Role**: Authenticated workspace member (`owner`)
- **Prerequisites**: One MCP server exposing two `readOnlyHint: true` tools (`read_a`, `read_b`, each sleeping `150 ms`) and one mutating `readOnlyHint: false` tool (`write_c`) recording invocation start/end timestamps.
- **Actions**:
  1. Submit a task whose first model turn emits `[read_a, read_b, write_c]` in a single `AIMessage.tool_calls` batch.
  2. Submit a second turn whose `AIMessage.tool_calls` emits `[write_c, read_a, read_b]`.
- **Expected results**:
  - In Turn 1, `read_a` and `read_b` overlap concurrently, and `write_c` begins strictly after *both* `read_a` and `read_b` finish.
  - In Turn 2, `write_c` completes first, and `read_a` and `read_b` start only after `write_c` finishes while overlapping with each other.
- **Evidence to record**: Tool-call span `started_at` and `ended_at` timestamps in `trace_spans`.

---

### Case `RD-02`: Anthropic top-level cache-control cleanup and direct Gemini image SDK error handling

- **Spec scenarios**:
  - `model-connections` — *Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls*
  - `http-mcp-connections` / image validation — Attempt-2 `imageSize`-strip retry malformed payload recovery
- **Role**: Workspace administrator (`owner`)
- **Actions**:
  1. Bind an Agent to an Anthropic connection with tools and multi-turn messages (including 2 user-supplied content blocks carrying `cache_control`), run two turns, and inspect captured outgoing `/v1/messages` JSON payloads.
  2. Invoke `generate_image` against a stubbed Gemini endpoint that returns HTTP 400 (`Invalid imageSize`) on Attempt 1 and HTTP 200 with invalid base64 image data on Attempt 2 (`include_size=false`).
- **Expected results**:
  - Top-level `payload["cache_control"]` is absent so mutated `messages[-1]` budget notices are not cache-written, while total block-level `cache_control` markers stay `<= 4`.
  - Attempt 2's malformed image payload returns a recoverable `invalid_generated_image` tool error without crashing the Run, with zero redundant `last_ok_body` double JSON parsing.
- **Evidence to record**: Captured wire JSON request keys and `tool_calls` receipt row (`status = 'error'`, `error = 'invalid_generated_image'`).

---

### Case `RD-03`: Rerun of failed `peer_resume` continuation preserves frozen peer results

- **Spec scenario**: `peer-result-waits` — *Recover dispatch and continuation once*
- **Role**: Workspace member (`owner`) in a multi-Agent thread (`@architect` + `@security`)
- **Actions**:
  1. Prompt `@architect` to consult `@security` with `mention_agent(wait=true)`.
  2. Allow `@security` to complete its reply, then simulate a transient upstream HTTP 503 failure on `@architect`'s `peer_resume` synthesis run before its checkpoint advances.
  3. Trigger `POST /api/tasks/{id}/rerun` twice (simulating a failure on the first rerun and success on the second rerun).
- **Expected results**:
  - `peer_barriers.successor` advances to each newly created rerun Run ID.
  - `@security` is **not** re-dispatched; `@architect` receives `@security`'s frozen result via `peer_waits.call_ids` and publishes the final synthesis answer cleanly.
- **Evidence to record**: `peer_barriers` row (`run`, `successor`), `runs` rows (`peer_resume = true`), and final thread message list.

---

### Case `RD-04`: Deterministic parallel child helper ordinals and multi-Agent live draft pruning

- **Spec scenario**: `task-conversations` — *Clear completed or cancelled per-run streaming drafts during multi-Agent handoffs*
- **Role**: Workspace member (`owner`) watching `#thread/<id>` in a browser
- **Actions**:
  1. Run a task where Agent A streams tokens into `#live-chat-stream` and concludes by handing off to Agent B (`mention_agent(wait=false)`), keeping thread status `running`.
  2. While Agent B streams, click Cancel (`POST /api/tasks/{id}/cancel`).
  3. In a sandbox-enabled thread, have `general-purpose` subagent emit two concurrent `/workspace` file writes and one `/shared/notes.md` write in one turn, crash the Worker mid-subagent, and let a replacement Worker take over.
- **Expected results**:
  - Agent A's `.live-chat-draft` disappears immediately when Agent A's persisted `<article class="assistant">` message renders (zero duplicate bubbles while Agent B streams), and Agent B's draft disappears immediately upon cancel.
  - Replacement Worker takeover matches deterministic 1-based `AIMessage.tool_calls` ordinals for both sandbox operations and the parent-anchored `/shared/` mutation without digest conflicts or duplicate writes.
- **Evidence to record**: DOM query `#messages .live-chat-draft` count across handoff/cancel and `sandbox_operations` / `tool_effects` rows.

---

### Case `RD-05`: Boundary-spanning sandbox truncation redaction and cross-chunk URL-userinfo stream redaction

- **Spec scenarios**:
  - `sandbox-execution` — *Capture both command startup header and final traceback from an oversized log*
  - `observability` — *Redact secrets after long whitespace holdback overflow and inside database URIs*
- **Role**: Authorized member (`owner`)
- **Actions**:
  1. Execute a sandbox command emitting `12,275` ASCII padding bytes, `Authorization: Bearer sk-live-secret-1234567890abcdef`, `50,000` log bytes, and a trailing Python traceback.
  2. Stream model chunks splitting `"postgresql://app:SuperSecretPass"` and `"word99@db.internal:5432/prod"` across two chunks, plus `"password":` followed by `600` spaces, `\n`, and `"TopSecretValue"`.
- **Expected results**:
  - Both outputs completely scrub every character of `sk-live-secret-1234567890abcdef`, `SuperSecretPassWord99`, and `TopSecretValue`, while preserving the `12 KiB` head, `\n...[truncated]...\n`, and trailing traceback within `32,768` bytes.
- **Evidence to record**: Returned `stdout` string and WebSocket `live_trace` frame payloads.

---

### Case `RD-06`: Cross-node UTC login throttling without `owner` lockout DoS and HTTPS HSTS/CSP headers

- **Spec scenario**: `workspace-access` — *Coordinate account lockouts across API instances and emit framing protections*
- **Role**: Unauthenticated HTTP clients + `owner`
- **Actions**:
  1. Simulate two API instances whose `LOGIN_CLOCK` (`time.monotonic`) differs by `7,700,000` seconds (`90` days uptime delta) sharing the same PostgreSQL schema, and trigger `5` failed logins from IP `203.0.113.10`.
  2. Have `6` distinct attacker IPs (`203.0.113.21`..`26`) each send `5` failed password attempts for `owner`, then sign in as `owner` with the valid password from clean IP `198.51.100.88`.
  3. Inspect HTTP response headers on `GET /` when `AGENTOS_HTTPS=1`.
- **Expected results**:
  - PostgreSQL `login_throttles` uses wall-clock UTC time so `203.0.113.10` receives a bounded `<= 120s` `Retry-After` on both nodes (never multi-month lockouts).
  - Clean IP `198.51.100.88` signs in as `owner` with HTTP 200 (not locked out by third-party IPs).
  - `GET /` includes `Strict-Transport-Security`, `Content-Security-Policy` with `connect-src 'self'` and `frame-ancestors 'none'`, `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff`.
- **Evidence to record**: `POST /api/login` status codes/`Retry-After` headers and `GET /` response headers.

---

### Case `RD-07`: Deployed `MultiFernet` startup, deployed loopback model gate, and public-PKCE pinned-issuer SSRF block

- **Spec scenarios**:
  - `model-connections` — *Decrypt prior credentials after master key rotation and block private HTTPS SSRF*
  - `http-mcp-connections` — *Block private, loopback, and pre-pin OAuth discovery SSRF*
- **Role**: Operator & workspace administrator (`owner`)
- **Actions**:
  1. Run `deployment.validate("serve")` with `AGENTOS_DEPLOYMENT_MODE=kubernetes` and `AGENTOS_CREDENTIAL_KEY="<key_new>,<key_old>"`.
  2. In deployed mode without `AGENTOS_MODEL_ALLOWED_HOSTS`, attempt to save a model connection to `http://127.0.0.1:15000/v1`, and attempt to save a Gemini chat connection with `model="../../v1beta/tunedModels/x"`.
  3. Register a public-PKCE OAuth MCP server (`client_secret` empty) with a pinned public `issuer="https://idp.public.example"` whose `.well-known/oauth-authorization-server` advertises `token_endpoint="http://internal-mcp.svc.cluster.local:8080/token"` (listed in `AGENTOS_MCP_ALLOWED_HOSTS`).
- **Expected results**:
  - Deployed startup validation succeeds with the two-key `MultiFernet` ring.
  - Unallowlisted deployed loopback model URLs and malformed Gemini chat model IDs fail validation with HTTP 422.
  - OAuth discovery rejects the public-to-internal `token_endpoint` redirection with HTTP 502 `mcp_oauth_discovery_invalid` despite `pinned` being non-empty.
- **Evidence to record**: Validation return/HTTP status codes (`200` / `422` / `502`).

---

### Case `RD-08`: Approved-HTTPS `osb-squid` attestation, Helm `NetworkPolicy` render, and compressed web fetch

- **Spec scenario**: `kubernetes-deployment` — *Clone an allowed repository and deny other traffic* / *Preserve package-only isolation*
- **Role**: Cluster operator & Agent using `web_fetch`
- **Actions**:
  1. Call `sandbox_inventory.attest()` with `network="approved_https"` against a mock Kubernetes API both with and without the `osb-squid` Service (`port 3128`) present.
  2. Render `deploy/sandbox/support` with `httpsProxy=true,githubProxyIP=""` and render `deploy/helm/agentos` with `networkPolicy.enabled=true`.
  3. Fetch compressed (`gzip` and `zstd`) and oversized (`> MAX_FETCH_BYTES`) public web pages through `web_fetch`.
- **Expected results**:
  - `attest()` succeeds when `osb-squid:3128` is present and raises HTTP 409 `sandbox_profile_changed` when `osb-squid` is missing or misconfigured.
  - Support `NetworkPolicy` always restricts `osb-squid` ingress to `agentos-role: execute`, and application `NetworkPolicy` manifests isolate Worker/API pods and block `169.254.169.254/32`.
  - `web_fetch` decodes valid `gzip`/`zstd` responses cleanly and aborts oversized streams at the byte cap with `fetch_too_large`.
- **Evidence to record**: Attestation responses, rendered YAML `podSelector` / `NetworkPolicy` specs, and `web_fetch` receipts.
