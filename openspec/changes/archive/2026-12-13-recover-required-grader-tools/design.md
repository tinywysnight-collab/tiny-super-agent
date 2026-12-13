# Design

## Context

The frozen evidence tool is already exposed through Deep Agents rubric middleware. The shared transport validates the actual provider response before SDK conversion, meters physical sends and checks prior result delivery. A successful HTTP response can still lack the required tool.

## Goals / Non-Goals

Use the installed native grader and LangChain model retry middleware. Recover a single omitted lookup regardless of task type. Keep search semantics, the existing isolated correction, access scope and total token budgets intact. Do not retry external operations, premature grading, missing search terms or arbitrary provider failures.

## Decisions

1. Classify the outbound constraint and response shape at the existing transport boundary. Attach only bounded metadata to existing physical events. Record the phase and retry indicator on admission. The localized log uses fixed labels. The final search summary continues to count executed searches only.
2. For the sole required lookup, accept only a well-formed assistant stop with zero calls as an omission. Raise a dedicated exception after recording usage. Wrap the grader's existing evidence middleware with the installed model retry middleware. Keep SDK retries disabled. Rebind the required tool and add a short correction to the retry prompt without adding the failed response to history. The original search call and its result must still pass the exact history check.
3. The native retry count applies per model step. Guard the allowance across the entire evaluation through round-scoped state and the persisted request count. A retry can only follow the current round's observed omission with the expected preceding physical requests. A replacement cannot reset the allowance or turn a past reservation into a retry. Each recheck gets its own search state. Preserve the frozen answer digest and historical verdict reuse.
4. The existing two-request ceiling increases by one for a successful partial repair and independently by one for a single eligible omission. Only a complete repair following a recovered omission permits a fourth request for grading. The exception supersedes the unconditional physical caps in `improve-native-evidence-verification` for this case alone. Reuse ordinary metering, budget, cooldown, lease, deadline and authority gates on every attempt.

## Risks / Trade-offs

A provider may ignore the second instruction too. Stop with an unverified answer. A retry consumes time and tokens even if unsuccessful. Keep the same deadline and show the extra usage. A tool call indicates a response shape only. Verification still requires complete, delivered evidence and the rubric verdict.

## Rollout

Deploy the Worker and static assets together. No data migration is required. Older clients can ignore the new fields.
