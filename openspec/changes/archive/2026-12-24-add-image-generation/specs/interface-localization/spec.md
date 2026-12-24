# Spec Delta

## ADDED Requirements

### Requirement: Localize image connection controls, inline image previews, and download actions

The workspace UI SHALL localize Model Connection `kind` (`Chat` vs `Image generation`), Agent `image_model_connection` and `max_image_calls` controls, `generate_image` status/error notices, and exported thread image preview cards (zoom and Download actions) in English and Simplified Chinese. Switching languages MUST update system labels in place while preserving unsaved form inputs, active threads, unsent drafts, open previews, and filenames.

#### Scenario: Switch languages while configuring an image connection and previewing an exported image

- **WHEN** an administrator edits a `kind="image"` connection and an Agent's `image_model_connection` with unsaved changes, and a thread member opens an exported PNG's zoom preview with an unsent reply draft while switching between English and Simplified Chinese
- **THEN** connection purpose badges, Agent image-model labels, preview/close/download controls, and image-limit error notices switch immediately to the selected language while preserving unsaved configuration fields, the open image preview, original filenames, and the unsent draft.
