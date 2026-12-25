# Proposal

## Why

Several AgentOS runtime subsystems hand-roll commodity protocol formatters, token estimators, HTML/XML/URI-template parsers, duplicated pagination cursors, raw Gemini image REST payloads, and manual column-tuple schema diffing—increasing maintenance risk and hiding two protocol edge-case defects (Anthropic Extended Thinking `HTTP 400` on unsigned tool continuations and Gemini `MALFORMED_FUNCTION_CALL` silent completions). Replacing these hand-rolled wrappers with locked pure-Python/SDK primitives eliminates redundant glue code and fixes both protocol bugs while preserving 100% of existing APIs, UI behavior, and deployment contracts.

## What Changes

- **Official SDK & BPE tokenizer consolidation in model and image layers (`BUG-06`, `BUG-07`)**:
  - Replace the `len(utf8)//4` heuristic in `wire_tokens()` (`src/agentos/deep_model.py`) with `tiktoken` BPE tokenization (`cl100k_base`) so CJK and code prompts are estimated accurately without premature summarization.
  - Remove the private LangChain `langchain.agents.factory._chain_async_model_call_handlers` import in `src/agentos/deep_model.py` in favor of standard middleware composition, and stream request bodies through `_Httpx2CompatTransportBridge` when already byte-backed without double buffering.
  - Fix Anthropic Extended Thinking replay and tool continuations (`BUG-06`): persist/replay `thinking` blocks only when a valid cryptographic `signature` is present, and automatically disable `thinking` on tool-continuation turns whose preceding `assistant` message lacks a leading signed `thinking` or `redacted_thinking` block.
  - Fix Gemini `MALFORMED_FUNCTION_CALL` / `UNEXPECTED_TOOL_CALL` handling (`BUG-07`): raise retryable `StreamFailure("model_stream_incomplete", retryable=True)` on zero-output malformed tool calls across both streaming and non-streaming paths instead of silently completing with empty output or locking `replayable=False` pre-output.
  - Replace manual `:generateContent` URL/JSON dict construction and candidate base64 walking in `src/agentos/image_generation.py` with the official `google-genai` async SDK (`genai.Client` + `types.HttpOptions(httpx_async_client=...)` + `types.GenerateContentConfig`) while keeping AgentOS's `RunBudget`, `tool_effects` idempotency, `imageSize` 400 fallback, and 5-table atomic commit unchanged.
- **Official Prometheus/OpenMetrics & OpenTelemetry SDK exporters**:
  - Replace manual `# HELP` / `# TYPE` / label-escaping text assembly in `src/agentos/observability_api.py` with `prometheus-client` (`CollectorRegistry`, `GaugeMetricFamily`, `generate_latest`, and `prometheus_client.openmetrics.exposition.generate_latest`), preserving every metric name, label, and `/metrics` content-negotiation behavior.
  - Replace hand-rolled `_to_otlp_any_value` / `_to_otlp_attributes` / synchronous `flock` rotation in `src/agentos/telemetry.py` with `opentelemetry-sdk` resource/attribute normalization and `RotatingFileHandler`-backed thread-safe JSONL emission while preserving `traces.jsonl` (`resourceSpans`), `logs.jsonl` (`resourceLogs`), and PostgreSQL `trace_spans`.
- **Vetted HTML, RFC 6570 URI Template, DefusedXML, Shared Cursor, and Digest-Stamped Schema Bootstrap**:
  - Replace `_VisibleHTMLTextExtractor(HTMLParser)` in `src/agentos/web_fetch.py` with `beautifulsoup4` (`BeautifulSoup`) boilerplate-aware text extraction while preserving all `PinnedPublicNetworkBackend` and `MAX_FETCH_TEXT_CHARS` bounds.
  - Deduplicate identical HMAC pagination cursors from `src/agentos/context_tools.py` and `src/agentos/mcp_resources.py` into `src/agentos/cursor.py`, and replace the subset regex RFC 6570 parser in `src/agentos/mcp_resources.py` with `uritemplate` while preserving scheme, authority, `file://`, and traversal guards.
  - Replace regex `<!DOCTYPE`/`<!ENTITY` sniffing + `xml.etree.ElementTree` in `src/agentos/sandbox_files.py` with `defusedxml.ElementTree` and streaming bounded archive reads, and replace the hardcoded single-template `printersettings1.bin` SHA-256 check with bounded printer-settings structural validation.
  - Replace the brittle 76-entry `required_tables` / `required_columns` tuple list in `src/agentos/store_bootstrap.py` with a deterministic DDL content-digest stamp (`agentos_schema_migrations`) under `Database.schema_init_lock()` while keeping `schema.sql`, `sandbox.sql`, and all `agentos init` CLI flags intact.

## Capabilities

### New Capabilities

<!-- None: internal runtime consolidation and protocol edge-case hardening across existing capabilities. -->

### Modified Capabilities

- `model-connections`: Guard Anthropic Extended Thinking on unsigned tool-continuation turns, retry zero-output Gemini malformed tool calls across streaming and non-streaming modes, and estimate prompt budgets with BPE tokenization.
- `image-generation`: Dispatch Gemini image generation through the official `google-genai` client over the pinned HTTP transport without hand-rolled wire JSON assembly.
- `observability`: Render Prometheus `0.0.4` and OpenMetrics `1.0.0` expositions via `prometheus-client` and normalize OTLP JSONL exports via `opentelemetry-sdk`.
- `http-mcp-connections`: Expand and match advertised MCP resource URI templates via RFC 6570 `uritemplate` while enforcing scheme, authority, and traversal safety.
- `sandbox-workspaces`: Validate exported PPTX/OOXML XML parts via `defusedxml` with stream-capped ZIP decompression and template-agnostic printer-settings validation.

## Impact

- **Dependencies (`pyproject.toml` / `uv.lock`)**: Explicitly declare pure-Python wheels `prometheus-client`, `opentelemetry-sdk`, `uritemplate`, `defusedxml`, `beautifulsoup4`, plus already-locked `tiktoken` and `google-genai` (100% compatible with `python:3.14-slim-bookworm` `linux/arm64` offline container builds).
- **Codebase**: Adds `src/agentos/cursor.py`; simplifies and hardens `src/agentos/deep_model.py`, `src/agentos/image_generation.py`, `src/agentos/observability_api.py`, `src/agentos/telemetry.py`, `src/agentos/web_fetch.py`, `src/agentos/context_tools.py`, `src/agentos/mcp_resources.py`, `src/agentos/sandbox_files.py`, and `src/agentos/store_bootstrap.py`.
