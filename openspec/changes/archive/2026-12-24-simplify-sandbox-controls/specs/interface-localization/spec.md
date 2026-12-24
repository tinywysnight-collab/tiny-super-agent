# Spec Delta

## MODIFIED Requirements

### Requirement: Explain sandbox authority and recovery in both interface languages

The live UI SHALL present profile and execution controls, project assignment and visibility, script review, lifecycle state, access errors and recovery options in English and Simplified Chinese. Language changes MUST preserve the selected thread, assignments, draft, inputs, pending operations and user content. A participant row SHALL distinguish the current assignment and compute state from run activity and unassigned history.

#### Scenario: Switch language during a project handoff
- **WHEN** a member switches from English to Simplified Chinese during a wait and back after a rebuild
- **THEN** localized controls explain shared access, current state, last rebuild, lost temporary dependencies and how to resume. Drafts, file names, paths, shell output, scripts and existing history remain unchanged. No action is replayed.

#### Scenario: Distinguish recycling from data deletion
- **WHEN** an owner inspects the controls for an idle project and a member without management rights opens the same thread
- **THEN** both languages explain which action preserves files, which removes them, why execution could be blocked, and what an unknown outcome means. Only the owner has destructive controls and cancelling confirmation changes nothing.

#### Scenario: Tell waiting for first use from sleeping
- **WHEN** an eligible participant has no assignment, an unused assignment, an active instance or a recycled generation
- **THEN** the card distinguishes disabled for this thread, waiting for first use, running with its idle cutoff and sleeping with retained files. Starting, stopping, inspection, paused access, missing storage and deletion each explain their consequence. Inapplicable actions are absent. Authorized tabs automatically reflect reassignment, background cleanup and profile availability without a new message or manual reload. Inaccessible projects never trigger a session update.
- **AND** a shared participant sees the current scope. Only the owner can change assignments or manage the affected project. History and advanced actions do not obscure the current state.

#### Scenario: Explain a model or web failure before sandbox startup
- **WHEN** a model waits, retries after a timeout, fails with HTTP 503, or returns a tool request that encounters a denied web destination
- **THEN** the thread identifies the affected model or web tool and distinguishes retries from terminal errors. The environment stays waiting for first use if no sandbox operation began. A web refusal never implies that sandbox networking blocked the page.
- **AND** a run that completed after a tool failure remains completed. Its failed tool receipt remains visible without disclosing a private query, IP or credential.

#### Scenario: Explain sandbox activity accurately
- **WHEN** an authorized operation starts compute, runs a command or finishes
- **THEN** the UI uses current evidence for startup and execution. It shows installation only for a recognized dependency installation. An ambiguous shell command receives a generic running status. A terminal event, replay or thread switch cannot leave stale progress or expose command text. Overlapping Runs and calls keep distinct activity. Staging alone never implies execution. Compound commands always get a generic label.
- **AND** after reconnecting, both the owner and authorized members see progress only for the current operation, Run attempt and project generation. A superseded phase disappears even when an operation ID is reused.
- **AND** switching languages during a pending operation preserves the selected thread, unsent text, participant choices and confirmation state. It does not repeat a mutation.
