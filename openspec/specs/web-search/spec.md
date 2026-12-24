# web-search Specification

## Purpose

Give authorized Agents read-only access to public web sources and current weather, while referring local clock lookups to `current_time`. Preserve source evidence with each lookup and keep network settings under Worker control.

## Requirements

### Requirement: Search the public web with evidence

The Worker SHALL provide one read-only `web_search` tool for an enabled Agent. Web queries MUST return at most five distinct HTTP or HTTPS sources with a title, URL, bounded excerpt and retrieval time. The tool SHALL treat retrieved content as untrusted data and SHALL support limiting results to a domain and its subdomains.

#### Scenario: Find official documentation
- **WHEN** the user requests Python zoneinfo documentation and the Agent searches with the domain `docs.python.org`
- **THEN** the result contains only matching sources, excludes lookalike domains and records the search on the originating run.

#### Scenario: No eligible sources
- **WHEN** no valid result matches the requested domain
- **THEN** the search returns an empty list without substituting unrelated evidence.

### Requirement: Isolate public lookups and handle failures

The tool MUST work without credentials or a proxy. The Worker SHALL restrict external requests to fixed providers, use an optional operator-controlled search proxy only for these requests, and bound response sizes and wait times. Model arguments MUST NOT override endpoints or proxy settings. External errors MUST NOT expose credential values or raw error pages.

#### Scenario: Direct access and optional proxy
- **WHEN** an operator starts a Worker with no search proxy, then tests a separate Worker with a search proxy
- **THEN** the first uses direct search requests and the second routes search through the specified proxy without changing model traffic or transmitting the proxy setting to the model.

#### Scenario: Invalid input or limited provider
- **WHEN** a query is blank, requests an endpoint override, or its provider times out, rejects the request, rate limits it or returns unreadable data
- **THEN** the Worker records a bounded failure with a safe reason, sends no request for invalid arguments, and can serve another query after recovery.

### Requirement: Fetch one public page with source evidence

An authorized Agent SHALL use `web_fetch(url)` to retrieve one public HTTP or HTTPS page as bounded plain text. A successful result MUST identify the original and final source, retrieval time, content type and truncation, with a title when available. Treat the response as untrusted data. Fetch and search MUST remain independently grantable.

#### Scenario: Read the source behind a search excerpt

- **WHEN** a member asks an Agent with both grants to search for a guide and check a detail present only in the linked page
- **THEN** the search and fetch have distinct receipts. The Agent can cite the final page and the detail beyond the excerpt. A search-only Agent never requests the page.

#### Scenario: Follow a safe redirect and report truncation

- **WHEN** an Agent with only Web fetch opens a direct URL that redirects to a long public HTML page
- **THEN** the result identifies both locations, omits scripts and styles, flags shortened text and makes no search or subresource requests. Page instructions cannot initiate a privileged action.

### Requirement: Constrain every public page request

The Worker MUST validate destinations before every connection including redirects, pin connections to approved public addresses, enforce size and time limits and send no credentials, cookies or caller-controlled headers. The tool SHALL reject nonpublic targets, unsupported responses and attempts to override its transport. Failures SHALL expose only safe reasons.

#### Scenario: Refuse a restricted destination before contact

- **WHEN** a request has an unsupported scheme, user information, disallowed port, mixed public and nonpublic DNS answers, changed destination at connection time or redirect to a restricted address
- **THEN** the restricted target receives no request and no response text is fabricated. Invocation cannot select a proxy, request method, body or headers.

#### Scenario: Recover after an unusable response

- **WHEN** an origin times out, exceeds the redirect or byte limit, returns a non-success status or serves an unsupported binary file
- **THEN** the failed receipt distinguishes the reason from a successful truncated page, omits raw response bodies and secrets, and a later authorized plain-text fetch can succeed.

### Requirement: Provide current weather and refer clock lookups to current_time

`web_search` SHALL support current weather lookups for a city, while local clock lookups for an IANA time zone SHALL be served exclusively by the offline `current_time` tool rather than `web_search`. Weather results MUST identify the resolved location, observation or model time with UTC offset, units, and data source. Passing `kind="time"` to `web_search` SHALL return a recoverable validation error directing the caller to `current_time`.

#### Scenario: Weather in a city

- **WHEN** the Agent requests current weather in Shanghai via `web_search`
- **THEN** a successful receipt identifies the city and shows current conditions, temperature in degrees Celsius, observation or model time, and a source link.

#### Scenario: Reject time lookups on web_search in favor of current_time

- **WHEN** a model call passes `kind="time"` to `web_search` for Singapore or `Asia/Singapore`
- **THEN** `web_search` sends zero network requests and returns a recoverable validation error instructing the model to call `current_time` for IANA clock lookups.

#### Scenario: Unknown location

- **WHEN** the location service cannot resolve the requested place for a weather lookup
- **THEN** the response identifies that no location was found and supplies no invented weather.

### Requirement: Resolve public web destinations under Worker control

The Worker SHALL use system DNS by default and allow an operator to select a fixed authenticated DNS-over-HTTPS service for direct search, weather and page requests. Every direct connection MUST retain the public-address policy. Tool arguments MUST NOT select a resolver. Resolver failures MUST NOT trigger a less restrictive retry.

#### Scenario: Explain a synthetic DNS refusal
- **WHEN** a direct search, weather lookup or page fetch receives a nonpublic DNS answer, including a synthetic address in the benchmarking range or its IPv4-mapped form
- **THEN** the Worker refuses the entire result before target contact, with no automatic external DNS lookup. Search retains `search_unavailable` and fetch retains `fetch_destination_denied`. Both receipts include the safe reason `dns_non_public`.
- **AND** the localized explanation identifies the Web tool and recommends checking Worker DNS. It never identifies a specific tunnel product from an address alone. A model failure, a port restriction or an upstream HTTP error does not receive this reason.

#### Scenario: Retrieve public information on a synthetic DNS network
- **WHEN** an operator opts in to encrypted DNS, the system resolver returns synthetic addresses and the selected resolver returns only valid public addresses for the requested destinations
- **THEN** an authorized Agent can retrieve sourced Beijing weather, search for public documentation and read a public HTML page with separate receipts, original host identity and existing content limits. No sandbox grant or startup is required.
- **AND** only validated public hostname lookups and fixed DNS protocol parameters go to the resolver. No caller URL path, search text, city parameter, credentials, cookies or conversation is forwarded as lookup metadata.

#### Scenario: Reject unsafe results and recover from resolver faults
- **WHEN** either address family contains a forbidden answer, a redirect leads to a restricted destination, or the encrypted lookup fails validation, times out or is incomplete
- **THEN** the affected destination receives no request. There is no fallback to another resolver or proxy. A valid empty family is allowed when the other is complete and public. Empty results in both families cause a lookup failure.
- **AND** a DNS timeout retains `fetch_timeout` or `search_timeout`. Other DNS service failures use `fetch_network_error` or `search_unavailable`. Both persist `reason=dns_lookup_failed`. Prohibited DNS addresses persist `reason=dns_non_public`. Reopening the receipt preserves only a recognized reason for the matching tool and error.
- **AND** DNS service failure is distinguishable from policy refusal and provider failure without exposing addresses, raw errors or query contents. A later valid lookup can succeed within its own budget.

#### Scenario: Preserve independent network policies
- **WHEN** an operator configures a search proxy and encrypted web DNS together, or an Agent tries to supply transport options
- **THEN** the explicit proxy continues to govern search and weather only. Fetch keeps its own direct validated path. Invalid overrides cause no network call. Cluster names ending in `.svc` or `.cluster.local` are refused before external resolution, including redirects or alias follow-ups. The setting never redirects model, plugin, cluster, offline clock or sandbox traffic.
- **AND** changing the single `web` capability group changes both Web tools together for new versions. Existing pinned threads keep their tools and the `conversation` group still governs `current_time`.

### Requirement: Read public JSON with the existing web fetch grant

An Agent with web_fetch SHALL be able to read a public UTF-8 `application/json` document as bounded untrusted text. The tool MUST preserve JSON syntax and values before any reported clipping, retain the source and retrieval metadata, and apply the same per-hop public destination, credential, size and time constraints as page reads. Tool receipts and trace diagnostics MUST omit response text and URL query values.

#### Scenario: Read a public forecast as JSON
- **WHEN** an authorized Agent fetches a public JSON forecast for Beijing
- **THEN** it can read daily high and low temperatures, current humidity and wind speed with their units, location context and times. The result reports application/json, untrusted text, retrieval time and truncation status. No sandbox permission is needed.

#### Scenario: Limit and reject unusable JSON safely
- **WHEN** a JSON document exceeds the text limit but stays within both byte limits
- **THEN** the result carries a bounded prefix and indicates truncation. A clipped prefix is never represented as a complete document.
- **AND** malformed or invalidly encoded JSON, incomplete compressed bodies or trailing compressed data, unsupported binary content, excessive wire or decoded sizes and nonpublic redirects yield safe errors without a response body. A later valid request remains available.
