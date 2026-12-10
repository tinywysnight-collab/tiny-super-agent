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
