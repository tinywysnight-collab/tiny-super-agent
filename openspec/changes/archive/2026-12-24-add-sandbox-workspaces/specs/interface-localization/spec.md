# Spec Delta

## ADDED Requirements

### Requirement: Explain sandbox authority and recovery in both interface languages

The live UI SHALL present profile and execution controls, project assignment and visibility, script review, lifecycle state, access errors and recovery options in English and Simplified Chinese. Language changes MUST preserve the selected thread, assignments, draft, inputs, pending operations and user content.

#### Scenario: Switch language during a project handoff
- **WHEN** a member switches from English to Simplified Chinese during a wait and back after a rebuild
- **THEN** localized controls explain shared access, current state, last rebuild, lost temporary dependencies and how to resume. Drafts, file names, paths, shell output, scripts and existing history remain unchanged. No action is replayed.

#### Scenario: Distinguish recycling from data deletion
- **WHEN** an owner inspects the controls for an idle project and a member without management rights opens the same thread
- **THEN** both languages explain which action preserves files, which removes them, why execution could be blocked, and what an unknown outcome means. Only the owner has destructive controls and cancelling confirmation changes nothing.
