# Design

## Context

The installed Deep Agents grader accepts a state schema, an input builder and filesystem tools. The previous custom tool ties retrieval to mandatory section checks, a single replacement batch and a special omission retry. The owner selected a four-request ceiling and native section assessment.

## Goals / Non-Goals

Restore native tool selection for any task. Protect authorized evidence, preserve deterministic admission and give operators useful receipts. No agent configuration changes, extra model, host access, new search engine or new external tools.

## Decisions

- Populate a fresh StateBackend via FilesystemState and build_grader_state. Export only the four read tools constructed by FilesystemMiddleware. Do not mount the parent graph, include write tools or evict transcripts to the evidence store. Give the model a compact directory with numeric paths of the form `/evidence/R1/1.txt` and the original citation ranges. Keep original source lines for citation resolution, split long display lines into bounded readable rows and separate disconnected segments.
- Retain the installed RubricMiddleware and structured verdict. Keep native model and tool middleware only for final-step tool visibility and audit. Expose native tool schemas without section parameters. Use actual persisted requests for the ceiling, retain tool-result pairing including batched calls and meter every attempt. Bound local work per round and bound native output. No automatic replacement or omission retry.
- Require substantive evidence before crediting an evidence-backed assessment. Attribute actual inline evidence, bounded automatic citations and delivered read or grep content to their authorized receipts. Never infer complete support from one match. The rubric must assess every material claim in each numbered section. Keep existing independent blockers. Recheck after at most one tool-free correction with no inherited receipt IDs or actions.
- Add bounded `evidence_tools` diagnostics with per-tool counts and the number of checked receipts. Keep legacy event rendering. Bump the policy identity and preserve historical tasks and prior change records. Reconcile superseded delta clauses when consolidating specs.

## Risks / Trade-offs

One read-only file represents each nonempty decoded segment, capped at 4,096 files to bound graph overhead. Exceeding the cap blocks the evaluation as an input limit without partial sampling. Preserve the existing scale of 16 checks as a bound on file operations per round. Native grep returns at most 48 matches per call. These are local work limits, separate from the physical request ceiling. The directory uses at most 64 entries and 1,024 characters. The virtual text wraps source lines at 1,800 characters to make the end of a long line accessible. A literal spanning a wrap may need shorter search terms or a ranged read.

Keyword search remains literal. Explicit directory and read access let the model change approach. Native grep defaults to returning names only. Directory-only optimism must fail closed. Autonomy can cost more than two requests. The final request ceiling and existing time and token guards constrain that cost. The model owns semantic section support, and can misjudge it even after a genuine read.
