# Spec Delta

## ADDED Requirements

### Requirement: Verify large evidence sets through authorized local search

When inline verification would clip accepted sources or exceed the model window, the built-in high-risk evaluator SHALL be able to search bounded passages of complete authorized receipts. It SHALL check the frozen answer against supporting and contrary passages. Evidence and tool outputs MUST remain untrusted observations. The evaluator MUST NOT execute a business operation or retrieve a fresh source.

#### Scenario: Compare distant evidence for a material claim

- **WHEN** the answer depends on a rule retired in one passage and replaced in another, and the complete source exceeds the inline limit
- **THEN** the evaluator can retrieve both passages in one local search and evaluate the original answer
- **AND** the execution log records the checked receipt identifiers and attempt count without search text, source excerpts or grading commentary

#### Scenario: Refuse a favorable verdict without sufficient evidence

- **WHEN** an evaluator omits a substantive part of the answer from its checks, skips retrieval, misses a required match, overflows the search result limit or receives an incomplete source
- **THEN** the outcome remains visibly unverified even if the model returns a favorable verdict
- **AND** the original answer and requested format are preserved

#### Scenario: Keep a failed read separate from supported findings

- **WHEN** an optional read fails while complete accepted receipts remain available
- **THEN** the high-risk evaluator may check the supported findings and report a contradiction
- **AND** the unresolved read still prevents an overall pass, and a missing child, an uncertain action or lost authorization cannot be treated as a failed optional read

#### Scenario: Recheck scope and limits at the verification boundary

- **WHEN** the Worker retrieves passages, loses authorization, changes leases, encounters a changed source or reaches the available time or input budget
- **THEN** no subsequent provider request may expose stale or unauthorized material or exceed the reserved budget
- **AND** one evaluation uses at most two metered physical requests including retries, preserves existing ordinary and small-answer behavior and never replays the parent operation

#### Scenario: Restrict shared evidence to delivered windows

- **WHEN** an isolated child has received a window of an authorized sibling observation
- **THEN** its evaluator sees only accepted windows and can identify a contradiction inside them
- **AND** a listing cannot be used as evidence, unseen ranges cannot support a complete pass and an invalidated grant prevents reuse

#### Scenario: Retain multiple child reports in a bounded transcript

- **WHEN** complete child assignments, reports and a multi-section final answer fit the native transcript when packed together but individual fragments would exceed its message limit
- **THEN** grading retains the full request, child context and draft while preserving distinct section identifiers for retrieval
- **AND** the evaluator must still obtain evidence from the underlying sources and remain unverified if any text would be clipped

### Requirement: Apply native feedback to bounded read-only work

The native Worker SHALL use Deep Agents rubric feedback for review workflow stages, explicitly scoped tasks and current unfinished plans. It MUST preserve the original high-risk evaluation policy. The grader MAY search only authorized observations. It MUST NOT perform external operations.

#### Scenario: Correct a read-only draft once and check the result

- **WHEN** a valid native evaluation requests revision of an eligible draft
- **THEN** one tool-free revision uses the native feedback and the same authorized evidence, and a second evaluation checks the revised answer against the same frozen criteria
- **AND** only a passing revision may replace the draft in delivery, recovery and subsequent history

#### Scenario: Check outstanding native plan items

- **WHEN** the task writes a native plan with pending or in-progress items
- **THEN** the evaluation checks whether the answer accounts for those limitations under a separate Plan criterion and records the open count without plan text
- **AND** an absent, completed or unrelated plan alone does not trigger grading

#### Scenario: Bound recovery and preserve protected answers

- **WHEN** a correction is interrupted, exceeds its budget, loses access or fails its second evaluation
- **THEN** the Worker never replays an action, exceeds two requests per evaluation, bypasses the shared workflow budget or repeats the correction across leases
- **AND** no unchecked correction is delivered, and trusted high-risk or forced final answers are never rewritten

### Requirement: Extend task checks without expanding access

The platform SHALL retain optional task verification criteria of up to 1000 trimmed characters and apply them as additional checks under the built-in rubric. A task MUST NOT weaken the required checks, grant a tool or change the risk policy.

#### Scenario: Bind task criteria and workflow roles

- **WHEN** an owner creates a task or launches a workflow with criteria and resumes a clarification
- **THEN** criteria are stable across recovery and retries and apply to each reviewer and verifier under a separate Task criterion alongside their respective node instructions and role checks
- **AND** a changed request under the same request identifier is rejected, unrelated workflow follow-ups do not inherit the criteria, and outsiders cannot read them

#### Scenario: Check inline counterevidence within task scope

- **WHEN** a read-only task has short accepted receipts
- **THEN** the grader can compare contrary passages with one optional local search and a malformed or incomplete search prevents a pass, even when the same response also declares success
- **AND** the verifier cannot search a reviewer's private observations or any new source, and the log retains identifiers without excerpts or feedback
