## Why

Users want to rename the assistant from the Simplified Chinese name for "Weather Assistant" to the one for "Travel Assistant" and recognize it when returning to yesterday's task. The name currently belongs to a configuration version. Even a rename publishes another version, and old tasks still show the previous name.

## What Changes

- Allow a name-only change in the existing Agent editor. Display names may repeat. Internal references use the stable Agent ID within the workspace.
- Show the current name in the Agent list, details, mention candidates and existing thread headings. Preserve the original text of user messages and execution logs.
- Keep the execution version when only the name changes. A waiting task resumes with its original ID, version and thread. When upgrading an existing database, take each Agent's name from its latest version.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-configuration` allows display names to be edited independently and continues to version definition changes.
- `task-conversations` uses stable identity for dispatch and resumption so the current display name and historical records can be checked separately.

## Impact

This affects SQLite Agent metadata, workspace editing and dispatch endpoints, the web UI and the corresponding acceptance cases. It can be tested independently on the current Python Worker.
