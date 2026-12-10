## Context

Currently, `agents.id` is the stable primary key and tasks already reference `(agent_id, version)`. The name is stored in `versions.name`. Every save through the editing endpoint creates a version, and task queries read the name from the bound version. Some UI log views fill in older ID-only events using the current displayed name.

## Goals / Non-Goals

A rename updates workspace metadata. The model, instructions and tools form the execution configuration. Keep the existing editing permissions, name length constraints and support for duplicate names. Use existing messages and events to check historical names. See the [proposal](proposal.md) for scope.

## Decisions

1. Add the current display name to `agents`. Populate it when initializing the General Agent and when creating an Agent. Keep `versions.name` as a snapshot taken when each version was created for reading older databases and historical records. Looking up history through a mutable alias would return the wrong Agent if a name were reused.
2. Reuse the existing editing form. A name-only edit sends the name field to `PATCH /api/agents/{id}` and updates only the current name. Keep accepting complete definitions through `PUT /api/agents/{id}` for compatibility. In one short transaction, validate the workspace, name and configuration and compare the instructions, model and set of business tools with the latest version. If execution settings change, create one version and save the name in the same transaction. If the configuration is equivalent, update only the current name. Roll back the whole save on failure. Retrying the same rename creates no extra version.
3. Read the current name in the Agent list, task list, Router cards, candidates and thread headings. Task resumption, a selected candidate and an automatic dispatch awaiting retry still use the ID and stored version. Resolve manually typed @ mentions by current name. A selected mention still present in the user's UI draft retains its selected ID.
4. New routing logs record the ID, version and display name at selection time. Render the original snapshot when a historical record has one. When a record contains only an ID, show the information known at the time (at least the ID). Preserve the original body of each user message.

## Risks / Trade-offs

- **Existing databases with multiple versions.** In the same migration transaction, backfill the current name from the highest version number of each Agent, only for unmigrated data. A second initialization must preserve the user's newly assigned name.
- **Concurrent editors.** Compare and write in the same SQLite write transaction. The client identifies a name-only edit from the values present when the form opened and submits just the name, so a stale form cannot overwrite the configuration another editor just published.
- **Old binaries insert into `agents` by column order.** The new version specifies column names explicitly. Keep a database backup before upgrade and use a copy matching the original program when rolling back.

## Migration Plan

Run the migration twice on a test database copy with multiple versions and a task awaiting an answer. In the UI, rename the Agent, resume the original task and inspect the logs. Hand over an empty test workspace after both changes pass acceptance, as described in the [engine integration proposal](../2026-12-09-integrate-deep-agents-worker/proposal.md).
