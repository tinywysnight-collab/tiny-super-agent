# Workspace access delta

## ADDED Requirements

### Requirement: Invitation submission feedback

The workspace MUST update the invitation dialog according to the result and display feedback in the current interface language.

#### Scenario: Continue the original conversation after a successful invitation

- **WHEN** the creator submits an invitation from the thread and the server confirms the specified member has access
- **THEN** the invitation dialog closes automatically. The creator stays in the original thread, sees a success message that includes the invited username, and can continue the conversation.

#### Scenario: Correct the username after a failed invitation

- **WHEN** the creator submits a sign-in username that does not belong to this workspace
- **THEN** the dialog stays open with the entered username and shows the reason, allowing the creator to correct the username and submit again.
