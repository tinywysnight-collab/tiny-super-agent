## ADDED Requirements

### Requirement: Resolve the effective model for each conversation turn

Each new member message or answer that starts execution SHALL use the current explicit connection of the assigned Agent, or the workspace default if inherited. The system SHALL persist the selection when it accepts that input for the assigned Agent. A routing model call SHALL use the workspace default and the assigned Agent SHALL use its own effective connection once selected. A delegated Agent's initial turn SHALL resolve its own model at dispatch.

#### Scenario: Continue a reviewed PR with another model

- **WHEN** Qwen completes a review, the author changes the Agent to GLM, and a member asks to merge the PR in the same thread
- **THEN** GLM receives the earlier review in context. The original tool grants and applicable GitHub execution identity govern the requested operation. The two turns show their respective model calls and actual tool outcomes.

#### Scenario: Change the model while a turn is active

- **WHEN** the author changes a model after a message has been accepted but before its queued, running or recovered execution completes
- **THEN** all provider requests for that Agent turn use the recorded connection and model. The next accepted user follow-up resolves the new selection.

#### Scenario: Change the inherited default

- **WHEN** the administrator changes the default and users send new messages to an inheriting Agent and an explicitly configured Agent
- **THEN** only the inheriting Agent follows the new default. A Router model call uses the new default and a delegated specialist uses its own effective connection.

### Requirement: Preserve model attribution across a switch

The platform SHALL associate requests and receipts with the executing turn, its connection and its model. Usage and estimated costs SHALL derive from actual receipts and configured pricing under existing coverage rules.

#### Scenario: Inspect a thread that used two models

- **WHEN** a member reopens a thread that received responses from two connections
- **THEN** the execution log distinguishes the two turns and their models. The usage breakdown and totals include their respective reported tokens exactly once, retaining existing unknown-price and missing-receipt indications.
