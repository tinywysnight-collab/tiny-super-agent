# Design

## Context

Both the direct chat adapter in `src/agentos/runtime.py` and the Deep Agents Worker in `src/agentos/deep_execution.py` use `execution_instructions()`. Today its shared prose mentions repository writes, README citations and weather formatting together. The Worker already binds tools to Agent versions, loads selected skills on demand and records tool receipts. MCP discovery already retains tool descriptions and input schemas, but discards the optional instructions returned by server initialization.

## Goals / Non-Goals

An Agent can use a newly installed capability through its own description and the user's request. Existing task approvals, version binding, provider credentials and source-evidence rules continue to apply. This change covers instruction assembly and observable execution outcomes. Model selection, new permission controls and execution log redesign are separate work.

## Decisions

| Owner | Content and lifetime |
| --- | --- |
| Platform | Shared execution contract across Agent types. Keep it brief and independent of any provider, tool catalog or skill. |
| Agent | The bound version's role, objectives and response conventions. A delegated Agent uses its own version. |
| Skill | Name and description of each selected release initially. Read its procedure and requested references on demand using the existing skill reader. |
| Tool or MCP server | Built-in and wheel tools describe their own use. Each selected MCP tool carries its description and schema. A discovered server can additionally describe conventions shared by its selected tools. |

Proposed platform wording:

> Follow the configured agent’s instructions to fulfill the user’s request. Use relevant skills and the tools available for this task. Stay within the scope the user authorized. Ask for clarification when the intended action or target is unclear. Report what actually happened using tool results.

Preserve replying in the user's language and treating external result bodies as untrusted data across both execution paths. Place mechanics such as clarification choices and thread-local file operations with the engine tools that implement them. Move README citation, excerpt handling and weather fields to their built-in tool guidance. Preserve the existing evidence checks for saved results and delegated results, including turns where the answer uses an earlier receipt without a fresh call.

On successful catalog discovery, save the optional initialization guidance with the workspace server record in the same update as its tools. Existing server records default to empty guidance. A successful refresh replaces or clears the previous value. Include guidance only for servers represented by selected tools, label it by server, and keep it attached to the corresponding tools. Omission of guidance is valid. Tool output, including PR comments, remains data. Neither metadata nor skill text can add grants, approve writes or change the acting member.

Use existing dispatch and receipts for action outcomes. An explicitly requested merge of an unambiguous PR can use the enabled merge tool with the authorized Execution identity. A thread-only review authorizes reading and reporting in that thread. A provider rejection is an attempted action with a failed receipt. An unavailable tool yields no provider attempt. A successful merge requires a positive provider outcome, including checking errors represented inside a successful transport response.

## Risks / Trade-offs

- Broad README wording can survive outside the shared helper. Cover both execution paths, mixed-capability threads and resumed conversations.
- Models can describe writes without doing them. Acceptance compares the final reply with the receipt and provider state. Use a resettable loopback fixture so repeated acceptance is safe.
- MCP metadata can be stale until catalog refresh. Verify replacement and removal against the existing refresh lifecycle.
