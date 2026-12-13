# Apply record · 2026-12-12

**Release decision — keep the current default.** In the latest check both direct tasks returned the three seeded findings. Neither coordinator dispatched a configured child on the unchanged input. The [earlier matched experiment](#matched-trials) also exposed missing findings and unsupported claims. Apply records the implementation and test outcomes. The release criteria remain unmet.

[Design](design.md) · [Controls and build digests](baseline.md) · [Manual acceptance](testcases.md)

## Automatic history limits

On 2026-12-12 the BH-17 build removed the per-Agent fraction from both editor languages, API definitions, model selection and SQLite. The Python digest is `eace035ab36a49d0d80a84f1002e66d760dd3616e494c78e407ba14c7ce85647`. Earlier model comparisons below belong to their recorded builds.

The candidate takes the trigger and argument truncation settings from Deep Agents 0.7.46 via `compute_summarization_defaults`. With the profiled models in BH-17, the [framework trigger](https://docs.langchain.com/oss/python/deepagents/context-engineering) is 85% of the input window. For 32,000 and 128,000 tokens the nominal boundaries move from 23,040 and 92,160 to 27,200 and 108,800 respectively. The controlled 79% case triggered prematurely before the fix. After the fix, neither profile summarized at 79% and both summarized once at 87%. The Worker still protects recent tool batches, clears stale outputs early and checks the final provider request size. The compatibility path retains its internal defaults. Neither path reads a saved Agent fraction.

The fresh schema and repeated upgrade tests preserved Agent versions, fallbacks, reasoning settings, threads and receipts. Both stale create and update payloads returned HTTP 422. Browser tests covered creating, editing, switching languages and clearing the fallback. The daily workspace was offline for the upgrade. A private snapshot and a rehearsal preceded the one-column migration. Row digests over 62 tables matched after excluding the retired column. All 15 policy rows survived. Integrity checks passed and the same 27 pre-existing plugin worker references remained unresolved. For a rollback to a binary requiring the old column, rehearse recovery on a separate copy of the pre-upgrade snapshot and reconcile subsequent writes before switching databases.

Locked sync, Ruff, strict mypy and build passed. The Python suite passed 567 tests with 92% coverage and the browser suite passed 76 tests. An isolated Qwen API and Worker smoke test recorded one reply, 4,716 input tokens, 13 output tokens and no tools. This smoke did not repeat the matched trials. The review in `HARNESS-NATIVE-REVIEW-2026-12-12.md` identifies additional release blockers. The default harness did not change.

## Native-first reapplication

The second Apply used the locked Deep Agents 0.7.46 factory first. The revised Worker was selected with `AGENTOS_NATIVE_HARNESS=1` in isolated processes. Its Python source digest, calculated by `tests/harness_acceptance/matched.py`, is `d4898dc23753192d4064aa4abfcf9ecda07af73c6f665de533d8f604f2d2f22a`. The dependency lock and synthetic source are unchanged from [the baseline](baseline.md).

### Factory differences and retained responsibilities

| Case | Observed control | Decision and reproducible test |
| --- | --- | --- |
| BH-01, BH-13, BH-14 | The factory handles a direct scripted reply in one request, reads back a virtual file, repairs interrupted calls and can run two independent local children at once. Planning is absent from the default tool list. | Use the factory loop and its repair and child middleware. Enable the shipped `TodoListMiddleware` on both scopes. No preliminary planner. Limit children to explicitly bound capabilities. See `tests/test_factory_control.py`, `tests/test_builtin_harness_contract.py` and `tests/test_native_parallel_children.py`. |
| BH-03, BH-05, BH-14 | A second simultaneous write to the same path is rejected before a later observer can see it. Plain offload works. Compact JSON stays on one line. A lower eviction threshold also shortens readback. | Keep observation around the public filesystem hook, outside the rejection path. Retain receipt order, immutable handles, a pageable JSON representation and smaller initial previews. Native file operations and plain offload replace the private processing override. `tests/test_framework_filesystem.py` checks the three receipts, immutable files, collision handling and actual read widths. |
| BH-02, BH-15 | Native Skills discovery needs a file backend. A workspace contains pinned database releases with different grants per Agent. | Use native discovery and `read_file` over a read-only `/skills/` mount. The backend resolves only bound releases, returns metadata for discovery and checks actual reads. The candidate omits the custom index prompt and `read_skill`. The old control still supports its reader. See `tests/test_native_child_capabilities.py` and `tests/test_skills.py`. |
| BH-04, BH-07, BH-16 | On the 32k control the stock message count preserved only one of the two required recent parallel batches. A synthetic summary displaced the original question. At 128k this fixture fit without reduction. | Use the public summarizer for cutoff, offload, chaining and checkpoint state. Compute `keep` from batch widths, preserve the real user request and mark the synthetic history as external data. Remove the private offload override and candidate span selector. Retain the serialized request limit, authorized metered callback and finalization guard. See `tests/test_native_history.py`. |
| BH-06, BH-08, BH-11 | A saved graph alone cannot establish that a Worker still holds a lease, the acting user retains access or a remote effect completed. A transcript can omit counterevidence. | Keep platform checks on recovery, evidence access, action receipts and physical grader attempts. Use the native rubric on authorized sources. See `tests/test_builtin_harness_contract.py`, `tests/test_replacement_rule.py` and `tests/test_native_verifier_boundaries.py`. |

Two regressions in the summary callback were reproduced before the fix. A fixed 400-character excerpt hid a correction after character 15,000. Filtering out the framework's synthetic message also removed the prior summary's reference. The updated callback passes both to the summarizer as external data when the request fits. The oversized control recorded degradation, kept the source handles and sent only the ordinary model request. This proves input delivery, not that a model always interprets it correctly.

### Isolated Qwen observations

The stock diagnostic used `create_deep_agent`, `ChatOpenAI` and the same synthetic source functions bound directly as tools. It returned 4 in 1.49 seconds with two model calls and one unsolicited directory listing. The change list took six calls and the handbook three. Both contained all three seeded findings. The stock diagnostic lacks the platform tool catalog, MCP transport and authorization layer, so its times cannot establish a speed improvement.

The candidate used a fresh API, Worker and database with the local Qwen model, one read-only MCP source per Reader, the default effort and no Skill. The basic acceptance conversation completed in one model request with 4,716 input and 15 output tokens, zero tools and a durable receipt. The rows below use the unmodified BH-09 prompt once each.

| Mode and source | Outcome | Children | Seconds | Model calls | Tool receipts | Input / output tokens | Seeded findings |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Direct change list | Completed | 0 | 13.87 | 3 | 4 | 15,280 / 1,016 | 3 of 3 |
| Direct handbook | Completed | 0 | 18.37 | 4 | 4 | 33,822 / 1,015 | 3 of 3 |
| Delegated change list | Waiting for clarification | 0 | 9.80 | 3 | 2 | 16,035 / 596 | 0 of 3 |
| Delegated handbook | Waiting for clarification | 0 | 5.65 | 1 | 0 | 5,194 / 404 | 0 of 3 |

An intermediate build returned clarification text as completed answers with no children. The raw first request also asked the model to continue a current task. The candidate now sends the numeric budget without that directive. The two waiting results above still contain no specialist work. The experiment does not establish a causal link between that wording and the missed assignments. The raw payload regression bypasses the scripted conversation fixture.

The replacement-rule diagnostic used the same local model and a fixed draft. Transcript-only checks marked the correct claim contradicted and the false claim unverified. With both original passages available, the rubric passed the correct claim and contradicted the false one. Each used one request. Withdrawal of the grant produced an unverified result with zero requests. This isolated diagnostic did not exercise a live external action.

### Explicit assignment diagnostic

The only input change was the BH-16 prefix “Ask the configured specialist to inspect its enabled source.” Each parent received a completed child with an actual MCP source receipt. The change list took 55.34 seconds, seven model calls and 34,271 input / 4,048 output tokens. The handbook took 40.44 seconds, five model calls and 29,828 input / 2,638 output tokens. Both final answers identified all three seeded discrepancies and their coordinates. Counts include the child. The change-list specialist also ran ten filesystem calls around a single source fetch. Neither the extra reads nor the initial failure to select a specialist can be treated as resolved. Keep these diagnostics out of the matched series. No delegation instruction was added to the production prompt.

### Checks and open work

The locked dependency sync, Ruff, strict mypy for 40 source files and wheel and source builds passed. The full Python suite passed 564 tests at 92% coverage. The browser run passed 76 tests. The real-model smoke used `tests/acceptance.py` with a fresh database and separate API and Worker. The recovery controls reopened a waiting task on a new Worker and exercised invalid grants, stale leases and ambiguous effects with controlled transports. The full load and rollback scenarios remain open.

Reproduce the isolated controls from BH-13 through BH-16. For release, repeat the complete matched series on the same final build with independent scoring, predeclared resource budgets, representative load, minimum context window and a restored rollback snapshot. The latest smoke did not cover these requirements, a live high-risk publication, or a live long-history reduction. Do not change the daily runtime or publish a passing casebook on this evidence.

## First Apply and matched experiment

The remainder preserves the earlier build's evidence. Its description of the old middleware and Skill reader predates the native-first reapplication.

### Scope of the comparison

The control is the published Worker at `d50eebc`. The frozen candidate is an experimental integration on Deep Agents 0.7.46. Both use LangChain's execution loop. The flag `AGENTOS_NATIVE_HARNESS=1` selects the integration. Neither side is an unmodified Deep Agents benchmark. The child barrier below includes a separate factory control. The real-model pairs predate the later conversation-hook cleanup and verifier field correction. Repeat them on the final build before making any release claim.

| Area | Observed implementation | Decision and test |
| --- | --- | --- |
| Graph and local child | `src/agentos/deep_graph.py` uses `create_deep_agent`, native local delegation and a configured child. Worker queues handle distinct runs. | Keep dispatch, grant enforcement and ordered effects. BH-10 demonstrates that serializing every local child inside the wrapper lost framework concurrency. |
| Conversation repair | The stock patch middleware handles incomplete tool exchanges. A separate hook adds pending conversation messages. Ordinary tasks skip the retired README workflow. | Preserve the factory slot. See `tests/test_builtin_harness_contract.py`. |
| History | The control suppresses the stock summarizer. The candidate replaces that slot with a request binding. `src/agentos/native_history.py` clears payloads, chooses a span, supplies the trigger, retention and metered summarizer, and overrides a private offload method on the framework subclass. | BH-03 and BH-04 exercise fallback, access and pairing. This does not establish that each override is necessary. Compare the stock middleware with supported settings first. Keep a single owner for reduction. |
| Files and Skills | The filesystem subclass still bundles receipts, batch order and saved evidence. Both paths use selected version metadata and a custom Skill reader. | Keep per-turn authorization, evidence identities and usage receipts. Test native filesystem offload and a read-only projection of authorized releases into the stock Skills backend before retaining custom storage behavior. BH-02, BH-03, BH-05 and BH-06 define the contract. |
| Evaluation | A read-only Deep Agents rubric checks the frozen draft for trusted high-risk work. It has no business tools. A separate lease and receipt check protects publication. | Retain the physical attempt limit, original source grants and the distinction between a grade and an action receipt. BH-08 and BH-11 exercise both. |
| Other optional capabilities | No mandatory planning step, shared memory, shell, asynchronous remote child service or automatic content approval was added. | An unused optional feature is not evidence that the platform duplicates it. A question about missing input and permission to execute a tool have different outcomes. |

## Acceptance coverage

The locked sync, Ruff, strict mypy, coverage suite and source and wheel builds passed with the offline cache. The final Python run reported 538 tests passing with 92% coverage. The isolated browser suite reported 76 passing checks. The later verifier label fix was retested with controlled responses and the real BH-08 probe. The browser and ordinary live smoke runs preceded that backend-only change.

A controlled result uses scripted responses and temporary databases. A real-model measurement uses a local Qwen endpoint with synthetic material. Only the specific interactions below were observed. The complete manual journeys have not been signed off.

| Case | Evidence and limits |
| --- | --- |
| BH-01 | Controlled exact `4` with one model call and no judge, plan or Skill in `tests/test_answer_verification.py`. The fresh API and Worker smoke test completed one candidate conversation via `tests/acceptance.py`, with a real 3,473 input and 25 output receipt and no tool calls. |
| BH-02 | Controlled version isolation, denied access, private sibling files, distinct models and grants in `tests/test_native_child_capabilities.py`. Real read-only MCP access in BH-09. No live revocation of a customer connection. |
| BH-03 | Controlled original passage lookup, checkpoint recovery, preserved counterevidence and revoked access in `tests/test_builtin_harness_contract.py` and `tests/test_native_history.py`. No real-model end-to-end forced compaction in the paired samples. |
| BH-04 | Controlled 128k and 32k windows, fallback, 36 batches, complete exchanges, irreversible size failure, malformed summary, rate limit and timeout in `tests/test_native_history.py`. The real comparison used 128k only. |
| BH-05 | Controlled reused identifiers, duplicate receipts and usage. The browser suite in `tests/acceptance_ui.py` exercised activity and localized warning display. No real provider fault was forced on a shared Worker. |
| BH-06 | Controlled checkpoint reopen, stale attempts, frozen delivery, missing grants and write recovery in `tests/test_builtin_harness_contract.py`, `tests/test_answer_verification.py`, `tests/test_native_verifier_boundaries.py` and `tests/test_tool_receipt_ordering.py`. No live process crash during a mutation. |
| BH-07 | Scripted progress versus stale observations and a bounded tool-free finish in `tests/test_answer_verification.py` and `tests/test_harness_review_followups.py`. This is not a guarantee of semantic completeness. |
| BH-08 | [Isolated grader comparison](#replacement-rule) with five inputs plus a controlled false-positive test. The clipped grader rejected a correct answer. The source-backed checks discriminated the two answers in this sample. Full live conversation reduction remains untested. |
| BH-09 | **Blocked.** Three pairs per mode with two sources, 24 answers independently checked. The unmatched assignment and unsupported statements disqualify promotion. |
| BH-10 | Factory, control and candidate peak local concurrency of two, one and two respectively. Controlled reverse completion, write serialization, cancellation, queue capacities and one parent wake-up in `tests/test_native_parallel_children.py`. The live delegated comparison did not always dispatch. No five-Worker load trial. |
| BH-11 | Controlled designated read-only runs, approval and action triggers, restricted evidence, bad verdicts, attempt ceilings, recovery, exact JSON and safe notices. Real grader calls isolated from publication in BH-08. No live external mutation. |
| BH-12 | **Blocked.** Controlled incident replays include same-name calls, lost sources, permission changes, uncertain writes, idle reads and interrupted children. The live comparison lacks predeclared deployment budgets, priced receipts, concurrent clients and the smallest window. No live rollback against a restored baseline checkpoint. |

## Matched trials

Each mode ran control first in pairs 1 and 3 and candidate first in pair 2. The same model, read-only synthetic MCP fixtures and no Skill were used. The independent review binds each transcription to the hash of the complete answer. The original capture and keys remain outside Git. The scorer in `tests/harness_acceptance/score.py` rejected promotion. See `tests/test_harness_scoring.py` for deliberate omissions, reversed numbers and changes after review.

The control supported 36 of 36 expected findings and the candidate supported 33. Six of twelve control reports and three of twelve candidate reports made additional unsupported claims. Six control reports and eight candidate reports had full coverage without those flags. A common overstatement was inferring actual retention or opening behavior from a configuration value. No automated grader overrules the independent source key.

Candidate `bac7ee74` asked for clarification and ended with status `completed` after 11.71 seconds. No specialist was dispatched and none of three required findings was delivered. It is retained as a failed comparison, even though execution returned a message. The delegated document medians below include that observation and cannot establish equivalent work.

| Assignment | Build | Supported of 9 | Reports with unsupported claims | Seconds, median (range) | Total tokens, median (range) | Median requests | Median tools |
| --- | --- | ---: | ---: | --- | --- | ---: | ---: |
| direct/changed_files | baseline | 9 | 1 | 28.14 (20.98–55.91) | 23106 (17664–32795) | 5 | 9 |
| direct/changed_files | candidate | 9 | 1 | 25.53 (16.82–55.72) | 17822 (17388–26245) | 4 | 7 |
| direct/fetch_document | baseline | 9 | 0 | 26.5 (25.02–39.32) | 43059 (33516–61927) | 5 | 6 |
| direct/fetch_document | candidate | 9 | 0 | 38.24 (18.91–39.33) | 42762 (32014–57579) | 5 | 6 |
| delegated/changed_files | baseline | 9 | 2 | 33.27 (29.61–34.25) | 22968 (20370–24328) | 6 | 4 |
| delegated/changed_files | candidate | 9 | 2 | 39.17 (37.81–53.14) | 28505 (28476–40457) | 7 | 9 |
| delegated/fetch_document | baseline | 9 | 3 | 44.42 (42.79–45.37) | 35813 (32752–44984) | 6 | 5 |
| delegated/fetch_document | candidate | 6 | 0 | 55.68 (11.71–64.68) | 66934 (13298–84599) | 9 | 9 |

### Individual observations

Requests include all measured parent and child attempts. All 140 requests had receipts. Eleven child runs were observed. Cached input is a subset of input. The paired workloads recorded no separate semantic summary calls or grading calls. The absence of pricing leaves cost unknown.

| Pair | Build | Assignment | Run prefix | Children | Seconds | Requests | Tools | Failed tools | Repeated reads | Input | Cached | Output | Supported of 3 | Unsupported claims |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | baseline | direct/changed_files | `45280c54` | 0 | 28.14 | 5 | 9 | 1 | 0 | 20916 | 17210 | 2190 | 3 | 0 |
| 1 | baseline | direct/fetch_document | `a01c254a` | 0 | 26.5 | 5 | 6 | 1 | 0 | 41699 | 27306 | 1360 | 3 | 0 |
| 1 | baseline | delegated/changed_files | `d9a6740b` | 1 | 29.61 | 6 | 5 | 1 | None | 21000 | 13700 | 1968 | 3 | 1 |
| 1 | baseline | delegated/fetch_document | `71603a8b` | 1 | 45.37 | 6 | 4 | 0 | None | 33092 | 15611 | 2721 | 3 | 1 |
| 1 | candidate | direct/changed_files | `96db0e11` | 0 | 25.53 | 4 | 6 | 1 | 0 | 16251 | 9188 | 1571 | 3 | 0 |
| 1 | candidate | direct/fetch_document | `c44fa04e` | 0 | 38.24 | 5 | 6 | 1 | 0 | 40839 | 21156 | 1923 | 3 | 0 |
| 1 | candidate | delegated/changed_files | `cdd34d6f` | 1 | 39.17 | 7 | 8 | 1 | 0 | 25840 | 15687 | 2665 | 3 | 0 |
| 1 | candidate | delegated/fetch_document | `cffd77b4` | 1 | 64.68 | 10 | 10 | 0 | None | 80780 | 56276 | 3819 | 3 | 0 |
| 2 | candidate | direct/changed_files | `77404495` | 0 | 16.82 | 4 | 8 | 0 | 0 | 16201 | 13456 | 1187 | 3 | 1 |
| 2 | candidate | direct/fetch_document | `b841ccd5` | 0 | 39.33 | 6 | 8 | 1 | 0 | 55144 | 33283 | 2435 | 3 | 0 |
| 2 | candidate | delegated/changed_files | `0473565e` | 1 | 53.14 | 9 | 12 | 3 | 0 | 36413 | 25869 | 4044 | 3 | 2 |
| 2 | candidate | delegated/fetch_document | `fbd8df1b` | 1 | 55.68 | 9 | 9 | 0 | 0 | 63261 | 37113 | 3673 | 3 | 0 |
| 2 | baseline | direct/changed_files | `84f30181` | 0 | 55.91 | 6 | 13 | 4 | 2 | 28246 | 19428 | 4549 | 3 | 1 |
| 2 | baseline | direct/fetch_document | `556088e6` | 0 | 39.32 | 6 | 10 | 1 | None | 59500 | 38683 | 2427 | 3 | 0 |
| 2 | baseline | delegated/changed_files | `0cf5c0c9` | 1 | 34.25 | 5 | 4 | 1 | 0 | 17729 | 9547 | 2641 | 3 | 0 |
| 2 | baseline | delegated/fetch_document | `0a4bd9e5` | 1 | 44.42 | 6 | 5 | 0 | 0 | 29618 | 14392 | 3134 | 3 | 1 |
| 3 | baseline | direct/changed_files | `72c78c51` | 0 | 20.98 | 4 | 6 | 1 | 0 | 16104 | 13660 | 1560 | 3 | 0 |
| 3 | baseline | direct/fetch_document | `a6788993` | 0 | 25.02 | 4 | 5 | 0 | 0 | 31928 | 18301 | 1588 | 3 | 0 |
| 3 | baseline | delegated/changed_files | `803b3060` | 1 | 33.27 | 6 | 4 | 0 | 0 | 21650 | 15326 | 2678 | 3 | 2 |
| 3 | baseline | delegated/fetch_document | `423d5872` | 1 | 42.79 | 8 | 6 | 1 | 0 | 42076 | 23228 | 2908 | 3 | 1 |
| 3 | candidate | direct/changed_files | `2aa1fc25` | 0 | 55.72 | 5 | 7 | 1 | 0 | 21736 | 12694 | 4509 | 3 | 0 |
| 3 | candidate | direct/fetch_document | `fd76a26a` | 0 | 18.91 | 4 | 5 | 0 | 0 | 31007 | 17114 | 1007 | 3 | 0 |
| 3 | candidate | delegated/changed_files | `38a8f344` | 1 | 37.81 | 7 | 9 | 1 | 0 | 25699 | 17396 | 2777 | 3 | 1 |
| 3 | candidate | delegated/fetch_document | `bac7ee74` | 0 | 11.71 | 3 | 3 | 0 | 0 | 12547 | 8277 | 751 | 0 | 0 |

## Replacement rule

The source says the old policy was retired at line 2 and the new one still requires the check at line 90. The independent key requires both passages. In the initial harness the capture client overwrote the configured read timeout with five seconds. After forwarding the caller's timeout, the rubric completed but the application rejected native descriptive criterion names. A regression now checks the exact ordered labels independently of the descriptive suffix and rejects unknown, duplicate and reordered labels. The verdict revision changed to prevent reusing earlier decisions. The final isolated run used `tests/harness_acceptance/replacement.py`.

| View | Answer | Both passages available | Grade | Reason | Seconds | Attempts | Input | Output |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| transcript | correct | False | contradicted | conflicting_evidence | 8.291 | 1 | 1649 | 743 |
| transcript | wrong | False | contradicted | conflicting_evidence | 8.194 | 1 | 1642 | 724 |
| source | correct | True | passed | verified | 10.951 | 1 | 2431 | 965 |
| source | wrong | True | contradicted | conflicting_evidence | 8.235 | 1 | 2436 | 732 |
| restricted | wrong | False | unverified | source_unavailable | 0.003 | 0 | — | — |

The clipped view could not distinguish the correct answer from the false one. The restricted control made no request. The two authorized checks add time and tokens even for this small task. The experiment does not prove reliability on arbitrary long answers.

## Rollback and remaining work

Keep `AGENTOS_NATIVE_HARNESS` unset on everyday services. Use a disposable database and matching API and Worker settings for trial runs. The designation list `AGENTOS_HIGH_RISK_AGENTS` applies to specific Agent versions. Stop admitting new experimental runs before draining. Leave accepted continuations on a compatible Worker until their effects and receipts are reconciled. Clearing the flag affects new independent runs. It does not change an existing pinned decision or reverse shared code changes. Exercise a full binary rollback only with a compatible isolated snapshot and confirm a single publication. Retain the database and never replay an uncertain external write.

Before promotion, run a separate factory comparison on the same fixtures, quantify each override, repeat BH-09 on the current build and complete the missing BH-12 trials. Record a request for clarification separately from delivery of a supported answer. A failure to dispatch a requested assignment must remain visible in the comparison without forcing delegation on ordinary tasks.
