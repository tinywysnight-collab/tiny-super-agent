# trace-explorer Specification

## ADDED Requirements

### Requirement: Surface model error reasons and recovery badges in execution step tables

When inspecting a run's ordered model call step table, each step row SHALL surface concise localized indicators for retry or capability-downgrade counts and redacted terminal error codes or HTTP statuses, allowing authorized viewers to jump to or expand the corresponding trace span diagnostic without exposing raw payloads or internal endpoint hosts.

#### Scenario: Inspect retried and failed model steps in a run execution

- **WHEN** an authorized member opens a run trace whose first model turn succeeded after an automatic capability downgrade or retry and whose second model turn failed with an upstream HTTP or protocol validation error
- **THEN** the ordered step table marks Step 1 with its retry/downgrade indicator and Step 2 with its error status and concise redacted error summary badge (such as HTTP status or validation issue), and activating Step 2 scrolls to and opens the corresponding `chat` span's diagnostic block in `#turn-trace-inspector`.
