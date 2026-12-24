# Manual acceptance for multi-Agent shared threads

## Isolated setup

Run `uv sync --locked` from the repository root with local PostgreSQL 16+ running and `agentos_test` available. Start an isolated disposable workspace and control panel strictly inside `agentos_test` (never `agentos_dev` or `agentos_uat`) via:

```sh
AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py serve
```

The launcher provisions a disposable schema `test_<12hex>` (hard-rejecting any DSN whose database name does not end in `_test`), starts the local fixture model, the generic MCP fixture (`tests/mcp_fixture.py`) and the policy and marker MCP fixture (`mat_mcp_url`), starts the FastAPI service and **three** independent stateless single-slot Workers (`worker-1`, `worker-2`, `worker-3` with `AGENTOS_TEAM_MAX_HOPS=3` and `AGENTOS_WATCHDOG_MODE=enforce` so an idle third Worker can reclaim an expired peer lease while a second peer streams concurrently), and prints the loopback workspace URL, control panel URL (`/panel/state`), temporary `channel-map.yaml` path, and disposable test logins:

- `owner` (workspace administrator)
- `alice` (ordinary workspace member mapped in `channel-map.yaml` for `demo/billing`)
- `bob` (ordinary workspace member mapped in `channel-map.yaml` for `demo/billing`)
- `carol` (ordinary workspace member not mapped to `demo/billing`)

Open separate browser profiles for `owner`, `alice`, `bob`, and `carol`. Start every `MAT-*` case in its **own fresh thread** unless explicitly noted so roster or permission edits in one case never mutate shared presets used by other cases. Use only synthetic data (`note.txt` containing `North`, `totals.csv` containing `A,7` and `B,11`, a synthetic PNG containing `GREEN-17`, and a two-page synthetic PDF `ledger.pdf` containing `BLUE-29`). Never record real provider keys, session cookies, or private conversation payloads. At completion, press Ctrl+C in the launcher terminal. Confirm that the printed schema is gone and no tables were created in `public`. Leave concurrent test schemas alone. For live external model verification, use a separate disposable schema in `agentos_test` following `README.md` and run `uv run python tests/acceptance.py http://127.0.0.1:5184` only when port `5184` is free.

### Shared immutable baseline Agent presets created as `owner`

The launcher creates the four Agents below. Sign in as `owner` to inspect them. Use the printed Agent IDs. Create throwaway copies for cases that edit versions, names or model connections.

Use GET on the printed `control_panel_url` to inspect calls and POST a JSON object to change the script. For example, send `{"stage_plan_mode":"parallel","agent_delays":{"architect":3},"reset_calls":true}` to delay Architect. Use the keys `architect`, `security`, `perf` and `critic` for scripts and delays. Use the actual IDs for `route_target_agent_id` and `custom_stages`. Restart the launcher for clean fixture state between independent fault cases. Worker numbers in the cases describe roles. Identify actual assignments by Run ID and lease. For the controlled lease-expiry trial, run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py` without `serve` in a separate terminal. This launches an independent test workspace and reports takeover counts.

1. **Architect** — multimodal fixture connection (`input_media = ["image", "pdf_text"]`), all 5 `capability_groups` enabled (`files_read`, `files_write`, `web`, `collaboration`, `conversation` = 22 system tools), instructions: `"Design API contracts, write shared specifications under /shared/, and synthesize peer reviews."`
2. **Security Reviewer** — text-only fixture connection (`input_media = []`), `capability_groups = ["files_read", "collaboration", "conversation"]` (`files_write` and `web` unchecked), plus one personal-OAuth fixture MCP read tool (`audit_repo_policy`), instructions: `"Audit authentication, permissions, and secrets."`
3. **Perf Reviewer** — text-only fixture connection (`input_media = []`), `capability_groups = ["files_read", "files_write", "collaboration", "conversation"]` (`web` unchecked), plus one non-read-only fixture MCP write tool (`record_perf_marker`), instructions: `"Audit latency, query indexes, and lock contention."`
4. **Zero-Tool Critic** — text-only fixture connection (`input_media = []`), all capability groups cleared (`capability_groups = []`, `system_tools = []`, `tools = []`), instructions: `"Provide plain-text critique only."`

---

## MAT-01 — Create multi-Agent threads, verify offset-bound mentions, failed `task_assign` retry, and schema upgrades

**Scenarios** cover “Start a multi-Agent thread or upgrade an existing single-Agent thread” and “Upgrade pre-existing threads and initialize shared store tables in non-public schemas”.

**Prerequisites & roles** Signed in as `alice` (member) and `owner` (admin); isolated tests in `tests/test_multi_agent_threads.py`, `tests/test_postgresql_storage.py`, and `tests/test_route_recovery.py`.

1. As `alice`, click **+ New Task**, select **Architect** and **Security Reviewer**, enter `"Review the payment webhook design"`, and submit. Replay the exact POST with the same `request_id` once, then replay the same `request_id` with reversed `agent_ids`. Inspect `GET /api/threads/{thread}/agents`.
2. As `owner`, create three throwaway Agents: `Reviewer` (Agent A) and `Candidate B` (Agent B, seeded with a matching 6-character ID prefix in the fixture test), plus an Agent named `All`. In **Router** as `alice`, type `@Reviewer @Perf Reviewer ` manually and then select `Reviewer` (Agent A) from the `@` menu as the **third** mention (`@Reviewer @Perf Reviewer @Reviewer`, so only the final `[start, end)` span carries `mention_tokens` for Agent A) plus `` `@Security Reviewer` `` inside a fenced code block. Before clicking Send, have `owner` rename Agent A (`Reviewer` → `Lead Reviewer`) and rename Agent B (`Candidate B` → `Reviewer`). Configure `/panel/state` to fall back to sequential order and submit `alice`'s draft. Then invite `All` into that same thread so Agent A, Agent B, and `All` all coexist in one `task_agents` roster.
3. Configure `/panel/state` to fail the next Router `task_assign` call with HTTP 503. Submit an unmentioned prompt `"Read the billing README"` in **Router** (`run_1` fails routing; verify `task_agents` is still empty). Have `owner` rename and publish a new version of the target Agent, then post `"Retry"` in that failed thread (`run_2`). Separately, start a 1-Agent **Architect** thread and invite **Perf Reviewer** via **+ Invite Agent**.
4. Run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -v tests/test_multi_agent_threads.py -k "schema_upgrade_and_mention_resolution"` covering in-place non-public PostgreSQL schema upgrades with active waits, historical pinned `task_delegate_versions` rows, an unassigned `pending_routes` task, and failed reruns.

**Expected** Step 1 returns 200 on identical retry and 409 (`request_conflict`) on reversed target order. Step 2 resolves the first manual `@Reviewer` span to Agent B, the middle span to `Perf Reviewer`, and the final offset-bound span strictly to Agent A (`[B, Perf Reviewer, A]`), ignores the fenced-code mention, and assigns distinct non-reserved `@handle`s (never `@all`) to Agent A, Agent B, and `All` in the same thread. Step 3 reuses the original `task_assign` candidate version snapshot and initial prompt `"Read the billing README"` on `run_2`, binds the original v1 version, and enrolls it into `task_agents` once (never enrolling placeholder `general`). Step 4 leaves `public` empty, upgrades composite keys idempotently, and resumes historical checkpoints cleanly.

**Evidence** Record `GET /api/threads/{thread}/agents` payloads, sequential execution order `[B, Perf Reviewer, A]`, `task_assign` retry version (`v1`) and single enrollment, and pytest exit status.

---

## MAT-02 — Enforce roster permissions, pinned versions, and stable handles across edits and removal

**Scenarios** cover “Preserve pinned versions, handles, and history across Agent edits or removal” and “Enforce thread access on roster mutations”.

**Prerequisites & roles** As `owner`, create one throwaway Agent **Temp Auditor** (v1: read-only, `write_file` disabled). As `alice`, create a fresh private ordinary thread inviting **Architect**, **Temp Auditor**, and **Perf Reviewer** (`carol` and `owner` uninvited). Also open an inbound GitHub Channel thread on `demo/billing` visible to `alice` and `bob` (not `carol`).

1. From `carol`'s profile and `owner`'s uninvited admin profile, call `GET`, `POST`, and `DELETE` on `/api/threads/{private_thread}/agents`. On the `demo/billing` Channel thread, verify `carol` receives 403/404 while mapped member `alice` invites **Security Reviewer** and **Perf Reviewer**.
2. As `owner`, rename **Temp Auditor** to **Senior Temp Auditor** and enable `write_file` (publishing v2). In `alice`'s private thread, prompt `@temp-auditor` to attempt `write_file("/check.txt", "x")`.
3. In `alice`'s private thread, remove **Perf Reviewer**, try posting `"@perf-reviewer Check index"`, re-invite **Perf Reviewer**, verify its `@handle` and pinned version, and then try removing Agents down to zero active Agents.

**Expected** Uninvited `carol` and uninvited admin `owner` receive HTTP 404 on the private thread (and unmapped `carol` is denied on the Channel thread) with zero roster disclosure or mutation; baseline **Security Reviewer** stays untouched at v1. **Senior Temp Auditor** displays its new name while keeping `@temp-auditor` and pinned v1 (`write_file` denied). Removing **Perf Reviewer** retains historical messages/checkpoints, rejects `@perf-reviewer` with HTTP 422 (`agent_not_in_thread`) preserving the draft, re-inviting restores `@perf-reviewer` and its pinned version, and removing the last active Agent is rejected.

**Evidence** Record HTTP statuses, pinned `version`/`handle` JSON, `write_file` denial receipt, and 422 payload.

---

## MAT-03 — Serialize concurrent `thread_turn` routes choosing the same busy Agent and validate attachment eligibility

**Scenarios** cover “Route an unmentioned follow-up within the thread roster”, “Filter candidates by the whole attachment set”, “Report when no single Agent can accept the files”, and “Validate attachments across multi-Agent thread mentions and roster routing”.

**Prerequisites & roles** Fresh thread owned by `alice` with active **Architect** (`image` + `pdf_text`), **Security Reviewer** (text-only), and **Perf Reviewer** (text-only); uninvited workspace **General Agent** outside the thread.

1. Configure `/panel/state` so an explicit `@architect` turn runs for 3 seconds (or pauses on `ask_user`), and configure Router `thread_turn` selection to pick **Architect** for two unmentioned prompts. While explicit `@architect` (`R1`) is running (and again while waiting on `ask_user`), submit two concurrent unmentioned prompts `M1` and `M2` (and remove **Perf Reviewer** while `M2` is routing). Inspect `pending_routes`, `runs`, active graph executions, and Router `model_calls` counts.
2. Re-invite **Perf Reviewer**. Stage the synthetic `GREEN-17` PNG and attempt to submit `"@architect @security-reviewer Review this diagram"`. Observe the HTTP 422 rejection, then clear the mentions and submit the PNG unmentioned with `"Read the code in this diagram"`.
3. Prompt `"@security-reviewer Read the uploaded PNG path under /attachments/ and describe what you receive"`. Next, in a fresh thread containing **only** an image-only throwaway Agent (`input_media = ["image"]`) and a PDF-only throwaway Agent (`input_media = ["pdf_text"]`)—with **Architect** excluded from that thread—attach **both** the `GREEN-17` PNG and `ledger.pdf` unmentioned (and run the equivalent isolated workspace Router check in `tests/test_multi_agent_threads.py -k "no_single_agent_accepts_mixed_media"` where zero workspace Agents support both PNG and PDF).

**Expected** In step 1, `M1` and `M2` evaluate only active `task_agents` (never **General Agent** or removed **Perf Reviewer**) and each bills Router **exactly once**; when `Store.bind_route` selects busy/waiting **Architect**, it saves the Agent binding, deletes `pending_routes`, and re-queues `M1`/`M2` so **at most one** **Architect** graph executes at any instant and `M1` then `M2` load **Architect**'s updated checkpoint in FIFO order without overwriting `tasks.agent_id`. Step 2 rejects `"@architect @security-reviewer"` + PNG with HTTP 422 naming `@security-reviewer` while routing the unmentioned PNG directly to **Architect** (`"GREEN-17"`). Step 3 gives **Security Reviewer** a safe text limitation notice and rejects the PNG+PDF combination with HTTP 422 (`0` runs created, draft preserved) when no single candidate supports the full attachment set.

**Evidence** Record non-overlapping `Architect` graph execution timestamps across `R1`/`M1`/`M2`, single Router receipt per unmentioned message, unchanged `tasks.agent_id`, and HTTP 422 payloads.

---

## MAT-04 — Verify overlapping Stage-0 Workers, resumed-wait snapshot preservation, and cross-author prompt isolation

**Scenarios** cover “Execute independent multi-Agent mentions concurrently on a shared snapshot” and “Claim parallel peer Agent runs concurrently while serializing same-Agent turns”.

**Prerequisites & roles** Fresh thread with **Architect**, **Security Reviewer**, and **Perf Reviewer** active (`alice` and `bob` invited); three Workers active.

1. Configure `/panel/state` so Stage-0 **Security Reviewer** finishes in `0.3s` publishing `"FAST-PEER-901"`, while Stage-0 **Perf Reviewer** calls `search_history({"query": "FAST-PEER-901"})` on Turn 1, pauses on `ask_user("Confirm scope?", options=["Proceed"])`, experiences a Worker restart while waiting, and after `alice` clicks `"Proceed"` calls `search_history({"query": "FAST-PEER-901"})` again on its resumed Stage-0 run. Submit `"@security-reviewer @perf-reviewer Independently audit this endpoint"` (`request_id = "req-mat04-a"`), replay `"req-mat04-a"` identically (200) and with reversed targets (409), and verify overlapping wall-clock execution before the pause.
2. After both Stage-0 peers finish, submit `"@perf-reviewer Run the post-stage audit verification check"` (note: `alice`'s prompt intentionally omits the literal string `FAST-PEER-901`, while `/panel/state` scripts **Perf Reviewer** to call `search_history({"query": "FAST-PEER-901"})`).
3. Pause Workers momentarily; have `alice` submit `"@architect Draft part one"` (`msg_1`) and have `bob` submit `"@architect Draft part two with token BOB-SECOND-77"` (`msg_2`). Unpause Workers and inspect **Architect**'s `input_delta` and `search_history({"query": "BOB-SECOND-77"})` during `alice`'s `run_1` vs. `bob`'s `run_2`.

**Expected** In step 1, Stage-0 peers overlap in execution; **Perf Reviewer**'s resumed answer Run inherits its Stage-0 `snapshot_msg_seq`, so **both** pre-pause and post-resume `search_history("FAST-PEER-901")` calls (and prompt context) return **`0` hits** during Stage 0! In step 2, the new post-stage turn advances `snapshot_msg_seq` and `search_history("FAST-PEER-901")` returns **exactly `1` hit** (attributed to **Security Reviewer**). In step 3, `alice`'s `run_1` (`snapshot_msg_seq = msg_1`) sees **zero** content or search hits from `bob`'s queued `msg_2`, and `bob`'s `run_2` subsequently receives `msg_1`, **Architect**'s reply to `alice`, and `msg_2` each once.

**Evidence** Record overlapping timestamps, Stage-0 (`0` hits pre-pause and post-resume) vs. post-stage (`1` hit) `search_history` receipts, and `run_1` vs. `run_2` `input_delta` payloads.

---

## MAT-05 — Verify deferred Stage-1 materialization, acceptance-bound model connections, planner recovery, and peer failure cancellation

**Scenarios** cover “Execute dependent or fan-out-then-synthesize mentions in ordered stages” and “Fall back to mention-order sequential stages or stop downstream stages on failure”.

**Prerequisites & roles** As `owner`, create two fixture model connections `conn-v1` (`gt-fixture-v1`) and `conn-v2` (`gt-fixture-v2`) and one throwaway Agent **Stage Synth** bound to `conn-v1` (leaving baseline **Architect** untouched). Create a fresh thread with **Security Reviewer**, **Perf Reviewer**, and **Stage Synth**.

1. Submit `"@security-reviewer @perf-reviewer Audit risks first, then @stage-synth synthesize one final design"` where **Security Reviewer** finishes quickly (`"SEC-DONE-1"`) while **Perf Reviewer** pauses on `ask_user("Include p99?", options=["Yes"])`. While **Perf Reviewer** is waiting, query `runs` and `task_work_items` for `@stage-synth`, and have `owner` update **Stage Synth** to `conn-v2`. Then answer `"Yes"` so **Perf Reviewer** publishes `"PERF-DONE-2"` and finishes. Finally, send a brand-new follow-up `"@stage-synth Add rollout notes"`.
2. Submit a second multi-`@mention` prompt while killing the Worker mid-`stage_plan` (verifying replacement Worker takeover without duplicate messages), and a third prompt with `/panel/state` returning malformed JSON / timeout from `plan_stages`.
3. Submit `"@perf-reviewer @security-reviewer Audit first, then @stage-synth summarize"` where lower-`seq` `@perf-reviewer` fails with `model_http_503` while higher-`seq` `@security-reviewer` succeeds `0.5s` later. Query `runs` and `task_work_items` for `@stage-synth`.

**Expected** In step 1, while **Perf Reviewer** is running or waiting, `@stage-synth` stays `status = "pending"` in `task_work_items` with **zero `runs` rows created**; after **Perf Reviewer** finishes, `Store.finish` materializes `@stage-synth`'s Run **exactly once** with `snapshot_msg_seq` including **both** `"SEC-DONE-1"` and `"PERF-DONE-2"`, executing on its acceptance-bound **`gt-fixture-v1`** connection, whereas the subsequent new message `"@stage-synth Add rollout notes"` executes on **`gt-fixture-v2`**. Step 2 recovers `stage_plan` once and falls back deterministically to mention-order sequential stages on planner fault. Step 3 creates **zero** `runs` rows for `@stage-synth` and marks its work item `cancelled` (`dependency_failed`).

**Evidence** Record `SELECT COUNT(*) FROM runs` for `@stage-synth` during wait (`0`), post-Stage-0 (`1`, model `gt-fixture-v1`, both Stage-0 replies in `input_delta`), follow-up (`gt-fixture-v2`), and step 3 failure (`0` runs, `dependency_failed`).

---

## MAT-06 — Verify private scratchpad isolation, prompt-cache prefix preservation, and exact 3-hit speaker-attributed `search_history`

**Scenarios** cover “Keep private scratchpads, tool grants, and prompt-cache prefixes isolated across peers”, “Find an earlier decision after a pause”, and “Search speaker-attributed public messages across participating thread Agents”.

**Prerequisites & roles** Fresh thread with **Architect** (all 5 `capability_groups`) and **Security Reviewer** (`files_read`, `collaboration`, `conversation`; no `files_write` or `web`).

1. Configure `/panel/state` so **Architect** writes `"secret-draft-77 amber-41"` to private `/scratch.md`, saves a two-item `write_todos` plan, calls `ask_user("Proceed?", options=["Yes"])`, and after resume replies publicly `"Architect verdict: amber-41"`. Trigger this as `alice` with `"@architect Save private notes, record a two-item plan, confirm before finishing, and publish your verdict code"` (containing **no** literal `amber-41`), restart a Worker while waiting, and click `"Yes"`.
2. Configure `/panel/state` so **Security Reviewer** checks `ls /`, `read_file("/scratch.md")`, attempts `web_search`, and replies publicly `"Security verdict: amber-41"`. Trigger with `"@security-reviewer Check root files, test web_search, and publish your verdict code"` (containing **no** literal `amber-41`).
3. As `alice`, post `"Member sign-off: amber-41. @architect Read /scratch.md, update todos via write_todos, and search thread history"` (with `/panel/state` scripting `search_history({"query": "amber-41"})`).

**Expected** **Security Reviewer** sees no `/scratch.md`, cannot invoke `web_search`, and receives **Architect**'s reply as `[Agent Architect (@architect)]: ...` (`HumanMessage`). On **Architect**'s turn in step 3, `/scratch.md` (`secret-draft-77 amber-41`) and checkpoint `todos` remain intact across pause + restart, `prior_message_count` advances without rewriting cached checkpoint prefixes, and `search_history("amber-41")` returns **exactly three** `public` excerpts (`alice`, `Architect`, `Security Reviewer`), excluding private `/scratch.md`.

**Evidence** Record `Security Reviewer` `ls /` receipt, `Architect` `prior_message_count` and `write_todos` receipt, and the exact 3 `search_history` match items.

---

## MAT-07 — Verify running-state personal OAuth, 404 vs. 409 OAuth callbacks, deleted-server Channel revocation, and FIFO supplement barriers

**Scenarios** cover “Handle independent ask_user or MCP OAuth pauses across peers in the same thread”, “Continue after an optional question”, and “Keep supplements addressed to another thread Agent out of the active Agent's merge prefix”.

**Prerequisites & roles** (A) Fresh ordinary thread with **Architect**, **Security Reviewer** (personal-OAuth MCP `audit_repo_policy`), and **Perf Reviewer**; (B) `demo/billing` Channel thread with **Architect**, **Security Reviewer** (bound to a throwaway personal-OAuth MCP server `temp- billing-mcp`), and **Perf Reviewer** where `alice` and `bob` are initially mapped in temporary `channel-map.yaml`.

1. In thread A as `alice`, dispatch `"@security-reviewer @perf-reviewer Audit repo policy and stream a 6-second query analysis"`. While **Perf Reviewer** is `running` (`tasks.status == "running"`) and **Security Reviewer** is paused on personal MCP OAuth:
   - Replay `/api/mcp/callback` with an expired/unknown `state` (expecting **HTTP 404**), and in a controlled invalidated-server consent test replay an unexpired `state` whose server verifier was invalidated (expecting **HTTP 409 `mcp_server_changed`**);
   - Complete `alice`'s valid OAuth flow while `tasks.status == "running"` and confirm **Security Reviewer** resumes and finishes without disturbing **Perf Reviewer**.
2. In thread A, test **both** FIFO supplement orderings while **Architect** is running after `send_update`:
   - Run 2a: post `"@architect Use a Markdown table"` **first**, then `"@perf-reviewer Check read replicas"` **second**.
   - Run 2b: in a next **Architect** run, post `"@perf-reviewer Check replica lag"` **first**, then `"@architect Add rate limits"` **second**.
3. In Channel thread B, have **Architect** save a checkpoint with `/architect-note.md`, have `bob` trigger a personal OAuth wait on **Security Reviewer** (`temp-billing-mcp`), have `alice` trigger an `ask_user` wait on **Perf Reviewer**, and post an inbound GitHub `@agent` comment from `alice` (queued as a deferred `channel_events` row). Next, as `owner`, **delete `temp-billing-mcp` first** (`DELETE /api/mcp/servers/{id}`, marking `mcp_waits.invalidated = TRUE`), **then** remove `bob` from `channel-map.yaml` and restart a Worker. Finally, answer `alice`'s **Perf Reviewer** `ask_user` question.

**Expected** Step 1 completes valid OAuth while `tasks.status == "running"`, returning **404** for expired/unknown `state` and **409** for invalidated consent. Step 2a merges only the leading `@architect` supplement and stops at `@perf-reviewer`; step 2b stops at the leading `@perf-reviewer` barrier without skipping or advancing `Architect`'s `input_seq` past `"@architect Add rate limits"`. Step 3 finds and clears `bob`'s orphaned `(task, security_id)` checkpoint interrupt **even though `temp-billing-mcp` deletion already set `mcp_waits.invalidated = TRUE`**, preserves **Architect**'s `/architect-note.md` checkpoint and `alice`'s **Perf Reviewer** wait, and promotes `alice`'s deferred GitHub Channel mention **exactly once** after `alice`'s wait completes!

**Evidence** Record OAuth statuses (`200`, `404`, `409`), 2a/2b `included_in_run` and `input_seq` values, surviving Channel `thread_checkpoints` rows, and single deferred Channel promotion run ID.

---

## MAT-08 — Coordinate `mention_agent` handoffs without prose false triggers, enforce `initiating_user` MCP scope, and inspect context

**Scenarios** cover “Hand off or debate across peers using mention_agent without prose false triggers”, “Discover a deferred operation and a skill”, “Separate the built-in helper catalog from its parent”, “Discover mention_agent only in multi-Agent threads with system tools enabled”, “Check context before delegating”, “Check time without a network connection”, and “Inspect thread Agent roster, /shared/ root, and remaining hop allowance”.

**Prerequisites & roles** (A) 1-Agent thread with **Architect** (configured with `collaboration` `task`, 1 skill, and 8 deferred MCP tools); (B) Fresh multi-Agent thread with **Architect**, **Security Reviewer**, and **Zero-Tool Critic** (`alice` has connected personal OAuth for `audit_repo_policy`; invited `bob` has **not**).

1. In 1-Agent thread A, have **Architect** invoke `tool_search("")`, `context_info()`, `current_time("UTC")`, `current_time("Asia/Shanghai")`, `current_time("Invalid/Zone")`, unlock a deferred MCP tool, and delegate via `task` to the built-in `general-purpose` subagent (which also runs `tool_search("")` and `context_info()`).
2. In multi-Agent thread B, have `alice` post `"@zero-tool-critic Give a one-sentence critique"` and inspect the outgoing provider payload.
3. In multi-Agent thread B, script **Architect**'s assistant reply to output prose `"As @zero-tool-critic noted earlier, headers stay minimal"` AND call `mention_agent(handles=["security-reviewer"], prompt="Verify repo policy and hand back")`, while **Security Reviewer** calls `context_info()`, `audit_repo_policy`, and `mention_agent(handles=["architect"], prompt="Policy verified; finalize")`. Trigger first as `alice` with `"@architect Draft the auth header policy"` (only `@architect` mentioned by `alice`!), then trigger as `bob` with `"@architect Re-check the auth header policy for my session"`.

**Expected** `mention_agent` is absent in 1-Agent threads, inside `general-purpose` subagents, and on `system_tools = []` **Zero-Tool Critic** (zero `"tools"` sent). Assistant prose `@zero-tool-critic` starts zero runs. `mention_agent` queues `@security-reviewer` at `hop_index = 1` (`remaining_hops = 2`, `/shared/` and active peers in `context_info`) upon **Architect** completion; `alice`'s chain succeeds on `audit_repo_policy` and hands back at `hop_index = 2`, whereas `bob`'s chain enforces `initiating_user = bob` and pauses for `bob`'s personal OAuth without leaking `alice`'s credential.

**Evidence** Record `tool_search` and `context_info` JSON across scopes, `Zero-Tool Critic` wire request keys, `runs` (`hop_index`, `initiating_user`), and `bob`'s OAuth wait card.

---

## MAT-09 — Enforce `max_hops`, reject invalid `mention_agent` targets, and preempt staged, `queued`-Run, and running autonomous hops

**Scenarios** cover “Enforce max_hops, reject invalid targets, and preempt pending hops on human input”.

**Prerequisites & roles** Fresh multi-Agent thread with **Architect**, **Perf Reviewer**, **Security Reviewer**, and invited-then-removed **Zero-Tool Critic** (`AGENTOS_TEAM_MAX_HOPS=3`).

1. Test invalid calls (`mention_agent(handles=["architect"], prompt="self")` → `self_mention_not_allowed`; `mention_agent(handles=["zero-tool-critic"], prompt="removed")` → `agent_not_in_thread`), test an **unpreempted** `hop 1` lease expiry (`r.human_turn_epoch == t.human_turn_epoch`, `work_item.status == "running"`) verifying `worker-3` reclaims the exact same `run_id` with a new `lease` and proceeds to `hop 2`, and run a 4-step chain (`hop 0` → `hop 1` → `hop 2` → `hop 3` calling `mention_agent`) verifying `hop_limit_reached`.
2. **Window A (Staged handoff before `Store.finish`)**: Hold `@architect` (`hop 0`) for 2 seconds after `mention_agent(handles=["perf-reviewer"], ...)` returns its `ToolMessage` but before `Store.finish`; post `"Use B-tree directly"` as `alice`, then let `@architect` commit.
3. **Window B (Already-materialized `queued` autonomous Run before Worker claim)**: Pause Workers momentarily right after `@architect` (`hop 0`) finishes and materializes `hop 1` `@perf-reviewer` as an unclaimed **`runs.state = 'queued'`** row (`trigger_kind = 'agent_handoff'`) plus pending `@security-reviewer`. Verify the `queued` Run exists in `runs`, have `alice` post `"Skip the handoff and use hash partitioning"`, then unpause Workers.
4. **Window C (First hop `running` when human preempts, followed by lease expiry takeover)**: Let `hop 1` `@perf-reviewer` (`run_hop1`, `work_item.status = "running"`, `human_turn_epoch = 1`) enter `running` on `worker-1` (configured to also call `mention_agent` toward `@architect`) while `@security-reviewer` is `pending`. Have `alice` post `"Summarize after current check"` (advancing `tasks.human_turn_epoch` to `2` and cancelling `@security-reviewer`), **then** expire `worker-1`'s lease on `run_hop1` (`lease_until < now`) so `worker-3` must reclaim `run_hop1` via the takeover branch (`tests/test_worker_queue.py` baseline).

**Expected** Step 1 enforces target validation, proves unpreempted `running` `agent_handoff` takeover reclaims the same `run_id` with a new `lease` when `work_item.status == "running"`, and enforces `max_hops = 3` (`0` `hop 4` runs, localized banner shown). Window A commits the staged handoff directly as `cancelled` (`preempted_by_user`). Window B atomically transitions **both** the `task_work_items` rows **and** the unclaimed `queued` `runs` row to `state = 'cancelled'` (`preempted_by_user`) with **zero** model or tool calls. Window C proves the separated takeover predicate (`r.state == 'running' AND r.lease_until < now AND w.run_id == r.id AND w.status == 'running'`) reclaims the **exact same `run_hop1` ID** with a new `lease` despite `run_hop1.human_turn_epoch (1) < tasks.human_turn_epoch (2)`, finishes `run_hop1` **exactly once** under the 3-attempt cap, and suppresses both `@security-reviewer` and `run_hop1`'s own staged `mention_agent` handoff (`preempted_by_user`).

**Evidence** Record unpreempted and Window-C takeover `(run_id, old_lease, new_lease, attempts)`, Window-B `state = "cancelled"` (`0` model/tool calls), `task_work_items` `preempted_by_user` rows across Windows A/B/C, and final `tasks.status = "completed"`.

---

## MAT-10 — Collaborate in `/shared/`, export immutable snapshots, and verify single-file `5 MiB`, two-file `20 MiB`, CAS, mixed-patch, and takeover guards

**Scenarios** cover “Author in /shared/ with one Agent, review with another, and export to the thread”, “Prevent concurrent clobbering, quota overflow, and expired-lease writes in /shared/”, “Turn a data attachment into a downloadable report”, “Deny a protected export and retry with a working file”, and “Export a collaborative /shared/ report after peer edits”.

**Prerequisites & roles** Fresh multi-Agent thread with **Architect**, **Security Reviewer** (read-only), and **Perf Reviewer** (read/write/patch), running across stateless Workers in distinct working directories.

1. **Submission 1**: As `alice`, attach `totals.csv` (`A,7` and `B,11`) and submit `"@architect Sum totals.csv into /shared/report.md, then @security-reviewer verify /shared/report.md and attempt writing /shared/tamper.md, then @perf-reviewer apply_patch /shared/report.md to append 'Verified: OK'"`.
2. **Submission 2**: After Submission 1 finishes, submit `"@architect Attempt export_file on a /skills/ path, then export_file /shared/report.md, and finally edit /shared/report.md to 'Draft v2'"`. Download the export as `alice`, test its URL as uninvited `carol` (404), and verify `ls /shared/` is empty in a second unrelated thread.
3. Run `uv run pytest -v tests/test_multi_agent_threads.py -k "shared_atomic_cas_quota_mixed_patch_and_takeover"` testing: (a) a single `5.2 MiB` `/shared/huge.md` write rejected with `file_too_large` (`<= 5 MiB` cap), (b) pre-seeding `13.5 MiB` across three `/shared/seed-*.md` files and having two parallel Agents concurrently write **`/shared/a.md` (`4.5 MiB`)** and **`/shared/b.md` (`4.5 MiB`)** (`13.5 + 4.5 = 18.0 MiB` succeeds for one peer while the second peer's `18.0 + 4.5 = 22.5 MiB > 20 MiB` fails atomically under `tasks FOR UPDATE`), (c) concurrent conflicting edits and delete-then-recreate ABA revision checks (`shared_file_conflict`), (d) a mixed `apply_patch` touching private `/local.md` + `/shared/ok.md` + conflicting `/shared/report.md` (both `/shared/ok.md` and `/local.md` roll back completely), (e) post-commit crash takeover deduplication via `tool_effects`, (f) expired-lease write rejection, and (g) legacy private `/shared/legacy.txt` mounting `/agentos-shared-<suffix>/`.

**Expected** Cross-Worker `/shared/report.md` reads/patches succeed with zero shared disk, `/shared/tamper.md` and `/skills/` export are denied, exported `report.md` stays immutable (`18` + `Verified: OK`) after `Draft v2` edit, and all seven checks `(a)`–`(g)` pass atomically.

**Evidence** Record export SHA-256, denial receipts, cross-thread `ls /shared/` (`[]`), and pytest output for `(a)`–`(g)`.

---

## MAT-11 — Rerun failed peer Agents cleanly across single-failure and dual-failure batches while preserving completed peers and write safety

**Scenarios** cover “Rerun from a failed model or subagent checkpoint without repeating completed tools”, “Block automatic rerun when a write tool outcome is unknown”, “Reject duplicate, stale, or unauthorized rerun requests”, “Reconcile a checkpointed Watchdog pending decision across rerun or mode downgrade”, and “Rerun one failed Agent in a multi-Agent thread without repeating a completed peer”.

**Prerequisites & roles** Failed multi-stage thread from `MAT-05` step 3 (lower-`seq` `@perf-reviewer` failed on `model_http_503` after one completed read tool, higher-`seq` `@security-reviewer` completed, Stage-1 `@stage-synth` marked `dependency_failed` with `0` Runs), plus a second thread where **both** Stage-0 peers fail on `model_http_503`.

1. On the single-failure thread, clear the fault, test unauthorized rerun as `carol` (404), then trigger `POST /api/tasks/{task}/rerun` as `alice` (testing duplicate `request_id` 200 and stale `request_id` 409). Verify `@perf-reviewer` resumes without repeating its completed tool or re-running `@security-reviewer`, and confirm Stage-1 `@stage-synth` materializes **once** with both Stage-0 replies.
2. On the dual-failure thread, call `POST /api/tasks/{task}/rerun` omitting `agent_id` (409 `ambiguous_failed_agent`), then rerun `@perf-reviewer` and `@security-reviewer` explicitly and verify Stage 1 materializes only after the second peer completes.
3. Run `uv run pytest -v tests/test_multi_agent_threads.py -k "per_agent_rerun_uncertain_and_watchdog"` verifying `agent_id`-namespaced `pending_tool_writes` (`409 rerun_write_outcome_unknown`) and Watchdog checkpoint mode-downgrade reconciliation.

**Expected** Single and dual peer failures recover without repeating completed tools or completed peers, Stage 1 materializes once only after all Stage-0 peers complete, uncertain external writes block checkpoint rerun for that Agent (`409`), and Watchdog pending decisions reconcile cleanly.

**Evidence** Record HTTP statuses (`200`, `404`, `409`), per-Agent tool call counts, `task_work_items` transitions, and single Stage-1 Run ID.

---

## MAT-12 — Multiplex 3-Worker live traces, distinguish `Router` `stage_plan` rows from `Architect` runs in Trace Explorer, and switch languages in place

**Scenarios** cover “Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover”, “Compare runs of one or several tasks”, “Inspect model calls and associated tools”, “Identify each run's executing Agent across a multi-Agent thread”, and “Switch languages while managing thread Agents, parallel stages, and pending peer questions”.

**Prerequisites & roles** Fresh multi-Agent thread (with **Architect**, **Security Reviewer**, and **Perf Reviewer**) open in `alice`'s browser on `#thread/<id>` with **Turn Trace Inspector** expanded; three stateless Workers (`worker-1`, `worker-2`, `worker-3`) active.

1. First run one single-target prompt `"@architect Outline the cache key format"` (`run_0`, executed by **Architect**). Next dispatch `"@security-reviewer @perf-reviewer Stream detailed reasoning on token rotation and query plans"` (creating `plan_run` with `mode = "stage_plan"`, plus `run_1` on `worker-1` for `@security-reviewer` and `run_2` on `worker-2` for `@perf-reviewer`). Expire `worker-1`'s lease mid-stream so idle `worker-3` immediately reclaims `run_1` (`attempt = 2`) while `worker-2` continues streaming `run_2`. Observe both live trace panels and reload after completion.
2. Open **Platform → Observability → Traces**, search first for `"Security Reviewer"` and then for `"Architect"`, select the task, and click **Compare runs** (also test a second task that ran only `@security-reviewer @perf-reviewer` with zero `@architect` executions, searching for `"Architect"` to verify zero false matches from `stage_plan`). Inspect all four rows of the main task (`Architect`, `Router` for `stage_plan` with `agent_id = null`, `Security Reviewer`, `Perf Reviewer`) and verify task-wide token/USD totals count each run once.
3. With a multi-Agent thread showing roster chips, a parallel stage banner, an active `@perf-reviewer` `ask_user` card with custom English options, a `max_hops` notice, and an unsent composer draft `"@architect Check fallback"`, switch the user menu language from English to Simplified Chinese and back to English.

**Expected** In step 1, `worker-3` reclaims `run_1` while `worker-2` streams `run_2`; `attempt_reset` purges and restarts only `run_1`'s live buffer without clearing `run_2`. In step 2, **Compare runs** shows `plan_run` explicitly as `Router` (`agent_id = null`) rather than falsely attributing it to `Architect`, searching for `"Architect"` never matches a thread where `Architect` had zero execution runs, and all four runs sum cleanly once in task totals. In step 3, all system controls, roster buttons, stage banners, `max_hops` notices, and wait/rerun chrome switch between English and Simplified Chinese in place while `@handle`s, Agent names, message prose, `ask_user` options, and the unsent `"@architect Check fallback"` draft remain intact.

**Evidence** Record live WebSocket `live_trace` frames (`run_id`, `agent_id`, `attempt`), **Compare runs** four-row JSON (`Architect`, `Router`, `Security Reviewer`, `Perf Reviewer`), zero false `"Architect"` search hit on the non-Architect parallel task, and English / Simplified Chinese UI snapshots.
