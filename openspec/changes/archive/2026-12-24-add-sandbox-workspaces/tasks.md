# Tasks

Use the [manual casebook](testcases.md). For every behavior change first reproduce the expected failure in an isolated test. Check off each item only after its checks pass. Record controlled and live results separately.

## 1. Storage and grants

- [x] 1.1 Add opt-in profile, version, assignment, project, instance, volume, operation and revision storage with scoped keys. Implement the exclusive offline `agentos init --migrate-generation-2` mode, repeatable migration and admission checks. Persist each resolved Run's nullable sandbox target through retry and resume. Preserve single-workspace administration, legacy participation and queued work. Test rollback on failure and foreign references (SW-01, SW-02, SW-08).
- [x] 1.2 Implement ordered claims, renewals, fences and separate sandbox journal transactions. Enforce one slot per origin, scope, turn, call and child invocation, with an independent request digest. Verify conflict, nested reuse, replay and concurrent progress. Document locking and both ledgers in `docs/DATABASE.md` (SW-08, SW-09, SW-10).
- [x] 1.3 Add separate version authorization and reserved tool name checks. Preserve five groups, 22 default operations and the existing workspace admin boundary. Test partial updates, disabled groups, stale versions and foreign non-admin sessions (SW-01, SW-02, SW-03, SW-09).

## 2. Thread ownership and controls

- [x] 2.1 Implement idempotent submission and owner-only project assignments with revision checks and common visibility. Preserve authorized member invitations and removals, fencing assigned peers on removal. Test ordinary, automatic and legacy rosters, Channel fallback ownership, non-owner actions and foreign IDs (SW-02, SW-07, SW-11).
- [x] 2.2 Add authenticated project list, state, recycle and confirmed deletion actions. Test cancellation, busy, missing volume and cleanup-pending states including non-owner access (SW-12).
- [x] 2.3 Add bilingual profile and Agent controls, composer defaults, sidebar, warnings and recovery states. Update the user guide. Verify actual browser language changes, role visibility and draft preservation (SW-02, SW-07, SW-12).

## 3. Provider and infrastructure

- [x] 3.1 Lock the async SDK with uv and implement a provider adapter with validated identity, create correlation, reconnect, stop and expiry operations. Test ambiguous provisioning, no fallback and redaction with controlled transports (SW-08, SW-10).
- [x] 3.2 Track primary, Skill, snapshot and baseline allocations and attachments through failure, detachment, retry and operator cleanup. Check claim UID matching, read-only staging, interrupted setup, restore, name reuse, recycle and complete deletion on disposable resources (SW-11, SW-12, SW-13).
- [x] 3.3 Add optional Worker configuration, Secret references, scoped policies and proxy cache manifests. Pin the image to its package Service and certificate. Align generation-2 release metadata, chart, admission hooks and QA gates. Check the migration flag in packaged CLI help and keep it out of Helm hooks. Render both modes and test RBAC, incompatible startup, endpoint drift and rollback. Document the exact offline migration and drain procedure in `docs/KUBERNETES.md` (SW-01, SW-13, SW-14).
- [x] 3.4 Implement generation reconciliation, bounded handoff renewal and idle reaping. Test with controlled time, concurrent reconcilers, lost responses and a real Pod replacement (SW-07, SW-10, SW-12).

## 4. Runtime and files

- [x] 4.1 Wire `execute` into main and helper tools, including inputs-only requests, budgets and redaction. Filter Worker claims by persisted target before locking, preserving independent progress and normal ordering. Align `tool_search`, `context_info`, the inventory and aliases for usable, blocked and unauthorized scopes. Include safe command and project export receipts for read-only `/verify`. Document exact schemas and examples in `README.md`. Test disabled claims, discovery, blocked scopes, grader isolation, timeout, nonzero exit, truncation and forged calls (SW-01, SW-04, SW-05, SW-06, SW-09, SW-12).
- [x] 4.2 Serialize project operations. Limit pre-model Watchdog intervention to the sandbox effect's origin. Enforce project quarantine across peers and helpers at transactional acquisition, with owner inspection and acknowledgment, active counts and permanent origin rerun denial. Preserve ordinary pending writes. Test stale claims, takeover on both sides of receipt commit, fresh peer turns, non-project tools, independent projects and deliberate recovery (SW-05, SW-08, SW-09, SW-10).
- [x] 4.3 Release ownership on peer, member and consent waits. Recheck assignment, generation and initiating Channel access at dispatch, renewal, retention, resume and delivery. Test one-Worker handoff and live and parked revocation with no replay (SW-02, SW-07, SW-11).
- [x] 4.4 Implement collision-safe routing, no-follow project reads, bounded listing and search, binary notices, safe edits, journal recovery and mixed patch rejection. Keep authorized blocked prefixes in file preflight and return precise project errors without `path_correction`. Test active and observe modes, revocation, missing storage, limits, races and private plus shared atomicity (SW-04, SW-05, SW-09, SW-12).
- [x] 4.5 Stage validated source and destination pairs atomically with deterministic paths and ordered receipts. Restore `shared_revisions` for implicit compare-and-set. Test duplicate names, invalid batches, stale conflicts across restart, explicit merge, common access, revoked capture, read-only review and independent forks (SW-06, SW-11).
- [x] 4.6 Implement scoped project media references, guarded hydration and main-Agent export of validated project files, PDF and PPTX. Test media grants, forgery and limits, bounded nested archives, unsafe links, chart workbook, stale publication, retries and unauthorized reads. Document input and output differences (SW-04, SW-06).

## 5. Skills and presentation workflow

- [x] 5.1 Extend localized Skill preview and digest publication. Enforce source only under scripts at safe depths and strict JSON objects for the two root dependency names. Test the example, Finder, immutable versions, path failures and streamed 413 versus expanded 422 limits (SW-03).
- [x] 5.2 Serve bound files as read-only virtual text without execution, and materialize only authorized releases read-only for actual sandbox use. Track preparation volumes and clean up failed or retired generations. Guide execution from Skill roots using disposable dependencies. Verify an unassigned PPTX turn on a disabled deployment, pinning, failed install, mount protection and clean rebuild (SW-01, SW-03, SW-04, SW-12).
- [x] 5.3 Exercise `examples/pptx/` and `deploy/sandbox/check-pptx.sh` with preinstalled LibreOffice. Verify actual thread downloads, chart values, each localized preview via `read_file` and bounded PDF and disabled-media behavior. Record any gaps (SW-04, SW-13).

## 6. Integrated acceptance

- [x] 6.1 Supply the planned `tests/acceptance_sandbox.py` test-only entry point and guide. Include guarded disposable schemas, a foreign non-admin login fixture, synthetic Channel mapping, controlled model, provider barriers, media, test clock, inspection and cleanup. Verify refusal of non-test databases and unrelated resources. Exercise controlled cases including SW-02, SW-03, SW-08 and SW-11 (SW-01 through SW-12).
- [x] 6.2 Run the project checks from `AGENTS.md`, including locked sync, Ruff, strict mypy, full pytest coverage and build. Run the real API and Worker acceptance on an isolated database. Record actual model, tool and handoff receipts separately from fixture outcomes (SW-04, SW-07, SW-09).
- [x] 6.3 Run the full casebook, including real minikube network and volume checks, trial-specific image rebuild, proxy replacement, generation-1 rejection and same-generation upgrade and rollback with pending work. Record cleanup, limitations and unexecuted steps (SW-01, SW-13, SW-14 and all intervening cases).
