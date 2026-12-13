# Tasks

Use the [manual casebook](testcases.md) for all submission and recovery scenarios.

## 1. Command entry

- [x] 1.1 Parse the command at new task launch, retire the separate request field, validate both limits and retain existing grading and recovery behavior. Verify VC-01 and VC-03.
- [x] 1.2 Apply per-launch checks to manual and named workflows. Remove the reusable setting and preserve idempotency and access. Verify VC-02.
- [x] 1.3 Provide localized insertion controls and validation messages, remove the independent input and retain drafts and selections. Verify VC-04.

## 2. Deployment

- [x] 2.1 Document the interface, run repository and isolated acceptance checks, and verify VC-01 through VC-04.
- [x] 2.2 Use VC-02 to create a new revision of the authorized existing workflow without the old standard. Check unchanged Agents and instructions, historical revision retention, active services and the new request schema.
