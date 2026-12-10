## ADDED Requirements

### Requirement: Manually price a model connection

Administrators SHALL be able to enter optional nonnegative USD prices per million ordinary input, cached input and output tokens. Saving a connection SHALL require no external pricing lookup. Blank means unknown and zero is a valid price.

#### Scenario: Edit an existing connection

- **WHEN** an administrator edits the connection name without changing rates
- **THEN** the rates remain available when reopening the form, and intentionally clearing a rate removes it from the new revision.
