# Design

## Context

The native graph completes collection before the grading adapter receives a frozen draft. Deep Agents RubricMiddleware owns the feedback and recheck transition. The Worker already freezes a dynamic grading allowance and records requests per round. A second check in revision admission counted every request from the run. That check could deny a correction despite sufficient resources.

## Goals / Non-Goals

Separate phase allowances without adding an orchestration layer. Keep the existing definition of a collection turn, shared batch reserves, stage recovery windows, one-revision policy, evidence checks and pricing. Keep the provider configuration and historical task data intact.

## Decisions

1. Set the existing shared collection default to 64. Keep explicit settings and the existing collection and reserved-summary paths. Changing the default alone would still block corrections on longer tasks.
2. Use the durable revision request list under the admission lock. The first attempt requires an empty list. A replacement requires the original reservation and a qualifying timeout recognized by the live transport. Continue to use the native retry wrapper, the existing per-round request ledger and the native rubric iteration limit. The former run-wide collection count no longer gates correction or its replacement.
3. Keep cumulative input and delegated reservations, context checks and the same enclosing deadline throughout automatic transitions. A new authorized manual attempt retains its existing time window and cumulative token ledger. No fixed token split or new counters.
4. Reuse the transient availability notice. Label the current decision in its tail and reflect only the usable steps when closing early. Keep retries bounded, never advertise a second draft, and leave system messages and tool responses unchanged.

5. Keep the existing frozen-draft delivery gate, partial message ordering and terminal codes. Extend the existing event data with bounded stage and limit details for the thread and log. Keep an authorized partial answer or a bounded recovery summary when there is no complete draft. Exclude unapproved corrections, partial provider streams, raw exceptions, working notes and revoked evidence. Use the existing bilingual UI and avoid new persistence or provider calls.

## Risks / Trade-offs

- More collection turns can increase cost. Keep token and time admission, warnings and explicit overrides in force.
- An unavailable or critical resource can still block a revision. Verify that rejection remains safe even after the collection allowance becomes independent.
- The failed historical run lacks a private correction state. Use a fresh isolated thread with the same authorized agent, prompt and verification criteria for the comparison.

## Migration Plan

Deploy the updated Worker code and restart all five Workers on an idle queue. Verify fresh heartbeats and model bindings. Roll back by restarting the previous Worker build. No database conversion is needed.
