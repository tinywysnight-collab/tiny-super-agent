# Spec Delta

## MODIFIED Requirements

### Requirement: Recover the plan and published history

`write_todos` SHALL echo the updated checklist without `read_todos`, and `search_history` SHALL accept `scope` (`"thread"` default, `"memories"`, `"my_threads"`, or `"all"`). `"thread"` searches the current thread within `snapshot_msg_seq`; cross-thread scopes redact message secrets before embedding or indexing, meter Run backfills without lexical starvation, paginate deterministically, and restrict shared threads to common member threads (and Channel threads to the current thread).

#### Scenario: Find an earlier decision after a pause

- **WHEN** the Agent updates a two-item plan via `write_todos`, asks a question, resumes after a restart, updates one item via `write_todos`, and searches history for `violet-92`
- **THEN** `write_todos` returns the preserved checklist items with their latest statuses, `read_todos` is absent from the tool catalog, and `search_history` returns the matching published message with a stable reference while tokens present only in another thread, a draft or a trace yield no hit.

#### Scenario: Search speaker-attributed public messages across participating thread Agents

- **WHEN** member `alice` posts one note containing `amber-41`, `@architect` and `@security-reviewer` each assemble and publish `amber-41` in their replies (without literal `amber-41` in their trigger prompts) while `@architect` writes `amber-41` in private `/scratch.md`, and a parallel peer later publishes `late-peer-88` after a slow peer's `snapshot_msg_seq`
- **THEN** a post-stage `search_history` for `amber-41` returns exactly three `public` excerpts attributed to `alice`, `Architect`, and `Security Reviewer` (omitting `/scratch.md`), while the slow peer's in-stage `search_history` (including paginated cursors) returns zero hits for `late-peer-88` until a subsequent stage or turn.

#### Scenario: Search memories and authorized past threads with hybrid semantic RRF and strict ACL

- **WHEN** `alice` has private threads (including messages containing raw API tokens and >64 historical messages across lexical and switched-embedding modes) plus a shared thread with `bob` and a GitHub Channel thread, `bob` has a private thread `bob-secret-77` and also resumes `alice`'s paused Run in their shared thread, and `search_history` runs across `"thread"`, `"my_threads"`, `"memories"`, and `"all"` (including multi-page cursors beyond page 2)
- **THEN** message indexing scrubs secrets before calling external embedding providers or storing `message_search_index` rows (skipping queued/unconsumed-cancelled Runs), lexical and switched-model backfills index older messages within `RunBudget` without starvation, multi-page cursors paginate deterministically past 40 hits, `alice`'s private Run recalls `alice`'s redacted threads and memories while excluding `bob-secret-77`, and the shared thread with `bob` (even when `bob` resumes `alice`'s paused Run) and the Channel thread never return `alice`'s 1-on-1 private threads or `/memory/user/`.
