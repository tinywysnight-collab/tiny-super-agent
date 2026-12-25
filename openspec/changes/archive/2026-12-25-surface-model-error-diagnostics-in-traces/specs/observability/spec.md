# observability Specification

## ADDED Requirements

### Requirement: Surface redacted model failure reasons and recovery timelines in traces

Traces SHALL record, stream live, export to OTLP, and render structured diagnostics for failed or recovered model requests across chat, router, grader, decision, and image generation spans. Span attributes SHALL retain 90-day failure summaries and per-attempt retry, downgrade, and fallback timelines, while 30-day payloads retain fuller redacted error details without exposing secrets or internal endpoint hosts.

#### Scenario: Inspect upstream HTTP rejection, capability downgrade, and failed-turn shortcut

- **WHEN** an authorized thread member runs a task where Attempt 1 receives an upstream HTTP 400 rejecting an unsupported parameter (triggering an automatic one-shot capability downgrade such as disabling `reasoning` or `inline_tools`) and Attempt 2 fails terminally with an upstream HTTP 400/422/429/503 JSON error payload carrying an upstream error code, message, field violation, and `x-request-id` (or `anthropic-request-id` / `x-goog-request-id`) header
- **THEN** the failed assistant turn in `#thread/<id>` keeps the main conversation bubble concise while offering a localized one-click action that opens `#turn-trace-inspector` directly at the failed `chat` span
- **AND** expanding that span displays a localized **Error diagnostic** card (showing the failure class, HTTP status, exception type, phase, upstream error code/type, allowlisted upstream request ID, and redacted upstream message) alongside an **Attempt & recovery timeline** showing Attempt 1's parameter rejection and automatic downgrade action followed by Attempt 2's terminal rejection, with matching structured attributes exported to `AGENTOS_OTEL_LOG_DIR` `traces.jsonl`.

#### Scenario: Inspect transport policy block, stream interruption, invalid tool call, and auxiliary model errors

- **WHEN** runs fail or degrade due to (a) an outbound transport or DNS/egress policy error (`ConnectError`, `ConnectTimeout`, `ReadTimeout`, or mid-stream `RemoteProtocolError` / missing `finish_reason`), (b) `invalid_tool` or `model_output_truncated` (such as `MAX_TOKENS` or malformed tool JSON arguments), (c) a non-fatal Gemini `decision` timeout or HTTP rejection, or (d) an upstream `generate_image` API rejection or safety block
- **THEN** each corresponding `chat`, `decision`, or `execute_tool` (`generate_image`) span records and renders the specific exception class and transport phase (`connect`, `first_byte`, or `mid_stream`), the raw truncation or safety `finish_reason`, or the offending tool name, validation issue (`invalid_arguments`, `tool_not_enabled`, or `unknown_tool`), and bounded redacted argument preview without altering retry eligibility, quota cooldowns, or non-fatal `decision` fallback behavior.

#### Scenario: Scrub credentials, query parameters, echoed payloads, and gateway hosts across live retries and 30-day pruning

- **WHEN** an upstream error response or transport exception embeds API keys, `Bearer` tokens, URL query credentials (`?key=...` or `?api_key=...`), echoed request prompts, or the configured model connection's internal `base_url` hostname/IP while an authorized non-admin member watches live retries over WebSocket—and later inspects the same trace after its 30-day `trace_payloads` partition is pruned while the 90-day `trace_spans` partition remains—and switches between English and Simplified Chinese
- **THEN** live encrypted `NOTIFY` retry updates, `GET /api/threads/{thread}/traces`, and OTLP JSONL exports scrub all secrets, query strings, echoed prompts, and connection endpoint hostnames/IPs, capped fuller upstream error details (`<= 4 KiB`) expire cleanly at 30 days with `payload_pruned: true` while the 90-day span attributes (`<= 512`-character summary and per-attempt timeline) continue rendering the failure reason, and switching languages updates diagnostic labels in place without losing expanded state.
