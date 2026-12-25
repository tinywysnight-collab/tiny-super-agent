# Spec Delta

## ADDED Requirements

### Requirement: Preserve head and tail diagnostics when truncating large command outputs

When a sandbox command's standard output or standard error exceeds `32 KiB`, the runner SHALL mark the stream truncated and retain both the leading output context and the trailing diagnostic lines separated by an explicit middle-truncation marker, redacting credentials while keeping the returned UTF-8 payload at or below `32,768` bytes.

#### Scenario: Capture both command startup header and final traceback from an oversized log

- **WHEN** an authorized sandbox command emits a startup banner containing a configured credential, more than `64 KiB` of intermediate log lines, and a final failure traceback at the end of output
- **THEN** the returned stream reports `truncated=true`, redacts the credential in the leading section, includes the middle-truncation marker and the final traceback lines at the tail, and stays within `32,768` UTF-8 bytes.
