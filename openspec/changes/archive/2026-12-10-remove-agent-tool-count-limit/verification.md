# Verification

Both specified scenarios passed in Chrome against a fresh SQLite database and the actual API. The workspace catalog contained 46 controlled MCP definitions. TC-01 selected all 46 in the editor, saved, reopened and compared every checked identifier. TC-02 deselected 29 in the editor, saved and reopened, and compared the remaining 17 identifiers.

The API regression reproduced HTTP 422 before the implementation. With the constraint removed, both save operations succeeded and a fresh Agent list request returned each exact selection. The edit incremented the version. Existing tests for unknown and unavailable tools passed.

Locked dependency sync, Ruff, strict mypy, package build and all 270 pytest cases passed. Core coverage was 90%. The repository browser acceptance ran against the same isolated API and Worker using the local Qwen model. The general Agent completed its task with a model receipt and zero business tool calls. The save scenarios exercise configuration persistence, and do not invoke the 46 catalog tools.

Strict validation of the change passed. No outstanding findings.
