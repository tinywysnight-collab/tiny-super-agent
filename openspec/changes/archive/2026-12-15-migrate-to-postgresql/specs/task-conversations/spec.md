# task-conversations Specification

## MODIFIED Requirements

### Requirement: Recover progress after a Worker interruption

The platform SHALL allow at most three claimed executions of one run. Its Workers SHALL tolerate transient PostgreSQL lock-timeout, deadlock, serialization, and connection-pool contention conditions at the queue and lease boundaries, and preserve the association between answers and their interrupt when a member resumes a thread after a mismatch.

#### Scenario: Process loss repeatedly expires a run's lease

- **WHEN** three Workers in succession claim the same run and each disappears before committing a terminal result
- **THEN** after the third lease expires the queue records a single terminal failure, offers subsequent work, and each subsequent user request receives its own attempt budget
- **AND** a late result from any previous lease cannot replace the terminal failure

#### Scenario: SQLite contention during queue or lease operations

- **WHEN** PostgreSQL reports a transient lock timeout, deadlock, serialization failure, or temporary connection interruption during claim, lease renewal, or terminal publication
- **THEN** the Worker rolls back the failed transaction, survives, and resumes polling after contention clears, with actual committed run state and valid lease ownership determining whether work is reclaimable

#### Scenario: Continue the original conversation after a checkpoint-answer mismatch

- **WHEN** the run failed because a saved question had no matching answer and a member returns to the thread
- **THEN** the member can continue through the normal conversation interface, including when the mismatch predates the upgrade
- **AND** recovery retains accepted messages, tool receipts and the failed attempt's reason, and a retry cannot apply the same reply twice
