# Design

## Context

See `proposal.md` for motivation and scope. Because the verified release will be promoted directly onto the live `dev` Kubernetes cluster (`agentos_dev`), every database, encryption, network-transport, and browser-header change MUST preserve backward compatibility with existing `agentos_dev` rows, single-key Fernet ciphertexts, local/minikube loopback trial relays (`docs/KUBERNETES.md`), and all 889 automated and Playwright E2E checks.

## Goals / Non-Goals

**Goals:**
- Make uncheckpointed `general-purpose` subagent crash-takeovers idempotent for both `generate_image` and `execute` (OpenSandbox) without altering LangGraph's subgraph execution model.
- Guarantee Worker lease safety on client-side `psycopg.InterfaceError` and eliminate state drops across `finish`, `rerun`, and `confirm_thread_rename`.
- Close SSRF, OAuth discovery/callback, GitHub PAT pagination, ZIP decompression, subprocess pipe, `StreamRedactor` whitespace-overflow, single-key Fernet, deployed XFF/multi-replica login-throttling, and browser CSP gaps with zero regressions.

**Non-Goals:**
- Replacing custom SSE/OTLP/Prometheus/DoH wrappers with third-party SDKs (deferred to Change 2 so bug fixes and structural deletions remain independently verifiable).
- Prompt caching, `LISTEN/NOTIFY` workspace polling replacement, and main-chat token streaming (deferred to Change 3).

## Decisions

### Decision 1: Parent-Anchored Ordinal Keys for Uncheckpointed Subagent Side-Effects
- **Choice**: Reuse `current_parent_task_call()` (proven in `context_tools.py:1125` for `sleep`) in both `image_generation.py` and `sandbox_tools.py` when running inside the `general-purpose` child scope. Track a deterministic 1-based ordinal per `(parent_turn_id, parent_call_id)` across completed `ToolMessage`s in child state plus in-turn ordinal counter:
  - `generate_image` child key: `generate_image:sub:{parent_turn}:{parent_call}:{ordinal}` alongside a SHA-256 request digest stored in `tool_effects` payload (`_request_digest`), raising a deterministic conflict error if a replay at the same ordinal presents different arguments.
  - `sandbox_tools.slot_for(child=True)`: `Slot("helper", parent_turn, f"{parent_call}:{ordinal}", "general-purpose")` instead of reading the volatile child `AIMessage.id` and random `checkpoint_ns` UUID (`sandbox_journal.py` already enforces SHA-256 `digest` conflict checks on `sandbox_operations`!).
- **Alternatives considered**: Enabling full LangGraph Postgres checkpointing inside `deepagents`'s `general-purpose` subgraph. Rejected because `deepagents` assigns fresh random subgraph namespaces per `task()` invocation unless custom patched, which would break existing checkpoint namespace schemas.

### Decision 2: Co-Supervised Heartbeat Task and `psycopg.InterfaceError` Transient Handling
- **Choice**: Add `psycopg.InterfaceError` to `is_transient_db_error()` in `db.py` so pool resets retry transparently, and restructure `Worker._run_claimed` in `runtime.py` to run `exec_task` and `hb_task` under `asyncio.wait({exec_task, hb_task}, return_when=asyncio.FIRST_COMPLETED)`. If `hb_task` finishes first (either because `store.renew` returned `False` on lease loss or raised an unhandled error after retries), cancel `exec_task` immediately, await its cleanup, and treat lease loss as `superseded` rather than letting `exec_task` run unleased or crashing the outer Worker `TaskGroup`.

### Decision 3: `PinnedAsyncTransport` for Non-Loopback Model Endpoints & `MultiFernet` Keyring
- **Choice**:
  - In `model_connections.py`, allow `http://` only on `_LOOPBACK_HOSTS` (`127.0.0.1`, `localhost`, `::1` — preserving local stubs and `qa.sh seed-members` trial relays per `docs/KUBERNETES.md`), and for non-loopback `https://` hosts not listed in `AGENTOS_MODEL_ALLOWED_HOSTS`, validate public hostname/IP format at save time and attach `PinnedAsyncTransport(trust_env=False)` on outbound model/image clients. Validate `pinned_model` against `^[A-Za-z0-9._-]+$` before URL construction.
  - In `crypto.py`, parse comma-separated keys in `AGENTOS_CREDENTIAL_KEY` into `MultiFernet([Fernet(k.strip()) for k in raw.split(",") if k.strip()])`. A single key remains a 1-element `MultiFernet` producing standard `gAAAAA...` Fernet tokens 100% compatible with existing `agentos_dev` rows while enabling zero-downtime key rotation (`NEW_KEY,OLD_KEY`).

### Decision 4: PostgreSQL Cross-Replica Account Login Throttling & Compatible Browser CSP
- **Choice**:
  - Add an unlogged/lightweight `login_throttles (username TEXT PRIMARY KEY, failures INTEGER NOT NULL, window_started DOUBLE PRECISION NOT NULL, locked_until DOUBLE PRECISION NOT NULL)` table in `schema.sql` / `store_bootstrap.py`. `POST /api/login` checks process-local `LoginRateLimiter` first (zero DB hit under active local flood), then checks/updates `login_throttles` in PostgreSQL so distributed brute-force attempts across multiple API pods hit the same per-account threshold (`429 login_rate_limited` with `Retry-After`). In `deployment.deployed()`, skip `*` / `0.0.0.0/0` / `::/0` tokens in `FORWARDED_ALLOW_IPS`.
  - Add an HTTP middleware in `api.py` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, and `Content-Security-Policy: default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self' ws: wss:; font-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'` (verified compatible with `index.html`, module scripts, inline style attributes in `workspace.js`, image previews, and WebSocket live streams).

## Risks / Trade-offs

- **[Risk] Strict CSP blocking legitimate UI assets or inline styles in `workspace.js`** → Mitigation: `workspace.js` sets inline `style="..."` attributes on progress bars and trace waterfalls but uses zero inline `<script>` tags or `eval()`; allowing `style-src 'self' 'unsafe-inline'`, `img-src 'self' data: blob:`, and `connect-src 'self' ws: wss:` while locking `script-src 'self'` and `frame-ancestors 'none'` gives strong XSS/clickjacking defense and is verified across all 95 Playwright UI tests and 8 Chrome E2E smoke tests.
- **[Risk] Existing `agentos_dev` upgrade compatibility** → Mitigation: `login_throttles` is additive (`CREATE TABLE IF NOT EXISTS` registered in `store_bootstrap.py`), and `MultiFernet` accepts existing single-key `AGENTOS_CREDENTIAL_KEY` Secrets unchanged.
