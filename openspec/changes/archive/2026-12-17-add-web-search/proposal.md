# Proposal

## Why

An Agent needs current public evidence for questions about documentation, weather and local time. Administrators should be able to grant search without installing a package, connecting a server, obtaining a key or configuring a proxy.

## What Changes

- Add one read-only, opt-in `web_search` tool to the Agent editor in both interface languages. Keep existing versions and default grants unchanged.
- Retrieve public web results with source links, support focused official-domain searches, and provide timestamped current conditions and local clocks.
- Support an optional search-only Worker proxy. Use fixed keyless sources, bounded requests and explicit errors when sources are unavailable.

## Capabilities

### New Capabilities
- `web-search` provides keyless evidence for web, weather and time lookups.

### Modified Capabilities
- `agent-configuration` includes platform-provided business tools alongside published wheels and configured MCP tools.

## Impact

The catalog, Agent validation, Worker tool dispatch, plugin ID reservations, editor translations, tests and deployment guide change. External services receive public query text or places as needed. No database migration, user-installed tool, model vendor binding or change to the Router is required.
