# Tasks

## 1. Accounts, ownership and invitations

- [x] 1.1 Add separate accounts through an administrative command and migrate authorship of existing messages. Verify the original account, its history and independent logins. Update the local usage instructions.
- [x] 1.2 Implement creator invitations and member read/write access. Filter lists, details, submission replays and usage by task visibility. Use two identities to verify access before and after invitation, repeated invitations and private history.

## 2. Real-time sharing

- [x] 2.1 Provide an authenticated WebSocket subscription covering invitations and writes from an independent Worker. Verify first connection, subsequent notifications, reconnection after disconnect, workspace isolation and logout.
- [x] 2.2 Add invitations, author labels and push-triggered refresh to the English and Chinese workspace UI. Verify Router, the thread, drafts and history recovery in a browser.

## 3. Acceptance with two accounts and two windows

- [x] 3.1 Use three separate pages to demonstrate private task publication, invitations, cross-account replies, same-account synchronization across two windows and Agent delivery. Confirm another private task stays hidden, then check the full test suite and OpenSpec validation.

## Workflow follow-up

- Verify the implementation against the change, archive it and validate the resulting main specs.

## Manual acceptance

Follow the [manual casebook](testcases.md) for the steps and evidence.

| Task | Case IDs |
| --- | --- |
| 1.1 | SHARE-01, SHARE-02, SHARE-04 |
| 1.2 | SHARE-01, SHARE-03, SHARE-04 |
| 2.1 | SHARE-01, SHARE-02, SHARE-04 |
| 2.2 | SHARE-01, SHARE-02, SHARE-03 |
| 3.1 | SHARE-01, SHARE-02, SHARE-03, SHARE-04 |
