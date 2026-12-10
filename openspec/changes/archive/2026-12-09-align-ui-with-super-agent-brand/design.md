# Design

## Workspace identity selected on 2026-12-09

Green identifies sign-in and new-task actions. Blue identifies send actions and links. The sign-in card uses a blue-to-green stripe. The Router header uses pale green and blue surfaces. The [workspace branding specification](../../../../openspec/specs/workspace-branding/spec.md) defines the exact colours and type sizes.

The product name is Super Agent in both locales, including the browser title. Package names, environment variables and CLI commands keep their existing identifiers.

The plugin management form uses a labelled native file input over a styled drop area. Mouse, keyboard and file drops select a single wheel. The existing submit button sends its bytes and filename to the plugin API. Selection remains local until submission and survives a language switch.


## Product artwork

The original blue visor combines two white eyes, a speech tail and one green four-point spark. The SVG is independent artwork and uses no third-party logo paths. Login, navigation and the favicon share `src/agentos/static/images/super-agent.svg`. Alongside the visible product name the image has empty alternative text to avoid repeating the name. Opening the SVG directly exposes its own title.

## Layout and verification

CSS role tokens define surfaces, text, buttons, statuses, focus and the canvas illustration in one place. Keep thread layout, navigation order, drafts, disclosures and auth boundaries intact. Size the mark by height and allow the wordmark to wrap as a group on narrow screens. Use the system sans-serif stack for body text and headings. Verify computed colours, asset origins, package contents, browser interaction and the seven-view screenshot matrix in both locales.

## Phone workspace

At 640 CSS pixels and below, a single signed-in top bar holds the menu, product identity and a Task threads control on Router and task threads. Navigation opens below the bar. The conversation panels expand above the scrollable chat with their own bounded height. Each new view starts with both controls closed. Editing and sending continue in the existing composer. Larger layouts retain their existing disclosures. When several panels are open on a narrow viewport, they share a bounded area above chat equally. Each panel scrolls its content beneath its own sticky heading.

The task index pairs its localized empty message with a decorative inbox icon. Arrow keys move focus among the filtered mention buttons, so keyboard selection uses the same Agent ID and draft insertion as a pointer click.

## Conversation time and Agent identity

Task publication uses its persisted creation time. The tree sorts copies of the visible task rows by recent activity, including child runs displayed inside the parent. The Router feed keeps its publication order. A SQLite insert trigger timestamps messages from API and Worker writers in the same transaction. Existing messages retain a marked estimate from the matching run or the task's publication time. The interface formats these instants in the user's local time and language.

The mention menu pairs each full display name with a decorative initial and truncates long names to the available width. Selection still uses the workspace Agent ID.
