## Context

The model chooses tool arguments from the request. A user can choose different directories on each review.

## Decisions

Expose review_directories only on the configured GitHub pull_request_read tool. Strip the local option before sending upstream. For scoped diff or file reads use get_files, match repository path components, and format matching patches with physical newlines. Compute the next page from the upstream page size before filtering. Retain files with missing patches as explicit coverage gaps. Existing authentication and approval checks apply.

## Verification

Replay mixed directories, an empty matching page with a continuation, missing patch text and an unscoped call. Inspect a locally saved real PR response without contacting its provider.

## Review evidence and context budget

Keep the business receipt and a separate model-facing view. For both scoped and unscoped GitHub file pages, render filenames and decoded patch lines. Pretty-printing the JSON envelope alone leaves newlines inside patch strings escaped. Store large views once in thread-local evidence. Track the reviewed commit, file, line windows, findings and coverage gaps. Carry a bounded allocation of evidence text into each request. Replace older windows with retrievable references while preserving tool-call/result pairing. The implementation must document the budget and its unit before testing it. Measure evidence separately from instructions, tool schemas and conversation text.

## Streaming model responses

Use SSE for supported OpenAI-compatible agent completions. The Worker assembles content and provider-required continuation fields in memory and groups tool-call fragments by choice and tool-call index. Dispatch only after successful stream completion and argument validation. Record usage once when reported, including a usage-only final chunk. Preserve unknown usage on interruption. Log time to first data and time of last data, duration and failure stage. Keep credentials and private model reasoning out of user-visible logs. Preserve existing compatible non-streaming connections. An idle read deadline can still expire before the first bytes or during a stall. This change does not require live token rendering in the browser.

## MCP lifecycle and recovery

Reuse one initialized session per run, server and effective credential identity/revision. Close it on completion, interruption or credential change. Preserve the existing execution order and approval identity. Record initialization and tool-call durations separately. Verify improvements by counting initializations and measuring both components.

For each read-only file operation, retain success or failure evidence against the reviewed revision. Continue independent reads after a recoverable file error. Persist gaps and findings so another Worker can continue in the same thread. Pause for the authorized member on credential failure. Treat an interrupted write with unknown outcome as pending reconciliation. Check the external state before issuing another write.

The provider projection budgets 24,000 Unicode characters of replayed review evidence per request, excluding compact retrieval coordinates, conversation text and tool schemas. MCP graph results over 6,000 characters go into the thread filesystem. Retain original content in business receipts. References include the file and requested window.

Directory-wide evidence searches share the file-window budget. A successful PR reader call can bind the current review to its repository and PR number within the same run. A change of target or head invalidates the prior file selections. A pending comment stores a digest of the submitted body and reconciliation checks the body and marker against the external comment. Older pending rows use the external body and marker for confirmation.
