# Tasks

Use the [manual acceptance cases](testcases.md) for all checks.

## 1. Native grading

- [x] 1.1 Reproduce the long-name failure in the native Worker and implement short recheck references with intact definitions and aligned tool guidance. Verify both Task and Plan in RC-01.
- [x] 1.2 Preserve exact compatibility and original private state on retries. Reject ambiguous lists with safe diagnostics and verify negative decisions and recovery boundaries in RC-02 through RC-04.

## 2. Integration

- [x] 2.1 Validate the OpenSpec delta, run repository checks and isolated acceptance, and record outcomes for RC-01 through RC-04 including any limitations.
- [x] 2.2 Restart the five pilot Workers and retry only the eligible recheck. Verify the iteration, final disposition, receipts, remaining budget and absence of repeated work using RC-02 and RC-04.
