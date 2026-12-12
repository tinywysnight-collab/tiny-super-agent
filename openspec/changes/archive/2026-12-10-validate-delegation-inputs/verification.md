# Formal verification — 2026-12-10

Main checkout re-verification on `feature/mcp-and-skills` passed. Local Qwen received a denied delegation, created zero children, read the synthetic PR diff once, and paged ten saved lines at offset 3300 to complete the review. Both localized log views passed. The main checkout also passed all 300 backend tests (90% coverage), 60 browser cases, Ruff, strict mypy, the locked build and strict OpenSpec validation. The published manual matches the change-local casebook.

**Verdict: passed, ready for archive.** Three of three tasks complete. One requirement and both scenarios map to `src/agentos/delegation.py:20` and the parent continuation in `src/agentos/deep_execution.py:415`. The transaction checks the batch before creating children. Controlled tests cover self-contained child work, unavailable tools, missing personal grants and a disconnect before commit.

The fresh local-Qwen acceptance exercised the negative path: the log recorded `delegation_parent_file`, zero children, one remote diff read, and successful parent grep and paging of the 4,823-line diff. The parent finished the review. The saved-result log rendered in both English and Simplified Chinese. The positive self-contained assignment was covered by controlled Worker tests. Code and design agree on the authorization boundary. No outstanding findings for this change.

Shared checks on the integrated worktree: 300 backend tests passed (90% coverage), 60 Chrome regression cases passed, Ruff, strict mypy, the locked build and strict OpenSpec validation passed.

---

# Verification — Validate delegation inputs

## Summary

All three tasks and both acceptance scenarios passed. No outstanding implementation blocker.

## Cases

- **DEL-01:** Before the fix, each negative test produced an awaiting-children parent. After the fix a batch with a missing tool, a missing requirements declaration or a parent saved-result path creates zero child threads. The original graph resumes with the reason, retains filesystem access, reads its evidence and completes. The two-assignment test also proves that the otherwise valid first child is not queued.
- **DEL-01, authorization:** A peer grant cannot satisfy the ordinary request author. An approval-bound dispatch uses the approver. An expired grant without refresh, a disconnected credential and an inactive catalog entry are rejected. A disconnect between preparation and commit creates zero children. The existing private-tool fixture also covers provider refusal at invocation after a valid local grant.
- **DEL-01, real model:** An isolated API and Worker used local Qwen and a test HTTP MCP server. With General Agent configured as a delegate, Qwen attempted the file handoff. The log recorded delegation_parent_file and zero children. The parent accessed the 4,823-line diff using grep and narrow reads, and completed its review after one remote diff fetch. The standard clean-workspace live acceptance also passed. The original private PR was not retried because the member cancelled the previous review.
- **DEL-02:** Controlled Worker tests exercised self-contained writing assignments using an empty tool list and completed parent synthesis. The stored child retained its own tool configuration. This positive case used a controlled model, not a second live provider call.

## Checks

Locked dependencies, Ruff, strict mypy, packaging and OpenSpec strict validation passed. All 287 backend cases passed with 91% overall coverage. The 59 existing browser cases passed, plus the new English and Simplified Chinese test of the retained-work event. The daily API served the updated asset and the local Worker reported an active heartbeat.

## Scope

The runtime checks declared tool requirements and concrete parent saved-result references. Repository-specific provider decisions remain authoritative when the tool is called. This release does not mount a parent's filesystem or add an artifact-sharing mechanism.
