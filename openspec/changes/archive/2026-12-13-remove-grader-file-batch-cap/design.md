# Design

## Context

The platform validates file proposals before native dispatch. A constant in that validation path also appears in the grader instructions.

## Goals / Non-Goals

Remove only the file-call count ceiling for every native assessment. Keep existing citation and answer section limits, model send accounting, recovery eligibility and authorization.

## Decisions

Delete the count rejection and prompt clause. Keep the complete identity, tool, schema and argument checks before committing any inspection. Let Deep Agents file tools and the LangGraph tool node handle the accepted operations. Continue pairing observations with calls and using the existing grading context and budget controls. Preserve translations for historical events. No custom executor or retry loop is required.

## Risks / Trade-offs

Large proposals can consume more memory and context. Existing per-tool output controls, whole-batch history management and provider admission remain in place. A proposal cannot earn evidence credit from undelivered text.

## Migration Plan

Run regression and isolated acceptance checks. Restart the five idle Workers. Use the existing authenticated retry endpoint once for the latest saved recheck. Confirm its stage, model, spend and outcome. No database migration is needed.
