# Manual End-to-End Acceptance Cases: `integrate-gemini-decision-models`

All scenarios below run against an isolated disposable schema in PostgreSQL `agentos_test` (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test`), leaving `agentos_dev` and `agentos_uat` untouched.

## Shared Prerequisites

1. Sync locked dependencies from the repository root:
   ```sh
   uv sync --locked
   ```
2. Start a temporary API, Worker, and local stub (or real Google AI Studio endpoint with a Gemini API key) against a fresh schema in `agentos_test`:
   ```sh
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3Dtest_manual_decisions"
   export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   uv run agentos init
   uv run agentos serve --port 5194
   ```

---

### Case `DM-01`: Create a workspace-default Gemini Decision connection independently of the chat default and switch UI languages

- **Spec scenarios**:
  - `model-connections` — *Configure a workspace-default Gemini decision connection independently of chat defaults*
  - `interface-localization` — *Switch languages while editing a decision model connection*
- **Role**: Workspace administrator (`owner`) and ordinary member (`teammate`)
- **Actions**:
  1. Sign in as `owner`, open `#models`, verify an existing `kind="chat"` connection is marked as the workspace chat default (`is_default: true`), and select `Decision routing` (`kind="decision"`) in the new connection form.
  2. Enter name `Gemini Decision`, model `gemini-decision-2`, base URL `https://generativelanguage.googleapis.com` (or local stub URL), API key, and check `Workspace default`, then switch interface language from English to Simplified Chinese (`简体中文`) before clicking Save.
  3. Click Save, inspect `GET /api/models` as both `owner` and `teammate`, and open `#agents` to inspect primary, fallback, and image model pickers.
  4. Attempt `POST /api/model-connections` with `kind="decision"` and `protocol="openai"` or `input_media=["image"]`.
- **Expected results**:
  - Switching languages preserves the unsaved `Gemini Decision` draft and localizes the `决策路由` badge and Gemini protocol lock notice.
  - After saving, `GET /api/models` shows `kind: "decision"`, `is_decision_default: true` on `Gemini Decision` while keeping `is_default: true` on the conversational chat default (with zero secret values returned).
  - `#agents` primary, fallback, and image model dropdowns exclude `Gemini Decision`.
  - Invalid `protocol` or non-empty `input_media` on `kind="decision"` returns HTTP 422.
- **Evidence to record**: `#models` English/Chinese screenshots, `GET /api/models` JSON excerpt, and HTTP 422 response body.

---

### Case `DM-02`: Zero-output decision token metering, `stage="decision"` trace spans, and non-fatal outage fallback

- **Spec scenario**: `model-connections` — *Record zero-output decision metering and survive upstream decision outages*
- **Role**: Authenticated member (`owner`)
- **Actions**:
  1. With `Gemini Decision` active as the workspace decision default, submit an unmentioned task prompt (`Audit the Kubernetes Ingress TLS settings`).
  2. Inspect `model_calls`, `run_events`, and `GET /api/threads/{thread}/traces` for the completed Run.
  3. Point `Gemini Decision` at an endpoint returning HTTP 503 (or timing out after `4.5 s`) and submit a second unmentioned task.
- **Expected results**:
  - Run 1 records a `model_calls` row for `gemini-decision-2` with `input > 0`, `output = 0`, and `price_revision` matching `Gemini Decision`, plus a `stage="decision"` span in Trace Explorer.
  - Run 2 catches the decision endpoint failure within the `4.0 s` timeout, falls back seamlessly to standard generative routing and execution, and completes the user's task without error.
- **Evidence to record**: `model_calls` row (`model`, `input`, `output`, `price_revision`), `trace_spans` row (`operation = 'decision'`), and Run 2 completion status.

---

### Case `DM-03`: Turn-0 `choice` routing, sticky Top-K deferred MCP tool pre-promotion, and dynamic `reasoning_effort`

- **Spec scenario**: `task-conversations` — *Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn*
- **Role**: Authenticated member (`owner`)
- **Prerequisites**: Workspace with `General Agent` and `GitHub Reviewer` (bound to an HTTP MCP server exposing 8 deferred tools, with `reasoning_enabled=true`, default `reasoning_effort="medium"`).
- **Actions**:
  1. Submit an unmentioned prompt (`List open pull requests and check review comments on org/repo`) without setting a per-message `reasoning_effort` override.
  2. Inspect the Turn-0 outgoing chat model `tools[]` list and `reasoning_effort` parameter, then simulate a Turn-1 failure and trigger `POST /api/tasks/{id}/rerun` (`rerun_from_checkpoint`).
- **Expected results**:
  - `DM-1a` routes the unmentioned task to `GitHub Reviewer` in a single `choice` prefill pass.
  - `DM-1b` + `DM-3` pre-promotes at most 5 relevant deferred MCP tools (`noul >= 0.55`, sorted lexicographically) directly into Turn-0 `tools[]` (eliminating an extra `read_file` turn on `/mcp-tools/.../SKILL.md`) and selects the appropriate initial `reasoning_effort`.
  - On checkpoint rerun, the Worker reloads the persisted `pre_unlocked_mcp_wires` list so Turn-0 and Turn-1 `tools[]` remain byte-identical without busting prompt caches.
- **Evidence to record**: `run_events` `decision` records, Turn-0 vs rerun `tools[]` wire names, and final thread reply.

---

### Case `DM-04`: Fast multi-Agent stage-topology `choice` pre-classification (`DM-2a`)

- **Spec scenario**: `multi-agent-threads` — *Plan a two-peer parallel or sequential stage batch without a generative planner round-trip*
- **Role**: Authenticated member (`owner`) in a multi-Agent thread (`@security` and `@perf`)
- **Actions**:
  1. Send `@security @perf Review the authentication middleware and connection pooling independently in parallel.`
  2. Send `@security @perf Have @security audit the OAuth flow first, then have @perf benchmark the resulting fixes.`
- **Expected results**:
  - Prompt 1 classifies `parallel_all` via `decisions.create` (`confidence >= 0.65`) and schedules `[["security", "perf"]]` without invoking the generative stage planner.
  - Prompt 2 classifies `sequential_forward` and schedules `[["security"], ["perf"]]` directly; low-confidence or 5-Agent prompts delegate to `invoke_router_structured`.
- **Evidence to record**: `run_events` (`action = 'plan_stages'`, `decision_source = 'gemini_decision'`) and `task_work_items.stage_index`.

---

### Case `DM-05`: Semantic Watchdog `no_progress` adjudication suppresses false-positive nudges (`DM-5`)

- **Spec scenario**: `watchdog` — *Suppress a false-positive no-progress nudge during productive investigation*
- **Role**: Authenticated member (`owner`)
- **Actions**:
  1. Run a multi-step read-only investigation that crosses the syntactic `no_progress` turn threshold while `Gemini Decision` classifies the sanitized operation trajectory as `making_progress` (`confidence >= 0.70`).
  2. Run a second task where the Agent repeats unproductive empty searches and `Gemini Decision` classifies `semantic_loop`.
- **Expected results**:
  - In Run 1, Watchdog records an `observed` span with `agentos.watchdog.decision_verdict = "making_progress"`, resets the `no_progress` window, and injects zero disruptive prompt nudges.
  - In Run 2, Watchdog proceeds immediately with its `nudge` / `wrap_up` enforcement.
- **Evidence to record**: `trace_spans` attributes (`agentos.watchdog.decision_verdict`, `disposition`) for both runs.

---

### Case `DM-06`: Pre-finish side-effect claim-vs-receipt guard catches unbacked mutation claims (`DM-6`)

- **Spec scenario**: `task-conversations` — *Catch an unbacked mutation claim while passing honest status reports*
- **Role**: Authenticated member (`owner`)
- **Actions**:
  1. Have an Agent with mutating tools enabled (`write_file` or mutating MCP tool) emit a Turn-0 text reply claiming `I have created the deployment report and opened PR #42` without invoking any mutating tool.
  2. Have the Agent on the corrective retry either invoke the tool or honestly state that no mutation was performed.
- **Expected results**:
  - `DM-6` detects `claims_completed_mutation` (`noul >= 0.75`) with zero successful mutating tool receipts (`score < 1.0`), withholds premature completion once, and prompts the model to verify against actual tool receipts before publishing the honest final answer.
- **Evidence to record**: `run_events` `decision_receipt_guard` entry and final published assistant message.

---

### Case `DM-07`: GitHub Channel `@mention` polite-acknowledgement noise triage (`DM-7`)

- **Spec scenario**: `event-channels` — *Ignore high-confidence polite acknowledgement mentions while dispatching actionable requests*
- **Role**: Workspace administrator (`owner`) with an active GitHub polling Channel (`@super-agent`)
- **Actions**:
  1. Post PR comment 1 from a mapped GitHub user: `@super-agent thanks, looks great!` (`non_actionable_ack`, `confidence = 0.94`) and run one `ChannelPoller.once()` cycle.
  2. Post PR comment 2 from the same user: `@super-agent please check why the HSTS header is missing on /health` (`actionable_request`, `confidence = 0.96`) and run one `ChannelPoller.once()` cycle.
- **Expected results**:
  - Comment 1 is recorded in `channel_events` (`event_key LIKE 'ignored_non_actionable:%'`) and spawns **zero** Runs.
  - Comment 2 dispatches a new Run in the canonical PR thread normally.
- **Evidence to record**: `channel_events` rows (`event_key`) and `runs` count for the PR task.
