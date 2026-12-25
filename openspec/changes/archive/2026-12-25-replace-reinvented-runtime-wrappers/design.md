# Design

## Context

See `proposal.md` for motivation. All replacement dependencies (`tiktoken`, `google-genai`, `prometheus-client`, `opentelemetry-sdk`, `uritemplate`, `defusedxml`, `beautifulsoup4`) resolve to pure-Python wheels or already-locked runtime wheels so `Dockerfile` (`python:3.14-slim-bookworm` on `linux/arm64`) builds without native compilers, and all existing public symbols imported by the 896-test suite (`wire_tokens`, `render_metrics_exposition`, `emit_otlp_span`, `emit_otlp_log`, `verified_output`, `fetch_public_page`, `resolve_google_doh`) preserve their exact call contracts.

## Goals / Non-Goals

**Goals:**
- Replace hand-rolled token counting, private LangChain factory imports, raw Gemini image HTTP/JSON assembly, Prometheus/OpenMetrics text concatenation, OTLP attribute/rotation plumbing, `HTMLParser` tag stripping, duplicated HMAC cursors, regex RFC 6570 URI templates, unsafe `ElementTree` + hardcoded printer-hash PPTX checks, and 76-entry `information_schema` tuple lists with vetted library primitives.
- Fix `BUG-06` (Anthropic Extended Thinking `HTTP 400` on unsigned tool continuations) and `BUG-07` (Gemini `MALFORMED_FUNCTION_CALL` silent completion & zero-output `replayable=False`).

**Non-Goals:**
- Retiring `.whl` tool distribution (`rollouts.py`, `worker_plugins.py`) or rewriting `static/workspace.js` into a bundled SPA framework (preserved to maintain 100% feature and Playwright compatibility).
- Removing project-specific invariants (`FencedAsyncPostgresSaver`, `_project_messages_for_protocol`, `PinnedPublicNetworkBackend`, `StreamRedactor`, `pending_writes.py`, `sandbox_journal.py`).

## Decisions

### Decision 1: `tiktoken` BPE Tokenization, Standard Middleware Chaining & Protocol Bug Fixes (`deep_model.py`)
- **Choice**:
  - Back `wire_tokens(payload)` with a cached `tiktoken.get_encoding("cl100k_base")` encoder (`encode(..., disallowed_special=())` + framing overhead) instead of `len(utf8_bytes) // 4`.
  - Replace `from langchain.agents.factory import _chain_async_model_call_handlers` with an explicit 8-line `functools.reduce` composition over `AgentMiddleware.awrap_model_call` so LangChain minor upgrades cannot break AgentOS.
  - Avoid `await request.aread()` in `_Httpx2CompatTransportBridge` when `request.stream` can be iterated asynchronously (preserving immediate raw bytes when already materialized).
  - Fix `BUG-06`: in `_extract_visible_and_replay`, record `"thinking"` replay blocks only when `blk.get("signature")` is non-empty; in `AgentOSChatAnthropic._get_request_payload`, if `payload.get("thinking", {}).get("type") == "enabled"` and any `assistant` message in `payload.get("messages", ())` lacks a leading `thinking` or `redacted_thinking` block, pop `payload["thinking"]` for that turn.
  - Fix `BUG-07`: in `_observe_gemini_chunk_dict`, keep `ctx.replayable = True` on `MALFORMED_FUNCTION_CALL` / `UNEXPECTED_TOOL_CALL` when `not ctx.timing.get("received_output")`; in `AgentOSChatGemini._agenerate`, check `ctx.malformed_calls` and raise `StreamFailure("model_stream_interrupted" if ctx.timing.get("received_output") else "model_stream_incomplete", retryable=ctx.replayable)`.

### Decision 2: Official `google-genai` Async Client for `generate_image` (`image_generation.py`)
- **Choice**: Construct `genai.Client(api_key=api_key or "agentos-keyless", http_options=types.HttpOptions(base_url=sdk_base_url, api_version="v1beta", httpx_async_client=sdk_http))` where `sdk_http` uses `model_connections.wrap_model_transport(http._transport)` (and strips the placeholder `x-goog-api-key` header when `not api_key`, preserving keyless loopback stubs!). Pass `types.Part.from_bytes(data=src_bytes, mime_type=src_mime)` and `types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"], image_config=types.ImageConfig(...))` to `client.aio.models.generate_content(...)`, translating `genai.errors.APIError` into existing `model_recovery` / `_is_image_size_400` classifications.

### Decision 3: `prometheus-client` Custom Collector & `opentelemetry-sdk` Normalization (`observability_api.py`, `telemetry.py`)
- **Choice**:
  - In `observability_api.py`, register a custom collector on a per-scrape `CollectorRegistry(auto_describe=True)` yielding `GaugeMetricFamily` objects for all 12 `agentos_*` metric families, then render via `prometheus_client.openmetrics.exposition.generate_latest` (when `openmetrics=True`) or `prometheus_client.exposition.generate_latest` (when `openmetrics=False`). Note: in OpenMetrics `1.0.0`, `prometheus_client` appends `# EOF\n` automatically and handles all label escaping (`\`, `"`, `\n`).
  - In `telemetry.py`, build OTLP resource metadata via `opentelemetry.sdk.resources.Resource.create(...)` and attribute cleaning via `redact_value` + typed OTLP value mapping backed by standard `RotatingFileHandler` / cross-process advisory rotation off the hot path.

### Decision 4: `BeautifulSoup`, Shared `cursor.py`, `uritemplate`, `defusedxml`, and DDL Digest Stamp
- **Choice**:
  - Replace `_VisibleHTMLTextExtractor` in `web_fetch.py` with `BeautifulSoup(decoded_text, "html.parser")`, decomposing `script`, `style`, `noscript`, `template`, `svg`, `iframe` tags (and stripping `nav`/`footer` only when main content remains non-empty so minimal `<nav>`-only HTML fixtures never become empty!).
  - Extract `src/agentos/cursor.py` (`encode_cursor`, `decode_cursor`) shared by `context_tools.py` and `mcp_resources.py`.
  - Use `uritemplate.URITemplate` in `mcp_resources.py` for RFC 6570 variable discovery and expansion while retaining strict scalar/scheme/authority/`..` validation.
  - Use `defusedxml.ElementTree.fromstring` (`forbid_dtd=True, forbid_entities=True, forbid_external=True`), streaming bounded archive reads, and `<= 64 KiB` non-executable `printersettings*.bin` validation in `sandbox_files.py`.
  - Persist a `ddl_digest` column on `agentos_schema_migrations (id INTEGER PRIMARY KEY CHECK (id = 1), ddl_digest TEXT NOT NULL, updated_at DOUBLE PRECISION NOT NULL)` in `store_bootstrap.py` so `initialize_schema()` compares one SHA-256 over `schema.sql` + `sandbox.sql` instead of maintaining a fragile 76-item manual column tuple list.

## Risks / Trade-offs

- **[Risk] `prometheus-client` OpenMetrics gauge naming or float formatting differences** → Mitigation: Verify exact metric names (`agentos_runs_queued`, `agentos_workers`, etc.) and `# EOF` output against `tests/test_observability.py` and `tests/test_watchdog_runtime.py`.
- **[Risk] Keyless local Gemini image stubs receiving SDK placeholder `x-goog-api-key`** → Mitigation: Strip placeholder `x-goog-api-key` in the scoped transport wrapper when `api_key` is empty, matching `AgentOSChatGemini.create` in `deep_model.py`.
