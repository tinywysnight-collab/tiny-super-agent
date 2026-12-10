# Verification — workspace control refinement

**Date:** 2026-12-10. **Status:** verified.

## Browser and deployment evidence

After restoring the inline conversation controls, the full Chrome suite passed **72 tests** in 109.18 seconds and the five focused desktop, mobile and delegated-card checks passed in 10.08 seconds. The full suite ran using the live UI, an isolated FastAPI service and a disposable SQLite database for each test. The visual scenarios exercised 1440, 768 and 375 CSS pixels. The 375px model card received a final layout adjustment to keep the disclosure chevron beside the name and default badge. The corresponding control, mobile and asset regressions were replayed after that adjustment.

The ordinary reload check also ran against the existing service on port 5184 with its existing account and two Agents. The served stylesheet matched the checkout byte for byte. The earlier numbered URL could be reused across stylesheet edits. The document now references each stylesheet and module by a digest of its contents. On reload, real cards had a flex layout, no link underline and a tinted 42px initial tile. The read-only inspection did not start an Agent run.

| Cases | What was checked | Outcome |
| --- | --- | --- |
| UI-01–UI-04, UI-15 | Primary, secondary and utility actions, Edit and Cancel keyboard activation, original bright blue, sign-in, native selects, reachable icons, English and Chinese desktop/phone layouts | Passed |
| UI-05–UI-06 | Two distinct Agents, stable ID-based avatars on cards, bylines and mentions, model text, arrow-key selection, Escape and Enter, rename and draft preservation | Passed |
| UI-07 | Queued/running task badges and active Agent/thread/composer, live transition to finished, waiting and failure status labels, static reduced-motion indicator | Passed |
| UI-08 | Partial receipts, cache hits and misses, unknown vs known zero, priced and unpriced totals in list/thread/model views, localized usage | Passed |
| UI-09–UI-10 | Provider-neutral account menu, public Connections route, separate polling credential, connected and disconnected controls, Escape and keyboard-close focus return | Passed |
| UI-11–UI-12 | Accessible names, contrast, 32px/44px geometry, keyboard focus order, narrow navigation, locale, retained drafts and panel state | Passed |
| UI-13 | Two model connections, labelled default, collapsed identification, keyboard-opened editor and optional rates. Additional encrypted-key and bilingual selection regressions | Passed |
| UI-14 | Existing router hash route resolves to the localized Conductor. Sender, heading, tree, navigation and return link update while member-authored Router text stays intact | Passed |
| UI-16 | HTTP(S) links in member, assistant, external and coordinator text. Browser checks cover query strings, CJK punctuation, balanced parentheses, preserved text, inert markup, safe link attributes and avoidance of nested anchors. Delegated rendering uses the same message body function; connection URLs use the same escaping helper | Passed |
| UI-18 | Text-only reply disclosures in a thread and delegated card, plain Execution log shortcut, bilingual keyboard expansion and collapse, focus moved to the native log summary. The existing daily PR thread exposed transparent controls with zero glyphs and no border after a normal reload | Passed |
| UI-17 | Digest-based URL contract for entry assets and imported JavaScript, file contents served by the real API, live authenticated normal reload | Passed |
| UI-19 | Two signed-in members see green for their own messages and blue for their teammate. Agent answers, Conductor messages and delegated results have a soft gray surface. [Chrome screenshot from the shared thread](actual-authors.png). | Passed |
| UI-20 | The previous editor reproduced the generic validation alert with an API that rejects unrecognized definition fields. The updated editor saved both the explicit connection and the workspace default; each persisted after reopening. A separate run confirmed that advanced model settings still saved on the newer API. | Passed |

## Contrast

White text on the original primary blue (#0473ea) measures 4.52:1. Secondary blue text on its light fill measures 6.62:1. The blue outline against its tint measures 3.46:1. The neutral edge against white measures 3.99:1. The five avatar palettes range from 5.87:1 to 7.33:1. The focus ring against white measures 5.86:1. The destructive label against its tint measures 6.93:1. Chrome also checks visible focus and reduced motion.

## Review screenshots

- [Agents on desktop](actual-agents-1440.png) and [Agent commands](actual-agent-detail-1440.png).
- [Agent picker on mobile](actual-mention-375.png), [running thread](actual-thread-375.png) and [text-only disclosure](actual-text-controls-390.png).
- [Model connections](actual-models-375.png), [usage ledger](actual-usage-1440.png) and [connected polling dialog](actual-polling-375.png).

These repository images contain generated acceptance data. The daily-workspace screenshot was kept local. Automated tests exercised the UI paths; no human screen-reader listening session or real external provider write was needed for this UI change.

## Project checks

Locked dependency sync, Ruff, strict mypy, the project build, and strict OpenSpec validation passed. The integrated backend run passed 381 tests with 91% coverage. Browser evidence is independent of the backend harness acceptance.

## Final release verification

The UI-only checkout passed 70 Chrome tests and 287 backend tests with 91% coverage. Locked dependency sync, strict typing, lint and the wheel build passed. The project acceptance script received a real model receipt from local Qwen using a temporary API, Worker and fresh database. The integrated checkout passed 72 browser tests and the three focused compatibility checks. The daily service on port 5184 served the corrected script under its new content digest. Testing the model change used disposable agent records.
