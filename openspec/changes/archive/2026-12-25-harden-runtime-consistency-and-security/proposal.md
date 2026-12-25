# Proposal

## Why

A full-codebase audit of `release/baseline` identified nine runtime crash-recovery and state-consistency defects—most critically uncheckpointed `general-purpose` subagent takeovers minting fresh `call_id`s that bypass `generate_image` and sandbox deduplication, `psycopg.InterfaceError` killing background lease heartbeats without cancelling foreground execution, and watermark/continuation drops across `Store.finish`, `Store.rerun`, and `Store.confirm_thread_rename`—alongside eight trust-boundary gaps across outbound SSRF, OAuth callbacks, ZIP/subprocess memory bounds, streaming credential redaction, key rotation, and multi-replica sign-in throttling. Closing these gaps first establishes a zero-leak, crash-safe foundation without changing any user-facing workflows or UI interactions.

## What Changes

- **Parent-anchored subagent crash-takeover idempotency (`BUG-01`)**: Anchor `general-purpose` subagent `generate_image` `tool_effects` keys and sandbox `Slot("helper", ...)` operations to `(parent_turn_id, parent_call_id, ordinal)` via `current_parent_task_call()` with SHA-256 request-digest verification so Worker crash-takeovers replay settled results instead of double-billing or double-executing commands.
- **Transient `InterfaceError` classification & co-supervised Worker lease loop (`BUG-02`)**: Classify `psycopg.InterfaceError` as transient in `is_transient_db_error()` and co-supervise `Worker.heartbeat` alongside `Worker.execute(run)` so unexpected heartbeat termination immediately cancels foreground execution rather than running unleased or crashing the Worker `TaskGroup`.
- **Checkpoint watermark, continuation rerun, and minor state consistency (`BUG-03`–`BUG-05`, `BUG-09`–`BUG-12`)**: Select `input_seq` in `Store.finish` so peer-message watermarks never regress; preserve `peer_resume`, `resume_payload`, and `question_id` in `Store.rerun` when resuming an unadvanced continuation checkpoint; set `resumed_from_run` and clear stale `interrupt_id` in `Store.confirm_thread_rename`; escape `LIKE` wildcards (`%`, `_`, `\`) and apply `filter`/`query` matching in `AgentOSPostgresBaseStore`; report distinct `sub:general-purpose` execution scope metadata while keeping `/mcp-tools/main/` and `/skills/main/` VFS mounts intact; populate `speaker_agent` on `send_update` progress messages; and enforce `channel_threads` repository access revocation before personal MCP OAuth interrupts on interactive runs.
- **Outbound SSRF & credential-origin guards (`SEC-01`–`SEC-03`)**: Route non-loopback model connections through `PinnedAsyncTransport(trust_env=False)` (honoring `AGENTOS_MODEL_ALLOWED_HOSTS` while preserving explicit loopback local/trial relays) and strictly validate Gemini `pinned_model` identifiers; verify `Link: <...>; rel="next"` pagination origins match `github_api()` before forwarding GitHub PATs; require MCP OAuth `callback` origins/paths to match `/api/mcp/callback` without query/fragment suffixes and block public-PKCE `.well-known` metadata from targeting loopback or internal `AGENTOS_MCP_ALLOWED_HOSTS`.
- **Bounded archive decompression & plugin subprocess output (`SEC-04`)**: Stream-read wheel `METADATA` and Skill ZIP entries with hard decompressed-byte caps instead of trusting `ZipInfo.file_size`, and cap plugin subprocess `stdout` bytes before terminating runaway children.
- **Overflow-safe redaction, `MultiFernet` rotation, cross-replica login throttling & security headers (`SEC-05`–`SEC-08`)**: Preserve value-quote awaiting state across `StreamRedactor` `>512`-character whitespace holdback overflows and scrub `AGENTOS_DB` URI passwords, `AGENTOS_MODEL_KEY_FILE` secrets, `Proxy-Authorization`, and URL userinfo up to JSON depth `12`; support comma-separated `MultiFernet` rotation in `AGENTOS_CREDENTIAL_KEY` with backward-compatible decryption; reject `FORWARDED_ALLOW_IPS="*"` in deployed mode and persist per-account failed-login backoff in PostgreSQL; escape header view titles (`esc(t(current))`) and attach `Content-Security-Policy` (`frame-ancestors 'none'`), `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff` headers.

## Capabilities

### New Capabilities

<!-- None: all changes harden existing capabilities without introducing new product domains. -->

### Modified Capabilities

- `image-generation`: Deduplicate replayed `general-purpose` subagent image calls via parent-anchored ordinals and validate Gemini model identifiers against URL path injection.
- `postgresql-storage`: Co-supervise Worker lease heartbeats across `psycopg.InterfaceError`, preserve `input_seq` watermarks and continuation metadata across `finish`/`rerun`/`confirm_thread_rename`, escape `store` `LIKE` wildcards, and anchor subagent sandbox slots to parent tool calls.
- `model-connections`: Support `MultiFernet` master-key rotation and enforce `PinnedAsyncTransport` public-IP pinning on non-loopback HTTPS model endpoints unless allowlisted in `AGENTOS_MODEL_ALLOWED_HOSTS`.
- `http-mcp-connections`: Enforce exact `/api/mcp/callback` validation, block public MCP OAuth `.well-known` discovery from targeting loopback or internal allowlisted hosts, and enforce `channel_threads` revocation checks on interactive runs.
- `event-channels`: Verify `Link: rel="next"` pagination origins match the configured GitHub API origin before sending `Authorization: Bearer` PAT headers.
- `tool-plugin-management`: Enforce stream-capped ZIP entry decompression (ignoring spoofed headers) and cap plugin subprocess `stdout` buffers.
- `workspace-access`: Reject wildcard `FORWARDED_ALLOW_IPS` in deployed mode, coordinate failed-login throttling across API replicas in PostgreSQL, and emit browser anti-framing/CSP security headers.
- `observability`: Preserve `StreamRedactor` quote tracking across `>512`-character whitespace overflows and redact database DSN passwords, key-file secrets, `Proxy-Authorization`, and URL userinfo.

## Impact

- **Backend runtime & storage**: `src/agentos/image_generation.py`, `src/agentos/sandbox_tools.py`, `src/agentos/db.py`, `src/agentos/runtime.py`, `src/agentos/store_execution.py`, `src/agentos/store_submission.py`, `src/agentos/store_threads.py`, `src/agentos/shared_store.py`, `src/agentos/context_tools.py`, `src/agentos/deep_execution.py`, `src/agentos/mcp_resources.py`.
- **Security & API boundaries**: `src/agentos/model_connections.py`, `src/agentos/deep_model.py`, `src/agentos/channels.py`, `src/agentos/mcp_oauth.py`, `src/agentos/mcp_api.py`, `src/agentos/mcp_connections.py`, `src/agentos/plugin_api.py`, `src/agentos/skills.py`, `src/agentos/worker_plugins.py`, `src/agentos/redaction.py`, `src/agentos/crypto.py`, `src/agentos/api.py`, `src/agentos/schema.sql`, `src/agentos/store_bootstrap.py`, `src/agentos/store_auth_agents.py`.
- **Frontend**: `src/agentos/static/workspace.js` (`esc(t(current))`) and cache-busting hash in `src/agentos/static/index.html`.
- **Compatibility**: Zero breaking API, UI, or `agentos_dev` schema/ciphertext regressions; additive `login_throttles` table and backward-compatible `MultiFernet` decryption.
