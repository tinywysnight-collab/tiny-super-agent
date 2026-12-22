# Proposal: Slim Model Facade, Lease-Fenced Checkpoint Saver, and Modular Store

## Why

After adopting the native DeepAgents runtime in `refactor-native-deepagent-runtime`, three transitional layers still carry avoidable maintenance overhead or redundant data movement:

1. **Redundant `MeteredChatModel(BaseChatModel)` facade and duplicate chat-span assembly in `src/agentos/deep_model.py`**: `create_deep_agent` and `AgentOSRubricMiddleware` already execute `AgentOSChatOpenAI` directly with `AgentMiddleware` hooks (`ModelTelemetryMiddleware`, `ModelResilienceMiddleware`, `ModelRetryMiddleware`, `MediaHydrationMiddleware`). Keeping `MeteredChatModel` as a `BaseChatModel` subclass duplicates LangChain tool-binding and `_generate`/`_agenerate` boilerplate, while `ModelTelemetryMiddleware` duplicates chat trace-span attribute construction across error and success paths.
2. **Per-lease PostgreSQL checkpoint table cloning (`clone_checkpoint_branch`) without checkpointer-level lease fencing**: Every claimed Run previously copied all `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` rows from the prior lease's `thread_id` branch into a new lease-suffixed branch (`O(N)` per turn as thread history and virtual files grow), while `AsyncPostgresSaver.aput` and `aput_writes` themselves did not verify active Run lease ownership inside their database transactions.
3. **Monolithic `src/agentos/store.py` (`8,976` lines) and retired one-time `src/agentos/sqlite_import.py` (`2,118` lines)**: The one-time SQLite-to-PostgreSQL migration (`agentos import-sqlite`) is complete across environments and no longer needed, while keeping all workspace, auth, Agent catalog, thread, submission, queue execution, and observability persistence methods in a single `8,976`-line `store.py` hurts readability and navigation.

## What Changes

- **Slim `deep_model.py` model composition**:
  - Remove `MeteredChatModel(BaseChatModel)` and replace it with a lightweight plain `@dataclass` `ScopeModel` bundling `AgentOSChatOpenAI` + composable `AgentMiddleware` instances (`create_for_scope`, `for_scope`, `invoke_standalone`, `invoke_router_structured`), while preserving `_OpenAICompatTransport` (`_convert_json_completion_to_sse`) for gateways and test transports that return `application/json` on streaming requests.
  - Deduplicate `ModelTelemetryMiddleware` chat trace-span attribute and payload construction across failed, truncated, and completed turns.
- **Replace `clone_checkpoint_branch` with `FencedAsyncPostgresSaver`**:
  - Subclass `AsyncPostgresSaver` (`FencedAsyncPostgresSaver`) so every `aput` and `aput_writes` verifies active non-expired Run lease ownership (`runs.state = 'running'`, matching `runs.lease`, and `runs.lease_until > now` post-lock and pre-commit) inside an explicit PostgreSQL transaction (`conn.transaction()`), raising `BusinessToolError("superseded")` and rolling back all checkpoint writes on stale or expired leases.
  - Persist checkpoints on a stable per-Agent stream (`{thread_id}:{agent_id}`, while seamlessly continuing on any pre-existing legacy `branch_thread_id` stream without copying rows) and record pre-images of in-place `checkpoint_writes` mutations on prior-lease checkpoints in an additive `checkpoint_write_journal` table so aborted, failed, or expired attempts roll back cleanly to the target baseline checkpoint (`thread_checkpoints`, `failed_checkpoint_ref`, `active_checkpoint_ref`, or `cancel_checkpoint`) in `O(1)` without `clone_checkpoint_branch`.
- **Retire `sqlite_import.py` and modularize `store.py`**:
  - **BREAKING**: Remove `src/agentos/sqlite_import.py` and the `agentos import-sqlite` CLI subcommand (plus the Kubernetes `check-import` QA probe and SQLite-import test helpers), while keeping `deployment.admit()` compatible with already-imported PostgreSQL schemas whose `agentos_schema_version.origin` is `'import'`.
  - Split `src/agentos/store.py` into focused domain modules (`store_types.py`, `store_bootstrap.py`, `store_auth_agents.py`, `store_threads.py`, `store_submission.py`, `store_execution.py`, `store_observability.py`) composed via `src/agentos/store.py` while preserving the full `agentos.store` public API, module-level patch targets, and canonical lock hierarchy.

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `postgresql-storage`: Retire the `Import an existing SQLite workspace into PostgreSQL` requirement (`agentos import-sqlite`), update `Isolate per-Agent thread checkpoints and claim parallel peer runs safely` to remove SQLite import references while retaining schema upgrade and legacy checkpoint stream compatibility, and update `Claim concurrent work without blocking or deadlocking Workers` for transactional lease-fenced `AsyncPostgresSaver` persistence without per-lease branch cloning.
- `kubernetes-deployment`: Update `Upgrade and remove an application release safely` (`Reinstall after uninstall`) to reflect retirement of offline SQLite imports while retaining compatibility with existing schemas whose ready generation marker recorded `origin = 'import'`.

## Impact

- **Runtime & Checkpointing**: `src/agentos/deep_model.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/runtime.py`, `src/agentos/schema.sql`.
- **Storage & CLI**: `src/agentos/main.py`, deletion of `src/agentos/sqlite_import.py`, and decomposition of `src/agentos/store.py` into domain modules under `src/agentos/store_*.py`.
- **Deployment QA, Tests & Docs**: `deploy/minikube/{qa.py,isolated.py}`, `README.md`, `docs/DATABASE.md`, and unit/integration test suites under `tests/`.
