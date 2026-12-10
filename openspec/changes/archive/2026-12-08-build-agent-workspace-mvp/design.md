# Design · First live Agent execution from the web UI

## Context

`prototype/src/agents.ts` stores versioned definitions with tools entered by name. `prototype/src/phase1.ts` stores tasks in the browser, advances runs with timers, and generates replies and usage from fixed examples. The UI already has main and child conversations, a task list, and management views. See the [proposal](proposal.md) for product scope and the [system architecture](../../../../ARCHITECTURE.md) for the longer-term cross-channel design.

## Goals / Non-Goals

The first release runs a Python API and an independent Worker in one deployment unit for real asynchronous tasks. The web UI is the user entry point. Weather and GitHub are Worker tools. External inbound events, third-party plugin packages, Node.js Workers, and role management are deferred to later changes.

## Decisions

1. **Establish identity at the API boundary.** Deployment idempotently provisions one user and one workspace, hashing the initial password supplied by the operator. Sign-in issues a revocable server-side session via an HttpOnly cookie. Production uses HTTPS. Writes validate the request origin or a CSRF token. Sign-out invalidates the session. The server checks workspace ownership for Agent edits, task submission, and history reads. The Worker uses the user, workspace, and authorized tools recorded on the task. One user suffices to verify this boundary. Multiple roles belong to the RBAC phase.
2. **Start with SQLite on one host.** The API writes the request message, task, thread, and initial queued run in one transaction, deduplicating client request IDs within the workspace. The Worker atomically claims eligible runs, with at most one executing per thread, and releases the database transaction before network calls. The database file and Worker live independently of the browser. A separate queue and multi-host database can support horizontal scaling. One database is sufficient for the initial workspace.
3. **Build a shared loop from configuration.** Each Agent version stores its name, instructions, enabled tool IDs, and model choice. An explicit selection binds the version when the task is created. Automatic routing snapshots the candidate versions, then binds the selected version and model configuration when routing succeeds. The built-in Agent enables weather through the same definition. The user creates a GitHub reader by choosing the public repository read-only tool from the server catalog. The Worker exposes the resulting set to the model and checks the tool ID again before execution. This tests whether creating a definition alone changes the Agent's capabilities, using one shared implementation. Local adapters or MCP may implement tools, with protocol details confined to the tool boundary.
4. **A clarification can end a run normally.** When the city is missing, the shared runtime returns `needs_input`, the question, and an optional resume reference. In one transaction the platform generates a question ID, records the question, and marks the task as waiting, then releases the execution slot. A reply identifies its thread and pending question, consumes the question, and queues a new run. Other threads can proceed independently. After a process interruption, the system identifies and reclaims unacknowledged executions. Claim IDs fence stale Worker writes, and each run can publish its final reply once. Read tools may retry. Each actual model call is metered separately.
5. **Two entry points share the same conversation model.** The main Router conversation accepts @ mentions. Without a mention, the platform snapshots the workspace's candidate versions. The Worker selects one asynchronously from the task, instructions, and tools and records the routing model receipt. The main timeline and right-hand task tree share live task status. The “Start chat” action in Agent details creates or opens a composer under the current workspace's Router session. The first submission creates the task and thread. Tasks, threads, runs, and messages have independent IDs. The initial UI polls briefly for incremental state and rebuilds messages from the server after refresh. Streaming can be added if the user experience requires it.
6. **Record verifiable evidence for real tools.** The weather adapter resolves the city to a place and returns current conditions and the observation or forecast time. It asks for clarification when the place is ambiguous. The GitHub adapter takes a normalized public repository ID, reads its README, and returns the source link and text. Missing files, absent startup instructions, and upstream rate limits produce distinct outcomes. Execution records associate the tool, source, and status with the thread and run. Model callbacks report the call ID, model, and input and output tokens. Aggregation deduplicates by call ID. Credentials stay on the server.
7. **Keep interface language independent of conversation content.** Platform copy uses stable message keys and `en` and `zh-CN` dictionaries. The server supplies stable statuses and error codes. A first visit with no preference uses `en`. An explicit choice on the sign-in page takes precedence for that sign-in and is saved on success. Otherwise, sign-in restores the account preference. Switching language while signed in updates the account and may cache the most recent choice for that browser's sign-in page. A switch redraws interface copy while preserving the route, draft, and message data. Replace hard-coded prototype labels individually and keep business data outside the translation dictionary.

## Risks / Trade-offs

- **External services may be unavailable.** Show the actual failure and tool record. Automated tests use controlled responses to cover branches. Initial acceptance also performs a real weather query and a real public README read.
- **A Worker may exit after the model responds.** Commit acknowledged results together with task state. When usage from an external call cannot be confirmed, record it as unknown.
- **Browser demonstration data may mix with the live workspace.** Give the demo and signed-in workspace distinct entry points. The first deployment starts with an empty server database seeded only with the account, workspace, and built-in Agent.

## Migration Plan

Prepare the database, account, and live adapter configuration before enabling the signed-in workspace. Use the same account to verify two threads, language switching, and signing in again. Retain the demo entry point. To roll back the release, disable the Worker and live workspace entry point, keep a database backup, and continue using the local demo.

## Open Questions

The model, weather provider, and Python loop library can be selected when implementing the adapters. They must support the agreed tool outputs, clarifications, and call records.

## Workspace metering and page layout

The API aggregates execution receipts within the SQLite workspace and uses the same type for workspace and single-task results. Cost estimates use an explicitly versioned public price list. Cached and ordinary input are priced separately, with unknown rates and missing usage shown separately. The UI follows the prototype's persistent navigation, breadcrumb, main conversation, and task panel, and shows live usage in the task list and conversation details.

### Task execution log

Each run has its own append-only event sequence. Queue state, route binding, model receipts, and tool receipts commit with their corresponding events in the same SQLite transaction. A request event precedes the call so a failure can be located by execution stage. Model response events expose displayable actions, tool call IDs, known business arguments, and validation results. A tool completion event references its original receipt so the user can expand the result. Existing runs show the available evidence from historical receipts and final status.

### Submission retries, metering, and resumption

The UI allocates a stable ID before sending a submission. Until acknowledged, a retry of the original request in the same tab reuses the ID and parameters. The server deduplicates by workspace and request ID. Request counts use model request events. Receipts are deduplicated by the returned call ID, and priceable receipts are counted separately. Requests are attributed to the requested model and receipts to the model the provider reports. Show the coverage when historical request events are missing. The next run in a child conversation restores messages and tool evidence from the same task's execution records, preserving the time to which each result applies. Restoration reads only the database.

### Execution constraints added after verification

Automatic routing binds the execution version upon success. If routing fails, the original thread retains the incomplete request and candidate snapshot for resumption. When a tool returns, the Worker checks the claim ID and lease validity in the write transaction. A stale receipt can count toward usage but is excluded from model history. GitHub reads validate the user's explicit repository target at the execution boundary. The UI updates both the thread and sidebar from server task status, uses the same token completeness indicator in both views, and retains error codes for retranslation.

Supplemental messages received during execution are stored in arrival order. When the current run asks a question, its pending question takes precedence over queued input on that thread. Other threads remain eligible for a claim. When the matching answer arrives, a single transaction consumes the question and associates earlier supplements with the answer run for the model to process together. The execution log records how each supplement was handled.

Reconcile request and receipt counts for each run before aggregating known tokens. The UI translates historical errors according to the run that produced the message. Task card previews use the same rule.
