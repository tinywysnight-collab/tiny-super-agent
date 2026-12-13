# Design

## Context

Deep Agents runs SkillsMiddleware after summarization. It resolves tools from successful reads in the supplied messages. A summary changes this view, while LangGraph retains the underlying messages in the same graph state.

## Goals / Non-Goals

Keep deferred operation selection across reduction and resume. Leave the summarizer, prompt budget, dispatch policy, permission checks and non-MCP skills intact.

## Decisions

1. Supply the graph's own retained message history to native skill discovery. Restore the outgoing compacted message view before reaching the model. Continue using the native resolver, disclosure record and tool wrapper on both parent and child graphs. A provider can reuse an ID across turns. Scope IDs by turn on the discovery copy only so native matching pairs each call with its own result.
2. Use existing checkpoint state. Pinning a skill would add another message body that could also be evicted. A separate registry would require reconciliation on recovery, refresh and parallel child calls.
3. Retain the active selection filter, closed-tool guard and runtime authorization. Disallow any inference of access from summary prose or operation names alone.

## Risks / Trade-offs

- More retained schemas consume input space. Count them in the existing wire estimate and preserve lazy loading.
- Reading a broader history can cross context boundaries if shared globally. Use only the current graph state and check separate threads and child calls.
- Stale bindings can outlive catalog entries. Re-resolve against current operations and verify removal on resume.

## Migration Plan

Run controlled tests, rebuild and restart the five idle Workers. Replay the authorized MiniMax Max task once. Rolling back the Worker code requires no database conversion.
