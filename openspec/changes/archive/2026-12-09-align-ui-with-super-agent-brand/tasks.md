# Tasks

The pilot uses an original mark and the Super Agent palette.

## 1. Design tokens and current UI acceptance

- [x] 1.1 Merge the two `:root` blocks in `src/agentos/static/workspace.css` into one block of role-named tokens (`--color-primary`, `--color-primary-strong`, `--color-accent`, `--color-surface`, `--color-surface-alt`, `--color-text`, `--color-text-muted`, `--color-line`, `--color-success`, `--color-warning`, `--color-danger`, `--color-focus`, `--font-sans`). Verify that CSS colour literals are confined to the token block. Review current login, Router and thread screenshots at desktop and phone widths in both locales, and run the complete Chrome regression suite. See BR-02.
- [x] 1.2 Set `--font-sans` to the system sans-serif stack and remove the unused Inter reference. Verify the computed `font-family` of the body is the system stack and no font request is made.

## 2. Original product mark

- [x] 2.1 Render the original Super Agent SVG and readable name on login and in navigation. Use the local SVG as the favicon. Verify both locales.
- [x] 2.2 Verify that the public product SVG matches the local file, an unknown asset returns 404, protected identity returns 401, and the name remains usable if images are blocked.
- [x] 2.3 Fit the logo and product name to narrow screens. Add a mobile-viewport browser test on the login page, Router and a thread asserting no horizontal overflow and that the logo does not overlap the reply box or panel headings.
- [x] 2.4 Build the distribution and verify that its original Super Agent SVG matches the source.

- [x] 2.5 Add a localized, keyboard-accessible wheel drop area with explicit upload and cover selection, rejection and submission in Chrome. See BR-05.

## 3. Focus, status labels and asset origin

- [x] 3.1 Add one `:focus-visible` rule for links, buttons, inputs, textareas, selects, `summary` and `[tabindex]` using `--color-focus`. Give the Router composer a focus indicator that meets 3:1 in place of the textarea's `outline: 0` and the current light border. Add a browser test that tabs through the login form, navigation, a task card, panel headings, the reply box, question options and the invite dialog, asserting each focused element shows an outline or border change and that the focus order matches the order before this change.
- [x] 3.2 Add a browser test that each status (queued, running, waiting, awaiting children, completed, failed) shows its localized text label on the task card, the task-list row and the thread header, in both locales.
- [x] 3.3 Add a contrast check to the browser tests that computes WCAG ratios from computed styles for body text, muted text, links, primary and secondary buttons, inputs, each status label, the error notice and the focus indicator, asserting 4.5:1 for normal text and 3:1 for large text, control boundaries and focus. Record any pair that fails with today's colours as input to 4.2.
- [x] 3.4 Add a browser test that records network requests while visiting the login page, Router, task list, a thread and the Agent editor, and fails if any image, font or stylesheet request goes to another origin.

## 4. Brand palette and typeface

- [x] 4.1 Apply the workspace palette and document its colour values. Use local font fallbacks and verify the rendered colours.
- [x] 4.2 Adjust components that fail the contrast check with the brand palette, using `--color-primary-strong` for text and the brand colour only for fills and borders. Verify that the contrast check (3.3) passes for every pair.
- [x] 4.3 Document the product artwork, tokens and visual specification in README.md.
- [x] 4.4 Capture screenshots of the login page, Router, task list, thread view, Agent list, Agent editor and plugin admin page in English and Simplified Chinese, at desktop and mobile widths, for the product review. Verify that all 28 screenshots exist and show the logo.

## 5. Integration and approval

- [x] 5.1 Run `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`, `uv build`, the Chrome regressions and `openspec validate --all --strict`. Record the results in `verification.md`.
- [x] 5.2 Verify the public identity uses original artwork across source assets, built packages and refreshed screenshots.

## Workflow follow-up

- Run OpenSpec verify against the `workspace-branding` scenarios, then archive the change so `workspace-branding` joins the main specs.
- The Content-Security-Policy header that would enforce same-origin assets remains review item S8.

## Acceptance cases

See the [manual casebook](testcases.md).

| Tasks | Cases |
| --- | --- |
| 1.1, 1.2 | BR-02 |
| 2.1, 2.2, 2.4 | BR-01 |
| 2.3 | BR-01, BR-02 |
| 3.1, 3.2, 3.3 | BR-03 |
| 3.4, 4.1, 4.3, 4.4, 5.2 | BR-02 |
| 4.2 | BR-02, BR-03 |
| 5.1 | BR-01, BR-02, BR-03, BR-04 |

## 6. Phone workspace

- [x] 6.1 Deliver the compact mobile type scale and top bar, on-demand workspace navigation and conversation panels. Exercise the two locales, drafts, keyboard dismissal, navigation and tablet layout in Chrome. See BR-06.
- [x] 6.2 Separate the focused thread reply field from its send controls at phone and desktop sizes. Check multiline editing and submission. See BR-07.
- [x] 6.3 Keep the first tree link visible when the task index is expanded in a busy narrow conversation, support scrolling to other links and keep the composer available. See BR-08.
- [x] 6.4 Keep the sticky task heading readable and clickable while cards scroll beneath it. See BR-09.
- [x] 6.5 Show a compact, localized empty state in the task index for an empty workspace or an empty status filter. See BR-10.
- [x] 6.6 Support keyboard navigation and selection in Router mention suggestions, including dismissal without losing the draft. See BR-11.
- [x] 6.7 Display immutable publication times on task cards and the task list, and order the conversation tree by persisted thread activity. Verify live reordering and reopening. See BR-12.
- [x] 6.8 Persist a timestamp for every new message and show local times for each conversation turn; retain and label historical data sources. Verify a migration and a fresh conversation. See BR-13.
- [x] 6.9 Show a decorative initial and the Agent name in each mention candidate, with accessible full names on narrow screens. See BR-14.
