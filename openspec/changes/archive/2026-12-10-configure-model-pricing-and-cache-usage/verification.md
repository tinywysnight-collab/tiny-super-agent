# Verification

## Connection pricing and receipt attribution

TC-01 and TC-02 passed in the API regression and browser editor. The API test enqueues a turn, changes rates before its receipt, records an alias and a duplicate, and checks the original price. It also checks that an unrelated edit preserves rates and that an explicitly cleared price reads back as null.

## Cache reporting

TC-03 passed. The task and workspace views show an explicit zero, known misses and partial coverage for mixed receipts. The Chinese model table exposes the localized cache headers. Historical receipts without a price revision retain their tokens and are unpriced.

## Checks

- Locked dependency sync, Ruff, strict mypy and package build passed.
- 276 backend tests passed with 91% coverage. The 58 existing Chromium cases and the additional cache-coverage case passed.
- A fresh temporary workspace ran the browser acceptance with a separate API, Worker and local Qwen. One actual provider receipt reported 3,099 cached input tokens and four uncached input tokens. At the test connection rates the estimate was USD 0.0007478.
- The daily workspace reloaded its API and Worker. The administrator API accepted the three requested rate schedules and a fresh catalog read confirmed each of them. This configuration uses published USD benchmarks for estimates, including for connections billed in CNY.
