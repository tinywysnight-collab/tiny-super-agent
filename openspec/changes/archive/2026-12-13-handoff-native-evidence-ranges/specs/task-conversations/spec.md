## ADDED Requirements

### Requirement: Reuse authorized observation ranges in native grading

The native Worker SHALL preserve up to eight distinct recent receipt ranges from the main Agent's accepted read-only observations alongside the frozen candidate. It SHALL use original source text and the native rubric transcript to support immediate judgment or further independent inspection on any task. It SHALL preserve the requested answer format, existing verification triggers, grading rules, permissions, budgets and retry limits.

#### Scenario: Hand off a large observation without altering the answer

- **WHEN** the full evidence does not fit inline, the answer has no explicit receipt ranges and the main Agent read bounded source windows
- **THEN** the first grader request includes available verified passages from those windows alongside the complete task and answer, without another model or external tool call
- **AND** the grader may decide immediately or use its existing read-only tools to investigate missing or contrary evidence
- **AND** no automatic reference is added to user content, including strict machine-readable answers

#### Scenario: Give priority to exact citations and complete inputs

- **WHEN** an answer format allows citations
- **THEN** the main Agent is encouraged to associate material claims with precise ranges from its current observations
- **AND** valid explicit citations take precedence, invalid explicit citations still block grading, and small complete inline evidence needs no automatic excerpts
- **AND** optional ranges cannot displace mandatory messages, exceed the native transcript bounds or create additional budget or request allowances

#### Scenario: Revalidate positions and preserve evidence boundaries

- **WHEN** the Worker freezes or restores a candidate and prepares the initial grade or a permitted recheck
- **THEN** it resolves candidate ranges again against the currently authorized snapshot and only credits actual source text delivered to the corresponding evaluation
- **AND** invalid, out-of-scope, unavailable or partial automatic ranges cannot contribute evidence, and private notes, generated labels, unrelated receipts and raw tool arguments cannot become sources
- **AND** the tool-free revision can reuse the delivered excerpts, a new grading round starts fresh, and candidates without saved ranges retain normal grading

#### Scenario: Inspect evidence transfer and recover safely

- **WHEN** a member inspects a task after grading or Worker replacement
- **THEN** the execution log distinguishes the count of automatically delivered ranges from explicit citations and native file calls in both supported languages
- **AND** it excludes evidence content, private locations and reasoning, preserves older records and attributes requests and usage once even on recovery
