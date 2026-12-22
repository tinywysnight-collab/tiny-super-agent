# web-search Specification Delta

## ADDED Requirements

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

## REMOVED Requirements

### Requirement: Provide current weather and local time

**Reason**: Replaced by `Provide current weather and refer clock lookups to current_time` to eliminate duplicate clock schemas between `web_search(kind="time")` and offline `current_time`.
**Migration**: Use `current_time({"zone": "<IANA_zone>"})` for time lookups and `web_search({"kind": "weather", "query": "<city>"})` for weather lookups.
