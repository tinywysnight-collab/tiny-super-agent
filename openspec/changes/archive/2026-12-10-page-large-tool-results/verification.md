# Re-verification — 2026-12-10

**Passed. Ready for archive.**

All four tasks and the three scenarios in the two requirements passed verification in the primary checkout.

A graph-level regression checks that an inline GitHub file result retains the annotation, resource URI, MIME type and original block structure. For a large result, the Worker exposes pageable source lines and the complete structured result at a separate evidence path. Checkpoint and receipt recovery cover subsequent reads. The isolated API and Worker used local Qwen and a synthetic MCP diff of 4,823 lines. The assistant read later windows of that diff after one remote fetch. The browser showed the saved-result evidence in English and Chinese.

The full backend suite passed 305 tests with 91% coverage. The full browser rerun passed all 60 cases after an earlier Chrome launch failure. Ruff, strict mypy, locked dependency sync, the package build and strict OpenSpec validation passed. Live-model acceptance used isolated test data. No private GitHub PR was modified or exercised.

---

# Previous verification — superseded

Main checkout re-verification on `feature/mcp-and-skills` reproduced PAGE-02 using an actual graph. The model received three lines containing the note, URI and source text. The input annotation priority, resource MIME type and block structure were absent. The failure is in the model-facing representation.

**Verdict: failed on the integrated worktree.** Three tasks are checked and both requirements map to code. The standalone paging branch passed its six focused tests. In the integrated version, PAGE-01 passed with local Qwen and synthetic MCP data: one remote read, a 4,823-line file, grep, a 15-line read starting at offset 3295, and visible English and Chinese log entries.

**Critical — PAGE-02, Structured results keep their meaning.** A real graph with a configured GitHub `get_file_contents` fixture returned an annotated text block plus an embedded text resource carrying a URI and MIME type. The model-visible result retained the two text bodies and URI but lost the annotation, MIME type and block structure. This reproduces on the integrated branch through `src/agentos/deep_graph.py:202`. Business receipts still retain the provider payload. Keep a lossless model-accessible representation of structured blocks alongside the pageable text, and exercise GitHub-specific definitions in the round-trip regression. One of the three delta scenarios fails on the version intended for integration.

Shared checks on the integrated worktree: 300 backend tests passed (90% coverage), 60 Chrome regression cases passed, Ruff, strict mypy, the locked build and strict OpenSpec validation passed.

---

# Verification — Page large tool results

## Scope

Three tasks complete. Both requirements and all three delta scenarios are covered. This change is based on the development version served on port 5184 (3a69d49). The private GitHub review is reserved for the user's acceptance.

## Evidence

| Case | Verification | Outcome |
| --- | --- | --- |
| PAGE-01, review a later hunk | The pre-fix Worker integration test attempted to read offset 3299 of a 4823-line MCP diff and received a one-line file length error. The same fixture now returns the unique value from both grep and the narrow read, retains the original MCP block in the business receipt, and serves a follow-up using the same saved result after a Worker restart. | Passed |
| PAGE-01, inspect evidence | A fresh API and Worker used the local Qwen4-35B-A3B-oQ4e-mtp provider and an isolated HTTP MCP fixture. The request was “Review this PR.” Exactly one remote diff read produced 4823 lines. Qwen searched the saved file and read offset 3298 with limit 16. It reported the multiplication-to-addition error in total.py. One intermediate file read failed and the agent continued. The English and Chinese browser views both displayed the saved event and line count. | Passed |
| PAGE-02, structured values | Graph tests inspected the complete tool message for a structured object, a wheel returning a list of text-like objects and a mixed MCP result containing annotations and image data. The input structures survived a JSON round trip. Short native text and simple MCP text blocks retain physical newlines. The controlled payload suite covers this case. No live mixed-media provider was exercised. | Passed |

## Checks

- Locked dependency synchronization, Ruff, strict mypy and package build passed.
- 282 backend tests passed with 91% coverage. The browser regression suite passed all 59 cases.
- The standard browser acceptance completed with a real model receipt in a fresh database. The additional review exercised real model and filesystem calls against synthetic PR data.
- The OpenSpec strict validator passed. The run log records source receipt IDs, path and read windows. Unrelated private file paths and search text are excluded from saved-result diagnostics.
- The development API returned the new asset on port 5184 and the configured local Worker reported an active heartbeat after reload.

## Limitations

Earlier tool evidence keeps its recorded representation. A fresh remote read exercises the new behavior in an existing thread. The model still chooses which tools to call. The previous private PR's provider timeout was not reproduced or attributed to a single cause.
