# Evidence navigation acceptance

## Isolated setup

As workspace owner use a fresh database per `README.md`. Start `uv run agentos serve --port 5184` and `uv run agentos worker` with the same absolute `AGENTOS_DB`, `AGENTOS_NATIVE_HARNESS=1`, dummy `AGENTOS_MODEL_KEY` and `AGENTOS_MODEL_URL` for a local scripted Chat Completions provider. Substitute a free local port if occupied. Register one anonymous local read-only MCP fixture and give a test Agent just that tool. Use synthetic data only.

Follow the request examples in `tests/test_large_answer_verification.py`, `tests/test_evidence_repair.py` and `tests/test_native_revision.py`. Return the four-line DOC fixture with East total 3 on line 1, West total 5 on line 2, West revised to 6 on line 3 and 160,000 padding characters on the last line. Each lookup has a unique call ID. Each simulated grader response reports 20 input and 5 output tokens. Use the native verdict schema including the Task criterion. Sign in and send an authenticated `POST /api/tasks` with `X-Workspace-Request: 1` and body `{"agent_id":"<fixture agent>","text":"Compare East and West totals.","request_id":"nv-01","verification_criteria":"Use the corrected totals."}`. Use a fresh request ID per run. Have the Agent read once and answer "East total 3." and "West total 6." in separate paragraphs without citations. Open the thread and execution log. Record counts, classifications and sanitized screenshots only.

## NV-01 Locate an observation without an answer citation

**Owner prerequisites** Use the isolated setup and the receipt number N in the first lookup description.

1. Inspect the directory and confirm the receipt and available lines appear without source text. Return one lookup with section 1 term `East total` and section 2 term `[RN:L2-L3]`, replacing N with the number.
2. Inspect the paired tool message, then return a passing verdict.
3. Repeat with section 2 term `absent revision`. Replace that gap alone with the same positional term and grade.

**Expected and evidence** Record the exact two West lines, 2 or 3 physical grader requests respectively, one external read per task and a verified answer. No directory call is charged.

## NV-02 Keep positions within authorized segments

**Owner prerequisites** Use NV-01. For a split source return two separate MCP text blocks. For a partial source share only a saved window as in `tests/test_large_answer_verification.py` under `test_shared_window_respects_delivered_scope`. Reproduce the split and partial controls with `uv run pytest tests/test_evidence_navigation.py tests/test_evidence_directory.py`.

1. On separate tasks replace the range with an unknown receipt, reversed lines, the 160,000-character line, a range spanning blocks or a partial-source position.
2. Repeat with a position used successfully in section 1, then reuse that position with leading zeros for a missing section 2 in the follow-up.
3. Try a literal unique to the directory and inspect a snapshot with many segments.

**Expected and evidence** Record blocked verdicts, unchanged original answers and one external read each. Positions cannot cross gaps or make metadata searchable. The directory marks search-only content and indicates omissions at the cap.

## NV-03 Grade a covered answer with residual search gaps

**Owner prerequisites** Use the isolated setup.

1. Return `East total` in section 1 and both `West revised` and `absent region` in section 2.
2. Replace only the missing check with `still absent`. Inspect the final request and return a fully supported passing verdict.
3. Repeat with a broad replacement `xx` and inspect the gap reason.

**Expected and evidence** Record three grader requests, two resolved checks out of three, a gap in section 2 and a verdict-only last request. The covered answer can pass. No partial sample of the broad term is sent.

## NV-04 Preserve an unsupported section and allow evidence-based correction

**Owner prerequisites** Use NV-03 with the section 2 hit removed.

1. Return the remaining two terms, replace the miss with `still absent`, then send an optimistic verdict.
2. Repeat with an incorrect East total of 8 in the answer. Fail the relevant criterion using the observed 3, allow one tool-free correction and return "East total 3 and West total 6." as a single paragraph.
3. Recheck that paragraph with both totals in section 1 and the original criterion names. Repeat with an all-miss recheck.

**Expected and evidence** Record the first unverified answer, eligible native correction, fresh checks and verified replacement. On failed recheck the original remains visible with no inherited checks.

## NV-05 Bound navigation and reject invalid sequences

**Owner prerequisites** Use NV-03 with control of the test provider and MCP registration.

1. Omit the required follow-up by returning a normal stop and no calls. Return the replacement on retry and grade. Repeat with a second omission, initial all-miss, wrong-section replacement or premature verdict.
2. Pause after the first lookup and disable the MCP tool before continuing. Reproduce revocation and exhaustion of the remaining input budget before grading with `uv run pytest tests/test_evidence_repair.py -k recheck_admission_after_partial_evidence`.
3. Compare with a short inline observation and direct verdict.

**Expected and evidence** Record four attempts and 100 grader tokens only in the successful omission path, one request for inline grading and no excess sends for rejected paths. Authority and budget failures cannot pass or trigger a repeated business read.

## NV-06 Inspect the evidence used to assess an answer

**Member prerequisites** Access the NV-03 and NV-04 threads as their owner. Use a legacy event without the partial flag for comparison.

1. Open the execution log in English. Compare complete retrieval, partial assessment and blocked retrieval.
2. Switch to Simplified Chinese and reopen the thread. Inspect the old event and the new ones.

**Expected and evidence** Capture both languages showing assessment status, counts and unresolved section numbers alongside the answer outcome. Legacy events remain readable. The diagnostics exclude private reasoning, terms and excerpts.
