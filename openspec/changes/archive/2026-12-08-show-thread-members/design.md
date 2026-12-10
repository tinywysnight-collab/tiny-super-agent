# Design

## Context

Each task records its creator. `task_members` records which accounts can participate in that task. Invitations already trigger a real-time notification, and the web client rereads the current thread details when it receives one.

## Decisions

- After the existing thread access check, query member account IDs and usernames as part of the same detail read. Mark the creator's entry in the UI. Existing membership records apply directly to historical tasks.
- Group the list, creator label and invite action in a members section for the current conversation. On desktop, place it above the task list in the right sidebar. On narrow screens, include it in the conversation layout. Reuse the existing English and Chinese localization mechanism and invitation dialog.
- Use the existing invitation event to refresh thread details so the other participants who already have the thread open see the same list.
- Give the members, task threads and conversation tree panels separate keyboard-accessible disclosure controls. The view defines the initial state. When it redraws, restore the user's choice for each section. Keep three compact headings in narrow thread views so users can reopen each collapsed section independently.
