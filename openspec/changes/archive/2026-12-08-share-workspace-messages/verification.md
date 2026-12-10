# Message sharing verification report

2026-12-08, `share-workspace-messages`, spec-driven.

| Dimension | Result |
| --- | --- |
| Completeness | All [5 tasks](tasks.md) are complete. The two delta specs contain 2 added and 4 modified requirements across 19 scenarios. |
| Correctness | All 6 requirements have implementation and verification evidence. Live model acceptance covered two accounts, three Chrome pages, sharing by invitation, author labels, drafts and history recovery. |
| Consistency | Writes continue to use HTTP and SQLite. WebSocket delivers notifications for committed changes. The independent Worker and API use the same visibility rules. [Design](design.md) |

## Invitations and real-time sharing

- User A published a weather task, and A's second window showed it immediately. User B's task list was empty before the invitation, and B could not read the thread by opening it directly. After A invited B, B opened the same thread from their own Router and saw the earlier request and question.
- B replied with the Simplified Chinese spelling of Shanghai. All three pages displayed the same message order and authors, then received the same Shanghai weather result. Verification found 3 GLM-5.4 model receipts and 1 successful weather tool receipt. The other window retained its unsent draft. B saw the same history after refreshing.
- A's second newly published task stayed private. API verification also covered the reverse direction. B had to invite A to a task created by B. When A replied, B saw A's username on the reply.
- Separate Chrome regression checks covered Worker writes during disconnection, catching up on reconnect, author labels in lists, keeping drafts across page changes and invitation recipients. Store, API and WebSocket tests covered usage, replay, permissions and logout before and after an invitation and across accounts.

## Regression and migration

58 backend tests passed with 92% coverage. The 9 live Chrome UI tests and the submission retry acceptance check also passed. In a rerun of the original two-assistant scenario, the GitHub assistant finished reading the README first. A reply with the Simplified Chinese spelling of Shanghai in the original weather thread then produced the result. Ruff, strict mypy, JavaScript syntax checks, locked dependency installation, build and strict OpenSpec validation all passed.

After verifying the migration on a copy of the existing local workspace, the local database was backed up and upgraded. The migration preserved 4 tasks, 12 messages, 6 runs, 11 tool receipts and 19 model receipts. The new account saw no tasks on first login.

Verification passed with 0 blockers and 0 warnings. Ready to archive.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 19 archived scenarios to 4 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/share-workspace-messages.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review. The four shared-store regressions passed. In a disposable migrated database, the two documented logins, six reported tokens and access before and after invitation were also checked.
