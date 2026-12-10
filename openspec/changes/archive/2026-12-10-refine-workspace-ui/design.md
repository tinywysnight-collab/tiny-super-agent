# Design

## Context

`workspace.css` gives every `button` and `.btn` a filled `--color-primary` background and `padding: 9px 12px` on the 16px/1.5 root, which yields roughly 42px of height and a 6px radius. There is no secondary or tertiary variant, so a view with six actions renders six identical blue blocks. `select` keeps the browser's native arrow. The `@` picker is a list of initial-plus-name rows. Agent cards are two text lines under a 3px grey top border. `.progress-dots` already animates but only inside `.run-progress`.

## Proposed visual direction

Retain the original workspace canvas, login stripe and blue-green conversation hero. Use the existing light surfaces, dark ink text and hairline separators. Use the original bright blue (#0473ea) for primary buttons. Keep green in the gradient, selection and status palette. Use spacing, alignment and type weight for hierarchy. The reference image shows separate views side by side for comparison. Each remains at its own workspace destination.

| Element | Treatment |
| --- | --- |
| Actions | Desktop height 32px, radius 8px, icon 16px and a gap of 8px between controls. Use a compact filled create or submit action only when needed. Preview skill, Save connection and Disconnect keep icon and verb. Refresh and Close may use an icon with an accessible name and tooltip. Use white text on bright blue (4.52:1) and strong blue text on tinted secondary surfaces. Edit and Cancel must remain visibly bounded before focus or hover. |
| Filters and mentions | Keep the native status select with an inset chevron. The mention popup shows a stable initial avatar, a prominent name, a quieter model and a tick on the active row. Preserve arrows, Enter, Escape, focus and draft. |
| Agent identity | Put the initial in a softly tinted solid tile with a dark glyph. Use a stable ID to choose from a small contrast-tested palette. Align name, version and model; reserve a separate slot for active status. Reuse the identity in the conversation and picker. |
| Run feedback | Show the speaking Agent and three dots next to the current activity beneath the latest exchange. Mirror the state at the composer and corresponding task/card. Drive the dots from the live run state. A past message stays historical when the run finishes. Reduced motion keeps the text and static dots. |
| Model connections | Lead with connection name and model ID. A small labelled accent identifies the workspace default. Expand the existing editor to change credentials or optional pricing. |
| Model usage | Emphasize Estimated cost once. Align token counts and tool calls in labelled rows with tabular figures. The later product decision supersedes the amber Partial chip in the concept image. Show known values directly, an em dash for missing values, and zero for a reported zero. Preserve existing metrics, precision and missing-data meanings. |
| Account and Connections | Use simple menu rows with icons for Connections and Sign out, a separate button surface for Sign out and an accessible language selector. GitHub polling is a temporary tracking mechanism. Its credential belongs under Connections, separate from the agent's GitHub MCP access. Webhooks are the intended future event source. |
| Dialog | Quiet close icon, explicit state, separated actions, a single primary save. Return focus to the opener. |

The user approved the new design image for Apply. The older HTML and PNG studies document the first iteration. The visual revision only consumes existing activity, account and usage data. Phone targets are at least 44px. Validate long Chinese and English labels at 375px and reflow rows before controls collide.

The product wordmark stays Super Agent. Name the main coordinating conversation Conductor, localized in Simplified Chinese; existing router hash URLs and stored content retain their meaning.

## Review images

[Conversation, Agents and usage](concept-workspace.png) · [Account, Skills and polling settings](concept-controls.png). Illustrative figures, branding and dates are mock data. Use the existing Super Agent mark in the product.

Keep content-based URL fingerprints on the entry stylesheet, module and its imports so browsers can safely cache matching asset bytes. Recalculate the first 12 hexadecimal characters of the SHA-256 digest of the referenced file when editing it. Update imported modules before the entry module. The browser suite checks every fingerprint.

Conversation reading controls use inline blue text. Show more, Show less and the Execution log shortcut have no glyph, fill or border. Their native button behavior, focus treatment and mobile hit targets remain available.

The chat palette follows authorship from the signed-in viewer’s perspective. Use #e8f6ed for their messages, the existing #edf5fd for peers and soft gray (#f4f5f7) for Agents, including Conductor replies and delegated results. Keep sender names, avatars, and timestamps visible.

The Agent editor constructs its update from supported definition fields. A server that exposes the original definition can accept a model switch or a return to the workspace default.
