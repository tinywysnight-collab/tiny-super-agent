# Agent display name change verification

Verification passed on 2026-12-09. Ready to archive.

| Dimension | Findings |
| --- | --- |
| Completeness | All 8 tasks are complete. The two delta specs add 2 requirements, with regression coverage for all 6 scenarios. |
| Correctness | On an old database, migration backfilled the current name from the latest configuration. A rename alone and repeated saves kept the version. Changing name and configuration together created exactly one version, and failed updates kept the original values. Agents sharing a valid duplicate name kept distinct IDs. |
| Design consistency | Manually typed mentions resolved by current name, selected mentions dispatched by ID, and automatic dispatch retries reused the original candidates and versions. Original messages, questions and execution logs preserved their content at the time. |

## Verification record

- All 90 backend tests passed with 89% coverage. Coverage included old database migration, cross-workspace access, configuration saves and routing retries. [Store and endpoint regressions](../../../../tests/test_workspace.py#L548) · [Routing retry](../../../../tests/test_route_recovery.py#L8)
- All 20 Chrome tests passed. Across two windows, a tester selected an Agent, renamed it and let another Agent reuse the old name. Submitting the draft still dispatched to the original ID. Candidates, task cards, old threads and historical logs were checked in both English and Chinese. [Browser regression](../../../../tests/acceptance_ui.py#L637)
- Live GLM-5.4 acceptance ran against a temporary database. While the Weather Assistant waited for a city, its Simplified Chinese display name was changed to the Simplified Chinese name for "Travel Assistant". The independent GitHub task finished reading the Flask README first. Replying in the original thread with the Simplified Chinese spelling of Shanghai completed the task under `general` v1 and produced tool receipt number 2. The task recorded 3 model receipts in total. Task `9324003bc1de4a04b9a55923b55be56e` ran in thread `e1d66b763e984725b8a73d8530a6ecad`. The reply referenced original question `f168a2fc244b43379e996b94828c1f05`. [Live acceptance](../../../../tests/acceptance.py#L69)
- Locked dependency synchronization, Ruff, strict mypy, the build and strict OpenSpec validation passed.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 6 archived scenarios to 5 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/decouple-agent-display-names.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review. The name-migration and automatic-dispatch retry fixtures passed in isolated databases.
