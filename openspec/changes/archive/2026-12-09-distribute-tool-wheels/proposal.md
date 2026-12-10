# Proposal

## Why

The tool catalog, the parameter definitions available to the model and the Worker's tool invocation code currently recognize only built-in tools. A team delivering a new Python tool needs to upload it once. Once every Worker can invoke it, Agent authors should be able to select it in the web UI.

## What Changes

- The first release supports Worker processes running on virtual machines or a local machine. The deployment configuration names one plugin administrator. The administrator uploads a trusted wheel from the English or Simplified Chinese tool management page, monitors each Worker's installation progress and can retry a failed installation.
- Workers automatically fetch and load the same wheel. The catalog publishes its tools once at least one Worker can claim work and every Worker still eligible to claim work has loaded the target version. New and returning Workers install missing tools before claiming work.
- Agent configuration pages that are already open show the new options automatically and retain unsaved edits. After an author selects a tool and saves the Agent, threads bound to the new version can invoke the tool and display its actual receipt.

## Capabilities

### New Capabilities

- `tool-plugin-management` defines the administrator identity, wheel distribution, Worker readiness and the conditions for publication.

### Modified Capabilities

- `agent-configuration` covers live selection of published plugin tools, version-specific grants and acceptance checks for tool calls.

## Impact

This change affects the Python API, SQLite storage, Worker tool registration and invocation, real-time workspace notifications and the web UI. Independent Worker processes on one machine are sufficient for acceptance testing. A future Kubernetes deployment could package plugins in the Worker image and roll it out using the same catalog and Agent authorization rules. Plugin upgrades, uninstalling plugins, general RBAC, MCP and skills can be planned separately.
