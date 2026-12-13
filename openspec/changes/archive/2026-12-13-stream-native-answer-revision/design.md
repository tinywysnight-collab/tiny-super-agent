# Design

## Context

Deep Agents RubricMiddleware freezes criteria and requests a jump to the model when a revision is warranted. The platform executes this jump through a tool-free request using the effective model. The existing verification transport handles streaming and admission, but revision used to skip streaming and only allow one reservation.

## Decisions

1. Keep the native rubric as the only owner of revision and recheck decisions. Use the existing prepared task, draft, authorized evidence and feedback for one logical revision. Continue handing a complete answer to the second evaluation. Never stream unchecked changes to the user.
2. Share JudgeTransport timeout policy, timed_completion, usage recording and stream negotiation with grading. A streaming request has 30-second first-output and inactivity deadlines and a 300-second total bound clipped to the task deadline. Pings do not count as output. Keep complete JSON support and honor the frozen JSON-only mode.
3. Use the installed LangChain retry primitive only around the physical tool-free send. Raise a private retry signal exclusively for an eligible first-output timeout or an unfinished private stream stall. Pass no sensitive content as runnable input. Do not retry the rubric, collection, total timeout, partial nonstreaming body, terminal frame, malformed call, refusal, cancellation or tool attempt.
4. A live transport can link a replacement to its own single failed reservation. Under the existing write lock, require that this is exactly the original revision request and that the current lease and limits still authorize a send. Reuse the original payload and independent physical accounting. The replacement cannot bypass the task deadline, turn limit, input reservation, cooldown or permission checks. A recovered Worker cannot recreate this authorization from history.
5. Keep the original draft and a safe diagnostic if no correction passes. The final result reports the logical revision separately from physical attempts. No changes to workflow roles, authorization, main retry policy or Grader action correction.

## Risks and verification

A provider can report usage before timing out. Test known, unknown and partial input usage. An explicit finish can precede a delayed usage frame. Preserve the transport's terminal state for both socket and application timeouts. Exercise a real Worker replacement with a disposable store and verify no new revision is issued. No database migration is needed.
