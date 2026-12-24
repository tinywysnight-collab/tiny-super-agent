# Spec Delta

## ADDED Requirements

### Requirement: Disclose only effective project capabilities

Tool discovery SHALL expose `execute` exactly when the same scope's model can call it. Context inspection SHALL describe the effective assignment, logical file root, physical shell root and reset state without allocating an instance or disclosing provider identifiers, credentials or other Agents' projects.

#### Scenario: Compare discovery with the callable tool list
- **WHEN** a caller has no assignment or has lost authorization
- **THEN** it has no project route. The callable list and search omit execute. Where discovery is still permitted, context gives no project path.
- **WHEN** an authorized Agent or helper starts a new turn with a retained assignment while deployment or profile access is temporarily disabled, the project is quarantined or its volume is missing
- **THEN** the turn can use discovery and otherwise permitted non-project tools. The callable list and search omit execute. Context reports only the caller's own logical project prefix, assignment mode and safe reason. It withholds shell access, storage and provider identifiers and other projects. A queued Run awaiting a capable Worker has no model turn until claimed.
- **WHEN** a permitted Agent or its eligible built-in helper inspects an assigned project before first use and after rebuild
- **THEN** both surfaces agree on availability. Context reports shared or dedicated mode, the actual logical root including any alternate prefix, physical /workspace, generation or unallocated state, and whether temporary state was reset. Inspection alone never starts compute.

### Requirement: Grade sandbox work from bounded evidence

The read-only rubric grader SHALL see appropriately scoped redacted command and project export receipts for the evaluated Run even if they are framework tools. The grader MUST NOT receive execution authority, live sandbox mounts, raw project bytes or management credentials.

#### Scenario: Evaluate a sandbox result without executing it again
- **WHEN** a verified turn runs a command and exports an artifact before the rubric grader inspects the result
- **THEN** the grader can read bounded status, exit and artifact evidence under /tool_receipts/ without disclosure of private output, commands or foreign records. Missing evidence cannot be inferred from an answer or an additional sandbox call.
