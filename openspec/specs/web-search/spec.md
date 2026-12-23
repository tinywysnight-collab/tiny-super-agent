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
