# Runtime consistency and security hardening manual acceptance

Use the isolated disposable PostgreSQL schema setup in `testcases/README.md` (`agentos_test` with a fresh `AGENTOS_QA_SCHEMA`, leaving `agentos_dev` and `agentos_uat` untouched) and the local protocol/MCP stubs (`tests.protocol_stub` and `tests/mcp_fixture.py`).

## Prerequisites and roles

- Accounts: `owner` (`admin=true`, `plugin_admin=true` via `AGENTOS_PLUGIN_ADMIN=owner`), `teammate` (`admin=false`), and `outsider` (`admin=false`).
- Services: API on `http://127.0.0.1:5194` (and second replica on `http://127.0.0.1:5195` for `RCS-06`), Worker against the same `AGENTOS_DB`, `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980`, and `uv run python tests/mcp_fixture.py --port 5190`.

---

## `RCS-01` — Subagent crash-takeover replay deduplication and Gemini model path guard

- **Spec scenarios**: `image-generation` (*Replay a committed helper image generation call after Worker crash takeover*, *Reject unsafe model identifiers before constructing Gemini request URLs*); `postgresql-storage` (*Cancel foreground execution when lease renewal fails and preserve watermarks and reruns*).
- **Role**: `owner`.
- **Steps**:
  1. Configure an Agent enabling `collaboration` (`task`), `files_read`, `files_write`, and a Gemini `image` connection (`gemini-2.5-flash-image` against `http://127.0.0.1:18980`).
  2. Delegate a `general-purpose` helper turn that invokes `generate_image(prompt="Minimal studio desk", aspect_ratio="1:1")` (and, in a sandbox-enabled fixture, `execute(command="printf ok")`), stop Worker A immediately after `tool_effects` / `sandbox_operations` commit before the parent `task()` tool finishes, expire the lease, and start Worker B.
  3. Attempt to invoke `generate_image` when the bound revision carries a malformed model identifier containing `/../../admin` or `?key=leak`.
- **Expected results**:
  - Worker B re-runs the uncheckpointed helper, mints a fresh child `call_id`, matches the parent-anchored `(parent_turn_id, parent_call_id, 1)` ordinal and SHA-256 request digest, and replays the committed image/sandbox result with **1** total upstream Gemini/sandbox call and **1** charged slot.
  - Unsafe model identifiers fail pre-dispatch with `0` HTTP requests and `0` charged slots.
- **Evidence to record**: `tool_effects` key, `model_calls` row count (`1`), `sandbox_operations` row count (`1`), and sanitized error receipt for malformed model ID.

---

## `RCS-02` — Lease heartbeat co-supervision, monotonic `input_seq`, continuation rerun, and shared store filters

- **Spec scenario**: `postgresql-storage` (*Cancel foreground execution when lease renewal fails and preserve watermarks and reruns*).
- **Role**: `owner`.
- **Steps**:
  1. Inject a single `psycopg.InterfaceError` during `Store.renew` followed by a sustained renewal failure while a slow tool call is active on Worker A.
  2. Complete a multi-Agent peer-wait turn where `Store.finish` runs without an explicit `checkpoint_input_seq` override, then submit a follow-up human turn.
  3. Pause a run on `ask_user` (or `rename_thread` confirmation while a peer wait is active), answer/confirm it, force the resumed run to fail before advancing past the `tools` node, and click **Rerun from checkpoint**.
  4. Write `/shared/team_a/note.md` and `/shared/teamX/note.md` and search namespace `("shared", "team_a")` with a metadata filter.
- **Expected results**:
  - Transient `InterfaceError` retries once; sustained heartbeat termination cancels foreground execution immediately while the Worker process stays alive for subsequent jobs.
  - `thread_checkpoints.input_seq` never regresses, so peer replies are never re-injected a second time.
  - `confirm_thread_rename` records `resumed_from_run` and clears stale `interrupt_id`; **Rerun from checkpoint** preserves `resume_payload` / `peer_resume` / `question_id` and completes cleanly without `checkpoint_answer_missing`.
  - `_` in `team_a` does not match `teamX`, metadata filters exclude non-matching rows, and `send_update` records `speaker_agent`.
- **Evidence to record**: Worker log lines, `thread_checkpoints.input_seq` before/after finish, `runs` continuation columns on rerun, and `/shared/` search results.

---

## `RCS-03` — Outbound model endpoint SSRF guard and GitHub pagination origin pinning

- **Spec scenarios**: `model-connections` (*Decrypt prior credentials after master key rotation and block private HTTPS SSRF*); `event-channels` (*Refuse cross-origin pagination links without leaking the Channel PAT*).
- **Role**: `owner`.
- **Steps**:
  1. On `#models`, attempt to save `https://10.244.0.10/v1` and `https://169.254.169.254/v1` without `AGENTOS_MODEL_ALLOWED_HOSTS`, while keeping `http://127.0.0.1:18980/v1` configured.
  2. Configure a GitHub polling Channel against a local stub returning `Link: <https://127.0.0.1:59999/pulls?page=2>; rel="next"` on page 1 and inspect requests received by port `59999`.
- **Expected results**:
  - Unapproved private/link-local `https://` model URLs are rejected (`422 invalid_model_url` or transport denial on DNS rebinding) with `trust_env=False`, while `http://127.0.0.1:18980/v1` remains operational.
  - The Channel poller aborts on the cross-origin `Link` header with **0** requests and **0** `Authorization: Bearer` headers sent to port `59999`, leaving the feed cursor unchanged.
- **Evidence to record**: HTTP 422 response body on `#models`, Channel diagnostic error code (`github_invalid_pagination_link`), and stub request log (`0` cross-origin hits).

---

## `RCS-04` — Exact MCP OAuth callbacks, public discovery isolation, and channel-thread revocation

- **Spec scenario**: `http-mcp-connections` (*Block off-path OAuth callbacks, internal discovery redirects, and revoked channel waits*).
- **Role**: `owner` and `teammate`.
- **Steps**:
  1. Submit `POST /api/mcp/servers` (`auth="oauth"`) with `callback="https://app.example.com/evil/api/mcp/callback"` or `callback="https://app.example.com/api/mcp/callback?next=evil"`.
  2. Trigger OAuth consent discovery on a public MCP server whose `.well-known/oauth-protected-resource` points `authorization_servers` at `http://127.0.0.1:5190` or an internal `AGENTOS_MCP_ALLOWED_HOSTS` host.
  3. On a repository-linked `channel_threads` thread, remove `teammate` from `channel-map.yaml` before an interactive run under `teammate` hits a personal MCP tool lacking credentials.
- **Expected results**:
  - Malformed OAuth callbacks fail registration with HTTP 422 (`invalid_oauth_client`).
  - Public OAuth discovery fails closed with HTTP 502 (`mcp_oauth_discovery_invalid`) before contacting loopback or internal allowlisted hosts.
  - The interactive run on the repository thread fails closed without opening an orphaned `mcp_waits` consent row.
- **Evidence to record**: HTTP 422/502 error codes and `SELECT count(*) FROM mcp_waits` (`0`).

---

## `RCS-05` — Streaming archive decompression caps, bounded plugin stdout, and overflow-safe redaction

- **Spec scenarios**: `tool-plugin-management` (*Reject forged ZIP headers and oversized plugin subprocess stdout*); `observability` (*Redact secrets after long whitespace holdback overflow and inside database URIs*).
- **Role**: `owner` (`plugin_admin=true`).
- **Steps**:
  1. Upload a crafted Skill ZIP or wheel whose `ZipInfo.file_size` header is forged below limit while its compressed deflate stream expands beyond `MAX_BYTES`, and invoke a wheel tool writing `>4 MiB` to `stdout`.
  2. Stream `"access_token": ` + `700` spaces + `"super-secret-token-99"` and emit a trace attribute containing `postgresql://agent:dbPassSecret99@127.0.0.1:5432/agentos_test` and `Proxy-Authorization: Basic c2VjcmV0`.
- **Expected results**:
  - Both forged archives abort during chunked reads with HTTP 422 (`invalid_skill` / `invalid_wheel`), and the runaway plugin subprocess is terminated cleanly at the `4 MiB` pipe cap without crashing the Worker.
  - Live WebSocket frames, `trace_spans`, `trace_payloads`, and `traces.jsonl` replace `super-secret-token-99`, `dbPassSecret99`, and `c2VjcmV0` with `[REDACTED]`.
- **Evidence to record**: HTTP 422 responses, bounded tool error receipt, and redacted trace payload inspection.

---

## `RCS-06` — `MultiFernet` key rotation, cross-replica login throttling, and browser security headers

- **Spec scenarios**: `model-connections` (*Decrypt prior credentials after master key rotation and block private HTTPS SSRF*); `workspace-access` (*Coordinate account lockouts across API instances and emit framing protections*).
- **Role**: `owner` and unauthenticated client.
- **Steps**:
  1. Save an encrypted model connection under `KEY_OLD`, restart the API and Worker with `AGENTOS_CREDENTIAL_KEY="KEY_NEW,KEY_OLD"`, run a turn using the existing connection, and save a second connection.
  2. Start two API processes (`5194` and `5195`) against the same `AGENTOS_DB` in deployed mode with `FORWARDED_ALLOW_IPS="*"` and alternate invalid password attempts for `owner` across both ports with spoofed `X-Forwarded-For` headers.
  3. Fetch `GET http://127.0.0.1:5194/` and open the workspace in Chrome.
- **Expected results**:
  - The pre-existing connection decrypts and runs cleanly under `KEY_OLD`, while the newly saved connection encrypts under `KEY_NEW`.
  - Wildcard `FORWARDED_ALLOW_IPS="*"` is ignored in deployed mode, and once total failures across replicas reach `LOGIN_MAX_ACCOUNT_FAILURES`, both replicas immediately return HTTP 429 (`login_rate_limited`) with `Retry-After` before running `scrypt`.
  - `GET /` carries `Content-Security-Policy` (including `frame-ancestors 'none'`), `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff`, with zero browser console CSP violations and escaped header titles.
- **Evidence to record**: Successful post-rotation run ID, HTTP 429 + `Retry-After` headers across both API ports, and `curl -I http://127.0.0.1:5194/` response headers.
