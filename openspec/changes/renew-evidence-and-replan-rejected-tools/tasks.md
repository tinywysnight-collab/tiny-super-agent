# Tasks

Use the [manual casebook](testcases.md) throughout.

## 1. Native execution

- [x] 1.1 Preserve grant continuity during eligible OAuth renewal and recheck evidence access at native execution boundaries. Verify CT-01 and CT-02.
- [x] 1.2 Add one bounded native decision correction for unexecuted batches, preserving hard stops and auditing. Verify CT-03 and CT-04.

- [x] 1.3 Restore only a digest-matched initial checkpoint via the private verification retry path. Verify CT-05.

## 2. Verification

- [x] 2.1 Update the operator guide and run strict validation, repository checks and isolated acceptance for CT-01 through CT-05.
- [x] 2.2 Restart five Workers and check the requested initial grading recovery without rerunning collection.
