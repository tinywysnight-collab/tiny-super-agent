# Proposal

## Why

When a model request fails—or experiences intermediate retries, automatic capability downgrades, or fallback failovers—AgentOS currently collapses upstream HTTP response bodies, transport/egress policy exceptions, stream interruptions, malformed tool-call diagnostics, and auxiliary `decision` / `generate_image` errors into coarse generic codes such as `model_failed`, `model_http_400`, or `model_http_503`. Authorized thread viewers opening `#turn-trace-inspector` cannot tell whether a failure was caused by an upstream parameter rejection, context-window overflow, outbound network/DNS policy block, malformed tool arguments, or provider safety filtering, forcing blind guesswork or server-side database/log inspection.

## What Changes

- Extract structured, redacted model error diagnostics (`ModelErrorDiagnostic`) across OpenAI, Anthropic, and Gemini chat turns, Router/Grader structured turns, Gemini `decision` evaluations, and `generate_image` calls without altering retry eligibility, quota cooldown classification, or Run state transitions.
- Scrub all extracted diagnostic summaries, upstream response bodies, malformed tool argument snippets, and allowlisted response headers (`x-request-id`, `anthropic-request-id`, `x-goog-request-id`, `cf-ray`, `retry-after`) through `redaction.py`, additionally stripping URL query strings, echoed request payloads, and underlying model connection `base_url` hostnames or IP addresses so internal gateway topology and credentials never appear in traces, live WebSocket frames, or OTLP exports.
- Persist tiered error diagnostics matching existing retention lifecycles:
  - **90-day `trace_spans.attributes`**: store bounded `error.type`, `http.response.status_code`, `agentos.error` summary (`<= 512` chars, failure class, exception type, phase, upstream error type/code, upstream request ID), and enriched `agentos.retries` entries covering transport/HTTP retries, one-shot HTTP 400/415/422 capability downgrades (`reasoning`, `inline_tools`, `prompt_cache_key`, `tool_choice`, `stream`, `media`), and fallback transitions, automatically flowing into `AGENTOS_OTEL_LOG_DIR` `traces.jsonl`.
  - **30-day `trace_payloads.error_detail`**: add an optional nullable `error_detail JSONB` column on `trace_payloads` via idempotent parent-table DDL to retain fuller redacted upstream error JSON or malformed `invalid_tool` validation previews (`<= 4 KiB`), pruned automatically when whole-month `trace_payloads` partitions detach after 30 days.
- Broadcast redacted per-attempt failure/downgrade summaries over existing schema-isolated encrypted `NOTIFY` live trace frames during active retries so `#turn-trace-inspector` shows why an in-flight turn is retrying before the turn finishes.
- Render dedicated localized (`en` and `zh-CN`) **Error diagnostic** and **Attempt & recovery timeline** sections inside `#turn-trace-inspector` (including after 30-day payload pruning using 90-day span attributes), surface concise failure/retry indicators in the per-run model call step table, and add a compact one-click action on failed thread messages to open `#turn-trace-inspector` directly at the failing span while keeping the main chat bubble uncluttered.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `observability`: Record, redact (including internal connection gateway hostnames/IPs, query strings, and credentials), stream live over WebSocket, export to OTLP JSONL, and render structured model failure reasons, protocol/tool-call validation diagnostics, auxiliary `decision` / `generate_image` error reasons, and per-attempt retry/downgrade/fallback timelines across 90-day `trace_spans.attributes` and 30-day `trace_payloads.error_detail`, with one-click navigation from failed conversation turns to the corresponding trace span.
- `trace-explorer`: Surface concise redacted failure codes, upstream status/reason badges, and retry/downgrade counts in the per-run model call step table when inspecting executions.

## Impact

- **Database schema (`src/agentos/schema.sql`, `docs/DATABASE.md`)**: Idempotent metadata-only `ALTER TABLE trace_payloads ADD COLUMN IF NOT EXISTS error_detail JSONB` within existing schema generation 2 (propagates automatically to existing and future monthly `trace_payloads` partitions with zero table rewrite and zero impact on `DETACH PARTITION ... CONCURRENTLY`).
- **Backend inference & telemetry (`src/agentos/model_recovery.py`, `src/agentos/redaction.py`, `src/agentos/deep_model.py`, `src/agentos/decision_model.py`, `src/agentos/image_generation.py`, `src/agentos/telemetry.py`, `src/agentos/store_observability.py`)**: Diagnostic extraction, host/query/echo scrubbing, enriched `retry_records` (including capability downgrades), `FatalRunError` diagnostic attachment, live `NOTIFY` retry-diagnostic frames, and OTLP span/log emission.
- **Frontend UI & localization (`src/agentos/static/observability.js`, `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`)**: Localized (`en` / `zh-CN`) Error Diagnostic card, Attempt & Recovery Timeline, step-table error/retry chips, and failed-message jump-to-span button.
- **Tests & casebooks (`tests/test_observability.py`, `tests/test_multi_protocol_runtime.py`, `tests/test_decision_models.py`, `tests/test_image_generation.py`, `tests/test_e2e_browser.py`, `testcases/`)**: Unit, integration, redaction, partition-pruning, and Chrome Playwright E2E verification.
