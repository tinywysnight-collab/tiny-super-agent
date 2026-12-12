# Tasks: Upgrade Agent Harness v2

Manual end-to-end cases are in [testcases.md](testcases.md) (`HV2-01` through `HV2-09`).

## 1. Stage 1 — Virtual Evidence Files, Manifest, and `query_saved_result`

- [x] 1.1 Extend `evidence_files` and `evidence_preview` in `src/agentos/deep_graph.py` to materialize `<dir>/manifest/<name>.json` and per-item virtual files under `<dir>/items/<name>/` for large structured JSON payloads and return a concise manifest preview (HV2-01).
- [x] 1.2 Add built-in read-only `query_saved_result(path, key="", filter_expr="", limit=20)` tool in `src/agentos/deep_graph.py`, register it in `OrderedTools` parallel read set and `evidence_harness._LOCAL_READERS`, and account for its productive reads in `EvidenceHarness.batch` (HV2-01).

## 2. Stage 2 — Per-Turn Visible Budget, Gentle Wrap-up, and Explicit Unverified Clause

- [x] 2.1 Surface `[Budget: turn X/Y | input A/B]` on every collection turn in `EvidenceHarness.awrap_model_call`, emit gentle wrap-up guidance before hard stops, and require an explicit Unverified / Low Confidence section in forced synthesis (HV2-02).

## 3. Stage 3 — Structured Working Notes and Early Two-Tier Compaction with Observable Degradation

- [x] 3.1 Add structured `/working_notes.md` template guidance (`Checked`, `Confirmed Findings`, `Pending / Unverified`) in `src/agentos/evidence_harness.py` (HV2-03).
- [x] 3.2 Add early Tier-1 tool-output clearing and Tier-2 semantic compaction trigger helper in `src/agentos/model_history.py`, wire bounded Tier-2 summary with explicit `compaction_degraded` logging on failure in `src/agentos/deep_model.py`, and localize `compaction_degraded` in `src/agentos/static/strings.js` (HV2-03).

## 4. Stage 4 — Subagent Structured Findings Isolation and Parallel `child_limit=4`

- [x] 4.1 Raise default isolated `child_limit` to `4` in `src/agentos/delegation.py` and update `delegate_contexts` docstring/guidance in `src/agentos/delegation_graph.py` for manifest-driven slicing and concise structured findings return (HV2-04).

## 5. Verification

- [x] 5.1 Add automated unit/integration tests in `tests/test_harness_v2.py` covering `HV2-01` through `HV2-04`.
- [x] 5.2 Run `ruff`, strict `mypy`, strict `openspec validate`, `uv build`, and full `pytest --cov`.

## 6. Stage 5 — Prompt-Cache Stability and Single-Pass Delegated Synthesis

- [x] 6.1 Keep the collection system prompt constant and send changing status in a trailing platform message outside the external-data envelope (HV2-02, HV2-05).
- [x] 6.2 Clear old tool output in batches with a boundary that stays fixed between batches (HV2-03, HV2-06).
- [x] 6.3 Withhold `task` from the parent after isolated reports return and guide it to merge completed slices (HV2-07).
- [x] 6.4 Run the full automated checks and strict OpenSpec validation.
- [x] 6.5 Repeat the live PR #2 review with the same model and effort, and compare cached input, total input and duration with `task 94b13875` (HV2-05, HV2-07).

## 7. Integrated verification

- [x] 7.1 Check item overflow, raw saved-result prefix stability and recent exchange integrity including metering and cache reuse (HV2-01, HV2-03, HV2-05, HV2-08).
- [x] 7.2 Preserve the interrupted delegation handler while withholding new delegation from the model. Assert delivery of two distinct answers after Worker replacement and inspect the live parent checkpoint (HV2-09, HV2-07).
