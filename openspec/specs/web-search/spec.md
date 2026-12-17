# web-search Specification

## Purpose

Give authorized Agents read-only access to public web sources, current weather and local time. Preserve source evidence with each lookup and keep network settings under Worker control.

## Requirements

### Requirement: Search the public web with evidence

The Worker SHALL provide one read-only `web_search` tool for an enabled Agent. Web queries MUST return at most five distinct HTTP or HTTPS sources with a title, URL, bounded excerpt and retrieval time. The tool SHALL treat retrieved content as untrusted data and SHALL support limiting results to a domain and its subdomains.

#### Scenario: Find official documentation
- **WHEN** the user requests Python zoneinfo documentation and the Agent searches with the domain `docs.python.org`
- **THEN** the result contains only matching sources, excludes lookalike domains and records the search on the originating run.

#### Scenario: No eligible sources
- **WHEN** no valid result matches the requested domain
- **THEN** the search returns an empty list without substituting unrelated evidence.

### Requirement: Provide current weather and local time

The same tool SHALL support current weather for a city and local time for a city or IANA time zone. Results MUST identify the resolved location or zone, time with UTC offset and data source. A weather receipt MUST include units and the time for which the conditions apply.

#### Scenario: Weather in a city
- **WHEN** the Agent requests current weather in Shanghai
- **THEN** a successful receipt identifies the city and shows current conditions, temperature in degrees Celsius, observation or model time and a source link.

#### Scenario: Local clock
- **WHEN** the Agent requests current time for Singapore or `Asia/Singapore`
- **THEN** it receives a timestamp for the resolved zone using the current clock and applicable UTC offset.

#### Scenario: Unknown location
- **WHEN** the location service cannot resolve the requested place
- **THEN** the response identifies that no location was found and supplies no invented weather or time.

### Requirement: Isolate public lookups and handle failures

The tool MUST work without credentials or a proxy. The Worker SHALL restrict external requests to fixed providers, use an optional operator-controlled search proxy only for these requests, and bound response sizes and wait times. Model arguments MUST NOT override endpoints or proxy settings. External errors MUST NOT expose credential values or raw error pages.

#### Scenario: Direct access and optional proxy
- **WHEN** an operator starts a Worker with no search proxy, then tests a separate Worker with a search proxy
- **THEN** the first uses direct search requests and the second routes search through the specified proxy without changing model traffic or transmitting the proxy setting to the model.

#### Scenario: Invalid input or limited provider
- **WHEN** a query is blank, requests an endpoint override, or its provider times out, rejects the request, rate limits it or returns unreadable data
- **THEN** the Worker records a bounded failure with a safe reason, sends no request for invalid arguments, and can serve another query after recovery.
