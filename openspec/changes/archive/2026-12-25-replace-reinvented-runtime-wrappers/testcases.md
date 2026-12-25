# Reinvented runtime wrapper consolidation and protocol fixes manual acceptance

Use the isolated disposable PostgreSQL schema setup in `testcases/README.md` (`agentos_test` with a fresh `AGENTOS_QA_SCHEMA`, leaving `agentos_dev` and `agentos_uat` untouched) and local stubs (`tests.protocol_stub` and `tests/mcp_fixture.py`).

## Prerequisites and roles

- Accounts: `owner` (`admin=true`).
- Services: API on `http://127.0.0.1:5194`, Worker against the same `AGENTOS_DB`, `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980`, and `uv run python tests/mcp_fixture.py --port 5190`.

---

## `RRW-01` — Anthropic unsigned tool-continuation thinking guard, Gemini malformed-call retry, and CJK BPE token estimation

- **Spec scenario**: `model-connections` (*Continue after an unsigned assistant tool call and retry a zero-output malformed tool call*).
- **Role**: `owner`.
- **Steps**:
  1. Run a two-turn tool task on an Anthropic Messages connection where Turn 1 executes a tool without a signed `thinking` block (e.g., cross-protocol failover or low headroom) and Turn 2 resumes with `reasoning_effort="high"`.
  2. Configure a Gemini connection (`streaming=True` and `streaming=False`) against a stub returning `finishReason="MALFORMED_FUNCTION_CALL"` with zero emitted parts on Attempt 1 and a clean reply on Attempt 2.
  3. Estimate tokens via `wire_tokens` for a 2,000-character Simplified Chinese prompt.
- **Expected results**:
  - Turn 2 omits `"thinking"` on the wire so Anthropic accepts the tool continuation without HTTP 400, and unsigned `thinking` blocks are never persisted for replay.
  - Both streaming and non-streaming Gemini adapters classify zero-output `MALFORMED_FUNCTION_CALL` as retryable (`replayable=True`), retry Attempt 2, and deliver the clean reply rather than finishing empty.
  - `wire_tokens` uses `tiktoken` BPE tokenization rather than `len(utf8)//4`.
- **Evidence to record**: Turn 2 wire request keys (`thinking` omitted), `run_model_requests.count` (`2`), and completed assistant reply.

---

## `RRW-02` — Official `google-genai` SDK image generation and `imageSize` 400 retry

- **Spec scenario**: `image-generation` (*Generate and retry an image request without hand-assembled wire JSON*).
- **Role**: `owner`.
- **Steps**:
  1. Bind an `image` Gemini connection against `http://127.0.0.1:18980` configured to reject `imageSize` with HTTP 400 on the first request and return a valid PNG + `usageMetadata` on the second request.
  2. Invoke `generate_image(prompt="Clean isometric server rack", aspect_ratio="16:9", size="2K")` with an attached PNG reference image.
- **Expected results**:
  - `google.genai.Client` dispatches the request over the pinned HTTP transport, retries once without `imageSize` while retaining `aspectRatio` and the reference image, records `2` physical `run_model_requests` and `1` `image_calls_reserved` slot, and saves the generated PNG under `/generated/main/`.
- **Evidence to record**: `thread_files` generated row ID, `model_calls` token usage, and `run_model_requests.count`.

---

## `RRW-03` — `prometheus-client` metrics exposition and `opentelemetry-sdk` rotated JSONL export

- **Spec scenario**: `observability` (*Scrape negotiated metrics and rotate OTLP JSONL exports cleanly*).
- **Role**: `owner`.
- **Steps**:
  1. Scrape `GET http://127.0.0.1:5194/metrics` with `Accept: text/plain` and with `Accept: application/openmetrics-text; version=1.0.0`.
  2. Set `AGENTOS_OTEL_LOG_DIR` with `AGENTOS_OTEL_LOG_MAX_BYTES=2048` and `AGENTOS_OTEL_LOG_BACKUPS=2`, execute two multi-turn runs containing synthetic credentials in tool outputs, and inspect `<dir>/traces.jsonl*` and `<dir>/logs.jsonl*`.
- **Expected results**:
  - Default scrape returns Prometheus `0.0.4` text and OpenMetrics scrape returns `application/openmetrics-text; version=1.0.0` ending with `# EOF`, both exposing all 12 `agentos_*` gauge families with properly escaped labels.
  - Every line in `traces.jsonl*` and `logs.jsonl*` is valid OTLP JSON (`resourceSpans` / `resourceLogs`) rotated within 2 backups with `[REDACTED]` replacing all synthetic credentials.
- **Evidence to record**: `curl -i` headers/tail of `/metrics` in both formats and rotated file listing.

---

## `RRW-04` — `BeautifulSoup` HTML extraction, shared HMAC cursors, and `uritemplate` RFC 6570 expansion

- **Spec scenario**: `http-mcp-connections` (*Read an advertised RFC 6570 resource template and reject origin or traversal escapes*).
- **Role**: `owner`.
- **Steps**:
  1. Call `web_fetch` against an HTML page containing `<script>`, `<style>`, `<nav>`, `<footer>`, and `<main><article>` content.
  2. Paginate `tool_search` and `list_mcp_resources` across two pages, then attempt to replay a `tool_search` cursor inside `list_mcp_resources`.
  3. Advertise an MCP resource template `docs://repo/{owner}/{name}{?ref}` and invoke `read_mcp_resource` with `{"owner": "agentos", "name": "guide", "ref": "main"}` and then with `{"owner": "..", "name": "etc"}`.
- **Expected results**:
  - `web_fetch` returns clean `<article>` text stripped of script/style/navigation boilerplate.
  - Valid cursors advance smoothly while cross-tool/cross-scope cursor replay fails with `invalid_cursor`.
  - Valid RFC 6570 arguments expand via `uritemplate` to `docs://repo/agentos/guide?ref=main`, while `..` or authority-altering inputs fail closed with HTTP 422 (`invalid_resource_template_args`).
- **Evidence to record**: Extracted `web_fetch` snippet, expanded MCP resource URI receipt, and `invalid_resource_template_args` error receipt.

---

## `RRW-05` — `defusedxml` PPTX verification, non-default printer settings, and DDL digest schema bootstrap

- **Spec scenario**: `sandbox-workspaces` (*Export a presentation with non-default printer settings and reject XML entity payloads*).
- **Role**: `owner`.
- **Steps**:
  1. Validate a `.pptx` archive containing a non-default 2 KiB `ppt/printersettings/printersettings1.bin` via `verified_output("deck.pptx", data)`, then test a `.pptx` containing an XML `<!DOCTYPE foo [<!ENTITY xxe "bar">]>` header and a `.pptx` with a forged small `ZipInfo.file_size` over a `>10 MiB` stream.
  2. Run `uv run agentos init` twice against the same schema and inspect `agentos_schema_migrations`.
- **Expected results**:
  - The valid `.pptx` with non-default printer settings passes validation, while both the XML entity archive and the forged-size archive fail closed (`422 invalid_pptx`).
  - The first `agentos init` applies DDL and records `ddl_digest` in `agentos_schema_migrations`; the second pass matches `ddl_digest` idempotently without scanning 76 hardcoded column tuples.
- **Evidence to record**: `verified_output` digest/MIME metadata, rejection error codes, and `SELECT ddl_digest FROM agentos_schema_migrations`.
