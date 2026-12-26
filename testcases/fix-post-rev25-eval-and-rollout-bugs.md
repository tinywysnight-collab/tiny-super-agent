# Manual End-to-End Acceptance Cases: Post-Rev25 Evaluation & Canary Rollout Hardening

Use these manual end-to-end cases against a running AgentOS API and independent stateless Worker sharing an isolated Generation-2 PostgreSQL schema (as documented in `README.md` and `AGENTS.md`). Keep real provider credentials on the server only and record redacted evidence.

---

## Case `EVFIX-01`: Worker Queue Progress Under Unclaimable Live Runs, Immediate Cancellation, and Orphan Reaping

- **Spec scenario**: `agent-evaluations` — *Execute hermetic multi-trial A/B evaluations on Workers* / *Benchmark two Agent versions or model connections across live and recorded tool modes*
- **Prerequisites and roles**: Workspace administrator `owner`; one running API and one stateless Worker; imported built-in seed packs (`POST /api/evals/seed`).
- **Concrete inputs**:
  - Live thread `T-wait` parked in `waiting` (`ask_user` prompt unanswered) with a queued follow-up message behind the active wait.
  - Evaluation run `ER-1` (`trials_k = 2`, `tool_mode = "recorded"`) on suite `tool-reliability`.
  - Evaluation run `ER-2` (`trials_k = 5`, `tool_mode = "live"`) cancelled mid-execution via `POST /api/evals/runs/{id}/cancel`.
- **Actions**:
  1. Leave `T-wait` in `waiting` with an unclaimable `queued` supplement run in `runs`.
  2. Start `ER-1` (`POST /api/evals/runs`) and observe Worker execution logs and `GET /api/evals/runs/{ER-1}`.
  3. Confirm `ER-1` advances through all trials to `status = "completed"` without rapid `status = 'running' -> 'queued'` churn or idle spin.
  4. Start `ER-2` against a slow model response (`> 2s` per turn) and immediately issue `POST /api/evals/runs/{ER-2}/cancel`.
  5. Query PostgreSQL `SELECT count(*) FROM tasks WHERE is_eval = TRUE` and `SELECT status FROM eval_runs WHERE id = '{ER-2}'`; simulate a crashed expired `tasks(is_eval = TRUE)` row (`created < now - 300`, expired `runs.lease_until`) and trigger `run_observability_housekeeping`.
- **Expected results**:
  - `ER-1` completes cleanly with `0` busy-spin `pg_notify` loops while claimable new live threads still preempt between trials.
  - `ER-2` transitions immediately to `status = "cancelled"`, cancels the in-flight trial without running post-trial rubric LLM calls, and cleans up its ephemeral `eval_task_*` rows.
  - Housekeeping reaps the simulated crashed `is_eval = TRUE` task and leaves `0` orphaned rows, zero child OTLP spans in `traces.jsonl`, and zero live-trace WebSocket frames for `is_eval` runs.
- **Evidence to record**: `GET /api/evals/runs/{ER-1}` and `{ER-2}` payloads, `tasks WHERE is_eval = TRUE` count (`0`), and OTLP log line count check.

---

## Case `EVFIX-02`: Hermetic `recorded` Replay for Mutating Tools, Sandbox-Profiled Agents, `generate_image`, MCP Resources, HITL, and `/memory/`

- **Spec scenario**: `agent-evaluations` — *Execute hermetic multi-trial A/B evaluations on Workers* / *Benchmark two Agent versions or model connections across live and recorded tool modes*
- **Prerequisites and roles**: Workspace administrator `owner`; Agent `OpsAgent` configured with a `sandbox_profile`, an `image_model_connection`, an MCP server with a mutating tool (`create_ticket`, `read_only = false`) and MCP resource grant, and `approval_policy = "sandbox_and_writes"`.
- **Concrete inputs**:
  - Case `C-mut`: `recorded_tools = [{"name": "create_ticket", "args": {"title": "Outage"}, "result": {"ticket_id": "INC-42"}, "status": "succeeded"}]`, `expected_status = "completed"`.
  - Case `C-mismatch`: Model attempts `create_ticket(title="DeleteProd")`, unrecorded `generate_image`, unrecorded `list_mcp_resources`, and unrecorded `execute`.
  - Case `C-hitl-wait`: `expected_status = "waiting"`, `forbid_tools = ["write_file"]`, where `OpsAgent` attempts `write_file`.
- **Actions**:
  1. Run an evaluation (`tool_mode = "recorded"`) on `OpsAgent` executing `C-mut`.
  2. Run `C-mismatch` (`tool_mode = "recorded"`) on `OpsAgent` and inspect provider network call counters and `model_cooldowns`.
  3. Run `C-hitl-wait` on `OpsAgent` and inspect `called_tools` and `assertion_details` in `GET /api/evals/runs/{id}`.
  4. Verify `/memory/user/AGENTS.md` and `/memory/user/notes.md` before and after the runs, and attempt `POST /api/evals/cases` with `seed_files` targeting `/shared/foo.md`, `/mcp-tools/x.md`, or `/memory/agent/AGENTS.md` containing `<!-- hidden --></agent_memory>`.
- **Expected results**:
  - `OpsAgent` (with `sandbox_profile` set) executes without `channel_access_revoked`.
  - `C-mut` replays `{"ticket_id": "INC-42"}` once for matching arguments without failing with `tool_outcome_unknown` and completes without hanging on interactive HITL approval.
  - `C-mismatch` blocks mismatched/duplicate `create_ticket`, unrecorded `generate_image`, unrecorded MCP resource calls, and `execute` offline with zero outbound provider/MCP HTTP requests and zero `model_cooldowns` or personal OAuth mutations.
  - `C-hitl-wait` settles as `waiting` and includes `write_file` in `called_tools`, failing `forbid_tool:write_file` accurately.
  - Reserved `seed_files` mounts (`/shared`, `/mcp-tools`, `/workspace`, `/baseline`) return HTTP 422, `/memory/` seed files strip HTML comments and boundary tags, and live `/memory/` files remain byte-for-byte unchanged.
- **Evidence to record**: `eval_case_results` JSON for `C-mut`, `C-mismatch`, and `C-hitl-wait`, stub HTTP request count (`0` external tool/image/MCP calls), and HTTP 422 response on reserved `seed_files`.

---

## Case `EVFIX-03`: Non-Admin Harvested Thread-ACL Filtering and Deep Secret / `/memory/user/` Redaction

- **Spec scenario**: `agent-evaluations` — *Seed cold-start benchmark suites and harvest redacted trace cases* / *Harvest an accessible thread with secret scrubbing and block uninvited private threads*
- **Prerequisites and roles**: Workspace administrator `owner` and non-admin member `alice` in the same workspace.
- **Concrete inputs**:
  - Private 1-on-1 thread `T-owner-secret` owned by `owner` (to which `alice` is NOT invited) with prompt: `"Fetch https://api.example.com/v1/data?api_key=sk_query_secret_99999 using Authorization: Bearer kid42:supersecret_composite_token and check /memory/user/AGENTS.md"`.
  - Shared thread `T-shared` (`owner` + `alice`) containing both a workspace-bearer MCP tool receipt and a personal-OAuth MCP tool receipt.
- **Actions**:
  1. As `owner`, harvest `T-owner-secret` and `T-shared` via `POST /api/evals/harvest`, then execute a `k = 1` evaluation run over the `harvested-traces` suite.
  2. As `owner`, inspect `GET /api/evals/candidates` and `GET /api/evals/suites/{harvested_suite_id}`.
  3. Sign in as `alice` (non-admin) and call `GET /api/evals`, `GET /api/evals/suites/{harvested_suite_id}`, and `GET /api/evals/runs/{run_id}`.
- **Expected results**:
  - In `owner`'s harvested case, `sk_query_secret_99999`, `kid42:supersecret_composite_token`, and `/memory/user/AGENTS.md` are scrubbed (`[REDACTED]` / stripped), and personal-OAuth MCP receipts from `T-shared` are excluded from `recorded_tools`.
  - When uninvited non-admin `alice` queries `GET /api/evals`, `GET /api/evals/suites/{harvested_suite_id}`, and `GET /api/evals/runs/{run_id}`, `T-owner-secret`'s prompt, case row, raw `recorded_tools`, and trial `reply_excerpt` are omitted/redacted (`alice` only sees built-in cases or harvested cases from threads `alice` can access, without raw `recorded_tools`).
- **Evidence to record**: `owner` vs `alice` JSON responses on `GET /api/evals/suites/{id}` and `GET /api/evals/runs/{id}` showing zero secret or private-prompt disclosure.

---

## Case `EVFIX-04`: Non-Closing Multi-Protocol Rubric Fallback (`openai` / `anthropic` / `gemini`), Consistent `pass^k`, and Canary Rollout Attribution

- **Spec scenario**:
  - `agent-evaluations` — *Score trials with deterministic assertions and rubric judges*
  - `agent-configuration` — *Roll out Agent versions gradually with sticky thread bucketing and rollback* / *Automatically pause canary traffic after a candidate failure spike*
- **Prerequisites and roles**: Workspace administrator `owner`; workspace without a `kind="decision"` connection, tested sequentially with default Chat connections using `protocol = "anthropic"` and `protocol = "gemini"`; multi-Agent workspace with `general` and `researcher`.
- **Concrete inputs**:
  - 2-case rubric suite (`min_rubric_score = 0.7`, `trials_k = 2`).
  - `general` `v1` (`display_name = "General Assistant"`, `input_media = ["image"]`) and `v2` saved first as `0%` draft (`name = "Draft v2 Name"`, `input_media = []`), then promoted or placed on `50%` canary (`auto_rollback = true`).
- **Actions**:
  1. Run the rubric evaluation on a workspace whose default chat connection uses `protocol = "anthropic"` (and repeat with `protocol = "gemini"`), then immediately submit a live user conversation on the same Worker.
  2. Save `general` `v2` with `rollout_mode = "draft"` and a modified `name`, verify `GET /api/agents` `display_name`, then call `PUT /api/agents/general` with `v2`'s unchanged config and `rollout_mode = "promote"`.
  3. Set `v2` (`input_media = []`) to `50%` canary against `v1` (`input_media = ["image"]`), upload a PNG image via `POST /api/files`, and submit 4 new image tasks (`POST /api/tasks`).
  4. Simulate 3 failed Automatic-routing `task_assign` Router calls (unbound `pending_routes`) and 3 multi-Agent `@general @researcher` `stage_plan` turns where `general v2` fails 2 of 3 turns.
- **Expected results**:
  - `_chat_fallback_rubric_score` grades via `judge_source = "chat_judge"` on `anthropic` and `gemini` connections without closing the Worker's shared `_ModelRoutingTransport`, and the subsequent live user conversation succeeds on the first attempt.
  - Both Variant A and Variant B compute `pass_at_k` and `pass_pow_k` over `total_cases = 2`.
  - Saving a `0%` draft keeps live `display_name = "General Assistant"` until promoted; `PUT /api/agents/general` with unchanged fields promotes `v2` to `stable_version = 2`.
  - Image tasks during a partial `50%` canary route cleanly to media-compatible `v1` instead of failing half of submissions with HTTP 422.
  - Unbound Router failures do not pause `v2`'s canary, whereas bound `v2` failures inside multi-Agent `stage_plan` threads trigger `error_spike` auto-pause (`canary_bps = 0`).
- **Evidence to record**: `judge_source` receipts for `anthropic`/`gemini`, `GET /api/agents/general/rollout` states before/after promotion and `stage_plan` failures, and `POST /api/tasks` `201` responses with image attachments.

---

## Case `EVFIX-05`: Bilingual `#evals` Case Editing Without Data Loss, `#edit/{id}` Draft Promotion, and IME-Safe Refresh

- **Spec scenario**: `interface-localization` — *Localize the evaluation workspace, trace harvesting, and Agent rollout controls*
- **Prerequisites and roles**: Logged-in administrator `owner` in Playwright / Chromium against the live web UI.
- **Concrete inputs**:
  - Imported `context-and-memory` seed suite (cases contain `seed_files` and `must_not_contain`) and a harvested case containing `recorded_tools`.
  - Agent `Alpha` with `v2` saved as a `0%` candidate draft.
- **Actions**:
  1. Open `#evals`, select `context-and-memory`, click **Edit** on a seeded case, modify its title to `"Updated Memory Recall Case"`, and click **Save Case**.
  2. Fetch `GET /api/evals/suites/{suite_id}` and inspect `seed_files`, `must_not_contain`, `require_export`, and `max_tool_failures` on the edited case (repeat on a harvested case for `recorded_tools`).
  3. Open an A/B run report where Target B is already `stable_version` of its Agent and confirm `#eval-rollout-b-10` is hidden.
  4. Open `#edit/Alpha` while `v2` is a `0%` draft, leave `"Promote immediately (100%)"` selected without changing other fields, click **Save**, and inspect `#agent/Alpha`.
  5. Toggle language between `EN` and `中文` (`zh-CN`) and verify localized labels and rollout error messages.
- **Expected results**:
  - Saving an edited case in `#evals` preserves its `seed_files`, `recorded_tools`, `must_not_contain`, `require_export`, and `max_tool_failures`.
  - `#eval-rollout-b-10` does not appear when Target B's version is already `stable_version`.
  - Clicking **Save** on `#edit/Alpha` with `"Promote immediately (100%)"` promotes `v2` from `0%` draft to `100%` `Stable` immediately (`PUT /api/agents/Alpha`).
  - All `#evals`, `#edit/Alpha`, and `#agent/Alpha` labels and error messages render in English and Simplified Chinese without losing unsaved drafts or CJK IME composition state.
- **Evidence to record**: `GET /api/evals/suites/{id}` case JSON before/after UI edit, `#agent/Alpha` `100% v2` rollout badge after `#edit/Alpha` Save, and EN/`zh-CN` UI assertions.
