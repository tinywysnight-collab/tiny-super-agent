# Spec Delta

## ADDED Requirements

### Requirement: Configure public web DNS independently for Workers

The chart SHALL expose a validated Worker setting for direct public web DNS. Standalone and managed Workers MUST use system DNS on omission and support explicit selection of Google Public DNS over HTTPS. An upgrade MUST NOT opt an installation into external DNS without operator action.

#### Scenario: Select or roll back Worker web DNS
- **WHEN** an operator renders a fresh release, enables encrypted DNS for Worker web tools and later restores system mode
- **THEN** the selected mode applies consistently to all Workers in that release. Only Worker configuration changes. The API, Jobs, sandbox Pods, cluster DNS, package proxy, network policies and stored projects retain their existing settings.
- **AND** the deployment guide explains disclosure of requested hostnames to the selected resolver, required connectivity, how to verify live web receipts independently of model and sandbox activity, and how to revert the choice without data loss.

#### Scenario: Reject an invalid resolver configuration
- **WHEN** an operator supplies an empty or whitespace-only value, an arbitrary resolver URL, an unknown mode or a value of the wrong type
- **THEN** release validation rejects it before rollout. A Worker launched with an invalid mode fails configuration validation without contacting a resolver or silently changing the selection.
