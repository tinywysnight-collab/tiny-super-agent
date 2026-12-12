## ADDED Requirements

### Requirement: Validate assignment inputs before dispatch

The Worker SHALL check each declared business tool and the acting member's applicable MCP connection before creating workspace children. A brief that refers a child to a parent saved-result file SHALL stay with the parent. The platform SHALL allow self-contained assignments to a configured child with no business tools.

#### Scenario: Unavailable input or tool

- **WHEN** any assignment depends on a parent saved-result path, lacks a tool declaration, or requires an unavailable business tool or personal connection
- **THEN** no children are created for the batch, the reason is recorded and the parent can continue using its own evidence and authorized tools

#### Scenario: Self-contained assignment

- **WHEN** the brief supplies the necessary material and declares an empty tool list
- **THEN** a configured child may process the brief without inheriting the parent's tools or files
