# Design

## Context

The Worker already counts effective main responses, stores the allowance on a frozen draft and meters sends by grading round. The prior calculation allowed half of those turns for inspection, clamped to three through twelve, plus a verdict.

## Goals / Non-Goals

Match the actual work on each new draft. Preserve the minimum of four so a short task can still inspect, correct a tool request and grade. Keep the existing single correction, receipt access, shared budget, timeout and retry policies. The change applies to every native task.

## Decisions

1. Replace only the return expression of `grader_request_limit` with the maximum of the existing four-request default and the counted turns. Counting the verdict inside that number gives 26 possible inspections and one verdict after 27 turns. An extra verdict slot would exceed the requested total.
2. Keep the recorded limit as the source for notices, tool availability, admission, recovery and recheck. Recomputing at recovery could enlarge a prior task. The default 64-turn collection setting does not constrain an explicitly larger completed run.
3. Exercise the installed Deep Agents rubric and its existing filesystem tools with a full-length controlled round. Keep the native iteration setting unchanged because it governs correction cycles.

## Risks / Trade-offs

A long task can spend more time or input. The existing early verdict option, pressure guidance, resource checks and per-round limit remain active. A larger ceiling cannot ensure a positive verdict.

## Migration Plan

Restart idle Workers to load the new calculation. Existing frozen drafts need no rewrite. A rollback changes future calculations only. Earlier casebooks describe their original releases. Apply this allowance after the two earlier deltas when consolidating the active changes.
