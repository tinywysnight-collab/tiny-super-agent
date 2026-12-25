# Tasks: Replace Reinvented Runtime Wrappers and Fix Protocol Edge Cases

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`RRW-01` through `RRW-05`).

## 1. Model Layer BPE Tokenizer, Private-Import Removal, and Anthropic/Gemini Protocol Fixes (`RRW-01`)

- [x] 1.1 Replace `len(utf8)//4` in `wire_tokens()` with `tiktoken` (`cl100k_base`) BPE tokenization, remove the private `langchain.agents.factory._chain_async_model_call_handlers` import, stream request bodies through `_Httpx2CompatTransportBridge`, guard unsigned Anthropic `thinking` blocks and unsigned tool-continuation turns (`BUG-06`), and raise retryable `StreamFailure` on zero-output Gemini `MALFORMED_FUNCTION_CALL` across streaming and non-streaming modes (`BUG-07`) in `src/agentos/deep_model.py`; verify unit and multi-protocol tests pass (`RRW-01`).
- [x] 1.2 Replace manual `:generateContent` JSON/base64 dict assembly in `src/agentos/image_generation.py` with the official `google-genai` async SDK (`genai.Client` + `types.HttpOptions(httpx_async_client=...)` + `types.GenerateContentConfig`) while preserving keyless loopback transport compatibility, `imageSize` 400 retry, safety-block billing, and `tool_effects` deduplication; verify `tests/test_image_generation.py` passes (`RRW-02`).

## 2. Official Prometheus/OpenMetrics and OpenTelemetry SDK Exporters (`RRW-03`)

- [x] 2.1 Delete hand-rolled Prometheus/OpenMetrics string concatenation and label escapers in `src/agentos/observability_api.py` in favor of `prometheus-client` (`CollectorRegistry`, `GaugeMetricFamily`, `generate_latest`, and `openmetrics.exposition.generate_latest`), and replace hand-rolled OTLP resource/attribute builders and synchronous `flock` rotation in `src/agentos/telemetry.py` with `opentelemetry-sdk` resource normalization and `RotatingFileHandler`-backed export; verify `tests/test_observability.py` and `tests/test_watchdog_runtime.py` pass (`RRW-03`).

## 3. Vetted HTML, Shared Cursor, RFC 6570 URI Templates, DefusedXML, and DDL Digest Bootstrap (`RRW-04`, `RRW-05`)

- [x] 3.1 Replace `_VisibleHTMLTextExtractor(HTMLParser)` in `src/agentos/web_fetch.py` with `BeautifulSoup` boilerplate-aware extraction, extract shared `src/agentos/cursor.py` to remove duplicated HMAC pagination cursors from `src/agentos/context_tools.py` and `src/agentos/mcp_resources.py`, and replace the subset regex RFC 6570 parser in `src/agentos/mcp_resources.py` with `uritemplate`; verify `tests/test_web_fetch_and_evidence.py` and `tests/test_mcp_resources_and_images.py` pass (`RRW-04`).
- [x] 3.2 Replace regex DTD/ENTITY sniffing + `xml.etree.ElementTree` and hardcoded single-template `printersettings1.bin` SHA-256 in `src/agentos/sandbox_files.py` with `defusedxml.ElementTree`, streaming bounded archive reads, and template-independent printer-settings validation, replace the 76-entry `information_schema` column-tuple diff in `src/agentos/store_bootstrap.py` with deterministic DDL content-digest stamping (`agentos_schema_migrations`), register `tests/test_wheel_replacements.py` in `tests/qa_catalog.py`, and verify `ruff`, `mypy --strict`, and `scripts/qa.py affected` pass (`RRW-05`).

## Workflow follow-up

- Record `openspec/changes/replace-reinvented-runtime-wrappers/verification.md`, publish `testcases/replace-reinvented-runtime-wrappers.md` (`cmp -s`), and link it in `testcases/README.md` and `tests/qa_catalog.py`.
- Sync delta specs to `openspec/specs/`, validate with `openspec validate --specs --strict`, archive `replace-reinvented-runtime-wrappers`, and commit cleanly.
