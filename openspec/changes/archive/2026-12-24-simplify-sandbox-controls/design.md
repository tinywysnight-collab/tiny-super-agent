# Design

## Context

See [the proposal](proposal.md) for scope. The current sidebar renders project inventory and participant selectors separately. An unassigned record looks current. Submitting Dedicated again omits the project ID, so the server can allocate another row and detach the previous one. A local example had four generation-zero rows and no provisioned volume. Assignment, running compute and files are distinct.

Two separate failures on 24 December 2026 illustrate the cost of a single undifferentiated progress indicator. Times below are in Asia/Shanghai.

| Observation | Interpretation |
| --- | --- |
| A model attempt timed out and later attempts returned HTTP 503 around 14:39. No tools started. | The model call failed. The provider's underlying cause is unknown. |
| The 14:50 run completed. The local clock worked. Three searches and three fetches failed. There were zero sandbox operations. | A completed run can contain failed Worker tools. No sandbox traffic was involved. |
| The Mac and all three Workers resolved five public hostnames across Open-Meteo, Exa, wttr.in and China Weather to addresses in `198.18.0.0/15`, also represented as IPv4-mapped IPv6. The host had an active Shadowrocket tunnel with a synthetic-range resolver. The Workers had no explicit search proxy. | The direct backend correctly refused nonpublic DNS answers before dialing. Search translated this refusal to `search_unavailable`. The pattern is consistent with tunnel Fake IP mode. No tunnel configuration was inspected or changed. |
| A one-off process in a Worker substituted encrypted resolution using the existing resolver hook, kept public address validation and used synthetic public inputs. Both English and Simplified Chinese city lookups, Exa, an HTML example page, China Weather HTML and a wttr.in response served as plain text succeeded. | Changing resolution alone restored access in this trial. This isolates the cause and demonstrates feasibility. It is a diagnostic result, separate from a deployed fix or acceptance of the planned implementation. |

The [IANA special-purpose registry](https://www.iana.org/assignments/iana-ipv4-special-registry/iana-ipv4-special-registry.xhtml) marks the benchmarking range as non-global. Treating it as public would undermine the existing destination checks.

## Goals / Non-Goals

**Goals**

- Give the administrator one place to authorize execution and the thread owner a clear view of who can use each workspace.
- Keep earlier files accessible through reversible choices and keep repeated actions safe under concurrent use.
- Identify which component failed. Restore public lookups on the affected installation through a reversible operator choice.

**Non-goals**

- No new sandbox service, database generation, tool names, Skill format, volume browser, project merge, background cleanup of old rows or automatic replay of earlier requests.
- No change to model retry policy, sandbox root privileges, Squid rules, host DNS, cluster-wide DNS, MCP connections, package caches or supported page formats. Weather JSON stays on the structured search path.

## Decisions

### 1. Separate version permission from a thread's choice

Keep the immutable `sandbox_profile` grant in the Agent editor. The administrator sees a switch, the actual revision and network label, a short explanation of sandbox root authority and shared visibility, and a link to the existing profile administration panel. A missing file group disables enabling and identifies what to change. Removing a required group requires an explicit decision to remove the grant, too. No implicit permission change follows Skill installation.

A single usable revision needs no chooser. With multiple revisions, show the policy and require a choice for a new grant. An existing pin remains visible even if paused. Omit an unedited grant on save, pass the selected ID for opt-in and null for removal, with version checking. An empty or disabled installation explains unavailability without offering a broken control. Keeping profile administration separate avoids asking every Agent author to manage network policy.

Example of the ordinary path with one enabled revision, using illustrative English labels

```text
Agent settings
  [on] Allow sandbox execution        General v1 · Packages only
       Commands run as root inside the sandbox.
       Project files survive recycling. Temporary installs do not.

New thread
  PA    Dedicated sandbox · Starts on first use          [Settings]

Thread
  PA    Dedicated · Waiting for first use               [View files] [More]
        Starts automatically when PA needs the workspace.

  PA    Dedicated · Running · Sleeps at 15:30           [View files] [Recycle] [More]
  PA    Dedicated · Sleeping · Project files kept       [View files] [More]
```

The last three rows illustrate mutually exclusive states of the same participant. Keep one accessible row for each eligible or already assigned Agent. Use localized time and keyboard-operable controls that wrap on narrow screens. A normal send requires no Apply action. Use the existing explicit Agent selection and server defaults, keep an explicit Off choice and preserve the normal routing, Channel and invitation defaults. Advanced settings show each assignment and one optional shared group. Name affected participants and explain input, file and service exposure before confirmation. Keep a single-member shared group valid. Use the existing atomic creation request for a new roster and one revision-checked owner action per later membership change. Refresh the actual group after each change.

### 2. Derive state from assignments and durable project evidence

Use the current roster and assignment IDs for the main view. Group unassigned projects in History, including older empty records. Add only authorized metadata to the existing inventory and thread snapshot, including dedicated participant identity, creation time, revision, profile availability, seed presence and a bounded recovery status. Use these additive fields in both `inventory()` and the thread snapshot. Expose `dedicated_agent` (nullable ID), `created` (epoch seconds), `profile_state` (enabled, paused, revoked or unavailable), `seed_kind` (none, baseline or copy) and `recovery` (current, reusable, busy, stopping, inspection, missing, incompatible, deleting or unavailable). Preserve the existing boolean-or-null `baseline` and ID fields.

Both `inventory()` and the authorized thread snapshot expose `active_operation` to every authorized thread member, including the owner. Return null when there is no current operation. Otherwise return only `{id, run, attempt, generation}`, using the opaque operation ID, Run ID and integer Run attempt and project generation. The enclosing project supplies its ID. Never return command text, storage identifiers, fences, deadlines or lease tokens in this field. The field confers no control rights.

Derive it at read time from the same workspace and task, joining `sandbox_workspaces.holder` to the current reserved or dispatched operation and its running Run. Check the target project, matching generation and fence, `operation.attempt = runs.attempts`, a valid Run lease and an unexpired foreground slot in creating or live state. Stale or inconsistent evidence yields null. A historical control replay is not a current activity snapshot. Refresh from the authorized read path before displaying progress.

Give the owner the safe recovery choices only after validating thread access. For inaccessible sources return a generic unavailable state with no source identity. A short reference disambiguates otherwise identical times. Use stable IDs for actions. Do not expose storage identifiers, raw provider errors or unauthorized source metadata.

| Evidence | State and actions |
| --- | --- |
| Eligible without an assignment | Off for this thread. Owner may enable access. A retained record never implies current access. |
| Assigned, idle, no prior generation | Waiting for first use. Indicate a staged import separately. No recycle button. |
| Creating or stopping | Starting or stopping. Disable conflicting actions until reconciliation. |
| Live | Running. Show the actual idle cutoff when known. Offer owner recycling only when quiescent. |
| Idle after a prior generation with intact storage | Sleeping. Show last reset when known and explain that the next use starts clean compute. |
| Paused, revoked, unknown outcome, missing storage, deleting or cleanup failure | Show the specific restriction and permitted recovery first. Keep a disappearing assignment's pending cleanup in History. Hide completed deletion. |

Use the existing authorized thread downloads for View files. Label them as published thread files, retain available attribution and show an empty-state explanation. In `store_threads.py` extend `exports[]` with nullable `agent_id` and `agent_name` from the same workspace, thread, Run and pinned Agent version. Use `source_scope=sandbox` only for a matching completed export in `sandbox_operations` whose workspace, task, run and `outcome.file_id` match the published file. Otherwise use `source_scope=thread` with no project claim. Fall back to a thread label for legacy data. A Run target or the file creator alone cannot establish project origin. Keep the original download authorization and path. Never enumerate a private volume or wake compute on view. Keep capture, read-only import, independent copy and incident inspection under More or History with the existing authorization and generation checks. Distinguish a read-only baseline, an independent seed and no seed. Offer disabling assignment separately from recycling. Confirm recycling with the effect on installs, services and peers. Confirm project deletion separately by project, after compute stops. Keep downloads after deletion. A flat list of every record made these consequences hard to infer.

### 3. Make assignment identity a server guarantee

Keep the existing control endpoint, request digest and optimistic revisions. A disabled UI button alone cannot protect against other tabs or API clients.

1. Authenticate the current actor and tenant, check thread access and ownership, then check the existing request journal. Return a matching replay and reject a changed digest. For a new request require the current thread revision and validate the roster, pinned version, mode, confirmation and explicit project scope.
2. For a fresh dedicated or shared request check deployment availability and current profile status before considering an equivalent choice. Disabled, paused or revoked returns HTTP 422 `sandbox_unavailable`. None remains available and an already unassigned participant returns 200. Compare the effective mode and identity before any detach. Matching None, or the same authorized assignment with no alternate ID or the same ID, is a no-op. Preserve the holder, fence, generation, revisions, processes and files even during a lease. Record the request result only. No-op handling cannot activate a paused grant or bypass access checks. An explicit different ID is a real assignment request.
3. For dedicated restoration with no ID, consider only unassigned nondeleted records for this workspace, thread and Agent. Recheck the exact profile revision, Skill release set, access to staged inputs and seeds, state, lease and storage evidence. A prior generation, volume binding, staged seed of either kind, saved content or uncertain history rules out treating a record as empty. Do not infer emptiness from a zero byte count.
4. Prefer one compatible meaningful project to empty records only when there is no blocked meaningful history. If several qualify, return a choice-required response without mutating anything. Offer dated, distinguishable authorized candidates and resubmit with the chosen ID and current revision. If meaningful history is unavailable or uncertain, explain the block and require explicit recovery or an explicit eligible choice. Never silently substitute empty storage. When no meaningful history exists, reuse the earliest compatible empty record by creation time and ID, or create one new project if none is compatible. Shared mode keeps its existing explicit group and confirmation rules.
5. Revalidate on commit under the lock order in `docs/DATABASE.md`, locking involved project rows in stable order. Use recorded volume state in the transaction and provider verification on authorized use outside it. Conflicts require a refresh. A missing or changed binding fails closed, with no replacement. Keep existing stop and fencing semantics on actual detachment. A new message uses the current assignment. A checkpoint retains its original target and fails closed when access has changed.

#### Candidate classification and transaction boundaries

Treat a record as meaningful if any of these hold — `generation > 0`, a nondeleted `sandbox_volumes` row, any `sandbox_instances`, `sandbox_seeds`, `sandbox_revisions`, `sandbox_captures` or `sandbox_operations` row, nonempty `sources`, a non-null `reset_at`, `failure`, holder or reaper, or `state != 'idle'`. Exclude completed deletion. Any contradictory evidence blocks automatic reuse. For an unassigned candidate require an exact dedicated Agent, grant and Skill match, current access to retained and in-flight sources including the joining pinned version, no conflicting lease or incident, and intact recorded bindings where previously provisioned. Reuse `validate_seed` before restoration and again on use. For every baseline and uninstalled copy validate the revision author and manifest, ready capture, same-workspace nondeleting source and current author access to both tasks. An installed independent copy no longer requires the source. A revoked or corrupted dependency is unavailable.

For an eligible new dedicated assignment without an explicit ID, count reusable meaningful records (`RM`), blocked meaningful records (`BM`), reusable empty records (`RE`) and incompatible empty records (`BE`). Only proven empty records may enter the last two groups. Treat uncertain evidence as blocked meaningful history. Any number of incompatible empty records may remain in History. Ignore them for automatic selection without modifying or deleting them. Explicitly selecting one still fails.

| Condition | Outcome before detach |
| --- | --- |
| `RM >= 2 or (RM == 1 and BM >= 1)` | HTTP 409 `sandbox_choice_required`. Require an explicit meaningful choice and show the blocked warning even when only one can be selected. |
| `RM == 0 and BM >= 1` | HTTP 409 `sandbox_history_unavailable`. Offer recovery. An empty record cannot bypass this block. |
| `RM == 1 and BM == 0` | Restore the single reusable meaningful project. |
| `RM == 0 and BM == 0 and RE >= 1` | Reuse the earliest compatible empty record by creation time and ID, even if an older incompatible empty record exists. |
| `RM == 0 and BM == 0 and RE == 0` | Create one project, including when all previous records are incompatible and empty. |

Use the existing `{"error":"sandbox_choice_required"}` or `{"error":"sandbox_history_unavailable"}` response. Raise a `Problem` before any mutation and roll back the transaction. Neither error creates a `sandbox_controls` entry. Do not add arbitrary detail fields to the generic API error handler. On either code, the owner reloads `GET /api/tasks/{task_id}/sandboxes` and the thread snapshot for the current `sandbox_revision`. Use only that participant's authorized, unassigned `recovery=reusable`, `meaningful=true` rows as choices. Supply the additional `meaningful` boolean only to the owner for retained records. Require matching revisions, refresh on drift and retry an explicit selection with a fresh request ID, current revision and full project ID. On commit recheck eligibility even if the thread revision did not change. Refuse an explicit invalid seed with 409 `sandbox_invalid_seed` and a mismatched in-thread project with 422 `sandbox_incompatible`. Conceal foreign IDs with 404. Conflicting request digests and stale edits retain their 409 responses.

Pre-discover the current, shared, candidate and required seed-source task and project IDs with scoped reads before any row lock, including the task lock currently taken by `authorize`. Recheck authorization under locks. Take configuration, tasks, Runs, messages, roster and assignments, projects, instances, volumes and attachments, operations, revisions, thread files and effects in that order as needed. Within each class take `FOR UPDATE` locks in ascending ID order, including both old and new projects before `assign` or `detach`. Rediscover under lock. If the set changed, roll back and restart discovery with a bounded retry, then return a stale conflict. Never acquire a source task lock after a destination project lock. Do not make provider calls in the transaction.

Keep the existing generation-2 tables and their historical records. Bulk deletion or merging based on labels would risk losing files or changing checkpoint meaning.

### 4. Keep activity and failures attributable

Derive progress in the live UI from the selected thread, run, attempt, tool call and sandbox operation identities. Match starts and results by identity, order by durable event sequence, and clear pending activity on completion, cancellation, failure, run replacement and navigation. Rehydrate from the authorized snapshot after reconnect. Preserve unsent input, open confirmations and pending request identifiers through language changes. Render localized labels in English and Simplified Chinese, leaving authored names, paths and output alone.

- Extend `session_revisions` with an ordered fingerprint of visible sandbox state. Preserve ordinary membership, workspace, Channel and delegated-task authorization and existing event, catalog and channel invalidations. Include `tasks.sandbox_revision`, assignments, project IDs and revisions, visible state, generation, reset, expiry, failure, incident, seed, capture and cleanup changes, plus visible profile revisions and enabled or revoked flags. Include the same nullable `active_operation` in `session_revisions`. Acquisition, replacement, takeover and clearing change the visible fingerprint even if no new phase arrives. Renewing an otherwise valid lease alone does not. Sort nested IDs. Compare a stable JavaScript-safe integer digest of the combined values. A maximum revision alone misses independent updates and disappearing rows. Exclude inaccessible tasks, private source details and lease-only renewal timestamps. Through the existing WebSocket, refresh the current authorized thread and profile list together on change, including idle reaping, paused profiles and deletion with no new Run events. Coalesce updates, guard route and response ordering and keep draft and pending choices intact.
- Read all current Runs, including concurrent participants and handoffs. Expose event `seq` for stable per-Run ordering. Match model requests by Run and request ID, and tool results by Run, turn and call ID via receipt sequence, never by tool name or the last Run alone. Emit `will_retry` on `model_attempt_failed` using the actual `can_retry` decision in `deep_model.py`, including attempt, time and budget checks. A zero delay can still precede a retry. Older events without the flag require an observed next attempt.
- Use model request, attempt failure, retry and final outcome evidence. Show a retry only if another attempt is scheduled or observed. Preserve a terminal 503 separately from an earlier timeout.
- Keep the tool name and bounded reason with its own receipt even when the overall run completes. For a DNS refusal use wording such as “Web search stopped because DNS returned a nonpublic address. Ask the operator to check Worker DNS.” Link a model error to the model and a blocked project to that project. A web request alone never advances the sandbox state.
- Where execution lacks a start event, emit a minimal typed phase at the authorized operation boundary. Show startup only on creation evidence, and execution only on dispatch. Classify only an unambiguous direct install invocation such as `npm install` as installing. Use a generic command label for scripts, pipelines and uncertain cases. Never add command lines, prompt text, URLs or raw exceptions to progress events. A completed tool result cannot invent earlier timing.

Write a bounded `sandbox_phase` event to `run_events` under the existing Run lease, holder, generation and fence checks. Use the enclosing Run ID plus `attempt`, `project`, `operation`, `call_id`, `generation` and `phase`. Record `starting` at the checked creation transition in `Engine.mark`. Record `running` or `installing` immediately before command dispatch in the checked transaction that marks dispatch, or in a fresh checked transaction after input staging if staging already marked dispatch. A staging-only operation never signals a command. Commit before provider I/O. End only the matching operation on result, superseded attempt, fence loss or terminal state. Replays never emit fresh starts. On reconnect or refresh, display only the newest `sandbox_phase` whose project and `(operation, run, attempt, generation)` match the current project's `active_operation` tuple `(id, run, attempt, generation)`. A reserved operation may keep its ID across attempts. A missing or null field, a mismatch, or no matching phase clears the phase indicator while retaining the project's lifecycle state. Never revive activity from historical events alone.

Classify only space-separated literal tokens matching a complete simple command starting with `npm install`, `npm ci`, `pip install`, `pip3 install`, `uv pip install`, `uv sync`, `apt install` or `apt-get install`. Allow only ASCII letters, digits and `_./@=:+,-` within tokens. Reject quoting, escapes, shell operators, variable expansion, redirection, substitutions, wrappers, scripts, tabs and line breaks for classification. Everything else is generic running. Classification never changes execution or stores the command in the event.

### 5. Select a resolver only for direct public web tools

Preserve the five-group contract from `agent-configuration`. New versions grant or remove both built-ins together through `web`. Transport policies and receipts remain distinct. Existing granular pins stay unchanged. `current_time` remains in `conversation`. No group is implicitly enabled by a DNS setting.

Use the existing per-connection resolver interface in `src/agentos/web_fetch.py`. Supply a shared policy factory explicitly at the direct fetch and search call sites, including weather geocoding and forecast. Keep the generic backend default unchanged because MCP also uses it. Validate `AGENTOS_WEB_DNS_MODE` on Worker startup. Omission means `system`. Reject unsupported or blank values. Do not expose selection to Agent configuration, prompts, tool arguments or the browser.

| Operator configuration | Direct page fetch | Weather and web search |
| --- | --- | --- |
| Default `system` | Current system resolution and pinned public dialing | Same |
| Explicit `google_doh` | Fixed encrypted lookup and pinned public dialing | Same |
| Either mode with `AGENTOS_WEB_SEARCH_PROXY` | Selected direct mode | Existing explicit search proxy only, with no direct retry |

Use the [Google Public DNS JSON API](https://developers.google.com/speed/public-dns/docs/doh/json) at the fixed HTTPS endpoint `https://dns.google/resolve`. The diagnostic used this endpoint with a dedicated transport bootstrapped from Google's public resolver addresses `8.8.8.8` and `8.8.4.4`. Restrict bootstrap to that host and port 443, verify the TLS certificate for `dns.google`, and refuse redirects, cookies, credentials, ambient proxies and recursion. Never hard-code addresses for target websites.

1. Apply URL, port, literal and hostname checks before either resolver. For direct Web tools normalize case, IDNA and a trailing root dot, then deny exact or label-boundary matches for `svc`, `cluster.local` and existing forbidden suffixes including `local`. Reject single labels. Repeat for every redirect and CNAME target, including `agentos-api.test-1.svc` and `agentos-api.test-1.svc.cluster.local`. Never send forbidden names, literals or derived search-domain candidates to external DNS. A forbidden alias ends the lookup without querying that alias. Leave internal Service and MCP resolution untouched. Send only the canonical hostname, query type and fixed protocol options including `edns_client_subnet=0.0.0.0/0`. Use an isolated async client and suppress request URL logging. The public resolver can still observe requested hostnames and the caller's network address.
2. Query A and AAAA concurrently within the existing end-to-end budget, capped at five seconds for the pair. Bound each wire and decoded reply to 64 KiB, 64 records and eight alias hops. Validate HTTP status, response shape, question identity, DNS status, completeness and alias chains. Reject loops, malformed, unrelated or prohibited answers. Require a matching question, numeric `Status=0` (NOERROR) and `TC=false` even for an empty family. NXDOMAIN and SERVFAIL both fail. Allow a valid no-data response for one family only when the other supplies valid public addresses. A timed-out family is incomplete. Cancel outstanding work on error or caller cancellation. Do not cache across calls or weaken the connection checks to reduce latency.
3. Validate every returned address including mapped IPv6. Refuse the entire mixed set. Dial only approved literals with the original host header and TLS identity and retain peer checks. Repeat validation for each redirect and new connection. Keep existing fetch content, byte, timeout and redirect constraints. No external fallback after system refusal, no system fallback after encrypted failure and no automatic mode change based on an address.
4. Carry an optional allowlisted reason from the exact failure site through search error translation, grouped exceptions, tool adapters and persisted receipts. Retain the top-level error codes. Use `dns_non_public` only for a prohibited address in DNS results and `dns_lookup_failed` for failed or unusable resolution, preserving timeout semantics. Keep literal, port, origin, proxy and content failures distinct. Older evidence with only an error code gets a generic explanation. Do not infer a DNS cause from `search_unavailable` alone.

#### Failure attribution and storage

Give both direct tools one absolute monotonic deadline, the minimum of the remaining Run budget and their existing tool limits (10 seconds for fetch, 15 for search). Pass the remaining Run budget into search from the built-in adapter too. Bind the deadline in the per-call resolver closure. Each DNS phase has an inner timeout capped at five seconds and the remaining budget including redirects. Track the active phase through cancellation so an outer tool timeout during DNS has the same mapping as the inner timeout. An already exhausted or expired Run retains its own deadline outcome. Propagate external cancellation, cancel sibling work and close resources within the same budget.

| Failure at the direct resolver | Fetch error | Search or weather error | Optional `reason` |
| --- | --- | --- | --- |
| Well-formed prohibited address, including mixed sets | `fetch_destination_denied` | `search_unavailable` | `dns_non_public` |
| DNS phase timeout | `fetch_timeout` | `search_timeout` | `dns_lookup_failed` |
| Empty pair, malformed address or alias chain, invalid reply, failed DNS transport or other lookup failure | `fetch_network_error` | `search_unavailable` | `dns_lookup_failed` |
| Preflight name, literal, port, peer, proxy, origin, provider or content failure | Existing code | Existing code | Absent |

Carry a typed optional reason on trusted Web problems. Preserve it in `_translate_search_error` through nested exception groups and Exa callbacks before generic wrapping. For simultaneous DNS failures prefer a prohibited address, then timeout, then lookup failure. Preserve cancellation separately. In `deep_execution.py` build both safe `ToolProblem` payload and receipt from the same error pair. In `general_tools.py`, update the early error branch of `sanitize_tool_diagnostic_result` to preserve only these tool, error and reason combinations for the corresponding built-ins. Strip unknown, wrong-type, mismatched and third-party reasons. Check `tool_calls.result` and sanitized `trace_payloads.tool_result` after persistence and reload. Link the UI through the result's receipt sequence to the matching run and call. Omit private target arguments from denied diagnostics and never copy raw exception text into new fields.

An operator can also restore real system resolution upstream and keep the default. Changing the whole cluster's DNS would affect unrelated workloads. A search proxy alone cannot repair direct page fetches. Automatic public retries would disclose names and could defeat deliberate DNS policy. The opt-in choice keeps that decision with the operator.

## Risks / Trade-offs

- External hostname disclosure and local policy differences → Document the trust boundary and keep system mode unless external resolution is permitted. Do not send private diagnostic inputs.
- Extra DNS latency or blocked resolver egress → Use bounded concurrent lookups, fail closed and expose the lookup stage. Successful resolution cannot promise origin availability.
- Older clients and concurrent edits → Keep additive fields and existing request formats. Refresh stale inventory and require user choice on ambiguous recovery.
- Delayed provider reconciliation → Show pending operations, disable conflicting actions and preserve incident inspection. Never claim files were deleted on acceptance of a cleanup request.

## Migration Plan

1. Run deterministic tests, the isolated browser cases and chart validation. Render both standalone and managed Workers with the optional `worker.webDnsMode` enum in `deploy/helm/agentos`. Use `system` in `values.yaml` and require the string enum `["system", "google_doh"]` in `values.schema.json` when present. Omission and explicit `system` render identical workload templates. Reject empty strings, whitespace and non-string values before defaulting. Set the environment variable only on Worker containers. Validate startup for non-Helm use too.
2. Upgrade the application and UI with the default mode. No SQL migration, project reassignment, storage cleanup or host change is required. Check a legacy thread, a new dedicated thread and a failed lookup. Preserve all pinned versions and existing controls.
3. On an approved isolated minikube release, compare system mode and an explicit `worker.webDnsMode=google_doh` override on the same network. Check all Workers, verify real sourced lookups and verify a denied restricted destination with zero sandbox operations. Independently verify real sandbox startup, recycling and file persistence. Record external failures separately.
4. Roll back the DNS setting to `system` and roll only the affected Workers. Verify the previous behavior and service health. A full application rollback can use the previous generation-2 build with its matching chart and values. Preserve all projects, pins and evidence. Enabling encrypted DNS on any existing installation is a separate operator action.
