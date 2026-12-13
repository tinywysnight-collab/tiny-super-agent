# Proposal

## Why

Independent reviews can find different issues. Members need a repeatable way to compare independent reviews and inspect one verification report without coordinating four conversations by hand.

## What Changes

- Add a review workflow with a variable number of parallel Agent assignments, an all-results join and one verification assignment.
- Let members reuse an Agent in multiple slots and follow each stage in the workspace.
- Allow optional instructions per reviewer and verifier and render assistant reports as Markdown.
- Limit external evidence collection to read-only MCP tools and return the report in the thread.

## Capabilities

### New Capabilities

- `review-workflows` covers launching and following a review through verification.

### Modified Capabilities

None.

## Impact

Adds an authenticated workflow submission, durable delegation metadata, Worker input handling and a localized workspace view. Reuses the task queue, Agent runtime and usage records.
