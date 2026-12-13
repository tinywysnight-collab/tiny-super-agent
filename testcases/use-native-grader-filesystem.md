# Native grader filesystem acceptance

## Isolated setup

As owner follow `README.md` in a fresh workspace. Start `uv run agentos serve --port 5184` and `uv run agentos worker` with the same temporary absolute `AGENTOS_DB`, `AGENTOS_NATIVE_HARNESS=1`, dummy `AGENTOS_MODEL_KEY` and `AGENTOS_MODEL_URL` pointing at a local scripted Chat Completions provider. Substitute a free port if needed. Register a local read-only MCP fixture with one lookup tool and publish a test Agent with only that tool. Use synthetic records only.

Sign in and submit `POST /api/tasks` with `X-Workspace-Request: 1` and body `{"agent_id":"<fixture agent>","text":"Compare East and West totals.","request_id":"gf-01","verification_criteria":"Use corrected totals."}`. Change the request ID on every run. The Agent should call the business lookup once and answer "East total 3." and "West total 6." in separate paragraphs. Return four lines from the tool with "East total 3", "West total 5", "West revised to 6" and 160,000 padding characters. Use the native tool schemas on the received requests, unique call IDs, 20 input and 5 output tokens per grader response and a structured verdict including the Task criterion as in `tests/test_native_revision.py`. Let N denote the receipt number advertised by the grader. Record sanitized counts, outcomes and screenshots. Never record credentials or private reasoning.

## GF-01 Inspect an authorized snapshot without external access

**Owner prerequisites** Use the isolated setup.

1. Return calls to `ls` and `glob` for `/evidence/` and `*.txt`. Inspect the next tool results.
2. Select `/evidence/RN/1.txt` with `read_file`, offset 0, limit 3. Inspect the returned three lines and submit a passing verdict.
3. Repeat with a missing path such as `/README.md`. Exercise split blocks and partial windows with `uv run pytest tests/test_evidence_navigation.py tests/test_large_answer_verification.py`.

**Expected and evidence** Capture the four native tools and verdict schema, one external read and only authorized text. No real host files, private notes, writes or undisclosed windows are reachable. A failed read alone cannot support a pass.

## GF-02 Keep exact citations and long observations usable

**Owner prerequisites** Use GF-01 with the receipt number returned by the fixture.

1. Add `[RN:L2-L3]` to the answer. Inspect the initial grader input and return an immediate positive verdict.
2. Repeat with `[RN:L3-L2]`, then with an unknown receipt.
3. In a fresh task place an earlier statement and its correction far apart on one line with 160,000 padding characters. Use `grep` in content mode for a term shared by both.

**Expected and evidence** Record exact source lines, rejection before grading for invalid citations, and the ability to inspect both statements. Generated labels cannot supply source content.

## GF-03 Choose an early verdict or change tools

**Owner prerequisites** Use GF-01 and a second fixture without padding for an inline response.

1. Grade the inline task immediately. On a large task search for `absent`, then read the first three lines and grade.
2. On a third large task request `grep` with pattern `West` and output mode `content`, inspect the result and request a further read before grading.
3. Inspect the rubric and the available tools at each step.

**Expected and evidence** Record one request for inline grading and three for each inspection sequence. A miss allows another tool and a hit allows further inspection. The grader judges all sections without supplying per-section tool arguments.

## GF-04 Enforce the physical request ceiling

**Owner prerequisites** Use GF-01 with control of simulated responses.

1. Request a listing, a content search for `East`, then a read of lines 2 and 3 in three separate responses. Inspect the fourth request and return a verdict.
2. Repeat with another file request on the fourth response. Separately mix a verdict with a file call or request an unknown tool.
3. Exercise a replacement Worker, revoked access, time and budget cutoffs with `uv run pytest tests/test_lookup_retry_limits.py tests/test_large_answer_verification.py` in temporary databases.

**Expected and evidence** Record four physical requests and 100 grader tokens for the complete sequence. Only the verdict schema remains on request four. Invalid calls cannot pass, trigger a fifth request or repeat the business read. Prior reservations count after recovery.

## GF-05 Distinguish navigation from delivered evidence

**Owner prerequisites** Use the padded fixture without citations.

1. In separate tasks return an immediate positive verdict or precede it only with a listing, path-only grep, count-only grep, missing file or out-of-range read.
2. Repeat with a content grep returning all supported totals. Inspect the execution log and compare checked receipt IDs.
3. Exercise mismatched call histories and usage with `uv run pytest tests/test_evidence_overflow.py tests/test_evidence_repair.py tests/test_streaming_verification.py`.

**Expected and evidence** Record zero checked receipts for navigation alone, an unverified answer without evidence and credit only for actual delivered content. Invalid pairings cannot support verification.

## GF-06 Recheck a correction with a fresh snapshot view

**Owner prerequisites** Use GF-01 with an eligible read-only task.

1. Return "East total 8." in the first paragraph. Read the three lines and report the contradiction with a failing native criterion.
2. Inspect the tool-free correction request, provide "East total 3 and West total 6." and inspect the fresh grader request.
3. Read the evidence again, then pass using frozen criterion names. Repeat with an unsupported immediate pass on recheck.

**Expected and evidence** Record separate round counts, at most one correction and one external read. The replacement is delivered only after a supported recheck. The failed recheck inherits no earlier checked receipts.

## GF-07 Inspect native evidence usage in either language

**Member prerequisites** Own the test threads and use `uv run pytest tests/acceptance_ui.py -k evidence` to reproduce legacy records.

1. Open the execution log for GF-04 and GF-05 in English. Compare file activity, checked sources and the verdict.
2. Switch to Simplified Chinese, reload and compare the same records, including the expandable details.
3. Inspect an older lookup or repair event from the legacy fixture.

**Expected and evidence** Capture both languages. Native diagnostics contain counts and status without queries, paths, snippets or reasoning. Historical events retain their original labels.
