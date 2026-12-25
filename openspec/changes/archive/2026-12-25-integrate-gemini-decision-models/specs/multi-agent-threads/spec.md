# Spec Delta

## ADDED Requirements

### Requirement: Pre-classify multi-Agent stage topologies with structured choice decisions

When a multi-Agent prompt mentions two or more participating Agents and a workspace default `kind="decision"` connection is active, stage planning SHALL first classify standard parallel, sequential-relay, or single-lead topologies via a `choice` decision and fall back to generative stage planning only for complex or low-confidence cases.

#### Scenario: Plan a two-peer parallel or sequential stage batch without a generative planner round-trip

- **WHEN** a member mentions `@security` and `@perf` in a shared thread with an active workspace decision connection on either an independent review prompt or a sequential A-then-B relay prompt
- **THEN** high-confidence `choice` classification emits the validated `[[security, perf]]` or `[[security], [perf]]` stage plan directly in one prefill decision call, while `complex_llm_plan` or low confidence (`< 0.65`) delegates seamlessly to the existing structured planner.
