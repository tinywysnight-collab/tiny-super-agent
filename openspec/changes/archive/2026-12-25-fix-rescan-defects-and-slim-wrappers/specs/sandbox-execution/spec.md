# Spec Delta

## MODIFIED Requirements

### Requirement: Preserve head and tail diagnostics when truncating large command outputs

When a sandbox command's standard output or standard error exceeds `32 KiB`, the runner SHALL apply streaming lookahead credential redaction across incoming chunks before slicing head and tail buffers so secrets spanning the truncation boundary are scrubbed, retaining leading context, an explicit middle-truncation marker, and trailing diagnostics within `32,768` UTF-8 bytes.

#### Scenario: Capture both command startup header and final traceback from an oversized log

- **WHEN** an authorized sandbox command emits credentials both in its startup banner and straddling the `12 KiB` head truncation boundary, followed by over `64 KiB` of log lines and a final failure traceback
- **THEN** the returned stream reports `truncated=true`, redacts both the startup credential and the boundary-spanning credential without leaking trailing token characters, includes the middle-truncation marker and final traceback lines, and stays within `32,768` UTF-8 bytes.
