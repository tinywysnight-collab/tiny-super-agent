# Proposal · Configurable Agent workspace

## Why

The browser prototype demonstrated asynchronous dispatch and child conversations. The first working release will test whether a user can configure an Agent that shares the built-in Agent's runtime, calls different real tools, and resumes work after the user signs in again.

## What Changes

- Provision one account and one workspace. After signing in, the user can manage Agents, assign tasks, and inspect call records. The server records user and workspace ownership for future RBAC.
- Provide a General Agent with the weather tool enabled. The user creates a GitHub reader in the web UI, supplies instructions, and enables the read-only public repository tool. Both Agents use a real model and the same Python execution loop.
- Users can start a conversation from Agent details or submit work in the main Router conversation, using automatic routing or an @ mention. Both entry points support reopening the original thread, follow-up questions, asynchronous resumption, and inspecting tool and model usage.
- Support English and Simplified Chinese, with English as the default on the first visit. Switching languages preserves the current page, draft, and original content.
- The first acceptance test starts tasks in the web UI. GitHub supplies the README-reading tool. Automatic PR tracking, IM channels, third-party plugin loading, and multi-user RBAC belong to later milestones.

## Capabilities

### New Capabilities

- `workspace-access` — sign-in, sign-out, workspace ownership, and persistent access.
- `agent-configuration` — create versioned Agents on the shared runtime, authorize tools, and verify real calls.
- `task-conversations` — dispatch from two entry points, execute and resume work asynchronously by thread, and aggregate history and usage.
- `interface-localization` — select the interface language, restore preferences, and preserve content during a language switch.

### Modified Capabilities

## Impact

The existing TypeScript web app provides reusable Agent list, Router, child conversation, and task views. Add a Python web API, a Worker, server-side storage, and adapters for weather, GitHub, and the model. The Phase 1 simulation data remains available for demonstrations. See the [product requirements](../../../../PRD.md) for scope and the [system architecture](../../../../ARCHITECTURE.md) for deployment boundaries.
