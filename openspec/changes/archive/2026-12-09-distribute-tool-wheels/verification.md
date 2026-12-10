# distribute-tool-wheels follow-up verification

2026-12-08. Targeted regression checks passed for the two publication blockers and three warnings from the previous review. OpenSpec recorded 15/15 tasks complete. The two delta specs covered 5 requirements and 18 scenarios.

## Archive assessment

| Dimension | Evidence from this verification |
| --- | --- |
| Completeness | All 15 tasks and 18 scenarios were checked individually, covering administrator uploads, per-Worker installation and retries, tool publication, live configuration updates and execution under the bound Agent version. |
| Correctness | The backend checks, browser checks and two live GLM-5.4 acceptance suites were rerun in an isolated environment. Another check interleaved late reports, duplicate success reports and the arrival of a third Worker across 20 temporary databases. In every case the release published exactly once and the original targets remained at 2/2. |
| Consistency | Publication conditions were checked on the management page, in the Agent save endpoint and in the Worker claim flow. The newly published tool was unchecked by default. Explicit authorization enabled it in a new thread, and existing threads kept their original grants. |

This verification found no outstanding discrepancies with the specs. The change was ready to archive.

| Original issue | Verification result after the fix | Regression case |
| --- | --- | --- |
| A Worker already offline before upload blocked publication | An upload after A's heartbeat expired showed 0/0. Publication succeeded after B joined and loaded the wheel. A target that lost contact after upload remained in the denominator and had to install missing tools before the same instance could claim work again. Separate checks covered having only an initializing instance, the first instance coming online and the original target leaving. | [Target selection and recovery](../../../../tests/test_rollouts.py#L171) |
| A tool rejected by the server still occupied its local ID | With two real wheels and independent Python environments, B's first download of the original wheel failed. After the server rejected the conflicting wheel, B retried the original package, the release reached 2/2 and the original entry was invoked. When a response to a success or failure report was lost, the Worker confirmed the result again with the same installation attempt. | [Conflict and execution](../../../../tests/test_worker_plugins.py#L143) · [Report confirmation](../../../../tests/test_worker_plugins.py#L116) |
| A late report overwrote a newer retry | Neither a success nor a failure report from the old attempt ended the new attempt. A success report for the new attempt could be acknowledged repeatedly. An existing database retained its records after upgrade, and repeated initialization preserved attempt numbers. | [Retries and migration](../../../../tests/test_plugin_api.py#L132) |
| A tool with an invalid signature could be published | A real wheel exposing an async function with no parameters failed to load and its tool stayed out of the catalog. The timezone tool with a valid signature was invoked successfully. | [Entry point signature](../../../../tests/test_worker_plugins.py#L200) |
| The Simplified Chinese management page displayed English platform errors | In Chrome, a stored error was viewed in English, then in Simplified Chinese, then in English again. The platform's explanation followed the selected language. The tool name, exception type, exit code and original external diagnostic text were preserved. | [Bilingual diagnostics](../../../../tests/acceptance_ui.py#L143) |

## End-to-end acceptance

- The API, two independent Workers and Chrome were started against a temporary database. At 1/2 readiness the Agent editor hid the timezone tool, and a direct save request returned 422. At 2/2 the open form automatically displayed the new, unchecked option and retained previous selections, the draft and input focus.
- GLM-5.4 invoked the timezone tool once in a thread bound to the new version, converting 2026-01-12 09:00 in Shanghai to 2026-01-11 20:00 in New York. The page displayed the tool receipt. A third Worker installed the missing tool in a fresh environment and completed the queued task. The older thread continued to use its original version's grants. [Live acceptance script](../../../../tests/acceptance_tool_wheels.py)
- While the GLM-5.4 weather task was waiting for a city, the GitHub assistant read Flask's public README first. A GitHub follow-up reused the existing receipt. Replying with the Simplified Chinese spelling of Shanghai in the original weather thread produced Shanghai's weather and a tool receipt. [Built-in tool acceptance](../../../../tests/acceptance.py)

## Engineering checks

86 backend tests and 19 Chrome regression cases passed. Total backend coverage was 88%. Locked dependency synchronization, Ruff, strict mypy, the distribution build and strict OpenSpec validation passed.

The upgrade preserved the target lists for existing releases. Historical records lacked a heartbeat snapshot for each instance at upload time, so their eligibility at that time could not be reconstructed. The new target selection rules take effect when a release is created.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 18 archived scenarios to 7 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/distribute-tool-wheels.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review. Controlled fixtures for draining and offline-before-upload passed. The stale-report replay advanced from attempt 1 to 2, kept the tool unpublished before acknowledgment, then published it once at 1/1 even after a duplicate acknowledgment.
