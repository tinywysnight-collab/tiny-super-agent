# Manual End-to-End Test Cases — `add-tool-approval-plan-mode-and-fast-streaming`

## Shared Prerequisites

- Start PostgreSQL 16+ with an isolated disposable QA schema in `agentos_test` (`http://127.0.0.1:5194`) alongside `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980` and `uv run python tests/mcp_fixture.py --port 5190`.
- Sign in as `owner`.

---

## Case `SHP-01`: `60ms` Streaming Cadence, Notify-Invalidated Auth Cache, and Live Tool Activity Pills

- **Spec scenario**: `task-conversations` -> *Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel*; `observability` -> *Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover*
- **Prerequisites & roles**: Signed-in `owner` viewing `#thread/<id>` while a multi-chunk streaming model invokes `read_file` and `current_time` before streaming answer tokens.
- **Concrete inputs**:
  - Prompt: `Check current_time in Asia/Shanghai and summarize.`
- **Numbered actions**:
  1. Submit the prompt and observe `#live-chat-stream` during the tool-execution phase before prose arrives, then during prose streaming.
  2. In a second session, stream chunks continuously while logging out that session (`POST /api/logout`) mid-stream.
- **Observable expected results**:
  - `#live-chat-stream` immediately displays live tool activity pills (`current_time · Asia/Shanghai`) during tool execution and smooth `60ms`-throttled Markdown deltas during prose generation, clearing cleanly as soon as the persisted reply commits.
  - Positive live-frame permission checks reuse the `2.0s` cache during streaming, and logging out immediately invalidates the cache via `rev_channel` `pg_notify` and closes the WebSocket with code `1008`.
- **Evidence to record**: Browser DevTools WebSocket frame timestamps (`~60ms` cadence) and `1008` close code upon logout.

---

## Case `SHP-02`: Per-Version `approval_policy` Configuration (`none`, `external_writes`, `sandbox_and_writes`)

- **Spec scenario**: `agent-configuration` -> *Gate external writes or sandbox mutations by Agent version policy*
- **Prerequisites & roles**: Administrator `owner` on `#new` / `#edit/<agent_id>`, ordinary member `teammate` viewing `#agent/<agent_id>`.
- **Concrete inputs**:
  - Create `Safe Deployer` with `approval_policy = "external_writes"`, then update to `"sandbox_and_writes"`.
- **Numbered actions**:
  1. Open `#new`, inspect the default **Tool approval policy** (`No extra approval (default)`), select **External & MCP write tools**, and save.
  2. Inspect `GET /api/agents` and `#agent/<id>` as `teammate`, then edit `Safe Deployer` to **Sandbox, file & external writes** while an existing thread is parked on v1.
- **Observable expected results**:
  - New Agents default to `approval_policy: "none"`; saving a new policy creates a new immutable Agent version while prior parked threads retain their original version's policy.
- **Evidence to record**: `GET /api/agents` JSON (`approval_policy` values across v1 and v2).

---

## Case `SHP-03`: Batched Tool Approval Review Card (`Approve`, Locked-Tool `Edit JSON`, and `Reject`)

- **Spec scenario**: `task-conversations` -> *Approve, edit arguments, and reject gated tool calls in one batch*
- **Prerequisites & roles**: `Safe Deployer` configured with `approval_policy="sandbox_and_writes"` and `files_write`.
- **Concrete inputs**:
  - Turn proposes two calls: `write_file({"file_path": "/draft.md", "content": "v1"})` and `delete({"file_path": "/keep.md"})`.
- **Numbered actions**:
  1. Submit the prompt and confirm the thread transitions to `waiting` with zero files mutated and an inline **Tool approval required** review card listing both calls.
  2. Select **Edit arguments** on `write_file`, update `"content"` to `"v2-approved"`, select **Reject** on `delete` with note `"Keep /keep.md"`, and click **Submit review**.
  3. Attempt to replay the same `question_id` or send malformed non-object JSON to `POST /api/threads/{thread}/tool-approval`.
- **Observable expected results**:
  - Worker slot was released while `waiting`; on submission, `write_file` executes once with `"v2-approved"`, `delete` is skipped with a rejection `ToolMessage` (`0` delete executions), malformed JSON returns HTTP 422, and stale replays return HTTP 409.
- **Evidence to record**: `tool_calls` receipts showing `content: "v2-approved"` on `write_file` and absence of `delete` receipt.

---

## Case `SHP-04`: Read-Only `Plan` Mode Barrier and One-Click **Approve & Execute Plan** Continuation

- **Spec scenario**: `task-conversations` -> *Inspect repository context in Plan mode and approve execution in Act mode*
- **Prerequisites & roles**: General Agent with all 5 capability groups enabled.
- **Concrete inputs**:
  - Composer mode switched to `Plan`; prompt: `Inspect context_info and prepare a 3-step rollout plan for /shared/rollout.md.`
- **Numbered actions**:
  1. Switch `#turn-execution-mode` in the composer from `Act` to `Plan` and submit the prompt.
  2. Verify offered tools on the `Plan` Run's `model_request` event and inspect the completed plan message in `#thread/<id>`.
  3. Click **Approve & Execute Plan** below the completed plan message.
- **Observable expected results**:
  - During the `Plan` Run, `write_file`, `edit_file`, `delete`, `apply_patch`, `execute`, `generate_image`, and mutating MCP tools are absent from offered tools and blocked at dispatch (`read_only` tools + `write_todos` + `ask_user` remain usable).
  - Clicking **Approve & Execute Plan** switches composer mode back to `Act` and submits an `execution_mode="act"` continuation Run on the same thread checkpoint, writing `/shared/rollout.md` cleanly.
- **Evidence to record**: `run_events` `model_request.tools` comparison between the `plan` Run and the `act` Run.

---

## Case `SHP-05`: Bilingual (`en` / `zh-CN`) In-Place Switching Across Approval Cards and `Plan / Act`

- **Spec scenario**: `interface-localization` -> *Switch language while adjusting per-turn reasoning effort*
- **Prerequisites & roles**: Thread with a pending `kind="tool_approval"` card (with edited JSON in progress), composer set to `Plan` mode, `reasoning_effort="low"`, and an unsent composer draft.
- **Concrete inputs**:
  - Edited JSON draft `{"file_path": "/notes.md", "content": "你好"}` and composer draft `Check step 2`.
- **Numbered actions**:
  1. Switch account language from English to Simplified Chinese (`简体中文`) and back to English from the account menu without reloading.
- **Observable expected results**:
  - All `Plan / Act`, reasoning, live tool pill, and tool-approval labels (`批准` / `修改参数` / `拒绝` / `提交审批` / `批准并执行计划`) translate immediately in place while preserving the `Plan` selection, `low` reasoning effort, in-progress JSON argument edits, and unsent composer draft.
- **Evidence to record**: Before/after UI screenshots or DOM text assertions in both locales.
