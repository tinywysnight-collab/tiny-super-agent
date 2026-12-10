## MODIFIED Requirements

### Requirement: View the members of the current thread

The workspace MUST show participants the members of the thread they have open, identify its creator, and provide the creator with an invitation action with a leading icon in the same section. The list reflects actual memberships, including members who have yet to post.

#### Scenario: View members and the creator on desktop

- **WHEN** the creator or an invited member opens a thread
- **THEN** the thread members' usernames appear below the top navigation and above the right-hand Task threads list, with the creator clearly identified. Only the creator sees the invite button with a leading icon in the member section.

#### Scenario: Update the member list after an invitation

- **WHEN** the creator successfully invites a colleague to the current thread
- **THEN** participants who already have the thread open see the new member without refreshing. Inviting the same person again leaves a single list entry. Other workspace accounts that have not been invited are absent from the list and cannot read it.

#### Scenario: View members on a narrow screen

- **WHEN** the user opens a thread they can access on a narrow-screen device
- **THEN** the creator and members are available in the current conversation through the Task threads button on phones and directly on wider screens. The creator can invite colleagues from the same member section.
