# Verification report — scoped execution instructions

Verified on 2026-12-10 using isolated databases, separate API and Worker processes, and loopback MCP services. All PR writes targeted the disposable provider. The existing workspace was not restarted.

| Dimension | Result |
| --- | --- |
| Completeness | Three added requirements across two capabilities. Six scenarios mapped to five manual cases. |
| Correctness | Both model-facing execution paths checked. Live model replies compared with tool receipts and provider state. |
| Coherence | The platform contract is provider-neutral. Agent instructions remain version-bound. Skills load on demand. MCP guidance follows the server and selected tools. Existing approval and execution identity checks remain in force. |

## Implementation mapping

- Compose execution guidance by owner — `src/agentos/runtime.py` defines shared guidance and the individual built-in descriptions. `src/agentos/deep_execution.py` provides separate skill names and release metadata. `tests/test_scoped_instructions.py` inspects both model payloads. The existing skill upgrade, wheel, delegation and saved README regressions passed.
- Execute and report the requested operation within its authority — `src/agentos/pr_actions.py` checks approved review scope. `src/agentos/mcp_connections.py` checks bound grants, execution identity and MCP tool errors. The integrated Worker regression in `tests/test_mcp_connections.py` checks rejected and successful receipts, tool visibility and thread-only reads.
- Scope discovered MCP guidance to its server — discovery reads the optional initialization instructions, writes guidance and tools in one catalog transaction, and attaches guidance to its originating tools. Existing server rows require no backfill. An inactive tool on an older Agent version is excluded from the model's tools. Refresh, omission, replacement, server isolation and removal have regression coverage.

## End-to-end results

These five cases exercised the running product through its authenticated API with the local Qwen model. The independent browser baseline used GLM. No case depended on merging a real GitHub PR.

| Case | Outcome and evidence |
| --- | --- |
| INS-01 | Qwen read the selected inventory skill by name, called the East lookup for P-17, reported 12 units and used the configured Agent closing. |
| INS-02 | Weather and public README calls produced separate receipts. The reply reported Shanghai's observed 7.2 °C, local time and conditions and cited Flask's complete README. That snapshot contains a run example and no pip installation command. The saved follow-up reused the snapshot. A separate diff receipt in the same thread supported the changed filename billing.py. |
| INS-03 | The review produced read and diff receipts with the fixture PR still open. The explicit merge in the same thread produced one successful merge receipt, a matching reply and a merged provider state. |
| INS-04 | A requested merge using a read-only credential produced a failed merge receipt and provider denial with the PR open. On a version lacking the merge tool, a selected skill was read successfully and the reply explicitly reported the unattempted merge. The PR remained open. A new version with an enabled tool and working write credential merged it. |
| INS-05 | East alone received E-17. Selecting both servers produced E-17 and W-17 at their respective endpoints. After changing and clearing East's startup guidance, subsequent calls used NEW-17 and the explicitly requested P-17. A captured model-payload regression also checks that West's instructions are absent with only East selected. |

## Checks and observations

- Dependency sync, Ruff, strict mypy and the sdist and wheel builds passed.
- Full pytest suite passed with 267 tests and 90% statement coverage. It includes both a provider-level error inside a successful HTTP response and a removed selection on an old Agent version.
- The standard Playwright acceptance script passed with GLM-5.4 against a fresh workspace. It exercised weather waiting for input while the README task completed, snapshot reuse, explicit refresh, question resumption, usage, locale, draft and login restoration.
- An additional Qwen run of that older browser baseline stopped at its Chinese missing-information wording assertion. Qwen returned that it could not verify the information against the cited README. That additional run is not counted as a browser pass. The five change-specific cases above did pass with Qwen.
- The first change-specific run exposed a model passing a skill name with the version appended. After separating the name and version in the prompt, the unavailable-merge and inventory cases passed with real skill-read receipts.
- Strict OpenSpec validation passed. The change-specific requirements have no outstanding blocker.
