## MODIFIED Requirements

### Requirement: Save Agent model selections across editor revisions

The Agent editor SHALL submit only supported definition fields when an administrator changes the model.

#### Scenario: Save a model against the deployed Agent definition API

- **WHEN** an administrator switches an existing Agent to another model connection or restores the workspace default while the API exposes the supported Agent definition fields
- **THEN** saving succeeds, reopening the editor shows the selected model, and unrelated settings are preserved.
