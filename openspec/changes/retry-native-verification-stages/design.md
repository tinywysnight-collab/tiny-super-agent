# Design

## Context

The existing SQLite-backed LangGraph checkpoint holds the main conversation. The Worker invokes Deep Agents RubricMiddleware separately after freezing a candidate. The current delivery path clears that candidate on publication. Logs intentionally contain only safe diagnostic fields.

## Goals / Non-Goals

Recover initial grading, tool-free revision or recheck on an explicit request. Preserve prior answers, evidence, cost accounting and the native limit of one accepted revision. Exclude arbitrary graph rewinds, reopening consumed child results, workflow orchestration changes, automatic retry expansion and reconstruction from old public logs.

## Decisions

1. Retain the private frozen candidate only for eligible technical failures. Store a small stage payload in the same policy transaction as the terminal verdict. Initial grading needs the original context and eligibility. Revision also needs native feedback and the visible excerpts if inspection was used. Recheck needs the complete correction. Both latter stages retain frozen criterion names and the native iteration counter. Discard superseded recovery payloads. No raw trace, provider configuration or full private graph is required.
2. Expose only a stage and source run ID on authorized thread reads. A task POST accepts that ID and atomically transfers recovery to a newly queued, separately metered run. Reuse membership, outstanding-write and current-source checks. Recheck before sending and delivery. Preserve the original model binding, including fallback, criteria, tool permissions and shared accounting. A request ceiling can reset for an explicit attempt. The cumulative input allowance cannot reset. A live reservation can never be replayed by a replacement Worker.
3. Use the existing frozen-candidate branch and deadline restoration. Bind the original source ID into snapshot reconstruction so the failed public verdict is never treated as upstream evidence. Enter the existing grader or correction path at the recorded point. Use RubricMiddleware for validation, native iteration and feedback, and the existing LangGraph message-ID replacement for a passed correction on subsequent turns.
4. Append outcomes and execution logs to the same thread, keeping earlier replies auditable. Offer the action beside the matching warning with a cost notice. Refresh on conflicts and preserve the composer. The feature is independent of business tools and workflow roles.

## Risks / Trade-offs

An unverified task can have completed successfully at the transport level. A run failure flag alone cannot identify a retryable stage. Actual negative grades, missing rights, unconfirmed effects and expired snapshots must fail closed. The service holds limited additional private data until use or supersession. A new Worker deployment is required before enabling the new queue endpoint.
