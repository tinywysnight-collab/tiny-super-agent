# Recover omitted required grader tools

## Why

A completed grader response can omit the only required lookup. One evaluation retained eight of sixteen checks, then stopped without a second lookup. The final status alone could not distinguish a missing tool call from an unsuccessful query.

## What Changes

- Record bounded, localized diagnostics for mandatory evidence requests and responses without retaining generated text, tool arguments or untrusted identifiers.
- Give the native grader one extra metered model attempt per evaluation only after a normal stop with zero calls to a required lookup. Preserve the frozen observations and the exact prior lookup results.
- Keep the two-request baseline and the successful partial repair allowance. The omission exception raises these ceilings to three and four respectively. Repeat omissions and unsafe or incomplete responses fail closed.
- Maintain independent admission, cost accounting and recovery limits on every send.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` adds recovery and traceability for a missing mandatory tool within native answer verification.

## Impact

Affects the Worker, execution log, tests and operating guide. This narrowly extends the physical request ceilings of `improve-native-evidence-verification`. No new endpoint, provider, external tool access, domain rule or dependency is required.
