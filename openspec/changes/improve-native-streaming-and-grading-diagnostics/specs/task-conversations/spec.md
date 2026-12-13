## ADDED Requirements

### Requirement: Bound native streams by progress and remaining task time

The Worker SHALL apply a shared 60-second first meaningful output deadline and a 120-second inactivity deadline to native Agent, grader and revision streams. Progress MAY extend the idle deadline but SHALL NOT extend the current task or stage deadline. For streaming grading and revision this replaces the former 30-second timers and 300-second total cap. Existing limits for nonstreaming requests, semantic compaction, permissions, admission, retries and revision count remain in force.

#### Scenario: Continue a progressing response beyond five minutes

- **WHEN** a native model continues to produce meaningful reasoning, answer text or function fragments within the idle limit and has time left
- **THEN** the Worker can receive a complete response beyond 300 seconds and record its usage once
- **AND** a complete revision still requires a fresh passing evaluation before delivery

#### Scenario: Stop a silent stream or an expired task

- **WHEN** only heartbeats, metadata, usage or whitespace arrive, output stalls, cancellation occurs or the enclosing deadline expires
- **THEN** distinguish first-output and idle failures from terminal cancellation or deadline expiry, retain available timing and meter any reported usage once
- **AND** do not replay completed actions or extend existing retry rights, including one replacement at most for an eligible stalled revision and none for a task deadline

### Requirement: Preserve safe native grading decisions before revision

The Worker SHALL use the validated native rubric evaluation to record one durable outcome per completed grading decision before any revision send. The task execution log SHALL retain independent initial and recheck results with fixed criterion identifiers, pass flags, bounded reason codes and validated location hints when available. The interface SHALL present reasons and corrective guidance in English and Simplified Chinese without changing the final verification status.

#### Scenario: Explain a revision after interruption or recheck

- **WHEN** a native grader requests correction on a validated criterion and the revision later fails, the Worker is replaced or a second grade finishes
- **THEN** the original decision remains visible with its round and associated request, failed checks and supported reason and location details
- **AND** the final answer status remains authoritative, with at most one logical revision and no invented second evaluation

#### Scenario: Reject untrusted feedback in diagnostics

- **WHEN** the provider returns a free-form gap, misleading label, invalid reference, unverified evaluation or incomplete grading request
- **THEN** persist only a validated decision, use a neutral fallback for an unknown reason and omit unavailable references
- **AND** exclude raw feedback, private reasoning, criterion descriptions, prompts, credentials, source text and provider errors from this diagnostic, its expanded JSON and localized presentation
- **AND** a stale lease cannot publish evaluation details and historical tasks without details remain readable

### Requirement: Guide each revision within its live allowance

The Worker SHALL reuse the native revision feedback and existing budget projection to provide remaining task time, run input, any shared input, context headroom and concise completion guidance at the tail of the tool-free revision input. No extra model request or additional tool is permitted.

#### Scenario: Refresh the revision notice without replaying the task

- **WHEN** an initial revision or its authorized timeout replacement is sent
- **THEN** refresh only the transient guidance against current reservations and time, keeping the original task, draft, feedback, evidence, model and stable prompt prefix
- **AND** charge the serialized input including the notice under the same admission and lease checks, preserve the requested format and keep the notice out of durable answer history

### Requirement: Distinguish reasoning and answer stream timings

The execution log SHALL show the first and last observed offsets in milliseconds for meaningful reasoning and answer text separately on native streamed model attempts. The figures describe observed windows since request start, not exclusive processing time.

#### Scenario: Inspect interleaved or interrupted stream output

- **WHEN** a response contains interleaved reasoning, function fragments or answer text and completes or is interrupted
- **THEN** record only numeric timings for observed channels, retain existing overall progress metrics and avoid inferring channels for tools, whitespace or buffered JSON
- **AND** display valid timings in both supported languages, without exposing content or fabricating missing observations in older events
