## Context

The editor submits the checked tool identifiers as one list. Create and update share a request model that rejects lists longer than sixteen before catalog validation runs.

## Goals

Accept large selections through both save paths and preserve each selected identifier.

## Decisions

Remove the length constraint from the list in the shared request model. Use existing per-tool catalog checks, version persistence and Worker authorization. The editor already submits the full list. No database migration is required.

## Risks

Model providers can impose their own request limits at execution time. Saving an Agent only records the chosen capabilities.
