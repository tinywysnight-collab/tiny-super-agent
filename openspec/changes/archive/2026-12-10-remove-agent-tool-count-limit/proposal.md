## Why

A workspace can discover 46 GitHub tools, yet saving an Agent with even 17 valid tools fails with a generic validation error. Users need to choose the capabilities their Agent requires.

## What Changes

Allow any subset of the available catalog on Agent creation and configuration updates, including the full catalog.

## Capabilities

### Modified Capabilities

- `agent-configuration`: support large selections when saving a definition.

## Impact

The shared create and update API request schema changes. Existing Agent versions, catalog checks and Worker authorization continue to use the stored selection.
