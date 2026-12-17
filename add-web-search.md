# Code review of add-web-search

2026-12-17 · `codex/add-web-search` · working tree against `28a8084`

**Current decision — All four findings are resolved for the supported PostgreSQL deployment.** The user clarified that SQLite is no longer in use. WS-R2 now covers startup and grant ownership in PostgreSQL. The SQLite importer was left untouched.

## Resolution on 2026-12-17

| Finding | Resolution | Regression evidence |
| --- | --- | --- |
| WS-R1 | Only structured provider results can supply source URLs. The Worker applies the domain check to each source. | [Model input and saved receipt](tests/test_web_search.py#L418) |
| WS-R2 | An existing PostgreSQL plugin retains its ID and grants. Built-in search requires a separate grant in that case. Only the original plugin digest may reload. | [Published and pending plugin cases](tests/test_web_search.py#L324) |
| WS-R3 | The first complete matching response ends the stream read. Keepalives count toward the byte limit. | [Chunked stream and size limit](tests/test_web_search.py#L458) |
| WS-R4 | Installed time zone names resolve locally before any search client is opened. Cities still use geocoding. | [Offline zone keys](tests/test_web_search.py#L504) |

The [verification report](openspec/changes/archive/2026-12-17-add-web-search/verification.md) records the regression results, live public lookups and remaining live model checks.

## Original review before fixes

This is a single review of the [implementation](src/agentos/web_search.py) against the [change](openspec/changes/archive/2026-12-17-add-web-search/proposal.md). All four findings were reproduced locally. The service responses below were controlled fixtures.

## P1 · WS-R1 · Web content can become a false official citation

[Record parsing and host filtering](src/agentos/web_search.py#L129) split an entire provider text block wherever two consecutive lines start with `Title:` and `URL:`. The same text format can occur inside ordinary examples in the page highlights. Filtering happens after this split.

I returned one page from `other.example` containing an example record with a URL on `docs.python.org`. With that official domain selected, the Worker dropped the actual source and kept the example as a standalone result. The next model turn received it, and the thread showed a completed tool receipt containing only the example. The provider had returned no document from the requested site.

Preserve a provider-confirmed boundary and URL for each source, using structured fields or independently supplied source metadata when available. If the provider exposes only ambiguous text, fail closed for strict domain selection. Add a Worker regression where a normal excerpt contains a multi-line record example. Check both the next model message and persisted receipt for absence of the spurious source.

## P1 · WS-R2 · Superseded import scope — Import can commit a workspace that fails on startup

[SQLite import](src/agentos/sqlite_import.py#L788) initializes only the schema and [copies plugin IDs](src/agentos/sqlite_import.py#L1231). The [new collision guard](src/agentos/store.py#L304) runs later during [normal API and Worker startup](src/agentos/main.py#L72). It also matches unpublished tools.

I imported a synthetic version 4 SQLite snapshot with an unpublished wheel owning `web_search` into a disposable PostgreSQL schema. Import reported success with four inserted rows. Calling `Store.initialize()` then raised the legacy plugin error. The conflicting row was still committed. The [current test](tests/test_web_search.py#L314) covers startup rejection only.

Keep the guard against silently reassigning grants. Check for collisions during import preflight, before writing any workspace rows. Give existing installations an actionable migration path that preserves the original grants and receipts. Test both published and unpublished collisions and confirm a failed import leaves no workspace rows.

## P2 · WS-R3 · A complete search can time out while the stream stays open

[Response handling](src/agentos/web_search.py#L76) drains the entire HTTP response before looking for JSON-RPC messages. A simulated event stream returned a full matching result immediately and then sent one comment per second. The lookup returned `search_timeout` after 15 seconds.

Parse complete SSE events incrementally inside the byte and time limits. Close the stream as soon as the matching final response arrives. Add a test with multiple chunks and an open connection after the final event.

## P2 · WS-R4 · Some valid time zone queries incorrectly require the network

[Clock dispatch](src/agentos/web_search.py#L271) accepts only names containing a slash or exactly `UTC` as local zone keys. The installed time zone database resolved `GMT`, `CET` and `EST` directly. The tool sent each to geocoding and returned `search_location_not_found` when the city lookup returned no match. This contradicts the [offline clock behavior](README.md#L93).

Resolve supported IANA keys locally first, with a documented choice for names that can also be cities. Test plain zone names with an unavailable proxy and assert zero network requests. Preserve ordinary city lookup.

## Original verification scope

- 62 tests passed across `test_web_search.py`, `test_retired_demo_tools.py`, `test_worker_plugins.py`, `test_rollouts.py`, `test_delegation_runtime.py` and `test_deep_graph.py`.
- The focused probes used HTTP fixtures, a controlled chat model and disposable schemas in `agentos_test`. No live provider traffic was needed. The probes establish how the implementation handles these inputs, not their prevalence in live responses.
- `openspec validate add-web-search --strict` and `git diff --check` passed. No implementation or service settings changed. The additional cases have not been added to the committed test suite.
