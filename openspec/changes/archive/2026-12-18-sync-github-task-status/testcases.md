# Channel status acceptance

Start the API and Worker per `README.md` in a disposable `agentos_test` schema. Use a test repository controlled by the tester, an owner, a mapped reviewer and a user outside the roster. Configure an enabled read-only GitHub channel at a 20 second interval following `openspec/specs/event-channels/spec.md`. Use fixture accounts and omit credentials and private content from evidence.

## GH-01 — Merge a pull request while the Agent waits

**Scenario** — Merge a pull request while the Agent waits

**Prerequisites and roles** — Mapped reviewer and workspace owner in a disposable `agentos_test` schema with an enabled 20-second GitHub channel.

1. As the reviewer, open a test pull request titled “Update billing”. Trigger the test Agent with “@agent ask which invoice to use” and wait for a pending question. Save the question ID, run count and usage.
2. Check the task list, Router task card, conversation tree, Trace Explorer row and thread header for Open and Waiting. Merge through the test repository. Wait two polls, reload and switch the UI language to Simplified Chinese.
3. Verify the localized Merged label across views, one merge notice and the same pending question, runs and usage. Reply “invoice 42” and confirm normal continuation.

**Expected** — Authorized members see Merged alongside Waiting, switching languages localizes both badges without altering drafts or message text, one external merge update appears without extra runs or token usage, and answering the question resumes and completes the thread normally.

**Evidence** — English and Simplified Chinese state pairs across task list, Router card, Trace Explorer and thread, question ID, run/usage counts and external notice count.

## GH-02 — Recover the status of an older linked pull request and issue and retry missing details

**Scenarios** — Recover the status of an older linked pull request and issue · Retry missing details and respect current access

**Prerequisites and roles** — Isolated `agentos_test` schema upgraded from pre-lifecycle mappings containing an older open PR, an older unmerged closed PR, an older closed Issue, and a newer active ordinary conversation thread, plus one pre-onboarding unrelated PR.

1. Seed or ingest the older open PR, unmerged closed PR and closed Issue before advancing the feed cursor, and create a newer active task so it sits at the top of the conversation tree. Stop the old Worker and start the new Worker on the same schema.
2. For reproducible retry and lease-fencing checks run `uv run pytest tests/test_channels.py -k github_lifecycle` with its controlled transport. Verify a missing detail is retried, the lease fence drops stale writes and other entries progress.
3. Confirm the three original linked threads retain their IDs, state badges converge to Open, Closed and Closed (never remaining permanently `Unknown` for the linked Issue), the newer active conversation remains above the backfilled historical threads in the conversation tree, and no unrelated task, duplicate notice or model request appears.

**Expected** — Both linked pull requests and linked issues predating the incremental feed cursor reconcile cleanly via bounded detail lookups, transient lookup failures retry without starving peers, stale leases cannot commit, conversation-tree `last_activity_at` order is not scrambled by historical backfills, and zero model runs are dispatched.

**Evidence** — Reconciled PR and Issue thread IDs and badges, conversation-tree ordering before and after upgrade, run/notice counts and pytest output.

## GH-03 — Distinguish a closure and reopening from a merge and respect current access

**Scenarios** — Distinguish a closure and reopening from a merge · Retry missing details and respect current access

**Prerequisites and roles** — Mapped reviewer and an unmapped/outside-roster user in separate browser profiles.

1. As the reviewer, open a new PR titled “Review tax”, then close without merging. Wait a poll, reopen and wait again. Repeat with a test issue. Leave an unsent draft in the thread while doing so.
2. Confirm Open, Closed and Open in order, one external notice per transition, an intact draft and no automatic Agent execution. Verify ordinary non-GitHub tasks show no GitHub status pill.
3. As the unrelated user check the task list, Trace Explorer and the copied thread URL.

**Expected** — Unmerged closures display Closed, reopenings display Open, stale observations never revert a newer timestamp or a Merged state, drafts survive live updates, ordinary tasks show no GitHub pill, and unauthorized users see no row and receive 404 (`not_found`).

**Evidence** — Sanitized transition screenshots for PR and Issue, draft preservation check and unauthorized HTTP 404 response codes.

## GH-04 — Compare runs of one or several tasks

**Scenario** — Compare runs of one or several tasks

**Prerequisites and roles** — Mapped reviewer with access to a multi-run task and a second task on another model, plus `channel-map.yaml` for dynamic revocation testing.

1. In the test workspace submit “Ask which city first”, answer “Shanghai”, then create another task using a different model. Record the trace identifiers, usage and run states.
2. In Observability → Traces select only the first task and click **Compare runs**. Add the second task (verifying both the per-run execution report and the 2+ task aggregate comparison remain available), switch languages and follow the earlier run link.
3. Verify one row per execution, historical waiting distinguished from active pending waits, correct models, effort, time, requests, receipts, tool calls and failures, cache, tokens and estimated USD charges, with distinct markers for unreported values vs measured zero.
4. Remove the viewer from the test repository roster and refresh a report containing its task.

**Expected** — Selecting one or more tasks opens the per-run execution table with accurate per-run metrics and trace deep-links, selecting two or more tasks also supports aggregate task comparison, localization updates headers and status labels cleanly, and revoking repository access immediately excludes inaccessible tasks.

**Evidence** — Single-task and multi-task execution report counts, trace link target and post-revocation HTTP/UI result.

## GH-05 — Inspect model calls and associated tools

**Scenario** — Inspect model calls and associated tools

**Prerequisites and roles** — Authorized thread viewer in `tests/acceptance_ui.py` or a disposable test workspace with a multi-turn, tool-calling trace (including a superseded attempt if available).

1. Exercise a model turn with tool activity. In the conversation open the Turn trace inspector and locate the per-call step table above the waterfall.
2. Match each step row to the canonical winning attempt's `chat` span. Compare stage, model, status, input, cached and output tokens, elapsed duration, associated tool names and tool failure counts. Verify missing data remains distinct from zero and superseded attempts stay separate.
3. Switch to Simplified Chinese and narrow the browser viewport to 390 px.
4. For the historical path, run `uv run pytest tests/test_trace_explorer.py -k legacy_steps` with its disposable fixture. For a historical single-attempt task without spans, check the receipt label, matched timing and tool names. Verify an old run with multiple attempts has no guessed step attribution.

**Expected** — The ordered step table reflects only the winning attempt's `chat` and child `execute_tool` spans, omits raw message content and tool arguments/results, translates headers and status labels in place, and scrolls horizontally at 390 px without clipping page controls.

**Evidence** — Step table counts vs waterfall spans, 390 px mobile layout check and sanitized bilingual screenshot.
