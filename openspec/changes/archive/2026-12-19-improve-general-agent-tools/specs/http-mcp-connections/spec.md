# HTTP MCP connections

## ADDED Requirements

### Requirement: Discover and read resources on selected MCP servers

Each endpoint-bound server resource grant SHALL enable paginated `list_mcp_resources`, `list_mcp_resource_templates` and bounded `read_mcp_resource` for that server alone, using its live endpoint identity, initiating principal and existing consent, credential revision and session rules. Changing `url`, `auth` or OAuth client settings or deleting the server retires the grant until rediscovered and reselected. Neither tool grants nor resource grants imply the other.

#### Scenario: Read a resource and inspect a template

- **WHEN** a member lists two pages, inspects a template and reads an advertised text URI on an authorized server
- **THEN** the results identify the server, URI and media type, reuse the authorized session and provide bounded text. A supported template can supply a concrete URI. Listing a second server requires its own grant, and an ordinary MCP operation still needs its own selection.

#### Scenario: Deny resource access after a credential or server change

- **WHEN** another member lacks personal consent, a URI is outside the advertised set, or the configured server is replaced or removed
- **THEN** personal authorization can resume once for the right initiator. Unauthorized reads and stale references cannot reach a different server or cause a direct URL or local file read. Unsupported protocol methods yield a recoverable unavailable result.

### Requirement: Receive image output from an authorized MCP operation

For selected MCP tools returning PNG or JPEG image blocks, the Worker SHALL validate and bound the image, make it available as a read-only file in the invoking scope and return a safe reference. Generation or editing requires an actual provider operation and its own grant. The system MUST preserve existing non-read-only dispatch and uncertain-outcome protection.

#### Scenario: Deliver an image produced by a selected tool

- **WHEN** a member asks an Agent with a selected image generation tool and file export to generate an icon and deliver it in this thread
- **THEN** a valid image from the provider is readable by a compatible model and downloadable after export. The receipt identifies the server and tool. A separate Agent without the tool cannot generate an image.

#### Scenario: Reject an invalid image without repeating the provider action

- **WHEN** a completed generation returns invalid or excessive image data, or transport is lost after dispatch of a non-read-only operation
- **THEN** invalid data produces no file and the member sees a result-validation failure distinct from an unknown outcome. A lost response preserves the uncertain write restriction. Neither case automatically repeats the operation.

## MODIFIED Requirements

### Requirement: Disclose large MCP toolsets on demand across summarization

With file reads enabled, when an Agent selects eight or more MCP tools, the Worker SHALL mount a per-agent read-only `/mcp-tools/<scope>/` catalog, bind each tool after `read_file`, keep unlocked tools bound across summarization, and deny cross-agent access. Premature calls to authorized deferred MCP tools SHALL return a recoverable `tool_not_enabled` `ToolMessage` with the `SKILL.md` path, while unauthorized calls SHALL fail closed with `invalid_tool`.

#### Scenario: Unlock selected MCP tools lazily and retain them after summarization

- **WHEN** an Agent with ten selected MCP tools starts a run, reads `/mcp-tools/main/<operation>/SKILL.md` to unlock one operation, and later triggers automatic conversation summarization
- **THEN** turn one omits the ten full MCP JSON schemas, the read operation becomes callable on the next turn, and that unlocked operation remains bound and callable on turns after summarization compacts earlier messages.

#### Scenario: Recover when an authorized deferred MCP tool is called before unlock

- **WHEN** an Agent with eight or more selected MCP tools invokes one of its authorized deferred MCP tools before (or in the same turn as) reading its `/mcp-tools/<scope>/<slug>/SKILL.md` entry, and in a separate run attempts to invoke an unauthorized tool
- **THEN** the premature authorized deferred call returns a structured `tool_not_enabled` error `ToolMessage` pointing to its `SKILL.md` path without aborting the run so the unlocked tool succeeds on the next turn, while the unauthorized tool call fails the run with `invalid_tool`.

#### Scenario: Enforce per-agent isolation on lazy MCP tool mounts

- **WHEN** a parent Agent and a specialist subagent each mount eight or more distinct MCP tools under `/mcp-tools/main/` and `/mcp-tools/sub-<agent_id>/`
- **THEN** each Agent can read and unlock only its own `/mcp-tools/<scope>/` entries and receives permission denied on any write or cross-scope read, ls, glob, or grep.

#### Scenario: Keep independently granted MCP tools usable without file reads

- **WHEN** an administrator selects eight active MCP tools and clears `read_file` on that version
- **THEN** the Worker binds only the selected active schemas directly, mounts no discovery index and never restores file reads. Offloaded results still yield bounded previews without suggesting inaccessible operations. Re-enabling reads on a new version restores deferred discovery.
