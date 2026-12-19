# Verification report for read-pdf-text-and-simplify-tool-selection

Verified on 2026-12-19 in the release/baseline working tree.

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 7/7 tracked tasks. Reviewed the proposal, design, four delta specs and 45 scenarios. All 17 added or modified requirements have implementation evidence. No removals or renames. |
| Correctness | Mapped 17/17 requirements to code and automated or live evidence below. The complete manual sequence was not replayed. See the case notes for limits. |
| Coherence | The API, store, Worker, existing read hook and browser share the current model and tool contracts. No migration, new dependency, persistent derived document, execution grant or separate service. |

## Evidence by requirement group

| Delta | Implementation and evidence |
| --- | --- |
| Agent configuration, eight requirements | `src/agentos/general_tools.py:41` and `src/agentos/api.py:201` classify the catalog. `src/agentos/store.py:1592` handles updates against the current version, including empty and historical grants. `src/agentos/static/workspace.js:1648` and `:1753` render the editor and details. `tests/test_general_tools_catalog.py:113` and `:632` exercise versioning, default and partial grants, and denial of invalid edits. Browser and isolated general-tool checks cover sources, descriptions, runtime enforcement and external selections. |
| Interface localization, two requirements | `src/agentos/static/strings.js`, `src/agentos/static/models.js:43` and `src/agentos/static/workspace.js:79`, `:530` and `:2668` localize choices, permissions and limitations. The browser tests cover language changes, phone layout and preserving form state. The real scan check observed both English and Simplified Chinese notices in the same thread. |
| Model connections, two requirements | `src/agentos/model_connections.py:21` and `:211` define mutually exclusive modes. `src/agentos/deep_model.py:309`, `:404` and the per-attempt dispatch path implement one transient representation, permission checks, cost estimates and safe diagnostics. `tests/test_model_connections.py` and `tests/test_media_policy.py:208` and `:308` cover bindings, format rejection, mixed inputs, fallback, budget denial and non-retention. |
| Thread files, five requirements | `src/agentos/thread_files.py:517`, `src/agentos/media_policy.py:78`, `src/agentos/store.py:2319` and `:3231` enforce staging, admission and assignment. `src/agentos/deep_graph.py:1212` and `src/agentos/pdf_text.py:40` and `:111` implement scoped reads, logical lines, page statuses and process supervision. `tests/test_thread_files_and_patch.py` and `tests/test_media_policy.py` cover ownership, idempotency, routing changes, interrupted reads and recovery. |

## Checks

- `uv sync --locked`, `uv run ruff check src/ tests/` and `uv run mypy --strict src/` passed. Strict typing covered 43 source files.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 362 tests at 87% overall coverage. All mutable test data used disposable schemas in `agentos_test`.
- `uv run pytest -q tests/acceptance_ui.py` passed 86 tests. The lost-response and overlapping-draft cases also passed three consecutive targeted runs. Earlier runs revealed a stale attachment callback, a settings refresh gap, a lost form selection and a test that proceeded before acknowledgement. All four were corrected before the final run.
- `uv run python tests/acceptance_general_tools.py` passed and confirmed cleanup of both temporary schemas.
- `uv build` produced an sdist and a wheel. The packaged parser, policy module and live assets matched the working files. Asset hashes matched their references.
- `openspec validate --all --strict --no-interactive` passed all 19 entries. Checked modified titles against the main specs, local links and `git diff --check`.

## Running product and casebook

The [manual casebook](testcases.md) has eight journeys. The checks below combined automated browser actions, controlled transports and real requests. The monitoring output recorded statuses, counts and matches for synthetic values. No live credentials, document bodies or conversation transcripts are included.

The standard `tests/acceptance.py` ran against a fresh loopback API and Worker on port 60477 to avoid the occupied development port. The clean workspace returned the requested reply with provider usage and no tool calls. Additional GLM-5.4 checks used ephemeral model revisions and the Worker's existing server-side default connection for the identical endpoint and model. This test-only binding kept provider credentials out of the test database. The standard saved-connection path was exercised with controlled transports.

| Case | Executed and observed | Manual steps not repeated |
| --- | --- | --- |
| MP-01 | API defaults, omitted fields, explicit clearing, contradictory modes, member restrictions, revision stability, model form selections and localized summaries passed. | The four named connections were exercised across fixtures instead of one continuous two-profile session. |
| MP-02 | Disabled uploads were blocked before bytes were sent. Browser checks covered preserved draft, retry, connection changes, lost acknowledgement and account isolation. A rejected answer kept its pending question and staged upload. An administrator disabled PDF input during a member's submission. The API rejected index 1, the browser marked only the PDF and retained the PNG and draft. Restoring permission allowed the same two staged IDs to be sent once. | No physical phone or manual OS drag-and-drop session. |
| MP-03 | Controlled tests covered zero, sole and multiple eligible Agents, explicit targets, stale assignments and an additional message narrowing the saved selection while routing. | No live race between two administrators editing different connections. |
| MP-04 | GLM returned the correct code and amount from a bilingual two-page attachment in text mode with one read, two model calls and coverage for pages 1 and 2. An image-only PDF produced an unavailable status and a request for a searchable document. Controlled tests covered mixed pages, Unicode, long lines, offsets, recovery, timeout and cancellation. | The long-document continuation and failed-page cases used deterministic fixtures. No exhaustive check of third-party fonts or layouts. |
| MP-05 | Original mode returned the correct PDF values with one native read and two model calls. A PNG plus PDF produced two separate native reads and both codes and the amount were correct. An unrelated synthetic footer was absent from thread details. Controlled tests checked metadata-only traces and checkpoints, a single disclosed recovery, fallback restrictions and budget rejection. | Format rejection and quota conditions were simulated to avoid forcing provider failures. |
| MP-06 | Controlled API and Worker tests exercised download authorization, immutable attachments, forged references and isolated reads. | The complete invitation and download sequence was not repeated with live provider accounts. |
| MP-07 | Browser checks covered 17 checked system options, zero external defaults, hidden rows, source and description, enabled and disabled details, localization and narrow layout. The full API retained 23 system tools. A signed-in member saw 17 rows and both administrative writes returned HTTP 403. | No independent screen-reader walkthrough. |
| MP-08 | Browser and API checks covered visible-only edits, zero grants, cancelled clearing, omitted fields, historical null grants, custom internal sets, invalid requests and pinned versions. A separate stale browser form preserved a concurrent revocation of an internal permission. | Historical rows were exercised through a controlled database fixture. |

## Local restart

After isolated verification the user requested a restart. With no running or queued work, the local managed Worker drained and the API and Worker were restarted against the existing `agentos_dev` schema `agentos`. The loopback workspace on port 5184 returned HTTP 200. The HTML and three changed JavaScript assets matched the working tree byte for byte. The running OpenAPI schema included `visible_system_tools` and `pdf_text`. Anonymous access to the private catalog and media preflight returned HTTP 401. A fresh managed Worker heartbeat showed idle status. The checks retained 12 versions, 10 tasks and 15 runs including three waiting runs. Only GLM-5.4 had image and original PDF permissions. The other four connections had empty media selections. These checks did not create test conversations in the development workspace.

## Pre-archive verification on 2026-12-19

Rechecked all 7 completed tasks, the four delta specs, the casebook copy and links, the implementation references and the built wheel against the working tree. The full test reports above apply to the same implementation. A fresh run of Ruff, strict mypy, all 35 tests across the media policy, connection, catalog, attachment and route recovery modules, and 7 focused browser tests passed. The browser checks covered localized selections, grouped descriptions, a lost response and retry, overlapping drafts, upload preflight, clearing system tools and changing permissions while composing. The real provider checks were not repeated in this pass.

## Assessment

No critical implementation gaps or unresolved test failures were found in the checks performed. The manual variations listed above were not independently verified. Text extraction depends on an embedded text layer. OCR remains outside this change. On macOS the extraction process monitors resident memory periodically because low address-space limits conflict with system mappings. The deadline and process cleanup still apply.
