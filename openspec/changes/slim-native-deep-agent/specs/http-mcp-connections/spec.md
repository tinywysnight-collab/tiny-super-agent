# http-mcp-connections Specification

## ADDED Requirements

### Requirement: Disclose large MCP toolsets on demand across summarization

When an executing Agent or specialist subagent selects eight or more MCP tools, the Worker SHALL mount a per-agent read-only `/mcp-tools/<scope>/` catalog, bind each tool after `read_file`, keep unlocked tools bound across summarization, and deny cross-agent access. Premature calls to authorized deferred MCP tools SHALL return a recoverable `tool_not_enabled` `ToolMessage` with the `SKILL.md` path, while unauthorized calls SHALL fail closed with `invalid_tool`.

#### Scenario: Unlock selected MCP tools lazily and retain them after summarization

- **WHEN** an Agent with ten selected MCP tools starts a run, reads `/mcp-tools/main/<operation>/SKILL.md` to unlock one operation, and later triggers automatic conversation summarization
- **THEN** turn one omits the ten full MCP JSON schemas, the read operation becomes callable on the next turn, and that unlocked operation remains bound and callable on turns after summarization compacts earlier messages.

#### Scenario: Recover when an authorized deferred MCP tool is called before unlock

- **WHEN** an Agent with eight or more selected MCP tools invokes one of its authorized deferred MCP tools before (or in the same turn as) reading its `/mcp-tools/<scope>/<slug>/SKILL.md` entry, and in a separate run attempts to invoke an unauthorized tool
- **THEN** the premature authorized deferred call returns a structured `tool_not_enabled` error `ToolMessage` pointing to its `SKILL.md` path without aborting the run so the unlocked tool succeeds on the next turn, while the unauthorized tool call fails the run with `invalid_tool`.

#### Scenario: Enforce per-agent isolation on lazy MCP tool mounts

- **WHEN** a parent Agent and a specialist subagent each mount eight or more distinct MCP tools under `/mcp-tools/main/` and `/mcp-tools/sub-<agent_id>/`
- **THEN** each Agent can read and unlock only its own `/mcp-tools/<scope>/` entries and receives permission denied on any write or cross-scope read, ls, glob, or grep.

### Requirement: Reuse MCP sessions within a run and report recoverable tool errors

The Worker SHALL reuse an initialized Streamable HTTP MCP session per server and credential revision within one run and close sessions on exit. Missing required top-level fields or read-only MCP failures/timeouts SHALL return a structured error `ToolMessage` without aborting the run. Tool outputs exceeding 4,000 tokens (~16 KB) SHALL offload to `/large_tool_results/` for paged `grep` and `read_file` access.

#### Scenario: Multiple reads to one MCP server share a run session

- **WHEN** an Agent invokes three tools on the same MCP server under the same member credential during a single run
- **THEN** the Worker initializes the MCP session once for that server during the run, reuses it for all three calls, and closes it on run exit.

#### Scenario: Missing required argument or read-only tool failure allows model recovery

- **WHEN** the model calls an enabled MCP tool while omitting a required top-level input field or calls a read-only MCP tool that times out or returns a remote error
- **THEN** the Worker returns a structured error result to the model without terminating the run so the model can supply the missing argument or report the unavailable source in its reply.

#### Scenario: Offload mid-size tool outputs at the 4,000-token eviction threshold

- **WHEN** a tool returns a ~20 KB text payload (exceeding the 4,000-token eviction threshold) during a run
- **THEN** `MeteredFilesystemMiddleware` offloads the payload to `/large_tool_results/<call_id>` and returns a compact preview with paging guidance instead of keeping the full payload inline in subsequent model turns.

### Requirement: Fail closed on uncertain in-flight write tool outcomes

Before dispatching any non-read-only business tool, the Worker SHALL persist an in-flight write reservation with an idempotency key. Pre-effect rejections (`401` consent, `403` denial, or `400`/`422` validation) SHALL release the reservation, whereas post-dispatch timeouts, transport drops, HTTP `408`/`502`/`503`/`504`, or an orphaned `pending` reservation found on Worker lease takeover SHALL mark the reservation uncertain and fail with `tool_outcome_unknown`.

#### Scenario: Non-read-only MCP timeout stops blind model retry

- **WHEN** an Agent invokes a non-read-only MCP tool and the transport times out or drops after the request is sent
- **THEN** the Worker records the reservation as uncertain with its idempotency key and fails the run with `tool_outcome_unknown` instead of returning a recoverable tool error to the model.

#### Scenario: Sudden Worker exit leaves an in-flight write reservation

- **WHEN** Worker A persists a `pending` write reservation and exits abruptly before recording completion or failure, and Worker B reclaims the expired run lease
- **THEN** Worker B promotes the leftover `pending` reservation to `uncertain` and fails the run with `tool_outcome_unknown` without re-dispatching the external write.

#### Scenario: Definite pre-effect rejection releases write reservation

- **WHEN** a non-read-only MCP call is rejected before side effects with `401` consent required, `403` access denied, or `400`/`422` schema rejection
- **THEN** the Worker releases the reservation without `tool_outcome_unknown` and either enters personal OAuth consent (`401`) or reports the definite rejection.

## MODIFIED Requirements

### Requirement: Identify thread senders and preview assistant replies

Thread messages SHALL prominently identify the member, responding Agent or external author, with a decorative avatar and secondary timestamp. GitHub comments SHALL show the login and a GitHub source badge. PR and commit updates SHALL have a distinct localized PR update label.

#### Scenario: Scan a conversation and expand a reply

- **WHEN** a member opens a thread containing comments, updates and assistant replies
- **THEN** the member can distinguish each sender in either locale, including on previously synchronized messages.
- **AND** automatic PR updates are styled as compact sync events. Imported comments show their original author and a distinct comment label. A recognized source URL is presented as a labeled link. A comment can offer “Request agent review” to create an approval card. The two approval destinations have distinct visible labels and icons, and Ignore has an accessible name in both languages.
- **AND** the latest thread message starts fully expanded. Earlier assistant replies exceeding three rendered lines start collapsed to three lines. A new message updates these defaults, preserving explicit user choices. Long replies have a keyboard-operable expand and collapse control. Short replies are fully visible. The state is independent per message and survives live updates and language changes in the open thread. Question and approval controls remain available.

#### Scenario: Read a delegated reply in the parent thread

- **WHEN** a member reads a synthesized reply produced after in-process specialist subagent delegation (or views any historical delegated thread record)
- **THEN** the parent thread displays the responding Agent's sender row with avatar, timestamp and three-line disclosure behavior, while tool calls and usage record the specialist subagent's executed operations on the run.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits and active tools. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.

### Requirement: Scope discovered MCP guidance to its server

The workspace SHALL retain optional server usage instructions from successful MCP discovery alongside the tool catalog. Model-facing guidance SHALL identify its server, apply only to that server's tools selected for the executing Agent, and appear at most once per active server in each model request regardless of how many tools from that server are enabled. Servers that omit instructions SHALL remain usable through their selected tool descriptions and schemas.

#### Scenario: Isolate guidance across servers and selections

- **WHEN** two registered servers provide different conventions and an Agent selects ten tools from server A and zero from server B
- **THEN** the model receives the ten tool definitions from server A with server A's convention included once rather than repeated ten times, and receives no guidance from server B
- **AND** an Agent with tools from both servers receives each server's convention once, scoped to its originating server.

#### Scenario: Refresh or remove optional guidance

- **WHEN** a successful discovery refresh changes a server's instructions and a subsequent refresh omits them
- **THEN** a new run after each refresh uses the updated or absent guidance respectively, and the selected tool remains callable through its own definition.
