# Tasks

## 1. Run isolation

- [x] 1.1 Isolate execution failures and diagnose missing checkpoint answers. Verify a failed run followed by a successful run on the same Worker, cancellation and lease recovery, and the public terminal reasons.

## 2. README follow-ups

- [x] 2.1 Resolve saved versus fresh source requests independently of the user's phrasing. Verify English and Chinese requests, failed refresh, receipt reuse after cancellation, source links and model accounting.
- [x] 2.2 Keep the remaining requested work executable alongside the grounded README answer. Verify saved and freshly read documents combined with a real weather-tool path under controlled transports, including tool and model receipts.

## 3. Same-run weather reuse

- [x] 3.1 Wire weather location resolution explicitly. Verify wrapped dispatch, equivalent city aliases, distinct locations, and a fresh forecast on a subsequent run.

## 4. Integration verification

- [x] 4.1 Run the project checks for dependency lock, lint, strict types, covered tests, build and strict OpenSpec validation. Exercise the fresh-workspace weather and GitHub acceptance and record the observed outcome.

## Manual acceptance

Use the [English manual casebook](testcases.md) for setup, numbered actions and the evidence to retain.

| Task | Case IDs |
| --- | --- |
| 1.1 | W1, W2, W3 |
| 2.1 | W3, T1, T2, T3, T5 |
| 2.2 | T3, T4, T5 |
| 3.1 | T6 |
| 4.1 | W1, W2, W3, T1, T2, T3, T4, T5, T6 and the casebook's engineering and live acceptance commands |
