# Tasks

[Manual cases](testcases.md)

## 1. Context and evidence

- [x] 1.1 Check the stock summarizer, adapt summary limits and preserve oversized recoverable exchanges with paired tool results (CE-01).
- [x] 1.2 Add a scoped immutable observation reader for isolated Workers with denial and live-read controls (CE-02).

## 2. Resource control

- [x] 2.1 Reserve input across delegated runs, retain local limits and protect finalization and grading capacity. Test concurrent requests, missing receipts and recovery (CE-03).

## 3. Native summary delivery and admission

- [x] 3.1 Stream semantic summaries with the active model. Test complete streams, compatible JSON, truncation and safe deterministic fallback (CE-01, CE-04).
- [x] 3.2 Bound first output, stalls and total duration within collection time. Test idle traffic, delayed progress and expiry without exposing partial output (CE-05).
- [x] 3.3 Check estimated summary and next-turn input atomically before sending. Test local and batch boundaries and concurrent admission without a duplicate reservation (CE-03, CE-06).
- [x] 3.4 Release only confirmed pre-generation HTTP 429 reservations. Test uncertain failures, receipt reconciliation and verification admission while retaining the audit history (CE-07).

## 4. Integrated evaluation

- [x] 4.1 Compare the original PR #2 workflow and a fresh run under the same 1,500,000 input tokens. Record revision identity, compaction outcomes, evidence coverage, automatic revisions, finding accuracy and any measurement limits (CE-08).
