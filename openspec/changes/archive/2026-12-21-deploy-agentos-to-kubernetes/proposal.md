# Proposal

## Why

AgentOS currently requires separate host processes and local setup for every environment. We need a repeatable Kubernetes deployment of the existing workspace so we can test scaling, replacement and upgrades against a known release before adding sandbox execution.

## What Changes

- Build and run one versioned Linux OCI image for `agentos init`, `agentos serve` and `agentos worker`. Deliver an importable archive and a packaged Helm chart with checksums and source revision.
- Deploy the API with its live UI and independently sized Worker workloads against an existing PostgreSQL database. Supply a separate disposable database and fixture recipe for minikube.
- Use ten reusable test namespaces (`test-1` through `test-10`) and dedicated `dev` and `uat` namespaces. Protect them from concurrent test runs and accidental cleanup.
- Keep credentials in existing Secrets. Define bootstrap, probes, graceful shutdown, configuration, operator access and rollback procedures. Support the current managed plugin mode with distinct Worker identities.
- Prove a real round trip, parallel execution, checkpoint recovery, upgrade, rollback and data retention. Record a separate gVisor feasibility result on minikube without granting the application control over Pods.

## Capabilities

### New Capabilities

- `kubernetes-deployment` defines how operators build, install, operate, recover and remove an AgentOS release. See the [requirements](specs/kubernetes-deployment/spec.md).

### Modified Capabilities

None. The release exercises the accepted [PostgreSQL](../../../specs/postgresql-storage/spec.md), [multi-Agent](../../../specs/multi-agent-threads/spec.md), [observability](../../../specs/observability/spec.md) and [plugin](../../../specs/tool-plugin-management/spec.md) contracts.

## Impact

Add container build inputs, Helm templates, runtime health checks, deployment documentation and isolated acceptance tooling. Keep existing host commands working. The initial target is a local minikube cluster. External database ownership, optional ingress and image distribution are operator choices.

The peer-wait change can proceed on a sibling branch. This work does not change delegation, introduce a sandbox service, provision production databases, publish to a registry or migrate a live workspace. Review the [design](design.md), [tasks](tasks.md) and [casebook](testcases.md) before applying.
