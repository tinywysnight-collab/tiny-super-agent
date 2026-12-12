## Why

A directory-specific review fetched both file patches and the entire diff of the same pull request. Unrelated patch text accumulated across model turns.

## What Changes

Expose an optional directory filter on the configured GitHub PR read tool. Return matching patches with upstream pagination information. Teach the reader to use these patches directly and report coverage.

The same review must also handle long evidence, slow model generation and individual file-read failures. Keep searchable patches and compact previous reads, consume streamed model output, reuse MCP sessions within an authorization boundary, and resume a partial review from its missing evidence.

## Capabilities

### Modified Capabilities

- `task-conversations` supports directory-scoped evidence, bounded model context, long-running model streams, metered MCP session reuse and recoverable file reviews.

## Impact

The GitHub MCP adapter, Worker model transport, thread evidence and execution log are affected. Existing workspace connections, review approvals and model accounting remain applicable.
