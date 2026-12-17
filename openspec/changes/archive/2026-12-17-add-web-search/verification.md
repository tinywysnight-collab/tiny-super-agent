# Web search verification

2026-12-17 · `codex/add-web-search` · `spec-driven`

## Final verification on 2026-12-17

| Dimension | Evidence |
| --- | --- |
| Completeness | All 7 tracked tasks and all 4 planning artifacts are complete. Three new requirements and one modification cover 10 scenarios. No removal or rename was requested. |
| Correctness | All 4 requirements and 10 scenarios have implementation and test evidence below. |
| Coherence | The catalog, version permissions, read-only receipts, localized editor and asynchronous provider calls follow the design and existing Worker conventions. |

| Requirement and scenarios | Implementation | Tests and casebook |
| --- | --- | --- |
| Configure built-in engine tools separately from the business tool catalog (3) | `src/agentos/api.py:175-182`, `src/agentos/store.py:262-267,311-313,1065`, `src/agentos/deep_execution.py:307-343`, `src/agentos/runtime.py:30-42` and `src/agentos/static/workspace.js:1284-1294` | WS-01, WS-07. Parent and child permissions, clarification and virtual files in `tests/test_deep_graph.py:57-242`. Pinned grants and plugin ownership in `tests/test_web_search.py:198-262,324-415`. Localized grant in `tests/acceptance_ui.py:937-954`. |
| Search the public web with evidence (2) | `src/agentos/web_search.py:114-189,286-316` | WS-02, WS-06. Official and lookalike domains, no eligible sources, limits and persisted evidence in `tests/test_web_search.py:55-96,418-456,514-523`. |
| Provide current weather and local time (3) | `src/agentos/web_search.py:231-309` | WS-03, WS-08. City, local clock, invalid location and offline keys in `tests/test_web_search.py:148-195,265-321,504-511`. |
| Isolate public lookups and handle failures (2) | `src/agentos/web_search.py:54-111,286-330` | WS-04 through WS-06. Proxy isolation, invalid arguments, provider errors, recovery and stream limits in `tests/test_web_search.py:98-146,198-253,458-502`. |

The expanded browser run exposed stale content hashes in the script and translation module URLs. Updating both references fixed `tests/acceptance_ui.py:1998-2015`. The final runs passed 292 automated tests and all 73 browser cases. Dependency sync, lint, strict type checks, build and strict OpenSpec validation passed. The archived casebook is identical to `testcases/add-web-search.md`.

An additional Chrome check used a fresh API, Worker and disposable PostgreSQL schema with a controlled model. With the search proxy unreachable, GMT, CET, EST and Asia/Singapore all matched the local clock and zone offsets. Shanghai returned `search_unavailable`. Restarting only the test Worker without that proxy restored real city resolution to Asia/Shanghai.

**Assessment — Passed.** No open critical issues, warnings or suggestions in the change. Model behavior remains outside the verified results. This test workspace has no dedicated live model credentials. The paid-model acceptance script, discretionary model tool selection and final citation wording were not run. The public search and weather endpoints were exercised independently with controlled model replies.

## Verification after the review fixes

All seven tasks passed their implementation checks. The [review](../../../../add-web-search.md) records the original findings and the PostgreSQL scope clarification. The [casebook](testcases.md) includes WS-01 through WS-08.

- **WS-01 through WS-05**. The focused browser tests passed. An isolated member received 403 when editing permissions. The previous thread had zero search receipts. A newly enabled Agent produced four successful receipts with a controlled model and live public services. Direct and proxied lookups covered documentation, Shanghai weather and Singapore time. The local test proxy observed only the three expected hosts. A failed proxy produced a safe error and direct access recovered.
- **WS-06**. A simulated page included a convincing source example in its excerpt. Neither the next model message nor the persisted receipt contained an eligible source. Split event streams completed without reading past the matching reply. Keepalives counted toward the byte limit. A live domain query returned Python documentation and a query restricted to an unmatched domain returned zero sources.
- **WS-07**. In disposable PostgreSQL schemas the Worker loaded a real wheel with the old ID, registered again and became eligible. Both publication states passed. The published version retained its conversion receipt. The separately authorized built-in returned a UTC clock receipt. A second digest could not take the old ID. No manual changes were made to live plugin data.
- **WS-08**. The offline tests resolved installed zone keys including GMT, CET and EST without constructing an HTTP client. A live Shanghai city lookup used geocoding after proxy recovery. Singapore and Asia/Singapore returned matching offsets.

The 37 search tests are included in the 292 passing tests in the full suite. Total coverage was 89% and search module coverage was 94%. One existing Pydantic field alias warning appeared in a PostgreSQL storage test. The three focused browser tests passed separately. Dependency sync, Ruff, strict mypy, package build, OpenSpec validation (13 items) and the Git whitespace check passed.

At this stage the model-dependent steps used controlled replies. The full browser suite and proxy outage checks ran later, as recorded above. All mutable automated test workspaces used temporary schemas in PostgreSQL `agentos_test`.

After regression passed, the idle local API and Worker restarted on PostgreSQL `agentos_dev`, schema `agentos`. The workspace returned 200, the anonymous tool catalog returned 401 and the managed Worker reported active with advancing heartbeats. The existing MCP process remained healthy.

## Initial verification before review

| Dimension | Evidence |
| --- | --- |
| Completeness | All four tasks completed. Three added requirements and one modified requirement mapped below. |
| Correctness | Ten scenarios covered through automated checks, a browser and public provider lookups with a controlled chat model. Live model selection and answer grounding were not verified. |
| Coherence | Uses the existing version grants, asynchronous business-tool dispatch, read-only receipt path and localized editor. No schema change or model credentials involved. |

### Initial implementation and case evidence

- **WS-01** covers “Configure built-in engine tools separately from the business tool catalog”. The catalog in `src/agentos/api.py` and grant checks in `src/agentos/store.py` expose one unchecked option. Worker dispatch in `src/agentos/runtime.py` and `src/agentos/deep_execution.py` retains the original Agent version and existing engine capabilities. The plugin registry rejects duplicate IDs. `tests/acceptance_ui.py` confirmed English and Simplified Chinese labels, tooltip, selection and persistence. A disposable member's edit was rejected with 403. In the isolated API and Worker run, the old thread had zero tool calls and the new one had four successful read-only receipts. Framework and plugin grant regressions passed.
- **WS-02** covers “Search the public web with evidence”. The web path in `src/agentos/web_search.py` retrieved official Python and FastAPI documentation. A real unmatched domain returned zero eligible results even when the upstream relaxed the requested restriction. Controlled tests cover JSON and event streams, deduplication, bounded excerpts, invalid URLs and subdomain boundaries. The model's choice of citation was not tested with a live LLM.
- **WS-03** covers “Provide current weather and local time”. The same module returned Shanghai conditions with source, temperature, local timestamp and UTC offset using English and Simplified Chinese city names. Singapore by city and IANA zone agreed to the second. An unknown city produced `search_location_not_found`. An offline IANA lookup and the second occurrence of a New York fall-back hour passed deterministic tests.
- **WS-04** covers direct access and optional proxy under “Isolate public lookups and handle failures”. Direct calls succeeded. An ephemeral loopback CONNECT proxy observed only the three allowed hosts for real searches, geocoding and weather. The controlled model used its own transport. Closing the proxy returned `search_unavailable`. Removing the setting restored direct service. No persistent proxy was set.
- **WS-05** covers invalid input, upstream faults and recovery under the same requirement. `tests/test_web_search.py` checked invalid overrides, timeout, redirects, HTTP 403 and 429, malformed data, oversized bodies, failed receipts and a subsequent successful search without a pending write.

### Initial checks

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 281 tests, 89% overall coverage and 93% for `src/agentos/web_search.py`. An existing Pydantic field alias warning occurred in the PostgreSQL storage tests.
- `uv run pytest tests/acceptance_ui.py -k 'builtin_search or published_tool_reaches_open_forms or plugin_management_is_read_only'` passed three tests. `openspec validate --all --strict` passed 13 items. `git diff --check` passed.

### Initial assessment

Implementation checks passed with no critical findings. The focused checks used temporary schemas in `agentos_test`. The full browser suite, a paid model request and `tests/acceptance.py` against a live model were not run. The public service calls used actual keyless endpoints. The acceptance steps that require a live model choosing arguments and composing cited answers in a browser remain unverified. The development services were left on their existing branch.

Exa limits keyless traffic and its text format can change. Open-Meteo's free service has non-commercial usage terms. Upgrade operators should check for legacy plugins called `web_search` before starting the new version.
