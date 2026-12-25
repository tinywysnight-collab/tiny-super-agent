# Spec Delta

## ADDED Requirements

### Requirement: Validate presentation XML safely and accept template-independent printer settings

When validating sandbox-produced `.pptx` archives, the platform SHALL parse all `.xml` and `.rels` members with DTD, entity, and external-reference processing disabled, enforce decompressed byte budgets via bounded streaming reads rather than archive header sizes, and accept bounded non-executable printer-settings parts referenced by the package without requiring a single hardcoded template digest.

#### Scenario: Export a presentation with non-default printer settings and reject XML entity payloads

- **WHEN** a sandbox command generates a valid `.pptx` deck containing a bounded `ppt/printersettings/printersettings1.bin` from a non-default slide template, and separately outputs a `.pptx` containing a `<!DOCTYPE>` / `<!ENTITY>` XML payload or forged uncompressed header size
- **THEN** the valid `.pptx` passes verification and exports cleanly, while the XML entity payload and forged archive size are rejected without entity expansion or unbounded memory allocation.
