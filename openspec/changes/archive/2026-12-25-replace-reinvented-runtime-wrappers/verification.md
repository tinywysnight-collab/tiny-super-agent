# Verification Report: replace-reinvented-runtime-wrappers

### Summary

| Dimension | Status |
| --- | --- |
| Completeness | 5/5 tasks, 5 reqs |
| Correctness | 5/5 reqs covered |
| Coherence | Followed |

### Requirement & Scenario Mapping

1. **`model-connections` — Guard unsigned thinking continuations, retry malformed tool calls, and count BPE tokens**
   - Implemented in `src/agentos/deep_model.py:245-260` (persist Anthropic `thinking` replay blocks only when `signature` is non-empty), `src/agentos/deep_model.py:573-582` (`tiktoken` `cl100k_base` BPE tokenizer in `wire_tokens` and `get_num_tokens`), `src/agentos/deep_model.py:1237-1250` & `2872-2903` (zero-output Gemini `MALFORMED_FUNCTION_CALL` / `UNEXPECTED_TOOL_CALL` keeps `replayable=True` and raises `StreamFailure` across streaming and non-streaming paths), `src/agentos/deep_model.py:1814-1875` (`_Httpx1RequestStreamBridge` / zero-copy `_Httpx2CompatTransportBridge`), `src/agentos/deep_model.py:2488-2526` (auto-omit `thinking` on unsigned tool-continuation turns), and `src/agentos/deep_model.py:4383-4407` (public middleware composition replacing private `_chain_async_model_call_handlers`).
   - Verified by `tests/test_wheel_replacements.py` (`RRW-01`) and `tests/test_multi_protocol_runtime.py` (`10/10` passed).

2. **`image-generation` — Dispatch Gemini image requests through structured SDK payloads**
   - Implemented in `src/agentos/image_generation.py:310-405` & `1039-1350` using `google.genai.Client` (`genai_types.HttpOptions`, `genai_types.Part.from_bytes`, `genai_types.Part.from_text`, `genai_types.GenerateContentConfig`, `genai_types.ImageConfig`) over `_GeminiImageSdkTransport` with keyless header stripping, redirect blocking, `imageSize` 400 fallback retry, and corrupt-payload/safety-block billing preservation.
   - Verified by `tests/test_image_generation.py` (`18/18` passed, `RRW-02`).

3. **`observability` — Expose standards-compliant Prometheus, OpenMetrics, and OTLP exports**
   - Implemented in `src/agentos/observability_api.py:454-580` (`CollectorRegistry`, `GaugeMetricFamily`, `generate_latest`, and `prometheus_client.openmetrics.exposition.generate_latest`) and `src/agentos/telemetry.py:424-530` (`opentelemetry.sdk.resources.Resource.create`, `BoundedAttributes`, and `_FaultSafeJsonlRotatingHandler(RotatingFileHandler)`).
   - Verified by `tests/test_wheel_replacements.py`, `tests/test_observability.py`, and `tests/test_watchdog_runtime.py` (`11/11` passed, `RRW-03`).

4. **`http-mcp-connections` — Support RFC 6570 URI template expansion within advertised resource origins**
   - Implemented in `src/agentos/cursor.py:1-47` (shared `encode_cursor` / `decode_cursor` replacing duplicates in `src/agentos/context_tools.py` and `src/agentos/mcp_resources.py`), `src/agentos/mcp_resources.py:106-256` (`uritemplate.URITemplate` expansion and matching across path/query expressions with strict scalar, scheme, authority, and `..` validation), and `src/agentos/web_fetch.py:931-971` (`BeautifulSoup` `extract_visible_html`).
   - Verified by `tests/test_wheel_replacements.py`, `tests/test_web_fetch_and_evidence.py`, and `tests/test_mcp_resources_and_images.py` (`RRW-04`).

5. **`sandbox-workspaces` — Validate presentation XML safely and accept template-independent printer settings**
   - Implemented in `src/agentos/sandbox_files.py:30-165` (`defusedxml.ElementTree.fromstring` with `forbid_dtd=True, forbid_entities=True, forbid_external=True`, `_read_zip_member_bounded` stream cap, and bounded non-executable `printersettings*.bin` validation) and `src/agentos/store_bootstrap.py:44-245` + `src/agentos/schema.sql:1211-1215` (`_compiled_ddl_bundle` + `agentos_schema_migrations` `ddl_digest` stamp replacing the 76-item manual column tuple list).
   - Verified by `tests/test_wheel_replacements.py`, `tests/test_sandbox.py`, `tests/test_multi_agent_threads.py`, and `scripts/qa.py affected` (`72/72` passed including all 8 Chrome E2E smoke tests, `RRW-05`).

### Casebook Verification Summary

| Case ID | Execution Mode | Outcome | Notes |
| --- | --- | --- | --- |
| `RRW-01` | Automated (`tests/test_wheel_replacements.py`, `tests/test_multi_protocol_runtime.py`) | Pass | Unsigned thinking omitted on continuation; Gemini zero-output `MALFORMED_FUNCTION_CALL` retried; `tiktoken` active |
| `RRW-02` | Automated (`tests/test_image_generation.py`) | Pass | `google-genai` async client + `imageSize` 400 retry + safety billing verified across 18 integration tests |
| `RRW-03` | Automated (`tests/test_observability.py`, `tests/test_watchdog_runtime.py`, `tests/test_wheel_replacements.py`) | Pass | `prometheus-client` Prometheus `0.0.4` & OpenMetrics `1.0.0` (`# EOF`) and `opentelemetry-sdk` JSONL rotation verified |
| `RRW-04` | Automated (`tests/test_wheel_replacements.py`, `tests/test_web_fetch_and_evidence.py`, `tests/test_mcp_resources_and_images.py`) | Pass | `BeautifulSoup` boilerplate stripping, shared `cursor.py`, and `uritemplate` `{?ref}` + traversal guard verified |
| `RRW-05` | Automated (`tests/test_wheel_replacements.py`, `tests/test_sandbox.py`, `scripts/qa.py affected`) | Pass | `defusedxml`, forged ZIP header defense, custom `printersettings1.bin`, and `agentos_schema_migrations` verified; live external PowerPoint desktop rendering remains manual per `testcases/README.md` |

### Issues by Priority

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION**: None.

### Final Assessment

All checks passed. Ready for archive.
