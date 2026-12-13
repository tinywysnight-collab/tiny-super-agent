# Proposal

## Why

One delegated experiment used 5.46 million input tokens across separate runs. A later review of PR #2 hit two summary timeouts and held estimated input for three rate-limited requests, leaving less room for evidence collection.

## What Changes

- Share input admission across a native dispatch, its isolated or configured children and the final synthesis. Protect room for the final answer and risk checks.
- Let isolated Workers consult already authorized immutable observations without reissuing live reads.
- Stream native semantic summaries on the active model with separate limits for initial output, a pause in output and total elapsed time. Keep recoverable evidence if a summary fails.
- Check the shared allowance for the summary and the next collection request together. Release estimates for explicit pre-generation HTTP 429 rejections and retain estimates when usage is uncertain.
- Reassess PR #2 under the same 1,500,000 input tokens. Compare successful summaries, observed source coverage, automatic revisions and independently checked findings.
- Retain independent per-run guards, billing, grant checks and optional delegation.

## Capabilities

### Modified Capabilities

- `task-conversations` — control context and evidence costs across delegated work.

## Impact

Changes native Worker admission, history, saved receipt access and internal SQLite accounting. Existing Agent limits supply defaults. No provider-specific heuristics, new product controls or changes to the default rollout.
