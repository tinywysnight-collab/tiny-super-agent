# Tasks

Manual end-to-end acceptance cases are maintained in [testcases.md](testcases.md) (`RD-01` through `RD-08`).

## 1. Runtime Concurrency, Continuation Reruns & Child Idempotency (P0 Bugs)

- [x] 1.1 Enforce intra-turn read-write barriers across concurrent `read_only=True` and mutating business tools in `src/agentos/deep_graph.py`, and verify mixed `[read, read, write]` and `[write, read, read]` unit/integration tests pass (`RD-01`).
- [x] 1.2 Strip top-level automatic `payload["cache_control"]` before applying stable Anthropic prompt-cache breakpoints and filter unsigned legacy checkpoint `thinking` blocks in `src/agentos/deep_model.py`, verifying `<= 4` markers and zero tail cache-write tax (`RD-02`).
- [x] 1.3 Advance `peer_barriers.successor` on `peer_resume=True` continuation reruns in `src/agentos/store_submission.py` and resolve `peer_waits.call_ids` across `successor` in `src/agentos/peer_waits.py`, verifying single and double continuation rerun tests pass (`RD-03`).
- [x] 1.4 Replace `Database._async_ckpt_locks` `id(loop)` keying with `weakref.WeakKeyDictionary` in `src/agentos/db.py`, support empty root-prefix `SearchOp(())` in `src/agentos/shared_store.py`, and derive deterministic `AIMessage.tool_calls` ordinals for parallel child sandbox calls and parent-anchored `/shared/` `effect_key`s in `src/agentos/sandbox_tools.py`, `src/agentos/apply_patch_tool.py`, and `src/agentos/deep_graph.py`, verifying targeted regression tests pass (`RD-03`, `RD-04`).
- [x] 1.5 Prune completed, paused, or cancelled per-run streaming drafts in `src/agentos/static/workspace.js` (refreshing `?v=` in `src/agentos/static/index.html`) and stream-redact sandbox command chunks via `StreamRedactor` prior to `12 KiB` head/tail slicing in `src/agentos/sandbox_provider.py`, verifying multi-Agent handoff UI and boundary-redaction tests pass (`RD-04`, `RD-05`).

## 2. Security, Deployment & Resource-Leak Hardening (P0 Security)

- [x] 2.1 Persist UTC wall-clock timestamps in cross-replica PostgreSQL `login_throttles` without unauthenticated `global:{username}` lockout DoS, pass validated `forwarded_allow_ips` to `uvicorn.run`, and emit HTTPS `Strict-Transport-Security` with tightened CSP `connect-src 'self'` in `src/agentos/api.py`, `src/agentos/store_auth_agents.py`, and `src/agentos/main.py`, verifying login/header security tests pass (`RD-06`).
- [x] 2.2 Validate comma-separated `MultiFernet` keyrings in `src/agentos/deployment.py`, add backward-compatible context-bound secret helpers in `src/agentos/crypto.py`, support optional `AGENTOS_SANDBOX_INVENTORY_CA_FILE` TLS in `src/agentos/sandbox_provider.py`, gate deployed loopback model URLs on `AGENTOS_MODEL_ALLOWED_HOSTS` (updating synthetic minikube relay fixtures if needed), enforce Gemini chat model-ID regex, and cache `_ModelRoutingTransport` pools in `src/agentos/model_connections.py` and `src/agentos/deep_model.py`, verifying deployed validation and model SSRF tests pass (`RD-06`, `RD-07`).
- [x] 2.3 Block public-PKCE MCP OAuth servers with a pinned public `issuer` from targeting internal/loopback OAuth endpoints, bound OAuth metadata/token responses to `256 KiB`, safely merge query parameters, verify `callback` origin in `src/agentos/mcp_oauth.py` and `src/agentos/mcp_api.py`, bound incoming WebSocket frames in `src/agentos/workspace_events.py`, reject `.`/`..` GitHub repo segments and non-finite `Retry-After` delays in `src/agentos/channels.py`, and suppress unbounded `pip install` stdout in `src/agentos/worker_plugins.py`, verifying OAuth/channel/WS tests pass (`RD-07`).
- [x] 2.4 Extend `StreamRedactor` and `runtime_env_secrets()` in `src/agentos/redaction.py` for cross-chunk URL userinfo holdback, post-`512`-space overflow newlines and escaped JSON quotes, comma-separated `AGENTOS_CREDENTIAL_KEY` splitting, and libpq DSN password extraction, and attest `osb-squid:3128` for `approved_https` while tightening `agentos-role: execute` and adding optional Helm `NetworkPolicy` templates in `src/agentos/sandbox_inventory.py`, `deploy/sandbox/support/`, and `deploy/helm/agentos/`, verifying redaction and Kubernetes manifest tests pass (`RD-05`, `RD-08`).

## 3. Half-Migrated Wrapper & Duplication Slimming (P1 Cleanup)

- [x] 3.1 Remove HTTP 200 `last_ok_body` double-buffering/re-parsing and `APIError -> HTTPStatusError` re-wrapping while unifying Attempt-1 and Attempt-2 `ValidationError` handling in `src/agentos/image_generation.py`, verifying `tests/test_image_generation.py` passes (`RD-02`).
- [x] 3.2 Reuse process-scoped locked rotating file handlers in `src/agentos/telemetry.py`, unify duplicated workspace/global metric SQL aggregations in `src/agentos/observability_api.py`, and replace the manual `httpcore` + `zlib` loop in `src/agentos/web_fetch.py` with `httpx.AsyncClient(transport=PinnedAsyncTransport(...))` bounded streaming decode, verifying observability and web-fetch suites pass (`RD-08`).

## 4. End-to-End Integration Verification

- [x] 4.1 Register any new regression test module in `tests/qa_catalog.py` and verify `uv run ruff check src/ tests/ scripts/`, `uv run mypy --strict src/`, `openspec validate --strict`, and `uv run python scripts/qa.py affected` pass with zero regressions (`RD-01`–`RD-08`).

## Workflow follow-up

- Verify implementation completeness against all delta specs and publish `testcases.md` to `testcases/fix-rescan-defects-and-slim-wrappers.md` linked in `testcases/README.md`.
- Sync delta specs to `openspec/specs/`, validate `--specs --strict`, and archive the change before starting `integrate-gemini-decision-models`.
