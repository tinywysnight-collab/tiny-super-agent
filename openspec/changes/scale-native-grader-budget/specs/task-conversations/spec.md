## ADDED Requirements

### Requirement: Scale native verification to completed main Agent turns

For each newly frozen answer the Worker SHALL allow half of the effective main Agent turns in the current run for inspection, rounded down and clamped to three through twelve. Each grading round SHALL have at most that many physical model sends plus one verdict-only send. This replaces the fixed four-request ceiling in `use-native-grader-filesystem` for new candidates.

#### Scenario: Count effective main Agent turns

- **WHEN** the main Agent completes a tool decision, a parallel tool batch or a final answer
- **THEN** each such model response contributes one turn, independent of the number of tools or reported tokens
- **AND** child model work, other runs, failed attempts, invalid or incomplete output, compaction, verification and correction do not contribute

#### Scenario: Scale the inspection allowance and stop early

- **WHEN** a run has 3, 8, 17, 24 or 50 effective main Agent turns
- **THEN** the grader may inspect for up to 3, 4, 8, 12 or 12 steps respectively and may grade earlier
- **AND** the last allowed request offers only the verdict, a file call on it cannot pass and no further request is allowed in that round

#### Scenario: Keep the frozen allowance across recovery and recheck

- **WHEN** another Worker resumes an answer or a permitted correction triggers a fresh grading round
- **THEN** the frozen limit stays fixed, actual prior sends and reservations including framework retries consume slots in their original round, and the fresh round has its own usage and evidence
- **AND** older frozen answers without this allowance retain a four-request limit
- **AND** authorization, lease, cooldown, time, context, run and shared token checks may stop any send earlier

### Requirement: Batch native file inspections within the available steps

The grader SHALL be able to inspect more than sixteen files across batches in one grading round. Each batch SHALL use the existing read-only tools on the authorized snapshot. Only delivered observations can support a verdict.

#### Scenario: Continue inspecting after sixteen native file operations

- **WHEN** earlier batches have used sixteen operations and another inspection step remains
- **THEN** the grader can still request a read, subject to the existing source and output limits
- **AND** operation counts and checked receipts remain distinct and no business tool is rerun

#### Scenario: Reject an oversized single batch before dispatch

- **WHEN** the model proposes more than sixteen native file calls in one response
- **THEN** the Worker rejects the entire batch without running any of its calls or granting evidence credit
- **AND** earlier batches do not reduce this per-response limit
