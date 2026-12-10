# Proposal

## Why

When someone publishes a task, a colleague needs to see the request, answer the Agent's question and confirm that the result comes back to the same thread. Someone working in two windows under one account also needs the same history of sent messages in both.

## What Changes

- Support separate login accounts in an existing workspace. Tasks are private to their creator by default. Once the creator invites a colleague, both share the thread's entire history, subsequent replies and Agent results. Messages identify their authors.
- Show visible tasks, user messages, Agent questions and results in real time in Router, the task list and the task thread. Restore a reconnecting window from persisted history.

## Capabilities

### Modified Capabilities

- `workspace-access` supports separate logins for workspace members, who submit messages and subscribe to updates under their authenticated identity.
- `task-conversations` lets two accounts or two windows of the same account follow a conversation in real time while preserving each window's draft.

## Impact

This affects the Python API, message ownership in SQLite, the account management command and the workspace UI. The independent Worker continues to write results to the original task. A separate change will cover tool extensions.
