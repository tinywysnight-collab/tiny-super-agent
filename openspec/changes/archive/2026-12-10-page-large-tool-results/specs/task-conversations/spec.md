## ADDED Requirements

### Requirement: Pageable tool evidence

The Worker SHALL preserve physical lines in plain text and simple MCP text results for model access. Stored business receipts SHALL retain the original provider payload.

#### Scenario: Review a later hunk

- **WHEN** an enabled tool returns a multi-line diff above the framework eviction threshold
- **THEN** the agent receives a saved-result path and can search or page that file to inspect later hunks in the same thread

#### Scenario: Structured results keep their meaning

- **WHEN** a tool returns structured or mixed content
- **THEN** the model-facing representation preserves all fields and the receipt retains its original shape

### Requirement: Saved tool evidence in the execution log

The thread SHALL record successful result offloads and correlate reads and searches of that evidence with the originating call. Diagnostics SHALL omit file contents, search text and unrelated private paths.

#### Scenario: Inspect use of saved evidence

- **WHEN** a result is saved and the agent searches it or reads a page
- **THEN** the execution log identifies the source result, virtual path, saved line count and the requested read window where specified, with the operation status
