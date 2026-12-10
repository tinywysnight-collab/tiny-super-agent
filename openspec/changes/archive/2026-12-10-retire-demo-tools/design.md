# Design

## Context

The pilot registered two tools in Python and granted one when initializing General Agent. The live database holds credentials and account records alongside conversations.

## Decisions

Remove the built-in network adapters from the distribution. Preserve historical receipts and reserve their internal identifiers to prevent accidental reinterpretation of old data. During upgrade, strip only the retired grants and the exact seeded weather instruction. Use the configured MCP and wheel catalogs for new business tools.

Stop the local API and Worker before the requested one-time reset. Delete conversation records in foreign-key order, restore the system Agent, and remove the corresponding thread checkpoint files. Restart with the same database and model. The application migration only revokes retired tools. It never deletes conversations or user-created Agents.

## Verification

Check both the authenticated catalog and execution adapter. Validate upgrade behavior on an older database. Use an isolated browser workspace for live task execution so the designated workspace remains empty for its owner.
