# Spec Delta

## MODIFIED Requirements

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
