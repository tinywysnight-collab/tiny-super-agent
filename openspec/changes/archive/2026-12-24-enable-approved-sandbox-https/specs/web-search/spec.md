# Spec Delta

## ADDED Requirements

### Requirement: Read public JSON with the existing web fetch grant

An Agent with web_fetch SHALL be able to read a public UTF-8 `application/json` document as bounded untrusted text. The tool MUST preserve JSON syntax and values before any reported clipping, retain the source and retrieval metadata, and apply the same per-hop public destination, credential, size and time constraints as page reads. Tool receipts and trace diagnostics MUST omit response text and URL query values.

#### Scenario: Read a public forecast as JSON
- **WHEN** an authorized Agent fetches a public JSON forecast for Beijing
- **THEN** it can read daily high and low temperatures, current humidity and wind speed with their units, location context and times. The result reports application/json, untrusted text, retrieval time and truncation status. No sandbox permission is needed.

#### Scenario: Limit and reject unusable JSON safely
- **WHEN** a JSON document exceeds the text limit but stays within both byte limits
- **THEN** the result carries a bounded prefix and indicates truncation. A clipped prefix is never represented as a complete document.
- **AND** malformed or invalidly encoded JSON, incomplete compressed bodies or trailing compressed data, unsupported binary content, excessive wire or decoded sizes and nonpublic redirects yield safe errors without a response body. A later valid request remains available.
