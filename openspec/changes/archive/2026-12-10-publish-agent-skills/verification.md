# Verification of workspace skills

## Result

The SK-02 pointer interaction now passes. The skill upload form displays its error inline, and the account menu remains accessible while the message is visible.

## December 10 verification before the UI fix

- At a 1280 by 720 viewport, previewing a ZIP containing an unsupported file displayed the correct English error. Chrome could not click the center of the account menu for 30 seconds because the error notice intercepted pointer events. A separate browser run confirmed the notice at the button center by hit testing. Focusing the button and pressing Enter opened the menu. Switching languages translated the notice correctly.
- English and Simplified Chinese showed distinct diagnostics for a missing manifest, an invalid folder layout, and an unsupported file. The invalid uploads offered no publication action and left the catalog empty. Ordinary members had no upload form.
- Authenticated preview accepted an exactly 2 MiB ZIP, exactly 2 MiB of expanded documents, and exactly 64 entries. One excess byte of upload returned HTTP 413. One excess expanded byte or a 65th entry returned HTTP 422. No preview changed the release catalog.
- All six targeted backend and browser tests passed. A separate fresh API and Worker handoff completed two skill reads and one authenticated MCP call in the original thread using a local model and local provider. Finder compatibility was checked by the automated archive fixture. Finder was not operated interactively during this pass.
- The same workspace revision passed the complete 262-test backend suite with 90% coverage, 57 Chrome tests, Ruff, strict mypy, locked dependency sync and build in the preceding verification. The generated wheel contains matching copies of the skills runtime, database schema and UI assets. Strict OpenSpec validation passed for all eight active changes and main specs combined.
- This run reopened task 4.1. The subsequent fix and final regression results are recorded below.

| Dimension | Result |
| --- | --- |
| Completeness | Upload, preview, publication, catalog selection, explicit upgrades, immutable version grants and on-demand Worker reads are covered. |
| Correctness | Backend and browser checks cover preview, publication, validation, binding and Worker reads. The shared MCP and Skills journey also passed across two real Worker processes with a local model and provider. |
| Coherence | Publication uses the existing administrator role. Agent versions retain their own releases across thread continuations. The read-only skill tool records run evidence through the existing metering path. |

## Case evidence

| Case | Observed result |
| --- | --- |
| SK-01 | A browser uploaded a ZIP, reviewed the instructions and reference and published the release. Preview alone did not publish. Repeated publication was idempotent. |
| SK-02 | The browser displayed the invalid-archive error and removed the publish action. The API rejected unsafe and executable entries and denied preview and publication to an ordinary member. |
| SK-03 | An Agent selected v1 in the browser. Publishing v2 preserved that selection. Explicitly choosing v2 created a new version. Old and new threads read the corresponding reference text. |
| SK-04 | Replacement Workers read only the bound release. The initial model context carried descriptions. Subsequent model calls received the selected documents after read_skill ran. Unauthorized files and cross-workspace reads were rejected. The process-level browser check also verified the original thread after an authorization handoff. |

## Checks

SK-05 regression checks verified that Finder sidecars and folder metadata produce the same preview and release as a clean ZIP. Both a Finder archive and a new ZIP built from its source directory previewed nine skill documents. The latter also passed authenticated preview on the running workspace API.

Locked dependency sync, Ruff, strict mypy, the package build and strict OpenSpec validation passed. The full suite passed 260 backend tests with 90% aggregate coverage, plus 53 browser tests. The standalone local acceptance also passed using a fixture model and provider.

## Final regression of the upload error

The Chrome regression initially failed because the alert intercepted the click at the center of the account button. After the fix the same pointer click at 1280 by 720 opens the menu. Changing to Simplified Chinese renders the translated error inside the upload form. The regression also checks that the rejected upload provides no publication action. The running workspace and the newly built wheel both served the updated JavaScript and CSS.

All five tasks and the five manual cases have supporting evidence. The full suite passed 262 backend tests with 90% overall coverage and 57 Chrome tests. Locked dependency sync, Ruff, strict mypy, source and wheel builds, strict OpenSpec validation and the two-Worker local Skills/MCP acceptance passed. The complete English casebook includes the desktop mouse path for SK-02.

The fresh-workspace GLM browser acceptance also passed the public GitHub README and Shanghai weather journeys after Worker replacement, with model and tool receipts. Suggested replies and the file-tool round trip passed.
