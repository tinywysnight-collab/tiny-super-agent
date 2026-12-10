# Proposal

## Why

The built-in weather and public README tools were pilot examples. A clean workspace should let the operator select integrations for its actual tasks.

## What Changes

- Retire both demonstration business tools from the production catalog and executable adapter.
- Start General Agent with neutral instructions and zero business-tool grants.
- Reset conversations and custom Agents only in the explicitly designated local workspace. Preserve accounts, login sessions, connections, published skills and installed tool packages.

## Capabilities

### Modified Capabilities

- `agent-configuration` changes the default Agent and the source of business tools.

## Impact

The API, Worker, bootstrap and migration share the new defaults. Historical source-evidence tests can still use test-only adapters. The conversation reset is a one-time operator action, separate from schema initialization.
