# Design

[Proposal](proposal.md) · [Architecture](#architecture) · [Run flow](#run-flow) · [Parallel work](#parallel-work) · [Recovery](#recovery) · [Acceptance](testcases.md)

## Context

The production path in `src/agentos/runtime.py` already calls `execute_graph` and `src/agentos/deep_graph.py` already calls LangChain's `create_deep_agent`. The redesign changes what we override around that loop. The locked version is Deep Agents 0.7.46.

In the frozen baseline a placeholder occupies the summarization slot in parent and inline child graphs. The model adapter also projects history, clears old tool bodies and sometimes requests a semantic summary. Removing the placeholder alone would create two independent compactors. The December 12 evaluation in `openspec/changes/archive/2026-12-12-upgrade-agent-harness-v2/verification.md` also shows why speed alone cannot settle which configuration to retain.

The diagram describes the intended ownership. The [Apply record](implementation.md) distinguishes the factory controls, the revised integration and the earlier experimental build. The flag name alone does not establish a comparison with the stock framework.

## Goals / Non-Goals

Keep the existing conversation, authorization and usage contracts. Use native capabilities first, then configuration, then the smallest extension justified by a reproducible gap. Preserve the model's choice of strategy. Require evaluation for high-risk answers. Exclude a second runtime, plugin SDK, new composer switches, shared long-term memory, domain classifier and unconditional grading of ordinary work.

## Decisions

### Architecture

```mermaid
flowchart TB
    UI["Workspace thread"] --> C["Conductor and task queue"]
    C --> W["Worker lease and identity"]
    B["Pinned model, Skills and MCP grants"] --> W
    W -->|Invoke or resume| L
    subgraph Native["Reuse LangChain Deep Agents"]
        L["Existing model and tool loop"]
        F["Native files and selected Skill sources"]
        S["Optional to-do list and local subagents"]
        H["One configured history policy"]
        L <--> F
        L <--> S
        L <--> H
    end
    X["Retire duplicate compaction and empty override after tests"] -.-> H
    subgraph Platform["Retain Super Agent responsibilities"]
        Q["Delegation queue and replacement Workers"]
        P["Authorized adapters and ordered writes"]
        O["Correlated receipts, usage and execution log"]
        V["Check outcomes and risk"]
        G["High risk only<br/>Read-only native evaluation"]
        R["Publish once under current lease"]
        P --> O
        V -->|High risk| G
        V -->|Ordinary| R
        G -->|Verdict or limitation| R
        G -.-> O
    end
    L <-->|Durable child tasks| Q
    L <--> P
    L -.->|Events and hooks| O
    L -->|Draft| V
    L -->|Question| R
    R --> T["Original thread"]
    O --> T
    classDef replace fill:#fff5d8,stroke:#a06b00,color:#573900
    class X replace
```

Each box is a responsibility. The diagram introduces no service or network hop.

| Responsibility | First choice | Reason to retain platform code and proof |
| --- | --- | --- |
| Planning, loop, local delegation | Existing Deep Agents graph and native task helper | Offer the native to-do tool in the candidate. Keep execution and shared memory disabled. Prove a one-call answer and authorized tool exposure in BH-01 and BH-02. |
| Model and capability access | Configure the graph with the per-turn client, selected instructions, tools and pinned Skill metadata | Platform owns encrypted credentials, release visibility, current grants and approval identity. Test denial and model binding in BH-02. |
| Working context | LangGraph thread state, authorized virtual files and original receipts | Keep lossless references, returned child sources, gaps and access checks across reduction and recovery. Test BH-03, BH-04 and BH-06. |
| Large results | Native filesystem offload and supported backend options | Preserve manifest, item coordinates, read-only snapshots and bounded queries where the native interface cannot satisfy existing contracts. Test BH-03. |
| History | One configured Deep Agents summarizer | Supply the actual model window, preserve complete exchanges and account for every extra request. Test BH-03 and BH-04 before removing duplicate paths. |
| Observation | Framework events plus public middleware hooks | Keep durable receipt identity, ordering, lease checks, cost and bilingual logs. Test BH-05. |
| Limits and recovery | Native interrupts and checkpoints with Worker admission and publication | Enforce the existing budgets, ambiguity rules, Worker replacement and workspace delegation. Test BH-06 and BH-07. |
| Evaluation | Native grading for high-risk deliverables, outcome checks for every answer | Enforce read-only scope, bounded attempts and visible exceptions. Validate against independent keys and prior failures in BH-08, BH-09, BH-11 and BH-12. |

### Run flow

```mermaid
sequenceDiagram
    participant U as Thread
    participant W as Worker
    participant D as Deep Agents
    participant A as Authorized adapters
    participant E as Events and receipts
    U->>W: Accepted turn after routing
    W->>W: Claim lease and resolve pinned access
    W->>D: Invoke or resume once
    loop Native execution until an answer or interrupt
        D->>A: Model request
        A-->>E: Attempt and reported usage
        A-->>D: Model response
        alt Direct answer
            D-->>D: Finish without planning or delegation
        else Independent local work
            D->>D: Run eligible siblings and join their results
        else Durable delegation
            D->>W: Interrupt for authorized child runs
            W-->>D: Resume once with accepted results and gaps
        else Tool requested
            D-->>E: Activity update
            D->>A: Authorized tool call
            A-->>E: Correlated outcome
            A-->>D: Data or scoped error
        end
    end
    D-->>W: Candidate answer, interrupt or failure
    opt Candidate answer available
        W->>W: Reconcile receipts, access and inherited risk
        opt High-risk answer
            W->>D: Grade immutable candidate with authorized evidence
            D-->>E: Meter each actual evaluator attempt
            D-->>W: Verdict or incomplete verification
        end
        W->>W: Preserve format and flag material exceptions
    end
    W->>W: Check current lease and persist once
    W-->>U: Update the original conversation
```

The loop in this diagram is the framework's existing loop. Attach listeners to the same invocation, preserving synchronous checkpoint durability. Never call the graph a second time to subscribe to its output. The Worker continues to own lease renewal independently of progress.

### Parallel work

```mermaid
flowchart TB
    E["Reasoning effort when supported<br/>No split rule or extra planning call"] -.-> M
    M["Model chooses at each step"] --> D["Answer directly"]
    M --> L["Local task calls"]
    M --> Q["Durable platform delegation"]
    M --> T["Tool batch"]
    L --> X["Today the outer gate serializes siblings"]
    X -.->|Replace only for safe work| P["Native overlap for read-only children"]
    P --> A["Child A"]
    P --> B["Child B"]
    Q --> C["Same Agent contexts<br/>Default ceiling 4 per batch"]
    Q --> W["Configured Agents<br/>Each uses its own grants and model"]
    T --> R["All read-only<br/>Overlap, ordered receipts"]
    T --> S["Mixed or unknown effects<br/>Preserve write order"]
    L -->|Write-capable or unknown| S
    A --> J["Parent receives results and gaps once"]
    B --> J
    C --> J
    W --> J
    R --> J
    S --> J
    J --> F["Answer in original thread"]
    D --> F
    classDef change fill:#fff5d8,stroke:#a06b00,color:#573900
    class X change
```

The model can work directly, inspect a source, then delegate if separate work becomes useful. It can make that decision on any eligible model turn. The model adapter forwards reasoning effort when enabled and supported. The setting does not determine child count, grant tools, or schedule Workers. In this locked version [structured task planning](https://docs.langchain.com/oss/python/deepagents/overview#task-planning) is opt-in and the candidate registers the shipped TodoListMiddleware. No preliminary plan is required. A model can choose a sequence of actions without writing a checklist. The presence of independent items permits delegation but never requires it.

| Path | Current behavior | Design and verification |
| --- | --- | --- |
| Local [Deep Agents subagents](https://docs.langchain.com/oss/python/deepagents/subagents) | The parent waits for the batch. A two-child offline probe with the same scripted model reached two simultaneous child calls with the framework factory and one with the current platform graph. | Recover bounded overlap for provably read-only siblings in BH-10. Observe both starts before release. Keep child scopes, deterministic step IDs, limits and results distinct. |
| Isolated contexts | Same Agent, separate queued sessions. A batch defaults to four active leases, configurable via `child_limit` and bounded by available Workers. | Preserve admission checks, accepted evidence and one parent synthesis in BH-06 and BH-10. |
| Configured workspace Agents | Separate queued runs, each with its target model, version and grants. The isolated-context ceiling does not govern this path. | Keep authorization, partial failure semantics, task ownership and parent wake-up. Never substitute an unauthorized Agent. |
| Direct tools | A wholly read-only batch can overlap. Mixed or unknown effects are ordered. Interrupt resume currently runs serially. | Preserve receipt order, safe resume and write fencing in BH-05 and BH-10. |

In the baseline in `src/agentos/deep_graph.py` the outer filesystem middleware enters `ToolBatch.slot` before dispatch. In `src/agentos/tool_batch.py` the read-only set excludes `task`, so sibling calls wait even at a graph concurrency limit of eight. Changing that number cannot fix the gate. Never mark every child read-only. Only use a parallel lane where the entire effective child tool set enforces read-only external access and isolates local mutations. Otherwise keep serialization. Keep shared usage and cancellation accounting at the run boundary. No new remote runtime or hosted [asynchronous subagents](https://docs.langchain.com/oss/python/deepagents/async-subagents) are required.

### Recovery

```mermaid
flowchart TD
    R["Worker claims work"] --> Q{"What started this execution?"}
    Q -->|Fresh input| N["Bind current turn model"]
    Q -->|Answer| A["Validate question ID and bind new turn model"]
    Q -->|Expired lease| X["Keep original run, usage and model"]
    X --> B{"Unconfirmed external write?"}
    B -->|Yes| I["Record uncertainty and stop replay"]
    B -->|No| C["Restore authorized checkpoint and receipts"]
    A --> C
    N --> D["Invoke Deep Agents"]
    C --> D
    D --> T{"Outcome"}
    T -->|Question| P["Save question and checkpoint before releasing Worker"]
    P -->|Member answers once| R
    T -->|Answer| G["Restore risk and verification budget"]
    G --> V["Check exact draft and evidence before release"]
    V --> F["Commit once if lease is current"]
    T -->|Failure| F
    I --> F
```

A new message can change the effective model. A replacement Worker for the same run keeps the recorded model and budget. Retain the original thread's Agent version, capability scope and approved acting identity. Recheck live grants before exposing saved evidence. A stale Worker cannot publish. Use the existing claim ceiling and existing handling of unresolved writes.

### Framework ownership

1. Establish a real factory control using the installed dependency, a deterministic model and synthetic files. Exercise an actual tool round trip, a summary threshold and local delegation. Run the corresponding product checks after integration. Keep the matched release test separate.
2. Expose planning through the shipped middleware. Give the parent and scoped local children the same selected Skill sources through a read-only backend and native Skills discovery. Preserve per-release isolation. Business tools, memory and execution rights cannot be acquired via a Skill.
3. Keep the native filesystem, tool-call repair and local task machinery. Observe framework tools independently. Apply platform ordering only to protect effects and durable receipts. Check effective capabilities on both sides of delegation.
4. Use the public summary API with connection-specific settings. Test unsupported native behavior before retaining any extension. Keep delivery checks separate from authorization. The original deployment remains the control while the release gate is blocked. Do not start a third production harness.
5. Compare each optional feature to the task contract. Persistent shared memory, sandbox execution, unbounded voluntary summaries and remote execution need independent authorization and scope. A missing-input question is distinct from approving an external operation. Keep both paths safe across a Worker change.

### Native context policy

The acceptance contract concerns observable results. A historical implementation detail such as the filename of a second copy, the code used to select a span or the use of a private framework method does not by itself justify an override. Start the next comparison with the locked factory and supported settings. Keep grants, metering and safety checks fixed. Exercise BH-03, BH-04 and BH-08 before adding any optional policy. Require a reproducer showing exactly which result changed for each extension.

1. Freeze the current behavior before refactoring. Inspect the actual middleware stack for both parent and child. Configure the native model profile from the effective connection at dispatch, including permitted fallback. The installed factory can otherwise choose a fixed 170,000-token trigger even on a smaller model. Derive the candidate trigger from the framework defaults for the current model. Keep the ordered recent batches and allow space for instructions, tools, output and provider overhead. Keep the previous control path on its built-in budget. Neither path loads a per-version fraction. The editor uses fallback field availability for compatibility. Migrate the old version policy table once, discarding only its fraction and preserving every version and fallback. Historical event payloads remain audit records. Take a database snapshot before upgrading because older binaries require the retired column.
2. Configure the supported summarization middleware and its metered summarizer callback. Remove the empty override and the competing model-adapter reduction on the candidate path together. Bound summary work to collection. A summary call must bypass recursive summarization, use the correct model identity and record its own attempt and usage. No extra summary during forced finalization.
3. Let the framework select older messages before the provider adapter bounds the outgoing payload. Supply full selected observations and earlier summaries as external data when they fit. A fixed prefix can discard a later correction. If a semantic request cannot fit or fails, record the reason and retain a deterministic view. Keep the original request and latest two complete tool batches. Only real source bodies count as delivered. Preserve history handles, stable prefixes and the external-data boundary. Never truncate an exchange into orphaned tool messages.
4. Use existing files and receipts to retrieve selected excerpts before tools close. Preserve original passages around cited changes, including disagreeing evidence when available. Do not rely on a handle that the final request cannot open. Treat notes, summaries and child conclusions as leads. Retain missing references as gaps. Avoid a second model call to extract memory on every turn.
5. Keep generic platform limits. A repeated immutable lookup can reuse an accessible saved window without new coverage. A live status check can still reach its source. Keep the existing two-turn warning, three-stale-evidence-turn stop and one tool-free finalization. Any additional hook needs a failing contract test first. Keep historical receipt compatibility separate from new task guidance.

### Observation contract

Use [streamed state updates](https://docs.langchain.com/oss/python/deepagents/streaming) to display activity and [middleware hooks](https://docs.langchain.com/oss/python/langchain/middleware/custom) around model and tool boundaries for timing and outcome. Reuse the existing event envelope, ordered by `seq`, with the run, `created`, `kind` and a small `data` object. Derive thread, task, Agent and visibility from the server.

| Observation | Correlation and display |
| --- | --- |
| Queued, started, waiting, delegated, completed or failed | Store owns the transition. Progress updates never decide completion. |
| Model request and response | One platform attempt ID per physical request. Retain model, stage, duration and reported input, cached input and output. Price the receipt once. A new attempt gets a new ID. |
| Tool request and result | Pair by run, model turn and tool call ID. Keep the tool name as a display field. Record duration and safe error category. Use ordered fallback only for historical rows without IDs. |
| Context reduction, stall or stop | Record stage, reason and relevant counts. Localize status text at display time. No raw responses, credentials, private reasoning or source excerpts in new events. |
| Answer verification | Record policy revision, trigger category, run and candidate identity, authorized reference IDs, verdict, missing checks, elapsed time and metered attempt IDs. Only thread members can inspect safe details. |

Reuse existing receipt writers. Reconcile duplicate observations before updating the UI. Maintain any superseded receipts for diagnostics under the existing access policy. Missing usage remains unknown. No new external tracing service is required.

### Verification policy

The Worker applies the following policy in the background before the user sees a final answer. No additional decision is required in the composer. Verification checks the outcome of work. Existing authorization and write safeguards run before external actions. A check after an action cannot prevent or undo that action.

1. **Identify risk from trusted state.** Start with a pinned server policy that can designate an Agent version as high risk even for read-only work. Escalate when work is approval-scoped or an external operation with a state-changing or unknown effect is attempted. Record the trigger before dispatch. Propagate it through accepted child results, retries and replacement Workers. Retain it through synthesis. Internal scratch-file edits alone do not trigger grading. No keyword lists, provider names, reasoning-effort threshold, untrusted instructions or extra classification model are needed.
2. **Check every deliverable.** Reconcile the requested scope with accepted results, tool outcomes, evidence access and missing children. Preserve material gaps even for ordinary work. Questions, progress events and retries are not deliverables. A child report used internally is evidence for its parent. A high-risk answer published separately requires its own check. Ordinary work incurs no grader request.
3. **Grade a frozen high-risk candidate.** Use the supported Deep Agents [grading middleware](https://docs.langchain.com/oss/python/deepagents/rubric) with a separate read-only judge invocation and explicit criteria for fulfillment, evidence, contradiction and scope. Use the permitted model binding and a sanitized view of the actual candidate, original request and authorized supporting and contrary passages. Retrieve bounded passages from accepted snapshots under current grants. No new external fetch, business tool, delegation, approval, dispatch, rewrite or repeated parent execution is allowed. A missing rubric, missing passage, lost child or unknown action outcome cannot silently become a pass.
4. **Bound and persist the check.** Configure one evaluation iteration. The locked grader can issue a correction request even within one iteration. Enforce a maximum of two physical grader requests including retries, within the remaining deadline and token allowance. Check before each request, meter separately, never start another collection or extend the run. Use a single logical decision keyed by run, draft digest, authorized evidence revision and policy revision. Reserve attempts before sending. Persist completion under the active lease. On recovery recheck access, reuse only a matching verdict, and charge no replayed event twice. If a required check cannot finish safely, record it as unverified. A forced finish still has at most one tool-free answer generation.
5. **Report exceptions.** For normal success leave the answer unadorned. On contradictions, missing required evidence or a failed required check, show one localized limitation next to the answer with a link to Execution log. Preserve the exact requested format. Keep safe partial work visibly incomplete. Never present a contradicted claim as confirmed or let a favorable score override an unconfirmed write. No manual switch or confidence percentage.

### Quality and rollout gate

Run two matched configurations, the frozen current Worker and the same Worker configured around native Deep Agents. Both use the same model, effort, context, permissions, prompt, source revisions, Skill selection and outer limits. No third bespoke harness. Measure direct and delegated tasks separately. An isolated stock graph can diagnose a specific override gap but cannot substitute for a matched platform run.

Use the [manual cases](testcases.md). Score each cited claim against the original source and predeclared key. Record omitted items, unsupported claims, model attempts, tool repeats, actual input including cached input once, output, elapsed wall time and child work. Missing figures stay unknown. Count any summarizer or grader overhead. Run paired trials in alternating order. Disclose unmatched work and avoid causal claims from one pair.

Test the production verification policy separately from the independent release comparison. The installed grader selects the first user message plus the most recent 30 messages and clips each at 4,000 characters. Compare that limited view with the same grader supplied bounded original passages. Explicitly challenge a favorable verdict with a known false answer. Prove the verifier saw the relevant candidate and passages or record the limitation.

Before a production recommendation, replay the historical failures in BH-12. Freeze quality keys and deployment latency, usage and cost budgets before trials. Require at least three matched pairs per supported test configuration, alternating order and retaining failures. Report the range and median alongside individual results and actual child work. A small sample is a regression screen. It cannot establish general reliability. Missing budgets, unmatched or missing trials, a critical false claim, lost evidence, an unsafe retry, or a missed mandatory evaluation blocks promotion. For a new default, also exercise an isolated copy under representative load, including the supported minimum window. Record rollback and recovery evidence.

## Risks / Trade-offs

- Framework defaults can change with dependency versions. Pin the lockfile and inspect the actual outgoing requests, including fallback.
- A native feature can omit source coordinates or miss a counterexample. Keep the smallest adapter justified by the corresponding case. If the gap remains, block rollout.
- A higher cache hit rate can conceal omitted work. Compare quality first and explain extra overhead. Preserve evidence of failed trials.
- A grading model can agree with a false conclusion. The fixture key and source review decide the evaluation.

## Migration Plan

1. Capture a baseline from the current checkout. Record the exact source digest, dependency lock, model and test inputs. Keep the daily workspace untouched.
2. Exercise the candidate in fresh databases and a disposable copy of an older checkpoint. Preserve existing event readers. Never change runtime policy partway through a leased run.
3. Promote only after matched quality and resource checks, recovery, mandatory evaluation and incident replays pass (BH-06 through BH-12). Record every retained override, its native alternative, the failing case and the reason. Remove redundant overrides in the same change.
4. If any required check fails, keep the current deployment. Roll back by draining the candidate Workers and restoring the prior build with compatible checkpoints. Validate resume in the isolated copy before deployment. Never replay an uncertain write to test rollback.
