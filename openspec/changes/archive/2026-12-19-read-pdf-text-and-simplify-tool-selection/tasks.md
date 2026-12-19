# Tasks

Use the [manual casebook](testcases.md) alongside these tasks. Start each behavior with a failing regression test. Keep test state in disposable schemas inside `agentos_test`.

## 1. Model and attachment permissions

- [x] 1.1 Extend the existing connection settings, localized editor and API for independent image input and three PDF states. Document the enum and verify revision, default and validation tests (MP-01).
- [x] 1.2 Enforce media eligibility at staging, submission and automatic assignment. Preserve retries, ownership and pending answers. Verify explicit, mixed, stale and no-candidate API cases and document the checks (MP-02, MP-03).
- [x] 1.3 Add localized selection checks and actionable composer errors without losing drafts or valid files. Verify using browser tests for the composer and model editor (MP-01 to MP-03).

## 2. Authorized reads

- [x] 2.1 Add bounded, isolated PDF text windows with deterministic offsets and trusted read references. Verify parser, continuation, error and authorization tests (MP-04, MP-06).
- [x] 2.2 Integrate native and local delivery, recovery notices, privacy and budget enforcement in the existing model adapter. Document modes and verify controlled requests, mixed media and diagnostics (MP-04 to MP-06).

## 3. Tool configuration

- [x] 3.1 Classify the catalog, merge visible grants safely and update localized Agent screens and tool documentation. Verify immutable grants, legacy and zero-tool cases, disabled rows and browser redraws (MP-07, MP-08).

## 4. Integration

- [x] 4.1 Run locked sync, Ruff, strict mypy, full pytest coverage, build, isolated browser checks and strict OpenSpec validation. Record live and manual checks separately with limitations (MP-01 to MP-08).
