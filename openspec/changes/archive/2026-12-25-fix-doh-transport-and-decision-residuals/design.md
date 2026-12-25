# Design

## Context

See `proposal.md` for motivation and scope. On `minikube` `dev`, Worker Pods run with `AGENTOS_WEB_DNS_MODE=google_doh` because host-proxy transparent DNS returns RFC 2544 (`198.18.0.0/15`) Fake-IPs (`is_global == False`). `web_fetch` and `web_search` call `build_direct_web_network_backend()`, whereas `PinnedAsyncTransport()` defaulted to `PinnedPublicNetworkBackend()`, bypassing DoH for `_ModelRoutingTransport`, `_McpRoutingTransport`, and GitHub Channel clients. At the same time, post-`e0091cc` four-agent line-by-line review identified concrete boundary gaps in `PinnedPublicNetworkBackend.sleep`, `DM-6` mutating receipt classification, Turn-2+ `DM-1b`/`DM-3` reuse, two-hop continuation reruns, non-fatal Decision UI status rendering, Decision response size/numeric bounds, context-bound model secret writes, URL-userinfo redaction boundaries, and sandbox-support egress policies.

## Goals / Non-Goals

**Goals:**
- Ensure every `PinnedAsyncTransport` caller honors `AGENTOS_WEB_DNS_MODE` (`system` by default, `google_doh` when configured) while preserving strict SSRF public-IP validation and port rules (`allow_any_port`).
- Eliminate false-positive and false-negative triggers in `PreFinishReceiptGuardMiddleware` (`DM-6`), multi-turn `DM-1b`/`DM-3` preflight, and non-fatal Decision UI status banners without changing existing single-Agent or multi-Agent user workflows.
- Close multi-hop continuation rerun, subagent `/shared/` patch ordinal, Decision response memory/numeric bounds, `model_connections` ciphertext context binding, and Kubernetes egress defense-in-depth items with zero new runtime dependencies.

**Non-Goals:**
- Replacing the direct Google DoH resolver with `dnspython` or introducing `pgvector` long-term memory and `src/agentos/evals/` (tracked as separate roadmap milestones).

## Decisions

1. **Unify `PinnedAsyncTransport` default `network_backend` on `build_direct_web_network_backend(allow_any_port=allow_any_port)`**:
   - *Rationale*: `parse_worker_web_dns_mode()` defaults to `"system"` in tests, local CLI, and standard clusters, and switches to `"google_doh"` only when `AGENTOS_WEB_DNS_MODE=google_doh` is explicitly configured on the Worker. Passing `allow_any_port=allow_any_port` through `build_direct_web_network_backend` preserves custom-port support for verified public model/MCP endpoints while keeping `80/443`-only enforcement for `web_fetch`/`web_search`. Moving `connect_unix_socket` and `sleep` back inside `PinnedPublicNetworkBackend` restores full `httpcore.AsyncNetworkBackend` interface compliance.
2. **Bound `_DecisionSdkTransport` to `256 KiB`, clamp numeric outputs, and synchronize `RunBudget`**:
   - *Rationale*: `google.genai` buffers HTTP 200 JSON responses via `aread()`. Wrapping `response.stream` in a `256 KiB` byte-counting `httpx.AsyncByteStream` (matching `mcp_oauth.py`) prevents memory spikes from misconfigured custom endpoints while easily fitting structured `choice`/`noul`/`score` batches (`< 8 KiB`). Wrapping response parsing inside the non-fatal `try/except`, clamping floats with `math.isfinite` and token counts to `[0, 2147483647]` (`cached <= input`), checking read-only `model_cooldowns` even when `run=None`, falling back `parent_span_id` to `root_run_span_id`, and reserving/settling optional `RunBudget` keep in-memory and database accounting identical across crash recovery.
3. **Explicit `mutating_tool_names` & Run-lineage receipt query for `DM-6`**:
   - *Rationale*: `read_only_wires` marks internal coordination tools (`write_todos`, `send_update`, `sleep`, `mention_agent`) as `False` for concurrency ordering, which does not mean external/file mutation. Computing `mutating_tool_names` strictly from enabled file/image/sandbox system tools (`write_file`, `edit_file`, `delete`, `apply_patch`, `generate_image`, `execute`) plus enabled non-`read_only` external/MCP tools gives 100% read-only Agents zero Decision overhead, prevents `write_todos` from masking hallucinated mutations, and querying `tool_calls` across `budget_owner` (plus recursive `resumed_from_run` lineage) credits legitimate mutations completed before `ask_user` or `rerun`.
4. **Monotonic multi-turn `DM-1b` promotion & optional `Auto` composer effort**:
   - *Rationale*: On `is_continuation=True`, returning the persisted preflight preserves identical checkpoint-resume `tools[]`. On a new user turn (`is_continuation=False`) in an existing thread, unioning prior branch promotions with newly promoted tools (`sorted(prior_wires | new_wires)`) keeps previously unlocked tools callable while allowing Turn 2+ to pre-unlock new tools and run `DM-3` when `reasoning_effort` is unset. Adding `<option value="">Auto</option>` to `#turn-reasoning-effort` without changing the default selected Agent `reasoning_effort` preserves all existing UI expectations while letting users opt into per-turn `DM-3`.
5. **Recursive `resumed_from_run` ancestor lookup in `peer_waits`**:
   - *Rationale*: Walking the `WITH RECURSIVE anc` chain from `run["resumed_from_run"]` in `materialize` and `stop_run` (and advancing `peer_barriers.successor` whenever `successor = latest["id"]` in `Store.rerun`) handles arbitrary N-hop reruns for both pure `ask_user` waits and combined `mention_agent(wait=true)` + `ask_user` barriers.

## Risks / Trade-offs

- **[Risk] Changing default `#turn-reasoning-effort` selection could break existing UI workflows** → *Mitigation*: Keep `agent.reasoning_effort || "medium"` as the default selected value and add `Auto` (`value=""`) as an explicit selectable option.
- **[Risk] Existing unit test `test_model_connections.py` decrypts raw `model_connection_revisions.secret` directly with `Fernet(master)`** → *Mitigation*: Update that assertion to `decrypt_secret(token, context="model_connections")` while preserving backward-compatible `decrypt_secret` reads for all pre-existing rows in `agentos_dev`.
- **[Risk] Helm chart tests in `test_sandbox_https_chart.py` assert exact `NetworkPolicy` document keys** → *Mitigation*: Extend the existing `package-ingress` and `inventory-ingress` `NetworkPolicy` resources to include `Egress` rules rather than adding extra policy document names that alter key-set differences.
