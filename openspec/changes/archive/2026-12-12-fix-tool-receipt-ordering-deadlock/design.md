## Context

Deep Agents replaces its built-in filesystem middleware by name. This puts it outside separately registered tool-ordering middleware even when that middleware appears first in the supplied list. Transcript reads return directly from the filesystem wrapper. An ordinary saved-result read from the same turn can then wait on an event that neither transcript read owned.

## Goals / Non-Goals

Cover the whole parent tool invocation, including local returns and receipt persistence. Preserve sequential interrupt resume, independent read concurrency, write ordering and subagent dispatch identity. Model configuration and storage formats stay outside this change.

## Decisions

Acquire the existing batch slot at the outer filesystem wrapper before dispatching or servicing any local path. Keep the slot until receipt recording finishes. Leave in-process subagents on their existing dispatch path. On cancellation, signal completion of the cancelled call without bypassing earlier live predecessors. Use a controlled provider and a temporary database to replay the actual three-read order and inspect the following request and persisted receipts.

## Risks / Trade-offs

A blanket serialization fix would hide the symptom and slow independent reads. Exercise overlapping reads with a synchronization barrier, plus a cancelled middle slot with a still-active predecessor. A test timeout bounds the regression replay; production correctness relies on slot ownership.

## Integrated readers

Meter structured queries and child evidence in the framework middleware. Direct Skill reads await their batch predecessor before committing either outcome. Only the receipt waits for its predecessor. Do not persist query contents in the receipt.

LangGraph can resume a declined delegation within the same graph invocation. Save only the interrupted ordinals for this turn. When the batch restarts, release predecessors restored by the checkpointer while preserving order among outstanding calls. A fresh graph created for a later run still uses its existing serial resume path.
