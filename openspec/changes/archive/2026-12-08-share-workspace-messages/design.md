# Design

## Context

The web client submits over HTTP. The API and independent Worker both write messages and run events to SQLite. The original UI polled for the task list and the entire conversation. Existing single-user databases record the task creator, but user messages lack an author.

## Decisions

- **Identity and authorization.** A local administrator adds a separate account using `agentos add-member <username>`. The creator and explicitly invited users form the task's participants. The creator invites a colleague by username in the thread, and the invitation takes effect when submitted. One access rule applies to lists, details, replies, invitations, statistics and real-time subscriptions. The creator can invite only accounts in their own workspace.
- **History and authorship.** New messages take their author from the authenticated session. The list and thread display the actual username. User messages in existing single-user data belong to the original task creator. Inviting the same person again or retrying the same submission under the same account reuses the original record.
- **Cross-process updates.** Committed run events let the API discover questions and results written by the Worker. WebSocket version notifications respect the authenticated session's visibility. Inviting someone to an older task also produces a new notification. On first connection, reconnection and version changes, the client reads the current page's persisted state over the existing HTTP endpoints. There is one stored copy of each message.
- **Window state.** WebSocket notifications update Router, the task list or the open thread. Each window retains its own draft, input focus and expanded diagnostics. The UI displays messages in server order. Separate accounts log in through separate browser sessions.

## Migration Plan

Add membership and message-author identifiers incrementally to the existing SQLite database. Existing tasks remain owned by their original creators and become visible to another member only when invited. The workspace administrator can add a second account after the upgrade. Keep the existing independent Worker deployment.

## Scope

Design invitation acceptance, role management and collaborative draft editing separately. This change shares successfully published tasks and thread messages.
