# Shared context guidance acceptance

## Isolated setup

Use an owner account and a fresh SQLite database. Follow `README.md` and `testcases/use-native-grader-filesystem.md` for a disposable API, Worker, local scripted Chat Completions provider, authorized read-only lookup, and structured verdict. Use the same absolute `AGENTOS_DB`, `AGENTOS_NATIVE_HARNESS=1`, local model URL and dummy key for both processes. Keep all fixtures local. Use a unique request ID per task. Keep synthetic request captures in memory, recording only counts, roles, status strings and tool names. Never record credentials, private reasoning or real evidence.

As the owner send `POST /api/tasks` with `X-Workspace-Request: 1` and `{"agent_id":"<fixture agent>","text":"Compare East and West totals.","request_id":"cg-01","verification_criteria":"Use the latest totals."}`. Return "East total 3", "West revised to 6" on separate lines, followed by 160,000 filler characters to require file inspection. Use the observed receipt number for N in `/evidence/RN/1.txt`. Return "East total 3. West total 6." from the main model after a lookup. For a read return a native read_file call with offset 0 and limit 2, then return a structured grade. Use unique IDs. For pressure cases select a 32,000-token window and use synthetic ASCII reasoning on a tool response to tune the next request size, about three bytes per estimated token. Check task status and execution logs after each run.

## CG-01 Preserve the stable prefix on successive decisions

**Prerequisites** Owner and baseline setup with at least two decisions in each stage.

1. Submit the task, read once in each stage and return a grade.
2. Compare the first and second outbound messages and schemas within each stage, excluding the changing suffix. Inspect the result boundaries and conversation history.
3. Record message roles, status count and whether the prefix matches.

**Expected** Each decision has one current trailing context notice with remaining resources. It does not appear inside tool results, the system text or saved history. The unchanged portion of the prompt remains identical.

## CG-02 Recalculate context for the actual request

**Prerequisites** Owner and isolated setup with two bindings of different context sizes.

1. Return several distinct tool batches with enough synthetic data to cross 60%, 75% and the native compaction threshold. Provide a short summary if requested.
2. On a separate run return three HTTP 503 responses from a model with a 128,000-token window and route to a 32,000-token fallback. Compare each notice with the recorded input estimate and selected window. Subtract pending prior estimates from the starting input balance at every attempt.
3. Run `uv run pytest tests/test_main_context_guidance.py` for controlled projections and record before and after estimates and exposed tools.

**Expected** Cues escalate with pressure and reflect recovered space after compaction. Each retry reflects elapsed time and prior reserved usage. The fallback uses its own window. Advisory guidance alone does not disable main tools.

## CG-03 Share input across execution and verification

**Prerequisites** Owner, a disposable agent with a 5,000,000 input limit and a provider that can pause a response.

1. Return synthetic receipts totaling 4,000,000 input tokens before a main decision. Inspect the next request and finish with a draft.
2. Compare the first grade allowance with previous usage. Repeat with a lower usage total and confirm the unused amount remains available.
3. Interrupt the isolated Worker during an admitted grade, wait for lease expiry and resume with a replacement. Run `uv run pytest tests/test_grader_budget.py tests/test_delegation_budget.py` for recovery and narrower shared ceilings.

**Expected** Record the main closing warning, shared and run balances, prior sends and outstanding charges. Recovery restores no spent input. No fixed grading quota limits the cheaper run.

## CG-04 Reduce old inspection history by complete batches

**Prerequisites** Owner and large fixture with no inline citations.

1. Have the grader read two ranges in parallel and then list the directory. Use synthetic reasoning across both batches so the next request crosses the pressure threshold while the newest batch alone fits easily.
2. Inspect the projected request and return a passing verdict with only the listing left. Repeat with the latest batch reading actual content and return an adverse verdict to inspect any permitted correction.
3. Repeat with two 35,000-character reasoning blocks so pressure is between 85% and 90%. Request one additional read with 10,000 reasoning characters, then grade. Inspect the available tools and projected input.
4. Record retained IDs, result pairs, checked source counts, reduction diagnostics and the correction evidence. Use `uv run pytest tests/test_context_guidance.py` to reproduce the controlled threshold with the small test rubric.

**Expected** The original grading input and recent whole batches survive. Older absent reads cannot justify success or supply evidence to correction. An omitted batch stays out of later pressure estimates. A directory alone cannot verify the draft.

## CG-05 Reserve the last affordable verdict

**Prerequisites** Owner and large fixture, with multiple inspection slots left.

1. Read evidence and make the projected next request reach 90% occupancy. Inspect available tools and return a structured verdict.
2. Repeat with a small remaining run balance that fits one request but not two similar sends. Try a file call after closure.
3. Repeat with ample funds, first grading early and then using all slots. Record tool lists, attempted sends and task results.

**Expected** The closing request offers only GraderResponse and asks for explicit gaps. Unauthorized calls cannot run or pass. Ordinary early grades still work and the frozen cap remains effective.

## CG-06 Fail closed when protected inputs cannot fit

**Prerequisites** Owner and disposable setup. Use fixture data only.

1. Return a read with enough synthetic reasoning for the newest exchange alone to exceed 32,000 tokens. Compare provider counts with the task outcome.
2. Repeat with a small exchange but insufficient remaining input. Separately revoke the test lookup grant before the next send.
3. Run `uv run pytest tests/test_context_guidance.py tests/test_native_verifier_boundaries.py tests/test_lookup_retry_limits.py` for controlled admission, integrity and timing failures. Record reason codes and any extra sends.

**Expected** Unsafe requests are absent from provider logs. Context exhaustion is distinguishable from a cumulative budget denial. Invalid access, stale ownership and expired deadlines cannot confer verification or expose additional data.
