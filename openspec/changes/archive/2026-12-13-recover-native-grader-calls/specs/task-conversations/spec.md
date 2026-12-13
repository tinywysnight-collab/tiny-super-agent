## ADDED Requirements

### Requirement: Diagnose rejected Grader actions safely

The Worker SHALL reject invalid grading batches before dispatch. The log SHALL identify the model attempt, round, cause, number of proposed calls and one-based failing position when known. It SHALL distinguish a corrective send from a draft revision, tool execution and assessment. Diagnostics SHALL exclude raw provider output, arbitrary tool names, argument values, private reasoning and evidence content.

#### Scenario: Explain a rejected action in the execution log

- **WHEN** a completed grading response omits an action, violates an enabled tool schema, exceeds the batch limit, repeats an identity, mixes verdicts and inspections, requests an unavailable tool or attempts an inspection during verdict-only closure
- **THEN** the log distinguishes these causes in English and Simplified Chinese without exposing rejected content
- **AND** the rejected response contributes no inspection, evidence or verdict and its usage remains attributed to the physical attempt

#### Scenario: Preserve integrity failures and refusals

- **WHEN** an action has an ambiguous identity, contains an unavailable tool or conflicting verdict, violates closure, or the provider response is incomplete, malformed, truncated, refused or interrupted
- **THEN** no special correction is issued, no portion of the rejected batch runs and verification cannot pass from that response
- **AND** the original transport, source and access protections still apply

### Requirement: Correct a recoverable Grader action within its frozen allowance

A grading round SHALL permit at most one metered corrective request within its existing physical request ceiling. For a normal stop with no requested action or invalid arguments to an available inspection tool the Worker SHALL supply concise actionable feedback on the next admissible request. The model SHALL retain control of its next valid inspection or verdict. This does not grant another evidence source, an extra inspection slot or another draft revision.

#### Scenario: Correct an omitted action or bad argument

- **WHEN** an otherwise complete inspection decision omits an action or proposes invalid arguments and correction is available
- **THEN** the next request retains the trusted task, tool history and evidence, adds bounded feedback at the tail and omits the rejected output
- **AND** a valid corrected batch runs normally, feedback disappears after the corrective request, and only actually delivered evidence can support a pass
- **AND** an ordinary empty tool result or negative assessment does not trigger this correction

#### Scenario: Keep physical limits and verdict-only closure

- **WHEN** the correction uses the final slot or remaining resources require closure
- **THEN** only a verdict is permitted and no further corrective send is granted
- **AND** all attempted requests undergo the normal lease, source, cooldown, time, context and run and shared input admission checks

#### Scenario: Preserve the correction allowance across retries and recovery

- **WHEN** a second recoverable mistake occurs during the same round, including after a native coverage retry or Worker replacement
- **THEN** the Worker records it and stops without another corrective request or any unearned evidence
- **AND** an interrupted reservation still consumes its slot and input estimate, an unsent pending correction can resume, and a permitted revised draft gets a fresh independent grading round

#### Scenario: Reject a batch beyond the inspection limit

- **WHEN** a grader proposes more than sixteen file operations together
- **THEN** the Worker rejects every operation, records the batch size and identifies the limit without executing or crediting a subset
- **AND** the existing terminal batch limit remains in effect without a special retry
