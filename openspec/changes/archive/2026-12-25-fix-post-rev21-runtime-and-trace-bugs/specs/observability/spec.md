# Spec Delta

## MODIFIED Requirements

### Requirement: Multiplex concurrent multi-Agent live traces in a shared thread

Concurrent thread Agents SHALL stream encrypted `NOTIFY` frames and `GET /api/threads/{thread}/traces` trees attributed to `(run_id, agent_id, agent_name, handle)`. Positive live-frame authorization verdicts SHALL cache briefly within session and lease bounds (invalidating on `rev_channel` and `channel-map.yaml` changes), and monotonic attempt fencing SHALL prevent stale lower-attempt frames or resets from evicting newer attempts.

#### Scenario: Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover

- **WHEN** an authorized viewer opens `#thread/<id>` while `@security-reviewer` (`run_1`) and `@perf-reviewer` (`run_2`) stream `60ms` reasoning, answer, and tool frames concurrently, `run_1`'s Worker lease is reclaimed by a replacement Worker (including when a delayed frame or `attempt_reset` arrives from the superseded lower attempt) while `run_2` continues, or a viewer's session expires or loses access via `rev_channel` or default `channel-map.yaml` edits
- **THEN** positive frame-delivery checks reuse a short-lived cache bounded by session and lease expiry and invalidated immediately on `rev_channel` notifications or `channel-map.yaml` modifications, `attempt_reset` on `run_1` purges only `run_1`'s lower-attempt buffered frames without allowing stale lower-attempt notifications to evict newer attempts or disturb `run_2`, and reloading reconciles both W3C `trace_id` trees.

### Requirement: Surface redacted model failure reasons and recovery timelines in traces

Traces SHALL record, stream live, export to OTLP, and render structured diagnostics for failed or recovered model requests across chat, router, grader, decision, and image generation spans. Span attributes SHALL retain 90-day failure summaries and per-attempt retry, downgrade, and fallback timelines, while 30-day payloads retain fuller redacted error details without exposing secrets, query parameters, echoed request strings, or internal endpoint hosts.

#### Scenario: Inspect upstream HTTP rejection, capability downgrade, and failed-turn shortcut

- **WHEN** an authorized thread member runs a task where Attempt 1 receives an upstream HTTP 400 rejecting an unsupported parameter (triggering an automatic one-shot capability downgrade such as disabling `reasoning` or `inline_tools`) and Attempt 2 fails terminally with an upstream HTTP 400/422/429/503 JSON error payload carrying an upstream error code, message, field violation, and `x-request-id` (or `anthropic-request-id` / `x-goog-request-id`) header
- **THEN** the failed assistant turn in `#thread/<id>` keeps the main conversation bubble concise while offering a localized one-click action that opens `#turn-trace-inspector` directly at the failed leaf `chat` or `execute_tool` span (preferring non-`invoke_agent` spans over outer run wrappers)
- **AND** expanding that span displays a single non-duplicated HTTP status badge and a localized **Error diagnostic** card (showing the failure class, HTTP status, exception type, phase, upstream error code/type, allowlisted upstream request ID, and redacted upstream message) alongside an **Attempt & recovery timeline** showing Attempt 1's parameter rejection and automatic downgrade action followed by Attempt 2's terminal rejection, with matching structured attributes exported to `AGENTOS_OTEL_LOG_DIR` `traces.jsonl`.

#### Scenario: Inspect transport policy block, stream interruption, invalid tool call, and auxiliary model errors

- **WHEN** runs fail or degrade due to (a) an outbound transport or DNS/egress policy error (`ConnectError`, `ConnectTimeout`, `ReadTimeout`, or mid-stream `RemoteProtocolError` / missing `finish_reason`), (b) `invalid_tool` or `model_output_truncated` (such as `MAX_TOKENS` or malformed tool JSON arguments), (c) a non-fatal Gemini `decision` timeout or HTTP rejection, or (d) an upstream `generate_image` API rejection or safety block
- **THEN** each corresponding `chat`, `decision`, or `execute_tool` (`generate_image`) span records and renders the specific exception class and transport phase (`connect`, `first_byte`, or `mid_stream`), the raw truncation or safety `finish_reason`, or the offending tool name, validation issue (`invalid_arguments`, `tool_not_enabled`, or `unknown_tool`), and bounded redacted argument preview without altering retry eligibility, quota cooldowns, or non-fatal `decision` fallback behavior.

#### Scenario: Scrub credentials, query parameters, echoed payloads, and gateway hosts across live retries and 30-day pruning

- **WHEN** an upstream error response or transport exception embeds API keys, `Bearer` tokens, URL query credentials (`?key=...`, `?api_key=...`, or scheme-less `host:port/path?token=...` references), echoed request prompts (whether structured objects/arrays or JSON-encoded strings under request-echo keys), or the configured model connection's internal `base_url` hostname/IP while an authorized non-admin member watches live retries over WebSocket—and later inspects the same trace after its 30-day `trace_payloads` partition is pruned while the 90-day `trace_spans` partition remains—and switches between English and Simplified Chinese
- **THEN** live encrypted `NOTIFY` retry updates, `GET /api/threads/{thread}/traces`, and OTLP JSONL exports scrub all secrets, query strings (including after `[endpoint]` host replacement), echoed prompts, and connection endpoint hostnames/IPs, capped fuller upstream error details (`<= 4 KiB`) expire cleanly at 30 days with `payload_pruned: true` while the 90-day span attributes (`<= 512`-character summary and per-attempt timeline) continue rendering the failure reason, and switching languages updates diagnostic labels in place without losing expanded state.
