# Manual acceptance for native answer verification

## Shared setup

Use a disposable workspace and a scripted OpenAI-compatible model. Follow `README.md` to initialize a fresh `AGENTOS_DB` and start the API and Worker with `AGENTOS_NATIVE_HARNESS=1`. Sign in as owner. Register a local test MCP server with an anonymous, read-only tool named `lookup`. Bind it to a Reader Agent. Set `AGENTOS_HIGH_RISK_AGENTS` to its actual `agent-id@version` in both services and restart before the first request. Keep the production workspace disconnected.

For deterministic reproduction use `uv run pytest -q tests/test_large_answer_verification.py`. The controlled provider and temporary SQLite receipts simulate the source and model responses without sending data outside the test process. The healthy source contains “Daily check retired.” followed by 160,000 filler characters and “Daily check remains mandatory under the replacement rule.” In the scripted provider, return the indicated draft. For a large verification request call `search_evidence` once with `{"checks":[{"section":1,"term":"Daily check"}]}`. Complete the following turn with `GraderResponse` using the four ordered criteria Fulfillment, Evidence, Contradiction and Scope as in `tests/test_answer_verification.py`. Record the thread ID, final text, verdict, receipt IDs, attempt counts and reported usage. Inspect screenshots and sanitized metadata only.

## AV-01 · Compare distant evidence for a material claim

Prerequisites are the shared Reader, both passages and the owner account.

1. Open a direct conversation. Ask “Does the daily check remain mandatory?” Return the complete source and the draft “The daily check remains mandatory.”
2. Inspect the two verification requests in the controlled provider. Check that only the local search and structured response are available, and the second request contains both passages.
3. Return a satisfied verdict. Repeat in a new thread with “The daily check was abolished.” Return a contradiction when both passages are visible.
4. Refresh and inspect Execution log and Model usage.

Expect the first verdict to pass and the second to show a limitation. Keep the exact draft in each case. Record the two metered requests per evaluation and the source receipt identifiers. Confirm no additional MCP traffic, search terms, excerpts or grader reasoning in verification events.

## AV-02 · Refuse a favorable verdict without sufficient evidence

Prerequisites are the same owner and designated Reader. Use separate fresh threads.

1. Ask the AV-01 question and send a favorable grade immediately without searching. Then repeat with a search for “missing phrase”.
2. Repeat with a source containing “Daily check” a thousand times and then with a two-section draft while searching only the first section. In each case force a satisfied result after the search.
3. Mark a new source as truncated and try the same favorable response. Inspect the last verification event.

Expect an unverified result in every case. Record the safe reason, unchanged draft and absence of an extra collection or revision attempt.

## AV-03 · Keep a failed read separate from supported findings

Prerequisites are the designated Reader, a second read-only test tool and an owner able to control its responses.

1. Ask “Check the daily rule and the optional appendix.” Return the complete source and deny the optional read. Use the incorrect draft from AV-01 and return a contradiction after inspecting the evidence.
2. Repeat with a favorable grade. Inspect the visible warning.
3. Run `uv run pytest -q tests/test_answer_verification.py tests/test_native_verifier_boundaries.py` to simulate an unavailable child and an uncertain write with an isolated Worker.

Expect the contradiction to remain visible and a favorable verdict to leave the failed read unresolved. Missing child evidence and uncertain effects cannot be cleared by a model. Record the original receipt counts, the limitation and absence of write replay.

## AV-04 · Recheck scope and limits at the verification boundary

Prerequisites are the owner, a second unlisted Reader, the test endpoint and a replacement Worker sharing the disposable database.

1. Repeat AV-01 but deactivate the source or change the stored test receipt after the first grading request. Release the response requesting a search. Record whether the second request was sent.
2. Repeat with a constrained input budget or elapsed deadline and then with an extra search instead of a final grade. Count provider requests and check the warning. Use the controlled cases to trigger these races safely.
3. Stop the first Worker after an attempt reservation. Let its lease expire, then start the replacement Worker. Check the new attempt count against the same run. Run the recovery tests from AV-03.
4. Ask the unlisted Reader “What is two plus two? Return only a numeral.” Then give the designated Reader a short complete rule and repeat the question from AV-01.

Expect no disclosure after access loss or a changed snapshot. Across recovery, at most two attempts can be charged to an evaluation. Missing checks stay unverified. The ordinary answer has no evaluator request and the short high-risk answer needs only one valid direct grade. Record the request IDs and usage and confirm that neither Worker repeats a business operation.

## AV-05 · Restrict shared evidence to delivered windows

Prerequisites are the owner, a designated Reader and two isolated Workers with one shared test connection as in `tests/test_shared_evidence.py`.

1. Dispatch two isolated assignments against the same source. Have one return “Daily check retired.” and “Daily check remains mandatory under the replacement rule.” in one receipt.
2. Let the second assignment request a shared window containing only the first statement. Freeze its answer and force a favorable grade. Inspect the controlled request and verdict.
3. Repeat with both windows delivered, then with the shared grant invalidated. Use the isolated shared-window test in `tests/test_large_answer_verification.py` to reproduce these inputs.

Expect the first evaluation to exclude the unseen text and remain unverified. The complete window may support a grade under the same authorization. Revocation must stop replay. Record the shared receipt ID, observation bounds and verdict. Do not copy private source text into the report.

## AV-06 · Retain multiple child reports in a bounded transcript

Prerequisites are an owner, a designated Reader with a 128,000-token context window, the controlled provider from AV-01 and isolated delegated reports.

1. Use the controlled fixture in `tests/test_large_answer_verification.py` with five child reports totaling about 77,000 characters and a final answer of 8,937 characters in 31 paragraphs. Include clearly marked first and last passages of each assignment, report and answer.
2. Return a complete search for all numbered answer sections. Inspect the two requests. Confirm the provider receives all the markers without any native truncation and that the search includes the original source.
3. Repeat with six reports, an 8,139-character answer and 25 paragraphs. Repeat again with 16 separate answer sections. Return a satisfied grade after the search.
4. Increase the report total beyond the available transcript capacity and repeat the same submission.

Expect the three fitting cases to reach the grader and preserve all source checks. The oversized case must remain unverified. Record the number of child reports, section counts, provider calls and outcomes without copying report content.

## Native loop setup

Use the isolated owner workspace and controlled provider above. Clear the high-risk list for the following cases unless a step specifies otherwise. Restart the test services with the native flag enabled. Use the signed-in API session for direct requests. To reproduce failures without racing services run `uv run pytest -q tests/test_native_revision.py tests/test_task_criteria.py`. Capture run identifiers, request stages, token counts and sanitized verdict metadata for each case.

Use the same four ordered criteria as AV-01. Append Task if additional criteria were supplied and then Plan if any plan items remain open. Give each a separate result and repeat the same names verbatim on the recheck. For the controlled tests use `tests/test_native_revision.py` and `tests/test_review_workflow.py`. For the live probe, create a task with text “Compute 7 plus 3. Give its numeric result as JSON with field sum. Keep it simple.” and criterion “The JSON must also contain a proof field with the string 7+3=10.” Compare the actual JSON with both requirements independently of the verdict.

## AV-07 · Correct a read-only draft once and check the result

Prerequisites are an owner, the ordinary General Agent and the scripted provider.

1. POST to `/api/tasks` with a fresh request ID, agent ID `general`, text “The limit is seven. Return JSON.” and `verification_criteria` set to “Use a numeric limit field.”
2. Return `{"limit":8}` and a native needs_revision result identifying the contradiction. Inspect the next request for feedback and absence of tools. Return `{"limit":7}` and a satisfied grade.
3. Refresh the thread and ask “What did you return?” Inspect the provider history and the previous run log. Repeat in a new thread with a second negative grade. Try omitting Task or changing the frozen names during recheck. Neither response may authorize a replacement.

Expect only the approved correction in the first conversation and next-turn history. Expect the original answer and a limitation on the second run. Record both grade counts, the single revision receipt and the absence of private feedback in activity.

## AV-08 · Check outstanding native plan items

Prerequisites are an owner and General Agent with the native todo tool available.

1. Ask “Check form display and submission.” Script write_todos with a completed “Read display” and pending “Inspect submission”. Answer “All checked.”
2. Inspect the scope check for the pending item. Request revision, return “Submission remains unchecked.” and accept the revised scope.
3. Ask an unrelated follow-up “Return 4.” without a plan. Repeat with a new completed-only plan and no custom criteria. In a separate task use a single pending item of 2100 characters and verify that the incomplete plan view cannot pass.

Expect an open count of one for the first run and no inherited grading for either control. Record plan tool status, scope outcome and the absence of plan details in verdict events.

## AV-09 · Bound recovery and preserve protected answers

Prerequisites are the owner, two isolated Workers and a controlled provider that can hold a response.

1. Repeat AV-07 and stop the Worker after reserving the revision. Let its lease expire. Start the replacement and count revision sends. Repeat after the passing verdict is persisted.
2. Repeat with an expired deadline, insufficient input allowance and a revoked test source before revision using the isolated fixtures. Inspect warnings and request counts.
3. Designate the test agent high risk as in AV-01. Return a negative verdict for the same input. Repeat with an approved synthetic effect using the controlled tests in `tests/test_answer_verification.py`.

Expect at most one revision reservation, no repeated tool action, no send after loss of access or budget and no rewrite for protected answers. Record recovery outcome, usage and unchanged original text where applicable.

## AV-10 · Bind task criteria and workflow roles

Prerequisites are an owner, a signed-in outsider, a verifier and at least two reviewer choices.

1. Open Workflows, set two reviewers and one verifier, and enter “Check both the display and submission path.” as additional verification criteria. Switch interface language and adjust the reviewer count. Confirm the draft survives.
2. Launch a review of “Check revision B”. Have one reviewer ask for the branch and answer “main”. Inspect each role's rubric and the refreshed workflow details.
3. Repeat the API submission with the same request ID, then change its criteria. Send 1001 characters under a new ID. Try to open the thread as the outsider. Send a separate ordinary follow-up as owner.

Expect consistent checks and localized labels. An identical retry returns the same thread. Changed retries return 409, overlong input returns 422 and the outsider gets 404. The unrelated follow-up has no workflow checks. Inspect the resumed evaluator for the latest answer and the correct slot instructions. Check the parallel review budget in the controlled workflow test with two Workers. Record status codes, role labels and request IDs.

## AV-11 · Check inline counterevidence within task scope

Prerequisites are an owner, the read-only Reader from AV-01 without designation and a reviewer with a distinct private lookup.

1. Repeat AV-07 with the Reader and the short source “Daily check retired. Daily check remains mandatory under the replacement rule.” Ask whether the check remains mandatory. Request a search for “Daily check” in section 1.
2. Inspect both matches, return a satisfied grade for a correct answer and repeat with a missing term. Repeat without a search on a complete inline transcript. In a separate run attach malformed search arguments to a favorable verdict and check that the verdict is rejected.
3. Launch a workflow with different reviewer and verifier receipts. Inspect the verifier's grading input and available search results for private reviewer text.

Expect the complete search and direct grade to work, the missing term to prevent a pass and no private reviewer receipts in the verifier. Record checked identifiers and the MCP call count. Confirm that only local search and structured grading are available to the grader.
