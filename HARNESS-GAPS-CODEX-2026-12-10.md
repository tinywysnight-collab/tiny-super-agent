# Why the original Worker stalled or failed

Assessment by **OpenAI Codex (GPT-6)** on 2026-12-10. MiniMax-M4 authored the [earlier incident analysis](HARNESS-GAPS-2026-12-10.md). Its run identifiers, timings and token counts below are historical observations reported there. This assessment compares those observations with the Worker code and the [change specification](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/specs/task-conversations/spec.md). It does not claim an independent replay of those production runs.

## What ended a run

| Incident | Immediate cause | What the original harness lacked |
| --- | --- | --- |
| MiniMax-M4 run `831cc37d` and two other recorded timeouts | The final call stopped after about 150 seconds without a response. One earlier call had already taken 139.4 seconds. | Separate limits for inactivity on one request and the elapsed time of the run. Streaming can keep an active response alive while data arrives. A provider that sends no bytes can still time out. |
| Run `d980eef5` | The provider returned HTTP 429. | Distinguish a transient rate limit from exhausted quota, retain the provider's retry indication and bound attempts. A status code alone cannot establish which limit was reached. |
| Run `b90bf267` | A tool failed to read a document at its former path. The Worker turned the failed call into a failed task. | Return an ordinary retrieval error to the model with its receipt so it can choose another source or report the gap. Continue to enforce access, approval and lease boundaries. |

A missing response establishes where generation stopped. It cannot tell us how much longer a provider would have needed. A large context is a plausible contributor to latency, not proof of a provider-side cause.

## Why a successful run could still be expensive

The prior analysis reports 167 model turns, 224 tool calls, 1,122 seconds and 10,785,286 cumulative input tokens in run `df3c552f`. Cached input is a subset of that total. The same account lists five Skill reads while also describing a no-Skill comparison. Treat Skill selection for this historical run as uncertain until its bound Agent version and receipts are checked.

- A large single-line response made line-based reads ineffective. Small return windows then encouraged more reads. Evidence needs a stable handle, a useful representation, a bounded preview and an explicit next unread position.
- The model could reread an overlapping range or repeat an empty search. An immutable snapshot and its actually delivered ranges let the Worker distinguish progress from repetition. Identical arguments to a live query do not prove the result is unchanged.
- Every additional turn replayed earlier messages. Even with provider caching, the usage receipts counted that input each time. History compaction and coverage address repeated work; an input ceiling alone only bounds the damage.
- Sequential tools and repeated MCP initialization accumulated latency. Later session reuse reduced the reported MCP time. The successful run still spent most of its time waiting for model responses, so faster transport alone would not resolve it.
- The Worker activated its controls by recognizing GitHub tool names and PR operations. An equally large result from another tool could bypass the same controls. Skills can guide what to investigate; the runtime must enforce finite execution and preserve evidence independently.

## How to tell whether a fix helped

Use the same fixed document or PR revision, model configuration, tool results and initial message for each pair. First run with no Skill, then vary Skill selection alone. Compare actual delivered ranges, duplicate reads, turns, cumulative reported input, elapsed time, verified findings and unresolved gaps. Record the final provider or tool error separately. A shorter run that misses the relevant change is a quality regression. For the portable acceptance, also exercise a non-GitHub tool and a run with no MCP connection.
