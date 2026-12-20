# Implementation tasks

Use the [manual casebook](testcases.md) and [design](design.md). Work from the multi-Agent roster and scheduling baseline. For each behavior, first demonstrate the intended failure with pytest and controlled transports, then implement and rerun. Use a fresh disposable schema in `agentos_test` for each test. The PW presets and phase controls described in the casebook are test-only work in the corresponding groups below.

## 1. Establish the tool contract and safe dispatch

- [ ] 1.1 Extend `tests/test_multi_agent_threads.py` for the four mode/wait combinations, malformed inputs and duplicate targets. Add strict boolean validation, schema help and normalized target checks in `src/agentos/context_tools.py`. Document the invocation contract in `README.md`. Verify default handoffs, no dispatch on invalid input and the PW-01 fixture marker check (PW-01, PW-02).
- [ ] 1.2 Add durable wait identity, item links, dispositions, uniqueness and indexes in `src/agentos/schema.sql` and document lock and retention rules in `docs/DATABASE.md`. Verify repeated initialization, referential integrity and recovery with `tests/test_postgresql_storage.py` (PW-07, PW-13).
- [ ] 1.3 Split internal peer interruptions from member questions in `src/agentos/deep_execution.py`. Publish the checkpoint, wait, parked caller and peer stages atomically in `src/agentos/store.py`. Add the PW-03 single-Worker fixture. Prove that no caller holds a Worker or advances its outer stage and async effects stay separate (PW-01, PW-03).

## 2. Return results and recover safely

- [ ] 2.1 Implement ordered results, failure and skip handling, snapshot isolation and bounded evidence, including multiple call IDs in one turn. Add PW-06 marker and context checks. Assert actual tool-result payloads, stable ordering, disclosure limits and no repeated completed work in worker tests (PW-01, PW-05, PW-06).
- [ ] 2.2 Link automatic continuation to the original interrupt, model selection, active budget and outer item. Keep current member answers and safe reruns distinct. Extend the acceptance fixture for PW-04, PW-07 and real tool observations. Verify concurrent finalization, takeover, blocked uncertain writes and caller synthesis after restart through `tests/test_checkpoint_rerun.py` and queue tests (PW-03, PW-04, PW-07).
- [ ] 2.3 Guard wait admission against cycles and hop overflow. Settle waits during removal, exhaustion, preemption and access revocation, including already queued resumes. Add PW-08 through PW-10 fixture controls. Verify no stranded dependency, stale continuation, wrong-user OAuth action or unrelated cancellation with multi-Agent and Channel tests (PW-08, PW-09, PW-10).

## 3. Retire configured specialists while retaining historical bindings

- [ ] 3.1 Update definition validation, serialization, version saving and API tests in `src/agentos/api.py`, `src/agentos/store.py` and `tests/test_delegate_configuration.py`. Add the PW-11 legacy definition fixture. Verify rejection of nonempty lists has no side effects and missing or empty lists never create delegate edges (PW-11).
- [ ] 3.2 Restrict specialist resolution to verified historical pins across startup, import, routes, Channels, enrollment, model snapshots and resume. Add the PW-13 legacy fixture and replace setup via retired APIs in delegation and dependent tests with preserved bindings. Verify `tests/test_delegation_runtime.py` and `tests/acceptance_delegation.py` still exercise actual specialist recovery and fresh bindings cannot recover delegates (PW-10, PW-13).
- [ ] 3.3 Keep `general-purpose` behind `task` and align graph exposure, discovery, descriptions and dispatch checks. Add PW-12 scope observations, update `README.md` and check context, Watchdog, MCP, skills, usage and tool regression tests for child isolation without reducing legacy coverage (PW-12, PW-13).

## 4. Make progress and evidence visible

- [ ] 4.1 Remove specialist controls, editor state and submitted IDs from the live UI. Localize helper descriptions, caller progress, peer actions, errors and cancellation. Verify English and Simplified Chinese screens, narrow layouts, drafts and pending question routing in `tests/acceptance_ui.py` (PW-04, PW-05, PW-09, PW-11, PW-12).
- [ ] 4.2 Link wait and continuation evidence across execution logs, usage, live events and traces. Verify safe metadata, correct roles, no duplicate charges and preserved legacy receipts in observability and access tests (PW-06, PW-07, PW-10, PW-13).

## 5. Verify the integrated behavior

- [ ] 5.1 Run `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` and `uv build`. Check the 80% core target and record outcomes with the cross-feature regression results (PW-01 through PW-13).
- [ ] 5.2 Run the casebook, `uv run python tests/acceptance_multi_agent.py` and separate live acceptance against the disposable test workspace. Record pass, failure, unexecuted steps, real receipts and any external blockers. Validate the change strictly and verify cleanup (PW-01 through PW-13).

## Workflow follow-up

- After verification passes, publish the entire casebook to `testcases/replace-specialist-delegation-with-mention-wait.md`, compare the copies byte-for-byte and update `testcases/README.md`.
- Archive the verified change and confirm its deltas in the main specs. Once both branches land, exercise a wait across Worker replacement on the combined Kubernetes build.
