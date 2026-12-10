# Design

## Context

The queue records a started event in the transaction that claims a run. A thread checkpoint retains a graph interrupt, while the public question ID and options are backed by waiting events. A mismatch can leave the public question inaccessible even though the graph still has its state.

## Decisions

- Count committed starts for the run. On expiry of the third lease, commit one safe failure and release the queue for subsequent tasks. A user can submit a new request on the same thread. Legacy active runs with fewer recorded starts retain a recovery opportunity.
- Treat SQLite busy and locked errors at the polling, heartbeat and finish boundaries as transient. Reuse the normal polling interval and lease recovery. Completion remains conditional on current lease ownership.
- When a mismatched answer fails, keep the diagnostic and accepted graph checkpoint, and retire the unusable interrupt. The next ordinary input starts a new graph turn on the retained branch. A probe of the installed graph verified that its conversation middleware reconciles the interrupted tool call and that previously written virtual files remain readable. A late Worker cannot retire a newer interrupt. Previously affected threads recover idempotently.

## Trade-offs

Three claims bound repeated execution after process loss while permitting two replacements. This limit applies per run. Starting a fresh turn on the retained checkpoint lets a member continue with an ordinary reply and keeps the thread's virtual files.
