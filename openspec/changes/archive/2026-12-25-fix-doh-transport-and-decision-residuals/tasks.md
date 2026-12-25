# Tasks

Manual end-to-end casebook: [testcases.md](testcases.md) (`DDR-01` through `DDR-06`).

## 1. Pinned Transport DoH Resolution, Secret Context Binding, Redaction, and NetworkPolicy Hardening

- [x] 1.1 Restore `connect_unix_socket` and `sleep` inside `PinnedPublicNetworkBackend`, forward `allow_any_port` through `build_direct_web_network_backend`, and set `PinnedAsyncTransport`'s default `network_backend` to `build_direct_web_network_backend(allow_any_port=allow_any_port)` in `src/agentos/web_fetch.py`; verify with regression tests simulating `198.18.0.x` Fake-IP system DNS + `AGENTOS_WEB_DNS_MODE=google_doh` (`DDR-01`).
- [x] 1.2 Encrypt saved model API keys with `encrypt_secret(raw_api_key, context="model_connections")` in `src/agentos/model_connections.py`, exclude `/`, `?`, and `#` from URL-userinfo redaction patterns in `src/agentos/redaction.py`, and complete IPv6 IMDS exclusions and `package-ingress` / `inventory-ingress` egress rules in `deploy/helm/agentos/templates/networkpolicy.yaml` and `deploy/sandbox/support/templates/{cache.yaml,inventory.yaml}`; verify `tests/test_model_connections.py`, `tests/test_rescan_fixes.py`, and `tests/test_sandbox_https_chart.py` pass (`DDR-05`).

## 2. Gemini Decision Transport Bounds, Numeric Safety, Budget Parity, and Cooldowns

- [x] 2.1 Enforce a `256 KiB` streaming response cap in `_DecisionSdkTransport`, wrap full response parsing inside the non-fatal `try/except` block with finite float and `INT4` token clamping, synchronize optional `RunBudget` reservations/settlements, check active `model_cooldowns` even when `run=None`, fall back `parent_span_id` to `root_run_span_id`, and emit `request_id` + `non_fatal: true` + `gen_ai.usage.cache_read_input_tokens` in `src/agentos/decision_model.py` (plus `request_id` parity in `src/agentos/image_generation.py`); verify with unit/integration tests in `tests/test_decision_models.py` (`DDR-02`).

## 3. DM-6 Mutating Receipt Lineage, Multi-Turn DM-1b/DM-3 Preflight, Multi-Hop Reruns, and Subagent Patch Ordinals

- [x] 3.1 Compute explicit `mutating_tool_names` for `PreFinishReceiptGuardMiddleware` (`DM-6`) in `src/agentos/deep_graph.py` (excluding read-only Agents and `write_todos`/`send_update`/`sleep`) and query completed mutating receipts across the Run's `budget_owner` / `resumed_from_run` lineage, and extend `_run_turn0_decision_preflight` in `src/agentos/deep_execution.py` to union prior branch promotions monotonically and evaluate `DM-3` on Turn 2+ user prompts while keeping checkpoint continuations fixed; verify in `tests/test_decision_models.py` (`DDR-03`).
- [x] 3.2 Resolve recursive `resumed_from_run` ancestors in `peer_waits.materialize` and `peer_waits.stop_run` (`src/agentos/peer_waits.py`), unconditionally advance `peer_barriers.successor` on `Store.rerun` (`src/agentos/store_submission.py`), and anchor subagent `/shared/` `apply_patch` ordinals via `_resolve_subagent_tool_ordinal` (`src/agentos/apply_patch_tool.py`); verify two-hop rerun and reused-`tool_call_id` tests pass in `tests/test_rescan_fixes.py` (`DDR-04`).

## 4. UI Non-Fatal Status, Decision Trace Stage, Composer Effort Option, and Full Verification

- [x] 4.1 Ignore `non_fatal` `model_attempt_failed` events and match `call_id` fallbacks in `summarizeActiveRun`, add an optional `Auto` (`value=""`) choice to `#turn-reasoning-effort`, disable hidden `context_window` inputs on `image`/`decision` model forms (`src/agentos/static/workspace.js`), add localized `traceStageDecision` / `effortAuto` strings and `decision` span token/cache rendering (`src/agentos/static/observability.js`, `src/agentos/static/strings.js`), and refresh static SHA-256 `?v=` query parameters in `src/agentos/static/index.html`; verify browser UI and full QA regression (`DDR-02`, `DDR-06`).

## Workflow follow-up

- Run `openspec validate fix-doh-transport-and-decision-residuals --strict`, complete `openspec-verify-change`, publish `testcases/fix-doh-transport-and-decision-residuals.md` and link it in `testcases/README.md`, archive the change, and roll out the verified image to `minikube` `dev`.
