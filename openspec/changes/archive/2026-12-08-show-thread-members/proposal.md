# Proposal

## Why

In a shared thread, message history alone cannot tell people who has permission to participate. Colleagues who have yet to post do not appear in the conversation. Users need to identify the creator and members before continuing the discussion and invite colleagues from the same place.

## What Changes

- Show the member list in the current thread and identify its creator. When an invitation succeeds, participants who already have the thread open see the update.
- Move the invite button, with a leading icon, into the members section. On desktop this section sits below the navigation and above the right-hand Task threads list. Narrow screens provide the same information and action in the current conversation.
- Allow the members, task threads and conversation tree panels to collapse independently. Expand members when first opening a thread and Task threads when first opening Router. Real-time updates and language changes retain the user's choices.

## Capabilities

### Modified Capabilities

- `workspace-access` adds a member list visible to thread participants and an invite action for the creator.
- `task-conversations` defines each sidebar section's default expanded state and behavior.

## Impact

Update the access-controlled thread details, the English and Chinese workspace UI, and the API and browser acceptance checks.
