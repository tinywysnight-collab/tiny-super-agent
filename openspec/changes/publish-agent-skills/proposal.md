## Why

Agent authors need to reuse a procedure across assistants. Publishing a text skill lets an administrator review the procedure once and authors choose when to use it.

## What Changes

- Preview and publish one text skill per ZIP in the web workspace.
- Select released skills when creating or editing an Agent.
- Let the executing Agent read its selected instructions and references on demand. Keep existing threads on their saved releases.

## Capabilities

### New Capabilities

- `workspace-skills` covers publication, version selection and on-demand reading by a Worker.

## Impact

The API, workspace UI and Worker share a SQLite release catalog. The existing plugin administrator manages publication. Existing Agents start with an empty selection.
