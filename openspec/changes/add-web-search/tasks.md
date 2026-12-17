# Tasks

See the [manual casebook](testcases.md) for prerequisites, actions and evidence.

## 1. Keyless search
- [x] 1.1 Implement bounded domain-filtered web results, direct transport, optional proxy, timeouts and safe failures. Verify using controlled HTTP tests and an official documentation query (WS-02, WS-04, WS-05).
- [x] 1.2 Add current city weather and zone-aware time with source information. Verify city resolution, unknown places, offsets and live public examples (WS-03).

## 2. Agent integration
- [x] 2.1 Expose a localized opt-in tool, protect its identifier and wire read-only calls through the authorized Worker path. Verify API selection, pinned versions, plugin collisions, receipts and failure recovery with isolated tests (WS-01, WS-05).
- [x] 2.2 Document configuration and service limits in `README.md`, check both editor languages, run the project checks and record coverage and outstanding acceptance steps (WS-01 through WS-05).

## 3. Review corrections

- [x] 3.1 Use structured sources, check domain filtering through a Worker receipt and complete matching stream events without waiting for EOF. Verify using WS-06 and the official-domain checks in WS-02.
- [x] 3.2 Preserve pre-existing PostgreSQL tool ownership and verify both plugin publication states, old grants and new built-in calls with WS-07.
- [x] 3.3 Resolve installed time zone names locally before geocoding. Verify offline plain and regional keys and city fallback with WS-08.
