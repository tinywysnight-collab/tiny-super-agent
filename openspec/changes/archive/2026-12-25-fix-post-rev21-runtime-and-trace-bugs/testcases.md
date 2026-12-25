# Manual End-to-End Test Cases: `fix-post-rev21-runtime-and-trace-bugs`

Run all cases against an isolated disposable PostgreSQL schema in `agentos_test` (or a dedicated test deployment) with the API (`src/agentos/main.py serve`) and Worker (`src/agentos/main.py worker`) started from the repository root. Never point synthetic provider relays or destructive checks at `agentos_dev` or `agentos_uat`.

---

## `P21-01`: Tool Approval Guard on Plain Messages and Plan Mode Preservation Across `ask_user`

- **Spec scenarios**:
  - `task-conversations`: *Approve, edit arguments, and reject gated tool calls in one batch*
  - `task-conversations`: *Inspect repository context in Plan mode and approve execution in Act mode*
- **Prerequisites and roles**:
  - Authenticated workspace `owner` (`admin=true`).
  - Agent `@ops` enabled for `files_read`, `files_write`, `conversation` (`ask_user`, `write_todos`), and `approval_policy="sandbox_and_writes"`.
- **Concrete inputs**:
  - Task A (`Act` mode): `"Write hello.txt with approved content"` (model proposes `write_file(file_path="/hello.txt", content="draft")`).
  - Plain message attempt on Task A: `POST /api/threads/{thread_a}/messages` with `{"text": "approve", "question_id": "<pending_tool_approval_qid>", "request_id": "req-plain-1"}`.
  - Task B (`Plan` mode from `#agents/<ops_id>`): `"Plan the config rollout"` (Turn 1 calls `ask_user("Target staging or prod?")`; user replies `"Staging"` via the inline question box).
- **Numbered actions**:
  1. Submit Task A in `Act` mode and wait for the thread to reach `waiting` with the inline tool approval card.
  2. Call `POST /api/threads/{thread_a}/messages` using the pending `question_id` and text `"approve"`.
  3. Approve the pending call properly through the inline tool approval card (`POST /api/threads/{thread_a}/tool-approval` with `decision="approve"`).
  4. Open `#agents/<ops_id>`, switch `#turn-execution-mode` to `Plan (read-only)`, and submit Task B.
  5. Verify `#agents/<ops_id>` resets to `Act` for subsequent tasks, then answer `"Staging"` to the pending `ask_user` prompt in `#thread/{thread_b}`.
  6. After the read-only plan reply finishes, click **Approve & Execute Plan**.
- **Expected results**:
  - Step 2 returns HTTP 409 (`tool_approval_required`); the `tool_approval` checkpoint remains pending andStep 3 succeeds cleanly without crashing the Worker.
  - Step 5 resumes Task B in `execution_mode="plan"` (keep mutating tools blocked until Step 6), `#agents/<ops_id>` is no longer stuck in `Plan`, and Step 6 switches to `execution_mode="act"` and executes the approved write.
- **Evidence to record**:
  - HTTP 409 JSON body (`{"error": "tool_approval_required"}`), `runs.execution_mode` rows for Task B (`plan`, `plan`, `act`), and completed `write_file` receipt only on the final `act` run.

---

## `P21-02`: Plan-Mode Deferred MCP Exclusion and Multi-Agent `stage_plan` Non-Cancellation

- **Spec scenarios**:
  - `agent-context`: *Discover a deferred operation and a skill*
  - `task-conversations`: *Inspect repository context in Plan mode and approve execution in Act mode*
- **Prerequisites and roles**:
  - Agent `@architect` bound to `>= 8` MCP operations (including `read_only=true` `list_items` and `read_only=false` `delete_item`) plus `collaboration` (`mention_agent`), alongside peer `@reviewer`.
- **Concrete inputs**:
  - Multi-Agent `Plan` submission: `"@architect @reviewer Draft a safe cleanup plan"`.
  - `@architect` reads `/mcp-tools/main/delete-item/SKILL.md` (if attempted) and `/mcp-tools/main/list-items/SKILL.md`.
- **Numbered actions**:
  1. Submit the multi-Agent prompt with `execution_mode="plan"` where the `stage_plan` Router outputs a subset stage `[["architect"]]`.
  2. Inspect `task_work_items` and outgoing LLM tool schemas during `@architect`'s `Plan` turns.
- **Expected results**:
  - Because `mention_agent` is disabled in `Plan` mode, `stage_plan` does not cancel `@reviewer` as `delegated_to_lead` (falling back to scheduling all mentioned targets so `@reviewer` participates).
  - `OperationDiscovery` discloses `list_items` when read, while withholding mutating `delete_item` from `tools` / `tool_addition` throughout `execution_mode="plan"`.
- **Evidence to record**:
  - `task_work_items.status` and `execution_mode='plan'` for both `@architect` and `@reviewer`, plus trace/wire tool list confirming `delete_item` is never disclosed in `Plan` mode.

---

## `P21-03`: Two-Cycle Compaction Integrity, Anthropic Inline Disclosure with Media, and Turn-0 `DM-8` Skill Hint

- **Spec scenarios**:
  - `agent-context`: *Compact eligible context and keep working*
  - `agent-context`: *Discover a deferred operation and a skill*
  - `task-conversations`: *Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn*
- **Prerequisites and roles**:
  - Active `kind="decision"` default connection (`gemini-decision-2`), an Anthropic chat connection (`input_media=["image"]`), and Agent `@pa` bound to skill `pptx`, `>= 8` MCP operations, `compact_conversation`, `web_search` (`read_only=true`), and `files_write`.
- **Concrete inputs**:
  - Brand-new thread prompt: `"Create a sample presentation deck"` (`noul("skill_0") = 0.92`).
  - Turn reading both an uploaded PNG image attachment and `/mcp-tools/main/<read_op>/SKILL.md` on Anthropic.
  - Multi-turn session calling `web_search` and `write_file`, compacting once via `compact_conversation`, then generating a `5,000`-character `ToolMessage` at 65% context utilization.
- **Numbered actions**:
  1. Create a new task for `@pa` and inspect Turn 0's `trace_payloads.input_delta`.
  2. On the Anthropic connection, read an image attachment and a deferred MCP `SKILL.md` in the same turn and inspect the outgoing Anthropic request payload.
  3. Execute `web_search`, `write_file`, and `compact_conversation`, inspect `[Preserved Working State]`, then run two post-summary turns with a `5,000`-char `ToolMessage` inside the protected tail and another aged `5,000`-char `ToolMessage` outside the tail.
- **Expected results**:
  - Step 1 includes `[Matched workspace skill(s): '/skills/main/pptx/SKILL.md'...]` on Turn 0 (`checkpoint_ref` unset) without mutating `system_prompt`.
  - Step 2 preserves `SystemMessage(tool_addition)` after the hydrated image `HumanMessage` block and includes `betas: ["inline-tools-2026-09-15"]`.
  - Step 3 lists only mutating operations (excluding `web_search`) under `Completed mutating operations`, never offloads current-turn protected-tail tool outputs when `cutoff >= len(messages)`, and preserves all post-summary messages during Stage-1 offloading after an earlier compaction.
- **Evidence to record**:
  - Turn-0 `input_delta` tail text, Anthropic wire message sequence + beta header receipt, and post-compaction message count + summary header text.

---

## `P21-04`: Live-Auth Cache Attempt/TTL/Channel-Map Fencing, Diagnostic Scrubbing, and Trace UI Badges

- **Spec scenarios**:
  - `observability`: *Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover*
  - `observability`: *Inspect upstream HTTP rejection, capability downgrade, and failed-turn shortcut*
  - `observability`: *Scrub credentials, query parameters, echoed payloads, and gateway hosts across live retries and 30-day pruning*
- **Prerequisites and roles**:
  - Workspace configured with default `./channel-map.yaml` (`AGENTOS_CHANNEL_MAP` unset) and a model connection pointing to `https://gw.corp.example:8443/v1`.
- **Concrete inputs**:
  - Upstream HTTP 503 error body: `{"error": {"message": "dial tcp gw.corp.example:8443/v1/chat?api_token=secret999", "request_body": "{\"messages\":[{\"role\":\"user\",\"content\":\"TOP_SECRET_PROMPT\"}]}"}}`.
  - Out-of-order `attempt_reset` notifications: `(attempt=2, lease="L2")` followed by delayed `(attempt=1, lease="L1")`.
- **Numbered actions**:
  1. Deliver a live trace frame on a GitHub channel thread to an authorized member, remove that member from `./channel-map.yaml`, and emit a second frame within 200ms.
  2. Emit frames for `(attempt=2, lease="L2")`, inject a delayed `attempt_reset` from `(attempt=1, lease="L1")`, and verify queued `L2` frames survive.
  3. Trigger the simulated upstream HTTP 503 error, click **View error in trace** (`[data-open-failed-trace]`) in `#messages`, and inspect the waterfall badge and `error_detail` JSON in `#turn-trace-inspector`.
- **Expected results**:
  - Step 1 immediately invalidates the `2.0s` live-auth cache when `./channel-map.yaml` changes (and caps cache TTL at remaining session/lease lifetime).
  - Step 2 ignores the stale `attempt=1` reset and retains `attempt=2` live frames.
  - Step 3 jumps to the failed leaf `chat` span (not `invoke_agent`), renders a single `"HTTP 503"` badge (no `"HTTP 503 · HTTP 503"` duplication), scrubs `[endpoint]/v1/chat?[REDACTED]` without `secret999`, and replaces the string-valued `request_body` with `"[omitted]"` without `TOP_SECRET_PROMPT`.
- **Evidence to record**:
  - WebSocket frame delivery count after `./channel-map.yaml` edit, `#turn-trace-inspector` active `<details open>` span operation and `.obs-trace-error` badge text, and `GET /api/threads/{thread}/traces` `error_detail` JSON.
