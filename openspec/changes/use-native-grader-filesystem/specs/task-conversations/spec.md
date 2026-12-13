## ADDED Requirements

### Requirement: Expose a read-only native evidence filesystem

The Worker SHALL give the nested Deep Agents grader only the native `ls`, `glob`, `grep` and `read_file` tools when local evidence inspection is available. A fresh virtual filesystem SHALL contain only decoded, authorized source segments from the frozen snapshot. No role-specific tool, business operation, physical filesystem, private notes, write or command tool SHALL be available.

#### Scenario: Inspect an authorized snapshot without external access

- **WHEN** a grader navigates the directory, selects a file, searches for contrary text or reads a range
- **THEN** it can use native file tools with their normal arguments and zero-based read offsets
- **AND** separate observations, content blocks and delivered shared windows stay isolated and unobserved gaps are unavailable

#### Scenario: Keep exact citations and long observations usable

- **WHEN** the answer contains exact receipt ranges or a source contains long lines
- **THEN** valid citations are supplied from original authorized positions, invalid ranges block grading, and the grader can locate later evidence without a fabricated cross-segment match
- **AND** directory labels, receipt metadata and synthetic headers cannot establish support

### Requirement: Let the native grader choose when to stop

The grader SHALL choose when to inspect evidence or submit a verdict. Each round SHALL admit at most four physical model requests including internal retries and reservations by prior Workers. Request four SHALL offer only the structured verdict. This supersedes the mandatory lookup, repair, omission retry and per-section hit rules in the three earlier evidence changes.

#### Scenario: Choose an early verdict or change tools

- **WHEN** evidence is available
- **THEN** the model may grade immediately, inspect more sources, narrow a search, switch tools or batch independent reads
- **AND** neither a hit nor a miss forces a particular next action or a dedicated retry

#### Scenario: Enforce the physical request ceiling

- **WHEN** the grader reaches the last available request or a Worker resumes the same round
- **THEN** only a verdict is allowed on request four, a fifth send is denied and prior reservations and usage remain counted
- **AND** authorization, unchanged evidence, lease, time, cooldown, context, individual and shared budgets are checked before each send
- **AND** malformed, duplicate, unknown or mixed verdict and file calls cannot enable a pass

### Requirement: Verify delivered observations before accepting native assessment

The Worker SHALL verify the identity and actual delivery of evidence. The native rubric SHALL judge support for each answer section, seek contradictions and disclose unresolved claims. The platform SHALL NOT require per-section lookup tags or a keyword hit ratio. Inline observations and validated citations count as delivered body text when actually provided. Only successful body reads and content matches can add inspected sources through tools.

#### Scenario: Distinguish navigation from delivered evidence

- **WHEN** evidence-backed claims are graded with only a directory, names, counts, empty or failed reads, or mismatched tool history
- **THEN** an unsupported positive verdict stays unverified and no absent source is recorded as checked
- **AND** exact tool call IDs, arguments, results and any provider reasoning remain paired within the current round

#### Scenario: Recheck a correction with a fresh snapshot view

- **WHEN** an eligible native negative assessment requests correction
- **THEN** one tool-free correction receives the delivered observations and feedback and a new rubric round starts with frozen criteria and independent evidence state
- **AND** protected actions and incomplete sources retain their restrictions and only a verified correction can replace the answer

#### Scenario: Inspect native evidence usage in either language

- **WHEN** a member opens the execution log
- **THEN** native file activity, checked receipt counts, physical requests and the outcome are distinguishable without search terms, paths, source text or private reasoning in the new diagnostics
- **AND** historical lookup and repair records remain readable in English and Simplified Chinese
