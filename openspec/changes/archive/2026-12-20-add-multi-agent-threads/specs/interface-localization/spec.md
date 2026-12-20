# interface-localization Specification

## ADDED Requirements

### Requirement: Localize multi-Agent thread roster, stage indicators, and handoff controls

The workspace UI SHALL localize multi-Agent selection on new tasks, `+ Invite Agent` and roster removal controls, `@handle` autocomplete captions, speaker and handoff badges, parallel/sequential stage progress banners, `max_hops` autonomous-limit notices, and per-Agent wait/rerun labels in English and Simplified Chinese. Switching languages MUST update all system labels in place while preserving drafts, selected `@mentions`, Agent names, `@handle`s, and message prose.

#### Scenario: Switch languages while managing thread Agents, parallel stages, and pending peer questions

- **WHEN** a member opens a multi-Agent thread with an active or completed parallel stage, one peer waiting on `ask_user`, an autonomous `max_hops` boundary notice, and an unsent composer draft containing `@architect`, then switches between English and Simplified Chinese
- **THEN** roster headings, invite/remove buttons, stage status badges, handoff captions, `max_hops` guidance, and per-Agent question/rerun chrome update immediately in place while `@handle` identifiers, Agent display names, message text, untranslated `ask_user` options, and the unsent `@architect` draft remain intact.
