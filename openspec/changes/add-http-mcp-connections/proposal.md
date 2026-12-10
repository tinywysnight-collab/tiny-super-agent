# Proposal

## Why

Teams want to configure one Agent to work with remote systems such as GitHub. A teammate should be able to follow a shared review without a GitHub account, while each fresh read or write uses the authority of the person who requested it.

## What Changes

- Let the plugin administrator register Streamable HTTP MCP servers and discover individual tools. Support anonymous access, personal bearer tokens including GitHub PATs, and per-user OAuth.
- Offer those tools in the Agent creation and editing forms. Bind selections to Agent versions and attribute calls to the executing task and run.
- Let an invited member choose between viewing the thread and connecting GitHub on first entry. Remember the choice, show connection controls, and preserve shared history.
- Persist pending authorization independently of a Worker so another Worker can finish the request in its original thread.
- Let a publisher track a PR in its thread. Every Agent has a built-in tracking tool. Sync immediately and default to one minute. An explicit request in chat can set or update the interval.
- Let one member configure separate Sync and Execution credentials. Poll with the publisher's Sync connection until a member takes over a paused tracking task. Route external requests to an approval card before running them under the approver's Execution connection.

## Capabilities

### New Capabilities

- `http-mcp-connections` covers remote tool discovery, purpose-specific credentials, polling tracked PRs, sync takeover and approval of external requests across Workers.

### Modified Capabilities

- `agent-configuration` covers individually selected MCP tools, their versioned execution and their relationship to the existing public README tool.

## Impact

The FastAPI service, SQLite store, Deep Agents business tool adapter, live bilingual workspace and acceptance suite gain MCP support. The first integration target is GitHub's remote MCP server. Skill publishing and local process transports are separate work.
