# Verification report for add-sandbox-workspaces

## Child question recovery and re-verification on 2026-12-24

**Current decision — Pass for the single-node pilot.** The delegated retry failure reported below is fixed. No critical issues or open warnings were found in this pass. The earlier independent code review applies to its signed snapshot. There is no new independent signature, archive, commit or deployment outside the disposable trial.

| Dimension | Current evidence |
| --- | --- |
| Completeness | All 22 tasks remain complete. Rechecked 28 added and 4 modified requirements across 12 capabilities against the implementation matrix. All 65 scenario titles map to the 14 case families. No requirements were removed or renamed. SW-10 now includes a regression for the existing [queued supplement and answer scenario](../../../specs/task-conversations/spec.md). |
| Correctness | The unfiltered suite passed 677 tests in 422.39 seconds at 87% coverage of 19,390 statements. Two fresh processes passed all 93 cases in the eight-module selection, with and without coverage. The focused four-case selection passed in three consecutive clean processes. |
| Coherence | Rechecked all seven design decisions. Recovery stays within the existing PostgreSQL checkpoint stream and Worker lease rules. Sandbox operation identity and command replay guards are unchanged. Locked sync, Ruff, strict mypy on 64 files, JavaScript and shell syntax, whitespace, build, packaged source parity and 22 strict OpenSpec validations passed. |

### Failure and regression evidence

1. Before the fix, a deterministic test paused the child's save while the parent recorded an error. After lease takeover the replacement Worker still saw the old child answer and message. In `src/agentos/deep_execution.py` lines 244–249, 315 and 361–370, the saver now keeps the keys used to capture previous database values local to each asynchronous task. It resets the context in a `finally` block. The same test now restores an empty parent write list and only the original child interrupt. A separate traced retry confirmed that the discarded branch, error, answer and message were all absent after rewind. See `tests/test_checkpoint_rerun.py` lines 851–922.
2. Running only the two answer variants before the fix also reproduced a test fixture problem. The simulated earlier Worker replaced a middleware name in the defining module. A first import during the simulation could bind that replacement for subsequent Workers. The test now patches the binding used by the executor and restores it before restart at `tests/test_deep_worker.py` lines 238–251. The assertions on exact answers, supplements, retries and tool/result pairing are unchanged. Concurrent child answers in reverse order across Worker restarts also passed at `tests/test_delegation_runtime.py` line 32.
3. Performed SW-10 on a new gVisor project using the actual Worker and a controlled model transport. A parent appended one marker, then delegated a city question. Queued a separate unit preference, submitted a two-line localized answer twice with the same request ID and returned HTTP 503 on the first three resumed model requests. New Worker instances observed waiting, failed and completed in sequence. Each of the four child requests carried one exact tool answer and one supplement. Only the fourth included the retry prompt. The answer appeared once in history. The only shell receipts were an append and a count, both successful in generation 1. The marker had one line.

### Pilot acceptance and scope

- Used local ARM64 minikube trial `37e376bb-e281-4142-9b5b-4e340b3e198e`, the `test-1` reservation and separate `sw37e376bb-` namespaces. Application source SHA-256 was `fafaff6bf2c9a96897f071d266d3dbe0ec484c776e15dd7a1b8b12d4640b98e3`. The Ubuntu sandbox image manifest was `sha256:06b7e950134964e1e75a1b0d495a602b0324cac32b2afa89af70e785eaf4c91f`. All database writes used disposable schemas in `agentos_test`. The host Worker reached OpenSandbox and the inventory service through loopback port forwarding.
- Repeated the SW-04 presentation journey through the catalog, Worker and real sandbox with controlled model responses. All ten tool calls completed in the same generation, including three image reads, one PDF read and two exports. The member received both downloads with HTTP 200. The outsider received 404 for both. The three slide XML files and chart XML matched the sample checked in PowerPoint for Mac byte for byte. The downloaded PDF embedded both Noto Sans CJK SC subsets and all three rendered pages matched the visually checked proof byte for byte. Local files are in `dist/verification/add-sandbox-workspaces-sw37e376bb/`.
- Repeated targeted file, replay, package and recovery checks from SW-05, SW-06, SW-09, SW-10, SW-12 and SW-13. Confirmed package imports during concurrent downloads, refusal of proxy address or certificate drift, blocked writes to the Skill mount, rejected malformed presentations, immutable export replay and a new generation after intentional recycle. Both injected inventory 503s and an actual interruption of the test tunnel preserved the live instance until revalidation. Removed the test projects, namespaces, bindings, secrets and image tags, then released the slot.
- The real General Agent acceptance completed with one model receipt and zero tools. The sandbox management browser check and four Chrome UI cases passed, including cross-window child routing, custom replies, retry history and asset versions. The assignment, two-Worker rollout, proxy restart, idle timing, native PowerPoint and real-model PPTX checks rely on earlier evidence below where applicable. Those variants were outside the changed recovery path and were not repeated in this pass. Windows remains untested.
- Refreshed the [published casebook](../../../../testcases/add-sandbox-workspaces.md) from the [local original](testcases.md), confirmed byte equality and checked the [index](../../../../testcases/README.md). SHA-256 `4b05d4e38ad278306804916ab16d4469f90586a70a5fd2b5ddef50fd5a1e450c`.

## Earlier results before the recovery fix

The earlier decisions, stability observations and counts below describe their own snapshots.

**Earlier decision — Pass for the single-node pilot (with one non-blocking baseline test-stability note).** Both warnings and the documentation suggestion from the original pilot trial have been addressed and verified against gVisor, OpenSandbox, Squid, PowerPoint for Mac, LibreOffice, and PostgreSQL `agentos_test`. Clean-process reruns of both the eight-module delegated-retry selection (`92 passed`) and the full unfiltered repository suite (`676 passed` at `87%` coverage across `19,388` statements) passed with zero failures, and the [published casebook](../../../../testcases/add-sandbox-workspaces.md) has been refreshed verbatim from the [change-local casebook](testcases.md).

## Clean-process re-verification and casebook publication on 2026-12-24

On the unchanged post-follow-up worktree (tracked implementation tree SHA-256 `9e1535e65b3bbaaaaf01ad3a7e7dd293496ff5ea95229080349b6e0f27b86108` across 197 files on `release/baseline` at `0fad839bfac56bebe62260a019d43fe42bc4235d`), an independent clean-process verification pass completed all repository gates and refreshed the published manual casebook:

- **Automated suite and eight-module delegated-retry check**: Using isolated `COVERAGE_FILE` and `cache_dir` paths outside the worktree and disposable schemas in `postgresql:///agentos_test`, the unfiltered full suite passed **676 of 676 tests in 408.16 seconds** with **87% total coverage** (`19,388` statements, `2,469` missed), including all `114` sandbox tests and the `16` new inventory/attestation regressions in `tests/test_sandbox.py` lines 2607–2739. A separate clean-process run of the exact eight-module selection (`tests/test_channels.py` through `tests/test_deep_worker.py` under `--cov=src/agentos`) also passed **92 of 92 tests in 66.98 seconds**.
- **Static, packaging, specification, and link gates**: `uv sync --locked`, `uv run ruff check src/ tests/ deploy/ scripts/ examples/`, `uv run mypy --strict src/` (`64` source files, `0` issues), `node --check` on `src/agentos/static/workspace.js`, `src/agentos/static/skills.js`, and `src/agentos/static/strings.js`, `sh -n deploy/sandbox/check-pptx.sh`, `git diff --check`, `uv build` (`dist/agentos_workspace-0.1.0.tar.gz` and `dist/agentos_workspace-0.1.0-py3-none-any.whl` with byte-for-byte parity across all `81` packaged files under `src/agentos/`), `openspec validate --all --strict` (`22/22` items passed), zero CJK characters across all change artifacts, and clean-checkout Markdown link verification across `27` repository and change documents all passed.
- **Artifact, browser, and live API + Worker acceptance**:
  - Re-verified the saved follow-up artifacts in `dist/verification/add-sandbox-workspaces-sw3b0a63e5/`: `pptx.zip` passed `agentos.skills.preview` (`digest=d9161a649f2b7a3c15dbb33f38788e9ebd56ab0609b8b1be27e3b0eb69009e9e`, four expected entries); `delivery-review.pptx` (`37,891` bytes, `4a7de74b94231fd40f67b5df350ab1d365a04033e436c2663f3c2a4f02595f2a`) passed `agentos.sandbox_files.verified_output` with all `19` DrawingML text and chart axis/label styles (`16` slide runs plus `catAx`, `valAx`, `dLbls`) specifying `Microsoft YaHei` on both `a:latin` and `a:ea` and zero embedded font parts; and `delivery-review.pdf` (`34,560` bytes, `49e1eb70f0a74cc57d0be2b0d9f3c62296c4362699c47c17f2ded4bfc49302ce`) passed `verified_output` across `3` pages embedding `/BAAAAA+NotoSansCJKsc-Bold` and `/CAAAAA+NotoSansCJKsc-Regular`.
  - Chrome passed `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign --check-browser` (`schema=sw_test_7d95fd2d18cd`) and `tests/acceptance_ui.py -k workspace_static_urls_change_with_asset_content`.
  - A fresh API and Worker on disposable schema `verify_live_d01a9e6fe44a` in `postgresql:///agentos_test` passed `uv run python tests/acceptance.py` (Run `4966b5653fea40d38c6d81ce4c035c87`, `state=completed`, `attempts=1`, real `glm-5.4` `model_calls` receipt with `5,469` input, `3` output, and `5,440` cached tokens, and `0` `tool_calls`). Confirmed `0` leftover temporary schemas in `agentos_test` (`agentos_dev` and `agentos_uat` untouched).
- **Published casebook refresh**: Copied `openspec/changes/archive/2026-12-24-add-sandbox-workspaces/testcases.md` verbatim to `testcases/add-sandbox-workspaces.md` (`46,481` bytes, SHA-256 `da126b0eaf1bd41bc46ad426c9743822bfe033dd8445945ae7cc3a2dd630e2c0`, confirmed byte-identical with `cmp -s`) and verified its entry under active changes in [testcases/README.md](../../../../testcases/README.md).

## Follow-up verification on 2026-12-24

The user requested the font, availability and documentation fixes together. The independent review covered snapshot `29dfc02692ac` before these edits. This follow-up preserves that record below. The updated implementation has no new independent signature. The scope and original 22 tasks stayed the same. SW-04 and SW-12 now include the new regression checks.

### Environment and scope

- Local ARM64 minikube trial `3b0a63e5-2800-42e6-a26b-a3f967aae8f9` used reservation `test-1` and separate `sw3b0a63e5-` namespaces for OpenSandbox, gVisor workloads and the package proxy with inventory. The application bundle recorded source SHA-256 `34766f0bed3035ec72f0edc5fcaf6f498ced9d89885dc8562e5de7eb3c1e6d52`. The Ubuntu sandbox used manifest `sha256:834c3de345424f9eba051c2c0813bd5e103dd18aa2213546829155c273595d48`. All bundle checksums and the node image identity passed.
- The API and Worker ran on the host with isolated schemas in `agentos_test`. Loopback port forwarding connected them to real minikube services. The PPTX journey used scripted model and grader responses. The General Agent acceptance used the real model and recorded one model receipt and zero tools. The earlier two-Worker cluster run with a real presentation model, extended rollout tests and remaining case families were not repeated.
- Verified deletion of all trial projects, workloads, claims, support namespaces, temporary reader bindings, test secrets, trial image tags and the temporary certificate key. Released the reservation. Kept the original local Office image.

### Presentation and package checks

1. The expanded check in `deploy/sandbox/check-pptx.sh` first failed on a text run naming Noto Sans CJK SC. Merely changing the Office typeface caused the unconfigured Linux renderer to mix DejaVu Sans and two Noto variants. The generator now sets both script typefaces in `examples/pptx/scripts/generate.py` at lines 23–34, 60, 99 and 113. The verifier uses a temporary Fontconfig fallback only for LibreOffice in `examples/pptx/scripts/verify.py` at lines 55–84. No Microsoft font files are distributed.
2. Published the four-file Skill to the test catalog and bound its version. All ten calls completed in generation 1. A write to the Skill mount failed as expected. The Worker installed the Python requirement, generated a localized three-page deck, checked the title and second category, read three images and the PDF as native media and exported exactly two files. The member downloaded both with HTTP 200. The outsider received 404 for both. Concurrent apt, pip and npm downloads and Python and Node imports succeeded in a second sandbox. A package directory permission warning caused apt to download as sandbox root. No project reset occurred. Mismatched proxy addresses and certificates were refused.
3. Inspected all 16 text runs and all three chart styles. Both Latin and East Asian fields referenced Microsoft YaHei. The PPTX had an embedded workbook and no font parts. Opened the downloaded file in Microsoft PowerPoint 16.115.3 for Mac and visually checked all three pages. The title, body, chart categories and 5 and 3 labels were readable with no visible clipping or overlap. The sandbox PDF embedded only regular and bold Noto Sans CJK SC subsets. Inspected each PDF page separately. Windows and offline clients lacking the font remain untested. A recipient without the font may see different line breaks.
4. In an offline Impress session changed the second value from 3 to 4 on a copy, saved and reopened it, and confirmed 5 and 4. The original hash remained unchanged. A separate deck retained 29.64 and 29.73. The shell check rejected overwrite, wrong count, off-canvas content, a truncated ZIP and missing text. Additional checks covered stale media, unsafe exports, bounded output, nonzero exit, explicit recycle and immutable export replay. An intentional recycle discarded the package while retaining project files.

The local output directory is `dist/verification/add-sandbox-workspaces-sw3b0a63e5/`. The importable `pptx.zip` passed catalog preview with digest `d9161a649f2b7a3c15dbb33f38788e9ebd56ab0609b8b1be27e3b0eb69009e9e`.

| Thread download | Bytes | SHA-256 |
| --- | ---: | --- |
| `delivery-review.pptx` | 37,891 | `4a7de74b94231fd40f67b5df350ab1d365a04033e436c2663f3c2a4f02595f2a` |
| `delivery-review.pdf` | 34,560 | `49e1eb70f0a74cc57d0be2b0d9f3c62296c4362699c47c17f2ded4bfc49302ce` |

### Inventory and recovery

- Test-first failures included no retry on 503, acceptance of malformed success responses, missing quarantine after dispatch and a TLS close reset masking the peer check. All 16 new cases passed in `tests/test_sandbox.py` at lines 2607–2739. The short checks have up to three attempts within 12 seconds. HTTP identity failures and invalid payloads block the operation. No mutation or command is retried by the inventory client. See `src/agentos/sandbox_provider.py` lines 117–169 and `src/agentos/sandbox_inventory.py` lines 42–83 and 163–189.
- Injected one HTTP 503 for each of `verify` and `attest` in the host transport while using real storage and compute. Both checks recovered. Three consecutive attestation failures stopped the next command before dispatch. The writer was released with unchanged expiry. Revalidation succeeded in generation 1, the package remained importable and two distinct commands produced exactly two marker lines even after a replay. A dispatched operation with unknown effects still quarantined the project in the controlled regression. See `src/agentos/sandbox_engine.py` lines 338–386 and `src/agentos/sandbox_journal.py` lines 274–321.
- Independently stopped only the test client's live inventory tunnel. The logs showed three `ConnectError` results after 2, 103 and 356 ms. Restoring the tunnel allowed the same operation to complete once on the existing instance. The original interruption's cause remains unknown. These results establish recovery behavior for the reproduced conditions.
- Updated the catalog, packaging and availability guidance in `docs/SANDBOX.md`, `deploy/sandbox/README.md`, `docs/KUBERNETES.md` and the Skill instructions. Existing pinned releases keep their original scripts until an updated version is published and bound.

### Verification status and baseline note

| Dimension | Result |
| --- | --- |
| Completeness | All 22 implementation tasks remain checked. No delta changed. The traceability matrix covers all 32 added or modified requirements and 65 named scenarios across 12 capability deltas. The follow-up expanded SW-04 and SW-12 in both `testcases.md` and `testcases/add-sandbox-workspaces.md`. |
| Correctness | All 114 sandbox tests (including the 16 new inventory/attestation regressions) and the live gVisor/Squid/Office checks above passed. In the clean-process re-verification pass, both the eight-module selection (`92/92`) and the unfiltered full suite (`676/676`, `87%` coverage of `19,388` statements) passed. |
| Coherence | Locked sync, Ruff, strict mypy on 64 source files, JavaScript and shell syntax, the sdist and wheel build (`81` packaged files matching `src/agentos/` byte-for-byte), controlled browser acceptance, live General Agent acceptance (`glm-5.4`) and all 22 strict OpenSpec validations passed. The additional checks did not change the image's package or privilege model. |

**Non-blocking baseline test-stability note.** During the earlier follow-up session on 2026-12-24, three runs failed in the delegated variant of `tests/test_deep_worker.py::test_question_answer_and_queued_context_survive_retry` at line 270 (the fourth request after a controlled provider 503 lacked the matching tool result), while the module alone passed all eight cases under coverage and a clean temporary copy of unchanged baseline `0fad839bfac56bebe62260a019d43fe42bc4235d` reproduced the same assertion with the eight-module prefix below. That code path exercises pre-existing delegation and checkpoint logic without a sandbox. In the subsequent clean-process verification pass with isolated coverage and pytest cache files, both the exact eight-module selection below (`92 passed in 66.98s`) and the unfiltered full suite (`676 passed in 408.16s`) passed cleanly:

```sh
AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest \
  tests/test_channels.py tests/test_checkpoint_rerun.py \
  tests/test_context_and_conversation_tools.py tests/test_context_tools.py \
  tests/test_deep_graph.py tests/test_deep_meter.py \
  tests/test_deep_runtime.py tests/test_deep_worker.py \
  --cov=src/agentos --cov-report=term-missing
```

The child question recovery pass above supersedes this earlier monitoring recommendation. No new independent code-review cycle signature, Git commit, OpenSpec archive, release or production deployment was performed during verification.

## Historical verification of the signed snapshot

All observations, findings, line numbers and the decision below refer to the pre-fix snapshot only.

Verified on 2026-12-24 in the local ARM64 minikube environment. The decision applies to the single-node pilot. The [casebook](testcases.md) describes the full procedures. This report distinguishes a real model run, controlled model runs against gVisor and automated regressions.

### Summary

| Dimension | Result |
| --- | --- |
| Completeness | 22/22 tasks checked. Reviewed 12 deltas with 28 added and 4 modified requirements. No removals or renames. |
| Correctness | Implementation and test evidence mapped for 32/32 requirements and 65/65 named scenarios. All 14 case families exercised. Manual variations that were not repeated are listed below. |
| Coherence | Checked all seven design decisions and the implementation patterns. Tenant and version grants, PostgreSQL fences, OpenSandbox lifecycle, command recovery, named file transfers, script dependencies and opt-in deployment align with the design. Two warnings and one documentation suggestion follow. |

**Decision: pass with warnings for the pilot.** No critical issue found. All OpenSpec review dimensions were assessed. The real PPTX generation, verification, publication and recovery path passed. This is not a claim that every manual action ran, every client renders identically or a multi-node deployment was tested.

### Identity and isolation

- Independent final sign-off completed at 11:32:37 UTC+08 on `release/baseline`, base `0fad839bfac56bebe62260a019d43fe42bc4235d`. The full change and implementation hash was `29dfc02692ac38e29989f706f85fc1079984b4de75f9551ce490db34db2bd32f` at entry and immediately before adding this report. Implementation-only hash `2f54f4a8bb721a2d3b13868bd31160559d82efe55a48643c28f38cbe0e90b600`. The additional font experiment was performed on a separate file.
- Built two local snapshot bundles, 0.1.0 and 0.1.1. Both recorded source hash `10c7b685b7ab477cf8c9a3933ff9cecca702035e1ef56716158e9d4d0afb48e4`. Validated their checksums, node image identities and generation 2 compatibility. These are local trial builds.
- Kubernetes 1.37.0, trial `bdda6854-9d12-4455-8f59-0a640eb3a522`, reserved `test-1`, separate application database `agentos_test` and schema `test_bdda68549d1244558f590a640eb3a522`. Host tests used disposable schemas in the local test database. No development or UAT data was used.
- Separate provider, workload and cache namespaces shared the prefix `swbdda6854-`. The Ubuntu image pinned manifest `sha256:ea7dcea354941154b42546070340b544e8efa60ec57e1256a38a8b579d8b4980`, package Service IP `10.111.173.248` and DER fingerprint `50bed23c6a4e47665b7afdce8ab4b6942d115c822afa5595e5cf1d0588713abd`. The trial-only certificate was valid through 2026-12-31 at 03:41:12 UTC.
- Used the repository build and trial commands in `docs/KUBERNETES.md`. On disabled A, published the ZIP via preview digest and read three pinned Skill files without allocating a Pod. Enabled the integration on A with two Workers, then exercised B, rolled back to disabled A and re-enabled B. Used A for the initial enabled run as well as the disabled baseline.

### SW-04 live presentation evidence

The API published version 1 of `examples/pptx/` with digest `9ff7d76effa86329e28901c03f7b48336cafff84b2cedfbc1d02f64b34ee553f`. A dedicated Presenter used the actual model `glm-5.4`, the packaged API and Worker, OpenSandbox 1.3.1 and gVisor. Task prefix `4ac74494`, Run prefix `90a00165`. The request used a three-slide Simplified Chinese delivery review, two illustrative weekly values of 5 and 3 days, and a standalone verification criterion for rendering and publication.

1. The read-only Skill was mounted at `/skills/main/pptx`. The model read the instructions, installed `python-pptx==1.0.2` from the declared requirements and checked the script usage. The first command including installation took 3,664 ms. No LibreOffice or font installation was needed.
2. The project write created `/workspace/brief.json`. The generation command took 353 ms and verification took 1,569 ms, both exit 0. These are command durations, excluding model, scheduling and provisioning time. The verifier checked the archive, slide count, shape bounds, rendered title and second category, produced a three-page PDF, extracted text and three 1440 by 810 PNGs. Independent inspection found no missing characters, clipping, unintended wrapping or overlaps. Both regular and bold Noto Sans CJK SC appeared as embedded subsets in the PDF.
3. The model performed additional checks, including a failed optional NumPy import and a successful Pillow fallback. One inventory operation failed before dispatch and a concurrent read returned busy. The project moved from generation 1 to 2. The primary PVC UID remained `00d06dcb-734b-4d96-a258-b260ac292a02`. Both files retained their hashes. The model reinstalled the Python dependency and completed publication. A first-generation reservation remained in the operation history without a dispatched effect. No unknown write was replayed.
4. The first Run completed in one attempt with 37 model receipts (29 Agent, 8 grader), 42 tool results and one `rubric_evaluation` with result `satisfied`. It accounted for 763,468 input and 20,821 output tokens across requests. The only exports were one PPTX and one PDF. A later command after Worker replacement read the same two hashes. The authenticated thread downloads matched the in-project hashes before and after rollback and after project deletion.
5. The presentation contains an embedded workbook and native chart. In a network-disabled LibreOffice Impress session, changed the second value from 3 to 4 in a copy, saved as PPTX, reopened it and recovered 5 and 4. The original still contained 5 and 3.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| Original thread deck | 37,860 | `ad85c7c4d059c486112e3bad4f5b5f715b288bd1287abff937e65ea4d630aebd` |
| Original thread PDF | 33,473 | `604791708c943f5dfd588703d82a77b102b72895c5e127827b02ddfe6c8f7bd8` |
| Separate Microsoft YaHei compatibility copy | 37,863 | `9732066ebe94145cefe2c77f36bc87758aa44eba4e1ea839484a44b6f454c7a2` |

Local files and slide previews are in `dist/verification/add-sandbox-workspaces-swbdda6854/`. They are excluded from Git. The compatibility copy specifies Microsoft YaHei for the slide text and both Latin and East Asian chart labels. It passed the product file validator. Opened the copy in Microsoft PowerPoint 16.115.3 for Mac and visually checked all three slides, including the Chinese labels and values. Native PDF automation timed out. The supplied PDF came from the original sandbox render. No Windows client or offline computer without the selected font was tested.

#### Separate controlled checks on real gVisor

- A controlled Worker executed the English example through the published Skill with real package installation, generation, verification, native media delivery and downloads. Three image inputs and one PDF input reached the configured model transport. The grader had listing, reading, glob, grep and its response tool only. The invited user received HTTP 200 and the outsider received HTTP 404 on both exports.
- Ran `deploy/sandbox/check-pptx.sh` with the actual scripts and LibreOffice 24.2.7.2. Overwrite, wrong page count, out-of-bounds shape, truncated archive and missing rendered text all failed as intended. A second localized chart preserved 29.64 and 29.73. A write into the Skill mount failed.
- Additional project calls rejected a disguised ZIP, inert macro entry, oversized file, symlink and 4,001 by 4,000 PNG. No download was created by those attempts. A valid subsequent export succeeded. After changing the source and recycling, replaying its completed slot returned the original file ID and bytes with exactly one export. A JPEG hydrated only in its original scope and failed after its bytes changed. A marker-like text file stayed plain text.

### Requirement and scenario traceability

Source paths below are relative to `src/agentos/` unless they start with `deploy/`. Parentheses count distinct scenarios. Each exact scenario title occurs in the linked casebook under the specified capability. The test results and limits for those cases follow the table.

| Capability | Requirement | Implementation | Cases (scenarios) |
| --- | --- | --- | --- |
| `agent-configuration` | Configure built-in engine tools separately from the business tool catalog | `general_tools.py:15-105`, `deep_graph.py:2118-2178` | SW-01 (3) |
| `agent-configuration` | Identify the source and scope of general tools | `general_tools.py:15-105`, `context_tools.py:225-243` | SW-01 (1) |
| `agent-configuration` | Opt in to the general sandbox on an Agent version | `sandbox_projects.py:45-135`, `store_auth_agents.py:681-748` | SW-02 (2) |
| `agent-context` | Disclose only effective project capabilities | `sandbox_journal.py:49-115`, `sandbox_tools.py:79-134`, `context_tools.py:568-600` | SW-05 (1) |
| `agent-context` | Grade sandbox work from bounded evidence | `deep_graph.py:2760-2833`, `store_observability.py:316-353` | SW-04 (1) |
| `interface-localization` | Explain sandbox authority and recovery in both interface languages | `static/strings.js:3-49`, `static/strings.js:774-822`, `static/workspace.js:4258-4355` | SW-07, SW-12 (2) |
| `kubernetes-deployment` | Connect Workers to an optional isolated execution provider | `sandbox_provider.py:49-79`, `sandbox_provider.py:166-215`, `deploy/helm/agentos/templates/_helpers.tpl:74-95` | SW-01, SW-13 (2) |
| `kubernetes-deployment` | Restrict outbound access and reuse public downloads | `sandbox_provider.py:61-79`, `deploy/sandbox/Containerfile:24-42`, `deploy/sandbox/support/templates/cache.yaml:1-124` | SW-13, SW-14 (2) |
| `kubernetes-deployment` | Gate sandbox-capable schema upgrades and rollback | `deployment.py:32-154`, `store_bootstrap.py:95-137`, `store_execution.py:88-122` | SW-01 (2) |
| `kubernetes-deployment` | Bind package defaults to the approved image revision | `sandbox_inventory.py:42-78`, `sandbox_projects.py:35-54` | SW-14 (1) |
| `multi-agent-threads` | Assign at most one project to each participating Agent | `sandbox_projects.py:188-315`, `store_threads.py:265-291` | SW-02, SW-11 (2) |
| `multi-agent-threads` | Share one execution environment only within a common access boundary | `sandbox_projects.py:164-285`, `sandbox_journal.py:32-86` | SW-02 (3) |
| `peer-result-waits` | Release project access on suspension and revalidate on resume | `sandbox_engine.py:95-133`, `deep_execution.py:2157-2178`, `sandbox_journal.py:309-322` | SW-07 (3) |
| `postgresql-storage` | Persist tenant-scoped project ownership and execution fences | `sandbox.sql:1-110`, `sandbox_engine.py:244-334` | SW-01, SW-08 (3) |
| `postgresql-storage` | Preserve sandbox dispatch requirements across Worker changes | `sandbox.sql:94-141`, `store_execution.py:89-120`, `store_execution.py:1158-1182` | SW-01 (1) |
| `postgresql-storage` | Bind each sandbox call slot to one request | `sandbox.sql:73-94`, `sandbox_journal.py:116-259` | SW-10 (1) |
| `postgresql-storage` | Account for project and temporary volumes | `sandbox_engine.py:480-678`, `sandbox_inventory.py:77-173` | SW-12 (1) |
| `sandbox-execution` | Authorize a single sandbox command runner | `sandbox_tools.py:28-134`, `sandbox_engine.py:392-478` | SW-09 (2) |
| `sandbox-execution` | Acquire and recycle instances on demand | `sandbox_engine.py:133-280`, `sandbox_engine.py:480-561` | SW-12, SW-10 (2) |
| `sandbox-execution` | Serialize foreground work and recover interrupted calls | `sandbox_engine.py:281-390`, `sandbox_journal.py:116-274`, `deep_execution.py:1954-1978` | SW-08, SW-10, SW-09 (3) |
| `sandbox-execution` | Isolate unresolved operations by project and preserve their history | `sandbox_journal.py:274-373`, `store_threads.py:1270-1310` | SW-10 (1) |
| `sandbox-execution` | Stage named inputs through the same runner | `sandbox_files.py:541-681`, `sandbox_engine.py:392-478` | SW-06 (1) |
| `sandbox-workspaces` | Own project data independently of compute | `sandbox_projects.py:333-419`, `sandbox_engine.py:480-676` | SW-12 (2) |
| `sandbox-workspaces` | Give commands and project tools the same working tree | `sandbox_files.py:191-486`, `sandbox_io.py:24-156` | SW-05, SW-12 (3) |
| `sandbox-workspaces` | Exchange selected revisions across isolation boundaries | `sandbox_snapshot.py:18-198`, `sandbox_files.py:574-675` | SW-06, SW-11 (2) |
| `sandbox-workspaces` | Bound project traversal and binary reads | `sandbox_io.py:157-258`, `sandbox_files.py:270-286` | SW-05 (1) |
| `thread-files` | Deliver immutable files inside the current thread | `sandbox_files.py:29-190`, `sandbox_files.py:353-374` | SW-06, SW-04 (5) |
| `thread-files` | Stage authorized input copies without exposing virtual roots | `sandbox_files.py:541-681`, `sandbox_projects.py:164-187` | SW-06 (1) |
| `thread-files` | Read project previews within the active media grant | `sandbox_files.py:374-413`, `sandbox_files.py:488-540` | SW-04 (1) |
| `watchdog` | Separate sandbox Run precedence from project protection | `deep_graph.py:640-679`, `deep_graph.py:1901-1928`, `sandbox_journal.py:49-61` | SW-09, SW-05 (2) |
| `workspace-skills` | Preview and publish text skills | `skills.py:28-172`, `skills.py:201-232` | SW-03 (4) |
| `workspace-skills` | Prepare version-pinned Skill scripts in the assigned environment | `skills.py:173-200`, `sandbox_engine.py:133-207`, `sandbox_provider.py:218-249` | SW-01, SW-04, SW-03 (4) |

### Case results and limits

Test line references in this table refer to `tests/test_sandbox.py` in the signed snapshot. All entries passed the checks described. The last column records variations excluded from this run. Prior [Apply observations](apply-evidence.md) are separate.

| Case | Evidence from this run | Unexecuted or simulated steps |
| --- | --- | --- |
| SW-01 | Lines 62–208 and `tests/test_general_tools_catalog.py` covered migration, grants and the 22-tool inventory. Live A read pinned files without compute. Under B, paused claims and queued a project without scripts, a project with PPTX, and an unassigned reader. Old candidate preflight rejected the pairing with an unknown live image. Generation-1 CLI admission and Worker each exited 2 with runtime refusal against generation 2. Both targeted Runs kept zero attempts and no lease on A, including after Worker restart. The reader and an untargeted follow-up completed. B then ran each held command once. | Migration rollback and rerun used fixtures. No restore of historical backups or second live reassignment during the hold. The preflight rejection alone does not establish the cause of old binary rejection. |
| SW-02 | Lines 121–191, 777–825, 1058–1101 and 1710–1919. Browser checked owner, member and foreign sessions, confirmed multi-mention choices and denied foreign access. | Did not replay every API denial through browser developer tools. |
| SW-03 | Lines 30–61 and 209–290 plus `tests/test_skills.py`. Actual preview, digest-bound publication and mounted read-only scripts worked. Invalid bundles, limits and immutable releases covered by pytest. | No manual language change during every ZIP error or full matrix of revoked package installs. |
| SW-04 | Live run, negative and controlled cases above. Lines 550–599, 643–741, 1275–1327, 2217–2324, 2376–2512 and `tests/test_media_policy.py` cover grader isolation, bytes, scopes, takeover and revoked publication. | PDF extraction and size boundaries also used automated fixtures. No live 51-page project PDF, second-client capture race or injected live grader shell request. |
| SW-05 | Lines 600–642, 688–741, 1342–1406, 1746–1819 and 2533 onward. Real project files matched a nested glob including direct children and grep with a trailing slash. | Large traversal, private-path collision and mixed-patch failures exercised in fixtures. |
| SW-06 | Lines 742–776 and 1820–2008 and `tests/test_thread_files_and_patch.py` exercised staged reads, permissions, collisions and revision conflicts after takeover. | No manual upload of two identically named files with a generated image in a live browser. |
| SW-07 | Single controlled Worker, actual gVisor service, three claims. Tester obtained HANDOFF-42 on generation 1 while Developer was suspended without a holder. Chrome kept the draft while switching language. Lines 1102–1131 and 2009–2132 exercised Channel revocation. | Timed waits, mapping revocation and consent races were controlled. Language switching was tested separately from the live handoff. |
| SW-08 | Lines 291–337, 487–523, 898–936 and 2217–2324 exercised competing ownership, expiry and takeover. Independent queued projects ran on two live Workers. | Contention on one project and publication barriers used controlled timing. |
| SW-09 | Real command returned exit 17 and separate output and error markers. Lines 461–549 and 1746–1819 covered attribution, redaction, timeout, blocked discovery and forged calls. | No physical terminal cancellation or live network loss during stop. |
| SW-10 | Lines 291–337, 444–460, 1407–1432, 1607–1641 and 2168–2375 plus `tests/test_checkpoint_rerun.py`. Completed exports replayed once on the real provider. | Lost responses, uncertain writes and crash boundaries used controlled faults. No live kill at every instruction boundary. |
| SW-11 | Real selective capture preserved REV-A, excluded the private file, blocked a baseline write and allowed REV-B on the independent fork. Lines 937–1057 and 1485–1606 covered access changes and partial-copy rollback. | No live cross-tenant revocation race at publication. |
| SW-12 | Same primary claim across two generations. Dependency missing after recycle, retained bytes present. Project deletion preserved downloads. Lines 401–460, 826–936, 1132–1172, 1607–1641 and 2168–2216 covered cleanup, missing volume and identity checks. | Used controlled deadlines and missing identities. No physical disk removal or multi-node test. |
| SW-13 | See isolation results below. An invalid RuntimeClass blocked the isolated server rollout, no ordinary Pod appeared and gVisor worked after restoration. | The failed server never accepted a create. Policy variants used fresh sandboxes, without an active CONNECT revocation or a dedicated internal echo server. |
| SW-14 | See matched cache digests and identity checks below. | No node loss or deliberate deletion of the live cache to test repopulation. |

### Runtime and network

- The workload used `gvisor` with the runsc handler, 2 CPU and 2 GiB limits, UID 0 in the sandbox, no privileged flag, no mounted service account token and only the runtime, primary and read-only Skill mounts on the deck Pod. The default application identity could create neither application Pods nor project claims. The primary was 5 GiB and the Skill claim 128 MiB.
- Direct DNS and direct IP probes timed out. Allowed package GETs returned 200. POST and synthetic Authorization requests returned 403. A packages-only clone failed. With a separate approved HTTPS proxy, the public Git fixture returned `7fd1a60` and Squid logged a 200 tunnel. The unlisted destination returned 403. The unlabelled control could reach neither proxy.
- Mismatching the package address or certificate failed attestation. The cache Service UID remained `544fd68a-29f7-4e04-8422-55af11b182b7` and its 5 GiB claim UID remained `781bb621-1c10-48ca-a339-cacc8aa82389`. The proxy Pod UID changed from `06b6586d-0e02-4249-847d-9c38cad520be` to `13eb99b0-f812-458a-b809-d177301ae307`. Two fresh clients downloaded identical bytes. After replacement the three package classes produced `TCP_HIT/200` with no upstream selection. Python and Node imports worked. The apt client emitted a local download-directory permission warning for its helper user and completed as sandbox root.

| File | SHA-256 on both clients |
| --- | --- |
| sl 5.02-1 ARM64 DEB | `d88a90592c548dfe232755465dee00e15f02701615ab78a02495d1e258abdcfc` |
| python-pptx 1.0.2 wheel | `160838e0b8565a8b1f67947675886e9fea18aa5e795db7ae531606d68e785cba` |
| is-number 7.0.0 tarball | `7b75c1057198cf97696909a9bee176c9c5e9bcb5b03bf3ecef2f484defadd51e` |

### Project checks and cleanup

- Locked uv sync, Ruff including deploy and scripts, strict mypy on 64 files, JavaScript and shell syntax, build, whitespace and 22 strict OpenSpec validations passed. The full pytest run passed 660 tests. Its first coverage report included paths from another checkout. Reran with a trial-specific coverage file and a clean import path. All 660 passed in 435.42 seconds with 87% coverage of 19,345 statements. The earlier Pydantic alias warning did not recur.
- Chrome passed `uv run python tests/acceptance_sandbox.py serve --seed-foreign --check-browser`. A separate API and Worker passed `uv run python tests/acceptance.py http://127.0.0.1:5184` with one real model receipt and zero tools for the ordinary conversation.
- The packaged deployment recorded three deleted projects, six deleted volumes and four stopped generations. The independent projects also retired their resources. Zero sandbox Pods, claims or BatchSandboxes remained before teardown. The dedicated support release, three namespaces, temporary keys, reader bindings, test application, test database and reservation were removed. The shared test slot remained. Confirmed zero matching temporary host schemas. Removed the trial image references and retained the pre-existing Office image.

### Findings

**Critical issues** — None.

**Warnings**

1. The inventory call returned `sandbox_inventory_unavailable` once during additional checks. The project recovered without a duplicate delivery, but the reset required a dependency reinstall. Root cause is unconfirmed. Add stage and latency telemetry at `src/agentos/sandbox_provider.py:116-139` and `src/agentos/sandbox_inventory.py:42-75`. Repeat a concurrent download and project access trial before larger deployments. Preserve the refusal on failed attestation.
2. The original generator specified Noto Sans CJK SC in the editable file. The font is embedded in the proof PDF only. Even a separate LibreOffice save with font embedding enabled produced zero PPTX font parts. For Office-oriented delivery, consider a Microsoft YaHei option for text and chart labels at `examples/pptx/scripts/generate.py:22-109`. Keep the PDF proof and test the actual Office client. The follow-up above records the subsequent decision.

**Suggestion** — Update the old upload limitation in `docs/SANDBOX.md:84` and clarify the SDK-only wording in `deploy/sandbox/README.md:36` to reflect the working catalog and Worker path. The signed implementation and its instructions were left intact during Verify.

No critical issues. Two warnings and one suggestion to consider. This decision applied only to the original snapshot. No archive or release action was taken.
