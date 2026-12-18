# Interface localization

## ADDED Requirements

### Requirement: Localize Watchdog diagnostics, recovery controls, and trace filters

The workspace UI SHALL localize Agent `watchdog_mode` controls, `#observability` Worker mode and 24-hour Watchdog cards, Trace Explorer and execution/step table Watchdog filters and badges, replay statuses, `Execution log` reasons, and system-generated Watchdog wait banners and recovery buttons (`Continue`, `Finish with available evidence`) in English and Simplified Chinese, submitting canonical option values while preserving drafts and untranslated `ask_user` options.

#### Scenario: Switch languages in place on a Watchdog pause without altering ask_user options

- **WHEN** an enforced task enters `waiting` on a Watchdog pause alongside another thread waiting on a model-authored `ask_user` question with custom options, and the member types an unsent custom reply draft and switches between English and Simplified Chinese
- **THEN** the Watchdog diagnosis banner, evidence link caption, and `Continue` / `Finish with available evidence` button labels switch immediately to the selected language (submitting the canonical English instruction if clicked) while preserving the unsent draft, whereas the `ask_user` thread retains its original untranslated option text.
