# Thread members and panels verification

2026-12-08, `show-thread-members`. All 3 tasks checked off at archive were complete. A post-archive verification found 1 discrepancy in Router on narrow screens, documented below.

| Acceptance scenario | Verification evidence |
| --- | --- |
| View members and the creator on desktop | The creator and invitee opened the same thread. Both saw the creator label and the participants. The members section appeared above Task threads. Only the creator saw the invite button with a leading icon. |
| Update the member list after an invitation | Another open window displayed the colleague's username before their first message. API tests confirmed that repeating an invitation produced a single list entry and that an uninvited account received a 404 when reading thread details. |
| View members on a narrow screen | At 390px wide in Chrome, the tester could view members and open the invite dialog while the conversation input remained visible. |
| Open Router or a task thread for the first time | By default, Router expanded only Task threads and the thread expanded only its members panel. Collapsing Task threads hid the filters and cards. |
| Toggle panels independently | Enter, Space and a click each toggled the corresponding panel. At 390px wide the three collapsed headings occupied 118 CSS px in total and each could still expand. The page had no horizontal overflow at 641px or 850px. |
| Preserve panel choices when the conversation redraws | All three panels kept the user's chosen state after a real-time reply arrived and after switching to Simplified Chinese. |

Reading members reused the workspace and participation checks for the thread. The UI fetched the latest details through the existing subscription, used native disclosure controls and restored the current view's control states when redrawing. See `tests/test_invite_api.py` for API regressions and `tests/acceptance_ui.py` for desktop, multi-window and narrow-screen regressions.

At archive, 58 backend tests and 11 Chrome cases passed. Backend coverage was 92%. Ruff, strict mypy, JavaScript syntax checks and the package build passed.

## Post-archive verification (2026-12-08)

| Dimension | Result |
| --- | --- |
| Completeness | 3/3 tasks checked off. The 2 requirements and 6 scenarios were synced to the main specs. |
| Correctness | Members and invitations met the spec. Panel collapse passed on desktop and in narrow-screen threads. Narrow-screen Router needed a fix. |
| Consistency | Member reads used the thread permission check, and list updates reused the existing subscription. The UI used native disclosure controls. CSS hid those controls in narrow-screen Router. |

**Open issue (WARNING).** On first entering Router in Chrome at 390px or 850px wide, neither the Task threads nor the Conversation tree heading was visible, and the task filters were inaccessible. All three were visible at 851px. The Task threads element had the `open` attribute, but the narrow-screen rule in `src/agentos/static/workspace.css` hid its parent `.inspector` and restored it only in task threads. This conflicts with the visible default state in the “Open Router or a task thread for the first time” scenario of `openspec/specs/task-conversations/spec.md`.

The recommended fix was to display both headings in narrow-screen Router, expand Task threads by default and expose its filters. Add assertions in `tests/acceptance_ui.py` that the panels are visible and can toggle both on first entering narrow-screen Router and after returning from a thread.

During re-verification, 58 backend tests and 11 existing browser cases passed. Backend coverage was 92%. All 4 main specs passed strict OpenSpec validation. The existing narrow-screen case checked only that the members section disappeared on return to Router. An additional browser check reproduced the issue above.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 6 archived scenarios to 2 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/show-thread-members.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review.
