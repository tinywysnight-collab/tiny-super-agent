# Design: Native OpenAI, Anthropic, and Gemini Model Protocols

## Context

See [the proposal](proposal.md). `src/agentos/deep_model.py` currently builds `ScopeModel` strictly around `AgentOSChatOpenAI(ChatOpenAI)`, coupling pre-call token/delta history (`convert_to_openai_messages` at line 1862), post-call message reconstruction (`content_str = ai_out.content if isinstance(ai_out.content, str) else ""` at lines 2121 and 2353), Router structured output (`assert isinstance(req.model, AgentOSChatOpenAI)` at line 2387), `/verify` `ToolStrategy` forced `tool_choice="required"` (line 1896), transport error catching (`_MODEL_TRANSPORT_ERRORS` at line 80), capability downgrade matching (`_is_capability_downgrade_candidate` at line 1220), usage extraction (`src/agentos/model_stream.py`), and HTTP error classification (`src/agentos/model_recovery.py`) to OpenAI Chat Completions.

Offline verification against the locked packages installed by `deepagents>=0.7.46` (`langchain-anthropic 1.9.0` and `langchain-google-genai 4.6.0` with `google-genai 3.8.0`) established seven concrete integration invariants addressed in this design:
1. Both `ChatAnthropic` and `ChatGoogleGenerativeAI` read `ANTHROPIC_API_KEY` and `GOOGLE_API_KEY`/`GEMINI_API_KEY` from `os.environ` when an explicit key argument is omitted or empty.
2. `ChatAnthropic` defaults to `max_retries=2` and `ChatGoogleGenerativeAI` defaults to `max_retries=6` (`HttpRetryOptions(attempts=6)`), whereas passing `max_retries=0` on all three adapters enforces exactly one underlying HTTP request per adapter call (`tenacity.stop_after_attempt(1)` in `google.genai._api_client` when `attempts == 0`).
3. Both integrations emit list-valued `AIMessage.content` blocks (including Anthropic signed `thinking`/`redacted_thinking` blocks and Gemini `thinking`/`text` blocks plus `thought_signature`), which `deep_model.py:2121` and `2353` would otherwise discard.
4. Anthropic rejects forced tool selection (`tool_choice` `"any"`/`"tool"`/LangChain `"required"`) when `thinking` is enabled, and `ChatGoogleGenerativeAI.with_structured_output` defaults to `method="json_schema"` unless `method="function_calling"` is passed explicitly.
5. In `ChatGoogleGenerativeAI._build_thinking_config`, passing `include_thoughts=False` still emits a non-null `ThinkingConfig(include_thoughts=False)` payload; only leaving `thinking_config`, `thinking_level`, `thinking_budget`, and `include_thoughts` all `None` omits `thinkingConfig` completely from the outgoing request.
6. Both LangChain integrations fold cache/thinking tokens into `AIMessage.usage_metadata` and Gemini streams cumulative `usageMetadata` chunks, while omitting `candidatesTokenCount` on some tool-only turns must stay `None` rather than `0` so `metering.py` preserves `partial=true`.
7. `anthropic.APIError`, `google.genai.errors.APIError`, and `ChatGoogleGenerativeAIError` inherit directly from `Exception` rather than `httpx.HTTPError` or `openai.APIError`.

## Goals / Non-Goals

- Allow workspace administrators to configure `openai`, `anthropic`, and `gemini` connections side by side, designate any connection as workspace default, and pair any primary connection with any fallback connection regardless of protocol.
- Maintain strict backward compatibility for existing PostgreSQL schemas (`Store.initialize_schema()`), environment-default connections (`AGENTOS_MODEL_URL` / `AGENTOS_MODEL`), in-flight pinned runs, Router/stage-plan failure recovery, and historical Agent versions saved with `api_compatibility` (`"openai"` or `"claude"`).
- Enforce one HTTP dispatch per adapter attempt, deterministic reasoning bounds, isolated native signature replay, single-source `NULL`-safe usage metering, quota cooldowns, and CJK-safe lookahead secret redaction across all three protocols.
- **Non-Goals**: Image generation endpoints (`generate_image` is specified separately in `add-image-generation`), external pricing lookups, Gemini server-side `cachedContents` lifecycle APIs, or AWS Bedrock / Vertex IAM authentication in v1.

## Decisions

### 1. Connection-scoped protocol revisions, caller boundary, and environment-key isolation

- **Schema & Bootstrap (`src/agentos/schema.sql`, `src/agentos/store_bootstrap.py`)**:
  - Add `protocol TEXT NOT NULL DEFAULT 'openai'` with an idempotent `CHECK (protocol IN ('openai', 'anthropic', 'gemini'))` constraint on `model_connection_revisions`.
  - Register `("model_connection_revisions", "protocol")` in `Store.initialize_schema()`'s `required_columns` tuple so existing PostgreSQL schemas apply the additive DDL automatically and idempotently on repeated startup without altering pinned `run_model_bindings`.
- **API & Revision Semantics (`src/agentos/model_connections.py`)**:
  - `ConnectionInput` adds `protocol: Literal["openai", "anthropic", "gemini"] = "openai"`. On `PUT /api/model-connections/{cid}`, omitting `protocol` preserves the current revision's `protocol`; unknown values return HTTP 422 without publishing a revision.
  - **Deterministic secret retention rule**: On `PUT /api/model-connections/{cid}`, when `body.api_key` is `None` (or empty), preserve `old["secret"]` **if and only if** `old["base_url"] == base` **and** `old["protocol"] == protocol`. Whenever `base_url` or `protocol` changes without a non-empty replacement `api_key`, the newly published revision stores `secret = NULL` (`configured = false`) while earlier revisions retain their own immutable `protocol`, `base_url`, and `secret` for any already-pinned in-flight Run. Subsequent independent user turns or `rerun` calls bind the new revision.
  - Keep `base_url` validation (`https://` or loopback `http://127.0.0.1` / `localhost` / `::1`, no credentials, query, or fragment). Switching `protocol` in the Models UI prefills canonical defaults (`https://api.openai.com/v1`, `https://api.anthropic.com`, `https://generativelanguage.googleapis.com`) only when the URL field is blank or still holds another protocol's untouched default.
- **Strict Separation Between `binding()` and `provider()`**:
  - `model_connections.binding(db, run, stage)` returns **only non-sensitive Run metadata** merged into `run`: `model`, `revision`, `protocol` (`COALESCE(v.protocol, 'openai')`), `context_window`, `input_media`, `connection_name`, and `connection_id`. It MUST NEVER include `base_url` or decrypted `secret`.
  - `model_connections.provider(store, revision)` remains the sole server-side credential accessor (`(base_url, decrypted_key, protocol)`), called only in Worker execution (`runtime.py:turn_model`, `deep_model.py:_resolve_fallback_sync`, and `ScopeModel.create_for_scope`). Environment-only bindings (`revision IS NULL`) use Worker `ChatModel` startup `base`, `key`, and `protocol = "openai"`.
- **Zero SDK Environment Inheritance, Single HTTP Attempt per Call, & No Redirect Leakage**:
  - Always pass an explicit non-empty `SecretStr` (`eff_secret = SecretStr(_KEYLESS_PLACEHOLDER if is_keyless else raw_key)`) into `ChatOpenAI(api_key=..., max_retries=0)`, `ChatAnthropic(api_key=..., max_retries=0)`, and `ChatGoogleGenerativeAI(google_api_key=..., max_retries=0)`. Setting `max_retries=0` across all three adapters disables SDK-internal retries (`async_client.max_retries=0` on OpenAI/Anthropic and `HttpRetryOptions(attempts=0)` → `tenacity.stop_after_attempt(1)` on `google.genai`) so **each adapter call issues strictly one HTTP request**, keeping `run_model_requests`, `RunBudget`, and retry telemetry 1:1 with actual wire requests.
  - Route every protocol's HTTP traffic through a shared non-owning async `httpx` transport wrapper configured with `follow_redirects=False` (preventing `30x` redirects from forwarding auth headers). When `is_keyless` is `True`, the transport strips placeholder `Authorization`, `x-api-key`, and `x-goog-api-key` headers and enforces zero `key=` URL query parameters.
  - When `is_keyless` is `False`, transmit credentials strictly via protocol headers: `Authorization: Bearer <key>` (`openai`), `x-api-key: <key>` + `anthropic-version: 2023-06-01` (`anthropic`), and `x-goog-api-key: <key>` (`gemini`, never `?key=`).

### 2. Non-destructive retirement of Agent `api_compatibility`

- Keep `version_reasoning_policy.api_compatibility` (`DEFAULT 'openai'`) in PostgreSQL for schema stability.
- In `src/agentos/api.py`, keep `api_compatibility` as an optional ignored input field (`Literal["openai", "claude"] | None = None`) on Agent create/update payloads so older API callers do not receive HTTP 422, while omitting `api_compatibility` from all Agent API responses (`GET /api/agents`, `POST /api/agents`, `PUT /api/agents/{id}`, `PATCH /api/agents/{id}`) and removing the selector from `src/agentos/static/models.js` and `src/agentos/static/workspace.js`.
- In `src/agentos/store_auth_agents.py`, **remove `current["api_compatibility"] == api_compat` from the version-equality check** (line 712) and store `'openai'` on newly inserted `version_reasoning_policy` rows. Renaming an existing Agent or resaving an unchanged historical `'claude'` Agent version preserves its existing `version` number without creating a spurious version.
- Remove `if compat == "claude": raise FatalRunError("claude_api_not_supported")` in `src/agentos/deep_model.py` and update `tests/test_reasoning_policy.py` so legacy `'claude'` Agent versions execute normally under their bound connection's `protocol`.

### 3. Isolated native history projection and multi-block content extraction

1. **Visible Content & Reasoning Extraction (`ModelTelemetryMiddleware`)**:
   - Normalize `ai_out.content` (`str` or `list` of blocks from `ChatAnthropic` / `ChatGoogleGenerativeAI`): concatenate `type == "text"` blocks and plain strings into `content_str: str`, and extract `thinking`/`thought` text into redacted `reasoning_str` for `trace_payloads` and live WebSocket buffers while excluding raw `signature` tokens and `redacted_thinking` ciphertext.
   - Store clean `content_str` (`str`) on `final_msg = AIMessage(id=request_id, content=content_str, tool_calls=calls, ...)` so published thread messages, summarization, `/verify` `/final_answer.md`, and cross-protocol consumers always see standard string `content` and validated `ToolCall` lists in exact parallel call order.
2. **Isolated Same-Protocol Replay Envelope**:
   - Record protocol-specific continuation artifacts (`reasoning_content` for `openai`; signed `thinking` and `redacted_thinking` blocks for `anthropic`; `thinking` blocks and `thought_signature` metadata for `gemini`) under `final_msg.additional_kwargs["_agentos_protocol_replay"] = {"protocol": target.protocol, ...}` filtered to validated `calls` IDs.
3. **Ephemeral Per-Attempt Target Projection**:
   - `ModelTelemetryMiddleware` builds protocol-neutral sanitized history (stripping `_agentos_protocol_replay` and `_BUDGET_FOOTER_RE`) for `compute_input_delta` and baseline token estimation so raw signatures and ciphertext never enter `trace_payloads.input_delta`.
   - Each target attempt constructs ephemeral input messages for `target.protocol` without mutating `request.messages` in place: rehydrating native signature blocks when `_agentos_protocol_replay.protocol == target.protocol` and emitting standard `AIMessage(content=orig.content, tool_calls=orig.tool_calls)` on cross-protocol fallback or subsequent connection switches.

### 4. Stage-aware structured output, preserved Router/stage-plan fallbacks, and forced-tool compatibility

- **Unified `method="function_calling"` Structured Output (`_run_model_middleware_pipeline`)**:
  - Replace `assert isinstance(req.model, AgentOSChatOpenAI)` (line 2387) with `req.model.with_structured_output(structured_schema, method="function_calling", include_raw=True, **settings)` across `AgentOSChatOpenAI`, `AgentOSChatAnthropic`, and `AgentOSChatGemini` (explicitly overriding Gemini's `"json_schema"` default so all three protocols use function-calling structured extraction consistently).
  - **Preserve exact baseline Router and `stage_plan` failure semantics (`src/agentos/runtime.py:185-289`, `584-602`)**:
    - **Task/turn routing (`_evaluate_route`)**: When `parsed` is `None` or its `agent_id` does not match any eligible candidate (and `_parse_fallback_agent_id(content_str)` also fails to match), `_evaluate_route` returns `parsed_value=None` and `error_code="invalid_router_choice"`, recording `error_code="invalid_router_choice"` on the failed `chat` span while raising the external Run failure `FatalRunError("model_failed")` (`deep_model.py:2247-2260`). The task MUST keep its unbound `pending_routes` candidate list intact and surface the failure for retry rather than silently assigning an arbitrary candidate (`openspec/specs/task-conversations/spec.md`).
    - **Multi-Agent stage planning (`_evaluate_plan`)**: When `parsed` is `None`/malformed and `_parse_fallback_stages(content_str)` fails validation (`invalid_stage_plan_fallback`)—or when `plan_stages` encounters an unhandled model error (`parallel_error_fallback` in `runtime.py:594-596`)—the planner MUST fall back to the **single parallel Stage 0 `[list(ordered_agents)]`** (`fallback_stages`), queuing all targeted peers together in Stage 0 rather than serializing them into sequential dependent stages (`openspec/specs/multi-agent-threads/spec.md`, `tests/test_multi_agent_threads.py:677`).
    - **`/verify` rubric grading (`ToolStrategy`)**: Non-budget grader errors record `grader_error` and deliver the latest candidate response, while `superseded` and `run_*` budget errors propagate immediately.
- **Stage Reasoning & Anthropic Forced-Tool Rule**:
  - `router` (`route` and `stage_plan`) and `compact` (automatic summarization and `compact_conversation`) never enable extended reasoning (`reasoning_enabled = False`).
  - Whenever `target.protocol == "anthropic"` and the call enforces tool selection (`tool_choice` not in `(None, "auto", "none")`, `isinstance(request.response_format, ToolStrategy)` in `grader`, or `_agentos_structured_schema`), automatically suppress `thinking` (`turn_state.active_effort = None`) so forced tool calls succeed natively without warnings or HTTP 400 conflicts.

### 5. Deterministic reasoning mapping, complete field omission, and actual window bounds

- **Complete Parameter Omission When Disabled or Stripped**:
  - Whenever `turn_state.active_effort is None` (`reasoning_enabled = False`, `router`/`compact` stage, Anthropic forced-tool/small-window suppression, or post-400/422 `reasoning_unsupported` downgrade on that target), **completely omit every reasoning/thinking field** from the outgoing wire request:
    - `openai`: omit `reasoning_effort`.
    - `anthropic`: omit `thinking`.
    - `gemini`: leave `thinking_config`, `thinking_level`, `thinking_budget`, and `include_thoughts` **all `None`** (never pass `include_thoughts=False`, ensuring `_build_thinking_config()` returns `None` and `thinkingConfig` is completely absent from the JSON payload).
- **When `turn_state.active_effort` is `"low" | "medium" | "high" | "max"`**:

| Effort | `openai` | `anthropic` (`thinking={"type": "enabled", "budget_tokens": B}`) | `gemini` (`include_thoughts=True`) |
| --- | --- | --- | --- |
| `low` | `reasoning_effort="low"` | Desired `D = 2048` | Gemini 3 (`gemini-3*`): `thinking_level="low"`; others (`gemini-2.5*`): `thinking_budget=2048` |
| `medium` | `reasoning_effort="medium"` | Desired `D = 8192` | Gemini 3 (`gemini-3*`): `thinking_level="medium"`; others: `thinking_budget=8192` |
| `high` | `reasoning_effort="high"` | Desired `D = 16384` | Gemini 3 (`gemini-3*`): `thinking_level="high"`; others: `thinking_budget=16384` |
| `max` | `reasoning_effort="max"` | Desired `D = 31999` | Gemini 3 (`gemini-3*`): `thinking_level="xhigh"` if in model profile else `"high"`; others: `thinking_budget=24576` |

- **Actual Remaining Context Window & Anthropic Output Bounds**:
  - For every attempt, compute `remaining_window = target.context_window - est_tokens`.
  - If `remaining_window <= 0`: stop **before** issuing any upstream HTTP request (`FatalRunError("media_context_limit")` when hydrated media is present, else `FatalRunError("context_window_exceeded")`).
  - On `anthropic` (where `remaining_window > 0`): set available output ceiling `avail_out = min(64000, remaining_window)`—never exceeding `remaining_window` (e.g., if `remaining_window == 500`, `avail_out == 500`). Base `max_tokens = min(avail_out, min(16384, max(4096, target.context_window // 4)))`.
  - If `turn_state.active_effort` is set and `avail_out >= 2048`, raise `max_tokens = min(avail_out, max(max_tokens, D + 4096))` and set `B = min(D, max_tokens - 1024)` (`>= 1024` and `< max_tokens`). If `avail_out < 2048` (leaving `< 1024` tokens after reserving `1024` for visible output, such as `remaining_window == 500`), keep `max_tokens = avail_out` (`500`) and **completely omit `thinking`** (`turn_state.active_effort = None`).
- **Gemini Mutually Exclusive Fields & Single-Shot Parameter Downgrade**:
  - Never pass `thinking_level` and `thinking_budget` together.
  - On HTTP `400` or `422` when `turn_state.active_effort is not None`, match `"reasoning"` downgrade **only** when the error body explicitly names a reasoning/thinking parameter (`reasoning`, `reasoning_effort`, `thinking`, `budget_tokens`, `thinking_config`, `thinkingconfig`, `thinking_budget`, `thinking_level`, `include_thoughts`), setting `target.reasoning_supported = False` on that target alone and retrying once with the entire reasoning/thinking field omitted. Unrelated `400`/`422` errors fail immediately as `content_rejection`.

### 6. Target-protocol multimodal hydration and per-target budget verification

Move wire-block encoding into `_media_blocks(..., protocol=target.protocol)` inside `MediaHydrationMiddleware` so each primary or cross-protocol fallback attempt validates `target.run_meta["input_media"]`, checks `est_tokens <= target.context_window` (`media_context_limit`), reserves `RunBudget`, and encodes native blocks (`image_url`/`file` on `openai`, base64 `image`/`document` on `anthropic`, `inline_data` media on `gemini`), preserving one-shot disclosed text-only recovery (including no-text notices on zero-text scanned PDFs).

### 7. Single-source `NULL`-safe usage, existing retry window semantics, and CJK-safe redaction

- **Single Authoritative `NULL`-Safe Raw Usage Source (`src/agentos/model_stream.py`)**:
  - Capture raw wire usage dictionaries in `AttemptStreamContext.stream_receipt["usage"]` (top-level `usage` on `openai`; field-overwrite merge from `message_start.message.usage` and `message_delta.usage` on `anthropic`; latest-chunk snapshot replacement of `usageMetadata` on `gemini`) and normalize once in `extract_usage(receipt_data, protocol)` without reading LangChain `AIMessage.usage_metadata`:
    - `openai`: `input = token_count(u.get("prompt_tokens"))`, `output = token_count(u.get("completion_tokens"))`, `cached = token_count(cached_val)` if `cached_tokens` / `prompt_cache_hit_tokens` key is explicitly present and non-null else `None`.
    - `anthropic`: When `input_tokens` is a valid `token_count`, `cache_write = specific_ttl_sum` (when `cache_creation` has positive `ephemeral_*_input_tokens`) else `token_count(u.get("cache_creation_input_tokens")) or 0`; `cached = token_count(u.get("cache_read_input_tokens"))` if `"cache_read_input_tokens"` is explicitly present and non-null else `None`; `input = base_in + cache_write + (cached or 0)`; `output = token_count(u.get("output_tokens"))`.
    - `gemini`: `prompt_toks = token_count(u.get("promptTokenCount"))`; `input = prompt_toks + (token_count(u.get("toolUsePromptTokenCount")) or 0)` if `prompt_toks is not None` else `None`; `cand_toks = token_count(u.get("candidatesTokenCount"))` (present and non-null), `thought_toks = token_count(u.get("thoughtsTokenCount"))` (present and non-null); **`output = (cand_toks or 0) + (thought_toks or 0)` if `(cand_toks is not None or thought_toks is not None)` else `None`** (never synthesizing `0` when both output keys are omitted, so `metering.py` marks input-only tool receipts `partial=true` and excludes them from `priced_calls`, while explicit `"candidatesTokenCount": 0` yields `output = 0` and `partial=false`); `raw_cached = token_count(u.get("cachedContentTokenCount"))` if `"cachedContentTokenCount"` is present and non-null else `None`, `cached = raw_cached if (raw_cached is not None and prompt_toks is not None and raw_cached <= prompt_toks) else None`.
- **Unified Stream, Exception, and `RETRY_SECONDS` Pipeline (`src/agentos/deep_model.py`, `src/agentos/model_recovery.py`)**:
  - Expand `_MODEL_TRANSPORT_ERRORS` with `anthropic.APIError`, `anthropic.APIConnectionError`, `anthropic.APITimeoutError`, `google.genai.errors.APIError`, and `ChatGoogleGenerativeAIError`, unwrapping `__cause__` responses in `model_recovery.extract_http_response` / `classify`.
  - Keep the exact existing `ModelRetryMiddleware` eligibility gate (`deep_model.py:1320-1333`): `retry_started` initializes on the **first failure**, and retry requires `eligible` (`not received_output`), `rem_calls > 0`, `attempt < MAX_ATTEMPTS (3)`, `(now - retry_started) + delay < RETRY_SECONDS (30.0)`, and `now + delay < budget.deadline`:
    - **Quota exhaustion (`402` or credit/billing `429`)**: `eligible=False`; opens shared `model_cooldowns` (`>= 300s`) after `1` primary request; sibling Workers make `0` primary requests (`model_cooldown`) and switch to `fallback_model_connection` (`model_fallback`).
    - **Fast transient errors (`529` `overloaded_error`, `503`, short-window `429` with small backoff)**: completes `3` single-request primary attempts within `30s` (`0` `model_cooldowns` rows), then fails over to `fallback_model_connection`.
    - **Full default 60-second first-data timeouts (`STREAM_FIRST_SECONDS = 60.0`)**: Attempt 1 times out at `60s` and starts the `30s` retry window (`elapsed = 0`, `delay < 30s`), launching Attempt 2; Attempt 2 times out after another `60s` (`elapsed >= 30.0`), stopping retries after **`2` primary attempts** and failing over to `fallback_model_connection` (whereas sub-second test `first_seconds` completes `3` attempts within `30s`).
    - **Long `Retry-After >= 30s` short-window `429`**: `delay >= RETRY_SECONDS` blocks same-target retry after **`1` primary attempt** (`0` `model_cooldowns` rows) and fails over immediately to `fallback_model_connection`.
    - **Post-output failures (`received_output=True`: `model_stream_stalled`, `model_stream_interrupted`), truncations (`length`/`max_tokens`/`MAX_TOKENS` → `model_output_truncated`), and safety refusals (`refusal`/`SAFETY` → `model_content_rejected`)**: execute `1` primary attempt and `0` fallback attempts.
- **CJK-Safe Split Single-Value vs. Compound Header & Key Redaction (`src/agentos/redaction.py`)**:
  - Add `"x-goog-api-key"` to `_SENSITIVE_DICT_KEYS`, add standalone `AIza[0-9A-Za-z_-]{20,}` (with `_OPEN_AIZA_RE` holdback and `_is_sk_char` overflow predicate under `left_non_sk` alongside `sk-*` / `sk-ant-*`), keep `_CLOSED_QUOTED_PATTERNS` for quoted values, and **split unquoted header matching by header syntax** across `_STATIC_PATTERNS`, `_candidate_at` streaming holdback, and `StreamRedactor` overflow discard predicates so all three share identical ASCII boundaries (`<= \x7e`, never consuming trailing CJK characters `> \x7e`):
    1. **Single-value API-key headers (`x-api-key`, `x-goog-api-key`)**: Match one printable ASCII token (`[\x21-\x7e]` excluding `"',;}` and whitespace) across static replacement, open-prefix holdback, and `_is_single_hdr_val_char` overflow discard.
    2. **`Authorization` compound header**: Cover both authentication scheme and space-separated ASCII credential segments (`[A-Za-z0-9._~+/=-]+(?:[ \t]+[A-Za-z0-9._~+/=-]+)*`), keeping streaming holdback open across the scheme and trailing `[ \t]+` delimiter (so splits at the space in `Authorization: Bearer SAMPLEONLY123` never flush early) and bounding overflow discard to `[A-Za-z0-9._~+/=- \t]`.
    3. **`Cookie` and `Set-Cookie` compound headers**: Cover semicolon-, comma-, and horizontal-space-separated printable ASCII segments (`COOKIE_SEG_CH+(?:[ \t]+COOKIE_SEG_CH+)*` where `COOKIE_SEG_CH` is `[\x21-\x7e]` excluding `"'}` and includes `;`, `,`, `=`), keeping streaming holdback open across `;`, `,`, and `[ \t]+` boundaries (so multi-pair `Cookie: a=EXAMPLEA; b=EXAMPLEB` and multi-attribute `Set-Cookie` headers redact completely) while stopping cleanly before `\r`, `\n`, `"'}`, or any non-ASCII (`> \x7e`) CJK character.

## Risks / Trade-offs

- **Provider SDK internals across minor upgrades**: Pinning `langchain-anthropic>=1.9.0,<2` and `langchain-google-genai>=4.4.3,<5`, enforcing `max_retries=0`, and normalizing raw wire receipts insulates retries and `metering.py` from SDK changes.
- **Mid-stream failure after partial tokens**: Refusing retry and fallback after `received_output=True` preserves transcript and billing integrity; members can `Rerun` from the committed checkpoint.

## Migration Plan

1. `Store.initialize_schema()` detects missing `("model_connection_revisions", "protocol")` in `required_columns` and idempotently adds `protocol TEXT NOT NULL DEFAULT 'openai'` plus its `CHECK` constraint. Existing connections and `run_model_bindings` stay on `'openai'`.
2. In-flight runs pinned to an earlier `model_connection_revisions.revision` finish under that revision's `protocol` and `secret`; edits publish a new revision bound only by subsequent runs or reruns.
3. Drain pre-upgrade Workers before configuring `anthropic` or `gemini` connections in multi-Worker deployments.
