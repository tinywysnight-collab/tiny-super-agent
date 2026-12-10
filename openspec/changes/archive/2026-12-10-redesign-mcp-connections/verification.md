# Verification of the MCP Connections UI

Verified on 2026-12-10 using Chrome and an isolated workspace.

| Dimension | Result |
| --- | --- |
| Completeness | All six tasks, one requirement and three specified scenarios covered. |
| Correctness | CON-01 through CON-04 passed. No unresolved findings. |
| Coherence | Layout, server-specific actions, role enforcement, bilingual labels, draft lifecycle and result placement match the design. |

## Scenario evidence

- CON-01 verified keyboard activation and focus, the GitHub preset, cancellation and successful registration. The card rendered the endpoint, authentication, connection state, account and tool count. The separate Sync dialog opened and closed.
- CON-02 exercised a delayed catalog refresh, initial addition, unchanged catalog, replacement, failure and retry. Chrome verified that the refresh icon animates inside the disabled, accessible busy button and stops after completion. The status region remains empty while pending and displays the final result. Reduced motion disables rotation.
- CON-03 verified a populated server list at a width of 390 CSS pixels with the Simplified Chinese form. The member could access personal GitHub authorization and Sync settings. Only the administrator saw registration and discovery.
- CON-04 verified that a same-page redraw preserves the OAuth draft across a language switch and another server's refresh, while cancel and navigation clear it. The client secret control remains masked.

The implementation is in `src/agentos/static/mcp.js`, `workspace.js`, `workspace.css` and `strings.js`. The server and member boundaries are enforced in `src/agentos/mcp_api.py`. Chrome regressions are in `tests/acceptance_ui.py`.

## Corrections and rerun

The first verification found untranslated authentication fields in the Chinese form. A failing browser regression reproduced the issue. Apply corrected the labels, incorporated the requested in-button spinner and reran the scenarios.

An isolated export of the exact staged implementation passed 62 browser tests and 287 backend tests at 91% coverage. Ruff, strict mypy and the package build passed on that export. The full development workspace also passed 314 backend tests. Tests used controlled credentials and catalog responses. No writes to GitHub repositories were necessary for the UI checks.

All checks passed. Ready for archive.
