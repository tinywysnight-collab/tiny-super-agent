# Tasks

Manual end-to-end acceptance cases for this change are maintained in [testcases.md](testcases.md) (`MED-01` through `MED-05`).

## 1. Redaction, Error Extraction, and Partitioned Storage

- [x] 1.1 Implement `scrub_diagnostic_text` and `scrub_diagnostic_detail` in `src/agentos/redaction.py` (echoed-request payload cutoff, URL query-string scrubbing, configured connection `base_url` authority/hostname/IP redaction to `[endpoint]`, credential redaction, and `512`-character / `4 KiB` byte bounds), and verify with unit tests in `tests/test_observability.py` covering secrets, `?key=` query strings, echoed prompts, CJK boundaries, and internal gateway hosts (`MED-04`).
- [x] 1.2 Implement `ModelErrorDiagnostic` and `extract_error_diagnostic` in `src/agentos/model_recovery.py` across OpenAI, Anthropic, and Gemini HTTP error payloads, allowlisted response headers (`x-request-id`, `anthropic-request-id`, `x-goog-request-id`, `cf-ray`, `retry-after`), and transport/stream phases (`connect`, `first_byte`, `mid_stream`, `validation`), and verify in `tests/test_observability.py` that retry eligibility and quota classification remain unchanged (`MED-01`, `MED-02`).
- [x] 1.3 Add idempotent `error_detail JSONB` to `trace_payloads` in `src/agentos/schema.sql`, update `Store.record_trace_span`, `Store.thread_traces`, and OTLP JSONL emission in `src/agentos/store_observability.py` / `src/agentos/telemetry.py`, document `trace_payloads.error_detail` in `docs/DATABASE.md`, and verify in-place schema upgrade, OTLP export, and 30-day `trace_payloads` / 90-day `trace_spans` partition detachment in `tests/test_observability.py` (`MED-04`).

## 2. Inference Middleware, Live Retry Streaming, and Auxiliary Model Spans

- [x] 2.1 Propagate structured `agentos.error` attributes, `error_detail` payloads, enriched `agentos.retries`, and `agentos.recovery_events` (covering one-shot HTTP 400/415/422 capability downgrades, fallback transitions, `invalid_tool` validation issues and truncated argument previews, `model_output_truncated` `finish_reason`, and Router structured-choice failures) through `ModelRetryMiddleware`, `ModelResilienceMiddleware`, `FatalRunError`, and `ModelTelemetryMiddleware` in `src/agentos/deep_model.py`, and verify with integration tests in `tests/test_multi_protocol_runtime.py` and `tests/test_observability.py` (`MED-01`, `MED-02`).
- [x] 2.2 Extend `TurnLiveBuffer` in `src/agentos/telemetry.py` to broadcast bounded, redacted attempt-failure and capability-downgrade diagnostics over schema-isolated encrypted `NOTIFY` frames during in-flight retries, and verify live WebSocket retry frame delivery and redaction in `tests/test_observability.py` (`MED-01`, `MED-04`).
- [x] 2.3 Attach redacted `agentos.error` attributes and `error_detail` payloads to failed non-fatal `decision` spans in `src/agentos/decision_model.py` and failed `generate_image` spans in `src/agentos/image_generation.py` (including upstream Gemini HTTP rejections and safety `finish_reason` / `block_reason` codes), and verify in `tests/test_decision_models.py` and `tests/test_image_generation.py` (`MED-03`).

## 3. Localized Trace Inspector UI, Step Table Badges, and Thread Shortcut

- [x] 3.1 Render localized (`en` and `zh-CN`) **Error diagnostic** cards (falling back cleanly to 90-day `agentos.error` summaries when `payload_pruned` is true or on legacy spans), **Attempt & recovery timelines** (on failed, retried/downgraded, fallback, and live in-flight spans), and `stepReport` retry/error chips with click-to-span expansion in `src/agentos/static/observability.js`, `src/agentos/static/strings.js`, and `src/agentos/static/workspace.css`, and verify DOM and localization behavior in `tests/test_observability.py` and `tests/test_trace_explorer.py` (`MED-01`, `MED-04`, `MED-05`).
- [x] 3.2 Add a compact localized jump-to-failed-span action (`data-open-failed-trace`) on failed assistant turns and unverified failure banners in `src/agentos/static/workspace.js` that opens `#turn-trace-inspector` directly at the failing span while preserving unsent drafts across language switches, and verify with a full-stack Chrome Playwright E2E test in `tests/test_e2e_browser.py` (`MED-01`, `MED-05`).

## 4. Full System Verification

- [x] 4.1 Run `uv sync --locked`, `uv run ruff check src/ tests/ scripts/`, `uv run mypy --strict src/`, `openspec validate surface-model-error-diagnostics-in-traces --strict`, `uv run python scripts/qa.py full`, and `uv build` to verify zero lint/type/spec errors, passing browser E2E smoke tests, and `>= 80%` core coverage across `MED-01`..`MED-05`.

## Workflow follow-up

- After verification passes, publish `openspec/changes/surface-model-error-diagnostics-in-traces/testcases.md` verbatim to `testcases/surface-model-error-diagnostics-in-traces.md` and link it under Section 7 (`observability`) in `testcases/README.md`.
- Sync delta specs, validate main specs (`openspec validate --specs --strict`), and archive `surface-model-error-diagnostics-in-traces`.
