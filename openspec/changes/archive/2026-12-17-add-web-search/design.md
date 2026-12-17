# Design

## Context

The catalog currently lists published wheels and MCP tools. The Worker routes enabled tools through the same version checks, read-only handling and receipt storage for parent and specialist Agents. The initial Agent inherits a legacy empty tool list.

## Goals / Non-Goals

Use one grant and one model-facing schema across model connections. Keep configuration out of browser inputs and reserve the tool ID. Page browsing, arbitrary URL fetches, cached search indexes, provider accounts and automatic grants are out of scope.

## Decisions

- Register a read-only definition for `web_search` separately from initial grants. Supply it to the existing authorized dispatch paths. Reserve the ID against new wheel registrations and guard against pre-existing plugin collisions so a grant cannot change meaning silently.
- Accept a required `query`, optional `kind` (web by default, weather or time) and optional web `domain`. Keep usage and source citation guidance on the definition. Share no conversation, tool credentials or provider keys with search services.
- Use the fixed [Exa public endpoint](https://exa.ai/mcp) for keyless web search. Use `web_search_advanced_exa` to obtain structured JSON results. Parse each URL from record metadata, enforce the host filter locally and never infer sources from text. Accept the first complete matching JSON-RPC response from an event stream within the cumulative byte limit. An HTML search page returned a bot challenge in a direct test.
- Prefer [Open-Meteo geocoding](https://open-meteo.com/en/docs/geocoding-api) and [current conditions](https://open-meteo.com/en/docs) to stale snippets for weather. Name the matched city. Use the Worker clock with IANA time zones, resolving city names through geocoding. Resolve exact installed zone keys before attempting geocoding, including names without slashes.
- Use an isolated async HTTP client with environment discovery disabled, no redirects, explicit size and time limits and optional `AGENTOS_WEB_SEARCH_PROXY`. Keep transport errors and upstream pages out of the model and receipts. Reuse the recoverable read-only tool failure path.

## Risks / Trade-offs

- Free services can throttle, change formats or be unreachable. Report failures explicitly. Record source and retrieval times. Document [Open-Meteo usage terms](https://open-meteo.com/en/terms).
- Public web text is untrusted. Preserve it as evidence and cap excerpts. Domain filtering cannot establish the truth of a claim.
- Ambiguous city matches use the top result. Return the resolved country and zone so a member can correct it.

## Migration Plan

If PostgreSQL already records a plugin with this ID, reserve its original name for the existing digest. Use the collision-free internal ID `builtin:web_search` for new built-in grants. Keep existing version permissions and receipts intact. Deploy compatible Workers and API before enabling the tool. No schema changes are needed. Remove grants for new tasks before rolling back and drain tasks pinned to search-enabled versions.
