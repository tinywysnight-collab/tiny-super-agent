# Proposal

## Why

The third review found that an invalid README routing decision can fail a whole turn, an unrelated request can incur an extra model charge, and a failed second tool can hide a verified README answer.

## What Changes

- Keep ordinary turns on the normal Agent path. Recover malformed source decisions without silently presenting an old copy as a fresh read.
- Preserve and display verified README evidence when another requested result is unavailable. Keep the incomplete status and failure reason attributable to the run.
- Move README prompts, tool scoping and answer assembly out of the provider transport and metering class.

## Capabilities

### Modified Capabilities

- `agent-configuration` defines ordinary, ambiguous and partially successful README follow-ups.

## Impact

This change covers N6, N7 and N8 and the ordinary-source coverage gap. It affects Worker conversation orchestration, model accounting and thread delivery.
