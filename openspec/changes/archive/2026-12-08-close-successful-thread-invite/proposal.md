# Return to the conversation after a successful invitation

## Why

After an invitation takes effect, the dialog still shows an empty input and an enabled Invite button. Users have to dismiss it before continuing the conversation.

## What Changes

- When the server confirms success, close the dialog and show a confirmation naming the invitee in the thread where the invitation originated.
- If the invitation fails, explain why in the dialog and keep the entered value so the user can correct it.

## Capabilities

### Modified Capabilities

- `workspace-access` defines what users see after submitting an invitation.

## Impact

Update invitation feedback in the workspace UI and its browser acceptance cases.
