# Design

## Context

See `proposal.md` for motivation and capability scope.

Currently, model inference across `src/agentos/deep_model.py`, `src/agentos/model_recovery.py`, `src/agentos/decision_model.py`, and `src/agentos/image_generation.py` discards upstream diagnostic context at four boundaries:

1. `model_recovery.classify(exc, received_output)` reads `httpx` / `httpx2` JSON bodies, `google.genai.errors.APIError`, `openai.APIStatusError`, and `anthropic.APIStatusError` solely to match quota keywords, returning only `(failure_class, code, retryable)`.
2. `ModelRetryMiddleware` and `ModelResilienceMiddleware` record coarse `{attempt, model, failure_class, error, will_retry}` dicts in `turn_state.retry_records`, omit one-shot HTTP 400/415/422 capability downgrades from span attributes, and raise `FatalRunError(code)` without structured diagnostic metadata.
3. `ModelTelemetryMiddleware._record_failed_turn` writes only `trace_spans.error_code` (omitting `parse_calls()` `invalid_tool` validation issues and `model_output_truncated` `finish_reason` metadata), while `decision_model.py` and `image_generation.py` record coarse `decision_*` / `image_*` codes without redacted upstream rejection reasons.
4. `src/agentos/static/observability.js` translates `span.error_code` into a single generic badge and never renders `agentos.retries` or structured error details.

`trace_spans` (`90`-day retention) and `trace_payloads` (`30`-day retention) are UTC monthly range-partitioned PostgreSQL tables without `DEFAULT` partitions so whole expired months detach online via `ALTER TABLE ... DETACH PARTITION ... CONCURRENTLY`.

## Goals / Non-Goals

**Goals:**
- Capture a uniform, bounded, strictly redacted `ModelErrorDiagnostic` across OpenAI, Anthropic, Gemini chat/decision/image SDKs, raw `httpx`/`httpx2` transports, and output-validation paths (`invalid_tool`, `model_output_truncated`, `RouterTurnEvaluation`).
- Scrub credentials, URL query parameters, echoed prompt bodies, and configured model connection `base_url` hostnames/IPs before any diagnostic reaches PostgreSQL, encrypted `NOTIFY` live frames, API responses, or OTLP JSONL files.
- Align storage with existing retention tiers: 90-day bounded summaries and recovery timelines in `trace_spans.attributes` plus 30-day fuller (`<= 4 KiB`) redacted error details in `trace_payloads.error_detail`.
- Render localized (`en` and `zh-CN`) Error Diagnostic cards, Attempt & Recovery Timelines (including on turns that eventually succeeded after retries, capability downgrades, or fallback), step-table badges, and a one-click jump button on failed conversation messages.

**Non-Goals:**
- Changing retry backoff formulas, retry eligibility, `model_cooldowns` durations, or non-fatal `decision` fallback semantics.
- Exposing raw Python stack traces, internal gateway hostnames/IPs, or unredacted request headers/prompts to workspace users.
- Introducing external APM dependencies or bumping the database schema generation beyond generation 2.

## Decisions

### 1. Unified `ModelErrorDiagnostic` Extraction and Carrier Propagation

```text
  [Provider HTTP / Transport / Stream / Tool-Validation Failure]
                                |
                                v
               extract_error_diagnostic(exc, ...)
                 + scrub_model_diagnostic(...)
                                |
          +---------------------+---------------------+
          |                                           |
          v                                           v
  90-day Span Summary (<= 512 chars)         30-day Error Detail (<= 4 KiB)
  * failure_class, error_code                * Redacted upstream JSON error
  * exception_type, http_status                (type, code, message, details,
  * provider_code, provider_type               fieldViolations)
  * allowlisted request_id, phase            * Offending tool validation
  * finish_reason, concise summary             issues + truncated args preview
          |                                           |
          v                                           v
  trace_spans.attributes["agentos.error"]    trace_payloads.error_detail (JSONB)
  + agentos.retries / agentos.downgrades
  + live NOTIFY retry frames + OTLP spans
```

- **Extractor (`src/agentos/model_recovery.py`)**: Add `ModelErrorDiagnostic` and `extract_error_diagnostic(exc, *, received_output, phase_hint=None, endpoint_urls=())` reusing `_iter_exception_chain` and `extract_http_response`:
  - Extract `http_status`, upstream `provider_type` / `provider_code` (OpenAI `error.type` / `error.code`, Anthropic `error.type`, Gemini `error.status` / `APIError.status`), upstream `message` + `fieldViolations` / `details`, and allowlisted response headers (`x-request-id`, `anthropic-request-id`, `x-goog-request-id`, `cf-ray`, `retry-after`; request headers are never read).
  - Classify transport phase into `connect` (`ConnectError`, `ConnectTimeout`, DNS/egress policy blocks such as `"Destination address is not permitted"`), `first_byte` (timeout or HTTP rejection before `received_output`), `mid_stream` (`RemoteProtocolError`, `ReadTimeout`, `DecodingError`, or missing `finish_reason` after `received_output`), or `validation` (`invalid_tool`, `model_output_truncated`, `invalid_router_choice`).
- **Carrier propagation (`src/agentos/deep_model.py`)**:
  - Store `last_error_diagnostic: dict[str, Any] | None` and `last_error_detail: dict[str, Any] | None` on `_TurnExecutionState` and attach optional `diagnostic` / `error_detail` fields on `FatalRunError` so pre-send checks (`context_window_exceeded`, `media_context_limit`, `model_cooldown`), `ModelRetryMiddleware`, `ModelResilienceMiddleware`, `invalid_tool`, `model_output_truncated`, and `RouterTurnEvaluation` all deliver structured diagnostics into `ModelTelemetryMiddleware._record_failed_turn`.
  - Keep `agentos.retry_count` counting transport/HTTP retries in `ModelRetryMiddleware` so existing retry-count invariants remain unchanged, while recording one-shot capability downgrades (`reasoning_unsupported`, `inline_tools_unsupported`, `prompt_cache_key_unsupported`, `tool_choice_unsupported`, `stream_unsupported`, `media_format_rejected`) and fallback switches in `agentos.recovery_events` (and enriching `agentos.retries` entries with `http_status`, `exception_type`, `provider_code`, `request_id`, `phase`, `wait_seconds`, and redacted `summary`).
- **Auxiliary model spans (`src/agentos/decision_model.py`, `src/agentos/image_generation.py`)**:
  - Attach `agentos.error` + `error_detail` on failed `decision` spans and record `agentos.error` (including Gemini safety `finish_reason` / `block_reason` or upstream HTTP status/message) on failed `generate_image` tool execution spans and sanitized tool diagnostics.

### 2. Multi-Layer Redaction of Secrets, Query Strings, Echoed Prompts, and Gateway Hosts

- Add `scrub_diagnostic_text(text, *, endpoint_urls=(), max_chars=512)` and `scrub_diagnostic_detail(value, *, endpoint_urls=(), max_bytes=4096)` in `src/agentos/redaction.py`:
  1. **Echoed payload cutoff**: Strip echoed request dumps (matching markers such as `received request`, `original payload`, `request body:`) before truncation so upstream 400 errors that echo the full prompt cannot leak or bloat diagnostics.
  2. **Endpoint host & URL query scrubbing**: Replace the `scheme://host[:port]` authority (and bare hostname/IP literal) of every configured connection `base_url` involved in the call (primary, fallback, decision, or image connection) with `[endpoint]`, and replace any URL query string (`?key=...`, `?api_key=...`, or arbitrary `?a=b`) with `?[REDACTED]`.
  3. **Credential redaction**: Run `redact_text` / `redact_value` so Bearer headers, API keys (`sk-*`, `sk-ant-*`, `AIza*`, `ghp_*`), cookies, DSN passwords, Fernet keys, and environment/key-file secrets are scrubbed identically across DB rows, live WebSocket frames, and OTLP logs.

### 3. Partition-Safe `trace_payloads.error_detail` Storage

- **Why hybrid storage over attributes-only or a new table**:
  - Attributes-only (`trace_spans.attributes`) would either bloat 90-day span rows with multi-kilobyte error bodies or truncate multi-field `fieldViolations` and malformed tool JSON snippets down to 512 chars.
  - A new table would require a new monthly partition lifecycle and extra joins.
  - Adding `error_detail JSONB` to `trace_payloads` (`ALTER TABLE trace_payloads ADD COLUMN IF NOT EXISTS error_detail JSONB` in `src/agentos/schema.sql`) is a metadata-only catalog operation in PostgreSQL 16+ that propagates automatically across all existing and newly provisioned `trace_payloads_yYYYYmMM` partitions, requires no table rewrite, keeps `DETACH PARTITION ... CONCURRENTLY` intact, and automatically prunes 4 KiB error bodies at the 30-day mark while leaving the 512-char `agentos.error` summary intact in `trace_spans.attributes` for the full 90 days.
- Update `Store.record_trace_span` and `Store.thread_traces` in `src/agentos/store_observability.py` to write and read `error_detail`, setting `has_payload = TRUE` whenever `error_detail` is non-null and including `error.type`, `http.response.status_code`, and `agentos.error` in OTLP `traces.jsonl` / `logs.jsonl` exports.

### 4. Live Retry Streaming and Localized UI Presentation

- **Live WebSocket retry diagnostics (`src/agentos/telemetry.py`, `src/agentos/static/observability.js`)**:
  - Include bounded `retries` / `recovery_events` and `last_error` metadata in `TurnLiveBuffer` encrypted `NOTIFY` frames when an attempt fails and schedules a retry or capability downgrade, allowing `#live-trace-stream` to display why an in-flight turn is retrying without per-chunk DB writes.
- **Turn Trace Inspector & Step Table (`src/agentos/static/observability.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`)**:
  - Decouple diagnostic rendering from `span.has_payload`: render the **Error diagnostic** card and **Attempt & recovery timeline** inside a span disclosure panel whenever `span.attributes["agentos.error"]`, `span.attributes["agentos.retries"]`, `span.attributes["agentos.recovery_events"]`, or `span.payload?.error_detail` is present—even when `has_payload` is false or `payload_pruned` is true (showing a localized note when the 30-day `error_detail` body has been pruned while displaying the 90-day `agentos.error` summary).
  - Enhance `stepReport()` to display retry/downgrade count chips and concise error badges (`HTTP 400`, `ConnectError`, `invalid_tool`, etc.), with a `data-jump-span` button that scrolls to and expands that span in the waterfall below.
- **Failed conversation message shortcut (`src/agentos/static/workspace.js`)**:
  - On failed assistant messages (and `unverified` drafts carrying `failure_error`), render a compact localized action button (`data-open-failed-trace="<run_id>"`) that opens `#turn-trace-inspector`, expands the failing span's diagnostic disclosure, and scrolls it into view without cluttering `#messages`.

## Risks / Trade-offs

- **[Risk] Upstream providers occasionally echo secrets or huge prompts inside HTTP 400 error strings** → **Mitigation**: Apply echoed-request cutoff before `512`-char / `4 KiB` byte-capped truncation, scrub URL query strings and configured `base_url` hosts, and pass every field through `redaction.redact_value` / `redact_text`.
- **[Risk] Pre-upgrade spans in `agentos_dev` only have `error_code` without `agentos.error` or `error_detail`** → **Mitigation**: Frontend gracefully falls back to `errorText(span.error_code)` and legacy `agentos.retries` fields (`failure_class`, `error`, `attempt`) when `agentos.error` is absent.
- **[Risk] Existing schemas created before this change lack `trace_payloads.error_detail` until `initialize_schema()` runs** → **Mitigation**: `schema.sql` executes `ALTER TABLE trace_payloads ADD COLUMN IF NOT EXISTS error_detail JSONB;` idempotently on API and Worker startup under `Database.schema_init_lock`.

## Migration Plan

1. Deploy updated image (`schema.sql` runs idempotent `ALTER TABLE trace_payloads ADD COLUMN IF NOT EXISTS error_detail JSONB` during startup `initialize_schema()`).
2. Existing historical spans and partitions remain 100% readable without data migration (`error_detail` reads as `NULL`).
3. Rollback requires no destructive SQL: an older binary simply ignores the nullable `error_detail` column and extra `trace_spans.attributes` keys.
