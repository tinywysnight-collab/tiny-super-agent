# Manual End-to-End Test Cases: slim-native-deep-agent

Run these checks from the repository root in an isolated disposable database so existing workspace data is untouched:

```sh
uv sync --locked
export AGENTOS_DB=/tmp/agentos-slim-e2e.sqlite3
export AGENTOS_USER=owner
export AGENTOS_PASSWORD='test-password-123'
export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
rm -f /tmp/agentos-slim-e2e.sqlite3
rm -rf /tmp/agentos-slim-e2e.sqlite3.checkpoints
uv run agentos init
```

Start the API (`uv run agentos serve --port 5185`), local MCP fixture (`uv run python tests/mcp_fixture.py --port 5191`), and Worker (`uv run agentos worker`) in separate terminals sharing the same environment variables above (plus your configured OpenAI-compatible `AGENTOS_MODEL_URL`, `AGENTOS_MODEL`, and `AGENTOS_MODEL_KEY`, or a controlled fixture endpoint). Never record plaintext API keys or raw Authorization headers in test evidence.

---

## SLM-01 — Model connection context window, fallback connection, reasoning policy, and run limits

- **Spec scenarios**:
  - *Save and preserve a connection context window* and *Sibling Workers skip a quota-exhausted connection and use fallback* (`model-connections`)
  - *Save and retrieve Agent reasoning and API compatibility settings*, *Preserve existing reasoning settings when omitted from an Agent update*, and *Save and preserve optional Agent run limits and fallback connection* (`agent-configuration`)
  - *Per-turn reasoning effort overrides the Agent default*, *Provider rejecting reasoning_effort falls back cleanly*, and *Claude compatibility reports an explicit unsupported error* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner` (workspace administrator).
- **Actions**:
  1. Open **Model connections**, add primary connection `Hosted GLM` (`context_window=64000`) and backup connection `Backup GLM`, rename `Hosted GLM` to `Hosted GLM 64k` without editing `context_window`, and inspect `GET /api/models`.
  2. Open **Agents → Create agent**, name it `Reasoner`, set **API compatibility** to `OpenAI-compatible`, enable **Reasoning** (`Medium`), select **Fallback connection** `Backup GLM`, save, then submit `PUT /api/agents/{id}` with `harness_limits={"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}` followed by another `PUT` updating only instructions, and inspect `GET /api/agents`.
  3. Switch the UI language between English and Simplified Chinese while opening a new task targeting `@Reasoner`; confirm the composer displays the localized reasoning effort selector preset to `Medium`, change it to `High`, type an unsent draft, switch language back, and submit `Explain 2 + 2.`.
  4. Run `uv run pytest -v tests/test_reasoning_policy.py tests/test_model_connections.py` to exercise partial `PUT` preservation, HTTP 400/422 `reasoning_effort` strip-and-retry fallback, `claude_api_not_supported`, and cross-Worker `model_cooldowns` where Worker 1 records `model_quota_credit` on primary A and Worker 2 skips A (`model_cooldown`) and succeeds immediately via fallback B (`model_fallback`).
- **Expected results**:
  - `GET /api/models` reports `context_window: 64000` across both revisions.
  - `GET /api/agents` returns preserved `api_compatibility`, `reasoning_enabled`, `reasoning_effort`, `fallback_model_connection`, and `harness_limits`.
  - Sibling Workers share `model_cooldowns` in SQLite so quota-exhausted connections are skipped without redundant retries and fail over cleanly to `fallback_model_connection` (or fail fast when no fallback is configured).
- **Evidence to record**: `GET /api/models` and `GET /api/agents` JSON excerpts (excluding secrets), `model_cooldown` and `model_fallback` log events, and `pytest` pass summary.

---

## SLM-02 — Streamed reasoning, atomic `RunBudget`, stable-prefix tail notices, and explicit `ask_user`

- **Spec scenarios**:
  - *Preserve reasoning across multi-turn tool calls*, *Fall back cleanly when streaming is unsupported*, *Atomic reservation prevents concurrent subagents from overshooting run limits*, and *Ephemeral tail budget and context-window notice leaves stable prefix unmodified* (`task-conversations`)
  - *Plain-text reply ending with a question mark completes normally* and *Two tasks make independent progress with one execution slot* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner`; `General Agent` available.
- **Actions**:
  1. Send `Give me a one-sentence summary of gravity and end your reply with a rhetorical question mark.` to `General Agent`, and confirm the task completes rather than pausing in `waiting`.
  2. Send `Ask me which city I want using your clarification tool before answering.` so the Agent explicitly invokes `ask_user`, confirm `waiting`, then reply `Shanghai`.
  3. Run `uv run pytest -v tests/test_deep_meter.py` to verify:
     - Streamed `reasoning_content` preservation across tool turns, privacy from `run_events`, and automatic fallback to `stream=false` on HTTP 400.
     - Concurrent subagent race test: with `max_model_calls=80` and 79 calls already used, 3 concurrent subagent turns pre-reserve atomically so total provider HTTP calls never exceed `80`, and token reservations settle against actual `usage.prompt_tokens`.
     - Ephemeral tail budget & context-window notice: remaining model calls, remaining cumulative input tokens, estimated available single-request `context_window` tokens, and remaining seconds (plus progressive wrap-up cue near exhaustion) appear only on an ephemeral copy of `request.messages[-1]` for parent, subagent, and rubric grader calls while leaving `SystemMessage`, `messages[:-1]` stable prefix bytes, and saved checkpoint `state["messages"]` unmodified.
- **Expected results**:
  - Question-mark replies without `ask_user` finish in `completed`, whereas explicit `ask_user` calls pause and resume cleanly.
  - Atomic pre-reservation strictly prevents concurrent subagents from overshooting `max_model_calls` or `max_input_tokens`, and dynamic budget/context-window cues never modify stable message prefixes or checkpointed messages.
- **Evidence to record**: Thread status JSON, captured outgoing wire messages verifying untouched `messages[:-1]` prefix + 4-dimension tail budget notice, and `tests/test_deep_meter.py` pass output.

---

## SLM-03 — Per-agent `/skills/<scope>/` read isolation, `write_todos` planning, and summarization

- **Spec scenarios**:
  - *Inspect the configuration and the tools actually offered to the model* and *Run a short task with the pilot engine configuration* (`agent-configuration`)
  - *Read a reference for the current task* and *Enforce per-agent skill read isolation across subagents* (`workspace-skills`)
- **Prerequisites & role**: Signed in as plugin administrator `owner` (`AGENTOS_PLUGIN_ADMIN=owner`).
- **Actions**:
  1. Publish two distinct ZIP skills in **Skills**: `skill-a` (with `references/policy-a.md`) and `skill-b` (with `references/policy-b.md`).
  2. Create specialist Agent `Specialist B` with `skill-b` selected, and parent Agent `Planner A` with `skill-a` selected and `Specialist B` selected under **Subagents**.
  3. Start a thread with `@Planner A` asking it to create a 3-step todo checklist (`write_todos`), read `/skills/main/skill-a/SKILL.md` and `references/policy-a.md`, attempt to overwrite `/skills/main/skill-a/SKILL.md`, attempt to read `/skills/sub-<specialist_b_id>/skill-b/SKILL.md`, and delegate to `Specialist B` to read its own `skill-b` while attempting to read `/skills/main/skill-a/SKILL.md`.
  4. Run `uv run pytest -v tests/test_skills.py tests/test_deep_graph.py` and `uv run python tests/acceptance_mcp_skills.py` to verify per-agent `/skills/<scope>/` read isolation, native `read_file` assertions (with zero `read_skill` tool references), and stock `SummarizationMiddleware` triggering under a small configured `context_window`.
- **Expected results**:
  - Each Agent reads its own `/skills/<scope>/<name>/SKILL.md` and reference files via `read_file` (no custom `read_skill` tool exists in the offered tool schema), uses `write_todos` without exposing any shell `execute` tool, receives permission denied on any write under `/skills/`, and receives permission denied when attempting `read_file`, `ls`, `glob`, or `grep` on another Agent's `/skills/<other_scope>/` path.
  - Framework tool receipts record metadata without leaking skill bodies into public tool call summaries.
- **Evidence to record**: Execution log showing `write_todos`, permitted `read_file` receipts on each Agent's own `/skills/<scope>/...`, denied cross-agent skill read and write attempts, and `pytest` + `acceptance_mcp_skills.py` results.

---

## SLM-04 — Version-pinned specialist `SubAgent` delegation, concurrent interrupts, and restart recovery

- **Spec scenarios**:
  - *Configure reusable child Agents on a version*, *Enforce the configured set during execution*, *Delegate by capability after one mention*, and *Child executes with its own version and authorized resource* (`agent-configuration`)
  - *Two concurrent subagents ask questions in the same run* and *Resume a subagent waiting on OAuth after sibling completion and Worker restart* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner`; MCP fixture running on `http://127.0.0.1:5191` with both anonymous and OAuth-protected endpoints registered in **Connections**.
- **Actions**:
  1. Create specialist `Anon Specialist` (model connection A, anonymous MCP read tool enabled) and specialist `OAuth Specialist` (model connection B, protected MCP read tool enabled). Create parent `Coordinator` (model connection B, **zero** business tools enabled, both specialists selected under **Subagents**).
  2. **Concurrent questions**: Ask `@Coordinator` a compound request where both specialists call `ask_user` concurrently in the same turn. Verify both questions appear on the `waiting` thread; answer question 1, confirm the thread remains `waiting` on question 2 without repeating question 1, then answer question 2 and confirm synthesis completes.
  3. **OAuth wait + sibling completion + Worker restart**: Without connecting personal OAuth yet, ask `@Coordinator` a compound request spanning both specialists. Confirm `Anon Specialist` finishes its tool call while `OAuth Specialist` pauses the thread waiting for personal OAuth. Stop and restart the Worker process (`uv run agentos worker`), complete OAuth connection for the protected server, and observe resumption.
  4. **Mid-wait specialist version edit**: Pause a thread where a specialist calls `ask_user`, edit that specialist in **Agents** to change its instructions, skills, and add a new MCP tool, stop and restart the Worker, then answer the pending question.
  5. Run `uv run pytest -v tests/test_delegate_configuration.py tests/test_delegation_runtime.py tests/test_deep_worker.py` and `uv run python tests/acceptance_delegation.py`.
- **Expected results**:
  - No separate child tasks are added to the workspace task queue; delegation executes in-process via `task` and attributes model usage across connections A and B.
  - Two concurrent subagent `ask_user` interrupts resolve sequentially by interrupt ID without losing either answer.
  - Across OAuth pause and Worker restart, `Anon Specialist`'s completed MCP call is not re-executed (tool call count stays 1), and `OAuth Specialist` finishes cleanly after restart.
  - Editing a specialist while the parent thread is `waiting` does not mutate the resumed subagent: it executes with the instructions, skills, and tool list pinned in `task_delegate_versions` when the task started.
- **Evidence to record**: Single-task queue view, multi-question resolution trace, tool call receipts proving zero duplicate execution after Worker restart, `task_delegate_versions` inspection, and `pytest` + `acceptance_delegation.py` pass summary.

---

## SLM-05 — Full-evidence `/verify` rubric grading, `/tool_receipts/`, and exception priority

- **Spec scenarios**:
  - *Revise an incomplete draft using authorized tools*, *Inspect offloaded evidence, early small tool receipts, and long outputs*, *Deliver the latest response on ordinary grader failure or exhausted iterations*, *Budget exhaustion or lease loss during grading is not swallowed as grader_error*, *Preserve unverified candidate report when budget expires during grading*, and *Ordinary tasks run without rubric overhead* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner`; Agent with an authorized read tool (MCP fixture or wheel tool).
- **Actions**:
  1. Send an ordinary task without `/verify` (e.g., `Say hello in three words.`) and confirm zero rubric model requests.
  2. Send a two-line task containing `/verify Must include the exact fixture identifier returned by the read tool.`.
  3. Run `uv run pytest -v tests/test_rubric_verification.py` to exercise five deterministic trajectories:
     - (a) No `/verify` directive -> 0 grader calls.
     - (b) Draft 1 omits criterion -> `needs_revision` -> Agent invokes authorized tool -> `satisfied`.
     - (c) Turn-1 200-character business tool receipt (and specialist subagent tool receipt) followed by 35 short turns without eviction or summarization, plus a >5,000-character final report -> grader inspects `/tool_receipts/...`, `/large_tool_results/...`, and `/final_answer.md` via read-only virtual file tools (`ls`/`read_file`/`grep`/`glob`) and returns `satisfied`.
     - (d) Ordinary grader error or `max_iterations=2` reached -> run finishes `completed` with latest answer (`grader_error` / `max_iterations_reached`).
     - (e) `run_turn_limit` / `run_input_budget` / `superseded` (`FatalRunError(GraphBubbleUp)`) raised during grading (including on grader coverage retry) -> unmodified stock `RubricMiddleware` propagates `FatalRunError` instead of swallowing it as `grader_error`: `superseded` stops without committing, while budget exhaustion marks the run `failed`, displays the preserved Markdown candidate report labeled unverified alongside the failure reason, and leaves `Checkpoint.next == ('RubricMiddleware.after_agent',)`.
- **Expected results**:
  - Grader receives ephemeral tail budget/context-window notices and verifies early small tool outputs (>30 messages ago), specialist subagent tool receipts, offloaded large files, and >4,000-char conclusions read-only.
  - Budget exhaustion during grading fails cleanly without losing the generated report (shown with unverified + failure badge) and remains resumable right at the `('RubricMiddleware.after_agent',)` checkpoint.
- **Evidence to record**: Execution log events and `tests/test_rubric_verification.py` pass output covering all five trajectories.

---

## SLM-06 — Lazy `/mcp-tools/<scope>/` disclosure, session reuse, single-copy guidance, and 3-way write safety

- **Spec scenarios**:
  - *Unlock selected MCP tools lazily and retain them after summarization*, *Recover when an authorized deferred MCP tool is called before unlock*, *Enforce per-agent isolation on lazy MCP tool mounts*, *Multiple reads to one MCP server share a run session*, *Missing required argument or read-only tool failure allows model recovery*, *Offload mid-size tool outputs at the 4,000-token eviction threshold*, *Non-read-only MCP timeout stops blind model retry*, *Sudden Worker exit leaves an in-flight write reservation*, and *Definite pre-effect rejection releases write reservation* (`http-mcp-connections`)
  - *Isolate guidance across servers and selections* (`http-mcp-connections`)
- **Prerequisites & role**: Signed in as `owner`; local MCP fixture running on `http://127.0.0.1:5191`.
- **Actions**:
  1. Register `http://127.0.0.1:5191/large-catalog` from `tests/mcp_fixture.py` (which exposes 10+ tools annotated with `annotations.readOnlyHint` `true`/`false` alongside server-level usage instructions); enable 10 tools on `Parent Agent` and 8 tools on `Specialist Subagent`.
  2. Run a multi-turn task under a small `context_window` that reads `/mcp-tools/main/<op>/SKILL.md` to unlock and invoke an MCP read tool multiple times, triggers automatic summarization, invokes the unlocked MCP tool again after summarization, and verifies cross-agent `/mcp-tools/sub-<id>/` reads are denied.
  3. Run `uv run pytest -v tests/test_mcp_connections.py tests/test_slim_review_regressions.py -k "eviction or deferred_mcp"` to verify lazy `/mcp-tools/<scope>/` disclosure + post-summarization retention, recoverable `tool_not_enabled` feedback on premature authorized deferred calls (while unauthorized tools still fail with `invalid_tool`), ~16 KB (`4000`-token) offloading to `/large_tool_results/`, single-copy server guidance, single `mcp_initialize` per server/grant per run, recoverable `ToolMessage` errors on missing required fields and `readOnlyHint=true` timeouts, reservation release on `401`/`403`/`400`, fail-closed `tool_outcome_unknown` with `io.superagent/idempotency-key` in `pending_tool_writes` on in-flight non-read-only timeouts, and promotion of leftover `state='pending'` write reservations to `uncertain` (`tool_outcome_unknown`) when a replacement Worker reclaims an expired lease after sudden Worker exit.
- **Expected results**:
  - Agents with `>= 8` MCP tools omit full MCP schemas on turn 1, unlock only read operations via `/mcp-tools/<scope>/`, recover cleanly if an authorized deferred tool is called before unlock, retain unlocked schemas across summarization, and block cross-agent `/mcp-tools/` reads/writes.
  - Tool outputs exceeding 4,000 tokens (~16 KB) offload to `/large_tool_results/` with paging guidance; read-only or pre-dispatch schema errors self-correct, while ambiguous in-flight writes halt immediately with `tool_outcome_unknown`.
- **Evidence to record**: Outgoing turn-1 vs. post-read tool list counts, post-summarization tool call receipt, `1` `mcp_initialize` across multiple operations, `pending_tool_writes` row on write timeout, and `tests/test_mcp_connections.py` output.

---

## SLM-07 — Preserved GitHub PR tracking and retired demo adapters

- **Spec scenarios**:
  - *Manage a tracking interval from the original conversation* and *Approve or ignore the proposed action* (`http-mcp-connections`)
  - *Retired demo tools are unavailable* (`agent-configuration`)
- **Prerequisites & role**: Signed in as `owner`; deterministic PR fixture running (`uv run python tests/mcp_fixture.py --port 5191 --clock-file /tmp/slim-pr-clock` with `AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5191` and `AGENTOS_GITHUB_TEST_CLOCK=/tmp/slim-pr-clock`).
- **Actions**:
  1. Inspect `GET /api/tools` and verify `weather` and `github_readme` are absent and rejected if submitted on `POST /api/agents`.
  2. Connect a Sync token in **Connections**, ask `General Agent` to track `https://github.com/octo/demo/pull/7`, advance the fixture clock and add an `@agent please review` comment on the fixture control page, then approve the resulting pending action card for `thread` delivery.
  3. Run `uv run pytest -v tests/test_retired_demo_tools.py tests/test_pr_tracking.py`.
- **Expected results**:
  - Retired demo tools cannot be configured and `src/agentos/readme.py` no longer exists.
  - `track_pull_request` creates and updates PR subscriptions, the poller imports commits and comments into the thread, and approving an external comment dispatches one scoped review run under the approver's Execution identity.
- **Evidence to record**: Thread sync events, approved PR action run log, and `pytest` output for `test_retired_demo_tools.py` and `test_pr_tracking.py`.

---

## SLM-08 — Safe Markdown rendering in conversation replies

- **Spec scenario**:
  - *Display structured Markdown safely* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner` in Chrome.
- **Actions**:
  1. Ask `General Agent` to reply with a Markdown heading, a 2-column Markdown table, a fenced Python code block, an `https://example.com` link, and literal `<script>window.__xss=1</script><img src=x onerror="window.__xss=2">` text (or run `uv run pytest -v tests/acceptance_ui.py -k markdown`).
  2. Inspect the rendered DOM in the thread view and evaluate `window.__xss` in the browser console.
- **Expected results**:
  - Headings, table cells, code blocks, and the `https://example.com` anchor render as semantic HTML elements.
  - Raw `<script>` and `<img>` markup remain escaped inert text, no network request is made for embedded images, `javascript:` links are not rendered as anchors, and `window.__xss` is `undefined`.
- **Evidence to record**: DOM inspection / Playwright assertion results from `tests/acceptance_ui.py`.

---

## SLM-09 — In-place checkpoint rerun from failed nodes and write-ambiguity block

- **Spec scenarios**:
  - *Rerun from a failed model or subagent checkpoint without repeating completed tools*, *Block automatic rerun when a write tool outcome is unknown*, and *Reject duplicate, stale, or unauthorized rerun requests* (`task-conversations`)
- **Prerequisites & role**: Signed in as `owner`; local MCP fixture running on `http://127.0.0.1:5191` with both read-only and non-read-only tools registered.
- **Actions**:
  1. **Mid-graph / SubAgent / Grader-budget failure rerun**: Dispatch (a) a compound request where the Agent (or one of two parallel specialist subagents) completes a read-only MCP tool call and then hits `model_http_503` or `model_timeout` on the subsequent model turn, and (b) a `/verify` task where the main Agent generates a complete Markdown report right before grading hits `run_turn_limit`. Confirm the failed thread displays the preserved unverified Markdown report with its localized failure reason and a localized **Rerun** action in both English and Simplified Chinese.
  2. (Optional model switch) Update the Agent's model connection to a healthy endpoint, then click **Rerun** (`POST /api/tasks/{task}/rerun`). Inspect the thread messages, tool call count, and execution log after completion.
  3. **Write-ambiguity block (`tool_outcome_unknown`)**: Dispatch a request that invokes a non-read-only MCP write tool and simulate an in-flight timeout/transport drop so the run fails with `tool_outcome_unknown`. Inspect the failed thread UI and submit `POST /api/tasks/{task}/rerun` directly.
  4. **Idempotency & access control**: Run `uv run pytest -v tests/test_checkpoint_rerun.py` to verify identical `request_id` deduplication, HTTP `409` on stale concurrent rerun requests after recovery has already started, and HTTP `403`/`404` when an uninvited user or non-approver attempts to rerun a private or PR-approval-scoped failed task.
- **Expected results**:
  - Step 2 queues one `rerun` run with a fresh per-run budget and the current effective model connection, adds zero duplicate user messages, resumes LangGraph directly from the failed checkpoint node (`ainvoke(None)`) without re-executing previously completed read tool calls or completed sibling subagents, and completes with the final reply.
  - Step 3 omits/disables automatic **Rerun** in the UI with a localized notice to verify external state first, and `POST /api/tasks/{task}/rerun` rejects replay with HTTP `409` (`rerun_write_outcome_unknown`), while posting an ordinary follow-up message in the thread still works cleanly.
  - Step 4 confirms idempotent `request_id` handling and strict membership / approval-scope enforcement.
- **Evidence to record**: Thread tool call receipts proving 1 execution across initial failure + rerun, execution log showing `mode: "rerun"` and `resumed_from_run`, HTTP `409` response for `tool_outcome_unknown` rerun attempt, and `tests/test_checkpoint_rerun.py` pass summary.
