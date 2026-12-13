# Tasks

See the [manual acceptance cases](testcases.md). Verify failure behavior with temporary databases and controlled providers.

## 1. Bound remote work

- [x] 1.1 Apply SDK response deadlines, retire unhealthy sessions and test ordered read failures, sibling completion and uncertain write fencing (ER-01).

## 2. Protect shared provider capacity

- [x] 2.1 Persist a scoped quota cooldown and test cross-Worker suppression, credential separation, transient failures and expiry (ER-02).

## 3. Recover delivery

- [x] 3.1 Return a bounded partial result with receipt references on failed synthesis. Test a mixed batch with oversized results and denied access (ER-03).
- [x] 3.2 Queue an authenticated, tool-free synthesis from saved evidence. Test successful recovery, duplicate submission, lease replacement, access loss and unresolved effects (ER-04).
