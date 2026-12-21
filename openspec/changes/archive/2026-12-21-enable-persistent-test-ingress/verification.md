# Verification of persistent test ingress

Verified on 2026-12-21 on the local minikube profile using the [manual cases](testcases.md) and the [deployment delta](specs/kubernetes-deployment/spec.md).

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | 4 of 4 tasks, 1 of 1 added requirement | All three cases ran. The local operator values match `deploy/minikube/traefik.yaml:21`. |
| Correctness | 3 of 3 scenarios passed | Live HTTPS responses, explicit authorization checks, exclusive reservations, automated negative cases and UID checks. |
| Coherence | 3 of 3 design decisions followed | Operator-owned Helm values, narrowly scoped slot exception and one coordinated proxy transition. |

## Discover local Ingresses across reusable environments

**PI-01 — Reuse a slot with a persistent reader.** The operator used test-2 because test-1 already held a different reservation. The first reservation UIDs were `9bf7c40f-ce56-4960-8a3b-f867b7fd75b7` in test-2 and `fbefbe23-44f1-4db9-a805-d4a87c5c29f1` in test-10. Both slots refused a second explicit claimant and were reserved again after release. The reader UIDs remained `3ea52a47-1970-4034-9a2b-3133ce9820f3` and `10b66837-eebd-41d3-83f6-465291aae557` respectively. The existing UID-checked cleanup at `deploy/minikube/qa.py:474` never acquired ownership of these bindings.

**PI-02 — Reject an unexpected occupant.** The regression test first failed because the former allocator rejected an otherwise free slot. The reader check in `deploy/minikube/qa.py:76` and occupancy check at `deploy/minikube/qa.py:98` passed the matching, missing, mismatched and unrelated object cases in `tests/test_kubernetes.py:432`. Automatic selection skipped the reserved test-1 and test-2 and picked test-3. Releasing test-3 preserved the first two reservations. Binding variants used isolated test inputs to avoid changing live permissions. All five reservations created by this verification were released.

**PI-03 — Discover and retire a test route.** Controller revision 3 used Traefik chart 43.3.1 with a single controller watching the twelve application namespaces plus its infrastructure namespace. All twelve allowed watch access for Ingresses, Services, EndpointSlices and Secrets through the controller account. `tests/test_kubernetes.py:403` checks the scope. Both test-2 and test-10 returned 404, then 200 with PI-ROUTE-OK, then 404 at /pi-ready as each TLS Ingress was added and removed. Final inspection found no trial resources from these exercises. All twelve reader UIDs, the controller Pod and the development Pods were unchanged during route creation and deletion. All 78 development readiness samples during these trials passed.

## Transition and repository checks

The approved initial switch changed the controller Pod and updated development revision 4 to 5. The rendered development workload changes were limited to the trusted proxy address and the loopback bridge's matching peer. The existing application image, database configuration, Service, Ingress and all three Worker Pod identities were retained. The operator reconnected the supervised Mac forward. On the primary host the interval between the first sampled 502 and the next 200 was approximately 2.3 seconds. The localhost alias also had one earlier 503. Both hosts recovered with UI and readiness HTTP 200 and an anonymous identity request returning 401. All 24 root URLs passed TLS and HTTP checks. Check pages were excluded from application evidence.

Locked sync, Ruff, strict mypy on 48 source files, 497 tests with 87% coverage and both build artifacts passed. The suite emitted one pre-existing Pydantic field alias warning. Helm lint, manifest comparisons and 22 strict OpenSpec validations passed. All three cases ran through the operator functions and direct HTTPS requests. No user task was submitted to development. For future controller replacements the development bridge still needs the new exact address as described in `docs/KUBERNETES.md:120`.

## Findings

- Critical issues — none.
- Warnings — none for this change.
- Suggestions — none.

All checks passed. Ready for archive.
