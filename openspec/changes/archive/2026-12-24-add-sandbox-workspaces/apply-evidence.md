# Sandbox workspace implementation checks

Run date 2026-12-24. Baseline `0fad839bfac56bebe62260a019d43fe42bc4235d`, branch `release/baseline`. This log covers Apply. The [manual casebook](testcases.md) remains the acceptance plan for Verify. No casebook has been published.

## Scope and environments

- Ran PostgreSQL tests on independent temporary schemas in `agentos_test`. The controlled Worker tests use HTTP model fixtures, an in-memory provider and actual PostgreSQL transactions. The browser fixture used Chrome with separate owner, member and foreign sessions.
- Started a separate API and Worker on the same disposable schema. The project acceptance command on port 5184 completed with one real model receipt and zero tool calls. This verifies the ordinary conversation path only.
- Reserved `test-1` for a minikube upgrade trial. The two generation-2 bundles used the same implementation snapshot with tags `swf4650efc` and `swf4650efc-b`. The test sandbox used OpenSandbox, gVisor and a fresh ARM64 Ubuntu image pinned at `sha256:e79e959041124f733ea1c724facd43da8f0540edec5401ad51a6427b682f9f10`. The image used the trial package Service at `10.103.144.196` and the matching public certificate with SHA-256 fingerprint `370fa3d89708b894df9488e56c247606771dd611d0ed9d6e3332a3f6513feac1`.
- The packaged upgrade trial predates the file transport correction and final snapshot changes. Rebuilt the inventory operator for detachment and claim deletion checks. Ran the corrected application from the worktree against the real trial services via loopback port forwards, a disposable local database and controlled model replies. This tested real file, presentation, handoff and volume operations separately from the packaged upgrade.
- No traffic, secrets or data were copied from development or UAT. All files, inputs and markers used for the sandbox checks were synthetic. Credentials are intentionally omitted.

## Case results and outstanding manual coverage

| Case | Observed evidence | Limits of this run |
| --- | --- | --- |
| SW-01 | Tested transactional migration and rollback, legacy pins, disabled claims and the packaged CLI and hooks. On A the real model read three bound Skill files with zero sandbox Pods and claims. B admitted an assigned request. On rollback the held request retained zero attempts and no lease, and unrelated ordinary work completed. Re-enabling B ran the assigned command. The isolated startup probe rejected ready generation 1 and other incompatible markers. | Used one live queued assigned request and an independent ordinary request. The full multi-target replacement matrix and every older paused checkpoint were not repeated on the cluster. |
| SW-02 | Checked pinned grants, owner control, mixed shared and unassigned participants, membership removal, request replay, foreign access and pre-roster ownership. A non-owner saw status without destructive controls. | Used synthetic Channel membership. No external webhook or real organization event was submitted. |
| SW-03 | Checked the clean Skill, Finder metadata, modified bytes, nested source, invalid formats, counts, size limits and immutable publication. The actual Skill root refused a write from UID 0. | Invalid archives were exercised through the parser and API. Each localization variation was not repeated interactively. |
| SW-04 | Ran the office check script and Worker-driven delivery described below. The grader had only read tools and its response tool. Media limits, disabled input, forged scope, changed files and archive rejection also have controlled coverage. | No interactive PowerPoint edit or cross-client rendering comparison. Model media delivery and the grader used a controlled transport. No claim of a real-model layout judgment. |
| SW-05 | Exercised collision handling, descriptor-relative file operations, links, mixed patch rejection, rollback, listing bounds, Office output and text access. An unknown or missing root retained its blocked status. | The entire path matrix under both Watchdog modes and every concurrent filesystem race were not manually injected. |
| SW-06 | Required a source read, staged a shared file without shell dispatch, rejected a duplicate batch without partial output and checked shared revisions. Checked scoped project media, thread downloads and unauthorized reads. | Did not repeat each attachment, generated-file and simultaneous stale-merge variation in a browser. |
| SW-07 | One actual Worker ran three claims on one gVisor generation. Developer started a localhost server, parked without a project holder, Tester read `HANDOFF-42` with exit 0 and Developer resumed. Also exercised live mapping removal and fenced completion in PostgreSQL. | Peer messages came from a scripted model. Parked Channel and consent variations were covered by existing tests separately from the real server. |
| SW-08 | Three competing acquisitions yielded one ticket, two busy results and independent progress on another project. Checked stale lease denial and concurrent cleanup. | Did not kill an OS process at every database or provider boundary. |
| SW-09 | Exercised exit 17, bounded UTF-8 excerpts and redaction, timeout quarantine, version-based discovery, blocked tools, helper scope and read-only grader receipts. | Timed failure and lost-response variants used controlled providers. No live terminal cancellation drill. |
| SW-10 | A real SDK file write completed before a failed read of its result. The project entered quarantine, compute was retired and the owner inspected and acknowledged it. No automatic write replay occurred. Replaced the invalid zero-offset read with a bounded HTTP byte range. Checked replay, conflict and permanent rerun denial separately. | Controlled takeover tests substitute for a Worker kill at every instruction boundary. |
| SW-11 | Captured only `public.txt` containing `REV-A`. The reviewer could read it, could not modify the baseline and could create independent notes. A separate writable project changed its copy to `REV-B`. The source manifest still held only `REV-A`. The private file was absent. All three projects were deleted. | Tested peer removal, access checks and mid-operation revocation separately. No interactive adversarial cross-tenant race at final publication. |
| SW-12 | The real model wrote and read `retained-42`. A replacement Worker read it on generation 1. Generation 2 read it from the same primary claim UID `60d57582-ea5d-4d60-a0fa-facce2f1b157`. The deck survived recycling while the installed Python package disappeared. Tested original UID recovery, mismatched UID rejection, expired deadlines and uncertain scratch cleanup. | Used controlled time for idle expiry. Did not physically disconnect a node disk. |
| SW-13 | Observed UID 0 inside gVisor, a 5 GiB primary, a 128 MiB Skill volume, LibreOffice 24.2.7.2 and Noto Sans CJK SC. Application identity lacked Pod creation and PVC management. The inventory identity could manage trial PVCs and could not read secrets or create claims in the application namespace. See network evidence below. | An invalid test RuntimeClass blocked the dedicated provider rollout before the regular creation probe could start. No ordinary sandbox Pod appeared. Restored the trial configuration and confirmed successful gVisor execution. |
| SW-14 | Used a new image, two empty client environments and one persistent proxy claim. Rejected drift in the expected IP or fingerprint. All three package downloads hit the disk cache after proxy replacement. | Single-node local disk only. No node-loss or multi-node failover claim. |

## Presentation and network evidence

The English Worker sequence ran the bound Skill from `/skills/main/pptx`, installed the requirements before invoking help, created the three-slide 5 and 3 example, rendered it with LibreOffice, read three PNGs and the PDF separately and exported two files. All ten tool receipts completed. The three image inputs and one PDF input reached the model transport. The invited member downloaded both files with HTTP 200. A nonmember received HTTP 404 for both. The grader could see the two successful command receipts and both publication receipts without a command capability.

| Download | Bytes | SHA-256 |
| --- | ---: | --- |
| deck.pptx | 37,669 | `f18a23951af7865f359cd81101b49c500e824a1b514d9d391d3c1f1cbf51eb58` |
| deck.pdf | 24,796 | `6f38881986366fb089d04965a924994a48e83481b59cb79dbd8bfdd9d17c172e` |

The localized example retained the two native chart values 29.64 and 29.73. The script checked font embedding, rejected an off-slide element, a truncated package, a missing expected string and an incorrect page count. Inspected the three rendered previews for glyphs, clipping and overlap. The proof PDF matched the hydrated bytes.

Package-only access blocked the public Git fixture. With the separate approved HTTPS policy the shallow clone returned revision `7fd1a60` and the proxy recorded `TCP_TUNNEL/200` for github.com. The unlisted example.com request produced `TCP_DENIED/403`. Direct egress and access to both proxy types from an unlabelled client timed out. Requests with credential headers and package uploads were denied. The proxy secret and package certificate stayed within the disposable trial.

The package Service UID stayed `75a0a44d-3d10-4698-9d9d-f5febe35f8d0`. The claim UID stayed `626174a2-2525-4383-90c6-b721dce9c9d2`. The Pod changed from `3c25eda0-bd2d-4adf-88eb-f2bd7a428856` to `2a4dc225-a7de-4b0e-b1e1-42fe80c204e5`. The second pass recorded `TCP_HIT/200` with the same digest for each sample.

| Package | SHA-256 |
| --- | --- |
| sl_5.02-1_arm64.deb | `d88a90592c548dfe232755465dee00e15f02701615ab78a02495d1e258abdcfc` |
| python_pptx-1.0.2-py3-none-any.whl | `160838e0b8565a8b1f67947675886e9fea18aa5e795db7ae531606d68e785cba` |
| is-number-7.0.0.tgz | `7b75c1057198cf97696909a9bee176c9c5e9bcb5b03bf3ecef2f484defadd51e` |

## Cleanup

The packaged trial recorded two deleted projects and six retired volumes. Early interrupted capture trials left three primary and two scratch claims in the dedicated namespace after the local schemas closed. Verified each trial identity, rejected an incorrect UID, checked detachment and removed the five claims through the inventory service. Subsequent capture, seed and handoff trials retired their own resources. Confirmed no sandbox Pods, claims or BatchSandboxes remained before uninstalling the support release. Removed the three dedicated namespaces, two reader bindings, trial secret and temporary image references. The project QA script released `test-1` without deleting the shared namespace. The live acceptance and browser harnesses closed their disposable schemas.

## Reproduction and validation

- Run `uv run pytest tests/test_sandbox.py -q` for the sandbox-specific regression suite. All 31 tests passed, as did the separate live browser static-asset version check. The latter uses `tests/acceptance_ui.py::test_workspace_static_urls_change_with_asset_content`.
- Run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign --check-browser` for the disposable browser fixture. In a second fixture session, verified foreign and member denials, the mapped Channel member, native PNG and PDF delivery, simulated 901-second idle expiry, the project-specific create barrier and a rebuild on generation 2. Stopping the fixture removed its controls directory.
- Run `uv run python tests/acceptance.py http://127.0.0.1:5184` with an isolated live API and Worker for the ordinary conversation path. See [the deployment guide](../../../../docs/KUBERNETES.md) for the opt-in environment.
- Locked sync, Ruff, strict mypy, `uv build`, JavaScript syntax, shell syntax, asset hashes, `git diff --check` and strict OpenSpec validation passed. The packaged SQL, provider, inventory controller, file helper, snapshot logic and UI resources matched the checked-out source.
- Two intermediate full-suite runs each failed the delegated parameter of `test_question_answer_and_queued_context_survive_retry`. In a narrow selection the original baseline also showed missing supplemental input on retry, at a different assertion. The entire Worker module subsequently passed, as did a separate baseline run of the first 92 tests. No assertions or test selection rules were relaxed. The cause of the intermittent retry failure is unresolved.
- The final project command `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 593 tests in 384.51 seconds with 87% total coverage and one Pydantic warning about the `watchdog` field alias. The command included the delegated retry case and all 31 sandbox tests.
