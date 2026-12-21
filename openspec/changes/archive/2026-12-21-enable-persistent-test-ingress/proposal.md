# Proposal

## Why

An empty trial slot currently rejects the permanent reader binding that lets Traefik discover Ingresses. Adding and removing namespace watches per trial replaces the controller and invalidates the development API's trusted proxy address.

## What Changes

- Keep one local Traefik controller watching dev, uat and test-1 through test-10 alongside its own infrastructure namespace.
- Recognize only the expected persistent Helm reader binding when allocating a slot. Preserve all existing ownership checks and exclude the binding from trial cleanup.
- Update the development proxy address during the one-time controller rollout and verify subsequent trial routing without another application or controller rollout.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `kubernetes-deployment` adds persistent local ingress discovery and safe slot reuse.

## Impact

The minikube operator, local Traefik Helm values, test launcher, operator guide and acceptance cases change. The application image, database, agent behavior and default opt-in for application Ingress stay unchanged.
