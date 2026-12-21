# Design

## Context

The test allocator treats any RoleBinding as an occupant. The local controller's watch list is static. The development API and loopback bridge both trust the current controller Pod address. The Mac forwards 443 to that controller through a supervised loopback port forward.

## Goals / Non-Goals

Keep a single controller and a stable set of ten test slots with explicit ownership. Retain the existing dev and uat bindings and the controller namespace for HTTPS check pages. Avoid cluster-wide read access to application resources. Provisioning application certificates and enabling a release Ingress remain operator choices.

## Decisions

- Store the non-secret operator Helm values separately from the application chart. Bind the existing reader role to the Traefik service account in each slot. Do not assign a trial owner reference or trial label. A cluster-wide application reader would expose unrelated namespaces.
- List occupancy by resource name. Fetch only the one eligible RoleBinding for detailed validation, keeping Secret contents out of the check. Require the expected namespace, Helm release, role and sole subject. Keep the create-only reservation and existing UID checks. Unconditionally ignoring a resource name would hide a foreign binding.
- Coordinate one controller rollout with one development proxy address update. Reuse the deployed release image and overlay. Compare rendered resources before applying and sample both HTTPS hosts. Never broaden the trusted range.

## Risks / Trade-offs

A new controller Pod can invalidate the trusted address and interrupt active sockets. Monitor HTTPS and recheck the bridge after any replacement. The operator grants read access to Secrets only within watched namespaces. Only trusted operators should create routing rules in this local cluster.

## Migration Plan

Verify the release and controller identities, save local values, then deploy the validated Helm change. Refresh the development API with the new exact address. Verify all slot bindings and test automatic discovery and cleanup. If reverting, restore the saved controller scope without stale trial owners and refresh proxy trust for the resulting live Pod before declaring recovery.
