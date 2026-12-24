# Native model protocols acceptance

## Shared setup

Run against the service and Worker built for this change in an isolated disposable PostgreSQL schema inside `agentos_test` (`AGENTOS_TEST_DB_URL`), leaving `agentos_dev` and `agentos_uat` untouched.

- Follow `README.md` and `docs/DATABASE.md` to initialize a dedicated disposable schema (`AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path=test_mp_<12hex>"`), supply one valid 32-byte URL-safe base64 Fernet master key (`AGENTOS_CREDENTIAL_KEY`) to the API and two Worker processes (`worker-1`, `worker-2`), and export four synthetic environment variables (`OPENAI_API_KEY=sk-env-leak-openai`, `ANTHROPIC_API_KEY=sk-ant-env-leak-claude`, `GEMINI_API_KEY=AIzaSyEnvLeakGemini0123456789`, `GOOGLE_API_KEY=AIzaSyEnvLeakGoogle0123456789`) in both Worker shells before launch so SDK environment-inheritance isolation is verified directly.
- Prepare two browser sessions in separate profiles: the provisioned administrator (`owner`) and an ordinary non-administrator workspace member (`alice` seeded in the disposable `agentos_test` schema). For API denial checks, capture a valid request in browser developer tools and replay it under `alice`'s session cookie, redacting cookies and secrets from saved evidence. To guarantee deterministic Worker attribution in two-Worker steps (`MP-01` step 4 and `MP-05` step 1), run only `worker-1` for the first submission, confirm completion/cooldown, then start `worker-2` (or stop `worker-1`) for the second submission and verify the claiming Worker via `runs.lease` and `GET /api/observability`.
- Start the deterministic local loopback multi-protocol fixture built in task 4.1:
  `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980`
  The stub routes protocol prefixes matching each SDK's actual request subpath:
  - OpenAI prefixes (`/openai/v1`) serve `POST <prefix>/chat/completions`;
  - Anthropic prefixes (`/anthropic`, `/anthropic-probe`) serve `POST <prefix>/v1/messages`;
  - Gemini prefixes (`/gemini`, `/gemini-probe`) serve `POST <prefix>/v1beta/models/<model>:streamGenerateContent` and `:generateContent`;
  - Redirect prefix (`/gemini-redirect`) responds to `POST /gemini-redirect/v1beta/models/<model>:streamGenerateContent` (and `:generateContent`) with HTTP `302` and `Location: http://127.0.0.1:18980/redirect-sink`, while `/redirect-sink` records any erroneously followed request.
  Control and inspect the stub between sub-steps without restarting services:
  - Arm a one-shot or N-count rule: `curl -sS -X POST http://127.0.0.1:18980/__ctl/fault -H 'content-type: application/json' -d '{"prefix":"/anthropic","count":1,"kind":"http_error","status":422,"body":{"type":"error","error":{"type":"invalid_request_error","message":"thinking.budget_tokens is not supported"}}}'`
  - Inspect recorded requests (count, subpath, query string, headers, parsed JSON body) by prefix: `curl -sS http://127.0.0.1:18980/__ctl/state`
  - Clear armed faults and request counters before an independent sub-step: `curl -sS -X POST http://127.0.0.1:18980/__ctl/reset`
  When live OpenAI, Anthropic, and Gemini credentials are available, repeat the live smoke checks separately and record live receipts apart from controlled stub outputs.

## MP-01 — Manage multi-protocol connections, schema upgrades, and credential isolation

Spec scenarios

- `model-connections` / Configure two services concurrently
- `model-connections` / A member opens the configuration
- `model-connections` / Upgrade an environment-configured workspace
- `model-connections` / Configure native OpenAI, Anthropic, and Gemini connections
- `model-connections` / Use an encrypted credential from a replacement Worker
- `model-connections` / Encryption is unavailable during a save
- `postgresql-storage` / Add protocol column to existing connection revisions without mutating active bindings

**Setup and roles**  Administrator (`owner`), ordinary member (`alice`), `worker-1` and `worker-2` carrying the synthetic `*_API_KEY` environment variables and `AGENTOS_CREDENTIAL_KEY`, plus a pre-upgrade disposable schema seeded before adding `model_connection_revisions.protocol` with: (a) an existing connection `Legacy OpenAI` (`revision = 1`, pointed at `http://127.0.0.1:18980/openai/v1`), (b) historical `model_calls` rows, (c) a waiting task Run `R0` already pinned to `revision = 1` in `run_model_bindings`, and (d) an environment-default model.

1. Run `Store.initialize_schema()` twice against the pre-upgrade schema. Start the API and `worker-1`, inspect `GET /api/models`, publish a new revision on `Legacy OpenAI` switching its `protocol` to `"anthropic"` (`base_url="http://127.0.0.1:18980/anthropic"`), and verify `run_model_bindings` for pre-existing Run `R0` still points to `revision = 1` (`protocol="openai"`). Also run one prompt on an Agent inheriting the environment default.
2. As `owner`, create five connections via `POST /api/model-connections` (supplying `name`, `protocol`, `base_url`, `model`, `context_window: 128000`):
   - `OpenAI Main` (`protocol="openai"`, `base_url="http://127.0.0.1:18980/openai/v1"`, `model="gpt-5.4"`, `api_key="sk-conn-openai"`, `default=true`)
   - `Claude Primary` (`protocol="anthropic"`, `base_url="http://127.0.0.1:18980/anthropic"`, `model="claude-sonnet-4-6"`, `api_key="sk-ant-conn-claude"`)
   - `Gemini Pro` (`protocol="gemini"`, `base_url="http://127.0.0.1:18980/gemini"`, `model="gemini-2.5-pro"`, `api_key="AIzaSyConnGeminiKey0123456789"`)
   - `Keyless Probe` (`protocol="anthropic"`, `base_url="http://127.0.0.1:18980/anthropic-probe"`, `model="claude-sonnet-4-6"`, `api_key="sk-ant-probe-initial"`)
   - `Redirect Probe` (`protocol="gemini"`, `base_url="http://127.0.0.1:18980/gemini-redirect"`, `model="gemini-2.5-pro"`, `api_key="AIzaSyRedirectProbe0123456789"`)
   Confirm all connections appear immediately in the Agent editor without restarting Workers.
3. Rename `Claude Primary` via `PUT /api/model-connections/{claude_id}` sending `name`, `base_url`, `model`, `context_window` while omitting `protocol` and `api_key`; verify `protocol="anthropic"` and `configured=true` persist. Next, arm `/anthropic-probe` to hold Turn 1 on a two-turn `current_time` task so active Run `R1` is pinned to `Keyless Probe`'s initial Anthropic revision, submit `PUT /api/model-connections/{probe_id}` changing `protocol` to `"gemini"` and `base_url` to `"http://127.0.0.1:18980/gemini-probe"` while omitting `api_key`, then release Turn 1 so Run `R1` finishes Turn 2 on `/anthropic-probe`. Submit a fresh follow-up message Run `R2` in that thread, and submit `POST /api/model-connections` with `protocol="bedrock"`.
4. Stop `worker-1` and start `worker-2`. Run one prompt on each of `OpenAI Main`, `Claude Primary`, `Gemini Pro`, keyless `Keyless Probe` (`configured=false`), and `Redirect Probe`. Query `GET http://127.0.0.1:18980/__ctl/state` to inspect inbound headers, subpaths, query strings, and `/redirect-sink` hit count; inspect `model_connections.binding()` keys and `model_connection_revisions.secret` tokens in PostgreSQL.
5. Sign in as `alice`, open Platform → Model connections to verify read-only protocol cards with zero edit controls or secrets, and replay `POST /api/model-connections` and `PUT /api/model-connections/{claude_id}` under `alice`'s session.
6. Start a separate API instance with a malformed `AGENTOS_CREDENTIAL_KEY` and attempt to replace `api_key` on `Claude Primary`. Inspect the error response, logs, and retained database row.

**Expected**  Both `initialize_schema()` runs succeed idempotently; legacy and environment connections resolve `protocol="openai"`, historical usage survives, and pre-upgrade Run `R0` keeps its pinned `revision = 1`. Omitting `protocol` and `api_key` on rename preserves `"anthropic"` and its key. Editing `Keyless Probe`'s `protocol`/`base_url` without `api_key` publishes a new revision with `configured=false` (`secret IS NULL`), while in-flight Run `R1` completes Turn 2 on its pinned Anthropic revision and fresh Run `R2` binds the keyless Gemini revision. `"bedrock"` fails with HTTP 422. `binding()` omits `base_url` and secrets; `worker-2` sends `Authorization: Bearer sk-conn-openai` to `/openai/v1/chat/completions`, `x-api-key: sk-ant-conn-claude` + `anthropic-version` to `/anthropic/v1/messages`, and `x-goog-api-key: AIzaSyConnGeminiKey0123456789` (zero `?key=` query parameter) to `/gemini/v1beta/models/...`; keyless `Keyless Probe` sends zero auth headers and zero `*_env-leak*` environment keys; `/redirect-sink` records `0` requests; `alice` receives HTTP 403 (`access_denied`); and malformed-master-key saves fail safely without overwriting or logging secrets.

**Record**  Schema column/constraint check, `R0`/`R1`/`R2` `run_model_bindings` rows, `/__ctl/state` captured headers/subpaths/query strings, `/redirect-sink` zero-hit count, `alice` 403 responses, and malformed-key error code.

## MP-02 — Retire Agent API compatibility without version drift and localize protocol UI

Spec scenarios

- `agent-configuration` / Save and retrieve Agent default reasoning settings and ignore legacy api_compatibility
- `agent-configuration` / Preserve existing reasoning settings when omitted from an Agent update
- `task-conversations` / Legacy claude api_compatibility versions execute under the bound connection protocol
- `interface-localization` / Switch language while adjusting per-turn reasoning effort
- `interface-localization` / Localize model connection protocol choices without an Agent API compatibility control

**Setup and roles**  Administrator (`owner`), ordinary member (`alice`), and a seeded pre-upgrade Agent `Legacy Claude Bot` at `version = 2` whose `version_reasoning_policy.api_compatibility` is `'claude'` bound to `Claude Primary` (`protocol="anthropic"`).

1. As `owner`, open Platform → Model connections, open the Add Model form, switch `protocol` across `OpenAI-compatible`, `Anthropic`, and `Gemini` with unsaved text entered, and toggle the UI language between English and Simplified Chinese. Open Agent creation, edit, and read-only detail views (as `owner` and `alice`) in both languages to confirm no `api_compatibility` control is rendered.
2. Execute a prompt on `Legacy Claude Bot` (`version = 2`, stored `api_compatibility = 'claude'`). Next, rename `Legacy Claude Bot` via `PUT /api/agents/{legacy_id}` (and again with identical fields, plus once including legacy `"api_compatibility": "claude"`) without changing instructions, tools, reasoning, or connections, and inspect its `version` number in `GET /api/agents`.
3. Create `Polyglot Analyst` bound to `Claude Primary` with `reasoning_enabled=true` and `reasoning_effort="low"` (sending legacy `"api_compatibility": "claude"` in the request body), update it to `reasoning_effort="high"`, and then submit a partial `PUT /api/agents/{id}` changing only `instructions` while omitting `reasoning_enabled` and `reasoning_effort`. Inspect `GET /api/agents` as `owner` and `alice`, and replay `POST /api/agents` and `PUT /api/agents/{id}` as `alice`.
4. Open a thread on `Polyglot Analyst`, change the composer's per-turn `reasoning_effort` selector to `low`, enter an unsent Simplified Chinese draft, and switch the interface language to English and back to Simplified Chinese.

**Expected**  Model Connection protocol options and hints translate in place without losing unsaved edits, and no `api_compatibility` selector or JSON response key appears anywhere. `Legacy Claude Bot` executes normally over `Claude Primary`'s Anthropic protocol without `claude_api_not_supported`, and rename-only or unchanged saves on the historical `'claude'` row keep `version = 2` without incrementing to `3`. `Polyglot Analyst` ignores legacy `api_compatibility` inputs, preserves `reasoning_enabled=true` and `reasoning_effort="high"` when omitted on partial update, rejects `alice` mutations with HTTP 403 (`access_denied`), and preserves the composer's `low` override and unsent draft across language switches.

**Record**  English and Simplified Chinese UI checks, `Legacy Claude Bot` completed Run ID and preserved `version = 2` check, `GET /api/agents` payload keys, and `alice` 403 status.

## MP-03 — Verify reasoning bounds, isolated replay, structured fallbacks, and NULL-safe usage

Spec scenarios

- `task-conversations` / Inspect a thread that used two models
- `task-conversations` / Normalize token and cache usage across OpenAI, Anthropic, and Gemini receipts
- `task-conversations` / Per-turn reasoning effort maps across OpenAI, Anthropic, and Gemini connections
- `task-conversations` / Preserve signed thinking and thought blocks across multi-turn tool calls
- `task-conversations` / Provider rejecting reasoning parameters falls back cleanly
- `task-conversations` / Execute structured routing, compaction, subagents, and rubric grading across protocols

**Setup and roles**  Administrator (`owner`) configuring priced connections `OpenAI Main` (`input_rate=2.0`, `cached_rate=0.5`, `output_rate=8.0`), `Claude Primary` (`input_rate=3.0`, `cached_rate=0.3`, `output_rate=15.0`), `Claude TightWindow` (`protocol="anthropic"`, `context_window` sized so estimated prompt leaves `500` remaining tokens), `Claude ExhaustedWindow` (`protocol="anthropic"`, `context_window=128` smaller than the prompt), `Gemini 2.5` (`protocol="gemini"`, `model="gemini-2.5-pro"`, `input_rate=1.25`, `cached_rate=0.3125`, `output_rate=10.0`), and `Gemini 3.1` (`protocol="gemini"`, `model="gemini-3.1-pro-preview"`), with `current_time`, `collaboration`, and `compact_conversation` enabled.

1. Reset `/__ctl/reset` and run single-turn prompts with `reasoning_enabled=false` and with `reasoning_enabled=true` across `low`, `medium`, `high`, and `max` overrides on `OpenAI Main`, `Claude Primary`, `Claude TightWindow` (`500` remaining tokens), `Claude ExhaustedWindow` (`<=0` remaining tokens), `Gemini 2.5`, and `Gemini 3.1`. Inspect `/__ctl/state` raw JSON bodies and confirm zero Python warnings.
2. Execute a two-turn task calling `current_time` for `UTC` and `Asia/Shanghai` in parallel on Turn 1 on `Claude Primary` (returning list blocks `[thinking(signature="sig-a"), redacted_thinking(data="enc-b"), text("Checking clocks"), tool_use(id="c1"), tool_use(id="c2")]`) and on `Gemini 3.1` (returning list blocks `[thinking("Planning"), text("Checking clocks")]` plus two parallel function calls with `thought_signature`). Inspect Turn 2 outgoing payloads on the same protocol, inspect `AIMessage.content` / published reply text, and repeat Turn 2 once with a forced `503` failover from `Claude Primary` to `Gemini 2.5`.
3. Verify `NULL`-safe raw usage metering across streaming SSE and non-streaming `application/json` responses:
   - `Claude Primary` returning `message_start` `{"input_tokens": 400, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 1000, "output_tokens": 0}` and `message_delta` `{"output_tokens": 300}`;
   - `Gemini 2.5` Turn A streaming two cumulative `usageMetadata` chunks ending at `{"promptTokenCount": 1200, "cachedContentTokenCount": 800, "candidatesTokenCount": 150, "thoughtsTokenCount": 250}`, Turn B reporting explicit `"cachedContentTokenCount": 0` and `"candidatesTokenCount": 0`, Turn C omitting `cachedContentTokenCount` while reporting `candidatesTokenCount: 100`, Turn D (a tool-only turn) reporting only `{"promptTokenCount": 500}` with both `candidatesTokenCount` and `thoughtsTokenCount` omitted, plus one pre-usage HTTP `503` retry;
   - Rebind the thread's Agent from `Claude Primary` to `Gemini 2.5`, send a follow-up turn in the same thread, and inspect per-model and total `Usage` (`priced_calls`, `estimated_usd`, `partial`, `cache_partial`) via `GET /api/usage` and `GET /api/threads/{thread}`.
4. Arm `/__ctl/fault` on `Gemini 2.5` (and separately on `Claude Primary` with fallback `Gemini 3.1`) to return HTTP `422` naming `thinkingConfig` / `thinking.budget_tokens` as unsupported on first attempt; verify the immediate retry payload completely omits `thinkingConfig` / `thinking`, then force `503` failover to `Gemini 3.1` and verify `Gemini 3.1` still sends `thinkingConfig`. Next, arm an unrelated HTTP `400` (`"invalid tool schema"`) and confirm immediate `content_rejection` with zero strip retry.
5. Set the workspace default sequentially to `OpenAI Main`, `Claude Primary`, and `Gemini 2.5` and verify:
   - Unassigned Router assignment (`method="function_calling"`): test both a valid candidate selection and an armed invalid candidate ID (`"nonexistent-agent"`), checking the failed `chat` span's `invalid_router_choice` error code, the Run's external `model_failed` status, unbound `pending_routes`, and rerun availability;
   - Multi-Agent `stage_plan`: submit a prompt addressing two peer Agents with `/__ctl/fault` returning a malformed stage plan, and inspect `task_work_items` stage indices and `fallback_reason`;
   - `task` (`general-purpose`) subagent delegation, `compact_conversation` plus automatic summarization, `/verify Cite both UTC and Asia/Shanghai times` rubric grading (confirming `Claude Primary`'s grader request omits `thinking` alongside forced `ToolStrategy`), and a malformed/unauthorized tool call rejected by `parse_calls`.

**Expected**  When `reasoning_enabled=false` (or on Router/compaction or post-422 strip), `reasoning_effort`, `thinking`, and `thinkingConfig` are completely absent from the raw wire JSON (`include_thoughts` is unset, not `false`). `Claude TightWindow` sets `max_tokens=500` and omits `thinking`; `Claude ExhaustedWindow` stops pre-dispatch with `0` upstream requests; `Gemini 2.5` sends only `thinking_budget` and `Gemini 3.1` sends only `thinking_level`. List-valued responses keep visible string text in `AIMessage.content`, preserve parallel tool call order, replay same-protocol signatures, and strip foreign replay artifacts on cross-protocol failover. `GET /api/usage` and `GET /api/threads/{thread}` bill Anthropic at `input=1600, output=300` (`$0.0066`) and Gemini Turn A at `input=1200, output=400` (`$0.00475`), distinguish explicit `0` (`cache_partial=false`, `partial=false`) from omitted cache (`cached_input=None`, `cache_partial=true`) and omitted Gemini output on Turn D (`output=None`, `partial=true`, excluded from `priced_calls`), and charge zero extra `model_calls` on pre-usage retries. Invalid Router choices record `invalid_router_choice` on the Router `chat` span and terminate the Run with external `model_failed` while preserving unbound `pending_routes` for retry, malformed `stage_plan` outputs queue both peers together in a single parallel Stage 0 (`invalid_stage_plan_fallback`), Anthropic `/verify` grading omits `thinking` cleanly, and invalid tool calls are rejected.

**Record**  Raw wire JSON checks for disabled/stripped/tight-window/exhausted-window turns, Turn 2 same-protocol vs cross-protocol payloads, `GET /api/usage` and `GET /api/threads/{thread}` usage JSON across Turns A–D, Router `invalid_router_choice` `pending_routes` state, and parallel Stage 0 `task_work_items` rows.

## MP-04 — Deliver native image and PDF blocks across protocols, scans, and fallbacks

Spec scenarios

- `model-connections` / Enable image input without enabling PDF
- `model-connections` / Choose upload permissions in Model connections
- `model-connections` / Try the original PDF before local extraction
- `model-connections` / Avoid incompatible media dispatch
- `model-connections` / Choose the representation for the actual target

**Setup and roles**  Administrator (`owner`) and ordinary member (`alice`), one PNG image showing `GREEN-17`, one two-page searchable PDF showing `BLUE-29`, and one single-page zero-text scanned PDF (`scan.pdf`).

1. Create a fresh `gemini` connection without modifying media controls and verify `input_media` is `[]` (image unchecked, PDF Disabled) and blocks media submissions. Submit `["pdf", "pdf_text"]` (expect HTTP 422), then save `["image"]`, pause an active waiting thread on that revision, update the connection to `["image", "pdf"]`, and confirm the waiting run retains image-only permissions until the next accepted message while `alice` inspects media flags read-only.
2. Configure `OpenAI Main`, `Claude Primary`, and `Gemini Pro` each with `input_media=["image", "pdf"]`, and configure `Gemini ExtractOnly` with `input_media=["pdf_text"]`. Have Agents on the three native connections read `GREEN-17.png`, `BLUE-29.pdf`, and `scan.pdf` via `read_file`, and have `Gemini ExtractOnly` read `BLUE-29.pdf` and `scan.pdf`. Inspect `/__ctl/state` wire blocks.
3. Configure an Agent with primary `Claude Primary` (`anthropic`, `["image", "pdf"]`) and fallback `Gemini ExtractOnly` (`gemini`, `["image", "pdf_text"]`, first with `context_window=128000` and then on `Gemini SmallCtx` with `context_window=512`). Arm `Claude Primary` to fail pre-output with fast HTTP `503` across `3` attempts on a turn reading `GREEN-17.png` and `BLUE-29.pdf` (when fallback is `Gemini ExtractOnly`), and repeat when fallback has `["image"]` only (PDF Disabled) or `Gemini SmallCtx` (`context_window=512`).
4. Arm `Claude Primary` (`["image", "pdf"]`) to return HTTP `415` / `400` rejecting native PDF `document` input on `BLUE-29.pdf` and separately on zero-text `scan.pdf`, and inspect the single disclosed text-only recovery turn.

**Expected**  Media flags stay revision-pinned and read-only to `alice`. `Send original PDF` dispatches complete native binaries (`file` on OpenAI, base64 `document` on Anthropic, `inline_data` media on Gemini) on the first request—even for zero-text `scan.pdf`—with zero extracted duplicate, while `Extract text only` never sends PDF bytes and reports an explicit no-text limitation on `scan.pdf`. Cross-protocol failover re-verifies target `context_window` and `RunBudget`, re-encodes the PNG for Gemini, and downgrades the PDF to bounded local text with one receipt per read; an incompatible fallback (`["image"]` only) or undersized `Gemini SmallCtx` (`media_context_limit`) dispatches zero partial requests and reports an actionable error. Native rejection triggers at most one disclosed text-only recovery (delivering extracted text for `BLUE-29.pdf` and a no-text limitation for `scan.pdf`) without resending raw PDF bytes.

**Record**  Revision `input_media` checks, captured wire blocks for PNG/searchable-PDF/scanned-PDF across protocols, cross-protocol fallback payload and budget/context rejection codes, and one-shot native-rejection recovery receipts.

## MP-05 — Verify single-request retries, 30s retry window, quota skips, and stream stops

Spec scenarios

- `model-connections` / Sibling Workers skip a quota-exhausted connection and use fallback
- `model-connections` / Fail fast when quota is exhausted without a fallback connection
- `model-connections` / Retry transient overloads and stream timeouts before cross-protocol fallback

**Setup and roles**  `worker-1` and `worker-2`, cross-protocol fallback `OpenAI Backup` (`protocol="openai"`, `input_rate=1.0`, `output_rate=2.0`), and **six separate primary connections** on distinct stub prefixes so `>=300s` cooldowns never mask retry counts: `Claude QuotaA` (`anthropic`), `Gemini QuotaB` (`gemini`), `Claude OverloadC` (`anthropic`), `Gemini TimeoutD` (`gemini`), `Gemini RetryAfterE` (`gemini`), and `Gemini SoloF` (`gemini`, no fallback).

1. With only `worker-1` running, arm `Claude QuotaA` with HTTP `429` Anthropic credit exhaustion (`"Your credit balance is too low"`) and submit Task 1 (fallback `OpenAI Backup`). Stop `worker-1`, start `worker-2`, and submit Task 2. Repeat the same `worker-1` → `worker-2` sequence on `Gemini QuotaB` armed with HTTP `429` `RESOURCE_EXHAUSTED` billing/daily quota exhaustion.
2. Submit a task on `Gemini SoloF` (no `fallback_model_connection`) armed with billing-quota `429`, then submit a second task on `worker-2` while `Gemini SoloF`'s cooldown is active (and test an Agent whose primary and fallback are both cooled down).
3. Reset `/__ctl/reset` and test the three pre-output retry cases against `OpenAI Backup`:
   - On `Claude OverloadC`, arm fast HTTP `529` (`overloaded_error`) for `3` requests and run a task; also test short-window per-minute `429` (`Retry-After: 1`) failing twice then succeeding on attempt 3;
   - On `Gemini TimeoutD`, arm a `61s` silent first-byte delay (exceeding default `STREAM_FIRST_SECONDS = 60.0` under `RETRY_SECONDS = 30.0`) and run a task;
   - On `Gemini RetryAfterE`, arm a short-window per-minute `429` with header `Retry-After: 45` (`>= RETRY_SECONDS`) and run a task.
   Compare `/__ctl/state` HTTP request counts against `run_model_requests` and `model_cooldowns` for each connection.
4. Reset `/__ctl/reset` and on `Claude OverloadC` and `Gemini TimeoutD` (with `OpenAI Backup` configured), arm one post-output inter-token whitespace stall (`model_stream_stalled` after emitting `"Hello"`), one mid-stream SSE `error` / disconnect after partial text (`model_stream_interrupted`), one `max_tokens` / `MAX_TOKENS` output truncation, and one `refusal` / `SAFETY` block. Inspect primary and fallback HTTP call counts and terminal error codes.

**Expected**  SDK internal retries remain disabled (`1` HTTP request per AgentOS attempt). `Claude QuotaA` and `Gemini QuotaB` record `1` primary request on `worker-1`, open shared `model_cooldowns` rows, and make `0` primary requests on `worker-2` (`model_cooldown` → `model_fallback` to `OpenAI Backup`). `Gemini SoloF` (and dual-cooled pairs) fail immediately with `model_quota_*` and `0` retries. Fast `529` makes `3` primary requests on `Claude OverloadC`, consecutive full 60-second TTFT timeouts make `2` primary requests on `Gemini TimeoutD` before the 30-second retry window expires, and `Retry-After: 45` makes `1` primary request on `Gemini RetryAfterE`—all writing `0` `model_cooldowns` rows and failing over cleanly to `OpenAI Backup`. Post-output `model_stream_stalled` / `model_stream_interrupted`, `model_output_truncated`, and `model_content_rejected` make `1` primary request and `0` fallback requests.

**Record**  `/__ctl/state` HTTP counts vs `run_model_requests` per prefix (`1`/`0` on QuotaA/B, `3` on OverloadC, `2` on TimeoutD, `1` on RetryAfterE, `1`/`0` on post-output stops), `model_cooldowns` rows, `runs.lease` Worker attribution, and terminal reason codes.

## MP-06 — Verify multi-protocol OTel traces, gateway JSON streams, and CJK-adjacent key redaction

Spec scenarios

- `observability` / Inspect a multi-turn run with reasoning, parallel subagents, framework tools, and rubric grading
- `observability` / Scrub split streaming credentials and isolate superseded Worker lease attempts

**Setup and roles**  Administrator (`owner`), two Workers (`worker-a`, `worker-b`), `AGENTOS_OTEL_LOG_DIR` enabled with small rotation bounds, and controlled `anthropic` and `gemini` endpoints on `/__ctl/fault`.

1. Submit a task with `/verify Cite both subagent findings` on `Claude Primary` (`anthropic`, `reasoning_enabled=true`) and repeat on `Gemini Pro` (`gemini`, `reasoning_enabled=true`—testing both SSE streaming and a gateway returning non-streaming `application/json` when `stream=True`) where the main Agent streams thinking/thought deltas, dispatches two parallel `general-purpose` subagents via `task`, runs an MCP read tool and a virtual-filesystem `grep` returning `"No matches found"`, and completes `/verify` grading. Inspect `GET /api/threads/{thread}/traces` and live WebSocket frames.
2. Stream responses on `anthropic` and `gemini` where each of the seven synthetic credentials—compound `Authorization: Bearer SAMPLEONLY123`, compound `Cookie: a=EXAMPLEA; b=EXAMPLEB`, compound `Set-Cookie: sid=SEC123; Path=/; Secure; HttpOnly`, single-token `x-api-key: secret_ant_val`, single-token `x-goog-api-key: secret_goog_val`, standalone `sk-ant-api03-TESTSECRET1234567890`, and standalone `AIzaSyTESTGOOGLEKEY123456789012345`—is placed immediately between leading Simplified Chinese character `U+524D` and trailing `U+540E` with no surrounding ASCII whitespace or quotes, exercising all five delivery patterns: (a) full unsplit string, (b) chunk boundaries split directly before/after spaces and semicolons, (c) 1-byte/UTF-8 chunk splits, (d) holdback buffer overflow (`> MAX_HOLDBACK_CHARS`), and (e) mid-credential stream `abort()`.
3. Expire `worker-a`'s lease mid-Turn-1 on `Gemini Pro` while holding buffered live frames, let `worker-b` reclaim and complete the Run as Attempt 2 while `worker-a` emits late frames and a late DB write, and inspect WebSocket frames, `GET /api/threads/{thread}/traces`, `trace_spans`, `trace_payloads`, and `<dir>/traces.jsonl` + `<dir>/logs.jsonl`.

**Expected**  Both `anthropic` and `gemini` (SSE and `application/json` gateway responses) produce one canonical W3C `trace_id` tree with `gen_ai.system` set to `"anthropic"` or `"gemini"`, accurate `first_data_ms` / `first_reasoning_ms` / `first_content_ms` timings, normalized token/cache counts, redacted reasoning text, protocol-neutral `input_delta` (with zero raw signatures or `redacted_thinking` ciphertext), and `empty_result: true` on `grep`. In every reassembled live stream, completed trace payload, overflowed holdback flush, aborted stream flush, and OTLP JSONL record across all seven credential forms and five delivery patterns, zero secret substrings (`SAMPLEONLY123`, `EXAMPLEA`, `EXAMPLEB`, `SEC123`, `secret_ant_val`, `secret_goog_val`, `sk-ant-*`, `AIza*`) appear **and both the leading (`U+524D`) and trailing (`U+540E`) adjacent Simplified Chinese characters plus `*_tokens` integers are preserved intact (`U+524D` + `[REDACTED]` + `U+540E`, or `U+524D` + `[REDACTED]` on mid-secret abort)**, while Attempt 1 frames/writes are isolated as `superseded`.

**Record**  Trace tree summaries for `anthropic` and `gemini` (SSE and JSON), `gen_ai.system` and timing attributes, exact before/after CJK character preservation assertions and zero-match secret scans across DB and OTLP JSONL files, and Attempt 2 canonical status after takeover.
