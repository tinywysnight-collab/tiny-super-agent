# Verification

All six casebook scenarios were exercised across browser, API, queue, upgrade and live provider checks in disposable workspaces. The daily workspace was not deployed or used as a test database.

| Case | Evidence |
| --- | --- |
| TC-01 | Chrome created an encrypted named connection, selected it on an Agent, switched to Chinese and restored inheritance. API tests created two endpoints and verified a regular member could list choices but received HTTP 403 on update. |
| TC-02 | Real local Qwen read a fixture PR diff and reported the rounding change. The Agent was changed to GLM-5.4 and a replacement Worker handled the next message in the same thread. GLM recalled the change, called the merge tool and the fixture PR changed to merged. The two Qwen and two GLM receipts identified their own connections. In a second live run the old version had read access only. GLM responded without a merge call and the fixture PR remained open even though the newer Agent version granted merge. |
| TC-03 | Regression tests changed the selected model after enqueue, replayed the submission, transferred a lease and accepted a clarification answer. The queued and recovered work used its bound revision. The new answer used the updated connection. |
| TC-04 | A deterministic queue test exercised Router acceptance, assignment, child dispatch, a connection edit, parent synthesis and a new follow-up. Each stage retained its expected binding. This scenario was checked at the store boundary rather than by asking a live Router to choose a particular Agent. |
| TC-05 | The previous release wheel created an isolated database with inherited and explicit model IDs, completed tasks, token receipts and queued work. The current store migrated it, preserved both effective models and historical counts and claimed the pending task on its original model. A follow-up regression covered switching an existing legacy thread to a named connection. |
| TC-06 | Tests decrypted saved and replacement tokens with the deployment Fernet key, compared the result in memory, and checked SQLite files for plaintext. Missing and malformed master keys rejected replacement while preserving the previous credential. The replacement Worker in the live exercise authenticated to GLM from persisted encrypted configuration. Secret values were excluded from this report. |

Locked dependency sync, Ruff, strict mypy and distribution builds passed. The backend suite passed all 275 tests with 91% coverage. Chrome passed all 58 workspace regression cases. The standard fresh-workspace browser acceptance also completed using local Qwen and a model receipt. The live GitHub operations targeted only the disposable fixture.
