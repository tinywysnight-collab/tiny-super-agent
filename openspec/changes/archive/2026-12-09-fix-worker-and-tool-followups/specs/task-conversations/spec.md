## ADDED Requirements

### Requirement: Isolate a failed run on a shared Worker

The platform SHALL record a safe terminal reason for an unexpected execution error in a claimed run and keep the Worker available for subsequent tasks. Only the current lease holder may change that run's terminal state.

#### Scenario: The next task completes after an unexpected execution failure

- **WHEN** one Worker claims two independent tasks in succession and execution of the first raises an unexpected exception
- **THEN** the first run is marked failed once with a public reason in its own thread, and the same Worker completes the second task
- **AND** the public reason omits the exception text and the failed run is no longer eligible for lease recovery

#### Scenario: A resumed checkpoint has no answer for its pending question

- **WHEN** a claimed run resumes an interrupted checkpoint but its pending inputs contain only supplements or answers for other questions
- **THEN** the run fails with a distinct checkpoint-answer reason before dispatching model or business tool calls
- **AND** neither a supplement nor another question's answer is consumed as the missing reply

#### Scenario: Worker shutdown during an in-flight run

- **WHEN** the Worker is cancelled before terminal state is committed
- **THEN** a replacement Worker can reclaim the run under the existing lease rules and reuse previously accepted evidence
