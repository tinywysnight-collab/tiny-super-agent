## ADDED Requirements

### Requirement: Discover selected operations on demand
The native Worker SHALL limit disclosure to active operations of the bound Agent and scope shared guidance once per visible server. Discovery MUST NOT authorize dispatch.

#### Scenario: Load a selected operation from a large catalog
- **WHEN** at least eight active selected MCP operations are available to a native Agent outside a restricted delegation join
- **THEN** the model may distinguish them by server, operation, bounded purpose and read/write hint and load an individual schema through a read-only entry
- **AND** a subsequent call uses the original tool authorization and receipt path
- **AND** the execution log distinguishes available tools from actual MCP results

#### Scenario: Protect selection across reuse
- **WHEN** a tool is unavailable, a published skill attempts to expose another operation, or the Worker closes tools
- **THEN** discovery cannot add the unavailable operation or restore a closed tool
- **AND** smaller catalogs continue to expose selected schemas directly without repeated server guidance
