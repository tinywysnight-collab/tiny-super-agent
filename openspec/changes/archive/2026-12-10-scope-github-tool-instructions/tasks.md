# Tasks

Use the [manual end-to-end cases](testcases.md) for the scenario IDs below.

## 1. Compose scoped instructions

- [x] 1.1 Add failing tests for shared prompt neutrality and the actual model-facing inputs of both execution paths. Cover Agent instructions, built-in tool definitions, wheel metadata and selected skills. Implement the shared wording and scope built-in instructions to their owners. Preserve saved, mixed and delegated evidence behavior. (INS-01, INS-02)
- [x] 1.2 Add failing MCP discovery and runtime tests for existing server rows, optional initialization instructions, refresh and server isolation. Implement catalog persistence and scoped delivery for bound tools. (INS-01, INS-05)

## 2. Exercise authorized operations

- [x] 2.1 Extend the disposable fixture and its reset controls with a simulated merge, observable PR state, read/write identities, two inventory servers and editable optional server guidance. Supply the sample skill and document exact fixture inputs for the manual cases. (INS-01, INS-03, INS-04, INS-05)
- [x] 2.2 Write regressions for a thread-only review, an explicit merge, an unavailable tool and provider rejection, including a tool-level error in a successful transport response. Verify receipt-backed reporting and fix any remaining execution or reporting discrepancies. (INS-03, INS-04)

## 3. Verify

- [x] 3.1 Run the repository checks from AGENTS.md and the five manual cases using a disposable workspace. Correlate real model replies with tool receipts and fixture state. Record results and any unavailable live dependencies. (INS-01 through INS-05)
- [x] 3.2 After successful verification, publish the identical casebook in the acceptance index and confirm the change passes strict OpenSpec validation. (INS-01 through INS-05)
