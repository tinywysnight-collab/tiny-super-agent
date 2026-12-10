## Why

An Agent can store a model name today, but every Worker request uses the same configured endpoint and credential. A reviewer who switches from local Qwen to hosted GLM needs the next message in an existing PR thread to reach GLM with the earlier review as context.

## What Changes

- Let a workspace administrator configure multiple OpenAI-compatible model connections and select a default. Let Agent authors choose a connection or inherit that default.
- Encrypt every web-entered provider API key with Fernet before writing to SQLite. Keep the deployment encryption key outside the database.
- Bind each new conversation turn to the Agent's current model selection. A turn keeps its binding throughout execution and recovery. Prior turns keep their receipts.
- Keep the thread's conversation, versioned capabilities and external authorization when switching models.

## Capabilities

### New Capabilities

- `model-connections`: workspace model endpoints, credentials and default selection.

### Modified Capabilities

- `agent-configuration`: choose a model connection in the editor and define how later edits affect existing threads.
- `task-conversations`: bind models per turn and attribute actual requests to the selected connection.

## Impact

The change touches the SQLite store, API, bilingual workspace UI, Router, Worker model clients and usage receipts. Existing environment-based deployments need a compatible upgrade path.
