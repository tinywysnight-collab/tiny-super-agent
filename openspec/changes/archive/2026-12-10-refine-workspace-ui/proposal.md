# Proposal

## Why

Every button in the workspace is filled blue. `workspace.css` sets `button, .btn { background: var(--color-primary); color: var(--color-surface) }` with no quiet variant, so a page with six actions shows six equal-weight blue blocks. The controls are also tall: `padding: 9px 12px` on a 16px/1.5 line gives roughly 42px, and adjacent actions sit 14px apart inside a 20px-padded card, which reads as crowded rather than deliberate.

The same default leaks into every other control. `select` inherits the input border and the browser's own arrow. The `@` Agent picker is a bare list of initial-plus-name rows with no model and no visible selection. Agent cards are two lines of text under a 3px grey top border with no way to tell two Agents apart at a glance. The usage panel keeps its existing structure, but its figures lack distinct tones and partially reported usage appears as inline text.

Activity is only visible in one place. `.progress-dots` exists and animates, but only inside `.run-progress` in an open thread. A user looking at the task list or the Agent list cannot tell that a run is in flight.

Keep navigation and task flows familiar. Redesign the internal layout of Agent cards and model usage so identity, current activity and cost can be read at a glance.

## What Changes

- Keep the brand blue as the primary action colour. Redesign the button itself: a 32px control height instead of roughly 42px, an 8px radius, tighter horizontal padding and a 13.5px semibold label.
- Replace the single filled-blue default with a three-tier hierarchy that stays inside the brand: filled blue for the one primary action per view, a quiet outline for secondary actions, and a compact, visibly bounded surface for utility actions. Ordinary action buttons keep a 16px icon beside each label; unambiguous actions become icon-only with an accessible name.
- Introduce a shared control density scale so height, radius, padding and gap come from tokens instead of per-view rules, with a 44px minimum touch target at or below 640px.
- Restyle `select` to match the input and button geometry and replace the native arrow with the workspace chevron.
- Rebuild the `@` Agent picker as a labelled menu with avatars, model names, keyboard navigation and a visible selected row.
- Give every Agent a deterministic avatar derived from its identity, reused on the Agent card, the picker and the message byline.
- Distinguish the signed-in member, teammates and Agents with pale green, pale blue and soft gray message surfaces. Keep each sender’s name visible.
- Show an animated activity indicator with a localized label wherever a run is in flight: the thread run line, the task row, the Agent card and the composer.
- On Models, group each connection name with its model ID and a labelled default indicator. Keep credentials and pricing in the expandable editor.
- Make estimated cost easy to locate and align the remaining figures in a compact ledger. Display available amounts directly and use an em dash when no value is known. Remove incomplete-coverage captions in both languages.
- Remove the provider-bound GitHub Sync action from the account menu. Keep the existing menu, but offer one generic Connections entry, the language selector and sign-out as distinct control tiers.
- Refine the existing connection dialog controls: a quiet icon-only close, a labelled connection-state chip, one filled Save action and a danger-tinted Disconnect action with the shared gap.

- Use Conductor as the main conversation display name and localize it in Simplified Chinese. Preserve existing route bookmarks and user-authored text.

- Show explicit web addresses as accessible hyperlinks in conversation, delegated and synchronized text, and connection endpoints.
- Bind public asset URLs to their content to keep reloads consistent across releases.

- Keep Show more, Show less and the inline Execution log shortcut as text-only controls with keyboard focus.

## Capabilities

### New Capabilities

### Modified Capabilities

- `task-conversations` revises the presentation of incomplete usage. Metering and pricing calculations are unchanged.

- `workspace-branding` gains a control hierarchy, a density scale, styled selection controls, an Agent identity avatar, a labelled Agent picker, live activity indicators, a provider-neutral account menu, dialog control roles and usage tones. Its palette requirement gains control roles and the density scale.

## Impact

`src/agentos/static/workspace.css` control and card rules, `src/agentos/static/workspace.js` renderers for the Agent list, Agent picker, usage panel and activity indicators, and `src/agentos/static/strings.js` for any new localized label. No API, store, Worker or model behaviour changes.

The existing GitHub polling credential remains reachable from Connections during the transition to webhook delivery. Webhook implementation belongs to a separate backend change.

The brand blue `#0473EA` and its strong form `#0053B2` stay the primary action and link colours, and green remains the selected-navigation and success colour. What changes is the button's geometry and how many controls are allowed to be filled at once: secondary and utility commands have visible edges and compact surfaces. Sign in, New task, Create, Save and Send use the original bright blue.
