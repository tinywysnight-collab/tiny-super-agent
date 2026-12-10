# Proposal

## Why

A user can already address a configured Agent in Router. That Agent can delegate to Deep Agents' built-in general-purpose helper, but it cannot ask another configured workspace Agent to perform work with its own instructions, tools and model. Users currently have to dispatch separate tasks and assemble their answers.

## What Changes

- Add an optional multi-select of existing workspace Agents to the create and edit screens. Store the chosen IDs on the parent version. New and pre-change versions start with an empty list.
- Let the Agent that accepts a request choose direct execution or delegate independent assignments by capability to the configured children the requester can dispatch. The user only needs to address the original Agent.
- Give each assignment a version-bound child task with its own runs, evidence and questions. Display these children inside one top-level task thread.
- Release the Worker while the parent awaits results or a child awaits a person. Members can answer a child's question in the parent thread and inspect each child's progress.
- Resume the original Agent to deliver one consolidated reply with source-backed results, including any reported gaps. Attribute actual work to its executing Agent and roll up usage once.

## Capabilities

### Modified Capabilities

- `agent-configuration` distinguishes the authority of a configured child task from a built-in helper and defines selection of eligible workspace Agents.
- `task-conversations` covers asynchronous child tasks, targeted replies, shared visibility and synthesis in the original thread.

## Impact

The Python Worker and Deep Agents integration, SQLite task and run store, thread APIs, workspace event delivery and bilingual web thread view are affected. The pilot uses the existing database and single-slot Worker. The first delivery models one level of delegation to configured workspace Agents.
