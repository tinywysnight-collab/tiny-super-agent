# Verification of redesign built in agent harness

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 29/29 tasks, 12 requirements and 41 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | BH-01 through BH-17 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The factory, child capabilities, replay controls and comparison gate remain covered. BH-09 and BH-12 did not qualify production promotion. The gate rejects unmatched or unsupported work. No rollout or default change was made. See implementation.md and baseline.md for the historical trials. |

Implementation inspected in `src/agentos/deep_graph.py`, `src/agentos/evidence_harness.py`. Regression coverage includes `tests/test_builtin_harness_contract.py`, `tests/test_factory_control.py`, `tests/test_native_child_capabilities.py`, `tests/test_native_parallel_children.py`, `tests/test_native_history.py`, `tests/test_harness_scoring.py`, `tests/test_harness_measurements.py`.

The earlier [implementation record](implementation.md#acceptance-coverage) documents BH-01 through BH-12. BH-13 through BH-17 were checked against the factory, planning, file, Skill, compaction and configuration regressions. The fresh isolated acceptance confirms one real model receipt and no tool use. No binary rollback, matched production benchmark, concurrent live trial or live side-effect fault was performed. Keep the native default opt-in.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
