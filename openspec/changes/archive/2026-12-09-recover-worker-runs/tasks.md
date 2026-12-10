# Tasks

- [x] 1.1 Bound claims for an interrupted run and handle SQLite contention at the queue, heartbeat and finish boundaries. Verify repeated lease expiration, independent later work, busy recovery and late publication using temporary databases.
- [x] 1.2 Retire the unusable interrupt and allow a fresh turn on the retained checkpoint. Verify the original thread and virtual files, duplicate reply, lease ownership, and upgrade from a previously failed thread.
- [x] 1.3 Run the project checks, the affected browser scenarios and strict OpenSpec validation. Record verification against all three scenarios.

## Manual acceptance

Follow the [manual casebook](testcases.md). Record the case IDs with the observed results.

| Task | Case IDs |
| --- | --- |
| 1.1 | R1, R2 |
| 1.2 | R3 |
| 1.3 | R1, R2, R3 |
