# Tasks

Use the [manual casebook](testcases.md) throughout implementation and verification.

## 1. Action validation and visibility

- [x] 1.1 Test and implement atomic classification of omissions, invalid native arguments and terminal failures with safe per-response diagnostics (GR-01, GR-02, GR-06).
- [x] 1.2 Localize rejected actions and actual correction sends in the execution log without exposing provider content (GR-01, GR-03).

## 2. Native recovery

- [x] 2.1 Integrate one native middleware retry with transient feedback and preserve the last verdict and evidence checks (GR-03, GR-04, GR-06).
- [x] 2.2 Verify durable admission, Worker replacement, native coverage retries and independent recheck limits (GR-04, GR-05).

## 3. Acceptance

- [x] 3.1 Document behavior, run project checks and isolated acceptance and record scope and results (GR-01 through GR-06).
