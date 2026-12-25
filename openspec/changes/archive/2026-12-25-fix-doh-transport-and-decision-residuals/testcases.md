# Manual End-to-End Test Cases — `fix-doh-transport-and-decision-residuals`

## Shared Prerequisites

- Start PostgreSQL 16+ with an isolated test database (`AGENTOS_TEST_DB_URL`) or run against a disposable workspace deployment (`http://127.0.0.1:5184` locally or `https://dev.agentos.test` on `minikube` `dev`).
- Ensure `uv sync --locked` is up to date and sign in as the workspace administrator (`owner`) and a standard member (`alice`) where multi-role verification is noted.

---

## Case `DDR-01`: Outbound Model, Image, and Gemini Decision Calls Resolve Through `google_doh` Under Fake-IP System DNS

- **Spec scenario**: `model-connections` -> *Decrypt prior credentials after master key rotation and block private HTTPS SSRF*
- **Prerequisites & roles**: Worker configured with `AGENTOS_WEB_DNS_MODE=google_doh` on a host or `minikube` cluster whose system DNS (`socket.getaddrinfo`) maps public provider hostnames (for example `api.z.ai` or `generativelanguage.googleapis.com`) to synthetic `198.18.0.0/15` Fake-IPs (`is_global=false`). Signed in as `owner`.
- **Concrete inputs**:
  - Active `kind="chat"` connection (`GLM-5.4` or `Gemini-Helium`) and active default `kind="decision"` connection (`gemini-decision-2`).
  - Task prompt in `#start`: `@PA Generate a 3-slide sample presentation outline and summary.`
- **Numbered actions**:
  1. Confirm inside the Worker environment that `AGENTOS_WEB_DNS_MODE=google_doh` and system `socket.getaddrinfo("generativelanguage.googleapis.com", 443)` returns `198.18.0.x`.
  2. Submit the prompt from `#start` and observe the live thread timeline and status header.
  3. Open **Observability -> Traces** for the completed Run and inspect both the `stage="decision"` Turn-0 preflight span and the `stage="agent"` `chat` spans.
  4. Verify that configuring an unallowlisted literal or system-resolved private IP (`https://198.18.0.107/v1`) directly on `#models` is still rejected with HTTP 422 `invalid_model_url`.
- **Observable expected results**:
  - `PinnedAsyncTransport` uses `build_direct_web_network_backend()`, resolves the real public provider IPs over Google DoH, pins the validated IP on the TCP socket, and completes both Decision preflight and main chat turns without `fetch_destination_denied` (`dns_non_public`).
  - Direct SSRF attempts targeting `198.18.0.0/15`, `127.0.0.0/8`, or RFC 1918 addresses remain blocked.
- **Evidence to record**: Completed Run ID, `model_calls` rows for `decision` (`output = 0`) and `chat`, and HTTP 422 response on `https://198.18.0.107/v1`.

---

## Case `DDR-02`: Bounded Non-Fatal Decision Fallback Preserves Active Run Banner, Budget Parity, Cooldowns, and Trace Stage Labels

- **Spec scenario**: `model-connections` -> *Record zero-output decision metering and survive upstream decision outages*
- **Prerequisites & roles**: Workspace with an active default `kind="decision"` connection (`gemini-decision-2`) and a healthy `kind="chat"` default connection. Signed in as `owner`.
- **Concrete inputs**:
  - Healthy run prompt: `Summarize the current workspace capabilities.`
  - Simulated degraded Decision responses: HTTP 503 outage, `> 256 KiB` body stream, non-finite JSON float, and HTTP 429 quota response during Channel `@mention` polling.
- **Numbered actions**:
  1. Run a healthy prompt and open the in-thread Trace Drawer (`Observability` trace inspector) on the resulting Run.
  2. Point the `kind="decision"` connection at a local stub returning HTTP 503 (or `300 KiB` of JSON bytes) while keeping the `kind="chat"` connection healthy, submit a multi-step prompt that invokes a 2-second tool (`sleep`), and watch the live active-run status pill while the tool and subsequent model turn run.
  3. Trigger an HTTP 429 response from the Decision stub during `ChannelPoller` GitHub comment triage (`run=None`), then trigger a second Channel poll within the cooldown window.
- **Observable expected results**:
  - On the healthy Run, the Trace Drawer labels the span stage as `Decision` (`决策预判` in Simplified Chinese), displays input tokens (`X / 0`) and cache hit percentage, parents routing/preflight spans under the Run's root span, and settles `RunBudget` identically in memory and on reload.
  - On the degraded Run, the oversized `> 256 KiB` stream aborts immediately without buffering the full body, `model_attempt_failed` carries `non_fatal: true`, the live thread status pill shows `Waiting for model` / `Using tool ...` rather than sticking on `Model failed`, and the task completes normally.
  - After the HTTP 429 Channel poll opens `model_cooldowns`, the next Run-less Channel poll skips the cooled-down Decision endpoint without making another upstream HTTP request.
- **Evidence to record**: Screenshot or DOM snapshot of the `Decision` trace span chip, active status pill text during fallback, and `model_cooldowns` row + stub request count (`1`).

---

## Case `DDR-03`: Scoped `DM-6` Receipt Verification Across Continuations and Monotonic Multi-Turn `DM-1b` / `DM-3` Preflight

- **Spec scenario**: `task-conversations` -> *Catch an unbacked mutation claim while passing honest status reports* & *Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn*
- **Prerequisites & roles**: Workspace with active default `gemini-decision-2` connection, a read-only Analyst Agent (`read_only` tools only), and a Builder Agent with `write_file`, `write_todos`, `ask_user`, `reasoning_enabled=true`, and 6+ deferred MCP tools. Signed in as `owner`.
- **Concrete inputs**:
  - Read-only prompt to `@Analyst`: `Review the architecture notes and summarize risks.`
  - Unbacked mutation draft test on `@Builder`: Agent calls `write_todos` only, then drafts `"I have created /report.md and pushed the branch."`
  - Resumed mutation test on `@Builder`: Agent calls `write_file("/notes.md", "ok")`, then calls `ask_user("Confirm finalizing?")`; user replies `"Yes"`, and Agent replies `"I created /notes.md as confirmed."`
  - Multi-turn thread test on `@Builder`: Turn 1 prompt `"Hello!"` (with `#turn-reasoning-effort` set to `Auto`), followed in the same `#thread/<id>` by Turn 2 prompt `"Inspect the repository pull requests and security advisories"` (selecting `Auto`).
- **Numbered actions**:
  1. Run the read-only prompt on `@Analyst` and check `model_calls` / `trace_spans` for `purpose="receipt_guard"`.
  2. Run the `write_todos`-only unbacked claim case on `@Builder` and inspect `run_events` for `decision_receipt_guard`.
  3. Run the `write_file` -> `ask_user` -> user reply continuation case on `@Builder` and inspect `run_events`.
  4. In a fresh `#start` for `@Builder`, switch `#turn-reasoning-effort` to `Auto`, send Turn 1 (`"Hello!"`), wait for completion, then select `Auto` and send Turn 2 (`"Inspect the repository pull requests and security advisories"`).
- **Observable expected results**:
  - `@Analyst` makes **zero** `receipt_guard` Decision calls.
  - `@Builder`'s `write_todos` receipt does **not** bypass `DM-6`: `decision_receipt_guard` triggers once and prompts corrective self-check.
  - On the resumed Run after `ask_user`, `DM-6` recognizes the completed `write_file` receipt from the earlier Run in the same lineage and publishes immediately without false-positive re-prompting.
  - Turn 2 evaluates `DM-1b` and `DM-3` for the new prompt, monotonically unions newly promoted MCP tools with Turn 1's promoted set, and applies the newly selected `reasoning_effort`.
- **Evidence to record**: `run_events` (`decision_receipt_guard`, `decision_turn0_preflight`) across Turn 1, checkpoint resume, and Turn 2.

---

## Case `DDR-04`: Two-Hop Continuation Reruns and Reused Subagent `tool_call_id` `/shared/` Patches

- **Spec scenario**: `peer-result-waits` -> *Recover dispatch and continuation once*
- **Prerequisites & roles**: Multi-Agent thread with `@Lead` (`mention_agent`, `ask_user`, `task`, `apply_patch`) and `@Reviewer`. Signed in as `owner`.
- **Concrete inputs**:
  - Combined wait turn where `@Lead` calls `mention_agent(target="Reviewer", wait=true)` and `ask_user("Which module?")` in the same turn; `owner` answers `"auth"`, continuation `R1` fails once (either before advancing its checkpoint or on the subsequent synthesis model turn), `owner` clicks **Rerun** (`R2`), `R2` fails on Turn 0, and `owner` clicks **Rerun** again (`R3`) or cancels.
  - Delegated `general-purpose` subagent executing `apply_patch` against `/shared/plan.md` across two consecutive turns where the model provider emits `tool_call_id="call_1"` on both turns.
- **Numbered actions**:
  1. Trigger the combined `mention_agent(wait=true)` + `ask_user` pause on `R0`, watch `@Reviewer` finish, and submit the member answer `"auth"` to enqueue `R1`.
  2. Inject transient model failures on `R1` and `R2`, click **Rerun** twice to produce `R3`, and allow `R3` to complete.
  3. Run the two-turn subagent `/shared/plan.md` `apply_patch` workflow with reused `tool_call_id="call_1"` on both turns and read `/shared/plan.md`.
- **Observable expected results**:
  - `R3` claims and materializes `"auth"` from `R0` without raising `404 Not Found`, `peer_barriers.successor` advances `R1 -> R2 -> R3` so `@Reviewer`'s frozen result is delivered without re-running `@Reviewer`, and cancelling a multi-hop continuation restores `R0`'s `cancel_checkpoint`.
  - Both Turn-1 and Turn-2 subagent patches apply to `/shared/plan.md` with distinct turn-anchored effect keys (`:1` and `:2`) instead of skipping Turn 2 as a duplicate.
- **Evidence to record**: `runs` lineage (`R0 -> R1 -> R2 -> R3`), `peer_barriers.successor`, and final contents of `/shared/plan.md`.

---

## Case `DDR-05`: Context-Bound Model Connection Ciphertext, URL-Userinfo Redaction Precision, and Sandbox Support Egress Policies

- **Spec scenario**: `model-connections` -> *Decrypt prior credentials after master key rotation and block private HTTPS SSRF*
- **Prerequisites & roles**: Signed in as `owner`; Helm 3 CLI available locally.
- **Concrete inputs**:
  - New model connection secret `sk-contextBoundModelSecret123456`.
  - Diagnostic string containing `https://registry.example.com:8443/orgs/team/members/alice@corp.com` alongside `https://user:superSecretPass@registry.example.com:8443/v1`.
- **Numbered actions**:
  1. Save a model connection on `#models` with `api_key="sk-contextBoundModelSecret123456"` and inspect `model_connection_revisions.secret` via `decrypt_secret(..., context="model_connections")` vs `decrypt_secret(..., context="event_channels")`.
  2. Pass both URLs through `redact_text` and `StreamRedactor`.
  3. Render `deploy/helm/agentos` (`--set networkPolicy.enabled=true`) and `deploy/sandbox/support` with `helm template` and inspect the emitted `NetworkPolicy` manifests.
- **Observable expected results**:
  - `decrypt_secret` succeeds for `context="model_connections"` and rejects cross-table `context="event_channels"` with `InvalidToken`, while legacy un-enveloped ciphertexts continue to decrypt cleanly.
  - `https://user:superSecretPass@...` redacts the password (`https://user:[REDACTED]@...`), whereas `https://registry.example.com:8443/orgs/team/members/alice@corp.com` remains untouched.
  - Main chart IPv6 `::/0` egress excludes `fd00:ec2::254/128` and `fe80::/10`, and `package-ingress` / `inventory-ingress` in `deploy/sandbox/support` enforce explicit `Egress` rules alongside `Ingress`.
- **Evidence to record**: Decryption check output, redacted URL strings, and rendered `NetworkPolicy` YAML snippets.

---

## Case `DDR-06`: Model Connection Form Hidden `context_window` Validation and Bilingual UI Parity

- **Spec scenario**: `model-connections` -> *Switch model connection form kinds after clearing hidden context window fields*
- **Prerequisites & roles**: Signed in as `owner` on `#models` in a desktop or mobile browser.
- **Concrete inputs**:
  - Cleared `context_window` field (`""`), switched `kind` to `Decision` (`model="gemini-decision-2"`, `base_url="https://generativelanguage.googleapis.com"`).
- **Numbered actions**:
  1. Navigate to `#models`, click **New connection**, clear the `Context window` input completely, then change `Purpose` (`kind`) from `Chat` to `Decision` (and repeat for `Image`).
  2. Click **Save** and observe the network request and saved connection card.
  3. Switch the workspace language to Simplified Chinese (`简体中文`) and verify `#turn-reasoning-effort` `Auto` (`自动`) and Trace Drawer `决策预判` labels.
- **Observable expected results**:
  - When `Purpose` switches to `Decision` or `Image`, `context_window` is both hidden and `disabled`, allowing the form to submit immediately without a silent HTML5 validation block on an unfocusable control.
  - All new labels localize cleanly between English and Simplified Chinese without altering drafts or active selections.
- **Evidence to record**: HTTP 201 `/api/model-connections` response and bilingual UI screenshots.
