# Tasks

Use the [manual casebook](testcases.md) with the [design](design.md). For each behavior change, reproduce the failure in an isolated test first, record why it fails, then implement and rerun the focused checks. Keep the casebook current with the test fixture.

## 1. Worker web resolution and failure evidence

- [x] 1.1 Reproduce mapped synthetic DNS and mixed answers in `tests/test_web_search.py` and `tests/test_web_fetch_and_evidence.py`. Confirm the missing DNS reason fails first, then carry bounded reasons through `Problem`, nested search and Exa errors, safe adapter payloads and receipts. Test `sanitize_tool_diagnostic_result` with exact error and `reason` pairs, unknown values, persisted tool results, trace redaction and reload. Verify existing error codes and unrelated errors in SC-09 and SC-10.
- [x] 1.2 Test and implement the Worker-only mode parser and fixed encrypted resolver with verified bootstrap, dual-family NOERROR and truncation checks, alias limits, local `.svc` and `.cluster.local` exclusions at every hop, cancellation and propagated Run and tool deadlines. Verify the DNS timeout matrix and zero forbidden queries including CNAME targets. Run deterministic malformed, incomplete, timeout, private and recovery tests with no external network in SC-10.
- [x] 1.3 Connect the resolver explicitly to direct page fetch, weather and web search. Test the single `web` group toggle, rejected partial `system_tools`, old pins and offline `current_time`. Verify public dialing, Host and TLS identity, redirect checks, proxy precedence, denied overrides and unchanged MCP behavior in SC-09 through SC-11. Document the resolver, disclosure boundary, default and safe error meanings in `README.md` and check against receipts.

## 2. Deployment configuration

- [x] 2.1 Add failing managed and standalone render and startup tests in `tests/test_kubernetes.py`. Implement the optional chart value, schema validation and Worker environment mapping. Restrict `values.schema.json` to the two strings `system` and `google_doh`. Reject empty and whitespace values, compare omitted and explicit system templates and replace the missing-Helm `pytest.skip` in the render helper with an actionable failure. Exercise SC-12.
- [x] 2.2 Document prerequisites, operator opt-in, a system-mode alternative, per-Worker checks and rollback in `docs/KUBERNETES.md`. Run the documented render commands and check that no sandbox, Job, API or DNS policy changes in SC-12.

## 3. Assignment and retained storage

- [x] 3.1 Add fixtures for current, compatible and incompatible empty records (alone and mixed), seeded, used, blocked and ambiguous history in `tests/acceptance_sandbox.py` and regression tests in `tests/test_sandbox.py`. Set `AGENTOS_SANDBOX_HTTPS_PROXY` to a test-only placeholder under the controlled provider and verify SC-01 creates the second policy without network I/O. Verify schema isolation, foreign access denial and reproducible pre-fix duplication in SC-03 through SC-05.
- [x] 3.2 Make reassignment idempotent after access, replay and revision checks. Verify a live lease, shared group, None, changed explicit ID, stale edit, conflicting replay, paused and revoked profile refusals and opposite-direction concurrent switches under sorted locks in SC-03 through SC-05.
- [x] 3.3 Return scoped history, recovery metadata and nullable `active_operation` for authorized members in both inventory and snapshots. Implement deterministic compatible reuse and explicit choice under the documented lock order. Verify exactly one decision per history combination, including incompatible empty records alone and mixed with compatible empty records in SC-05. Test mixed blocked history, 409 choice and unavailable responses with no `sandbox_controls` writes, source revocation, installed-copy independence, and candidate revalidation. Verify SC-04 through SC-06 including interrupted recovery, checkpoint pinning, both seed kinds and absence of implicit replacement.
- [x] 3.4 Document assignment identity, retention and transaction boundaries in `docs/DATABASE.md`. Check against the test schema and SC-04 and SC-05 traces, including the absence of a generation change.

## 4. Agent authoring and thread controls

- [x] 4.1 Add browser regressions and replace the normal profile dropdown with the administrator grant switch, permission hints, policy details and conditional revision choice. Verify omitted and removed grants, unavailable revisions and unchanged older threads in SC-01.
- [x] 4.2 Simplify the composer and introduce one current row per eligible participant with explicit opt-out, advanced sharing and scoped history. Verify automatic routing, invitations, cancellation, multi-Agent sharing and owner-only mutations in SC-02 through SC-05.
- [x] 4.3 Present lifecycle states, Agent and verified origin on authorized thread downloads, imports, captures, incident recovery and distinct recycle and deletion confirmations. Verify state transitions and no provider start on View files in SC-05 through SC-07.
- [x] 4.4 Localize and document the ordinary setup and recovery path in `README.md`. Check English and Simplified Chinese at desktop and narrow widths with a draft and pending confirmation in SC-01, SC-03 and SC-07.

## 5. Run activity and diagnosis

- [x] 5.1 Extend the isolated fixture with the scripted model, operation and network conditions in the casebook. Reproduce misleading or missing activity with browser assertions before changing progress rendering. Verify the controls cannot affect a non-test database or real network in SC-07 through SC-11.
- [x] 5.2 Emit fenced `sandbox_phase` and explicit `will_retry`, reconcile all Runs by call and operation and test the literal installer allowlist. Extend `session_revisions` and profile refresh for authorized tabs. Check `active_operation` on reconnect as owner and member, including same-ID takeover, clearing, lease-only renewal and unauthorized reads in SC-07. Check cross-tab reassignment, reaper updates, pause and resume without manual reload and zero unauthorized notifications in SC-04 through SC-07. Verify localized retry, terminal 503, DNS explanation, completed runs with failed receipts, ambiguous commands, reconnect and cancellation in SC-07 through SC-09.
- [x] 5.3 Document model, web and sandbox diagnosis in `README.md` and compare the guidance with redacted UI evidence and legacy receipts in SC-08 and SC-09.

## 6. Integration and verification

- [x] 6.1 Run `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` and `uv build`. Record results and check the core coverage target across SC-01 through SC-12.
- [ ] 6.2 Run the isolated browser suite and the documented real API and Worker acceptance on a fresh test schema. Verify the receipts in SC-01 through SC-11 and SC-13, separating any unavailable external checks.
- [ ] 6.3 Exercise Worker DNS opt-in and rollback on isolated minikube, then real gVisor file retention and published downloads. Record SC-12 through SC-14 with redacted evidence, cleanup and any unexecuted steps.
- [x] 6.4 During verify, reconcile SC-01 through SC-14 with the actual UI and commands and record outcomes in the change verification report. After a pass, publish the entire casebook to `testcases/simplify-sandbox-controls.md`, compare it byte-for-byte and check its link from `testcases/README.md`.
