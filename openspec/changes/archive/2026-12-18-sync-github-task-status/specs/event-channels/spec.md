# Spec Delta

## ADDED Requirements

### Requirement: Show GitHub lifecycle independently of Agent execution

For a linked repository item, the task list, Router task cards, conversation tree, Trace Explorer rows and conversation SHALL show the current GitHub state alongside the Agent state in both supported languages. Lifecycle synchronization SHALL preserve task and run states, questions, usage, conversation-tree `last_activity_at` ordering on historical backfills, and access checks. An observed closure, merge or reopening SHALL produce one external conversation update without scheduling work.

#### Scenario: Merge a pull request while the Agent waits
- **WHEN** a linked open pull request merges and the channel reads that version repeatedly
- **THEN** authorized members see Merged, the outstanding question remains answerable, and one merge update appears without additional runs or token usage.

#### Scenario: Distinguish a closure and reopening from a merge
- **WHEN** an unmerged pull request or issue closes and later reopens
- **THEN** members see Closed and then Open with one update for each observed change. A stale observation cannot revert a newer state.

### Requirement: Reconcile historical pull requests and issues in watched repositories

Enabled channels SHALL reconcile already linked pull requests and issues even when their last update predates the feed cursor. Synchronization SHALL preserve repository onboarding boundaries, preserve older conversation-tree ordering against newer active threads, and retry unresolved items without replaying historical mentions.

#### Scenario: Recover the status of an older linked pull request and issue
- **WHEN** a channel with an older linked pull request and an older linked issue first runs after upgrade and both items are absent from the incremental feed while a newer thread is active
- **THEN** it recovers the current state of both the pull request and the issue without importing unrelated history, reordering older threads above newer active conversations, dispatching model work or duplicating either thread.

#### Scenario: Retry missing details and respect current access
- **WHEN** a lookup fails or a lease is lost before commit
- **THEN** the previous state is preserved, a subsequent authorized poll can resolve the item, and viewers without repository or thread access cannot learn the state.
