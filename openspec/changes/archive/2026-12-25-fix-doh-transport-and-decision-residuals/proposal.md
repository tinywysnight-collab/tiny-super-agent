# Proposal

## Why

On clusters running behind a transparent Fake-IP host tunnel (such as `minikube` `dev` with `AGENTOS_WEB_DNS_MODE=google_doh`), `PinnedAsyncTransport` still defaulted to `PinnedPublicNetworkBackend()` using system `socket.getaddrinfo`, causing chat, image, Gemini Decision, and remote MCP requests to resolve synthetic `198.18.0.x` non-public addresses and fail SSRF checks in 4–11 ms. In addition, the four-agent post-`e0091cc` deep rescan surfaced residual boundary defects in `PinnedPublicNetworkBackend.sleep`, `DM-6` pre-finish receipt verification, multi-turn `DM-1b`/`DM-3` preflight reuse, two-hop continuation reruns, non-fatal Decision UI status rendering, Decision response size/numeric bounds, context-bound model secret writes, and Kubernetes egress policy coverage.

## What Changes

- Wire `PinnedAsyncTransport` to default its `network_backend` to `build_direct_web_network_backend(allow_any_port=allow_any_port)` so outbound model, Gemini Decision, image generation, remote MCP, and Channel HTTP clients honor `AGENTOS_WEB_DNS_MODE=google_doh` while retaining strict SSRF public-IP pinning, and restore `connect_unix_socket` and `sleep` inside `PinnedPublicNetworkBackend`.
- Harden `evaluate_workspace_decisions` (`src/agentos/decision_model.py`) with a `256 KiB` streaming response cap, full `try/except` coverage around response parsing, finite/clamped numeric and `INT4` token bounds, optional `RunBudget` deadline and call/token accounting, read-only cooldown checks when `run=None`, `root_run_span_id` fallback parenting, and `non_fatal: true` / `request_id` event parity.
- Refine `PreFinishReceiptGuardMiddleware` (`DM-6`) to inspect only actual enabled file and external mutating tools (excluding read-only Agents and internal coordination tools such as `write_todos` and `send_update`) and aggregate completed mutating receipts across the Run's continuation lineage.
- Allow multi-turn conversations (`is_continuation=False` on Turn 2+) to monotonically union newly promoted `DM-1b` MCP tools onto prior checkpoint-branch promotions and re-evaluate `DM-3` `reasoning_effort` (plus expose an optional `Auto` effort choice in the composer without changing Agent defaults, and disable hidden `context_window` inputs on `image`/`decision` model forms).
- Resolve ancestor continuation chains in `peer_waits.materialize` / `peer_waits.stop_run`, unconditionally advance `peer_barriers.successor` on continuation reruns, and anchor subagent `/shared/` `apply_patch` ordinals via reverse turn lookup so reused provider `tool_call_id`s never collide.
- Update active-run UI status summarization and trace rendering (`workspace.js`, `observability.js`, `strings.js`) to ignore non-fatal Decision fallback attempts and display `decision` trace stages and cache metrics cleanly; bind `model_connections.save` secrets to `context="model_connections"`, tighten URL-userinfo redaction so `:port/path/.../user@host` paths are not over-redacted, and complete IPv6 IMDS exclusions and sandbox-support egress `NetworkPolicy` rules.

## Capabilities

### New Capabilities

### Modified Capabilities
- `model-connections`: Route pinned outbound model and Decision transports through the configured Worker DNS backend (`system` or `google_doh`), enforce `256 KiB` streaming and finite numeric bounds plus `RunBudget`/cooldown/span parity on Decision calls, bind saved model secrets to `context="model_connections"`, and disable hidden `context_window` form controls for `image` and `decision` kinds.
- `task-conversations`: Scope `DM-6` pre-finish receipt verification strictly to enabled file/external mutating tools across continuation lineages, extend `DM-1b`/`DM-3` preflight monotonically across multi-turn threads with an optional `Auto` composer effort option, keep non-fatal Decision fallbacks from polluting active run status banners, and anchor subagent `/shared/` `apply_patch` ordinals to the active assistant turn.
- `peer-result-waits`: Preserve member answer lookup, barrier `successor` pointers, and cancellation checkpoint rollback across multi-hop continuation reruns.

## Impact

- **Backend runtime & storage**: `src/agentos/web_fetch.py`, `src/agentos/decision_model.py`, `src/agentos/model_recovery.py`, `src/agentos/model_connections.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/peer_waits.py`, `src/agentos/store_submission.py`, `src/agentos/apply_patch_tool.py`, `src/agentos/redaction.py`, `src/agentos/image_generation.py`.
- **Frontend SPA**: `src/agentos/static/workspace.js`, `src/agentos/static/observability.js`, `src/agentos/static/strings.js`, `src/agentos/static/index.html`.
- **Kubernetes Helm templates**: `deploy/helm/agentos/templates/networkpolicy.yaml`, `deploy/sandbox/support/templates/cache.yaml`, `deploy/sandbox/support/templates/inventory.yaml`.
- **Tests & casebooks**: `tests/test_decision_models.py`, `tests/test_rescan_fixes.py`, `tests/test_model_connections.py`, `testcases/fix-doh-transport-and-decision-residuals.md`, `testcases/README.md`.
