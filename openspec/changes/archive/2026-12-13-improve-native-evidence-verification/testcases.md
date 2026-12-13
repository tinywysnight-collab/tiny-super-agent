# Native evidence verification acceptance

## Shared setup

As workspace owner, follow the initialization instructions in `README.md`. Run a loopback Chat Completions stub and a disposable HTTP MCP server. Set `AGENTOS_MODEL_URL` to the stub's base URL, `AGENTOS_MODEL_KEY` to a nonempty dummy key, `AGENTOS_NATIVE_HARNESS=1` and a fresh absolute `AGENTOS_DB` for both processes. Start `uv run agentos serve --port 5184` and `uv run agentos worker` on an isolated host or substitute a free port. Sign in, connect the disposable server, refresh its catalog and enable only fixture tools on a test Agent.

Create each ordinary task through an authenticated `POST /api/tasks` with `X-Workspace-Request: 1` and a JSON body such as `{"text":"Compare the East and West May totals.","request_id":"ev01-a","agent_id":"<fixture agent ID>","verification_criteria":"Check each stated value against its source."}`. Replace the prompt and use a fresh request ID for every new task. Open the returned thread in the workspace. Use the tool definitions offered in each provider request, including the Agent's actual tool IDs. Inspect request counts, the MCP server's operation counters and the execution log. Use synthetic values only. Never copy credentials, real evidence or private reasoning into logs.

Use `tests/test_mcp_required_inputs.py` for sample lookup definitions and calls. For graded cases, `tests/test_large_answer_verification.py` supplies a sample lookup response and `tests/test_native_revision.py` supplies a verdict including the Task criterion. The stub must answer with a single requested action per grading step and unique tool call IDs. Use `tests/test_evidence_repair.py` for partial lookup, correction and failure sequences. Use `tests/test_evidence_passages.py` and `tests/test_evidence_overflow.py` for EV-09 and EV-10 fixtures.

## EV-01 Correct an incomplete read

**Prerequisites and role** The owner enables a read-only `lookup` requiring `region` and `period` with synthetic May totals East 3 and West 5.

1. Ask "Compare the East and West May totals." Return a batch with a complete East read and a West read missing `period`.
2. Inspect the tool responses. Have the model resubmit the West call with `period` set to May. Finish with totals East 3 and West 5.
3. Repeat with eight active MCP operations selected on the Agent. Have the caller read the advertised `/mcp-tools/<entry>/SKILL.md` before the batch. Repeat with a general-purpose child performing discovery and the batch.

**Expected and evidence** For each run the server sees only two valid reads, East then corrected West. Count calls to the lookup operation separately from discovery. The execution event `mcp_input_rejected` has `missing_count=1`. The invalid call produces recoverable local feedback, no remote failure receipt and no private argument values in its diagnostic. Record tool IDs, order, counts and the corrected outcome.

## EV-02 Keep operation boundaries and server-provided values

**Prerequisites and role** The owner sets up an approved synthetic update with required fields `record`, `idempotency_key` and `enabled`. The platform supplies the idempotency key. A member has no grant to a second operation.

1. Request an update without the record ID. Inspect the remote counter and pending operations.
2. In a separate approved task send `{"record":0,"enabled":false}`. Do not provide the server-supplied idempotency token.
3. As the member attempt the ungranted operation. Repeat a read with a missing sensitive field in a disposable schema.

**Expected and evidence** An incomplete operation creates no external effect or uncertain write. Presence checks accept zero and false. Access remains restricted. Save sanitized counters, outcome and grant decisions. No secret or ungranted schema is returned.

## EV-03 Find decoded source material

**Prerequisites and role** The owner configures a large synthetic record list with filler exceeding 160,000 characters, an embedded quoted term `region["East"]` and a later replacement rule. Use separate reads for the record list, two resource blocks in one response and a small structured result. Include `East rule` followed by a newline and `replaced in May` in one text field.

1. Ask "Is the East rule active?" Have the Agent make all three reads and state that the replacement applies.
2. Search the frozen observations for the quoted term, the phrase `East rule\nreplaced in May` with an actual newline and the replacement. Inspect the provider's tool-result message.
3. Repeat with a phrase formed by joining the end of one resource and the start of another or by using a generated index heading.

**Expected and evidence** Original wording and contrary passages are recoverable with receipt, segment and offset. Nested or small structured fields without stable root lines can be searched without a line number. No duplicate raw and decoded hits or matches across unrelated blocks occur. Save the synthetic hit counts and final status.

## EV-04 Resolve a cited range / Deny an unavailable source

**Prerequisites and role** An owner and member use separate tasks. The owner has a numbered policy document with an old rule on line 2 and a replacement on line 4. Use the same run’s receipt number and the one-based lines displayed in the root text view. Keep a range within one source segment, 40 lines and 2,200 characters.

1. Ask for a concise answer with a source. Confirm the model-facing hint favors precise receipt ranges while respecting the requested output format. Return a claim with a matching range such as `[R37:L2-L4]`, replacing the ID and lines with those observed.
2. Request the exact reference through the local grader lookup. Include a neutral term for the replacement as well. Check the excerpt and complete the native verdict. Repeat with only the neutral term in the lookup. The cited range should still arrive automatically.
3. Repeat with a malformed marker such as `[R37:2-4]`, an out-of-bounds range, another task's ID, a private note, a partial shared window and a revoked grant. Try an answer constrained to JSON with no citation field.

**Expected and evidence** Only the permitted source range resolves. Invalid locations cannot authorize new reads or support a pass. No private note or undisclosed window appears in the grading requests. The requested answer format is retained. Save receipt IDs, bounds, verdicts and server counters.

## EV-05 Repair only the missing checks

**Prerequisites and role** The owner configures a document containing `East total 3`, `region["West"] total 5` and `West revised to 6` on successive lines followed by 160,000 filler characters. Return two paragraphs, "East total 3." and "West total 6.", separated by a blank line.

1. Have the grader issue one batch with `{"checks":[{"section":1,"term":"East total"},{"section":2,"term":"PRIVATE absent"}]}`. Inspect the next model request.
2. Confirm that the East excerpt remains present. Supply a replacement for the missing West check using `{"checks":[{"section":2,"term":"West revised"}]}`.
3. Inspect the final grading input and submit a complete verdict. Repeat with a failing verdict on an eligible draft, one isolated correction and a fresh evaluation.

**Expected and evidence** The second request supports only a targeted repair. The third carries the complete evidence and offers only the verdict. No extra MCP calls occur. Record request IDs, stage counts, usage and sanitized missing sections. The new evaluation starts with an independent search and its own conditional repair allowance. It can find the same excerpts again.

## EV-06 Keep ordinary evaluations bounded / Preserve unresolved evidence and reject excess actions

**Prerequisites and role** The owner uses EV-05 and a second task with a single small observation.

1. Return an inline verdict for the small task and a fully successful lookup for the large task.
2. In fresh runs send no matching terms, an omitted section, a mixed lookup and verdict, a duplicate call or a term in 49 nonoverlapping passages separated by 800 filler characters each.
3. After partial success attempt a repair of an already covered section, reuse the failed query, relabel an already supplied term or citation as a missing check, return a premature verdict or use a different missing term that still misses.

**Expected and evidence** Ordinary grading needs at most two physical requests. Invalid responses and unresolved searches cannot pass or request an extra verdict. Record physical request counts, failure reasons and the unchanged draft.

## EV-07 Preserve unresolved evidence and reject excess actions under recovery

**Prerequisites and role** The owner uses EV-05 with a controllable provider, a small task input limit and a disposable grant.

1. Set available input below the next request estimate after the partial result. Repeat with a short deadline.
2. In another task revoke access after a lookup and before the next send. Verify the provider counter.
3. Pause the provider on a grading step, stop only the test Worker, expire its lease in the isolated fixture and start a replacement Worker using the same database.

**Expected and evidence** Blocked requests do not leave the platform. Lease replacement cannot reset physical attempts or replay an external operation. Save request and receipt counts by round, warning outcomes and preserved draft details. For controlled changes to the temporary fixture between responses, use the budget, clock, grant and lease setup in `tests/test_evidence_repair.py`.

## EV-08 Inspect an incomplete or repaired search

**Prerequisites and role** The owner has the EV-01 rejection, a successful repair, an unverified search and an older task without the new diagnostics. Use a unique synthetic unmatched term.

1. Open each execution log in English, then switch to Simplified Chinese.
2. Check the missing input count on the rejected call. Compare the search summary with the observed number of checks, missing section IDs and whether repair occurred.
3. Inspect diagnostic event data and refresh the page. Check whether the synthetic private term, passages, credentials or model reasoning appear in the diagnostic.

**Expected and evidence** Labels are localized, counts and affected sections agree with the synthetic fixture and older events remain readable. No sensitive diagnostic data appears. Record screenshots or text assertions for both languages.

## EV-09 Merge overlapping passages without losing evidence

**Prerequisites and role** As owner use the EV-05 setup. Return a document beginning with `April rate 3`, then `April rate corrected to 4` on the next line followed by 160,000 filler characters. Use two answer paragraphs, "The April rate was 3." and "The corrected rate is 4."

1. Request both `April rate` for section 1 and `corrected to 4` for section 2. Inspect the returned tool message in the test provider.
2. Repeat with 60 adjacent copies of `April rate` in the first paragraph of the source and a final correction immediately after them. Confirm that all text within the matching windows survives.
3. Repeat with the same text in independent receipts and separate resource blocks. Repeat with a literal on each side of an undisclosed shared range, using the window fixtures in `tests/test_evidence_text.py`.
4. In a fresh task explicitly cite the first line and search for the correction as in EV-04.
5. Try a separate document with 48 copies of `region East record` separated by 800 filler characters. Keep over 160,000 characters of additional filler so that local search is required. Query `region East` and `East record` for two paragraphs about the East region. Repeat with 47 copies, an absent third check and one isolated `West region restored` line for the replacement.

**Expected and evidence** Overlapping windows in one segment share a bounded excerpt with its starting location and both checks. The correction remains visible. Different sources and gap boundaries stay separate, and cited lines are preserved exactly. The two shared checks fit exactly 48 windows without a repair. With 47 shared windows and a gap the next lookup has one passage available. Record the synthetic passage counts, section associations, first line, verdict and request count.

## EV-10 Preserve precise checks when another query is too broad

**Prerequisites and role** As owner use the EV-05 fixture. Append 50 occurrences of `district` separated by 800 filler characters. Include `West district revised to 6` at the end. Keep the two EV-05 answer sections.

1. In one lookup use `East total` for section 1 and `district` for section 2. Inspect the second provider request for instructions to narrow the broad term, the remaining passage allowance and the section number. Repeat in reverse order in a new task.
2. Return one replacement for section 2 using `West district revised`. Inspect the final request and submit the synthetic verdict.
3. Repeat with an additional absent term in section 2. Check that the grader can distinguish the two gaps. Replace both using separate new terms from the source in that section.
4. In fresh tasks make all checks too broad, return an overly broad replacement or reuse a successful term. Try 47 isolated East passages followed by two West replacement passages to exercise the combined cap. Repeat revocation and budget checks as in EV-07.
5. Open the execution log and verify the number of checks and any unresolved sections. Compare provider and server counters with the ordinary EV-06 task.

**Expected and evidence** The successful East check survives either order. The broad check sends no sample. Only the unresolved checks are eligible for one correction. Successful repair allows a verdict on request three with both original and replacement evidence. All-unresolved initial batches stop after the first request and failed repairs stop after the second. No extra external operation occurs. Save the stage counts, section numbers and sanitized outcomes.
