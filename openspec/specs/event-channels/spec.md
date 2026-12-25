# event-channels Specification

## Purpose

Ingest external repository events into access-scoped AgentOS conversation threads through administrator-configured inbound polling channels and a workspace-to-provider identity and repository-role mapping.

## Requirements

### Requirement: Configure read-only GitHub polling channels

Administrators (`admin`) SHALL manage GitHub polling Channels (`#channels`, `/api/channels`) with a Fernet-encrypted printable-ASCII PAT (`422 invalid_channel_secret`), workspace-unique `owner/repo` bindings (`409 channel_repo_in_use`), trigger handle, mention events (`pr_mention`, `issue_mention`), default Agent for new threads, and poll interval, omitting PAT secrets, invalidating active poller leases on edits, and isolating per-channel faults from other Worker tasks.

#### Scenario: Create, edit, and delete a GitHub channel as an administrator

- **WHEN** an administrator registers a GitHub Channel, attempts to bind an already-watched repository on a second Channel, edits the default Agent or trigger/events/PAT (or pauses/deletes the Channel) while a poll request is in flight
- **THEN** the server rejects duplicate repository bindings with HTTP 409 (`channel_repo_in_use`), encrypts and never discloses PAT values, invalidates the in-flight poller lease so stale poll results do not commit after pause/edit/delete, binds newly created threads to the updated default Agent while keeping existing threads on their pinned Agent version, clears any pending `retry_parent` entries for removed repositories or deleted Channels in the same transaction (while retaining pending retries on PAT-only rotations) so rebinding a repository with a new onboarding baseline never executes stale pre-baseline instructions, and preserves historical threads on Channel deletion.

#### Scenario: Pause on upstream authentication or rate-limit errors and resume after credential update

- **WHEN** a GitHub Channel encounters HTTP 401/403 authentication failure, upstream rate-limit headers (`Retry-After` or `X-RateLimit-Remaining: 0`), a non-JSON or structurally incomplete HTTP 200 response (such as an Issue missing `number` or `title`, a comment missing `user`, or a `pull_comments`/`issue_comments` entry missing required string `body`), a valid GitHub `nullable-simple-user` entry with explicit `"user": null` alongside valid mentions in another watched repository, a temporary or persistent 404 on lazy parent item lookup, or concurrent updates shifting page boundaries (including full same-second pages without duplicate IDs or strict `updated_at > since` windows)
- **THEN** rate-limited and malformed/incomplete responses back off the affected Channel without losing onboarding baselines, advancing cursors, writing evaluation/deduplication keys, or crashing the Worker process, explicit `"user": null` entries are accepted as unmapped anonymous authors (triggering zero runs) without blocking other repositories on the same Channel, temporary or persistent parent lookup misses are tracked in an independent per-comment retry queue (gated by the repository's current onboarding baseline and cleared on repository unbinding/Channel deletion) so the main feed cursor advances without stalling, boundary-overlapped pagination re-verifies shifted page IDs before advancing cursors, authentication failures record an error state only if lease and secret revision are current, and updating the PAT or resuming clears the error and continues polling.

### Requirement: Map workspace users and repository role visibility from YAML

The server and Workers SHALL load workspace-to-GitHub user mappings and per-repository role rosters (`developers`, `testers`, `reviewers`, `members`) from `AGENTOS_CHANNEL_MAP` (defaulting to `./channel-map.yaml`), enforcing current YAML repository authorization dynamically across `#channels`, Channel thread views, mutations, and live updates.

#### Scenario: Filter Channel and historical thread visibility dynamically by YAML role membership

- **WHEN** `AGENTOS_CHANNEL_MAP` initially authorizes `gb1` and `gb2` on `demo/billing` (excluding `outsider_dev`), a thread is created by `gh-gb1`, and `gb2` is later removed from `demo/billing` in `channel-map.yaml` and subsequently re-added without new polling events
- **THEN** administrators and thread `owner` `gb1` retain access throughout, `outsider_dev` never sees `demo/billing` on `#channels` or its threads (`404`), `gb2` immediately loses `#channels` and historical thread list/detail/reply/rerun/WebSocket visibility upon YAML removal (and cannot be manually invited), and `gb2` regains visibility once restored in YAML.

#### Scenario: Handle missing or malformed YAML mapping safely

- **WHEN** the configured `AGENTOS_CHANNEL_MAP` file is absent, becomes unreadable (`chmod 000`), or contains invalid YAML (including invalid unquoted dates raising `ValueError`, duplicate raw YAML mapping keys, or duplicate GitHub login mappings)
- **THEN** the platform immediately fails closed on the next read for non-administrator repository and non-owner Channel thread visibility as well as external `@mention` task dispatch without crashing the API or Worker, and surfaces a diagnostic status to administrators on `#channels`.

### Requirement: Open canonical repository-scoped threads for new Pull Requests and Issues

For each watched repository, the Worker SHALL persist a fixed onboarding timestamp separately from rolling feed cursors. Newly created Pull Requests or Issues (`created_at` at or after onboarding) SHALL open at most one canonical thread per `(workspace, repository, number)` with an external summary card and zero runs unless an enabled mapped mention is present.

#### Scenario: Create a creator-owned thread visible only to YAML repository members and administrators

- **WHEN** GitHub login `gh-gb1` (mapped to `gb1`) opens a new Pull Request or Issue after repository onboarding without `@agent` in `demo/billing` (while an older pre-onboarding PR receives a non-mention update)
- **THEN** the Worker creates one canonical thread for the new item with `owner` set to `gb1` (visible only to `gb1`, current YAML `demo/billing` members, and workspace `admin` accounts, with manual thread invitations disabled), records the item summary card with zero model runs, and does not open a thread for the pre-onboarding PR update.

#### Scenario: Fallback thread ownership to workspace owner for an unmapped external PR or Issue creator

- **WHEN** an external GitHub account not present in YAML `users` opens a new Pull Request or Issue after repository onboarding in `demo/billing` (even if its body contains `@agent`)
- **THEN** the Worker creates the canonical thread with `owner` set to the provisioned workspace `owner`, grants visibility to `demo/billing`'s current YAML members and workspace administrators, records the external summary card, and enqueues zero Agent runs.

### Requirement: Dispatch Agent tasks in canonical threads from mapped GitHub mentions

When an enabled `pr_mention` or `issue_mention` post-onboarding comment (or new item body) contains `@trigger` on a token boundary and its GitHub author maps to a workspace user, the Worker SHALL lazily ensure the canonical thread exists and dispatch one inbound run under that user's identity, leaving tool execution to the bound Agent's configured tools.

#### Scenario: Mapped GitHub user triggers inbound Agent runs on a new or pre-existing PR or Issue

- **WHEN** mapped GitHub user `gh-gb2` (`gb2`) posts `@agent review the checkout diff` on a new or pre-onboarding `demo/billing` PR `#17` (or an inline diff comment or enabled Issue comment)
- **THEN** the Worker lazily initializes `demo/billing#17`'s canonical thread if absent (without triggering on `#17`'s pre-onboarding body), records the comment once per comment ID, and runs the thread's pinned Agent version with its configured tools while the Channel itself never posts replies back to GitHub.

#### Scenario: Unmapped author, disabled event, or out-of-repo personal MCP requirement never strands the thread

- **WHEN** an unmapped GitHub login comments `@agent`, a mapped user comments on an Issue while `issue_mention` is disabled (even if `issue_mention` is later re-enabled without editing the comment or thousands of later comments arrive), an out-of-repo mapped user triggers a personal MCP tool without credentials, a waiting member declines personal MCP authorization and that run fails via either model error or Worker lease exhaustion (`run_attempts_exhausted`) before another member continues from either the web UI or GitHub, or a waiting member's MCP server is deleted before that member is removed from `AGENTOS_CHANNEL_MAP` (even across a Worker restart)
- **THEN** unmapped authors and previously evaluated unchanged comments from disabled periods enqueue zero runs and never stall the feed cursor, out-of-repo missing personal credentials fail cleanly without creating `mcp_waits`, failing a personal MCP wait answer run through any failure path (`Store.finish` or `Store.claim` `run_attempts_exhausted`) clears its consumed interrupt checkpoint in the same transaction (while retaining `failed_checkpoint_ref` for explicit rerun and preserving ordinary `ask_user` retry checkpoints) so neither a web reply nor a GitHub mention replays the prior member's declined tool call, and revoked waiting members have their orphaned wait (even if already marked `invalidated`) and suspended checkpoint cleared without forging authorization so the next valid member mention executes once in the same thread.

#### Scenario: Queue incoming Channel mentions sequentially while the canonical thread is busy or waiting

- **WHEN** two mapped `@agent` comments arrive while a canonical thread run is already `queued` or `running`, and that active run subsequently pauses on `ask_user` (`waiting`), receives a member answer, and experiences a Worker restart
- **THEN** both incoming Channel triggers are persisted as deferred events rather than absorbed into `state='included'` by the `ask_user` answer, and once the active run finishes, the Worker promotes and executes each deferred mention sequentially once under its own mapped author.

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

### Requirement: Pin GitHub pagination links to the configured API origin

Before following a `Link: <...>; rel="next"` pagination URL while polling a GitHub Channel, the Worker SHALL verify that the target URL uses the exact scheme and authority of the configured GitHub API endpoint and SHALL ignore ambient proxy environment variables, treating cross-origin pagination headers as malformed upstream responses without forwarding the stored PAT.

#### Scenario: Refuse cross-origin pagination links without leaking the Channel PAT

- **WHEN** an upstream GitHub feed page returns a `Link: <https://attacker.example/next>; rel="next"` header (or a mismatched port or scheme) during windowed polling
- **THEN** the Worker aborts the poll as a transient upstream validation failure without sending any request or `Authorization: Bearer` header to the foreign origin and leaves the Channel cursor unchanged.

### Requirement: Triage non-actionable GitHub mention acknowledgements before queueing Agent runs

When a watched GitHub Pull Request or Issue comment mentions the Channel trigger handle and a workspace default `kind="decision"` connection is active, inbound polling SHALL classify whether the comment is an actionable request or a non-actionable polite acknowledgement so trivial thank-you replies do not spawn billable Agent runs.

#### Scenario: Ignore high-confidence polite acknowledgement mentions while dispatching actionable requests

- **WHEN** a mapped repository collaborator posts a short `@agent thanks, LGTM!` comment on an existing PR thread in a workspace with an active decision connection, followed by `@agent please re-check the SQL lock order`
- **THEN** the Channel records an `ignored_non_actionable` event key in `channel_events` for the high-confidence (`>= 0.85`) polite acknowledgement without creating a Run, and dispatches a Run normally for the actionable follow-up (and for all mentions whenever no decision connection is configured or confidence is below threshold).
