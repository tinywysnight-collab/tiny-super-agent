# Verification report for enable-native-evidence-navigation

Verified on 2026-12-13 in the active checkout. All three requirements and six scenarios passed. The manual casebook is in `openspec/changes/archive/2026-12-13-enable-native-evidence-navigation/testcases.md`.

## Completeness and correctness

Two isolated API and Worker sessions on ports 64544 and 49198 exercised 24 ordinary task paths and two correction paths using a local MCP server and scripted model responses. Every task performed one external read. Each simulated grader request reported 20 input and 5 output tokens. The observed request counts and recorded totals agreed.

### Navigate the current verification snapshot

- **NV-01 Locate an observation without an answer citation** passed. A mixed lookup resolved a literal and the two exact requested lines without an answer citation. Selecting the range in the first or second lookup used two or three physical requests respectively. The directory traveled with the local tool. See `src/agentos/evidence_text.py:204`, `src/agentos/verification_search.py:126,243,324` and `tests/test_evidence_navigation.py`.
- **NV-02 Keep positions within authorized segments** passed. Reversed, oversized, unknown and repeated positions blocked grading. Direct tests covered split, partial and blank segments, generated metadata, 40-line and 2,200-character limits, equivalent numeric positions, 64 directory entries and 1,024 characters. The isolated command for navigation and directory tests passed 17 cases. See `tests/test_evidence_directory.py`, `tests/test_evidence_text.py` and `tests/test_large_answer_verification.py`.

### Assess valid partial evidence with the native rubric

- **NV-03 Grade a covered answer with residual search gaps** passed. After a valid replacement with no hit or a too-broad term, the grader received the complete prior matches and explicit gaps. Only GraderResponse was available on request three. The fully supported synthetic answer passed with two checks of three resolved. An incomplete or invalid verdict could not mark the task as graded with partial evidence. See `src/agentos/verification_search.py:146-185,423`, `src/agentos/answer_verification.py:636-659` and `tests/test_evidence_repair.py:93-151`.
- **NV-04 Preserve an unsupported section and allow evidence-based correction** passed. The Worker overrode an optimistic verdict when an entire section lacked a hit. A supported conflict led to native feedback, one tool-free correction and fresh evaluation. The successful path used five grader requests across two rounds plus a correction. A failed recheck retained no earlier checked references and did not deliver the proposed replacement. See `src/agentos/answer_verification.py:715-736,798-839` and `tests/test_evidence_repair.py:211-243`.
- **NV-05 Bound navigation and reject invalid sequences** passed. Inline grading used one request, an ordinary lookup and verdict used two, and a valid follow-up and final verdict used three. One missing required call allowed four requests and 100 simulated grader tokens with a follow-up. Repeated omissions, a wrong section, malformed or mixed calls, premature grading, truncation, refusal and zero initial hits stopped without excess sends. Revocation, exhausted input, deadline, lost lease and tampering passed ten focused admission cases. See `src/agentos/answer_verification.py:430-478,530-557`, `tests/test_lookup_retry.py` and `tests/test_lookup_retry_limits.py`.

### Report partial evidence assessments

- **NV-06 Inspect the evidence used to assess an answer** passed. Chrome displayed the assessed status with residual gaps in both supported languages after reload. The browser suite also covered a blocked legacy event, full recovery, the matched count, remaining section numbers and suppression of unknown private fields. See `src/agentos/static/workspace.js:1147-1155,1200-1210` and `tests/acceptance_ui.py:569`.

## Additional observations

- The standard `uv run python tests/acceptance.py http://127.0.0.1:64919` passed with a fresh database. A real GLM-5.4 receipt reported 4,441 input and 44 output tokens. This basic conversation made zero tool calls.
- A separate synthetic policy task scripted the first two searches and sent only the final rubric request to GLM-5.4. The exact policy lines supported the sole material claim. One other search remained unresolved. The real grader passed the answer in 23.97 seconds, using 1,715 input and 1,779 output tokens. The log recorded partial assessment with one of two checks matched.
- A read-only offline experiment used the nine authorized receipts from a previous MiniMax run. Seven deliberately chosen checks produced four initial hits. Three positions selected manually resolved the remaining checks. The original task recorded 13 of 16 checks and no original query strings. This experiment cannot establish a new result for that task or measure model accuracy.

## Coherence and quality

The installed Deep Agents rubric owns the verdict and revision decision. The existing evidence middleware and transport enforce frozen scope and metering. No new engine, dependency, task role or budget setting was added. Earlier pending change documents describe the previous complete-repair rule. The explicit supersession in this delta governs the new behavior and needs to be retained when consolidating those changes.

- Initial failing tests reproduced the absent directory, denied uncited ranges, missing final request and misleading partial assessment label.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The wheel matched all six modified runtime and interface files. Versioned static resource hashes matched the assets.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 936 tests with 93% total coverage. Answer verification reached 94%, evidence text 96% and evidence search 97%.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed 97 tests. Strict OpenSpec validation passed.

## Limits and release status

Split or shared windows, authority changes, lease and budget faults used isolated deterministic tests. Browser assertions replaced manual screenshot collection. No production access was revoked, no live Worker was replaced and the original task was not rerun. Section coverage is a minimum safeguard. Determining whether evidence supports every material claim remains a model judgment. Archive is on hold for owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 3 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | NV-01 through NV-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Native file navigation supersedes the lookup-specific navigation API. Delivery and missing evidence still govern eligibility. |

Implementation inspected in `src/agentos/verification_search.py`. Regression coverage includes `tests/test_evidence_navigation.py`, `tests/test_evidence_overflow.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
