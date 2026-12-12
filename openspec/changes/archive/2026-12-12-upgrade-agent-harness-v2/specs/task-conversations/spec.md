## ADDED Requirements

### Requirement: Materialize structured large tool results as virtual files with manifest and query tool

When an enabled tool returns a large structured JSON payload exceeding the inline limit, the Worker SHALL materialize a compact manifest and per-item virtual files alongside the lossless raw payload, return a concise manifest preview with paths rather than raw body text, and provide a parallel-safe built-in read-only `query_saved_result` tool supporting key lookup and filter expressions without provider-specific hardcoding.

#### Scenario: Overflow items have valid source windows

- **WHEN** a structured result contains more than 200 items
- **THEN** each manifest entry beyond the materialization cap points to a readable root path with a zero-based offset and line count

#### Scenario: Large JSON collection produces manifest, per-item files, and queryable access

- **WHEN** an enabled tool returns a large JSON array of structured records exceeding the inline limit
- **THEN** the Worker writes a manifest and per-item virtual files under `/large_tool_results/`, returns a concise manifest preview with paths, and allows `query_saved_result` to filter or extract fields by key without counting against external tool dispatch limits

### Requirement: Surface collection budget on every turn and require explicit unverified reporting

The Worker SHALL include a concise remaining-budget status line (turns and input tokens) on every collection turn, issue gentle wrap-up guidance while tools remain available before hard stops, and instruct forced synthesis to place unverified or inferred items in an explicit Unverified / Low Confidence section rather than presenting them as confirmed facts.

#### Scenario: Budget status is visible from the first collection turn and synthesis separates unverified claims

- **WHEN** a multi-turn collection run executes and transitions to forced synthesis
- **THEN** every collection model request displays remaining turns and input budget, and the forced synthesis closing prompt explicitly instructs placing unverified items in an Unverified / Low Confidence section

### Requirement: Perform early two-tier compaction with observable degradation

The Worker SHALL clear verbose payloads from older tool messages early (Tier 1, zero extra model calls) before approaching the full context window, and when Tier 1 still exceeds the semantic compaction threshold during collection, MAY attempt a bounded Tier 2 LLM semantic summary while explicitly recording a `compaction_degraded` event before falling back to Tier 1 if that summary fails.

#### Scenario: Successful compaction preserves complete recent exchanges

- **WHEN** Tier 2 summarizes older tool turns
- **THEN** the Worker replaces only complete exchanges represented in the summary input, preserves the original request and both latest batches with all matching calls and results
- **AND** it records a separate model request and reported usage for the summary and reuses a cached summary only for matching content and model identity

#### Scenario: Failed Tier 2 semantic compaction records compaction_degraded and continues via Tier 1

- **WHEN** a collection run exceeds the Tier 2 compaction threshold and the semantic summary call fails with HTTP 429 or timeout
- **THEN** the Worker records `compaction_degraded` in `run_events` with the error code and falls back to Tier 1 deterministic compaction without failing the run

### Requirement: Default isolated context delegation to four parallel children with structured return guidance

Isolated context delegation (`delegate_contexts`) SHALL default to a concurrency ceiling of four child contexts (overridable via `harness_limits.child_limit`) and SHALL guide child briefs toward concise structured findings without replaying raw tool dumps into the parent.

#### Scenario: Four isolated child contexts can run concurrently by default

- **WHEN** a parent calls `delegate_contexts` with four briefs without a custom `child_limit`
- **THEN** the Worker records `child_limit: 4` and queues all four child contexts for concurrent execution with zero pending slots

### Requirement: Keep the request prefix reusable across collection turns

The Worker SHALL send changing status after the conversation history, separate from content marked as external data, and keep the system prompt identical across collection turns. It SHALL clear old tool output in batches so that rewritten history stays unchanged until usage next crosses the trigger.

#### Scenario: Changing status preserves the reusable request prefix

- **WHEN** a collection run makes consecutive model requests without compaction
- **THEN** each request repeats the system prompt and earlier history unchanged, and the updated budget status appears after the latest history outside any external-data envelope

#### Scenario: Rewritten history stays stable between clearing batches

- **WHEN** Tier 1 clearing has run and later turns stay below the trigger
- **THEN** the previously sent history is repeated unchanged, the two latest tool rounds remain intact, and a replacement Worker derives the same history from the transcript

### Requirement: Merge isolated reports in one synthesis pass

After isolated reports return, the Worker SHALL withhold the in-process `task` tool from the parent. It SHALL guide the parent to merge completed slices, check the most consequential findings against child evidence, and reserve further tool work for failed slices or reported gaps.

#### Scenario: Parent merges returned reports without launching another review

- **WHEN** all isolated child contexts have finished and the parent resumes
- **THEN** the parent can use `read_child_evidence` and its authorized tools, and neither `task` nor `delegate_contexts` is available

#### Scenario: An interrupted delegation returns the accepted reports to a replacement Worker

- **WHEN** a replacement Worker resumes the interrupted delegation after the isolated children finish
- **THEN** the registered handler returns each accepted report on the original call ID, inline or through readable saved-result references
- **AND** the parent receives no invalid-tool error for the restored call and cannot start another delegation during synthesis
