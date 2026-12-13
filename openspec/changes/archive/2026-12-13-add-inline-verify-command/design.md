# Design

## Context

The Worker already accepts per-task criteria in trusted platform metadata, preserves them for clarification and uses native rubric iteration. Only the creation boundary must interpret the new user gesture.

## Goals / Non-Goals

Provide a common submission format. Keep eligibility, membership checks, workflow selection and native grading intact. Preserve the internal storage and read-only display of effective checks. Existing task replies and imported data do not create or change standards.

## Decisions

1. Parse text on the server before workflow recognition and PR routing. Use a deterministic line scanner for standalone commands, respecting fenced examples. Reject duplicate, missing or oversized values. The composer sends the full string so request retries preserve identity.
2. Treat criteria as launch data. Compare normalized criteria separately from the clean workflow input when checking for conflicts. Drop writable criteria from reusable definitions and task request schemas. Keep ordinary and workflow continuation rules and the existing scoped Agent instructions.
3. Place a localized insertion action beside each new-task composer. Prefer explicit insertion over another permanent textarea. Preserve the message on errors. The server remains authoritative.

## Risks / Trade-offs

Retiring the writable field breaks old clients and saved configurations. A replacement definition can retain its nodes under a fresh revision. Preserve the original revision for historical attribution. No automatic clearing or destructive migration occurs.

## Migration Plan

Update clients to send a separate command line with the task. Test in isolated workspaces. Restart the local API and idle Workers after the live comparison. Restoring the previous software returns the old input contract.
