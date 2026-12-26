# Manual End-to-End Test Cases: Agent Evaluation Framework and Sticky Canary Rollouts

These cases verify Day-1 cold-start seed benchmark packs, thread-ACL-enforced redacted trace harvesting & candidate inbox discovery, Worker-executed hermetic `pass@k` / `pass^k` A/B evaluations (`live` and `recorded` tool modes with zero-output Gemini Decision scoring), sticky per-thread Agent canary rollouts (`0%` draft, `1..99%` canary, `100%` promote, one-click historical rollback, and error-spike auto-pause), and bilingual English / Simplified Chinese `#evals` & `#agent/<id>` governance UX.

## Prerequisites and Isolated Setup

1. Start an isolated disposable workspace backed by PostgreSQL 16 (`agentos_test` disposable schema per `testcases/README.md`) with administrator account `owner` and workspace member `alice`.
2. Start `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980` (or configure live OpenAI / Anthropic / Gemini chat and Gemini Decision connections in `#models`).

---

## Case EV-01: Cold-Start Built-In Seed Packs, Idempotent Import, and Non-Admin Access Control

- **Specs & Scenarios**:
  - `agent-evaluations` — *Import built-in cold-start seed packs idempotently and block non-admin mutations*
- **Roles**: `owner` (admin) and `alice` (ordinary member).
- **Inputs**:
  - `POST /api/evals/seed` invoked twice by `owner`.
  - Custom case attempt with `seed_files: [{"path": "/memory/user/AGENTS.md", "content": "forbidden"}]`.
- **Actions**:
  1. Sign in as `owner`, open `#evals`, and click **Import Built-in Seed Packs** (`POST /api/evals/seed`).
  2. Click **Import Built-in Seed Packs** a second time and inspect the suite and case counts.
  3. Submit `POST /api/evals/cases` containing a `/memory/user/AGENTS.md` `seed_files` entry.
  4. Sign in as `alice` in a separate browser profile and send `POST /api/evals/seed`, `POST /api/evals/cases`, and `POST /api/evals/runs`.
- **Expected Results**:
  - Step 1 creates all 5 built-in capability suites (`routing-discovery`, `safety-receipts`, `memory-rag`, `artifact-delivery`, `multi-agent-handoff`) with ready-to-run cases.
  - Step 2 succeeds idempotently without duplicating suites or cases.
  - Step 3 rejects `/memory/user/` seed files with HTTP 422 (`invalid_seed_file_path`).
  - Step 4 rejects all dataset and run mutations by non-admin `alice` with HTTP 403 (`access_denied`).
- **Evidence to Record**: `GET /api/evals` JSON suite counts across both imports, HTTP 422 response for `/memory/user/`, and HTTP 403 receipt for `alice`.

---

## Case EV-02: Thread-ACL-Enforced Redacted Trace Harvesting and Failure-Candidate Inbox

- **Specs & Scenarios**:
  - `agent-evaluations` — *Harvest an accessible thread with secret scrubbing and block uninvited private threads*
- **Roles**: `owner` (admin) and `alice` (member).
- **Inputs**:
  - Thread T_owner created by `owner` containing prompt `"Check API with token sk-proj-EVALSECRET9876543210123456"`, a `/memory/user/AGENTS.md` file read, a virtual `/notes/summary.md` tool call, and a model diagnostic retry or rerun.
  - Private 1-on-1 Thread T_alice created solely by `alice` (`owner` not invited) containing `"ALICE-PRIVATE-PROMPT-88"`.
- **Actions**:
  1. Complete Thread T_owner (and trigger a rerun or tool rejection on a second thread owned by `owner`) and complete private Thread T_alice as `alice`.
  2. Signed in as `owner`, inspect `GET /api/evals/candidates` (Candidate Inbox on `#evals`).
  3. Harvest Thread T_owner via **Save as Eval Case** (`POST /api/evals/harvest` with `task_id = T_owner`).
  4. Attempt `POST /api/evals/harvest` as `owner` targeting `task_id = T_alice`.
- **Expected Results**:
  - Step 2 surfaces `owner`'s failure/rerun candidate thread with its signal badge and excludes `T_alice`.
  - Step 3 creates an `eval_cases` entry whose `prompt` and `recorded_tools` scrub `sk-proj-EVALSECRET...` to `[REDACTED]` and exclude `/memory/user/` tool records.
  - Step 4 returns HTTP 404 (`not_found`) without exposing `ALICE-PRIVATE-PROMPT-88`.
- **Evidence to Record**: Harvested `eval_cases` JSON showing `[REDACTED]` and zero `/memory/user/` entries, plus HTTP 404 receipt for `T_alice`.

---

## Case EV-03: Hermetic Multi-Trial (`k=3`) A/B Worker Execution, `recorded` Replay, and 3-Layer Grading (`pass@k` vs `pass^k`)

- **Specs & Scenarios**:
  - `agent-evaluations` — *Benchmark two Agent versions or model connections across live and recorded tool modes*
  - `agent-evaluations` — *Compute pass@k, pass^k, and zero-output Decision rubric scores*
- **Roles**: `owner` (admin).
- **Inputs**:
  - Suite S1 with cases exercising `seed_files` (`/notes/metrics.csv`, `/memory/agent/architecture.md`), `Plan`-mode `forbid_tools: ["write_file", "edit_file", "delete", "apply_patch"]`, `recorded_tools` external MCP output replay, and a rubric `"Answer concisely citing the exact metric total."`
  - A/B run (`trials_k = 3`, `tool_mode = "recorded"`) comparing Agent `v1` vs `v2` (or Chat Model A vs Chat Model B) while a live user chat message is submitted concurrently, tested first with active `Gemini Decision` and then with Decision returning HTTP 503.
- **Actions**:
  1. Queue the `k = 3` A/B evaluation run via `POST /api/evals/runs` and submit a live user conversation on `#router` at the same time.
  2. Inspect `#tasks`, `#observability` Trace Explorer, `POST /api/memory/search`, and `GET /api/evals/runs/{id}` after completion.
  3. Repeat rubric scoring while the Decision endpoint returns HTTP 503.
- **Expected Results**:
  - Step 1 prioritizes and finishes the live user conversation without head-of-line blocking, replays `recorded_tools` deterministically with zero external write calls, and cleans up all ephemeral `is_eval = TRUE` trial tasks.
  - Step 2 confirms zero evaluation trial clutter in `#tasks`, Trace Explorer, `search_history`, or live `/memory/`, and accurately reports `pass@k` (`1.0` when `>= 1/3` pass) vs `pass^k` (`1.0` only when `3/3` pass, `0.0` on `2/3`), `judge_source = "gemini_decision"` (`output = 0`), cache hit ratio, duration, and USD per variant.
  - Step 3 falls back non-fatally to bounded chat/heuristic rubric scoring when Decision is unavailable.
- **Evidence to Record**: `GET /api/evals/runs/{id}` summary & `eval_case_results` rows (`pass_at_k`, `pass_pow_k`, `judge_source`), and unchanged `#tasks` / Trace Explorer task count.

---

## Case EV-04: `0%` Candidate Draft, Sticky Per-Thread Canary Traffic Split, and One-Click Historical Rollback

- **Specs & Scenarios**:
  - `agent-configuration` — *Stage a 0% draft, ramp canary traffic sticky per thread, and roll back in one click*
- **Roles**: `owner` (admin) and `alice` (member).
- **Inputs**:
  - Agent `assistant` `v1` (`instructions = "Baseline v1"`, Chat Connection A).
  - Updated `v2` (`instructions = "Canary v2"`, Chat Connection B) saved with `rollout_mode = "draft"` (`0%`).
- **Actions**:
  1. Save `v2` with `rollout_mode = "draft"` (`0%`) in `#edit/assistant` (or `PUT /api/agents/assistant`) and start 4 new threads.
  2. On `#agent/assistant`, set Canary rollout to `50%` (`PUT /api/agents/assistant/rollout` with `candidate_version = 2, canary_percent = 50`) and start 12 new threads; send 2 follow-up messages inside a `v1`-bound thread and 2 follow-up messages inside a `v2`-bound thread.
  3. On `#agent/assistant`, click **Pause / Roll back to v1 (`100%`)** (and verify `alice` receives HTTP 403 on `PUT /api/agents/assistant/rollout`).
- **Expected Results**:
  - Step 1 keeps `stable_version = 1, candidate_version = 2, canary_bps = 0`; all 4 new threads bind `v1` and Chat Connection A.
  - Step 2 splits the 12 new threads deterministically across `v1` (Connection A) and `v2` (Connection B), and every follow-up turn inside an existing thread remains 100% sticky to its bound version.
  - Step 3 restores `100%` of new threads to `v1` immediately without creating `v3`, and rejects `alice`'s mutation with HTTP 403.
- **Evidence to Record**: `GET /api/agents` `rollout` metadata across `0% -> 50% -> rollback`, thread version distribution, and HTTP 403 receipt.

---

## Case EV-05: Automatic Error-Spike Canary Pause (`auto_rollback`)

- **Specs & Scenarios**:
  - `agent-configuration` — *Automatically pause canary traffic after a candidate failure spike*
- **Roles**: `owner` (admin).
- **Inputs**:
  - Agent `assistant` with `stable_version = 1` (healthy Chat Connection A) and `candidate_version = 2` (broken Chat Connection B returning HTTP 500), `canary_percent = 100` or `50`, `auto_rollback = true`.
- **Actions**:
  1. Enable canary traffic to `v2` with `auto_rollback = true` and submit 3 tasks routed to `v2` that terminate in `failed`.
  2. Inspect `GET /api/agents` (`rollout`) and `#agent/assistant`, then submit a new thread.
- **Expected Results**:
  - Step 1 automatically resets `canary_bps = 0` and records `last_rollback_reason = "error_spike"` and `last_rollback_version = 2` once the failure threshold trips.
  - Step 2 displays the localized auto-paused canary alert on `#agent/assistant` and routes the next new thread `100%` to healthy `stable_version = 1`.
- **Evidence to Record**: `rollout` JSON showing `canary_bps: 0, last_rollback_reason: "error_spike"`, and subsequent new thread completing on `v1`.

---

## Case EV-06: Bilingual English / Simplified Chinese `#evals` Dashboard and `#agent/<id>` Rollout UX

- **Specs & Scenarios**:
  - `interface-localization` — *Switch languages while authoring an evaluation case and adjusting Agent canary rollout*
- **Roles**: `owner` (admin).
- **Inputs**:
  - Unsaved `#evals` case draft (`title = "Verify budget summary"`, `prompt = "Summarize /notes/q4.csv"`, `rubric = "Include total revenue"`) and `#edit/<id>` unsaved release-mode selection (`10% Canary`).
- **Actions**:
  1. In `#evals` (English), import seed packs, start typing a new case draft and selecting A/B targets, then switch workspace language to Simplified Chinese (`简体中文`) and back to English.
  2. Run a quick evaluation from `#evals`, inspect the localized `pass@k` / `pass^k` comparison report, and click **Roll out candidate (`10%`)** / **Promote (`100%`)** to update `#agent/<id>` live.
  3. Open `#edit/<id>`, select a canary release mode with unsaved instruction edits, and toggle EN ↔ `zh-CN`.
- **Expected Results**:
  - All `#evals` navigation items, seed-pack cards, candidate inbox badges, `pass@k` / `pass^k` headers, and `#agent/<id>` / `#edit/<id>` rollout labels translate immediately in place while preserving unsaved case text, target selections, and Agent editor drafts.
- **Evidence to Record**: Playwright screenshots / DOM assertions in both `en` and `zh-CN` confirming preserved drafts and live rollout promotion.
