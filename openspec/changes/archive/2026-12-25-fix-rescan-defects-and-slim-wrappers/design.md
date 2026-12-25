# Design

## Context

See [proposal.md](proposal.md) for motivation. The post-hardening deep audit of `5642974` identified specific concurrency, state-machine, clock-domain, OAuth-discovery, streaming-redaction, and half-migrated SDK wrapper issues that survived single-node unit/integration checks. All fixes must preserve existing database compatibility (`generation = 2`), zero-build static asset packaging, and strict `mypy --strict` typing.

## Goals / Non-Goals

**Goals:**
- Enforce deterministic read-write ordering when a single LLM turn mixes concurrent `read_only=True` tools with mutating `read_only=False` tools.
- Eliminate top-level Anthropic `cache_control` collisions with `deepagents` middleware while keeping prefix breakpoints `<= 4`.
- Maintain unbroken `peer_barriers.successor` linkage across `peer_resume` continuation reruns and deterministic parent-anchored ordinals across parallel child sandbox and `/shared/` mutations.
- Separate node-local monotonic clocks from shared PostgreSQL `login_throttles` wall-clock timestamps, prevent unauthenticated multi-IP `owner` lockout DoS, accept `MultiFernet` keyrings in `deployment.validate()`, close public-PKCE pinned-public-issuer SSRF, and harden cross-chunk `StreamRedactor` + pre-truncation sandbox output redaction.
- Delete redundant double-buffering/error-rewrapping in `image_generation.py`, per-span `RotatingFileHandler` churn in `telemetry.py`, duplicate metric queries in `observability_api.py`, and raw `httpcore`+`zlib` fetching in `web_fetch.py`.

**Non-Goals:**
- Replacing `static/workspace.js` with a frontend framework or introducing Alembic schema migrations.
- Adding new model connection kinds or Gemini Decisions API calls (handled cleanly in the immediately following `integrate-gemini-decision-models` change).

## Decisions

1. **Intra-Turn Read-Write Fence (`src/agentos/deep_graph.py`)**:
   - *Decision*: Keep all external/MCP business wire names in `business_wires` alongside a `read_only_wires: set[str]`. For a call at batch index `pos`, if `is_read_only` is `True`, wait only on the nearest preceding non-read-only call (`pos_w < pos`); if `is_read_only` is `False`, wait on *all* preceding calls (`0 .. pos - 1`, via `asyncio.gather(*(ev.wait() ...))` bounded by `budget.deadline`).
   - *Rationale*: Preserves full parallelism for consecutive read-only bursts while guaranteeing both Read-after-Write and Write-after-Read consistency within a turn.

2. **Single-Authority Anthropic Cache Breakpoints (`src/agentos/deep_model.py`)**:
   - *Decision*: Pop top-level `payload.pop("cache_control", None)` at the start of `_inject_anthropic_prompt_cache_breakpoints`, then count any pre-existing block-level `cache_control` entries and place up to three `{"type": "ephemeral"}` markers on `tools[-1]`, `system[-1]`, and `messages[-2]` (never exceeding 4 total markers).
   - *Rationale*: `deepagents`'s built-in `AnthropicPromptCachingMiddleware` sets top-level `payload["cache_control"]`, which targets `messages[-1]` (mutated every turn by `BudgetNoticeMiddleware`) and was uncounted. Removing the top-level key eliminates the 25% per-turn tail cache-write tax and prevents 5-breakpoint HTTP 400 rejections without modifying third-party `deepagents` internals.

3. **Wall-Clock Cross-Replica Login Throttling Without Global Account Lockout DoS (`src/agentos/api.py`, `src/agentos/store_auth_agents.py`)**:
   - *Decision*: Introduce `LOGIN_WALL_CLOCK = time.time` for PostgreSQL `login_throttles` (keeping `LOGIN_CLOCK = time.monotonic` for the in-process `LoginRateLimiter`), clamp `locked_until - now` to `<= window_seconds * 2`, and remove the unauthenticated `global:{username}` pre-login rejection key in favor of `acct:{ip_bucket}:{username}` + `ip:{ip_bucket}` + `_LOGIN_SEMAPHORE`.
   - *Rationale*: Prevents multi-month lockouts across Kubernetes nodes with different boot uptimes and stops a 5-IP botnet from locking out `owner` from clean IPs.

4. **Context-Bound `MultiFernet` Envelopes & Cached `_ModelRoutingTransport` (`src/agentos/crypto.py`, `src/agentos/deployment.py`, `src/agentos/model_connections.py`)**:
   - *Decision*: Update `deployment.validate()` to validate each comma-separated key in `AGENTOS_CREDENTIAL_KEY`; add `encrypt_secret(value, *, context=...)` / `decrypt_secret(token, *, context=...)` in `crypto.py` storing an authenticated `{"ctx": ..., "v": ...}` payload when `context` is provided while seamlessly accepting legacy raw Fernet strings written before upgrade; cache one `_ModelRoutingTransport` per underlying `httpx.AsyncBaseTransport` in a `WeakKeyDictionary`.
   - *Rationale*: Zero-downtime backward compatibility with existing `agentos_dev` rows while preventing cross-table ciphertext transplanting and eliminating per-call `httpcore.AsyncConnectionPool` leaks.

5. **Direct `google-genai` Error/Response Handling & `httpx` Streaming Web Fetch (`src/agentos/image_generation.py`, `src/agentos/web_fetch.py`)**:
   - *Decision*: Remove `last_ok_body` HTTP 200 double-buffering and fake `HTTPStatusError` re-wrapping in `image_generation.py` (inspecting `genai_errors.APIError` status/message/details directly and wrapping both Attempt 1 and `include_size=False` Attempt 2 in a shared validation helper); replace the raw `httpcore` + manual `zlib` fetch loop in `web_fetch.py` with `httpx.AsyncClient(transport=PinnedAsyncTransport(...), follow_redirects=False, trust_env=False)` streaming `aiter_bytes()` / `aiter_raw()` with bounded decompression (preserving exact `fetch_too_large` / `fetch_unsupported_content_type` / `dns_non_public` error semantics while supporting `zstd`/`gzip`/`deflate`).

## Risks / Trade-offs

- **[Risk] Deployed loopback model restriction breaking synthetic minikube relay trials** → *Mitigation*: Allow loopback in `deployment.deployed()` mode when explicitly listed in `AGENTOS_MODEL_ALLOWED_HOSTS`, and add `AGENTOS_MODEL_ALLOWED_HOSTS` to synthetic relay fixtures in `deploy/minikube/` if needed while blocking unallowlisted loopback ports by default.
- **[Risk] `httpx` automatic decompression zip-bomb on `web_fetch.py`** → *Mitigation*: Use `response.aiter_bytes()` with strict cumulative decoded byte counting (`> MAX_FETCH_BYTES` aborts immediately before buffering!) while preserving trailing/truncated compressed stream detection (`httpx.DecodingError` -> `fetch_failed` / `invalid_encoding`).
