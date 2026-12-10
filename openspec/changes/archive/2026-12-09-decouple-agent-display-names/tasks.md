## 1. Stable identity and name migration

- [x] 1.1 In a temporary SQLite database, create an Agent with multiple configuration versions and an old task still bound to v1. Confirm the migration test for a missing current name fails as expected, then complete initialization and migration. Verify that first initialization backfills the name from the latest version, repeated initialization preserves a subsequent rename, and the original ID, tasks, historical versions and built-in Agent remain usable.
- [x] 1.2 Write endpoint regressions for a name-only update, repeated save, valid duplicate name, empty name and cross-workspace access. Confirm failure, then implement name updates by ID using existing validation and editing permissions. Verify that a successful rename preserves the version count, model, tools and instructions and that failed submissions have no side effects.
- [x] 1.3 Add regression coverage for saving a complete definition, then implement comparison and writing in one transaction. Verify that changing only the name with equivalent configuration creates zero versions, changing name and tools together creates one, and failed tool validation creates zero and leaves the original name readable. Interleave a name-only request with a configuration edit to verify a stale rename form cannot write back the old tool list. Document both save behaviors in the project instructions.

## 2. Routing, display and history

- [x] 2.1 Add dispatch regressions and confirm they fail first. Update candidate names and selection logic. Verify that an explicit ID still targets the original Agent after a rename and reuse of the old name, a manually typed unique new name can dispatch, and unknown or duplicate names prompt for a choice. Check that an automatic selection awaiting retry retains its original candidate ID and version.
- [x] 2.2 Add snapshot regressions for lists, task details and event logs, then update queries and rendering. Check that an existing thread heading shows the new name, messages and historical logs containing the old name keep the original text, and ID-only historical events are never filled in with today's name.
- [x] 2.3 Integrate the existing editing page and add browser regressions. Select a mention from the candidate menu, rename the Agent in another window, submit the draft and verify the submitted ID. In the English and Simplified Chinese UI, check lists, details, candidates, Router cards and existing thread headings. Verify that switching languages preserves the current page, user-assigned name and draft.

## 3. Joint acceptance

- [x] 3.1 In a test workspace, use an Agent with history to ask for weather, wait for the city question, rename only the Agent and answer the original question with the Simplified Chinese spelling of Shanghai. Compare the Agent ID, execution version, task, thread and question ID before and after renaming. Verify that the original task finishes, tool receipts agree with the bound version, and historical messages and logs keep the old name. Record reproducible results.
- [x] 3.2 Follow the project guide to run `uv sync --locked`, Ruff, strict mypy, the full pytest coverage check and `uv build`. Start the API and Worker as described in the README and run `uv run python tests/acceptance.py http://127.0.0.1:5184` against a separate database. Check the real model and tool receipts. If an external service is unavailable, record verified and blocked items separately.

## Acceptance record

- The independent API and Worker completed live acceptance against a temporary SQLite database. The original service occupied 5184, so the test used `127.0.0.1:64445`. See the [acceptance script](../../../../tests/acceptance.py).
- While the Weather Assistant waited for a city, its Simplified Chinese display name was changed to the Simplified Chinese name for "Travel Assistant". The reply used the Simplified Chinese spelling of Shanghai in the same task `f464182bd8af46c787a6b1ac715e11c5` and thread `0cbdcc321af64688bf275b075ea8b9c3`. The resumption log referenced original question `ab5f00450d7e428c8ee9fab91aa5b47e`. Both runs used `general` v1. All first-round messages and log entries matched their originals.
- The weather task recorded 3 model receipts. The resumed run's Open-Meteo receipt had sequence number 2, named Shanghai as the city and included the current temperature. The independent GitHub task also successfully read and reused the README.
- Locked dependency synchronization, Ruff, strict mypy and the build passed. All 90 pytest tests passed with 89% total coverage. All 20 [Chrome browser regressions](../../../../tests/acceptance_ui.py) passed, covering English and Chinese pages, historical logs and dispatch across windows when names are reused.

## Verification follow-up

- Chrome reproduced a bug in which adding the Simplified Chinese prefix meaning "Please forward to:" before a selected Agent mention in the draft delivered the request to the Agent reusing the old name. After the fix, typing the prefix incrementally still submitted the selected ID. Removing the selected mention returned the request to server-side current-name resolution even if the body still contained a manually typed instance of the same name. [Two-window regression](../../../../tests/acceptance_ui.py)
- After repeated initialization of an old-format SQLite database containing a v3 configuration and a task waiting on v1, replying to the original question still retrieved the v1 instructions, tools and same thread. All 90 pytest tests passed with 89% coverage. All 20 Chrome UI tests, submission retry acceptance, Ruff, strict mypy and the build passed.
- Live model acceptance passed on separate port 65114. After the answer to original question `36a31bfcf92a48ffa3f1123865ec94e4` in thread `5664d5c9a65d418f9283f11b02c1152f`, task `f0fa98f90e854e79ac8112c76f32b8d6` finished with `general` v1 and recorded 3 model receipts and the Shanghai weather receipt with sequence number 2.

## Workflow follow-up

- After both changes pass acceptance, use the agreed sequence to deliver a fresh database at the original web entry point for manual testing. Perform a read-only check that the Agent list contains only `General Agent` and that the task count is 0. Retain the original database to keep tasks created during acceptance out of the manual testing database.

## Manual acceptance coverage

Use the [manual end-to-end casebook](testcases.md) to exercise these tasks.

| Task | Case IDs |
| --- | --- |
| 1.1 | NAME-05 |
| 1.2 | NAME-01, NAME-02, NAME-03 |
| 1.3 | NAME-02 |
| 2.1 | NAME-03, NAME-04 |
| 2.2 | NAME-01, NAME-03, NAME-04 |
| 2.3 | NAME-01, NAME-02, NAME-03 |
| 3.1 | NAME-01, NAME-05 |
| 3.2 | NAME-05 |
