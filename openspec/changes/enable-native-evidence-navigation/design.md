# Design

## Context

Deep Agents already owns the grader loop, structured response, feedback and iteration. The platform owns access, accounting and the frozen evidence snapshot. A recent task resolved 13 of 16 checks yet never reached a verdict.

## Goals / Non-Goals

Improve navigation and preserve usable evidence for all task types. Leave agent tools, storage, provider configuration, per-criterion retrieval, adaptive budgets and orchestration unchanged.

## Decisions

- Derive a compact numeric directory from the existing decoded segments. Cap entries and characters. Show search-only segments explicitly. Keep it outside the corpus and send it with the first lookup without an extra call.
- Reuse the existing check term and citation parser. Read complete single-segment positions, canonicalize reference identity for replacement checks and keep automatically included citations separate from explicit section coverage. Permit mixed batches without exposing filesystem or network tools.
- Separate delivery for assessment from full resolution. Only an exact paired history after a legal repair can expose residual gaps to a verdict-only request. Use the native rubric to judge support, never infer correctness from counts. Require one actual hit per section before accepting a positive assessment. Retain the native negative result, feedback and isolated correction with fresh recheck where eligible. Clear round-specific evidence on recheck.
- Keep the persisted per-round request ceiling of two, three with a repair and at most one additional mandatory omission attempt across both phases. Every physical attempt remains metered. Use a new verification policy identity for changed semantics.
- Add a safe partial assessment flag and reuse existing execution diagnostics. During future spec consolidation reconcile the earlier complete-repair clauses with this delta before archiving. Existing verified changes and their historical casebooks stay intact.

## Risks / Trade-offs

Section coverage is a floor. A model can still misjudge support inside a section. Explicit unknowns and separate partial diagnostics make this auditable. A valid residual gap can now cost one verdict call within the existing ceiling. Omitted directory entries remain searchable and every position is independently validated.
