# Tasks

## 1. Administrator permissions and artifacts

- [x] 1.1 Configure one plugin administrator per deployment. Enforce access on the server and expose the permission flag to the UI. Verify access for the administrator, an ordinary member and an anonymous session, including a deployment with no configured administrator.
- [x] 1.2 Persist each wheel, its distribution version and its digest. Implement upload, management details and downloads protected by the Worker service identity. Use an independently built timezone wheel to verify downloaded bytes, deduplication of identical uploads, conflicts between different artifacts with the same name and version, and API operation without installing the package. Document the configuration and upload procedure in the README.

## 2. Worker installation and publication

- [x] 2.1 Implement Worker registration, heartbeats, the distribution target list for virtual machines and per-instance eligibility to claim work. Use a temporary database to verify two instances, waiting for the first instance when there are none, retaining an offline target in the denominator and allowing a departed instance to finish its existing run while preventing new claims.
- [x] 2.2 Implement automatic Worker download, verification, installation under the ordinary service account and loading of `agentos.tools` entry points. Document the minimum tool package contract and provide an example. Use real wheels to test definitions with multiple parameters, load failure, collisions with built-in IDs and retrying only the failed Worker.
- [x] 2.3 Publish all tools and update the catalog revision atomically based on actual load reports and eligibility to claim work. Verify that publication waits when no instance can claim work or an instance still in service is unready. Verify that an instance barred from claiming work stops blocking publication, stale or duplicate reports cannot advance publication incorrectly, and new and restarted instances install missing tools before claiming work.

## 3. Agent tool catalog and execution

- [x] 3.1 Use the published catalog for tool queries, Agent saves and model parameter declarations. Verify that a direct save request for the tool is rejected when only some Workers are ready, tools with multiple parameters are selectable after publication and older Agent versions retain their existing tool lists.
- [x] 3.2 Have the Worker invoke plugin entries authorized for the bound version and reuse existing call receipts and usage accounting. Check the actual arguments, conversion result and count of one tool call using the timezone wheel. Run regression checks for built-in weather, GitHub repository restrictions and resuming after a follow-up question.

## 4. Web UI and end-to-end acceptance

- [x] 4.1 Implement upload, automatic progress updates, per-Worker errors and individual retries on the English and Simplified Chinese tool management page. Use the browser to verify that the administrator sees 1/2 and 2/2 readiness and that ordinary accounts have no management entry point.
- [x] 4.2 Subscribe to catalog changes within the user's authorization scope and fetch the catalog on reconnect. Update tool options on the Agent creation and editing pages. Use the browser to verify that the new tool is hidden at partial readiness and appears automatically, unchecked, once all Workers are ready. Existing fields, selections and input focus must be preserved.
- [x] 4.3 Start one API and two Worker processes on one machine with independent IDs and Python plugin environments. Upload a wheel as administrator, observe 1/2 readiness and allow the second Worker to proceed to 2/2. Verify that an ordinary author's open configuration page updates automatically. Save the configuration and check the actual timezone tool receipt in a new thread. Start a third process to verify installation of missing tools and execution, and check the authorization scope of an older thread.

## 5. Verification follow-up

- [x] 5.1 Select targets using actual eligibility to claim work at upload time. Check the distinct behavior of an instance offline before upload, a selected instance losing contact after upload and an instance installing missing tools when it returns.
- [x] 5.2 Keep local tool mappings consistent with the server's installation decision. Use two wheels with conflicting entries to verify retrying the original wheel, publishing it and invoking it.
- [x] 5.3 Identify reports by installation attempt. Cover late reports after an administrator retries, duplicate reports and upgrades of an existing database.
- [x] 5.4 Verify at load time that the async entry accepts one dictionary of arguments. Check that a tool with an invalid signature cannot be published.
- [x] 5.5 Localize built-in installation errors when the management page changes language and preserve external diagnostic text. Verify this in the browser.

## Manual acceptance coverage

Use the [manual end-to-end casebook](testcases.md) to exercise these tasks.

| Task | Case IDs |
| --- | --- |
| 1.1 | WHEEL-01 |
| 1.2 | WHEEL-01, WHEEL-02, WHEEL-06 |
| 2.1 | WHEEL-01, WHEEL-04, WHEEL-05 |
| 2.2 | WHEEL-01, WHEEL-02, WHEEL-03, WHEEL-06 |
| 2.3 | WHEEL-02, WHEEL-04, WHEEL-05, WHEEL-07 |
| 3.1 | WHEEL-01, WHEEL-02, WHEEL-03 |
| 3.2 | WHEEL-03, WHEEL-04 |
| 4.1 | WHEEL-01, WHEEL-02 |
| 4.2 | WHEEL-01, WHEEL-02 |
| 4.3 | WHEEL-01, WHEEL-02, WHEEL-03, WHEEL-04 |
| 5.1 | WHEEL-05 |
| 5.2 | WHEEL-06 |
| 5.3 | WHEEL-07 |
| 5.4 | WHEEL-06 |
| 5.5 | WHEEL-01, WHEEL-06 |
