# Verification of align-ui-with-super-agent-brand

## Standalone visual specification, 2026-12-10

The palette, gradients and responsive type scale are specified in `openspec/specs/workspace-branding/spec.md`. Chrome confirmed that visible level-one headings use the same system font stack as the body across seven views, two locales and phone and desktop layouts. The original product mark remains the only image requested during the login and Router identity check. All 53 browser cases and 260 backend tests passed, with 90% backend coverage.

## Final verification under the current UI acceptance criteria, 2026-12-09

**Pass.** All 26 tasks are complete. All 13 delta requirements and their 29 scenarios match the three main specs. The owner revised task 1.1 to use current screenshots and a full browser regression run. This decision closes the earlier historical comparison finding.

| Check | Evidence |
| --- | --- |
| Current appearance (BR-01 to BR-04) | Regenerated the 28 review screenshots. Reviewed login, Router and a thread at 390 and 1440 pixels in English and Simplified Chinese (12 captures). Sign-in controls, conversation metadata and composers fit, and phone navigation stays compact. The stylesheet has a single root token block and no colour literals in CSS declarations outside it. |
| Interaction and layout (BR-05 to BR-11) | The Chrome suite covered file selection and upload, phone disclosures and drafts, composer clearance, navigation with long task lists, sticky headings, empty filters and keyboard mention selection. See the linked evidence below. |
| Conversation timeline and message times (BR-12 and BR-13) | Chrome observed a follow-up move the older thread to the top without changing its publication time or the Router feed order. Message instants survived reload and language changes. Store and API tests exercised fresh writes, legacy event estimates, task-time fallback and delegated answer timestamps. A copy of the local database passed integrity and foreign-key checks with all 18 historical messages preserved; the live migration populated all 18 from run evidence. |
| Agent initials (BR-14) | Chrome checked a multi-tool Agent with a long Chinese name and an English Agent. Both rows exposed the complete accessible name, displayed a decorative initial, stayed within the phone viewport and retained selection by ID. [Phone mention menu](screenshots/agent-mentions-390.png) |
| Engineering | 50 Chrome cases passed; 243 backend tests passed with 92% coverage. Locked dependency sync, Ruff, strict mypy and strict OpenSpec validation passed. The casebook covers BR-01 through BR-14. Manual steps were assessed through browser automation, screenshots and API/SQLite integration checks. |
| Live GLM acceptance | Ran the browser acceptance script against a fresh temporary API, Worker and database. GitHub README reuse and explicit refresh passed; Shanghai weather returned to the original thread with weather receipt 3 and three model receipts. The unrelated turn added no GitHub read. |

The published casebook lives at `testcases/align-ui-with-super-agent-brand.md`. Earlier review entries below document the state at the time of each check.

## Scrolled task heading

BR-09 reproduced a task card painting over the sticky index heading and intercepting pointer input at 400 × 800. Chrome verified that the label, middle and chevron regions now resolve to the heading or its children. Clicking the heading collapsed the index in the current Router with the tree both open and closed. [Scrolled phone panel](screenshots/scrolled-task-heading-400.png)

## Narrow conversation tree

BR-08 reproduced the clipping with thirteen tasks on a 390 × 844 Router. Before the fix only 3.5 percent of the first conversation link was in view. Chrome checked the entire first link immediately after opening the tree, scrolled to the last link, opened its thread and confirmed the composer stayed on screen. Coverage includes Router at 375 × 667, 390 × 844 and 850 × 844, plus a phone thread with Members, Task threads and Conversation tree open together. [390-pixel screenshot](screenshots/expanded-conversation-tree-390.png)

## Phone workspace and thread reply verification

BR-06 and BR-07 passed in Chrome with isolated signed-in workspaces. The menu and task panels start closed on phones, both locales expose their controls, drafts survive toggling, and the 850-pixel Router retains its independent panels. The complete browser suite passed 39 cases. The backend suite passed 241 tests with 92% coverage. Locked dependency sync, Ruff and strict mypy passed.

The original focused thread field overlapped Send by 4 CSS pixels at a 390-pixel width. The composer now reserves a 10-pixel row gap, leaving 6 pixels below its focus outline. Chrome verified visible clearance, multiline input and submission at 390 and 1280 pixels. [Phone reply](screenshots/focused-reply-390.png) · [Desktop reply](screenshots/focused-reply-1280.png)

## Public identity verification, 2026-12-09

**Decision.** The independent Super Agent identity passed all 36 Chrome tests. The historical token-consolidation screenshot comparison in task 1.1 remains unverified.

| Check | Evidence |
| --- | --- |
| Original identity | The login page, all six signed-in views and the favicon use the new blue visor with its green spark. Product text and tab title read Super Agent in both locales. The adjacent mark has empty alt text. The SVG alone has a title. Blocking the mark leaves the name and composer usable. |
| Public assets | The new SVG is publicly accessible, and anonymous identity access returns 401. The wheel and source distribution contain the original SVG. The updated screenshots replace the internal pilot images. No third-party images, styles or fonts are fetched during the checked journeys. |
| Colours and accessibility | The workspace palette uses green actions, neutral surfaces and blue-green accents. The browser checks the green sign-in button, the green and blue Router header, status labels in both locales, text and boundary contrast, keyboard focus, and preserved thread and draft. |
| Plugin uploads | Tested keyboard and click selection, drag feedback, rejecting multiple files and invalid extensions, changing languages with a file selected, explicit single submission and clearing on success. A separate Chrome run dropped the example timezone wheel into the real API in an isolated database and verified its release entry. Ordinary members still have no upload control. |
| Engineering | The 241 backend tests passed with 92% coverage. Ruff, strict mypy on 18 source files, package build and strict OpenSpec validation passed. Reference colours and product branding remain local to the frontend. |
| Previous live integration | The isolated GLM-5.4 browser workflow completed an independent GitHub task during a weather question, resumed the original weather thread after Worker replacement, and verified saved-source reuse, explicit refresh and virtual-file receipts. Final identity and upload acceptance used Chrome with isolated local services. |

The original pre-token stylesheet and before screenshots remain unavailable. [Manual acceptance cases](testcases.md)

### Screenshots for review

| View | English desktop | Chinese desktop | English mobile | Chinese mobile |
| --- | --- | --- | --- | --- |
| Login | [en 1440](screenshots/en-1440-login.png) | [zh-CN 1440](screenshots/zh-CN-1440-login.png) | [en 390](screenshots/en-390-login.png) | [zh-CN 390](screenshots/zh-CN-390-login.png) |
| Router | [en 1440](screenshots/en-1440-router.png) | [zh-CN 1440](screenshots/zh-CN-1440-router.png) | [en 390](screenshots/en-390-router.png) | [zh-CN 390](screenshots/zh-CN-390-router.png) |
| Tasks | [en 1440](screenshots/en-1440-tasks.png) | [zh-CN 1440](screenshots/zh-CN-1440-tasks.png) | [en 390](screenshots/en-390-tasks.png) | [zh-CN 390](screenshots/zh-CN-390-tasks.png) |
| Thread | [en 1440](screenshots/en-1440-thread.png) | [zh-CN 1440](screenshots/zh-CN-1440-thread.png) | [en 390](screenshots/en-390-thread.png) | [zh-CN 390](screenshots/zh-CN-390-thread.png) |
| Agents | [en 1440](screenshots/en-1440-agents.png) | [zh-CN 1440](screenshots/zh-CN-1440-agents.png) | [en 390](screenshots/en-390-agents.png) | [zh-CN 390](screenshots/zh-CN-390-agents.png) |
| Editor | [en 1440](screenshots/en-1440-editor.png) | [zh-CN 1440](screenshots/zh-CN-1440-editor.png) | [en 390](screenshots/en-390-editor.png) | [zh-CN 390](screenshots/zh-CN-390-editor.png) |
| Plugins | [en 1440](screenshots/en-1440-plugins.png) | [zh-CN 1440](screenshots/zh-CN-1440-plugins.png) | [en 390](screenshots/en-390-plugins.png) | [zh-CN 390](screenshots/zh-CN-390-plugins.png) |

## Earlier verification before implementation

## Current checkout, 2026-12-09

**Return to apply.** The stylesheet already uses semantic tokens and the packaged application serves the supplied SVG. In Chrome the sign-in page and the signed-in navigation still rendered the original three-bar AgentOS mark. The login input border measured 1.79:1 against white. The change specifies 3:1 for control boundaries.

| Dimension | Review result |
| --- | --- |
| Completeness | OpenSpec reports 0/16 tasks checked. Six requirements and thirteen scenarios are present. The change has no English manual casebook or task-to-case mapping. The checkbox status understates the CSS and packaging work present in the checkout. |
| Correctness | All six requirements were investigated. Public serving, same-origin requests on the sampled views, and inclusion in the wheel have fresh evidence. Logo rendering and input contrast fail on the current UI. Approved brand values, the full accessibility matrix and behavior on the finished restyle are unverified. |
| Coherence | The static mount and shared token block follow the design. The shared brand renderer still emits the old mark. The stylesheet explicitly labels the palette as the previous AgentOS palette. There is no approved guideline version or dated brand sign-off in the change. |

## Requirement and scenario evidence

| Requirement | Observed behavior and remaining evidence |
| --- | --- |
| Show the product mark with the product name | The English and Simplified Chinese login pages each contained zero images inside the brand element. Router, Tasks, a thread, Agents, the Agent editor and plugin admin also contained zero. The product name renders. Logo loading, accessible name, narrow-screen placement and broken-image fallback await integration of the image in the [shared renderer](../../../../src/agentos/static/workspace.js#L479). |
| Serve brand assets from the workspace itself | In a disposable workspace, an unauthenticated GET of the SVG returned 200 and bytes identical to the repository asset. The protected identity endpoint returned 401. Chrome recorded no off-origin image, font or stylesheet requests on the inspected pages. The current UI does not request the SVG as part of rendering. The packaged artwork matched the file in that checkout. |
| Apply the approved brand palette and typography consistently | The stylesheet has one token block, zero hex color literals outside it, a system sans-serif stack and no Inter reference. The approved brand palette and typography are still open in [the design](design.md). Before/after captures and post-restyle clipping checks are missing. |
| Keep the restyled interface accessible | Chrome reported a login input border of RGB(180, 198, 185) on RGB(255, 255, 255), giving 1.79:1. Localized status text exists in the comparable card, row and header renderers. The six-status, two-locale matrix and contrast checks across all specified controls are outstanding. [Input styles](../../../../src/agentos/static/workspace.css#L123) |
| Show visible keyboard focus | The stylesheet has focus rules for specific controls, including the Router composer and panel summary. The required common focus treatment, measured indicator contrast and focus-order comparison across all listed controls have no matching regression. [Composer styles](../../../../src/agentos/static/workspace.css#L939) |
| Preserve workspace behaviour during the restyle | The 25 existing Chrome regressions passed against this checkout. They provide a baseline for language switching, drafts, navigation and task behavior. The suite has yet to exercise those scenarios with the product mark and final palette in place. |

## Open tasks and acceptance work

Each item below corresponds to an unchecked entry in the [implementation checklist](tasks.md). Packaging, the token scan and the general test suite have evidence that can be reused during apply.

| Task | Evidence needed to close the item |
| --- | --- |
| 1.1 | Retain the successful token scan and compare the specified before/after views. |
| 1.2 | Confirm the computed body font and the absence of font downloads, then reconcile the checklist. The system stack is present in source. |
| 2.1 | Render the supplied logo at both entry points and test its accessible name and loaded image in both locales. |
| 2.2 | Add the public-byte, protected-API and blocked-image browser regressions. The public-byte and API checks passed in the verification probe. |
| 2.3 | Check narrow login, Router and thread geometry with the rendered logo. |
| 2.4 | Record the successful package-content check and reconcile the checkbox. The wheel and source SVG matched byte for byte. |
| 3.1 | Implement the specified focus treatment and verify keyboard order and measured focus contrast. |
| 3.2 | Verify each of the six statuses in all three placements and both languages. |
| 3.3 | Add the computed contrast matrix, including the failing login input boundary. |
| 3.4 | Add the permanent asset-origin regression and repeat it with the brand renderer enabled. |
| 4.1 | Apply and identify the approved palette and typeface decision, then check every view against them. |
| 4.2 | Resolve failing pairs with the approved palette and rerun the contrast matrix. |
| 4.3 | Document the deployed logo, tokens and approved source in the project README. |
| 4.4 | Collect the 28 specified desktop/mobile, English/Simplified Chinese screenshots with the logo visible. |
| 5.1 | The shared engineering checks passed on this checkout. Repeat them on the completed implementation and record the final results. |
| 5.2 | Record the product owner's approval contact, decision and date for the name, logo and reviewed screenshots. |

During apply, prepare the English change-local manual casebook with its numbered scenarios and link the relevant case IDs from the task list. The 28-view manual review and product review have not been performed in this verification.

## Shared verification run on 2026-12-09

Locked dependency sync, Ruff, strict mypy (18 source files), the wheel and source distribution build, and strict OpenSpec validation all passed. The full backend suite passed 222 tests with 92% coverage. The existing Chrome regression suite passed 25 tests. The Chrome branding probe used an isolated local API and the supplied repository image. The generic suite ran against the current UI; the brand-specific checks to add are listed above.
