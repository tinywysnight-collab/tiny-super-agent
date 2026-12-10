# Verification of HTTP MCP connections

## Result

Local implementation and fixture acceptance passed. Task 6.1 remains open pending authenticated hosted GitHub acceptance. Twelve of thirteen tasks are complete. Keep this change active.

| Dimension | Result |
| --- | --- |
| Completeness | Eight connection and tracking requirements and two Agent configuration requirements mapped to the API, version store, Worker and bilingual UI. The hosted portions of MCP-08 and MCP-10 remain pending. |
| Correctness | Controlled provider, model, browser, permission, concurrency and Worker replacement checks passed. Hosted OAuth interoperability, a private PAT read and the interval observed on a real repository have not been verified. |
| Coherence | Both processes share the persisted version, encrypted connections, task queue and checkpoint. The background poller and approved Agent invocation use independent member credentials. Existing workspace and README regressions passed. |

## Case evidence

| Manual cases | Verification performed |
| --- | --- |
| MCP-01–02 | Discovered paginated tools on loopback while a Worker was running. Verified independent tool IDs on two servers, ordinary-member denial, unsupported ID rejection, create/edit grants, old-thread binding and focus retention in an open editor. |
| MCP-03–04 | Two identities received different repository results. An invited browser viewed history, saw a live external entry, chose viewing mode, switched languages and retained posting access. Outsider access was denied. |
| MCP-05–06 | Session-bound OAuth with S256, provider identity, original thread return, silent renewal, concurrent disconnect and callback replay checked. A real Worker process exited during consent and another process completed one protected read. A declined request stayed declined after reconnection. |
| MCP-07 | A member submitted a request in another member's parent thread. Its configured child used the requester's identity for the controlled provider read. The parent could not invoke that tool directly. |
| MCP-08 | The supplied public test PR was readable using anonymous GitHub REST. The hosted MCP endpoint required authentication. A read-only PAT and a registered OAuth client are still needed for the authenticated reads. Private repository access remains outside this public-PR result. |
| MCP-09–10 | Separate Sync and Execution tokens, private read denial, one-minute default, explicit interval change, retained interval on omission, incremental commits and comments, idle deduplication and recovery under another Worker were exercised locally. A separate GLM-5.4 run created and changed the schedule without contacting a private repository. The real-PR timing check is deferred. |
| MCP-11–12 | Two tasks, denied and competing takeover candidates, silent Sync renewal, paused catch-up, explicit referral and ignore, single winning approval, denied external write and single permitted publication were exercised with the disposable provider. The browser showed the source, PR and destination in English and Simplified Chinese. |

## Hosted preflight on December 10, 2026 (Shanghai)

The supplied target is [daily-tools PR 2](https://github.com/tinywysnight-collab/daily-tools/pull/2). GitHub REST returned HTTP 200 without credentials for the open PR, its commits and both comment feeds. The observed head was `6b530b9c1307`. The first pages contained one commit, zero issue comments and zero inline review comments. An anonymous initialize request to GitHub’s hosted MCP endpoint returned HTTP 401. Personal PAT/OAuth reads, credential-backed Worker synchronization and arrival of a later comment in the thread remain to be exercised.

## Checks

- Locked dependency sync, Ruff, strict mypy and package build passed.
- The backend suite passed 258 tests with 90% aggregate coverage. The browser suite passed 53 tests.
- The standalone local browser journey in `tests/acceptance_mcp_skills.py` started an API and successive Worker processes, returned to the same thread after OAuth and recorded two skill reads and one authenticated MCP read. Its model and GitHub service were local fixtures.
- OpenSpec strict validation passed. The manual casebook remains in the change until the hosted acceptance is complete.
