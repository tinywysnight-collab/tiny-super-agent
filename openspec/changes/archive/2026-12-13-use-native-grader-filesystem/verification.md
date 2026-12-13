# Verification report for use-native-grader-filesystem

Verified on 2026-12-13. The change passes the checks below. It remains active for owner testing. The running workspace has not been restarted.

## Completeness and correctness

The five tasks cover three requirements and seven scenarios in [the delta](specs/task-conversations/spec.md). [The casebook](testcases.md) describes the isolated setup. All seven scenarios were exercised using a combination of scripted service sessions, browser assertions and deterministic tests. The results below separate model behavior from protocol checks.

### Expose a read-only native evidence filesystem

- **GF-01 Inspect an authorized snapshot without external access** passed. A batch of `ls` and `glob` followed by a zero-based `read_file` returned authorized text. Each task made one business read. Missing paths yielded no evidence. Split blocks, partial windows and isolation were checked in `tests/test_evidence_navigation.py` and `tests/test_large_answer_verification.py`. The installed FilesystemMiddleware exports only its four read tools over StateBackend in `src/agentos/verification_search.py:65`. The nested rubric receives its own file state in `src/agentos/answer_verification.py:570`.
- **GF-02 Keep exact citations and long observations usable** passed. An exact citation supported an immediate verdict. Reversed or unavailable ranges stopped grading before any send. A content search found an earlier statement and a correction separated by 160,000 characters on one line. Directory bounds, segmented content, original line numbers and rejection of empty or synthetic support are covered by `tests/test_evidence_directory.py`, `tests/test_evidence_passages.py` and `tests/test_evidence_text.py`. See `src/agentos/evidence_text.py` and `src/agentos/answer_verification.py:292`.

### Let the native grader choose when to stop

- **GF-03 Choose an early verdict or change tools** passed. Inline grading took one request. A miss followed by a read and a content hit followed by further inspection each took three requests including grading. The rubric asks for section support and contrary observations. No section tag or fixed repair sequence is required. See `tests/test_lookup_retry.py` and `src/agentos/verification_search.py:145`.
- **GF-04 Enforce the physical request ceiling** passed. After three tool steps only GraderResponse remained. The scripted four-request sequence recorded 100 grader tokens. A fourth file request, mixed verdict and file calls, unknown tools, malformed arguments and missing calls could not bypass the ceiling or enable a pass. Recovery, shared budget, access, lease, cooldown and transport failures were tested with temporary databases in `tests/test_lookup_retry_limits.py`, `tests/test_delegation_budget.py` and `tests/test_streaming_verification.py`. The first regression run exposed two outdated two-request expectations after HTTP 429. Updated tests confirm that a rejected request releases input and still occupies one of four sends. See `src/agentos/answer_verification.py:439` and `src/agentos/verification_search.py:163`.

### Verify delivered observations before accepting native assessment

- **GF-05 Distinguish navigation from delivered evidence** passed. On a large snapshot without automatic citations, an immediate positive grade, listing, path or count results, a missing file and an out-of-range read gave no source credit. A delivered content match earned credit. Mismatched history, including changed input and tool results, was rejected. The platform checks actual delivery and provenance. Semantic support for each section remains a rubric decision. See `src/agentos/verification_search.py:192`, `src/agentos/answer_verification.py:464`, `tests/test_counterevidence_search.py`, `tests/test_evidence_overflow.py` and `tests/test_evidence_repair.py`.
- **GF-06 Recheck a correction with a fresh snapshot view** passed. A negative grade allowed one tool-free correction. The new grading round kept the criteria, cleared prior inspections and required fresh support before replacement. An unsupported recheck could not inherit the previous pass evidence. See `src/agentos/answer_verification.py:673`, `tests/test_native_revision.py` and `tests/test_review_workflow.py`.
- **GF-07 Inspect native evidence usage in either language** passed. Chrome verified the English execution log and Simplified Chinese counts after reload. Browser tests covered unsupported outcomes, older diagnostics and field filtering in `tests/acceptance_ui.py`. See `src/agentos/static/workspace.js:1155` and `src/agentos/static/strings.js`. Browser assertions were recorded instead of retaining screenshots.

## Service and model observations

- Two isolated API and Worker sessions on ports 51978 and 53212 each passed 23 tasks with a scripted HTTP model and local MCP fixture. Each task recorded one business tool receipt. Counts of 20 input and 5 output tokens per grader request were simulated. Fault injection, recovery and adversarial history checks used test databases. No faults were injected into the running workspace.
- `uv run python tests/acceptance.py http://127.0.0.1:53123` passed against a separate fresh API and Worker using GLM-5.4. The ordinary conversation recorded 4,441 input tokens, 3 output tokens and no tool calls. The next two probes exercised the grader directly with a real provider and synthetic observations.
- Both live grader probes used the same synthetic daily-check rule and its later correction. Each verified the answer with one checked source. The first probe preceded final hardening. The second used the final implementation. Times are sums of model request durations.

| Probe | Tool calls grouped by model response | Verdict request | Input tokens | Output tokens | Seconds |
| --- | --- | --- | ---: | ---: | ---: |
| First | read_file / ls / two grep calls | 4 | 15,163 | 1,136 | 26.56 |
| Final | read_file and ls / three grep calls / two grep calls and read_file | 4 | 15,074 | 957 | 23.05 |

An offline projection of nine existing authorized receipts from the earlier MiniMax task produced 570 virtual files. Three known ranges (R628 lines 146-147, R633 line 467 and R633 lines 261-265) returned identical text in three sequential read steps and one batched step. Including the verdict, this took four and two requests respectively. Locations and decisions were scripted. The original pull request was not rerun. This comparison measures batching and cannot establish real-world coverage, accuracy or the best request ceiling.

## Quality and limits

- Fail-first tests reproduced the missing native tools and incorrect delivery behavior before implementation. Protocol-specific tests were updated for the new rubric. Focused regression runs passed, including the updated delegation budget tests.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The source distribution and wheel were built and the packaged runtime assets checked.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 910 tests in 149.96 seconds with 93% coverage. Coverage was 94% for answer verification, 96% for evidence text and 97% for the native filesystem adapter.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed 98 tests. Strict OpenSpec validation passed.
- The local limits are 16 file operations per grading round, 48 matches per grep and 4,096 mounted segments. An oversized snapshot fails closed. Display lines wrap at 1,800 characters, so a search spanning a wrap may need a shorter term or a range read. Citations retain original line positions.
- Existing time, authorization and token checks can stop an evaluation earlier. A verified source proves delivery only. The model can still miss a contradiction or misjudge an answer. The earlier evidence changes remain historical records. This delta supersedes their mandatory lookup, per-section hit and special retry rules for this implementation.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 3 requirements and 7 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | GF-01 through GF-07 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The read-only filesystem supplies the actual observations. Current rounds use the matching-turn rule and have no file-call count ceiling. |

Implementation inspected in `src/agentos/verification_search.py`, `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_evidence_navigation.py`, `tests/test_evidence_overflow.py`, `tests/test_large_answer_verification.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
