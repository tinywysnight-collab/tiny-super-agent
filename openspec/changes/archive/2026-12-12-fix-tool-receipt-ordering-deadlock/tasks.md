## 1. Reproduce

- [x] 1.1 Replay two transcript reads followed by a saved-result read in one Worker turn. Confirm the pre-fix stall and record its last receipt (ORD-01).

## 2. Implement

- [x] 2.1 Cover direct and forwarded calls with the same batch ordering. Verify the next model turn, thread answer and three ordered receipts (ORD-01).
- [x] 2.2 Preserve overlapping reads, failure handling and release of cancelled slots without receipt overtaking (ORD-02, ORD-03).

## 3. Verify

- [x] 3.1 Run the casebook and project checks, inspect the implementation against the scenarios and record the results (ORD-01 through ORD-03).

See the [English manual casebook](testcases.md).

## 4. Integrated readers

- [x] 4.1 Check mixed file and query receipt order, child evidence attribution and direct Skill receipt ordering (ORD-04).

- [x] 4.2 Reproduce the stalled resumption after a declined delegation and verify checkpointed siblings are not awaited or run twice (ORD-05).
