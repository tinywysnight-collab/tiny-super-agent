# Re-verification — 2026-12-10

**Passed. Ready for archive.**

All seven tasks and the eleven scenarios in the five requirements passed verification in the primary checkout.

- The outbound history projection now applies the 24,000-character evidence budget to searches from the evidence directory itself and its normalized paths.
- A successful numbered PR read binds the repository and head without requiring a pasted URL. After a replacement Worker resumes the same revision, it retries the missing file B and reuses A and C. A regression also switches PR numbers within one repository and checks that the old revision does not carry over.
- A controlled remote comment ledger tests a lost write response followed by different comment text. The two requests resolve to their own IDs, 42 and 43. Reconciliation also covers an existing database row without a payload digest.
- The isolated API and Worker used local Qwen and a synthetic mixed-directory PR. One scoped call returned the source change and the assistant completed its review. The streaming timeout regression uses a scaled idle interval. This run did not measure live GitHub review latency or repeat the manual twelve-second timing variant.

The full backend suite passed 305 tests with 91% coverage. The full browser rerun passed all 60 cases after an earlier Chrome launch failure. Ruff, strict mypy, locked dependency sync, the package build and strict OpenSpec validation passed. Live-model acceptance used isolated test data. No private GitHub PR was modified or exercised.

---

# Previous verification — superseded

Main checkout re-verification on `feature/mcp-and-skills` reproduced all three critical findings below. The directory grep replayed 50,000 characters. In the short-PR-name fixture the initial reads had no revision and the replacement Worker fetched A, B and C. In the local publication ledger, the second comment received confirmation ID 42 for the first comment. All probes used synthetic inputs.

**Verdict: failed on the integrated development worktree.** All six tasks are checked and all five requirements map to code. Directory filtering, streaming and run-local MCP reuse pass their focused scenarios. Three additional checks reproduced failures in the evidence budget and partial-review/publication requirements.

| Priority | Case and observation | Repair and regression |
| --- | --- | --- |
| Critical | TC-03. Ten 5,000-character grep results rooted at `/large_tool_results` (a directory) retained 50,000 characters in the outbound projection. The documented budget is 24,000. The path check only matches descendants with a trailing slash. | Recognize the evidence root and its normalized directory forms in `src/agentos/deep_model.py:80`. Exercise repeated directory searches alongside file-window reads and assert the outbound budget. |
| Critical | TC-06. Start a fresh thread with “Review demo/sample PR #1”. Have the PR reader return the head before reading A, B and C. B fails, all three reads omit the ref, the first reply omits the gap, and a replacement Worker fetches A, B and C again. The full-URL variant passes. | Bind the repository, PR and revision from a successful current-run PR read. Persist gaps under that binding and verify a same-head continuation fetches B only. See `src/agentos/review_progress.py:32` and `src/agentos/deep_execution.py:198`. |
| Critical | TC-06. After a write of comment A loses its response, submit distinct text B to the same target and reconcile against a ledger containing only A. The call for B returns `publication_confirmed` with A's ID. | Bind reconciliation to the original logical write and payload. A distinct operation must retain its own outcome. Cover both same-body retry and new-body publication in `src/agentos/pr_publications.py:19`. |

The repository tests for those cases used an explicit PR URL, file-specific search windows and a retry with the same body. Focused variants used in-memory transports and temporary workspaces. TC-04 and TC-05 use controlled loopback tests and the previously recorded live-model evidence. The private PR was not contacted. Re-run these three cases and the related PAGE-02 regression before archive.

Shared checks on the integrated worktree: 300 backend tests passed (90% coverage), 60 Chrome regression cases passed, Ruff, strict mypy, the locked build and strict OpenSpec validation passed.

---

# Verification

- The focused regression initially failed because the GitHub reader did not advertise review_directories. It now passes discovery, scoped file and diff reads, component boundaries, missing patches, continued pagination, multiple directories and an unscoped read.
- The full Python suite passed (288 tests, 91% coverage). Ruff and strict mypy passed. Both distributions built successfully from locked dependencies.
- A fresh API and Worker with the local Qwen model passed the browser acceptance baseline. A second task asked in Chinese to review only src/ on a synthetic mixed-directory PR. The model supplied the optional scope, the receipt contained src/check.py and excluded the documentation patch, and the completed reply named the source file.
- An offline replay of the first page of the actual PR retained all 20 matching patches out of 100 files and signaled a second page. Returned text contained 66,536 characters versus 318,354 in the original serialized receipt. This comparison measures evidence size, not end-to-end latency.

## Scope of the previous verification

The results above cover TC-01 and TC-02. The original verification preceded implementation of TC-03 through TC-06. Run 831cc37d established the regression baseline: the eleventh successful MiniMax-M4 response reported 149,879 input tokens, the twelfth request reached a read timeout after 150.1 seconds, and 21 remote operations took 170 seconds end to end. These measurements do not isolate handshake time or reveal the input size of the failed request.

## Apply regression evidence for TC-03 through TC-06

- TC-03: The graph saved a multiline GitHub result, retrieved a late marker by line, and preserved the original tool receipt. Replaying older windows retained retrieval coordinates within the 24,000-character evidence allocation. A graph restored from failed-run evidence recovered the late hunk.
- TC-04: Loopback SSE completed with data arriving across a total duration longer than the socket read timeout. Separate runs distinguished first-data timeout, idle stall, and premature EOF. Interleaved tool-call fragments and a final usage-only event assembled correctly. Existing JSON response fixtures passed.
- TC-05: The session lifecycle regression reused one client under unchanged credentials and opened fresh clients after credential rotation and for another member in a new run. The integration suite exercised the MCP protocol over loopback.
- TC-06: With a controlled model and PR, a failed B read left an explicit gap while A and C completed. A replacement Worker fetched only B at the same head and fetched fresh evidence on a changed head. The publication fixture denied a write, then accepted a retry and lost the receipt. A later lookup found the original comment and verified one external write.
- The full Python suite passed (300 tests, 90% total coverage). Ruff, strict mypy and the locked build passed. A local Qwen model completed the isolated acceptance baseline and a directory-scoped review against a synthetic MCP PR.
- These are Apply results. A full private PR replay and production latency comparison were not performed.
