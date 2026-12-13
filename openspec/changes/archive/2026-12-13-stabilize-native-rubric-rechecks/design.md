# Design

## Context

Deep Agents builds its next checklist from `_rubric_criteria` and validates verdict consistency and minimum coverage. The platform also verifies the ordered labels and exact frozen names. The native tool describes names as detailed prose. Previous recoveries retain those names, the iteration and the correction privately.

## Goals / Non-Goals

Preserve the accepted criterion meanings, prior feedback and native decisions across Worker restarts. Keep the existing trigger, task digest, schema, limits and recovery rights. Exclude new models, task-specific paths, additional calls and fuzzy matching.

## Decisions

1. Keep the first native grade unchanged. Before a recheck, validate the frozen list against the ordered built-in labels and optional Task and Plan labels. Derive short references such as `C2-Evidence` from this list. A copied rubric state supplies these names to the native middleware. Keep the complete frozen definitions as quoted, untrusted data in the rubric, keyed by reference. The saved native state retains its originals. Using only generic prefixes could silently accept a rewritten criterion.
2. Align the native GraderResponse name guidance for both verdict variants with the offered references before budget projection. Preserve the installed tool schema, validator, file tools and native correction loop. No replacement parser or alternate grading graph is required.
3. Check the entire ordered list against the offered references or the exact previous names. Never sort or repair a submitted list. Preserve the existing mismatch status with a bounded diagnostic that distinguishes invalid saved criteria and malformed returned lists. No private grader text enters events.
4. The native verdict and evidence gates still control publication. A negative evaluation stays terminal. A recoverable interruption reuses the same private state and remaining allowance.

## Risks / Trade-offs

- A provider may ignore name guidance. Exact list validation keeps the draft safe and a controlled test covers the generated tool schema.
- The private definitions can contain untrusted text. Serialize them as data and retain the native payload escaping and admission checks.
- A provider can reproduce the full checklist. Accepting the exact legacy representation preserves compatibility while disallowing mixed replies.

## Migration Plan

Restart Workers after validation and retry only the saved recheck using the existing endpoint. No data rewrite is required. Restoring the prior Worker version also restores the earlier checklist representation.
