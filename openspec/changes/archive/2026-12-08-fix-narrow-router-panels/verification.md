# Narrow Router panel re-verification

On 2026-12-08, `fix-narrow-router-panels` passed re-verification. The change fixed the invisible narrow Router panels found after `show-thread-members` was archived.

| Dimension | Verification result |
| --- | --- |
| Completeness | Both tasks were completed. All four scenarios of the modified `task-conversations` requirement were checked. |
| Correctness | Chrome covered direct entry and returning from a child thread. At 390px and 850px both headings were visible and only Task threads opened by default. Click, Enter and Space toggled the panels independently. Filters, cards and links followed their panel's state. |
| Coherence | Router and child threads share the narrow-screen panel layout and native disclosure controls. A new message or language change preserves the user's choices when redrawing the same view. Desktop retains its right sidebar. |

All four new browser regressions failed with the original styles because the Task threads heading had zero visible area, then passed after the fix. With 12 tasks in Chrome at 390×844 and 850×844, both headings remained fully visible with both panels open, and the composer accepted input. The desktop layout was also checked at 851px.

15 browser cases and 58 backend tests passed, with 92% backend coverage. Strict OpenSpec validation, Ruff, strict mypy and the package build passed. Ready for archive.

The regression is `test_narrow_router_panels` in `tests/acceptance_ui.py`. The styles are in `src/agentos/static/workspace.css`. [Change specification](specs/task-conversations/spec.md)

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 4 archived scenarios to 2 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/fix-narrow-router-panels.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review.
