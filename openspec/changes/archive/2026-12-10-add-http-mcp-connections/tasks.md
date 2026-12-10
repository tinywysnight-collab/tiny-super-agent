# Tasks

Use the [manual end-to-end cases](testcases.md). Start each behavioral change with a failing test that demonstrates the missing behavior.

## 1. Register remote tools

- [x] 1.1 Add the workspace server and tool catalog migration, administrator-only management endpoints and async Streamable HTTP discovery. Verify pagination, independent tool IDs, HTTPS handling, and denied management requests with a controlled server. See MCP-01.
- [x] 1.2 Add the localized management form and refresh action. Supply the loopback acceptance fixture, document its startup and verify discovery on a running Worker deployment. See MCP-01 and MCP-03.

## 2. Configure and execute MCP tools

- [x] 2.1 Extend catalog validation and both Agent forms to select tools by server. Test independent version grants, unsupported IDs and existing versions without MCP selections. See MCP-02.
- [x] 2.2 Adapt the existing business tool path for async MCP calls and receipts. Verify enabled tools reach the correct server, disabled tools never do, child grants stay local and the public README flow still passes. See MCP-02, MCP-03 and MCP-07.

## 3. Manage personal connections

- [x] 3.1 Persist encrypted credentials by workspace, server and user, resolve personal bearer tokens for discovery and calls, and document key provisioning. Verify repository denials and sanitized receipts across two accounts. See MCP-03.
- [x] 3.2 Implement OAuth discovery, preconfigured clients, PKCE, session-bound callbacks, refresh and disconnect. Exercise mismatched and consumed state, expired grants and concurrent disconnect in controlled tests. Document callback setup for GitHub. See MCP-05, MCP-06 and MCP-08.

## 4. Connect from a conversation

- [x] 4.1 Deliver bilingual first-entry choice, remembered viewing preference and connect, disconnect and reconnect controls. Test membership, historical messages, live updates, posting and return navigation in independent browser sessions. See MCP-04 and MCP-05.
- [x] 4.2 Persist a requester-bound authorization wait before releasing a Worker. Resume through the existing queue and checkpoint on consent. Test refusal, duplicate callbacks, Worker replacement and delegated identity under a different thread owner. See MCP-05, MCP-06 and MCP-07.

## 5. Track pull requests and approve work

- [x] 5.1 Add bilingual personal Sync and Execution connection settings, purpose-scoped credential lookup, refresh and disconnect. Test independent secrets for a single member and disallow cross-purpose fallback. See MCP-09.
- [x] 5.2 Add tracking from Router or the task publishing UI, reusing an existing tracked PR in the session. Implement persistent scheduling, GitHub read adapters, incremental ingestion and provider delays. Verify immediate sync, a built-in tool available on every Agent, a one-minute default, explicit changes and preservation when the argument is omitted, deduplication, independent comment-feed cursors and Worker handoff. Document the GitHub Sync credential setup. See MCP-10.
- [x] 5.3 Provide the paused-sync card and atomic takeover using a current member's own Sync connection. Test lost access, failed candidates, simultaneous claims and cursor-based catch-up with two tasks. See MCP-11.
- [x] 5.4 Add source-linked approval cards, manual referral, ignore and one-time authorized dispatch. Test delegated execution identity, external write approval, connection expiry and provider denial. Preserve the approver's Execution identity when a teammate answers an ordinary clarification. Exercise bilingual actions and document the acceptance fixture controls. See MCP-12.

- [x] 5.5 Identify each thread message sender, distinguish compact PR sync events from attributed comments and clarify review controls and expand the latest record by default and provide three-line previews for earlier long assistant replies in thread messages and parent-side delegated task cards in both locales. Show live run progress above the thread composer. See MCP-13.

## 6. Verify the integrated workflows

- [x] 6.1 Run repository checks and browser journeys on a fresh workspace with a replacement Worker. Exercise GitHub OAuth, PAT and PR tracking on a disposable repository, recording live results separately from fixture checks or external blockers. See MCP-01 through MCP-12.

## Workflow follow-up

- During verify, reconcile this guide with the delivered UI and commands. After a pass, copy the complete casebook to `testcases/add-http-mcp-connections.md`, check byte equality and link it from `testcases/README.md`.
