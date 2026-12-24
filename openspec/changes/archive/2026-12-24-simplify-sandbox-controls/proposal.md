# Proposal

## Why

An owner can see an unassigned project beside a participant marked No sandbox, and repeatedly applying the same selection can leave several unused projects. A model outage or a blocked Worker web lookup can look like a sandbox startup failure. In the local deployment the system resolver also returns synthetic nonpublic addresses for public sites, preventing both weather and web access.

## What Changes

- Give administrators a single opt-in switch per Agent version. Explain the effective profile, network, root access, file requirements and persistence before saving.
- Use a dedicated workspace by default for eligible explicitly selected Agents. Show one status row per participant, with opt-out and compatible multi-Agent sharing under advanced settings.
- Make unchanged assignments idempotent. Reuse a compatible retained dedicated workspace for the same Agent and thread. Preserve ambiguous, inaccessible and older data for explicit recovery.
- Separate run progress from environment state. Explain model waits, retries and failures, first use, startup, command activity, sleep and blocked projects. Only label installation when supported by evidence.
- Make published files easy to find and move imports, saved selections, history and separately confirmed deletion out of the primary row. Preserve owner permissions, pinned versions and localization.
- Give operators a Worker-only choice of system DNS or a fixed DNS-over-HTTPS service for direct web tools. Keep system DNS as the default, validate every answer and expose a safe reason when DNS causes a refusal. Keep the existing search proxy independent.
- Make the choice available in Helm with an isolated minikube check and a reversible rollout. Leave the host tunnel and sandbox package policy unchanged.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-configuration` — Configure the version grant through one switch without widening access.
- `multi-agent-threads` — Simplify dedicated defaults, advanced sharing, no-op submissions and compatible reassignment.
- `sandbox-workspaces` — Make retained projects recoverable and separate their storage from running compute and published downloads.
- `interface-localization` — Present localized lifecycle and run progress independently and preserve drafts and pending choices.
- `web-search` — Restore direct search, weather and page access on networks with synthetic DNS through an explicit, bounded public resolver option.
- `kubernetes-deployment` — Select and validate web DNS for Workers independently of other workloads.

## Impact

The live workspace UI, sandbox assignment and inventory APIs, run progress presentation, Worker web transports and receipts, Helm values, documentation and regression suites change. Opting in sends eligible target hostnames to Google Public DNS. No external DNS service is enabled on upgrade. Existing project identifiers, volumes, published files, model retries, provider configuration and the generation-2 database remain in place. No production data cleanup is included.
