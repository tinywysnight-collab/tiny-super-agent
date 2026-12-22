# Manual acceptance for native DeepAgents runtime, security hardening, and capability groups

## Shared setup

Use only disposable synthetic data in `agentos_test` (`AGENTOS_TEST_DB_URL`). Never target `agentos_dev` or `agentos_uat` during destructive or fault-injection trials. From the repository root with PostgreSQL 16+, Python 3.12+, and Chrome installed:

```sh
uv sync --locked
export AGENTOS_TEST_DB_URL=postgresql:///agentos_test
```

For multi-Agent, capability-group, and MCP trials, launch the isolated three-Worker harness in one terminal:

```sh
AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py serve
```

The harness provisions a disposable schema `test_<12hex>` in `agentos_test`, starts a controlled OpenAI-compatible fixture model, local MCP fixtures, the FastAPI server, and three stateless Workers (defaulting to active Watchdog supervision), and prints the workspace URL, loopback control panel URL (`PANEL`), and synthetic credentials for `owner` (admin / `plugin_admin`), `alice` (member), `bob` (member), and `carol` (outsider). Open separate browser profiles for `owner` and `alice`. Always send `X-Workspace-Request: 1` on mutating JSON API calls from an authenticated browser session, and record only synthetic markers, status codes, counts, and redacted screenshots. Stop the harness with Ctrl+C after completing its trials and confirm its disposable schema is dropped.

---

## ND-01 — Enforce wheel upload size limit and isolated offline plugin subprocesses

**Scenarios** "Reject an oversized wheel upload before persistence" and "Scrub secrets, block PyPI network resolution, and time out hung plugin calls" (`tool-plugin-management`).

**Prerequisites** Isolated managed-Worker test fixture launched on `agentos_test` (`AGENTOS_PLUGIN_ADMIN=owner`, `AGENTOS_WORKER_TOKENS` configured for `vm-a`), signed in as `owner`.

1. Generate a synthetic 26 MiB payload file `/tmp/oversized-26mb.whl` (`dd if=/dev/zero of=/tmp/oversized-26mb.whl bs=1048576 count=26`) and upload it to `POST /api/plugins` as `owner` with `X-Workspace-Request: 1`. Remove `/tmp/oversized-26mb.whl` afterward.
2. Build and upload a synthetic wheel declaring an unsatisfied external dependency (`Requires-Dist: nonexistent-offline-pkg>=9.9.9`) via `POST /api/plugins`, and inspect `#plugins` (`GET /api/plugins`) once `vm-a` attempts installation.
3. Build and upload a synthetic self-contained diagnostic wheel exposing two tools: `echo_env_keys` (returning `sorted([k for k in os.environ if "AGENTOS" in k or "KEY" in k or "DB" in k])`) and `hang_forever` (sleeping 120 seconds). Wait until `vm-a` reports ready on `#plugins`.
4. Create an Agent granting `echo_env_keys` and `hang_forever`, start a thread as `alice`, invoke `echo_env_keys`, and then invoke `hang_forever` under a short run/tool timeout. Immediately afterward, run `examples/timezone_tool` (`2026-01-12 09:00 Asia/Shanghai` -> `America/New_York`) on the same Worker.

**Expected** Step 1 returns HTTP 413 with `{"error": "wheel_too_large"}` and inserts zero rows in `plugin_wheels`. Step 2 fails deterministically on `vm-a` without outbound network traffic to PyPI and keeps the wheel unpublished. Step 3 loads cleanly; in Step 4 `echo_env_keys` returns `[]` (zero leaked `AGENTOS_DB`, `AGENTOS_CREDENTIAL_KEY`, `AGENTOS_WORKER_TOKEN`, or model keys), `hang_forever` terminates at the wall-clock subprocess timeout with a structured tool error rather than hanging the Worker, and the subsequent timezone conversion returns `2026-01-11 20:00`.

**Evidence** Record the HTTP 413 payload, `plugin_wheels` count, offline install failure status on `vm-a`, empty `echo_env_keys` array receipt, bounded `hang_forever` timeout receipt duration, and `2026-01-11 20:00` receipt.

---

## ND-02 — Block MCP and OAuth SSRF targets and reject malformed OAuth discovery cleanly

**Scenarios** "Block private, loopback, and pre-pin OAuth discovery SSRF" and "Reject malformed OAuth metadata and enforce exact RFC 8414 issuer validation" (`http-mcp-connections`).

**Prerequisites** Isolated API and Worker started on `agentos_test` with `AGENTOS_HTTPS=1` (deployed mode) and `AGENTOS_MCP_ALLOWED_HOSTS` unset; signed in as `owner` in Profile 1 and `alice` in Profile 2.

1. As `owner`, open **Platform → MCP Servers** (`POST /api/mcp/servers`) and attempt to register (a) `https://10.255.0.1/mcp`, (b) `https://169.254.169.254/latest/meta-data/`, and (c) `http://127.0.0.1:5190/anonymous`.
2. Restart the isolated API and Worker with `AGENTOS_MCP_ALLOWED_HOSTS=127.0.0.1:5190` alongside `uv run python tests/mcp_fixture.py --port 5190`. Register an OAuth MCP server pointing to the fixture with pinned `issuer` `http://127.0.0.1:5190/oauth`.
3. Configure the fixture's protected-resource metadata endpoint to return `"authorization_servers": ["http://127.0.0.1:59999/rogue"]` (mismatching the pinned issuer), and as non-admin `alice` call `POST /api/mcp/servers/{server_id}/authorize`. Inspect whether any connection attempt reached port `59999`.
4. Configure the fixture's discovery metadata to omit `issuer` or return `"authorization_servers": []`, then to return a path-based issuer mismatching RFC 8414 trailing-slash rules, and finally restore valid RFC 8414 metadata and complete OAuth authorization as `alice`.

**Expected** Step 1 rejects all three private, link-local, and unallowlisted deployed-mode loopback URLs before opening any socket. Step 3 aborts on pinned-issuer mismatch before issuing any HTTP GET to port `59999`. Step 4 returns structured non-500 `mcp_oauth_discovery_invalid` errors on malformed or mismatched RFC 8414 metadata and succeeds cleanly once valid metadata is restored.

**Evidence** Record the rejection status codes for each restricted address, zero requests logged on the rogue listener, `mcp_oauth_discovery_invalid` responses (confirming zero HTTP 500s), and successful connected state after valid OAuth completion.

---

## ND-03 — Throttle login bursts and failed password attempts without API memory exhaustion

**Scenario** "Throttle repeated failed sign-in bursts without exhausting API memory" (`workspace-access`).

**Prerequisites** Running isolated API on `agentos_test` with accounts `owner` and `alice`.

1. From an unauthenticated terminal (`127.0.0.1`), send sequential `POST /api/login` requests with `{"username": "alice", "password": "wrong-password"}` (and `"nonexistent-user"`) until the sliding-window threshold triggers.
2. Inspect the throttling HTTP status code, JSON error code, and `Retry-After` header, and verify that `401` responses for `"alice"` and `"nonexistent-user"` prior to throttling are indistinguishable.
3. Fire 20 simultaneous `POST /api/login` requests in parallel while monitoring the API process RSS memory, then sign in from an unthrottled client session (or after `Retry-After` elapses) as `owner` with the valid password.

**Expected** Excess failed attempts and excess concurrent burst requests return HTTP 429 (`{"error": "login_rate_limited"}`) with a positive `Retry-After` header without unbounded `scrypt` memory spikes, and `owner` signs in with HTTP 200 once capacity/window permits.

**Evidence** Record the 401/429 transition count, `Retry-After` header value, peak API RSS stability during the 20-request burst, and subsequent HTTP 200 login.

---

## ND-04 — Fence orphaned external writes against zombie Worker completions

**Scenarios** "Sudden Worker exit leaves an in-flight write reservation" (`http-mcp-connections`) and "Block automatic rerun when a write tool outcome is unknown" (`task-conversations`).

**Prerequisites** Two-Worker harness on `agentos_test` with synthetic non-read-only MCP write tool `create_ticket` gated by a holdable loopback fixture.

1. Start a thread as `alice` invoking `create_ticket({"title": "Cutover-04"})` and hold the MCP response on Worker 1 past the Run lease expiry while pausing Worker 1 from renewing its lease.
2. Let Worker 2 reclaim the expired Run lease and settle the orphaned `pending` reservation in `pending_tool_writes`.
3. Release the held HTTP 200 response back to zombie Worker 1 so Worker 1 attempts to call `complete_write` (and repeat a second trial where Worker 1 receives an error and attempts `release_write`).
4. Inspect the thread UI banner and send `POST /api/tasks/{task}/rerun` with `X-Workspace-Request: 1` as `alice`. Follow up with a normal user message `"Check ticket status manually"`.

**Expected** Worker 2 transitions the orphaned `pending` write to `uncertain` and fails the Run with `tool_outcome_unknown` without re-sending `create_ticket`. Worker 1's late `complete_write` / `release_write` fails active-lease and `state = 'pending'` guards, leaving `pending_tool_writes.state = 'uncertain'`. The UI hides/disables automatic rerun with a localized verification warning, `POST /api/tasks/{task}/rerun` returns HTTP 409 (`rerun_write_outcome_unknown`), and the normal follow-up conversation message succeeds.

**Evidence** Record the single MCP provider write count (`1`), `pending_tool_writes` row state (`uncertain`), `tool_outcome_unknown` error code, HTTP 409 rerun rejection, and successful follow-up message.

---

## ND-05 — Stream via native `ChatOpenAI`, isolate subagent scopes, enforce media fallback rules, and cancel parallel siblings on fatal stop

**Scenarios** "Preserve reasoning across multi-turn tool calls" (`task-conversations`), "Sibling Workers skip a quota-exhausted connection and use fallback" and "Avoid incompatible media dispatch" (`model-connections`), and "Inspect a multi-turn run with reasoning, parallel subagents, framework tools, and rubric grading" (`observability`).

**Prerequisites** Multi-Agent acceptance launcher on `agentos_test` with primary connection `Fixture Multimodal` (`image` + `pdf`, cache token reporting, streaming reasoning enabled, containing a synthetic secret token split across two SSE chunks), text-only fallback connection `Fixture Text`, and `owner` + `alice` browser sessions.

1. Open `#thread/<id>` with **Turn Trace Inspector** expanded as `alice` and run a multi-turn task on an Agent with `collaboration` and `files_read` that streams reasoning (containing the split secret), calls two parallel `task(subagent_type="general-purpose")` helpers, and synthesizes an answer.
2. Inspect live WebSocket trace frames during streaming, then inspect `GET /api/threads/{thread}/traces` and task usage (`GET /api/threads/{thread}`).
3. Trigger HTTP 402 quota exhaustion on the primary connection during an ordinary text turn and observe sibling Worker behavior on the next turn; then attach a PNG screenshot (`<= 5 MiB`), read it via `read_file`, and trigger primary failure toward the text-only `Fixture Text` fallback. Inspect `checkpoint_blobs` / `checkpoint_writes` in PostgreSQL for base64 image bytes.
4. Start a turn launching two parallel slow tool/subagent calls (`call_fast_expire` and `call_long_sibling`) where `call_fast_expire` triggers `FatalRunError` (`run_deadline` or lease takeover) after 1 second while `call_long_sibling` would otherwise run for 20 seconds.

**Expected** Step 1 streams live token/reasoning updates with the split secret fully redacted (`[REDACTED]`), echoes `reasoning_content` across tool turns, normalizes cached input tokens into billing usage, and attributes main turns to `stage="agent"` and helper turns to `stage="sub:general-purpose"` without shared-instance race corruption. Step 3 opens a shared `model_cooldowns` entry skipped by sibling Workers on text turns, fails closed with `media_fallback_incompatible` when image delivery cannot degrade to `Fixture Text`, and stores zero base64 media bytes in PostgreSQL checkpoints. Step 4 cancels `call_long_sibling` promptly when `FatalRunError` fires rather than waiting 20 seconds.

**Evidence** Record redacted live/persisted span payloads, distinct `"agent"` vs `"sub:general-purpose"` chat spans, `model_cooldowns` row, `media_fallback_incompatible` error code, zero checkpoint base64 query result, and `< 3s` sibling cancellation elapsed time.

---

## ND-06 — Centralize tool receipts, survive pre-summarization `call_1` collisions, run MCP web search, and prevent `/verify` thread leaks

**Scenarios** "Unlock selected MCP tools lazily and retain them after summarization" (`http-mcp-connections`), "Compact eligible context and keep working" (`agent-context`), and "Reject time lookups on web_search in favor of current_time" (`web-search`).

**Prerequisites** Isolated test workspace on `agentos_test` with an MCP server exposing 10 tools, Exa/weather search fixture, and an Agent enabling all 5 capability groups plus all 10 MCP tools.

1. Script the model to (a) call `read_file("/mcp-tools/main/<op>/SKILL.md")` using `tool_call_id = "call_1"` on Turn 1, (b) call `read_file("/notes.md")` reusing `tool_call_id = "call_1"` on Turn 2 *before* summarization, (c) invoke the unlocked MCP `<op>` on Turn 3, and (d) invoke `compact_conversation` once above the 50% threshold and call `<op>` again on Turn 5.
2. Invoke `web_search({"query": "zoneinfo", "domain": "docs.python.org"})`, `web_search({"kind": "weather", "query": "Shanghai"})`, `web_search({"kind": "time", "query": "Asia/Singapore"})`, and `current_time({"zone": "Asia/Singapore"})`.
3. Submit five consecutive tasks containing a standalone `/verify Confirm all cited numbers match tool receipts.` line and inspect active Python thread counts (`threading.enumerate()`) on the Worker before and after the five graded runs.

**Expected** In Step 1 the unlocked MCP `<op>` stays bound and callable both after the Turn-2 `call_1` collision and after manual/automatic compaction, with one standardized `tool_calls` receipt per tool invocation. In Step 2 `web_search` executes public search via `mcp.ClientSession`, returns Shanghai weather, and rejects `kind="time"` with zero network traffic while `current_time` returns the offline `Asia/Singapore` timestamp. In Step 3 all five `/verify` tasks complete without leaking `deepagents-glob` `ThreadPoolExecutor` threads.

**Evidence** Record Turn 3 and Turn 5 `<op>` receipts, compaction receipt, `web_search(kind="time")` validation error vs `current_time` receipt, and before/after Worker `deepagents-glob` thread count (`0` net growth).

---

## ND-07 — Coordinate Option C structured `stage_plan` with `mention_agent(wait=true)` without duplicate peer runs

**Scenarios** "Delegate peer consultation to a lead Agent without duplicate stage execution", "Execute dependent or fan-out-then-synthesize mentions in ordered stages", and "Fall back to a parallel stage on planner error and stop downstream stages on peer failure" (`multi-agent-threads`).

**Prerequisites** Launch `tests/acceptance_multi_agent.py serve` on `agentos_test` (`architect`, `security-reviewer`, `perf-reviewer`, and `zero-tool-critic` with `collaboration` disabled). Enroll all four Agents in a thread started by `alice`.

1. Script the planner and Agents via `$PANEL` for lead-orchestrated review and submit as `alice`:
   `@architect Draft a callback plan in /shared/plan.md, ask @security-reviewer and @perf-reviewer to review it, and summarize the final design.`
   Script `architect` to write `/shared/plan.md`, call `mention_agent(handles=["security-reviewer", "perf-reviewer"], prompt="Review /shared/plan.md", mode="parallel", wait=true)`, and publish one synthesis reply.
2. In a second trial, submit `@zero-tool-critic Write an initial critique, then @security-reviewer audit security risks.` (where `zero-tool-critic` has `collaboration` disabled, `can_mention_peers = false`).
3. In a third trial, inject a planner model failure (`503` / malformed response) on `@security-reviewer @perf-reviewer Independently audit this endpoint.` and observe execution timestamps of both peers.

**Expected** In Step 1 structured `stage_plan` sees `architect` has `can_mention_peers = true`, schedules `stages: [["architect"]]`, and marks the unscheduled planning items `cancelled` (`delegated_to_lead`); `security-reviewer` and `perf-reviewer` each execute **exactly once** (inside `architect`'s `mention_agent(wait=true)` barrier), and zero extra Stage-1 Runs start after `architect` completes. In Step 2 `stage_plan` schedules `[["zero-tool-critic"], ["security-reviewer"]]` sequentially so `security-reviewer` runs after `zero-tool-critic`. In Step 3 planner failure falls back to a single parallel stage `[["security-reviewer", "perf-reviewer"]]` so both peers run concurrently rather than serially.

**Evidence** Record `agentos.stage_plan.stages` span attributes, `task_work_items` statuses (`delegated_to_lead` in Step 1), exact per-Agent Run counts (`architect`: 1 logical wait+continuation pair, `security-reviewer`: 1, `perf-reviewer`: 1), sequential timestamps in Step 2, and overlapping parallel timestamps with fallback reason in Step 3.

---

## ND-08 — Configure the five capability groups and confirm retirement of `read_todos` and legacy specialists

**Scenarios** "Distinguish the five capability groups from automatic core operations" and "Enforce dependencies without restoring a disabled tool" (`agent-configuration`), "Find an earlier decision after a pause" and "Exclude coordination from child and non-collaborative scopes" (`agent-context`), and "Share read-only skill access with the built-in helper" (`workspace-skills`).

**Prerequisites** Running workspace on `agentos_test` with a published text skill `release-checklist`, signed in as `owner` and `alice`.

1. Open **Agents → + New Agent** as `owner` and inspect the system tool section. Verify the five capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) start checked and no individual 17-tool checkboxes, `read_todos`, specialist picker, or Watchdog mode dropdown appear.
2. Uncheck `files_read` while `files_write` is checked in the UI (observing dependency enforcement), then send `POST /api/agents` directly with `{"name": "Invalid Writer", "instructions": "Test", "capability_groups": ["files_write"]}`, with `{"visible_system_tools": ["ls"]}`, and with `{"system_tools": ["read_todos"]}`.
3. Create a **Read-Only Reviewer** Agent with `capability_groups: ["files_read", "conversation"]` and skill `release-checklist` bound, enroll it into a multi-Agent thread alongside `General Agent`, and check the tools offered to **Read-Only Reviewer** (via `tool_search` and forged calls to `write_file`, `task`, `mention_agent`, and `read_todos`).
4. Create a **Zero-Tool Chat** Agent with `capability_groups: []` and verify its model request omits `tools` and `tool_choice`. On `General Agent` (all 5 groups + `release-checklist`), delegate a skill-reading subtask via `task(subagent_type="general-purpose")` and attempt `task(subagent_type="Read-Only Reviewer")`.

**Expected** Step 2 prevents clearing `files_read` without clearing `files_write` in the UI and returns HTTP 422 (`files_read_required` and invalid-field errors) on all three malformed API payloads without creating versions. Step 3 gives **Read-Only Reviewer** `ls`/`read_file`/`glob`/`grep`, `conversation` tools, and automatic `tool_search`/`context_info`/`write_todos`/`compact_conversation`, while omitting and rejecting `write_file`, `task`, `mention_agent`, and `read_todos`. Step 4 sends zero tool schemas for **Zero-Tool Chat**, lets `general-purpose` read `/skills/main/release-checklist/SKILL.md` read-only, and rejects named workspace Agent delegation on `task`.

**Evidence** Record the 5 capability group IDs from `GET /api/tools`, HTTP 422 responses, `tool_search` catalog outputs for Read-Only Reviewer and General Agent, zero-tool model request payload summary, and `general-purpose` skill read receipt.

---

## ND-09 — Supervise loops under single-mode active Watchdog and confirm Replay removal

**Scenarios** "Active default supervision versus operator observe rollback" and "Isolate two concurrent calls to the built-in helper" (`watchdog`), "Surface Worker Watchdog rollout mode drift and low-cardinality supervision metrics" (`observability`), and "Reconcile a checkpointed Watchdog pending decision across rerun or mode downgrade" (`task-conversations`).

**Prerequisites** Isolated acceptance launcher (`uv run python tests/acceptance_watchdog.py --serve` on `agentos_test`) started with `AGENTOS_WATCHDOG_MODE` unset (default active supervision).

1. Run a task scripted to probe an unmounted repository path (`/repo/src/app.py`) and then repeat an identical failing read through the hint, wrap-up, and pause thresholds. Verify `path_correction`, ephemeral hint, `wrap_up`, and transition to `waiting` with localized recovery buttons (`Continue`, `Finish with available evidence`).
2. Run a parent task launching two concurrent `task(subagent_type="general-purpose")` calls where helper A loops without new evidence and helper B succeeds.
3. Open **Platform → Observability** (`#observability`), check `GET /api/observability` and `GET /metrics`, expand the Turn Trace Inspector on the paused run, verify no **Replay Watchdog** button or mixed-mode drift banner exists, and request `GET /api/threads/{thread}/runs/{run}/watchdog-replay`.
4. Restart the Worker with `AGENTOS_WATCHDOG_MODE=observe`, trigger `POST /api/tasks/{task}/rerun` on a run with a checkpointed pending Watchdog action (and run a fresh repeating-read task), and verify passive observation behavior.

**Expected** With `AGENTOS_WATCHDOG_MODE` unset, Workers report `watchdog_mode = "enforce"`, intervene deterministically on the looping main Agent into `waiting`, return early (`child_returned`) only on looping helper A while helper B completes normally, update 24-hour `#observability` and `/metrics` counters without drift banners, and return HTTP 404 on `/watchdog-replay`. Restarting with `AGENTOS_WATCHDOG_MODE=observe` clears pending enforced actions on rerun and logs observations passively without interventions.

**Evidence** Record default Worker `watchdog_mode`, `path_correction` / `child_returned` / `pause` span metadata, `#observability` 24h counters, HTTP 404 on `/watchdog-replay`, and zero interventions under `AGENTOS_WATCHDOG_MODE=observe`.

---

## ND-10 — Switch English and Simplified Chinese in place across capability groups and Watchdog recovery

**Scenarios** "Compare tool descriptions on a phone and desktop", "Preserve visible tool state while redrawing the form", "Switch languages in place on a Watchdog pause without altering ask_user options", and "Explain the built-in helper on Agent screens" (`interface-localization`).

**Prerequisites** Running isolated workspace on `agentos_test` with desktop (`1280x800`) and narrow mobile (`390x844`) browser viewports, signed in as `owner` and `alice`.

1. As `owner`, open **Agents → + New Agent** in English, uncheck `web`, check an MCP tool, and clear all 5 capability groups to inspect the zero-system-capability notice; switch the interface to Simplified Chinese (`简体中文`) and back to English across desktop and `390x844` mobile viewports without saving, then re-enable `files_read`, `collaboration`, and `conversation` and save.
2. Inspect the saved Agent's read-only detail page as `alice` in both English and Simplified Chinese, checking the `collaboration` description and verifying no clipped text, horizontal overflow, specialist section, per-Agent Watchdog control, or 17-tool checklist appears.
3. Put Thread 1 into a Watchdog `waiting` pause and Thread 2 into a model-authored `ask_user` wait with custom English option chips. Type an unsent draft `" focus on auth.py"` in Thread 1, switch between English and Simplified Chinese, and click the localized `Finish with available evidence` button.

**Expected** Capability group titles, covered-operation summaries, zero-capability warning, and Watchdog diagnosis/recovery buttons translate immediately in place in both viewports while preserving checkbox states, third-party MCP descriptions, focus, unsent drafts, and untranslated `ask_user` option chips, and clicking the localized Watchdog button submits the canonical recovery instruction once.

**Evidence** Record English and Simplified Chinese labels for the 5 capability groups, mobile viewport layout check (`scrollWidth <= clientWidth`), preserved draft text across language switch, and resumed Watchdog completion run ID.
