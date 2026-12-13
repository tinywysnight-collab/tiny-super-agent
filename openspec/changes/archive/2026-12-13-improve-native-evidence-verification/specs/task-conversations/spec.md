## ADDED Requirements

### Requirement: Locate authorized evidence by content and reference

The native evaluator SHALL search readable content from frozen authorized observations including MCP text, resource and structured results, without double counting encoded copies. The agent SHALL be encouraged to prefer precise, bounded receipt ranges for material claims when the answer format permits. Citations remain optional. The grader SHALL be able to look up those ranges in the same snapshot and evaluate contrary evidence. A reference alone SHALL NOT establish correctness.

#### Scenario: Find decoded source material

- **WHEN** an observation contains quoted, escaped, multiline or structured text
- **THEN** the search can locate the original wording in a decoded source with receipt and position information
- **AND** generated metadata, unrelated content blocks and undisclosed ranges cannot establish matches

#### Scenario: Resolve a cited range

- **WHEN** the answer cites a valid receipt and one-based inclusive lines using a reference such as `[R37:L2-L4]`
- **THEN** the grader can retrieve that range from the authorized source and compare other observations before producing a verdict
- **AND** the source reference cannot change a required output format, authorize new access or expose private notes

#### Scenario: Deny an unavailable source

- **WHEN** a reference is malformed, out of range, incomplete, unknown, revoked or outside the current authorized evidence
- **THEN** it cannot support a passing verdict or cause fresh source access
- **AND** incomplete shared observations remain limited to delivered windows

#### Scenario: Merge overlapping passages without losing evidence

- **WHEN** literal matches in one lookup have overlapping excerpts in the same receipt and source segment
- **THEN** the evaluator combines them within a bounded excerpt, retains all covered text and associates each contributing check and section with the source position
- **AND** distinct receipts, blocks, undisclosed gaps and exact cited ranges remain separate even if their text is identical

### Requirement: Recover partially matched evidence within native grading limits

A native evaluation SHALL normally admit at most two metered model requests. Only a valid batch with both complete and unresolved checks MAY retain hits and request one follow-up for the gaps. A third request SHALL be reserved for grading a complete repair. Citations and both searches SHALL share a 48-passage limit. Existing admission and revision restrictions still apply.

#### Scenario: Repair only the missing checks

- **WHEN** a valid batch covers the answer and only some checks match
- **THEN** the native grader receives the successful excerpts and the gaps and may issue a single targeted replacement batch
- **AND** every admission checks authority, immutable evidence, lease, remaining input, context, deadline and request counts including retries
- **AND** only after complete delivery of all required evidence may the model grade it, with at most three physical requests and no repeated business operation

#### Scenario: Preserve precise checks when another query is too broad

- **WHEN** a valid search contains precise checks and a term whose complete results exceed the passage limit
- **THEN** query order cannot let the broad term discard the precise checks or count a sample as complete
- **AND** the native grader receives only complete passages and the unresolved check IDs and sections, with guidance to narrow broad terms and replace absent terms
- **AND** the single follow-up may replace only those gaps using new source literals, preserving successful checks and existing admission limits

#### Scenario: Keep ordinary evaluations bounded

- **WHEN** inline evidence suffices or the first lookup succeeds completely
- **THEN** the evaluator uses its original direct verdict or lookup followed by verdict and cannot spend a third request

#### Scenario: Preserve unresolved evidence and reject excess actions

- **WHEN** no checks can be fully resolved, coverage is invalid, the follow-up is invalid or incomplete, tools are mixed, or a limit or authorization check fails
- **THEN** the outcome remains unverified without an extra verdict request, further lookup or implicit retry
- **AND** the original answer and any previously identified gaps are preserved and undelivered evidence is never counted as checked

### Requirement: Explain evidence retrieval without disclosing content

The execution log SHALL expose bounded search counts, affected answer section numbers, outcome and follow-up status with localized labels. It SHALL exclude literal terms, source content, private reasoning and raw provider errors.

#### Scenario: Inspect an incomplete or repaired search

- **WHEN** a member opens an evaluated task in either supported interface language
- **THEN** they can distinguish complete, partially recovered and unresolved checks and identify the affected section numbers when known
- **AND** older events remain readable without new fields
