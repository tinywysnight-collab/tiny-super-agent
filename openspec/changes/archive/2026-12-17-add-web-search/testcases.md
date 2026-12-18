# Web search manual acceptance

## Shared setup

Use a disposable schema in PostgreSQL `agentos_test` with API and Worker on the same schema. Follow `README.md` for initialization, using an unused loopback port such as 5198. Use a test administrator and a member, an approved tool-capable model, a browser and public example inputs. Leave proxy variables unset initially. Do not reuse development accounts, tokens or private queries. Use `tests/test_web_search.py` for deterministic upstream failures. Keep only redacted results and timestamps.

## WS-01 — Grant built-in web search to a new version

Prerequisites include the administrator, member and a fresh General Agent. Also covers “Inspect the configuration and the tools actually offered to the model” and “Run a short task with the pilot engine configuration”.

1. As the member, start a General Agent conversation with “Say hello.” Save the thread link.
2. As administrator open Agents, edit General Agent and verify one unchecked Web search option. Switch to Simplified Chinese. Check the localized label and tooltip, switch back and enable it. Save the version.
3. As the member request “Use web search to find Python zoneinfo documentation” in both the old thread and a new General Agent thread. Inspect the execution logs and tool list. Confirm the member cannot grant tools.
4. Run the plugin collision checks in `tests/test_web_search.py` with the disposable database.

Expect a search tool only on the new version and no search receipt on the old one. No wheel upload or MCP connection is needed. A wheel cannot replace the tool. Record versions, tool labels, available tools and receipts.

## WS-02 — Find official documentation and No eligible sources

Prerequisites include the enabled Agent and member from WS-01 with direct internet access.

1. In a new thread request “Use web_search with domain docs.python.org to find zoneinfo. Cite the source.” Inspect the tool arguments, timestamp and results.
2. Compare the cited URL to the official domain and check the receipt has at most five distinct links, titles and excerpts.
3. Repeat with domain `unmatched.invalid`. Check for an empty result when no sources match. Distinguish a provider failure from an empty result.

Record the run, matched domains, receipt size and answer citation. Reject unrelated domains or invented sources.

## WS-03 — Weather in a city, Local clock and Unknown location

Prerequisites include the member and enabled Agent with access to Open-Meteo.

1. Request “Use web_search in weather mode for Shanghai, give temperature, time and source.” Compare the matched country, current conditions, Celsius units and provider timestamp to the linked source.
2. Ask in Simplified Chinese for Singapore time. Request the same time using `Asia/Singapore`. Compare both to `TZ=Asia/Singapore date` within one minute, including the offset.
3. Ask for current weather with the city query `zzqnonexistentxyzz`. Check that the receipt has no fabricated conditions. Retry with Shanghai.

Record source links, zone, comparison times, no-match response and recovery.

## WS-04 — Direct access and optional proxy

Prerequisites include an operator and an isolated test Worker with a local HTTP CONNECT proxy that records destination hosts only. Use `tests/test_web_search.py` to check client construction without network access.

1. With no search proxy configured, run WS-02 and WS-03. Confirm the local proxy sees no connections.
2. Restart the test Worker with `AGENTOS_WEB_SEARCH_PROXY` set to the test proxy. Repeat the document and weather queries.
3. Check proxy destinations and inspect the browser tool catalog, model requests and receipts. Stop the proxy and retry. Remove the variable and restart the test Worker.

Expect only the search and weather services through the proxy, no model traffic or proxy credentials, and an explicit failure with no direct fallback while the configured proxy is down. Record destination hosts, error and recovery.

## WS-05 — Invalid input or limited provider

Prerequisites include the operator, test schema and controlled HTTP transports from `tests/test_web_search.py`.

1. Run `uv run pytest tests/test_web_search.py -v`. Inspect cases for blank input, proxy override, timeout, oversized response, malformed data and provider rejection.
2. Confirm invalid input sends no request. Compare the failed receipt with the synthetic provider error. Check it excludes raw response details and the next valid lookup succeeds.
3. With the member account repeat a valid search after restoring connectivity. Check the new receipt belongs to that run.

Record case names, safe failure codes and a successful retry. Never trigger a real quota failure intentionally.

## WS-06 — Confirm source boundaries and stream completion

Covers “Find official documentation”, “No eligible sources” and “Invalid input or limited provider”. Use the operator role, the isolated test setup and the controlled transports in `tests/test_web_search.py`.

1. Run `uv run pytest tests/test_web_search.py -v -k 'untrusted or ambiguous or advanced_search or event_stream'`. Inspect the example in which the only source is a guide from a different domain containing a sample Python URL.
2. Inspect the next model message and stored receipt. Both should have zero eligible sources. An unstructured response should produce a safe failure. A valid search envelope with no results should yield an empty list.
3. In the stream test confirm that a result split across chunks is delivered before any attempt to read beyond the complete matching event. The oversized keepalive test should fail safely.
4. Use the enabled Agent to repeat the official domain and no-match queries in WS-02. Record the test output, domains, receipt status and elapsed time.

## WS-07 — Upgrade with a pre-existing PostgreSQL plugin

Covers “Grant built-in web search to a new version”. Use an operator and the disposable PostgreSQL fixtures in `tests/test_web_search.py`. The fixture installs an isolated test wheel using the previous tool ID. Never edit live plugin tables for this case.

1. Run `uv run pytest tests/test_web_search.py -v -k 'legacy_plugin or web_search_is_reserved'`. Inspect the two publication states, the renewed Worker registration and the API catalog captured by the tests.
2. For a published plugin confirm the old Agent retains its original `web_search` grant and the time-zone wheel still converts the sample input to 20:00. For the pending plugin confirm the catalog hides the old grant before publication.
3. Confirm the independently granted `builtin:web_search` returns a UTC clock receipt, a different wheel cannot claim the old ID and the managed Worker can claim work.

Record both outcomes, the two tool IDs and the verified receipts. Clean workspaces should continue to use the single tool ID `web_search`.

## WS-08 — Offline named time zones

Covers “Local clock”. Use the enabled test Agent and a test Worker with an unavailable search proxy. The model must remain reachable through its normal connection.

1. Request current time in GMT, CET, EST and Asia/Singapore individually. Inspect arguments and observe that these exact installed keys require no search connection. Compare offsets with `TZ=GMT date`, `TZ=CET date`, `TZ=EST date` and `TZ=Asia/Singapore date`.
2. Remove the test proxy and request local time in Shanghai using the city name. Confirm geocoding supplies a matching place and timezone.
3. Run `uv run pytest tests/test_web_search.py -v -k 'offline_zone or named_zone or location_weather'`. Record timestamps, offsets and test results.
