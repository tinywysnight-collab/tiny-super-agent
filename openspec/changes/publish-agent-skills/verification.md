# Verification of workspace skills

## Result

Pass. Five of five tasks are complete. All three requirements are implemented. The manual casebook is published to the repository acceptance index.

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
