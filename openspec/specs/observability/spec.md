# observability Specification

## Purpose

Provide end-to-end OpenTelemetry-aligned per-turn inference tracing, schema-isolated live WebSocket reasoning and tool progress streaming, independent short-TTL PostgreSQL monthly partition retention, universal Worker liveness heartbeats, instantaneous workspace health visibility, low-cardinality Prometheus/OpenMetrics scraping, and dual-file OTLP JSONL export without requiring external monitoring services to operate AgentOS.

## Requirements

### Requirement: Capture hierarchical OTel GenAI traces and redacted turn payloads

Each Run SHALL have one stable 32-hex W3C `trace_id` across retries and lease takeovers, recording 16-hex `span_id` / `parent_span_id` spans tagged with `(attempt, lease)` across the root Run (`invoke_agent`, finalized atomically in `Store.finish`), Router/Agent/Grader turns (`chat`), parallel SubAgents (`invoke_agent`), and tools (`execute_tool`) in `trace_spans` and `trace_payloads` across `openai`, `anthropic`, and `gemini` connections.

#### Scenario: Inspect a multi-turn run with reasoning, parallel subagents, framework tools, and rubric grading

- **WHEN** an authorized member runs a task on an `openai`, `anthropic`, or `gemini` connection that streams reasoning (`reasoning_content`, Anthropic `thinking`, or Gemini `thought`), dispatches two parallel SubAgents via `task`, executes both an MCP tool and a virtual-filesystem `grep` returning `"No matches found"`, and runs `/verify` rubric grading
- **THEN** `GET /api/threads/{thread}/traces` returns one W3C `trace_id` tree for the Run's winning `attempt` parenting each `chat` turn, both parallel `SubAgent` `invoke_agent` subtrees (each parenting only its own `chat` and `execute_tool` spans), the `/verify` grader `chat` span, and all `execute_tool` spans, with the root Run span reflecting the exact committed terminal status
- **AND** each `chat` span records the active connection `protocol` (`gen_ai.system`), normalized token/cache counts, `first_data_ms`, `first_reasoning_ms`, `first_content_ms`, `duration_ms`, remaining budget snapshot, and redacted reasoning text plus protocol-neutral incremental `input_delta` (excluding repeated prior-turn history, raw signatures, and `redacted_thinking` ciphertext), while the virtual-filesystem `grep` span records sanitized `path`, `pattern`, and `empty_result: true` without altering `Store.tool_call` source-receipt linking.

#### Scenario: Scrub split streaming credentials and isolate superseded Worker lease attempts

- **WHEN** compound headers (`Authorization: Bearer ...`, multi-pair `Cookie`, multi-attribute `Set-Cookie`), single-token API-key headers (`x-api-key`, `x-goog-api-key`), or standalone tokens (`ghp_*`, `github_pat_*`, `sk-*`, `sk-ant-*`, `AIza*`, Fernet tokens, or runtime deployment keys) appear adjacent to ASCII delimiters or directly between preceding and trailing non-ASCII Chinese/CJK characters across full strings, splits at spaces or semicolons, 1-byte/UTF-8 chunks, holdback overflows, or stream aborts—or Worker A's lease expires mid-Run and Worker B reclaims Attempt 2
- **THEN** syntax-specific ASCII-bounded lookahead redaction scrubs the entire compound or single-value credential across static, streaming, overflow, and abort paths so zero secret substrings (including `Bearer` tokens and secondary `Cookie` values) ever appear in live WebSocket frames, `trace_spans.attributes`, `trace_payloads`, or JSONL files while preserving both leading and trailing adjacent CJK characters and numeric `*_tokens` counters intact
- **AND** Worker B's reclaim marks Worker A's prior-attempt spans `superseded`, purges any already-queued Attempt 1 live frames before sending, resets live viewers to Attempt 2, drops late Worker A frames and isolates late Worker A DB writes as `superseded` under Attempt 1, and `GET /api/threads/{thread}/traces` presents Attempt 2 as the canonical Run tree with terminal root status.

### Requirement: Stream live turn reasoning and tool progress over WebSocket without per-chunk database writes

While a Run holds an active lease, the Worker SHALL broadcast throttled, lookahead-redacted live trace updates encrypted with a per-schema authenticated key via PostgreSQL `LISTEN`/`NOTIFY` to authorized WebSocket viewers, committing persisted rows only at run claim/takeover, turn, tool, or run completion boundaries.

#### Scenario: Watch schema-isolated live reasoning and reconcile on completion, reload, or revocation

- **WHEN** two isolated schemas share one PostgreSQL database while an authorized thread member watches `#thread/<id>` as a model streams multi-chunk `reasoning_content` and invokes a slow tool, refreshes mid-run or post-run, a slow client holds buffered frames across a Worker lease takeover, or another viewer with queued frames signs out or loses `AGENTOS_CHANNEL_MAP` repository access
- **THEN** only the target schema's API listener can decrypt and dispatch its `NOTIFY` frames (with zero cross-schema plaintext exposure and zero per-chunk rows inserted into `trace_spans` or `trace_payloads`), outbound WebSocket delivery re-verifies live session validity, current task access, and current active Run attempt/lease immediately before sending each frame (purging queued frames on sign-out, repository revocation, or lease takeover while authorized viewers continue streaming the active attempt), and turn completion or page reload reconciles cleanly with persisted PostgreSQL spans without duplicates.

### Requirement: Partition and prune trace spans and payloads on independent UTC monthly lifecycles

Both `trace_spans` and `trace_payloads` SHALL reside in the dedicated non-`public` PostgreSQL schema as `DEFAULT`-free UTC monthly range partitions (`PARTITION BY RANGE (created)`), enforcing minimum whole-month retention windows (`bound_end <= now - retention_days`: default `90` days for `trace_spans`, `30` days for `trace_payloads`) via online `DETACH PARTITION ... CONCURRENTLY`.

#### Scenario: Prune expired whole-month trace partitions online while skipping months with active waits

- **WHEN** at a fixed UTC clock `trace_spans` and `trace_payloads` hold data in four distinct UTC monthly partitions—`M-5` (upper bound `>90` days old, terminal), `M-3` (upper bound `31–89` days old, terminal), `M-2` (upper bound `>30` days old, containing both a completed task and an active `waiting` task), and `M-1` (straddling the `30`-day cutoff with upper bound `<30` days old)—and the pruner runs alongside concurrent current-month trace writes
- **THEN** `M-5` detaches `CONCURRENTLY` and drops from both tables, `M-3` detaches `CONCURRENTLY` and drops from `trace_payloads` while remaining in `trace_spans` (rendering the `M-3` thread's full span waterfall with `payload_pruned: true`), `M-2` is skipped until its `waiting` task completes (after which re-running pruning detaches `M-2` `trace_payloads`), and `M-1` remains intact without blocking current-month writes.

### Requirement: Track Worker liveness and expose live observability UI and low-cardinality metrics

Every `agentos worker` process SHALL maintain one `worker_heartbeats` row (`15s` interval, `stale` after `45s`, `draining` on shutdown, deleted on exit, pruned after `24h` stale) with its active `watchdog_mode`. Live gauges (waiting tasks, `runs.queued_at` queue age, `model_cooldowns`, and 24h Watchdog counts) SHALL be computed on demand for `#observability` and `GET /metrics` (Prometheus `0.0.4` and OpenMetrics `1.0.0`).

#### Scenario: Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels

- **WHEN** standalone and managed Workers start, claim runs (including a private ordinary task created by a non-admin member), enter `SIGTERM` draining, or crash (`last_seen > 45s` ago plus a `25h`-old dead row), while threads that previously waited and completed coexist with currently waiting tasks, newly queued runs on old threads, active `model_cooldowns` (across edited connection revisions, environment models, and separate workspaces), `uncertain` pending writes, and GitHub Channels
- **THEN** housekeeping prunes the `25h`-old dead heartbeat row while displaying the `>45s` crashed Worker as `stale`, `GET /api/observability` reports accurate active waiting tasks (excluding historical answered `waiting` runs on finished threads), `oldest_queued_seconds` from the queued Run's `queued_at` timestamp (`0` when empty), workspace-scoped cooldowns with connection/model labels (no secrets), and Worker rows exposing `active_run` IDs only to workspace administrators who also hold current task access to that Run's thread in the same workspace (reporting only summary state and `has_active_run` otherwise), and `GET /metrics` emits valid Prometheus `0.0.4` or negotiated OpenMetrics `1.0.0` (with `# EOF`) using only escaped low-cardinality labels.

#### Scenario: Surface Worker Watchdog rollout mode drift and low-cardinality supervision metrics

- **WHEN** live non-stale Workers publish heartbeats (`enforce` by default or operator `observe`) while the workspace holds active `running` and committed runs across the 24-hour `runs.watchdog_summary.last_event_at >= now - 86400` window—including a run started `>24h` ago that paused within `24h` and later resumed to completion, an in-flight multi-action run with a superseded attempt, an observation-only run on a task with an older (`>24h`) intervention, an active Watchdog wait, and a `>24h`-old paused run
- **THEN** `GET /api/observability` and `#observability` display each live Worker's `watchdog_mode` without mixed-mode drift warnings, active `watchdog_waiting_tasks`, and deduplicated 1-per-run mutually exclusive 24-hour counts (`watchdog_paused_24h` for `paused = true` including later-resumed pauses, `watchdog_intervened_24h` for `action_count > 0 AND NOT paused`, and `watchdog_observed_24h` for `observed_count > 0 AND action_count = 0` evaluated per run), and `GET /metrics` exports matching low-cardinality `agentos_watchdog_workers{mode}`, `agentos_watchdog_waiting_tasks`, and `agentos_watchdog_runs_24h{disposition}` gauges without run, task, or user labels.

### Requirement: Emit separate rolling OTLP JSONL trace and log files when configured

When `AGENTOS_OTEL_LOG_DIR` is configured, the API and Workers SHALL append redacted OTLP JSON `{"resourceSpans": [...]}` lines to `<dir>/traces.jsonl` and redacted OTLP JSON `{"resourceLogs": [...]}` lines (covering GenAI turn/tool Events and operational daemon logs) to `<dir>/logs.jsonl`, correlated by W3C `traceId` and `spanId`, with multi-process size rotation (`AGENTOS_OTEL_LOG_MAX_BYTES`, `AGENTOS_OTEL_LOG_BACKUPS`) and non-fatal fault isolation.

#### Scenario: Export standard OTLP traces.jsonl and logs.jsonl with multi-process rotation and fault safety

- **WHEN** `AGENTOS_OTEL_LOG_DIR` is enabled with a small `AGENTOS_OTEL_LOG_MAX_BYTES` threshold across concurrent API and Worker operations (including a multi-turn run with credentials, a Channel poll error, and Worker startup/drain), and a filesystem write failure is subsequently simulated on the log directory
- **THEN** every line in `<dir>/traces.jsonl*` decodes as a valid OTLP `resourceSpans` JSON record and every line in `<dir>/logs.jsonl*` decodes as a valid OTLP `resourceLogs` JSON record (carrying matching hex `traceId` and `spanId` on run-scoped log records and empty/absent IDs on daemon logs, with zero leaked secrets), size rotation stays within `AGENTOS_OTEL_LOG_BACKUPS` without corrupting lines, and the simulated write failure does not interrupt user task execution.

### Requirement: Inspect Watchdog decisions and outcomes

Authorized thread viewers SHALL see live and persisted Watchdog observations, actual actions and outcomes associated with the correct run, attempt, invocation and evidence. The system MUST distinguish advice from confirmed execution, preserve normal usage totals and enforce existing redaction, access, lease and retention rules.

#### Scenario: Trace an intervention to its cause

- **WHEN** a virtual path correction, nudge, wrap-up request, local child return or committed pause occurs
- **THEN** the inspector shows its time, scope, mode, rule, threshold, measured value, affected turns, evidence links and subsequent outcome. A live event reconciles once after reload.
- **AND** a proposed action, slow-call diagnostic, ordinary budget reminder or recovery marker alone counts as zero interventions. A pending pause becomes an actual pause only on successful wait publication.
- **AND** the thread links a Watchdog wait to its diagnosis. Localized controls and system labels switch in place without changing original messages, options, unsent text or the selected run.

#### Scenario: Isolate competing attempts and sensitive data

- **WHEN** a new lease replaces a Worker during a decision, a viewer loses access, or trace payloads expire
- **THEN** late decisions cannot affect the winning attempt, queued live updates respect current access, and retained metadata remains understandable without payloads
- **AND** Watchdog metadata, notices and exports contain no raw arguments, result bodies, credentials, private reasoning or inaccessible resource names. Diagnostic records add no billable calls.

### Requirement: Multiplex concurrent multi-Agent live traces in a shared thread

Concurrent thread Agents SHALL stream encrypted `NOTIFY` frames and `GET /api/threads/{thread}/traces` trees attributed to `(run_id, agent_id, agent_name, handle)`. Positive live-frame authorization verdicts SHALL cache briefly within session and lease bounds (invalidating on `rev_channel` and `channel-map.yaml` changes), and monotonic attempt fencing SHALL prevent stale lower-attempt frames or resets from evicting newer attempts.

#### Scenario: Watch two parallel thread Agents stream reasoning simultaneously across one peer takeover

- **WHEN** an authorized viewer opens `#thread/<id>` while `@security-reviewer` (`run_1`) and `@perf-reviewer` (`run_2`) stream `60ms` reasoning, answer, and tool frames concurrently, `run_1`'s Worker lease is reclaimed by a replacement Worker (including when a delayed frame or `attempt_reset` arrives from the superseded lower attempt) while `run_2` continues, or a viewer's session expires or loses access via `rev_channel` or default `channel-map.yaml` edits
- **THEN** positive frame-delivery checks reuse a short-lived cache bounded by session and lease expiry and invalidated immediately on `rev_channel` notifications or `channel-map.yaml` modifications, `attempt_reset` on `run_1` purges only `run_1`'s lower-attempt buffered frames without allowing stale lower-attempt notifications to evict newer attempts or disturb `run_2`, and reloading reconciles both W3C `trace_id` trees.

### Requirement: Preserve streaming redaction across whitespace overflows and scrub DSN secrets

Lookahead stream redaction SHALL hold back split URL userinfo credentials across chunk boundaries, preserve quote and newline tracking when whitespace padding exceeds 512 bytes (including escaped JSON quotes), and scrub comma-separated `AGENTOS_CREDENTIAL_KEY` rings, libpq/URI PostgreSQL passwords, model key-file secrets, and `Proxy-Authorization` headers up to JSON depth 12.

#### Scenario: Redact secrets after long whitespace holdback overflow and inside database URIs

- **WHEN** a stream emits `"access_token":` or `\"access_token\":` followed by over 512 spaces and a newline before its secret value, splits `postgresql://user:secret@host/db` mid-password across chunks, or logs text containing any key from a comma-separated `AGENTOS_CREDENTIAL_KEY` ring or default model key file
- **THEN** zero secret substrings appear in live WebSocket frames, persisted trace attributes/payloads, or OTLP JSONL exports while surrounding JSON structure and CJK text remain intact.

### Requirement: Expose standards-compliant Prometheus, OpenMetrics, and OTLP exports

`GET /metrics` SHALL render workspace operational gauges through a standards-compliant metrics registry supporting both Prometheus `0.0.4` and OpenMetrics `1.0.0` content negotiation with escaped low-cardinality labels, and configured `AGENTOS_OTEL_LOG_DIR` trace/log files SHALL emit normalized OTLP resource and attribute envelopes with bounded file rotation without blocking the event loop on manual file-lock management.

#### Scenario: Scrape negotiated metrics and rotate OTLP JSONL exports cleanly

- **WHEN** a monitoring client scrapes `GET /metrics` with default `Accept` headers and with `application/openmetrics-text; version=1.0.0`, while concurrent runs emit spans and logs under a small `AGENTOS_OTEL_LOG_MAX_BYTES` cap
- **THEN** both scrapes return valid exposition output carrying identical `agentos_*` gauge families and `# EOF` termination for OpenMetrics, and `<dir>/traces.jsonl*` and `<dir>/logs.jsonl*` rotate within `AGENTOS_OTEL_LOG_BACKUPS` with redacted OTLP JSON records.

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
