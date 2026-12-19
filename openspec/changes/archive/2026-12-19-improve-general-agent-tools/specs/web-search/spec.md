# Web search

## ADDED Requirements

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
