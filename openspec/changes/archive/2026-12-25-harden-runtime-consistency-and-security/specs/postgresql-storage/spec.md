# Spec Delta

## ADDED Requirements

### Requirement: Supervise lease heartbeats and preserve continuation state across takeovers and reruns

Workers SHALL treat client-side PostgreSQL connection interface errors as transient, cancel foreground run execution immediately if lease heartbeat renewal terminates unexpectedly, preserve monotonic message watermarks on run completion, retain pending interrupt or peer-resume continuation payloads across failed-run reruns and thread-rename confirmations, and anchor helper sandbox slots to parent delegation ordinals.

#### Scenario: Cancel foreground execution when lease renewal fails and preserve watermarks and reruns

- **WHEN** a Worker experiences a transient connection interface drop or sustained heartbeat failure, finishes a peer-resumed run without an explicit checkpoint watermark override, confirms a thread rename while a peer barrier wait is active, reruns a failed interrupt or peer-resume continuation before its tool node advances, or searches shared namespace prefixes containing `_` or `%` with metadata filters
- **THEN** transient interface drops retry cleanly while fatal heartbeat exit cancels foreground execution without crashing sibling Worker loops, `input_seq` watermarks never regress on finish, rename confirmation links `resumed_from_run` and clears stale `interrupt_id` values, rerun preserves continuation payloads without `checkpoint_answer_missing`, helper sandbox replays match parent ordinals, and shared store searches escape SQL wildcards while enforcing metadata filters.
