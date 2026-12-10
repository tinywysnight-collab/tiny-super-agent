## Why

The Python Worker currently manages model calls, tool calls and history replay. Integrating Deep Agents will let us verify that an interrupted assignment can resume on a replacement Worker while retaining AgentOS version-scoped authorization, real receipts and usage accounting.

## What Changes

- Run configured agents through Deep Agents in the existing Python Worker. Weather and published wheels use the same execution path. Keep the existing API, Router and plugin release process.
- Enable the engine's default built-in tools and let users configure business tools. Use the framework's context management and persist conversation state by thread. This iteration uses thread-local state. Cross-task memory, a planning UI, sandboxing and conversation attachments are deferred.
- Test resumption, authorization and metering by restarting while the assistant waits for a city and by installing the existing time zone wheel unchanged. Existing threads retain their original messages and valid tool evidence.
- Allow an Agent to suggest answers with a follow-up question. Show clickable choices in the original thread and keep the composer available for free-text replies.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-configuration` defines registration and authorization for engine tools, business tools and platform questions.
- `task-conversations` resumes the original task after an engine interrupt and keeps model calls and tool evidence attributable to each run.

## Impact

Update dependencies and their lockfile, Worker execution and model integration, persistent checkpoints, deployment instructions and tests. The workspace continues to use a Python API, SQLite and an independent Worker. After the rename and engine integration each pass acceptance, deliver a test workspace backed by a fresh database with only the seeded General Agent.
