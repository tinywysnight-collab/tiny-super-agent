# Design

## Context

On 2026-12-12 the requested behavior was to name a workflow and its target in Conductor while keeping the platform general. The follow-up decision reserved `/workflow` as a single command. Members can pick a suggested definition, type the complete command or paste it from another source. The same submission rules apply to all three.

### Provisioning outcome on 2026-12-12

The operator requested direct provisioning of the prior configuration with access from Workflows. The administrator create operation stored one revision of `code review` in the designated workspace. A database check and a browser load confirmed both assignments, all instructions, the verifier and the shared criterion. No task, run, message or model call was added. The deployment restored five Worker heartbeats after the API restart. The instance retains its own definition ID. The browser uses the existing manual submission path. This check covers provisioning only. At that point named dispatch, edits and disabling still needed separate verification.

### Editing and selection on 2026-12-12

The operator reported that typing a slash showed no suggestions and loading a saved plan could not persist a replacement Agent. The new composer offers keyboard and pointer selection and accepts complete typed or pasted commands. The administrator can inspect the saved plan, replace any Agent, edit the criteria, save the next revision, copy the workflow or disable it. The save path excludes the request and never queues work. Isolated API and Chrome tests exercise these paths, including two-tab conflicts and lost responses. Full casebook verification remains separate.

On the same date, a disposable copy of the designated database accepted the picker and both command spellings. Swapping the reviewer and verifier on the copy advanced the revision, preserved the original launches and rejected a stale edit. The desktop and narrow-screen checks at port 5184 confirmed the actual catalog, editable Agent choices and suggestions without saving or sending. The API and five Workers were refreshed together. All five reported fresh heartbeats and were eligible to claim work. The original definition remained at revision 1. The automated checks passed with 743 backend tests and 93 browser tests.

The current `src/agentos/static/workspace.js` composer posts to `POST /api/tasks`. `Store.enqueue` in `src/agentos/store.py` handles replay, tracked-source reuse, typed mentions and Agent selection. A single candidate bypasses the model. `src/agentos/runtime.py` selects an Agent version from multiple candidates. Adding a workflow name to that prompt alone misses several of these paths.

The sibling change `add-review-verification-workflow` supplies a manual form, `POST /api/workflows/review` and `src/agentos/review_workflow.py`. It has no reusable catalog. This change depends on that execution contract for one integration and leaves the sibling's scope intact. See the [proposal](proposal.md) and the deltas for [routing](specs/workflow-routing/spec.md) and [conversations](specs/task-conversations/spec.md).

## Goals / Non-Goals

- Resolve a deliberately named target before ordinary Agent shortcuts and keep routing independent of execution.
- Share the same authorization, execution, recovery and accounting for the manual and named forms of a plan.
- Keep the first contract small. Each launch takes one free-text request. Handlers describe and validate the information required inside it.
- Defer inferred workflow choice from topics, arbitrary workflow graphs, executable third-party handlers, schedules and model-generated plans.

## Decisions

### 1. Keep workflow types and saved configurations separate

A server registry maps a stable type key to a trusted handler. Registration happens at application assembly. Each handler validates and normalizes saved configuration, describes safe input requirements, checks local eligibility, prepares the plan, starts it in the caller's transaction and supplies the activity view. Each handler can have its own editor in Workflows. The Conductor composer and the Agent routing prompt never enumerate types.

```mermaid
flowchart LR
    W[Workflows editor] -->|admin saves configuration| C[(Workspace definitions and revisions)]
    M[Member] --> U[Conductor composer]
    U --> I[Authenticated task intake]
    I -->|ordinary request| A[Existing Agent routing]
    I -->|named workflow| R[Resolve name or pinned revision]
    C --> R
    R --> H[Registered handler]
    W -->|manual launch| H
    H -->|validated assignments| Q[(Tasks, runs and receipts)]
    A --> Q
    Q --> B[Workers]
    B -->|events and results| Q
    Q --> T[Thread and execution log]
```

A workspace definition stores its ID, workspace, normalized name key, active flag and current revision. Append immutable revisions with display name, description, type key, validated configuration and change author. Require the current revision when saving an edit or disabling. Keep name uniqueness within a workspace, including disabled names. Normalize names with Unicode NFKC, case folding and collapsed surrounding and internal whitespace. Reject empty names, control characters and selector delimiters. Preserve original spelling for display. Store no sample request, raw credentials, prior thread IDs or completed results in definitions.

Use the existing administrator permission (`plugin_admin`) for catalog writes. A regular member can launch an eligible definition and still use the manual form. Admin ownership of a reusable configuration confers no execution rights on the caller. The authenticated session determines membership. Never trust client claims about workspace, caller, handler or grants.

### 2. Route explicit requests without an inference step

Provide authenticated list and management operations under `/api/workflows/definitions`. Return only safe summaries to the picker, including ID, revision, display name, description and input hints. Keep configuration editing separate. A saved definition contains stable Agent references. Agents resolve to their authorized versions at launch, as in the manual path. A saved definition never pins an administrator's personal connection.

Extend the new-assignment request at `POST /api/tasks` with an optional `workflow` selector carrying `id` and `revision`. Omit `agent_id` in that case. The selected chip is separate from the editable `text`. Clearing it restores ordinary composition. A structured workflow selector and an Agent ID conflict. Reject unrecognized plan parameters. A direct Agent ID by itself is authoritative, including an Agent detail page submission. Replies, internal enqueues, event consumers and synchronized messages bypass new-assignment parsing altogether.

| Incoming new assignment | Decision |
| --- | --- |
| Bound workflow chip | Use its exact ID and revision. The entire text is payload. |
| Direct Agent ID or leading Agent mention | Keep existing Agent handling. A mention inside an already selected workflow payload is data. |
| Leading `/workflow` | Open the authorized list. Typing more filters names. An empty command never creates a task. |
| Typed or pasted `/workflow Inventory Total red 3, blue 4` | Resolve one whole catalog name on send. If two names fit, ask for a selection or a quoted name. |
| `/workflow "Inventory Total" red 3, blue 4` | Resolve the entire quoted name and preserve the remaining request. |
| “Use the Inventory Total workflow to total red 3, blue 4” | Match a leading invocation and delegate the request “total red 3, blue 4”. |
| No invocation | Continue tracked-source reuse, ordinary mentions, sole-candidate or automatic Agent selection unchanged. |

Use anchored recognition of both supported languages regardless of interface locale. Accept the English pattern `Use [the] <name> workflow [to] <request>` and its Simplified Chinese equivalent, including optional name quotes and a separating comma or purpose marker. Support mixed-language requests that retain the English word “workflow” in a localized instruction. Also allow the workflow noun before a quoted name. The request can begin with any verb. Match normalized name keys while slicing the original text. Do not translate or rewrite the payload.

Start suggestions on a leading slash. Recognize the complete command `/workflow` case-insensitively, allowing horizontal whitespace after the slash as in `/ workflow`. Require whitespace or the end of the message after the command. A saved name never registers its own slash command. Bare slash-prefixed names, `/workflows`, `/workflow/data` and `/usr/local/bin` stay outside workflow routing. Names in prose, quotations or code blocks carry no authority.

Drive suggestions from the current draft value so typing, pasting and restoring a draft behave alike. Show matches after the command, allow Escape to dismiss without altering text, and never auto-select the first match. Enter on an explicitly highlighted option selects it without sending. A pointer or keyboard choice consumes the command and matched name, binds the selection and retains any task text. Members can then type or paste the rest. With no highlighted option the ordinary send action submits a complete command. An incomplete command stays editable. No input, paste or selection event initiates work.

For an unbound command, send the original text to the server. Resolve the name from the current authorized catalog independently of UI state or keystroke history. Match only names ending at whitespace or the end of the input. If multiple names fit, allow the member to select one or quote the exact name. Reject unknown names, unclosed quotes and missing input without falling through to an Agent. Use the original text offsets to preserve the request, including internal spacing and line breaks. A pasted command carries no previous request ID, grants or hidden selection. An intentional new send receives a fresh request ID. A retry preserves its original ID.

This bounded grammar covers deliberate invocations in either interface language. A model-only choice would add latency and could authorize a different target based on quoted material. Free-form requests outside the supported patterns continue through ordinary routing. Show syntax examples and a keyboard-accessible picker so callers can choose deterministically. Use handler metadata for examples and required inputs. When a workflow does not accept per-turn effort, hide the automatic Agent default for a bound selection, preserve the ordinary draft setting and reject explicit unsupported overrides with a correction. Avoid sending an implicit override for typed or pasted workflow launches. Keep server validation authoritative.

### 3. Make acceptance atomic and retries independent of later edits

```mermaid
flowchart TD
    S[Authenticated new submission] --> D{Known member request ID?}
    D -->|yes| K{Same intent and still a participant?}
    K -->|yes| O[Return original task]
    K -->|no| X[Conflict or access denied]
    D -->|no| E{Picker, /workflow or named instruction?}
    E -->|no| A[Existing task intake]
    E -->|yes| V[Resolve authorized revision and validate inputs]
    V -->|invalid or ambiguous| F[Explain correction and retain draft]
    V -->|valid| P[Handler prepares plan and checks references]
    P -->|unavailable| F
    P -->|ready| T[Commit launch, assignments and queued event together]
    T -->|failure| Z[Roll back all launch records]
    T -->|success| B[Run and resume through existing task machinery]
```

Reuse the existing request namespace across task, reply and manual endpoints. Within the write transaction, check `(workspace, author, request_id)` before looking up names, revisions or tracked sources. Check current thread membership before returning any replay. Compare the submitted intent, including entry point, original text, explicit selector or command and caller-supplied options. Persist the resolved ID and revision separately from that intent. An identical typed command can therefore recover its original result after a catalog change. A changed entry point, target, revision or payload returns a conflict. Distinct new submissions use fresh IDs.

For new launches, validate enabled state, revision, Agent references and caller eligibility again under the transaction. Use local checks only. The handler returns a validated plan and the platform writes the parent, membership, immutable launch record and initial assignments in the same transaction as the queued event. Keep original submitted text in the timeline and the extracted payload in execution input. On any failure roll back. Return a localized correction for invalid inputs, a refresh prompt for stale choices and an indistinguishable unavailable response for inaccessible or missing IDs. Never reroute a rejected workflow request.

A request receipt must distinguish named and manual launches even when the resulting Agent and plan coincide. Retain the legacy replay path for existing rows. The browser retains the original request ID and submitted selector through lost responses and refreshes. A catalog refresh cannot rewrite a pending submission.

### 4. Adapt the existing handler and prove independence

Move the manual adapter's plan construction and launch behind the registered boundary. Its configuration includes ordered Agent slots, per-node instructions, join policy and verifier. Following `add-inline-verify-command`, the member supplies optional criteria in a separate `/verify` line at launch. The provisioning outcome above records historical behavior. It retains validation limits, read-only collection, the original failure barrier, native verification policy, usage and resume behavior. Both the saved and manual entry points call this same execution code. Avoid calling an HTTP endpoint from inside another endpoint or starting a parent before validating all participants.

Use a test-only inventory handler with an item-count input contract, one existing Agent assignment and a controlled model. It requires neither a join nor a verification role. Load it through test composition only. Run the same generic tests with this handler alone and with both handlers installed. Exclude business names, domain imports, stage keys and provider patterns from the new resolver, picker and shared routing instructions. A conditional in the router for each provider would make the second registration require a product edit.

### 5. Preserve the task boundary after launch

The parent carries launch identity, revision, original display name, selection method and a reference to the accepted plan. Show one Conductor card and the existing thread view with handler progress. Keep private configuration out of generic events. A pending child question resumes with the existing question ID and authorized actor. A replacement Worker reads accepted assignments and stage state, without re-resolving a name or re-running completed work. Continue to enforce current tool and connection grants at the execution boundary. An unavailable handler must surface an actionable failure and cannot fall back to Agent dispatch. Count real model and tool receipts once. Selecting a workflow adds no model usage.

## Risks / Trade-offs

- **Name collisions and stale tabs.** Reject ambiguous command boundaries, check revisions on bound selections and preserve drafts on correction.
- **Unintended execution from text.** Parse only the first instruction of an authenticated new assignment. Render catalog strings as untrusted text and never execute them as configuration.
- **Divergence from manual behavior.** Share the handler and compare persisted assignments and outcomes on both paths. The sibling change remains independently verifiable.
- **Unsupported phrasing.** Keep accepted patterns visible in both languages. Measure requests for broader language coverage before adding model-assisted suggestions.

## Migration Plan

1. Add definition, revision and launch storage through the existing idempotent database initialization. A workspace with no supplied configuration starts empty. Never infer reusable workflows from historical tasks.
2. Make the existing handler available before offering it in Workflows. Integrate its sibling changes or carry the equivalent execution contract on the same branch. Check manual launches, replies and ordinary routing on an upgraded fixture.
3. Deploy compatible API and Workers before refreshing UI assets. Publish one definition in an isolated workspace and run the [casebook](testcases.md).
4. For the designated workspace only, provision the saved definition once through the authenticated administrator create operation. On 2026-12-12 the operator selected `code review` as the final display name. The local file `workflow-definitions/code-review.json` under the instance runtime directory holds `name`, `description`, `type` and `configuration`. The configuration retains the two ordered parallel assignments, all-results join, verifier and per-node instructions. Supply the shared criterion on the launch request. It excludes the earlier request, target, IDs of runs and credentials. Keep the file outside version control. Use controlled equivalents in tests.
5. Validate references against this workspace before creation. On a name collision reuse an identical definition or report a conflict without overwriting. Record the returned definition ID for the rollout. Verify the catalog contains a single eligible entry and that creation did not start work. This is a one-time provisioning action, never a startup hook, a globally installed workflow or an implicit route. Later renames, edits and disables stand.
6. To roll back, stop new named launches and hide the picker first. Keep compatible readers and Workers until accepted work and pending replies finish. Retain additive storage and receipts. Restore earlier binaries only when no accepted launch depends on the new handler boundary.
