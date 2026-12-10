## Context

Deep Agents already provides a checkpoint-backed filesystem, automatic result eviction and scoped file tools. The application controls the text sent to that middleware and the evidence exposed in a thread.

## Decisions

Keep the original provider response as the business receipt. Present plain text and simple MCP text blocks with native newlines. Keep structured and mixed payloads lossless. On successful framework eviction, record the generated virtual path, call ID and line count. Use the same path to correlate later read or search receipts. Only report paths recorded as saved results for this task. Omit search terms, arbitrary private paths and file contents from these diagnostics.

The model chooses its next action. Its result notice should encourage using the saved copy. No repository checkout, review-specific platform prompt, permission change, model timeout change or automatic remote retry is required.
