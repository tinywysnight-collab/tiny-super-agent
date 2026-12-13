# Design

## Context

The task-conversations baseline records model usage per run. The active native filesystem change gives the grader a fixed four physical sends and sixteen local operations per round. Local child graphs share a run and the parent model adapter.

## Goals / Non-Goals

Make the available inspection depth proportional to observed work. Keep the native rubric, correction rules and file tools. Do not change main Agent scheduling, external access, provider selection, request timeouts, token budgets or workflow roles.

## Decisions

- Count the current run's deduplicated model responses with stage `agent` and action `tool`, `tools` or `finish`. Mark nested model responses using the existing tool dispatch context. This keeps parallel batches at one turn and excludes failed requests, retries without decisions and other stages. Missing token counts do not disqualify a completed decision.
- Save the request ceiling `min(12, max(3, turns // 2)) + 1` in the same transaction that freezes the answer. A pre-existing candidate without the field uses four requests. Never recalculate from later events. Strip internal metadata on delivery.
- Use this value for the native rubric prompt, tool visibility, response validation and transactional admission. Restore consumed reservations from run events. A permitted tool-free correction gets a fresh rubric round with the same ceiling. Leave Deep Agents' iteration count intact.
- Preserve the existing maximum batch width of sixteen calls. Remove the cumulative operation gate. With eight inspection steps there can be at most eight batches. The physical request ledger already tracks those steps across Workers. No file counter needs to be resurrected and prior reads do not qualify as newly delivered proof.
- Keep sixteen exact citations and the existing answer section bound separate from file inspection. Each grep retains its match bound. Every send, including an internal retry, remains subject to the existing time, lease, source and budget checks.

## Risks / Trade-offs

Turn count approximates work. A single large read can still require substantial checking. Allowing longer trajectories can increase cost and latency. An early verdict can avoid that cost. The request allowance never reserves tokens or guarantees the final request can be sent. No change to per-section semantic grading or the requirement for delivered evidence.
