## MODIFIED Requirements

### Requirement: Summarize a run that stops gathering evidence

The Worker SHALL count progress once per completed turn returning or reading saved evidence. After three consecutive turns without new evidence the native reviewer SHALL retain an ordinary decision and MAY perform one focused recheck. Legacy collection SHALL stop at three. A forced finish SHALL reserve at most one tool-free summary per run and retain the trigger, evidence and actual outcome.

#### Scenario: Course correction before synthesis

- **WHEN** two consecutive evidence turns deliver no new evidence
- **THEN** the next ordinary model request includes the repeated references and known gaps with an opportunity to change approach, without an extra model call
- **AND** new evidence resets the streak and a third stale batch gives the native reviewer a choice to finish, reconsider the approach or check one specific remaining question

#### Scenario: Resume productive reading

- **WHEN** two turns repeat earlier evidence and the next batch of reads or searches delivers at least one previously unseen source line
- **THEN** the consecutive count resets to zero, even if other calls in that batch repeat earlier evidence

#### Scenario: Repeated searches and reads trigger synthesis

- **WHEN** the legacy reviewer has three consecutive stale evidence turns or the native reviewer requests more tools after its additional recheck yielded no new evidence
- **THEN** the Worker records the transition once in the execution log and issues a summary request without tools
- **AND** the final reply identifies supported findings, the scope actually assessed and any remaining gaps

#### Scenario: A summary request is rate-limited

- **WHEN** the provider returns HTTP 429 during forced synthesis
- **THEN** the run records the provider failure and retains its available evidence and findings
- **AND** the Worker does not restart evidence collection or report a completed review

#### Scenario: A turn without saved evidence is not an evidence turn

- **WHEN** an Agent completes turns that neither return nor read back saved evidence, or recovers previously unseen non-empty lines of a compacted turn via `/run_history/` alongside a saved-evidence reread
- **THEN** the Worker records no progress penalty for non-evidence turns and resets the no-progress streak only when `/run_history/` delivers new non-empty line intervals (ignoring empty pages or repeated lines requested with different limits)

#### Scenario: Complete a recheck without losing ordinary evaluation

- **WHEN** the native reviewer answers after three stale batches or after one further inconclusive recheck
- **THEN** it follows ordinary rubric and correction eligibility without a forced marker
- **AND** planning or note updates grant no coverage, a new source or passage resets the streak, and independent deadline, budget, repeat and cycle guards remain binding across recovery

## ADDED Requirements

### Requirement: Separate local evidence retrieval from rubric verdicts

The native rubric SHALL limit each evaluation to two metered model requests and one authorized local search batch. Tool availability MUST reflect the phase and the evaluator MUST fail closed if retrieval or delivery is invalid.

#### Scenario: Retrieve before grading a large evidence set

- **WHEN** the evaluator needs passages from a frozen source
- **THEN** the first request offers only one batched local search with the actual answer section IDs and the next offers only the structured verdict
- **AND** optional inline evaluation may still give a direct verdict and a corrected answer starts its own bounded check

#### Scenario: Reject conflicting or repeated grader actions

- **WHEN** a provider mixes a verdict with search, offers multiple searches, repeats retrieval, or omits required evidence
- **THEN** there is no passing verdict, no extra retrieval or provider request beyond the cap and no exposure of private source text in diagnostics
- **AND** an incomplete lookup skips the remaining verdict request and an unsent excerpt cannot count as delivered
- **AND** the original candidate is preserved and no business operation is replayed
