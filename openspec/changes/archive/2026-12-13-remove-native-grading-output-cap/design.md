# Design

## Context

The same numeric value currently protects context admission, configures the native grader model, sets the tool-free correction output cap and appears as the cap on a length error. A context reserve expresses a minimum amount of space to keep available. It cannot establish a provider's actual maximum.

## Goals / Non-Goals

Remove the additional generation ceiling from the entire native evaluation path. Preserve native middleware, the existing minimum context reserve, user-configured shared input and deadline policies, and the recovery rules. Leave semantic compression, model selection and file result limits unchanged.

## Decisions

1. Name the local 2,048-token reserve for its admission purpose. Remove the completion limit at both request construction sites. Test the final serialized payload so no default from the framework silently reinstates a cap.
2. Source timing guidance from the existing timeout policy. Reuse the current availability and context tail on the wire copy. Expose stream first-output and idle boundaries or the buffered request timeout alongside the remaining task deadline. Do not suggest an output quota derived from context size.
3. Use the current stage and a validated completion count, if reported, for a provider length stop. Omit the unknown ceiling. Retain the current unverified result and failure code. Existing historical records remain intact.

## Risks / Trade-offs

Providers can impose defaults or generate longer outputs. The shared budget measures inputs. The change makes no promise of unlimited output or a fixed total price. Retain the existing task deadline, stage allowance and stream progress timers.

## Migration Plan

Finish the running MiniMax comparison on the earlier build before restarting idle Workers. A rollback restores the previous Worker behavior for later requests. No database changes or queued task rewrites are needed.
